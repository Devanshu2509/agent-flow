import { describe, expect, test } from "vitest";
import { type Row, toRows, toScale, toTicks } from "@/lib/timeline";
import { log, START } from "./events";

const at = (seconds: number) => START + seconds * 1000;
const seconds = (rows: Row[]) =>
  rows.map(({ id, spans }) => [
    id,
    ...spans.map(({ kind, start, end }) => [kind, (start - START) / 1000, (end - START) / 1000]),
  ]);

describe("rows", () => {
  test("a finished step is one stretch of work", () => {
    const events = log(
      [0, "RunCreated"],
      [0, "StepScheduled", { step_id: "lookup", attempt: 1 }],
      [1, "StepStarted", { step_id: "lookup", attempt: 1 }],
      [3, "StepCompleted", { step_id: "lookup", output: {} }],
      [3, "RunCompleted", { output: {} }],
    );
    expect(seconds(toRows(events, at(9)))).toEqual([["lookup", ["work", 1, 3]]]);
  });

  test("a running step reaches to now", () => {
    const events = log([1, "StepStarted", { step_id: "lookup", attempt: 1 }]);
    const [row] = toRows(events, at(4));
    expect(row!.spans[0]).toMatchObject({ kind: "work", end: at(4), open: true });
  });

  test("a failed attempt keeps its error, and the retry gets its own span", () => {
    const events = log(
      [0, "StepStarted", { step_id: "lookup", attempt: 1 }],
      [1, "StepFailed", { step_id: "lookup", attempt: 1, error: "crm timed out" }],
      [1, "StepScheduled", { step_id: "lookup", attempt: 2 }],
      [4, "StepStarted", { step_id: "lookup", attempt: 2 }],
      [5, "StepCompleted", { step_id: "lookup" }],
    );
    const rows = toRows(events, at(9));
    expect(seconds(rows)).toEqual([["lookup", ["failed", 0, 1], ["work", 4, 5]]]);
    expect(rows[0]!.spans[0]).toMatchObject({ note: "crm timed out", attempt: 1 });
    expect(rows[0]!.spans[1]!.attempt).toBe(2);
  });

  test("a step started again without ending shows the lost worker", () => {
    const events = log(
      [0, "StepStarted", { step_id: "reply", attempt: 1 }],
      [1, "ToolCalled", { step_id: "reply", tool: "send_email" }],
      [31, "StepStarted", { step_id: "reply", attempt: 1 }],
      [32, "StepCompleted", { step_id: "reply" }],
    );
    expect(seconds(toRows(events, at(40)))).toEqual([
      ["reply", ["interrupted", 0, 31], ["work", 31, 32]],
    ]);
  });

  test("waiting for a person is separate from the work around it", () => {
    const events = log(
      [0, "StepStarted", { step_id: "review", attempt: 1 }],
      [1, "ApprovalRequested", { step_id: "review" }],
      [100, "ApprovalDecided", { step_id: "review", status: "rejected", by: "Asha" }],
      [101, "StepStarted", { step_id: "review", attempt: 1 }],
      [102, "StepCompleted", { step_id: "review" }],
    );
    const rows = toRows(events, at(200));
    expect(seconds(rows)).toEqual([
      ["review", ["work", 0, 1], ["wait", 1, 100], ["work", 101, 102]],
    ]);
    expect(rows[0]!.spans[1]!.note).toBe("Rejected by Asha");
  });

  test("cancelling ends whatever was open", () => {
    const events = log(
      [0, "StepStarted", { step_id: "review", attempt: 1 }],
      [1, "ApprovalRequested", { step_id: "review" }],
      [5, "RunCancelled"],
    );
    const [row] = toRows(events, at(500));
    expect(row!.spans.at(-1)).toMatchObject({ kind: "wait", end: at(5), open: false });
  });

  test("a continued run shows both tries of the step", () => {
    const events = log(
      [0, "StepStarted", { step_id: "lookup", attempt: 1 }],
      [1, "StepFailed", { step_id: "lookup", attempt: 1, error: "no" }],
      [1, "RunFailed", { error: "no" }],
      [60, "RunResumed"],
      [60, "StepScheduled", { step_id: "lookup", attempt: 1 }],
      [61, "StepStarted", { step_id: "lookup", attempt: 1 }],
      [62, "StepCompleted", { step_id: "lookup" }],
    );
    expect(seconds(toRows(events, at(70)))).toEqual([
      ["lookup", ["failed", 0, 1], ["work", 61, 62]],
    ]);
  });
});

describe("calls", () => {
  const draft = { step_id: "draft" };

  test("are listed under their step, with time, note and cost", () => {
    const [row] = toRows(
      log(
        [0, "StepStarted", { ...draft, attempt: 1 }],
        [2, "LLMCalled", { ...draft, latency_ms: 2000, cost_usd: 0.01, tool_calls: [] }],
        [2, "ToolCalled", { ...draft, tool: "search_docs", args: { query: "refunds" } }],
        [3, "ToolResult", { ...draft, tool: "search_docs", result: {} }],
        [5, "LLMCalled", { ...draft, latency_ms: 1000, cost_usd: null, tool_calls: [] }],
        [5, "StepCompleted", draft],
      ),
      at(9),
    );
    expect(row!.calls.map(({ kind, name, note, cost }) => [kind, name, note, cost])).toEqual([
      ["model", "Model call 1", expect.anything(), 0.01],
      ["tool", "search_docs", "refunds", null],
      ["model", "Model call 2", expect.anything(), null],
    ]);
    expect(seconds(row!.calls.map((call, index) => ({ ...row!, ...call, id: String(index) })))).toEqual([
      ["0", ["work", 0, 2]],
      ["1", ["work", 2, 3]],
      ["2", ["work", 4, 5]],
    ]);
    expect(row!.calls.map(({ first, last }) => [first, last])).toEqual([
      [2, 2],
      [3, 4],
      [5, 5],
    ]);
  });

  test("a call made again by another worker stays one call", () => {
    const [row] = toRows(
      log(
        [0, "StepStarted", { step_id: "lookup", attempt: 1 }],
        [0, "ToolCalled", { step_id: "lookup", tool: "lookup_customer", args: {} }],
        [14, "StepStarted", { step_id: "lookup", attempt: 1 }],
        [15, "ToolResult", { step_id: "lookup", tool: "lookup_customer", result: {} }],
      ),
      at(20),
    );
    expect(row!.calls).toHaveLength(1);
    expect(row!.calls[0]!.spans.map(({ kind }) => kind)).toEqual(["interrupted", "work"]);
  });

  test("a retry after a failure uses the same call", () => {
    const [row] = toRows(
      log(
        [0, "StepStarted", { step_id: "lookup", attempt: 1 }],
        [0, "ToolCalled", { step_id: "lookup", tool: "lookup_customer", args: {} }],
        [1, "StepFailed", { step_id: "lookup", attempt: 1, error: "no" }],
        [1, "RunFailed", { error: "no" }],
        [60, "RunResumed"],
        [61, "StepStarted", { step_id: "lookup", attempt: 1 }],
        [62, "ToolResult", { step_id: "lookup", tool: "lookup_customer", result: {} }],
        [62, "StepCompleted", { step_id: "lookup" }],
      ),
      at(70),
    );
    expect(row!.calls).toHaveLength(1);
    expect(row!.calls[0]!.spans.map(({ kind }) => kind)).toEqual(["failed", "work"]);
  });
});

describe("scale", () => {
  const span = (kind: "work" | "wait" | "interrupted", from: number, to: number) => ({
    kind,
    start: at(from),
    end: at(to),
    attempt: 1,
    note: null,
    open: false,
  });

  test("is even when nothing waits for long", () => {
    const scale = toScale([{ spans: [span("work", 0, 10)] }], at(0), at(10));
    expect(scale.gaps).toEqual([]);
    expect([0, 2.5, 5, 10].map((s) => scale.at(at(s)))).toEqual([0, 0.25, 0.5, 1]);
  });

  test("a night of waiting doesn't hide the work", () => {
    const night = 10 * 3600;
    const spans = [span("work", 0, 2), span("wait", 2, night), span("work", night, night + 2)];
    const scale = toScale([{ spans }], at(0), at(night + 2));
    // Four seconds of work and a one second gap.
    expect(scale.at(at(2))).toBeCloseTo(0.4);
    expect(scale.at(at(night))).toBeCloseTo(0.6);
    expect(scale.gaps).toHaveLength(1);
    expect(scale.gaps[0]!.ms).toBe((night - 2) * 1000);
  });

  test("the time a lost worker left behind is shortened too", () => {
    const spans = [span("interrupted", 0, 60), span("work", 60, 62)];
    const scale = toScale([{ spans }], at(0), at(62));
    expect(scale.at(at(60))).toBeCloseTo(1 / 3);
  });

  test("steps that overlap count once", () => {
    const rows = [
      { spans: [span("work", 0, 6)] },
      { spans: [span("work", 2, 8)] },
    ];
    expect(toScale(rows, at(0), at(8)).at(at(4))).toBeCloseTo(0.5);
  });

  test("moments keep their order and stay inside", () => {
    const spans = [span("work", 1, 2), span("work", 500, 501), span("work", 9000, 9004)];
    const scale = toScale([{ spans }], at(0), at(10_000));
    const places = [-5, 0, 1, 2, 400, 500, 501, 9000, 9004, 10_000, 11_000].map((s) =>
      scale.at(at(s)),
    );
    expect(places).toEqual([...places].sort((a, b) => a - b));
    expect([places[0], places.at(-1)]).toEqual([0, 1]);
  });

  test("a run with nothing in it yet", () => {
    expect(toScale([], at(0), at(0)).at(at(0))).toBe(0);
  });

  test("ticks sit at round times and keep clear of each other and of gaps", () => {
    const spans = [span("work", 0, 8), span("wait", 8, 9000), span("work", 9000, 9004)];
    const scale = toScale([{ spans }], at(0), at(9004));
    const ticks = toTicks(scale, at(0), at(9004));
    expect(ticks.length).toBeGreaterThan(2);
    ticks.forEach((tick, index) => {
      expect(tick.label % 1000).toBe(0);
      if (index) expect(tick.at - ticks[index - 1]!.at).toBeGreaterThan(0.1);
      for (const gap of scale.gaps) {
        expect(tick.at + 0.08 < gap.from || tick.at >= gap.to).toBe(true);
      }
    });
  });
});
