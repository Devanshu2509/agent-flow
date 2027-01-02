import { title } from "./format";
import type { Json, Question, RunEvent, RunListed } from "./types";

const DOING: Record<string, Record<string, string>> = {
  support_triage: {
    lookup: "Looking up the customer",
    draft: "Drafting a reply",
    review: "Checking the reply",
    open_ticket: "Opening a ticket",
    reply: "Sending the reply",
  },
  ticket_intake: {
    receive: "Taking in the request",
    lookup: "Looking up the customer",
    route: "Opening a ticket",
    acknowledge: "Telling the customer",
  },
};

const text = (value: unknown) => (typeof value === "string" ? value.trim() : "");

export function runTitle({ workflow, input }: { workflow: string; input: Json }): string {
  const email = text(input.email);
  return text(input.subject) || (email && `Request from ${email}`) || title(workflow);
}

/** One line on how a run is doing. */
export function runNote(run: RunListed): string {
  const step = run.current_step;
  switch (run.status) {
    case "pending":
      return "Waiting for a worker";
    case "running":
      return step ? (DOING[run.workflow]?.[step] ?? `Working on ${title(step)}`) : "Running";
    case "waiting":
      return run.workflow === "support_triage"
        ? "Reply is ready for you to check"
        : "Waiting for an answer";
    case "failed": {
      const since = run.trail.findLastIndex(({ type }) => type === "RunResumed") + 1;
      const times = run.trail
        .slice(since)
        .filter((event) => event.type === "StepFailed" && event.step_id === step).length;
      const what = `${step ? title(step) : "The run"} failed${times > 1 ? ` ${times} times` : ""}`;
      return run.error ? `${what}: ${run.error}` : what;
    }
    case "cancelled":
      return step ? `Cancelled during ${title(step)}` : "Cancelled";
    case "completed":
      return outcome(run);
  }
}

function outcome({ workflow, input, output }: RunListed): string {
  if (workflow === "support_triage" && output) {
    return output.handoff ? "Handed over to a person" : `Replied to ${text(input.email)}`;
  }
  const queue = text(output?.queue);
  return queue ? `Ticket opened in the ${queue} queue` : "Completed";
}

/** The reply a question is about, when it is about sending one. */
export function replyIn({ context }: Question): { to: string; subject: string; reply: string } | null {
  const [to, subject, reply] = [text(context.to), text(context.subject), text(context.reply)];
  return to && reply ? { to, subject, reply } : null;
}

export const questionTitle = (question: Question) =>
  text(question.context.subject) || question.prompt;

export const yesLabel = (question: Question) => (replyIn(question) ? "Approve and send" : "Approve");

/** What an event means, in a few words. */
export function eventNote({ type, payload }: RunEvent, lost = false): string {
  const step = title(text(payload.step_id));
  const tool = text(payload.tool);
  switch (type) {
    case "RunCreated":
      return "Run created";
    case "StepScheduled":
      return Number(payload.attempt) > 1 ? `${step} queued for another try` : `${step} queued`;
    case "StepStarted":
      return lost ? "Worker lost, another took over" : `${step} started`;
    case "LLMCalled": {
      const wanted = (payload.tool_calls as { name: string }[] | undefined) ?? [];
      return wanted.length
        ? `Model asked for ${wanted.map(({ name }) => name).join(", ")}`
        : "Model answered";
    }
    case "MarkerRecorded":
      return payload.kind === "now" ? "Saved the time" : `Saved a ${text(payload.kind) || "value"}`;
    case "ToolCalled":
      return `${tool} called`;
    case "ToolResult":
      return payload.error == null ? `${tool} finished` : `${tool} failed`;
    case "ApprovalRequested":
      return "Asked a person";
    case "ApprovalDecided":
      return decision(payload);
    case "StepCompleted":
      return `${step} done`;
    case "StepFailed":
      return `${step} failed`;
    case "RunCompleted":
      return "Run completed";
    case "RunFailed":
      return "Run failed";
    case "RunCancelled":
      return "Run cancelled";
    case "RunResumed":
      return "Run continued";
    default:
      return type;
  }
}

export function decision(payload: Json): string {
  const by = payload.by ? ` by ${payload.by}` : "";
  return title(text(payload.status) || "decided") + by;
}

