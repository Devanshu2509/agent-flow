import { title } from "./format";
import { isEnding, type RunEvent, type StepStatus } from "./types";

export interface Moment {
  step: string | null;
  steps: Map<string, StepStatus>;
  cost: number | null;
  /** What a new worker would do if this one died right now. Null when no worker is needed. */
  afterCrash: string | null;
}

/** How the run stood right after the last of these events. */
export function momentAt(events: RunEvent[]): Moment {
  const steps = new Map<string, StepStatus>();
  let step: string | null = null;
  let cost: number | null = 0;
  let saved = 0;
  for (const { type, payload } of events) {
    if (typeof payload.step_id === "string") step = payload.step_id;
    const set = (status: StepStatus) => step && steps.set(step, status);
    switch (type) {
      case "StepScheduled":
        // A retry or an answer runs the same step again, and that keeps what it saved.
        if (!steps.has(step!)) saved = 0;
        set("scheduled");
        break;
      case "StepStarted":
        set("running");
        break;
      case "LLMCalled": {
        const price = payload.cost_usd as number | null | undefined;
        cost = cost === null || price == null ? null : cost + price;
        saved += 1;
        break;
      }
      case "ToolResult":
      case "MarkerRecorded":
        saved += 1;
        break;
      case "ApprovalRequested":
        set("waiting");
        break;
      case "StepCompleted":
        set("completed");
        break;
      case "StepFailed":
        set("failed");
        break;
      case "RunCancelled":
        set("cancelled");
        break;
    }
  }
  return { step, steps, cost, afterCrash: afterCrash(events.at(-1), step, steps, saved) };
}

function afterCrash(
  last: RunEvent | undefined,
  step: string | null,
  steps: Map<string, StepStatus>,
  saved: number,
): string | null {
  if (!last || !step || isEnding(last)) return null;
  const status = steps.get(step);
  if (status === "waiting") return "Nothing is lost. It waits without a worker.";
  if (status !== "running" && status !== "scheduled") return null;
  const name = title(step);
  if (!saved) return `Another worker starts ${name}`;
  return `Another worker starts ${name} and reuses ${saved} saved ${saved === 1 ? "result" : "results"}`;
}
