// @vitest-environment jsdom
import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { toKinds, toTrail } from "@/lib/activity";
import { momentAt } from "@/lib/moment";
import { useReplay } from "@/lib/useReplay";
import { log } from "./events";

const EVENTS = log(
  [0, "RunCreated"],
  [0, "StepScheduled", { step_id: "draft", attempt: 1 }],
  [0, "StepStarted", { step_id: "draft", attempt: 1 }],
  [1, "LLMCalled", { step_id: "draft", cost_usd: 0.25 }],
  [1, "ToolCalled", { step_id: "draft", tool: "search_docs" }],
  [9, "StepStarted", { step_id: "draft", attempt: 1 }],
  [9, "ToolResult", { step_id: "draft", tool: "search_docs", error: "down" }],
  [9, "StepCompleted", { step_id: "draft" }],
  [9, "StepScheduled", { step_id: "review", attempt: 1 }],
  [9, "StepStarted", { step_id: "review", attempt: 1 }],
  [9, "ApprovalRequested", { step_id: "review" }],
);

test("every event gets one kind, and a step that starts twice lost its worker", () => {
  expect(toKinds(EVENTS.map(toTrail))).toEqual([
    "other",
    "other",
    "start",
    "model",
    "tool",
    "problem",
    "problem",
    "done",
    "other",
    "start",
    "person",
  ]);
});

test("a step that starts again after an answer didn't lose its worker", () => {
  const answered = log(
    [0, "StepStarted", { step_id: "review" }],
    [1, "ApprovalRequested", { step_id: "review" }],
    [2, "ApprovalDecided", { step_id: "review" }],
    [3, "StepStarted", { step_id: "review" }],
  );
  expect(toKinds(answered.map(toTrail))).toEqual(["start", "person", "person", "start"]);
});

describe("a moment", () => {
  const at = (count: number) => momentAt(EVENTS.slice(0, count));

  test("only knows what had happened by then", () => {
    expect(at(3)).toMatchObject({ step: "draft", cost: 0 });
    expect(at(4).cost).toBe(0.25);
    expect([...at(4).steps]).toEqual([["draft", "running"]]);
    expect([...at(11).steps]).toEqual([
      ["draft", "completed"],
      ["review", "waiting"],
    ]);
  });

  test("says what a crash would cost", () => {
    expect(at(3).afterCrash).toBe("Another worker starts Draft");
    expect(at(4).afterCrash).toBe("Another worker starts Draft and reuses 1 saved result");
    expect(at(7).afterCrash).toBe("Another worker starts Draft and reuses 2 saved results");
    expect(at(8).afterCrash).toBeNull();
    expect(at(10).afterCrash).toBe("Another worker starts Review");
    expect(at(11).afterCrash).toContain("Nothing is lost");
  });

  test("doesn't guess a cost when a price is unknown", () => {
    const calls = log(
      [0, "LLMCalled", { step_id: "a", cost_usd: null }],
      [1, "LLMCalled", { step_id: "a", cost_usd: 1 }],
    );
    expect(momentAt(calls).cost).toBeNull();
  });
});

describe("replay", () => {
  beforeEach(() => void vi.useFakeTimers());
  afterEach(() => {
    cleanup();
    vi.useRealTimers();
  });

  test("follows new events until someone steps back", () => {
    const { result, rerender } = renderHook(({ total }) => useReplay(total), {
      initialProps: { total: 3 },
    });
    rerender({ total: 4 });
    expect(result.current).toMatchObject({ at: 4, replaying: false });
    act(() => result.current.go(2));
    rerender({ total: 5 });
    expect(result.current).toMatchObject({ at: 2, replaying: true });
    act(() => result.current.go(-3));
    expect(result.current.at).toBe(1);
    act(() => result.current.latest());
    expect(result.current).toMatchObject({ at: 5, replaying: false });
  });

  test("plays from the start, and stops at the end", () => {
    const { result } = renderHook(() => useReplay(3));
    act(() => result.current.toggle());
    expect(result.current).toMatchObject({ at: 1, playing: true });
    act(() => vi.advanceTimersByTime(500));
    expect(result.current.at).toBe(2);
    act(() => vi.advanceTimersByTime(500));
    expect(result.current).toMatchObject({ at: 3, playing: false, replaying: false });
  });

  test("pauses where it is and carries on from there", () => {
    const { result } = renderHook(() => useReplay(10));
    act(() => result.current.toggle());
    act(() => vi.advanceTimersByTime(500));
    act(() => result.current.toggle());
    act(() => vi.advanceTimersByTime(5000));
    expect(result.current).toMatchObject({ at: 2, playing: false });
    act(() => result.current.toggle());
    act(() => vi.advanceTimersByTime(500));
    expect(result.current.at).toBe(3);
  });
});
