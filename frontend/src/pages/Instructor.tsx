import { useCallback, useEffect, useState } from "react";
import { api, post, type Insights, type Memory, type Procedure, type ProcedureSummary, type RosterStudent } from "../api";
import { Icon, Notice, PageHeading } from "../ui";

// Instructor dashboard, powered by each student's Cognee memory (remembered mistakes + instructor notes).
const BADGE: Record<RosterStudent["status"], string> = { "New": "badge-new", "Improving": "badge-improving", "Repeat habit": "badge-repeat" };

export default function Instructor({ openRecord }: { openRecord: (id: string) => void }) {
  const [roster, setRoster] = useState<RosterStudent[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [steps, setSteps] = useState<Procedure["steps"]>([]);

  const load = useCallback(() => api<RosterStudent[]>("/api/instructor/roster").then(setRoster).catch((e) => setError(e.message)), []);
  useEffect(() => {
    load();
    api<ProcedureSummary[]>("/api/procedures").then(async (ps) => {
      const p = ps.find((x) => x.title === "Sample Prep") ?? ps[0];
      if (p) setSteps((await api<Procedure>(`/api/procedures/${p.procedure_id}`)).steps);
    }).catch(() => {});
  }, [load]);

  if (error) return <div className="page-container"><Notice tone="error">{error}</Notice></div>;
  const student = roster?.find((s) => s.id === selected) ?? null;
  return (
    <div className="page-container instructor-page">
      <PageHeading kicker="INSTRUCTOR VIEW" title="Your class, from LabScribe's memory"
        sub="Every mistake LabScribe flags is remembered per student (Cognee). This page reads those memories." />
      {!roster && <p className="muted">Reading each student's memory…</p>}
      {roster && !student && (
        <>
          <section className="card roster">
            <div className="section-title"><div><span>ROSTER</span><h2>Students</h2></div><small>{roster.length}</small></div>
            <table className="roster-table">
              <thead><tr><th>Student</th><th>Sessions</th><th>Remembered mistakes</th><th>Status</th><th /></tr></thead>
              <tbody>
                {roster.map((s) => (
                  <tr key={s.id} onClick={() => setSelected(s.id)}>
                    <td><span className="signin-avatar small">{s.name[0]}</span> {s.name}</td>
                    <td>{s.sessions}</td>
                    <td>{s.mistakes}</td>
                    <td><span className={`status-badge ${BADGE[s.status]}`}>{s.status}</span></td>
                    <td><button className="link-btn">Open <Icon name="chevron" size={12} /></button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>
          <div className="instructor-grid">
            <MistakesByStep roster={roster} steps={steps} />
            <ClassInsights />
          </div>
        </>
      )}
      {student && <StudentDetail s={student} steps={steps} back={() => setSelected(null)} openRecord={openRecord} reload={load} />}
    </div>
  );
}

function MistakesByStep({ roster, steps }: { roster: RosterStudent[]; steps: Procedure["steps"] }) {
  const numbers = steps.length ? steps.map((s) => s.number)
    : [...new Set(roster.flatMap((r) => r.memories.map((m) => m.step ?? 0)))].filter(Boolean).sort();
  const rows = numbers.map((n) => ({
    n, label: steps.find((s) => s.number === n)?.instruction ?? `Step ${n}`,
    students: roster.filter((r) => r.memories.some((m) => m.kind === "mistake" && m.step === n)).map((r) => r.name),
  }));
  const max = Math.max(1, roster.length);
  return (
    <section className="card by-step">
      <div className="section-title"><div><span>FROM MEMORY</span><h2>Mistakes by step</h2></div><small>students who made a mistake there</small></div>
      {rows.map((r) => (
        <div className="bar-row" key={r.n} title={r.students.join(", ") || "nobody yet"}>
          <span className="bar-label">Step {r.n}<small>{r.label}</small></span>
          <span className="bar-track"><i style={{ width: `${(r.students.length / max) * 100}%` }} /></span>
          <b>{r.students.length}</b>
        </div>
      ))}
    </section>
  );
}

function ClassInsights() {
  const [data, setData] = useState<Insights | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [show, setShow] = useState(false);
  const run = useCallback(async () => {
    setBusy(true); setError(null);
    try { setData(await api<Insights>("/api/instructor/insights")); } catch (e) { setError((e as Error).message); }
    setBusy(false);
  }, []);
  useEffect(() => { void run(); }, [run]);
  return (
    <section className="card insights">
      <div className="section-title"><div><span>COGNEE RECALL · ALL STUDENTS</span><h2>Class insights</h2></div>
        <button className="ghost small" onClick={run} disabled={busy}>{busy ? "Recalling…" : "Refresh"}</button></div>
      {busy && !data && <p className="muted">Asking LabScribe's memory about every student…</p>}
      {error && <Notice tone="error">{error}</Notice>}
      {data && !data.lines.length && !busy && <p className="muted">No remembered mistakes yet.</p>}
      {data?.lines.map((l) => {
        const [k, ...rest] = l.split(":");
        return <p className="insight-line" key={l}><strong>{k}:</strong>{rest.join(":")}</p>;
      })}
      {data && data.per_student.length > 0 && (
        <>
          <button className="link-btn" onClick={() => setShow(!show)}>{show ? "Hide" : "Show"} the memories it used ({data.per_student.length + data.memories.length})</button>
          {show && (
            <div className="used-memories">
              <small>Per-student recall (one Cognee answer per student dataset)</small>
              {data.per_student.map((p) => <p key={p.dataset + p.text}><code>{p.dataset}</code> {p.text}</p>)}
              <small>Remembered sentences (Cognee chunks)</small>
              {data.memories.map((m, i) => <p key={i}><code>{m.dataset}</code> {m.text}</p>)}
            </div>
          )}
        </>
      )}
    </section>
  );
}

function StudentDetail({ s, steps, back, openRecord, reload }: {
  s: RosterStudent; steps: Procedure["steps"]; back: () => void; openRecord: (id: string) => void; reload: () => void;
}) {
  const [step, setStep] = useState(steps[1]?.number ?? 1);
  const [text, setText] = useState("");
  const [saved, setSaved] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const byStep = new Map<number, Memory[]>();
  for (const m of s.memories) {
    const k = m.step ?? 0;
    byStep.set(k, [...(byStep.get(k) ?? []), m]);
  }
  const save = async () => {
    setError(null); setSaved(null);
    try {
      const r = await post<{ saved: string; note: string }>("/api/instructor/notes", { student: s.id, step, text });
      setSaved(`${r.note} Next time ${s.name} reaches step ${step}, the heads-up will include it.`);
      setText("");
      window.setTimeout(reload, 20000);
    } catch (e) { setError((e as Error).message); }
  };
  return (
    <>
      <button className="link-btn back" onClick={back}>← All students</button>
      <section className="card student-detail">
        <div className="section-title">
          <div><span>STUDENT</span><h2>{s.name}</h2></div>
          <span className={`status-badge ${BADGE[s.status]}`}>{s.status}</span>
        </div>
        <p className="muted">{s.sessions} session{s.sessions === 1 ? "" : "s"} · {s.mistakes} remembered mistake{s.mistakes === 1 ? "" : "s"} · {s.notes} note{s.notes === 1 ? "" : "s"} · Cognee dataset <code>student_{s.id}</code></p>
        <h3>Remembered mistakes by step</h3>
        {!s.memories.length && <p className="muted">Nothing remembered yet.</p>}
        {[...byStep.keys()].sort((a, b) => a - b).map((n) => (
          <div className="memory-step" key={n}>
            <strong>{n ? `Step ${n}` : "Other"}{n && steps.find((x) => x.number === n) ? ` · ${steps.find((x) => x.number === n)!.instruction}` : ""}</strong>
            {byStep.get(n)!.map((m, i) => (
              <p key={i} className={`memory-item ${m.kind}`}>
                {m.kind === "mistake" ? <><span className="type-chip">{m.type?.replace("_", " ")}</span> {m.detail}</>
                  : m.kind === "note" ? <><span className="type-chip note">note from {m.author}</span> {m.note}</> : m.text}
              </p>
            ))}
          </div>
        ))}
      </section>
      <section className="card note-card">
        <div className="section-title"><div><span>AGENT ACTION · SAVED TO {s.name.toUpperCase()}'S MEMORY</span><h2>Leave a note for a step</h2></div></div>
        <div className="note-form">
          <select value={step} onChange={(e) => setStep(Number(e.target.value))} aria-label="Step">
            {steps.map((x) => <option key={x.number} value={x.number}>Step {x.number}: {x.instruction}</option>)}
          </select>
          <input value={text} onChange={(e) => setText(e.target.value)} placeholder="e.g. Open the solvent before recording results" maxLength={300} />
          <button className="primary small" onClick={save} disabled={!text.trim()}>Save note</button>
        </div>
        {saved && <Notice tone="ok" onClose={() => setSaved(null)}>{saved}</Notice>}
        {error && <Notice tone="error" onClose={() => setError(null)}>{error}</Notice>}
      </section>
      <section className="card">
        <div className="section-title"><div><span>LAB RECORDS</span><h2>Sessions</h2></div><small>{s.session_list.length}</small></div>
        {!s.session_list.length && <p className="muted">No recorded sessions on this server.</p>}
        {s.session_list.map((r) => (
          <div className="saved-row" key={r.session_id}>
            <div className="saved-icon"><Icon name="records" size={16} /></div>
            <div className="saved-copy">
              <strong>{r.title}</strong>
              <small>{new Date(r.started_at).toLocaleString()} · {r.complete ? "completed" : "not finished"} · {r.mistakes} mistake{r.mistakes === 1 ? "" : "s"}</small>
            </div>
            <button className="ghost small" onClick={() => openRecord(r.session_id)}>Open record</button>
          </div>
        ))}
      </section>
    </>
  );
}
