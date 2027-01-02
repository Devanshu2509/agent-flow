import { expect, test } from "vitest";
import type { RunListed, RunStatus } from "@/lib/types";
import { eventNote, questionTitle, replyIn, runNote, runTitle } from "@/lib/words";
import { log } from "./events";

const run = (status: RunStatus, more: Partial<RunListed> = {}): RunListed => ({
  id: "r1",
  workflow: "support_triage",
  workflow_version: 2,
  status,
  current_step: "draft",
  created_at: "",
  updated_at: "",
  input: { email: "asha@example.com", subject: "Refund" },
  output: null,
  error: null,
  cost_usd: 0,
  trail: [],
  ...more,
});

test("a run is named after what it is about", () => {
  expect(runTitle(run("running"))).toBe("Refund");
  expect(runTitle(run("running", { input: { email: "a@b.c", subject: " " } }))).toBe(
    "Request from a@b.c",
  );
  expect(runTitle(run("running", { input: { email: 7 } }))).toBe("Support triage");
});

test.each([
  [run("pending"), "Waiting for a worker"],
  [run("running"), "Drafting a reply"],
  [run("running", { workflow: "research", current_step: "read_pages" }), "Working on Read pages"],
  [run("waiting"), "Reply is ready for you to check"],
  [run("completed", { output: { handoff: null } }), "Replied to asha@example.com"],
  [run("completed", { output: { handoff: "the reply was rejected" } }), "Handed over to a person"],
  [run("completed", { workflow: "research", output: null }), "Completed"],
  [run("cancelled"), "Cancelled during Draft"],
])("notes, case %#", (each, note) => expect(runNote(each)).toBe(note));

test("a failed run counts only the tries since it was continued", () => {
  const failed = { type: "StepFailed", step_id: "draft", failed: true };
  const trail = [failed, { type: "RunResumed", step_id: null, failed: false }, failed, failed];
  expect(runNote(run("failed", { error: "no", trail }))).toBe("Draft failed 2 times: no");
});

test("a question without a reply in it falls back to its prompt", () => {
  const question = {
    id: "q",
    run_id: "r",
    prompt: "Delete it?",
    context: { to: 5 },
    created_at: "",
    expires_at: null,
  };
  expect(replyIn(question)).toBeNull();
  expect(questionTitle(question)).toBe("Delete it?");
});

test("events read as short sentences", () => {
  const notes = log(
    [0, "StepScheduled", { step_id: "open_ticket", attempt: 2 }],
    [0, "LLMCalled", { tool_calls: [{ name: "search_docs" }] }],
    [0, "ApprovalDecided", { status: "approved", by: "Asha" }],
    [0, "SomethingNew"],
  ).map((event) => eventNote(event));
  expect(notes).toEqual([
    "Open ticket queued for another try",
    "Model asked for search_docs",
    "Approved by Asha",
    "SomethingNew",
  ]);
});
