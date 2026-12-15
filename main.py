"""LabScribe API: an AI lab partner.

Phase A: procedure ingestion
  lab manual PDF -> S3 -> Textract (pypdf fallback) -> Bedrock steps JSON -> review -> DynamoDB
Phase B: the Scribe
  camera (latest 2 frames every 3 s) -> Bedrock vision -> timestamped action transcript
Phase C: step matcher + mistake feedback + voice guidance (2 consecutive confident checks)
Later phases add PPE checks, persisted deviations and the lab record.

Run: uvicorn main:app --reload --reload-include .env
"""
import base64
import binascii
import re
import secrets
from contextlib import asynccontextmanager
from pathlib import Path

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import auth
import coach
import config
import ingest
import memory
import procedures
import sessions
import settings
import store
import vision
import voice

STATIC_DIR = Path(__file__).parent / "static"
APP_DIR = STATIC_DIR / "app"  # React UI built from frontend/ (npm run build)
DEMO_MANUAL = Path(__file__).parent / "demo" / "sample_prep.pdf"   # default demo (demo/make_sample_prep.py)
MAX_TEXT_CHARS = 60_000


@asynccontextmanager
async def lifespan(app):
    settings.init()  # apply saved Settings-page values onto config
    memory.warm_up()  # start the Cognee thread (slow import) now, not on the first mistake
    yield


app = FastAPI(title="LabScribe", lifespan=lifespan)

# ---------- demo sign-in (signed cookie; see auth.py) ----------
_PUBLIC_API = ("/api/auth/", "/api/health", "/api/voice")
_INSTRUCTOR_ONLY = ("/api/instructor/",)
_SESSION_PATH = re.compile(r"^/api/sessions/([A-Za-z0-9]+)(/|$)")


@app.middleware("http")
async def signed_in_user(request: Request, call_next):
    """Every /api call (except sign-in, health and voice) needs a signed-in user. A student can only reach their
    own sessions (403 otherwise); instructor-only endpoints and procedure editing are refused to students."""
    user = auth.user_from_cookie(request.cookies.get(auth.COOKIE))
    request.state.user = user
    path = request.url.path
    if path.startswith("/api/") and not path.startswith(_PUBLIC_API):
        if user is None:
            return JSONResponse({"detail": "sign in first"}, status_code=401)
        if user["role"] != "instructor":
            if path.startswith(_INSTRUCTOR_ONLY):
                return JSONResponse({"detail": "instructors only"}, status_code=403)
            if (path.startswith(("/api/procedures/upload", "/api/procedures/approve"))
                    or (path.startswith("/api/procedures/") and request.method == "DELETE")
                    or (path == "/api/settings" and request.method == "PUT")):
                return JSONResponse({"detail": "students can start procedures but not edit them"}, status_code=403)
            m = _SESSION_PATH.match(path)
            if m:
                who = sessions.owner(m.group(1))
                if who is not None and not auth.can_see(user, who):
                    return JSONResponse({"detail": "that session belongs to another student"}, status_code=403)
    return await call_next(request)


def _user(request: Request):
    return request.state.user


class SignIn(BaseModel):
    user_id: str


@app.get("/api/auth/users")
def demo_users():
    return list(auth.USERS.values())


@app.get("/api/auth/me")
def me(request: Request):
    return {"user": _user(request)}


@app.post("/api/auth/signin")
def sign_in(req: SignIn):
    user = auth.USERS.get(req.user_id)
    if not user:
        raise HTTPException(404, "unknown demo account")
    resp = JSONResponse({"user": user})
    resp.set_cookie(auth.COOKIE, auth.sign(user["id"]), httponly=True, samesite="lax", max_age=7 * 24 * 3600)
    return resp


@app.post("/api/auth/signout")
def sign_out():
    resp = JSONResponse({"user": None})
    resp.delete_cookie(auth.COOKIE)
    return resp


def aws_error(e):
    """Friendly message for any AWS failure."""
    if isinstance(e, store.TableMissing):
        return HTTPException(503, str(e))
    if isinstance(e, ClientError):
        code = e.response["Error"]["Code"]
        msg = e.response["Error"].get("Message", "")
        return HTTPException(502, f"AWS error ({code}): {msg}")
    return HTTPException(502, f"Could not reach AWS: {e}")


AWS_ERRORS = (ClientError, BotoCoreError, store.TableMissing)


# ---------- health ----------
@app.get("/api/health")
def health():
    missing = config.missing_settings()
    return {
        "ok": config.MOCK_MODE or not missing,
        "app": "LabScribe",
        "mock_mode": config.MOCK_MODE,
        "model_provider": config.MODEL_PROVIDER,
        "no_aws": config.NO_AWS,
        "region": config.AWS_REGION,
        "model": config.BEDROCK_MODEL_ID,
        "vision_model": vision.active_model(),
        "voice": voice.provider(),
        "advance_mode": "lenient" if config.LENIENT_ADVANCE else config.ADVANCE_MODE,
        "scribe": {"interval": config.SCRIBE_INTERVAL_SECONDS, "frame_gap": config.SCRIBE_FRAME_GAP_SECONDS,
                   "max_width": config.SCRIBE_FRAME_MAX_WIDTH},
        "missing_settings": missing,
    }


# ---------- procedure ingestion (Phase A) ----------
class ManualUpload(BaseModel):
    filename: str
    data: str  # base64 PDF, with or without a data: prefix


@app.post("/api/procedures/upload")
def upload_manual(req: ManualUpload):
    """PDF -> S3 -> text -> Bedrock steps. Returns an editable draft; nothing is saved yet."""
    b64 = req.data.split(",", 1)[1] if req.data.startswith("data:") else req.data
    try:
        pdf = base64.b64decode(b64, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(400, "file is not valid base64")
    if not pdf.startswith(b"%PDF"):
        raise HTTPException(400, "that file is not a PDF")
    if len(pdf) > config.MAX_PDF_BYTES:
        raise HTTPException(413, "PDF larger than 10 MB")
    try:
        key = ingest.store_pdf(pdf, config.MANUALS_PREFIX)
        text, method, warning = ingest.extract_text(pdf, key)
    except AWS_ERRORS as e:
        raise aws_error(e)
    except ingest.IngestError as e:
        raise HTTPException(422, str(e))
    if len(text) > MAX_TEXT_CHARS:
        raise HTTPException(413, f"manual text is {len(text):,} characters; the limit is {MAX_TEXT_CHARS:,}. "
                                 "Upload just the procedure section.")

    warnings = [warning] if warning else []
    source = None
    if len(text.strip()) < config.MIN_MANUAL_CHARS:
        warnings.append(f"This PDF has almost no text ({len(text.strip())} characters) - it looks like a diagram "
                        "or figure, not a written procedure. Upload the lab manual itself, or add the steps below.")
    try:
        raw, source = procedures.ai_extract(text)
    except procedures.NoStepsFound:
        raw = {"title": Path(req.filename).stem, "steps": []}
        if len(text.strip()) >= config.MIN_MANUAL_CHARS:  # the low-text warning above already explains it
            warnings.append("No procedure steps were found in this document. Add them below, or upload the lab "
                            "manual that contains the instructions.")
    except procedures.ProcedureError as e:
        try:
            raw = procedures.heuristic_extract(text)
            warnings.append(f"{e}. Steps were read from the numbered list instead: add each step's "
                            "expected action and visual cues before approving.")
        except procedures.ProcedureError:
            raw = {"title": Path(req.filename).stem, "steps": []}
            warnings.append(f"{e}, and no numbered steps were found. Add the steps below.")
    draft = procedures.normalize(raw)
    return {"source_key": key, "filename": req.filename, "extraction": method, "text_chars": len(text),
            "text_preview": text[:1500], "generated_by": source, "warnings": warnings, **draft}


class ProcedureApprove(BaseModel):
    procedure_id: str | None = None  # set when editing an existing procedure
    source_key: str = ""
    title: str
    steps: list


@app.post("/api/procedures/approve")
def approve_procedure(req: ProcedureApprove):
    try:
        body = procedures.validate({"title": req.title, "steps": req.steps})
    except procedures.ProcedureError as e:
        raise HTTPException(422, str(e))
    now = ingest.utc_timestamp()
    try:
        existing = store.get_procedure(req.procedure_id) if req.procedure_id else None
        proc = {
            "procedure_id": existing["procedure_id"] if existing else f"{procedures.slug(body['title'])}-{secrets.token_hex(2)}",
            "title": body["title"],
            "steps": body["steps"],
            "step_count": len(body["steps"]),
            "safety_step_count": sum(1 for s in body["steps"] if s["safety_critical"]),
            "source_key": req.source_key or (existing or {}).get("source_key", ""),
            "created_at": (existing or {}).get("created_at", now),
            "approved_at": now,
        }
        store.save_procedure(proc)
    except AWS_ERRORS as e:
        raise aws_error(e)
    return proc


@app.get("/api/procedures")
def list_procedures():
    try:
        items = store.list_procedures()
    except AWS_ERRORS as e:
        raise aws_error(e)
    keys = ("procedure_id", "title", "step_count", "safety_step_count", "approved_at", "created_at")
    return [{k: p.get(k) for k in keys} for p in items]


@app.get("/api/procedures/sample")
def sample_manual():
    if not DEMO_MANUAL.exists():
        raise HTTPException(404, "run: python demo/make_sample_prep.py")
    return FileResponse(DEMO_MANUAL, media_type="application/pdf", filename=DEMO_MANUAL.name)


@app.get("/api/procedures/{procedure_id}")
def get_procedure(procedure_id: str):
    try:
        proc = store.get_procedure(procedure_id)
    except AWS_ERRORS as e:
        raise aws_error(e)
    if proc is None:
        raise HTTPException(404, "procedure not found")
    return proc


@app.delete("/api/procedures/{procedure_id}")
def delete_procedure(procedure_id: str):
    try:
        store.delete_procedure(procedure_id)
    except AWS_ERRORS as e:
        raise aws_error(e)
    return {"ok": True}


# ---------- lab sessions + scribe (Phase B) ----------
class SessionStart(BaseModel):
    procedure_id: str


@app.post("/api/sessions")
def start_session(req: SessionStart, request: Request):
    user = _user(request)
    student = user["id"] if user["role"] == "student" else ""   # Cognee memory is per signed-in student
    try:
        proc = store.get_procedure(req.procedure_id)
    except AWS_ERRORS as e:
        raise aws_error(e)
    if proc is None:
        raise HTTPException(404, "procedure not found")
    return sessions.public(sessions.start(proc, student))


@app.get("/api/sessions")
def list_sessions(request: Request):
    """Summaries (no transcripts) of the sessions this user may see: a student's own, or all for an instructor.
    Live sessions in memory first, then ended runs saved in session_logs/ (survive restarts)."""
    user = _user(request)
    out = []
    for s in sessions.list_all():
        if not auth.can_see(user, s.get("student")):
            continue
        v = sessions.public(s, since=10**9)
        v.pop("transcript", None)
        out.append(v)
    out += [d for d in sessions.saved_sessions() if auth.can_see(user, d.get("student"))]
    return out


def _session_or_404(sid):
    try:
        return sessions.get(sid)
    except sessions.SessionError as e:
        raise HTTPException(404, str(e))


@app.get("/api/sessions/{sid}")
def session_state(sid: str, since: int = 0):
    return sessions.public(_session_or_404(sid), since)


class Frames(BaseModel):
    frames: list[str] = []  # 1-2 JPEG data URLs, oldest first
    motion: str = ""        # browser hand-tracking summary (MediaPipe), optional
    speaking: bool = False  # LabScribe is talking: log the line + watch for wrong moves, but never auto-advance


@app.post("/api/sessions/{sid}/scribe")
def scribe_frames(sid: str, req: Frames):
    """Latest frames -> one transcript line. {skipped: true} if the previous call is still running."""
    _session_or_404(sid)
    if len(req.frames) > 2:
        raise HTTPException(422, "send at most 2 frames")
    frames = []
    for f in req.frames:
        try:
            data = base64.b64decode(f.split(",", 1)[1] if f.startswith("data:") else f, validate=True)
        except (binascii.Error, ValueError):
            raise HTTPException(400, "frame is not valid base64")
        if len(data) > config.MAX_FRAME_BYTES:
            raise HTTPException(413, "frame larger than 2 MB")
        frames.append(data)
    if not frames and not config.MOCK_MODE:
        raise HTTPException(422, "no frames")
    try:
        return sessions.scribe_frames(sid, frames, motion=req.motion[:400], speaking=req.speaking)
    except sessions.SessionError as e:
        raise HTTPException(409, str(e))


class StepClick(BaseModel):
    step: int | None = None   # the step number the student saw (0 = all done); a stale click changes nothing


@app.post("/api/sessions/{sid}/steps/done")
def mark_step_done(sid: str, req: StepClick | None = None):
    """Manual override: the current step is done."""
    _session_or_404(sid)
    try:
        return sessions.mark_done(sid, step=req.step if req else None)
    except sessions.SessionError as e:
        raise HTTPException(409, str(e))


@app.post("/api/sessions/{sid}/steps/restart")
def restart_step(sid: str, req: StepClick | None = None):
    """Start the current step over (earlier camera lines stop counting for it)."""
    _session_or_404(sid)
    try:
        return sessions.restart_step(sid, step=req.step if req else None)
    except sessions.SessionError as e:
        raise HTTPException(409, str(e))


@app.post("/api/sessions/{sid}/mistake")
def log_mistake(sid: str):
    """Demo backup ("M" key): log a wrong-order mistake on the current step (card + voice + Cognee memory)."""
    _session_or_404(sid)
    try:
        return sessions.log_mistake(sid)
    except sessions.SessionError as e:
        raise HTTPException(409, str(e))


@app.post("/api/sessions/{sid}/steps/undo")
def undo_step(sid: str, req: StepClick | None = None):
    """Manual override: re-open the last completed step."""
    _session_or_404(sid)
    try:
        return sessions.undo(sid, step=req.step if req else None)
    except sessions.SessionError as e:
        raise HTTPException(409, str(e))


@app.post("/api/sessions/{sid}/feedback/{fid}/dismiss")
def dismiss_feedback(sid: str, fid: str):
    _session_or_404(sid)
    try:
        return sessions.dismiss(sid, fid)
    except sessions.SessionError as e:
        raise HTTPException(404, str(e))


@app.get("/api/sessions/{sid}/snapshots/{snap_id}")
def session_snapshot(sid: str, snap_id: str):
    try:
        data = sessions.snapshot(sid, snap_id)
    except sessions.SessionError:
        data = sessions.saved_snapshot(sid, snap_id)   # an ended run from an earlier server start
    if data is None:
        raise HTTPException(404, "snapshot not found")
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "max-age=3600"})


class Question(BaseModel):
    question: str


@app.post("/api/sessions/{sid}/ask")
def ask_coach(sid: str, req: Question):
    """Ask LabScribe: a short answer using the procedure, current step and what the camera saw."""
    s = _session_or_404(sid)
    try:
        text, model = coach.answer(s, req.question)
    except ValueError as e:
        raise HTTPException(422, str(e))
    except (ClientError, BotoCoreError) as e:
        raise aws_error(e)
    return {"answer": text, "model": model}


class Confused(BaseModel):
    yes: bool


@app.post("/api/sessions/{sid}/confused")
def confused(sid: str, req: Confused):
    """'Feeling confused?' answer. yes -> the current step is split into checked sub-steps."""
    _session_or_404(sid)
    try:
        return sessions.answer_confused(sid, req.yes)
    except sessions.SessionError as e:
        raise HTTPException(409, str(e))
    except ValueError as e:
        raise HTTPException(422, str(e))
    except (ClientError, BotoCoreError) as e:
        raise aws_error(e)


@app.post("/api/sessions/{sid}/substeps/exit")
def substeps_exit(sid: str):
    _session_or_404(sid)
    return sessions.exit_breakdown(sid)


@app.post("/api/sessions/{sid}/substeps/done")
def substep_done(sid: str, req: StepClick | None = None):
    _session_or_404(sid)
    try:
        return sessions.mark_substep_done(sid, step=req.step if req else None)
    except sessions.SessionError as e:
        raise HTTPException(409, str(e))


@app.post("/api/sessions/{sid}/end")
def end_session(sid: str):
    _session_or_404(sid)
    return sessions.public(sessions.end(sid))


# ---------- voice ----------
@app.get("/api/voice")
def speak(text: str):
    """Polly MP3 for a guidance phrase (cached). 503 -> the browser speaks it instead."""
    try:
        audio, _ = voice.mp3_for(text)
    except voice.VoiceUnavailable as e:
        raise HTTPException(503, f"voice unavailable: {e}")
    return Response(audio, media_type="audio/mpeg", headers={"Cache-Control": "max-age=86400"})


# ---------- memory (Cognee) + instructor dashboard ----------
@app.get("/api/memory/{student}")
def student_memory(student: str, request: Request):
    if not auth.can_see(_user(request), student):
        raise HTTPException(403, "that memory belongs to another student")
    return {"student": student, "memories": memory.list_memories(student)}


def _status(mems):
    mistakes = [m for m in mems if m["kind"] == "mistake"]
    if not mistakes:
        return "New"
    keys = [(m["step"], m["type"]) for m in mistakes]
    return "Repeat habit" if any(keys.count(k) > 1 for k in keys) else "Improving"


@app.get("/api/instructor/roster")
def roster():
    saved = sessions.saved_sessions()
    live = [sessions.public(s, since=10**9) for s in sessions.list_all()]
    out = []
    for u in auth.STUDENTS:
        mems = memory.list_memories(u["id"])
        runs = [s for s in live + saved if (s.get("student") or "").lower() == u["id"]]
        out.append({**u, "sessions": len(runs), "mistakes": sum(1 for m in mems if m["kind"] == "mistake"),
                    "notes": sum(1 for m in mems if m["kind"] == "note"), "status": _status(mems),
                    "memories": mems,
                    "session_list": [{k: s.get(k) for k in ("session_id", "started_at", "ended_at", "complete")}
                                     | {"title": s["procedure"]["title"],
                                        "mistakes": sum(1 for f in s.get("feedback", []) if f.get("kind") == "mistake")}
                                     for s in runs]})
    return out


INSIGHT_SYSTEM = ("You write a lab instructor's class insights. Use ONLY the facts given (counts are exact; per-student "
                  "summaries come from LabScribe's memory). Reply with exactly three lines:\n"
                  "Hardest step: <step number and name, how many students, and why>\n"
                  "Common habit: <the most common habit across students>\n"
                  "Teaching suggestion: <one concrete thing to do next class>\nNo other text. Encouraging tone.")


@app.get("/api/instructor/insights")
def class_insights():
    ids = [u["id"] for u in auth.STUDENTS]
    found = memory.class_insights(ids)
    if not found or not found.get("per_student"):
        return {"lines": [], "per_student": [], "memories": [], "by_step": []}
    # facts from data: how many students made a mistake on each step (from their Cognee memories)
    by_step = {}
    for sid in ids:
        for m in memory.list_memories(sid):
            if m["kind"] == "mistake":
                by_step.setdefault(m["step"], {"step": m["step"], "instruction": m["instruction"], "students": set(), "count": 0})
                by_step[m["step"]]["students"].add(sid)
                by_step[m["step"]]["count"] += 1
    steps = sorted(({**v, "students": sorted(v["students"])} for v in by_step.values()), key=lambda v: v["step"])
    facts = ("Mistakes by step (students / total): " + "; ".join(
        f"step {v['step']} ({v['instruction']}): {len(v['students'])} students {v['students']}, {v['count']} times" for v in steps)
        + "\nPer-student summaries from memory:\n" + "\n".join(f"- {p['text']}" for p in found["per_student"]))
    from aws_clients import bedrock
    resp = bedrock.converse(modelId=config.BEDROCK_MODEL_ID, system=[{"text": INSIGHT_SYSTEM}],
                            messages=[{"role": "user", "content": [{"text": facts}]}], inferenceConfig={"maxTokens": 300})
    text = "".join(b.get("text", "") for b in resp["output"]["message"]["content"])
    lines = [l.strip() for l in text.splitlines() if l.strip()][:3]
    return {"lines": lines, "per_student": found["per_student"], "memories": found["memories"], "by_step": steps}


class Note(BaseModel):
    student: str
    step: int
    text: str


@app.post("/api/instructor/notes")
def add_note(req: Note, request: Request):
    if req.student not in auth.USERS or auth.USERS[req.student]["role"] != "student":
        raise HTTPException(404, "unknown student")
    if not req.text.strip():
        raise HTTPException(422, "write a note first")
    proc = next((p for p in store.list_procedures() if p["title"] == "Sample Prep"), None) or (store.list_procedures() or [None])[0]
    proc = store.get_procedure(proc["procedure_id"]) if proc else None
    step = next((s for s in (proc or {}).get("steps", []) if s["number"] == req.step), None)
    if step is None:
        raise HTTPException(404, "no such step")
    sentence = memory.add_note(req.student, step, req.text[:300], _user(request)["name"])
    if sentence is None:
        raise HTTPException(503, "memory is off")
    return {"saved": sentence, "note": "Saving to the student's memory (takes about 15 seconds)."}


# ---------- settings ----------
@app.get("/api/settings")
def get_settings():
    return {"settings": settings.current(), "polly_voices": settings.POLLY_VOICES}


@app.put("/api/settings")
def put_settings(body: dict):
    try:
        return {"settings": settings.save(body)}
    except settings.SettingsError as e:
        raise HTTPException(422, str(e))


# ---------- UI ----------
@app.get("/")
def index():
    if not (APP_DIR / "index.html").exists():
        raise HTTPException(503, "UI not built: cd frontend && npm install && npm run build")
    return FileResponse(APP_DIR / "index.html")


app.mount("/app", StaticFiles(directory=APP_DIR, check_dir=False), name="app")
