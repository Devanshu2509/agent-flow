// @vitest-environment jsdom
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { Approvals } from "@/components/Approvals";
import { Home } from "@/components/Home";
import { Providers } from "@/components/Providers";
import { QuickSearch } from "@/components/QuickSearch";
import { RunView } from "@/components/RunView";
import { StartRun } from "@/components/StartRun";
import type { RunEvent } from "@/lib/types";
import { log, START } from "./events";

const push = vi.fn();
let query = "";
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push, replace: push }),
  useSearchParams: () => new URLSearchParams(query),
}));

type Answer = [number, unknown];
let sent: { path: string; body: unknown; key: string | null }[];
let answers: Record<string, () => Answer | Promise<Answer>>;

beforeEach(() => {
  sent = [];
  query = "";
  push.mockReset();
  localStorage.clear();
  vi.stubGlobal("fetch", async (path: string, init: RequestInit = {}) => {
    const method = init.method ?? "GET";
    if (method === "POST") {
      const key = new Headers(init.headers).get("Idempotency-Key");
      sent.push({ path, body: JSON.parse(String(init.body)), key });
    }
    const answer = answers[`${method} ${path.split("?")[0]}`];
    if (!answer) return Response.json(refusal(`no answer for ${path}`), { status: 404 });
    const [status, body] = await answer();
    return Response.json(body, { status });
  });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const refusal = (message: string, details: unknown[] = []) => ({
  error: { code: "x", message, details },
});

const ask = (id: string, subject: string, to = "asha@example.com") => ({
  id,
  run_id: `run-${id}`,
  prompt: "Send this reply?",
  context: { to, subject, reply: "Line one\n<img src=x onerror=alert(1)>", ticket: "Help", sources: [] },
  created_at: new Date(START).toISOString(),
  expires_at: null,
});

const approve = () => screen.findByRole("button", { name: /Approve and send/ });
const enabled = async () =>
  waitFor(async () => expect(await approve()).toHaveProperty("disabled", false), { timeout: 2000 });

test("the first answer asks for a name, signs with it and remembers it", async () => {
  const user = userEvent.setup();
  let open = [ask("q1", "Refund")];
  answers = {
    "GET /api/approvals": () => [200, open],
    "POST /api/approvals/q1": () => {
      open = [];
      return [200, {}];
    },
  };
  const { container } = render(<Approvals />, { wrapper: Providers });
  await user.type(await screen.findByLabelText("Comment"), "Looks right");
  await user.click(await approve());
  expect(sent).toEqual([]);
  expect(container.querySelector("img")).toBeNull();

  await user.type(screen.getByLabelText("Your name"), " Asha {Enter}");
  await screen.findByText("Nothing needs an answer");
  expect(sent).toEqual([
    {
      path: "/api/approvals/q1",
      body: { decision: "approved", by: "Asha", comment: "Looks right" },
      key: null,
    },
  ]);
  expect(screen.getByRole("link", { name: /Watch the run/ }).getAttribute("href")).toBe(
    "/runs/run-q1",
  );
  expect(localStorage.getItem("agentflow.name")).toBe("Asha");
});

test("a double click answers one question, not the next one too", async () => {
  const user = userEvent.setup();
  localStorage.setItem("agentflow.name", "Asha");
  answers = {
    "GET /api/approvals": () => [200, [ask("q1", "Refund"), ask("q2", "Invoice")]],
    "POST /api/approvals/q1": () => [200, {}],
    "POST /api/approvals/q2": () => [200, {}],
  };
  render(<Approvals />, { wrapper: Providers });
  await user.dblClick(await approve());
  await screen.findByRole("heading", { name: "Invoice" });
  await user.click(await approve());
  await user.keyboard("{Control>}{Enter}{/Control}");
  expect(sent.map(({ path }) => path)).toEqual(["/api/approvals/q1"]);

  await enabled();
  await user.keyboard("{Control>}{Enter}{/Control}");
  await waitFor(() => expect(sent).toHaveLength(2));
  expect(sent[1]!.path).toBe("/api/approvals/q2");
});

test("moves between questions by keyboard, but not while typing", async () => {
  const user = userEvent.setup();
  query = "q=q2";
  answers = {
    "GET /api/approvals": () => [200, [ask("q1", "Refund"), ask("q2", "Invoice")]],
  };
  render(<Approvals />, { wrapper: Providers });
  await screen.findByRole("heading", { name: "Invoice" });
  await user.type(screen.getByLabelText("Comment"), "k");
  expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Invoice");
  await user.tab();
  await user.keyboard("k");
  expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Refund");
  expect(screen.getByLabelText("Comment")).toHaveProperty("value", "");
});

test("a question someone else answered is not swapped for another one", async () => {
  const user = userEvent.setup();
  localStorage.setItem("agentflow.name", "Asha");
  let open = [ask("q1", "Refund"), ask("q2", "Invoice")];
  answers = {
    "GET /api/approvals": () => [200, open],
    "POST /api/approvals/q1": () => {
      open = open.slice(1);
      return [409, refusal("this was already approved")];
    },
  };
  render(<Approvals />, { wrapper: Providers });
  await user.click(await screen.findByRole("button", { name: "Reject" }));
  expect((await screen.findByRole("alert")).textContent).toContain("this was already approved");
  await screen.findByText("This one no longer needs an answer");
  await user.click(screen.getByRole("button", { name: "Show the next one" }));
  expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Invoice");
});

const brief = (id: string, status: string, more: object = {}) => ({
  id,
  workflow: "support_triage",
  workflow_version: 2,
  status,
  current_step: "lookup",
  created_at: new Date(START).toISOString(),
  updated_at: new Date(START + 3000).toISOString(),
  input: { email: "asha@example.com", subject: `Ticket ${id}`, body: "Help" },
  output: null,
  error: null,
  cost_usd: 0,
  trail: [],
  ...more,
});

test("home lists runs in plain words and tries a failed one again", async () => {
  const user = userEvent.setup();
  const failed = brief("r1", "failed", {
    error: "crm timed out",
    updated_at: new Date().toISOString(),
    trail: [{ type: "StepFailed", step_id: "lookup", failed: true }],
  });
  answers = {
    "GET /api/approvals": () => [200, []],
    "GET /api/workflows": () => [200, []],
    "GET /api/runs": () => [200, { runs: [failed], next_cursor: null }],
    "GET /api/runs/summary": () => [
      200,
      {
        last_day: {
          started: 1,
          completed: 0,
          typical_seconds: null,
          cost_usd: 0,
          hourly: Array(24).fill(0),
        },
        by_status: { failed: 1 },
        by_workflow: {},
      },
    ],
    "POST /api/runs/r1/replay": () => [200, { ...failed, status: "pending" }],
  };
  render(<Home />, { wrapper: Providers });
  const list = await screen.findByRole("list");
  expect(within(list).getByRole("link").getAttribute("href")).toBe("/runs/r1");
  within(list).getByText("Lookup failed: crm timed out");
  within(list).getByRole("img", { name: "Activity: Problem 1" });
  expect((await screen.findByRole("link", { name: /^Failed/ })).getAttribute("href")).toBe(
    "/?status=failed",
  );
  await user.click(await screen.findByRole("button", { name: "Try Lookup again" }));
  await waitFor(() => expect(sent.map(({ path }) => path)).toEqual(["/api/runs/r1/replay"]));
});

test("quick search finds a run and opens it with the keyboard", async () => {
  const user = userEvent.setup();
  answers = {
    "GET /api/approvals": () => [200, []],
    "GET /api/workflows": () => [200, []],
    "GET /api/runs/summary": () => [404, refusal("no")],
    "GET /api/runs": () => [200, { runs: [brief("r1", "completed")], next_cursor: null }],
    "GET /api/runs/search": () => [200, [brief("r2", "completed"), brief("r3", "completed")]],
  };
  render(
    <QuickSearch>
      <button type="button">Before</button>
    </QuickSearch>,
    { wrapper: Providers },
  );
  await user.click(screen.getByRole("button", { name: "Before" }));
  await user.keyboard("{Control>}k{/Control}");
  await screen.findByRole("option", { name: /Ticket r1/ });
  await user.keyboard("refund");
  await screen.findByRole("option", { name: /Ticket r3/ });
  await user.keyboard("{ArrowDown}");
  expect(screen.getByRole("option", { selected: true }).textContent).toContain("Ticket r3");
  await user.keyboard("{Enter}");
  expect(push).toHaveBeenCalledWith("/runs/r3");
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(document.activeElement?.textContent).toBe("Before");
});

class FakeSource {
  static events: RunEvent[] = [];
  listeners: Record<string, (event: { data: string }) => void> = {};
  onopen: (() => void) | null = null;
  onmessage: ((event: { data: string }) => void) | null = null;
  readyState = 1;
  constructor() {
    setTimeout(() => {
      this.onopen?.();
      for (const event of FakeSource.events) {
        const message = { data: JSON.stringify(event) };
        this.onmessage?.(message);
        this.listeners[event.type]?.(message);
      }
    });
  }
  addEventListener(name: string, listener: (event: { data: string }) => void) {
    this.listeners[name] = listener;
  }
  close() {}
}

test("a run can be stepped through, and explains a failed attempt to the keyboard too", async () => {
  const user = userEvent.setup();
  FakeSource.events = log(
    [0, "StepStarted", { step_id: "lookup", attempt: 1 }],
    [1, "StepFailed", { step_id: "lookup", attempt: 1, error: "crm timed out" }],
    [2, "StepStarted", { step_id: "lookup", attempt: 2 }],
    [3, "StepCompleted", { step_id: "lookup", output: { tier: "gold" } }],
    [3, "RunCompleted", { output: {} }],
  );
  vi.stubGlobal("EventSource", FakeSource);
  answers = {
    "GET /api/workflows": () => [200, []],
    "GET /api/runs/r1": () => [
      200,
      { ...brief("r1", "completed"), steps: [], tokens_in: 0, tokens_out: 0 },
    ],
  };
  render(<RunView id="r1" />, { wrapper: Providers });
  const step = await screen.findByRole("button", { name: /Lookup/ });
  const details = screen.getByRole("complementary", { name: "Details" });
  within(details).getByText("Run completed");

  step.focus();
  await user.keyboard("{Enter}");
  within(details).getByText("Lookup done");
  within(details).getByText("crm timed out");
  within(details).getByText(/gold/);

  const position = screen.getByRole("slider", { name: "Event" });
  expect(position.getAttribute("aria-valuetext")).toBe("4 of 5: Lookup done");
  await user.click(screen.getByRole("button", { name: "Previous event" }));
  await user.click(screen.getByRole("button", { name: "Previous event" }));
  within(details).getByText("Lookup failed");
  await user.click(screen.getAllByRole("button", { name: "To the end" })[0]!);
  within(details).getByText("Run completed");
});

const triage = {
  name: "support_triage",
  version: 2,
  steps: ["lookup", "draft"],
  input_schema: {
    required: ["email"],
    properties: { email: { type: "string", title: "Email" } },
  },
};

test("sending again after a lost answer uses the same key, a changed input doesn't", async () => {
  const user = userEvent.setup();
  answers = {
    "GET /api/workflows": () => [200, [triage]],
    "POST /api/runs": () => [502, refusal("The API isn't answering.")],
  };
  render(<StartRun />, { wrapper: Providers });
  await user.type(await screen.findByLabelText("Email"), "a@b.c");
  const start = screen.getByRole("button", { name: "Start Support triage" });
  await user.click(start);
  await screen.findByRole("alert");
  await user.click(start);
  await waitFor(() => expect(sent).toHaveLength(2));
  await user.type(screen.getByLabelText("Email"), "om");
  answers["POST /api/runs"] = () => [201, { id: "r9" }];
  await user.click(await screen.findByRole("button", { name: "Start Support triage" }));

  await waitFor(() => expect(push).toHaveBeenCalledWith("/runs/r9"));
  const keys = sent.map(({ key }) => key);
  expect(keys[0]).toBeTruthy();
  expect(keys[1]).toBe(keys[0]);
  expect(keys[2]).not.toBe(keys[0]);
  expect(sent[2]!.body).toEqual({ workflow: "support_triage", input: { email: "a@b.com" } });
});

test("shows which field the API refused", async () => {
  const user = userEvent.setup();
  answers = {
    "GET /api/workflows": () => [200, [triage]],
    "POST /api/runs": () => [
      422,
      refusal("invalid", [{ field: "body.input.email", message: "too short" }]),
    ],
  };
  render(<StartRun />, { wrapper: Providers });
  const email = await screen.findByLabelText("Email");
  await user.type(email, "a");
  await user.click(screen.getByRole("button", { name: "Start Support triage" }));
  expect((await screen.findByRole("alert")).textContent).toContain("email: too short");
  expect(email.getAttribute("aria-invalid")).toBe("true");
});

test("a workflow without a simple input takes JSON", async () => {
  const user = userEvent.setup();
  answers = {
    "GET /api/workflows": () => [200, [{ ...triage, input_schema: null }]],
    "POST /api/runs": () => [201, { id: "r9" }],
  };
  render(<StartRun />, { wrapper: Providers });
  const input = await screen.findByLabelText("Input as JSON");
  await user.clear(input);
  await user.type(input, "[[1]");
  await user.click(screen.getByRole("button", { name: "Start Support triage" }));
  expect((await screen.findByRole("alert")).textContent).toContain("JSON object");
  expect(sent).toEqual([]);
});
