export type Json = Record<string, unknown>;

export type RunStatus = "pending" | "running" | "waiting" | "completed" | "failed" | "cancelled";
export type StepStatus = "scheduled" | "running" | "waiting" | "completed" | "failed" | "cancelled";

export interface RunBrief {
  id: string;
  workflow: string;
  workflow_version: number;
  status: RunStatus;
  current_step: string | null;
  created_at: string;
  updated_at: string;
}

export interface Step {
  id: string;
  status: StepStatus;
  attempt: number;
  started_at: string | null;
  finished_at: string | null;
  error: string | null;
  output: Json | null;
}

export interface Run extends RunBrief {
  input: Json;
  output: Json | null;
  error: string | null;
  steps: Step[];
  tokens_in: number;
  tokens_out: number;
  cost_usd: number | null;
}

/** An event without its payload, which is enough to draw it. */
export interface TrailEvent {
  type: string;
  step_id: string | null;
  failed: boolean;
}

/** A run in a list. Long texts in its input and output are cut short. */
export interface RunListed extends RunBrief {
  input: Json;
  output: Json | null;
  error: string | null;
  cost_usd: number | null;
  trail: TrailEvent[];
}

export interface RunPage {
  runs: RunListed[];
  next_cursor: string | null;
}

export interface Summary {
  last_day: {
    started: number;
    completed: number;
    typical_seconds: number | null;
    cost_usd: number | null;
    hourly: number[];
  };
  by_status: Partial<Record<RunStatus, number>>;
  by_workflow: Record<string, number>;
}

export interface RunEvent {
  seq: number;
  type: string;
  payload: Json;
  created_at: string;
}

export interface Workflow {
  name: string;
  version: number;
  steps: string[];
  input_schema: Json | null;
}

export interface Question {
  id: string;
  run_id: string;
  prompt: string;
  context: Json;
  created_at: string;
  expires_at: string | null;
}

export type Verdict = "approved" | "rejected";

const OVER: ReadonlySet<string> = new Set(["completed", "failed", "cancelled"]);
const ENDINGS: ReadonlySet<string> = new Set(["RunCompleted", "RunFailed", "RunCancelled"]);

export const isOver = (status: RunStatus) => OVER.has(status);
export const isEnding = (event: RunEvent) => ENDINGS.has(event.type);
