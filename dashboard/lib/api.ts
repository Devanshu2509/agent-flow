import type {
  Json,
  Question,
  Run,
  RunEvent,
  RunListed,
  RunPage,
  Summary,
  Verdict,
  Workflow,
} from "./types";

export interface Problem {
  field: string;
  message: string;
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
    readonly problems: Problem[] = [],
  ) {
    super(message);
  }
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api${path}`, init);
  } catch {
    throw new ApiError(0, "The dashboard's server isn't answering.");
  }
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    const error = body?.error;
    throw new ApiError(response.status, error?.message ?? "Something went wrong.", error?.details);
  }
  return body as T;
}

function post<T>(path: string, body: Json = {}, headers: Record<string, string> = {}): Promise<T> {
  return call<T>(path, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...headers },
    body: JSON.stringify(body),
  });
}

export interface RunFilters {
  status?: string;
  workflow?: string;
}

export function listRuns(
  filters: RunFilters,
  cursor: string | null,
  limit = 25,
): Promise<RunPage> {
  const query = new URLSearchParams({ limit: String(limit) });
  if (filters.status) query.set("status", filters.status);
  if (filters.workflow) query.set("workflow", filters.workflow);
  if (cursor) query.set("cursor", cursor);
  return call(`/runs?${query}`);
}

export const searchRuns = (text: string) =>
  call<RunListed[]>(`/runs/search?${new URLSearchParams({ q: text, limit: "6" })}`);

export const getSummary = (workflow: string) =>
  call<Summary>(`/runs/summary${workflow ? `?${new URLSearchParams({ workflow })}` : ""}`);

export const listEvents = (id: string) => call<RunEvent[]>(`/runs/${id}/events`);
export const getRun = (id: string) => call<Run>(`/runs/${id}`);
export const cancelRun = (id: string) => post<Run>(`/runs/${id}/cancel`);
export const replayRun = (id: string) => post<Run>(`/runs/${id}/replay`);
export const listWorkflows = () => call<Workflow[]>("/workflows");

export const startRun = (workflow: string, input: Json, key: string) =>
  post<Run>("/runs", { workflow, input }, { "Idempotency-Key": key });

export const INBOX_LIMIT = 50;
export const listQuestions = () =>
  call<Question[]>(`/approvals?status=pending&limit=${INBOX_LIMIT}`);

export const decide = (id: string, decision: Verdict, by: string, comment: string) =>
  post(`/approvals/${id}`, { decision, by, comment: comment || null });
