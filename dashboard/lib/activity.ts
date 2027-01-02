import type { RunEvent, TrailEvent } from "./types";

export type Kind = "model" | "tool" | "person" | "problem" | "done" | "start" | "other";

/** `height` is out of 18. */
export const KINDS: Record<Kind, { label: string; color: string; height: number }> = {
  model: { label: "Model", color: "bg-model", height: 18 },
  tool: { label: "Tool", color: "bg-tool", height: 12 },
  person: { label: "Person", color: "bg-person", height: 18 },
  problem: { label: "Problem", color: "bg-problem", height: 18 },
  done: { label: "Step done", color: "bg-done", height: 14 },
  start: { label: "Step started", color: "bg-start", height: 9 },
  other: { label: "Other", color: "bg-other", height: 5 },
};

export const LEGEND: Kind[] = ["model", "tool", "person", "problem", "done"];

export const toTrail = ({ type, payload }: RunEvent): TrailEvent => ({
  type,
  step_id: typeof payload.step_id === "string" ? payload.step_id : null,
  failed: payload.error != null,
});

/** What each event is, in order. */
export function toKinds(trail: TrailEvent[]): Kind[] {
  const open = new Set<string | null>();
  return trail.map(({ type, step_id, failed }) => {
    switch (type) {
      case "StepStarted": {
        // Started again without ending means its worker was lost.
        const lost = open.has(step_id);
        open.add(step_id);
        return lost ? "problem" : "start";
      }
      case "LLMCalled":
        return "model";
      case "ToolCalled":
        return "tool";
      case "ToolResult":
        return failed ? "problem" : "tool";
      case "ApprovalRequested":
        open.delete(step_id);
        return "person";
      case "ApprovalDecided":
        return "person";
      case "StepCompleted":
        open.delete(step_id);
        return "done";
      case "StepFailed":
        open.delete(step_id);
        return "problem";
      case "RunCompleted":
        return "done";
      case "RunFailed":
        return "problem";
      default:
        return "other";
    }
  });
}
