"""Cognee memory: each student's past mistakes, recalled across sessions and server restarts.

- remember_mistake(student, step, fb): when a mistake card is created, store one sentence like
  "Student ashwini made a wrong_order mistake on step 3 (Pour water): added dye before water."
  in that student's own dataset (student_<name>), so students never see each other's history.
- heads_up(student, step, on_result): when a new step starts, ONE background recall of
  "What mistakes has <student> made on step N before, and what safety notes apply?" over the
  student's dataset and the shared "lab" dataset (lab manual + safety notes, loaded by memory_app.py).
  If the student's memory has a relevant past mistake, on_result gets the spoken heads-up, the
  remembered sentence(s) behind it, and any safety note.
- ask(student, question): blocking recall for "Ask LabScribe" ("what did I get wrong last time?").

Cognee is async and slow-ish (remember ~12 s, recall 1-8 s), so everything runs on ONE background
thread with its own event loop: the scribe loop never waits on memory. A memory failure is logged
and ignored - LabScribe keeps working without it. MEMORY=false in .env turns it off.
Storage: SYSTEM_ROOT_DIRECTORY / DATA_ROOT_DIRECTORY from .env (gitignored, survives restarts).
"""
import asyncio
import os
import re
import threading
import time
from urllib.parse import unquote

# Cognee's per-conversation "session memory" would mix earlier questions (from any student) into
# every answer's context. LabScribe keeps its own sessions, so use the permanent graph only.
os.environ.setdefault("CACHING", "false")

import config  # noqa: E402  (loads .env)

ENABLED = config._env("MEMORY", "true").lower() == "true" and not config.MOCK_MODE
LAB_DATASET = "lab"
ASK_TIMEOUT_SECONDS = 15
NONE = "NONE"

HEADS_UP_PROMPT = (
    "You warn a lab student about their OWN past mistakes before they start a step. Use only the context.\n"
    "- If the context records a past mistake by this student on the step asked about, reply with ONE short spoken "
    "sentence that starts with 'Heads up, last time you' and says what they did wrong.\n"
    "- Else, if the context has a safety note that clearly applies to this exact step, reply with ONE short "
    "sentence that starts with 'Safety note:'.\n"
    f"- Otherwise reply exactly {NONE}.\n"
    "No evidence list, no extra text.")

ASK_PROMPT = (
    "You are LabScribe's memory of a student's past lab sessions. Answer in 1-2 short plain sentences using only "
    "the context. If the context has nothing about the question, reply exactly " + NONE + ".")

_loop = None
_ready = threading.Event()
_cognee = None
_known = set()  # student datasets that exist (recalling a dataset that doesn't exist yet raises)


def dataset_for(student):
    slug = re.sub(r"[^a-z0-9]+", "_", (student or "").strip().lower()).strip("_")[:40]
    return f"student_{slug}" if slug else None


def _clean(text):
    """Cognee answers end with an 'Evidence:' list; keep the answer only."""
    text = re.split(r"\n\s*Evidence:", str(text or ""), maxsplit=1)[0]
    return re.sub(r"\s+", " ", text).strip().strip('"')


def _texts(results):
    return [_clean(getattr(r, "text", r)) for r in results or []]


def _start():
    global _loop
    if _loop is not None or not ENABLED:
        return
    _loop = asyncio.new_event_loop()

    def run():
        global _cognee
        asyncio.set_event_loop(_loop)
        try:
            import cognee  # slow import (~3-5 s): done here, not on a request

            _cognee = cognee
        except Exception as e:
            print(f"[memory] Cognee unavailable, running without memory: {e}")
        _ready.set()
        _loop.run_forever()

    threading.Thread(target=run, name="cognee-memory", daemon=True).start()


def _submit(coro_fn, *args):
    """Run coro_fn(*args) on the memory thread. Returns a concurrent Future, or None if memory is off."""
    _start()
    if not ENABLED or _loop is None:
        return None

    async def guarded():
        await asyncio.get_running_loop().run_in_executor(None, _ready.wait)
        if _cognee is None:
            return None
        return await coro_fn(*args)

    return asyncio.run_coroutine_threadsafe(guarded(), _loop)


def warm_up():
    """Start the memory thread (and the Cognee import) when the server starts."""
    _start()


def _log_errors(future, what):
    def done(f):
        e = f.exception()
        if e:
            print(f"[memory] {what} failed: {type(e).__name__}: {str(e)[:200]}")
    if future:
        future.add_done_callback(done)
    return future


async def _datasets(student):
    """The student's dataset (if it exists) + the shared lab dataset."""
    ds = dataset_for(student)
    if ds and ds not in _known:
        try:
            names = {d.name for d in await _cognee.datasets.list_datasets()}
            _known.update(n for n in names if n.startswith("student_"))
        except Exception:
            pass
    return ([ds] if ds and ds in _known else []) + [LAB_DATASET]


# ---------------- write: mistakes ----------------
def mistake_sentence(student, step, fb):
    what = re.sub(r"\s+", " ", f"{fb.get('what_went_wrong') or ''} {fb.get('how_to_fix') or ''}").strip()
    return (f"Student {student.strip()} made a {fb.get('mistake_type') or 'mistake'} mistake on step {step['number']} "
            f"({step['instruction'].rstrip('.')}): {what or fb.get('evidence') or 'no details'}")


def remember_mistake(student, step, fb):
    """Fire and forget: store the mistake in the student's dataset."""
    ds = dataset_for(student)
    if not ds:
        return None
    sentence = mistake_sentence(student, step, fb)

    async def go():
        t = time.time()
        await _cognee.remember(sentence, dataset_name=ds, self_improvement=False)
        _known.add(ds)
        print(f"[memory] remembered for {ds} in {time.time() - t:.1f}s: {sentence[:120]}")
        return sentence

    return _log_errors(_submit(go), "remember")


# ---------------- read: heads-up at step start ----------------
def heads_up(student, step, on_result):
    """ONE background recall when a step starts. on_result(dict) is called (on the memory thread) only when
    the student's own memory has a relevant past mistake: {step, voice, memory: [sentences], safety}."""
    ds = dataset_for(student)
    if not ds:
        return None
    n, instruction = step["number"], step["instruction"].rstrip(".")

    async def go():
        datasets = await _datasets(student)
        if ds not in datasets:  # no history for this student yet
            return None
        notes = [m for m in await _list(ds) if m["kind"] == "note" and m["step"] == n]
        t = time.time()
        query = (f"What mistakes has {student.strip()} made on step {n} ({instruction}) before, "
                 f"and what safety notes apply?")
        results = await _cognee.recall(query, datasets=datasets, system_prompt=HEADS_UP_PROMPT)
        mine = safety = None
        for r in results or []:
            text = _clean(getattr(r, "text", r))
            if not text or text.upper().startswith(NONE):
                continue
            if getattr(r, "dataset_name", None) == ds and text.lower().startswith("heads up"):
                mine = text
            elif text.lower().startswith("safety note"):
                safety = text
        print(f"[memory] heads-up recall step {n} for {ds} in {time.time() - t:.1f}s: {mine or 'nothing relevant'}"
              f"{f' + {len(notes)} instructor note(s)' if notes else ''}")
        note = f"Note from {notes[-1]['author']}: {notes[-1]['note']}" if notes else None
        if not mine and not note:
            return None
        if not mine:
            result = {"step": n, "voice": f"Heads up for step {n}.", "memory": [notes[-1]["text"]], "safety": safety, "note": note}
            on_result(result)
            return result
        # the remembered sentence(s) behind it, shown in the chat so the student sees WHY
        from cognee.modules.search.types import SearchType

        chunks = await _cognee.recall(f"{student} mistake on step {n} ({instruction})", query_type=SearchType.CHUNKS,
                                      datasets=[ds], top_k=5)
        memory = [c for c in _texts(chunks) if re.search(rf"\bstep {n}\b", c)][:2]
        result = {"step": n, "voice": mine, "memory": memory, "safety": safety, "note": note}
        on_result(result)
        return result

    return _log_errors(_submit(go), "heads-up recall")


# ---------------- read: Ask LabScribe ----------------
def ask(student, question):
    """Blocking (with a timeout): what LabScribe's memory says about the question, or None."""
    if not ENABLED:
        return None

    async def go():
        datasets = await _datasets(student)
        q = f"{student.strip()} asks: {question}" if student else question
        return [t for t in _texts(await _cognee.recall(q, datasets=datasets, system_prompt=ASK_PROMPT))
                if t and not t.upper().startswith(NONE)]

    future = _submit(go)
    if future is None:
        return None
    try:
        found = future.result(timeout=ASK_TIMEOUT_SECONDS)
    except Exception as e:
        print(f"[memory] ask failed: {type(e).__name__}: {str(e)[:200]}")
        return None
    return " ".join(found) if found else None


# ---------------- instructor: list, notes, class insights ----------------
_MISTAKE_RE = re.compile(r"^Student (.+?) made an? (\S+) mistake on step (\d+) \((.*?)\): (.*)$", re.S)
_NOTE_RE = re.compile(r"^Instructor note from (.+?) to (.+?) for step (\d+) \((.*?)\): (.*)$", re.S)
LIST_TIMEOUT_SECONDS = 20
INSIGHTS_TIMEOUT_SECONDS = 60
INSIGHTS_PROMPT = (
    "You help a lab instructor. The context is LabScribe's memory of ONE student's past lab mistakes and instructor "
    "notes. Using ONLY the context, reply with ONE line: the student's name, which step numbers they got wrong, what "
    "they did, and whether it repeated. If the context has no mistakes, reply exactly " + NONE + ".")


def _parse(text):
    text = re.sub(r"\s+", " ", text).strip()
    m = _MISTAKE_RE.match(text)
    if m:
        return {"kind": "mistake", "student": m.group(1), "type": m.group(2), "step": int(m.group(3)),
                "instruction": m.group(4), "detail": m.group(5), "text": text}
    m = _NOTE_RE.match(text)
    if m:
        return {"kind": "note", "author": m.group(1), "student": m.group(2), "step": int(m.group(3)),
                "instruction": m.group(4), "note": m.group(5), "text": text}
    return {"kind": "other", "step": None, "text": text}


async def _list(ds):
    """Every sentence stored in a Cognee dataset, oldest first (Cognee's own record of what was remembered)."""
    found = [d for d in await _cognee.datasets.list_datasets() if d.name == ds]
    if not found:
        return []
    out = []
    for item in await _cognee.datasets.list_data(found[0].id):
        loc = str(getattr(item, "raw_data_location", "") or "")
        path = unquote(loc[7:]) if loc.startswith("file://") else unquote(loc)
        try:
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
        except OSError:
            continue
        m = _parse(text)
        m["created_at"] = str(getattr(item, "created_at", "") or "")
        out.append(m)
    return sorted(out, key=lambda m: m["created_at"])


def _blocking(go, timeout, what):
    future = _submit(go)
    if future is None:
        return None
    try:
        return future.result(timeout=timeout)
    except Exception as e:
        print(f"[memory] {what} failed: {type(e).__name__}: {str(e)[:200]}")
        return None


def list_memories(student):
    """The student's remembered mistakes + instructor notes (from their Cognee dataset). [] if none / memory off."""
    ds = dataset_for(student)
    if not ds or not ENABLED:
        return []

    async def go():
        return await _list(ds)
    return _blocking(go, LIST_TIMEOUT_SECONDS, "list") or []


def add_note(student, step, text, author):
    """Instructor action: save a note for one step into the student's own memory (background, ~15 s).
    The next heads-up for that step says "Note from <author>: <text>"."""
    ds = dataset_for(student)
    if not ds or not ENABLED:
        return None
    sentence = (f"Instructor note from {author} to {student.strip()} for step {step['number']} "
                f"({step['instruction'].rstrip('.')}): {re.sub(chr(10), ' ', text).strip()}")

    async def go():
        t = time.time()
        await _cognee.remember(sentence, dataset_name=ds, self_improvement=False)
        _known.add(ds)
        print(f"[memory] note saved for {ds} in {time.time() - t:.1f}s: {sentence[:120]}")
        return sentence

    _log_errors(_submit(go), "note")
    return sentence


def class_insights(students):
    """ONE recall across every student's dataset: hardest step, common habit, a teaching suggestion, plus the
    remembered sentences it was based on. None if memory is off or nothing is remembered."""
    if not ENABLED:
        return None

    async def go():
        names = {d.name for d in await _cognee.datasets.list_datasets()}
        datasets = [dataset_for(s) for s in students if dataset_for(s) in names]
        if not datasets:
            return {"answer": "", "memories": [], "datasets": []}
        from cognee.modules.search.types import SearchType

        q = "Which steps did this student get wrong, what did they do, and did it happen more than once?"
        answers = await _cognee.recall(q, datasets=datasets, system_prompt=INSIGHTS_PROMPT)
        chunks = await _cognee.recall("student made a mistake on step", query_type=SearchType.CHUNKS,
                                      datasets=datasets, top_k=10)
        # Cognee answers once per dataset: one summary per student (the class view is written from these + counts)
        per_student = [{"dataset": getattr(a, "dataset_name", ""), "text": _clean(getattr(a, "text", a))} for a in answers or []]
        memories = [{"dataset": getattr(c, "dataset_name", ""), "text": _clean(getattr(c, "text", c))} for c in chunks or []]
        return {"per_student": [p for p in per_student if p["text"] and not p["text"].upper().startswith(NONE)],
                "memories": [m for m in memories if m["text"]], "datasets": datasets}

    return _blocking(go, INSIGHTS_TIMEOUT_SECONDS, "class insights")
