import { useEffect, useState } from "react";
import { api, post, type User } from "../api";

// Demo sign-in: pick an account (no passwords). A real deployment would use school SSO.
export default function SignIn({ onSignedIn }: { onSignedIn: (u: User) => void }) {
  const [users, setUsers] = useState<User[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { api<User[]>("/api/auth/users").then(setUsers).catch((e) => setError((e as Error).message)); }, []);
  const pick = async (u: User) => {
    setBusy(u.id);
    try {
      const r = await post<{ user: User }>("/api/auth/signin", { user_id: u.id });
      onSignedIn(r.user);
    } catch (e) {
      setError((e as Error).message);
      setBusy(null);
    }
  };
  const students = users.filter((u) => u.role === "student");
  const staff = users.filter((u) => u.role === "instructor");
  return (
    <div className="signin-page">
      <div className="signin-card">
        <div className="signin-brand"><span>🧪</span> LabScribe</div>
        <h1>Sign in to LabScribe</h1>
        <p className="signin-sub">Your AI lab partner remembers your past mistakes and warns you before they happen again.</p>
        <h2>Students</h2>
        <div className="signin-list">
          {students.map((u) => (
            <button key={u.id} onClick={() => pick(u)} disabled={!!busy}>
              <span className="signin-avatar">{u.name[0]}</span>
              <span><strong>{u.name}</strong><small>Student</small></span>
              {busy === u.id && <em>Signing in…</em>}
            </button>
          ))}
        </div>
        <h2>Instructor</h2>
        <div className="signin-list">
          {staff.map((u) => (
            <button key={u.id} onClick={() => pick(u)} disabled={!!busy}>
              <span className="signin-avatar instructor">{u.name.replace("Dr. ", "")[0]}</span>
              <span><strong>{u.name}</strong><small>Instructor · sees the whole class</small></span>
              {busy === u.id && <em>Signing in…</em>}
            </button>
          ))}
        </div>
        {error && <p className="signin-error">{error}</p>}
        <p className="signin-note">Demo sign-in. A real deployment would use school SSO.</p>
      </div>
    </div>
  );
}
