// Typed client for the LabScribe FastAPI backend. Same origin in production (served
// by FastAPI); in `npm run dev` Vite proxies /api to :8000.

export interface Health {
  ok: boolean;
  app: string;
  mock_mode: boolean;
  region: string;
  model: string;
  vision_model: string;
  scribe: { interval: number; frame_gap: number; max_width: number };
  missing_settings: string[];
}
export interface Step {
  number: number;
  section?: string;
  camera_checkable?: boolean;
  instruction: string;
  expected_action: string;
  visual_cues: string[];
  safety_critical: boolean;
  required_ppe: string[];
}
export interface ProcedureSummary {
  procedure_id: string;
  title: string;
  step_count: number;
  safety_step_count: number;
  approved_at: string;
  created_at: string;
}
export interface Procedure extends ProcedureSummary {
  steps: Step[];
  source_key: string;
}
export interface ManualDraft {
  source_key: string;
  filename: string;
  extraction: string;
  text_chars: number;
  text_preview: string;
  generated_by: string | null;
  warnings: string[];
  title: string;
  steps: Step[];
}
export interface ScribeLine {
  time: string;
  elapsed: number;
  action: string;
  objects: string[];
  model: string;
  ms: number;
  repeat: number;
  focus?: [number, number, number, number] | null;
  boxes?: { name: string; box: [number, number, number, number] }[]; // scribe's named objects, for the grid labels
  frame_id?: string | null;
  last_time?: string;
  last_elapsed?: number;
}
export interface StepState {
  number: number;
  status: "done" | "current" | "upcoming";
  started_elapsed: number | null;
  done_at: string | null;
  done_elapsed: number | null;
  evidence: string;
  method: "auto" | "manual" | null;
  snapshot_id: string | null;
}
export interface FeedbackItem {
  id: string;
  kind: "mistake" | "possible_skip";
  step: number;
  time: string;
  elapsed: number;
  mistake_type: string;
  what_went_wrong: string;
  how_to_fix: string;
  evidence: string;
  snapshot_id: string | null;
  dismissed: boolean;
  corrected: boolean | null;
}
export interface MatchCheck {
  status: string;
  confidence: number;
  evidence: string;
  mistake: boolean;
  step: number;
  time: string;
}
export interface SessionEvent {
  type: "step_done" | "complete" | "mistake" | "possible_skip" | "undo" | "tip" | "confused_offer" | "breakdown" | "substep_done"
    | "heads_up";
  voice: string;
  step?: number;
  feedback_id?: string;
  memory?: string[];        // heads_up: the remembered sentence(s) from Cognee that caused it
  safety?: string | null;   // heads_up: a safety note from the lab dataset, if one applies
  delay_ms?: number;        // confused_offer: show it this long after it arrives
  note?: string | null;     // heads_up: "Note from Dr. Lee: ..." (instructor note saved in the student's memory)
}
export interface HeadsUp { step: number; voice: string; memory: string[]; safety: string | null; time: string }
export interface ScribeResult {
  line?: ScribeLine;
  new_line?: boolean;
  skipped?: boolean;
  error?: string;
  state?: LabSession;
}
export interface LabSession {
  session_id: string;
  student?: string;          // Cognee memory is per student
  heads_ups?: HeadsUp[];
  procedure_id: string;
  procedure: { title: string; steps: Step[] };
  started_at: string;
  ended_at: string | null;
  transcript: ScribeLine[];
  line_count: number;
  elapsed: number;
  ticks: number;
  skipped: number;
  errors: number;
  last_error: string | null;
  current: number;
  steps_state: StepState[];
  feedback: FeedbackItem[];
  last_check: (MatchCheck & { confirmed?: boolean }) | null;
  completed_at: string | null;
  complete: boolean;
  active: boolean;
  coach_tip: { step: number; text: string; time: string } | null;
  focus_terms?: { action: string; objects: string[] }; // the current (sub-)step's key action + objects
  confused: Record<string, "offered" | "declined" | "accepted">;
  breakdown: {
    step: number;
    current: number;
    items: { instruction: string; expected_action: string; done: boolean; done_elapsed: number | null; evidence: string; method?: string }[];
  } | null;
  checks: { elapsed: number; step: number; status: string; confidence: number; mistake: boolean; evidence: string; tip: string }[];
  streaks: { done: number; skip: number; mistake: number };
  events?: SessionEvent[];
}
export interface Settings {
  polly_voice: string;
  min_person_area: number;
}
export interface SettingsResponse {
  settings: Settings;
  polly_voices: Record<string, string>;
}

export async function api<T>(path: string, options?: RequestInit): Promise<T> {
  const res = await fetch(path, options);
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {
      /* not JSON */
    }
    throw new Error(detail || `HTTP ${res.status}`);
  }
  return res.json() as Promise<T>;
}

export const post = <T>(path: string, body?: unknown, method = "POST") =>
  api<T>(path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });

// ---------- demo sign-in + instructor dashboard ----------
export interface User { id: string; name: string; role: "student" | "instructor" }
export interface Memory {
  kind: "mistake" | "note" | "other";
  step: number | null;
  text: string;
  type?: string;
  instruction?: string;
  detail?: string;
  author?: string;
  note?: string;
  created_at?: string;
}
export interface RosterSession { session_id: string; started_at: string; ended_at: string | null; complete: boolean; title: string; mistakes: number }
export interface RosterStudent extends User {
  sessions: number;
  mistakes: number;
  notes: number;
  status: "New" | "Improving" | "Repeat habit";
  memories: Memory[];
  session_list: RosterSession[];
}
export interface Insights {
  lines: string[];
  per_student: { dataset: string; text: string }[];
  memories: { dataset: string; text: string }[];
  by_step: { step: number; instruction: string; students: string[]; count: number }[];
}
