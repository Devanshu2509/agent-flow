// @vitest-environment jsdom
import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { RunEvent } from "@/lib/types";
import { useRunEvents } from "@/lib/useRunEvents";
import { log } from "./events";

class FakeSource {
  static readonly CLOSED = 2;
  static all: FakeSource[] = [];
  readyState = 1;
  onopen?: () => void;
  onmessage?: (message: { data: string }) => void;
  onerror?: () => void;
  constructor(readonly url: string) {
    FakeSource.all.push(this);
  }
  close() {
    this.readyState = 2;
  }
  send(...events: RunEvent[]) {
    act(() => events.forEach((event) => this.onmessage?.({ data: JSON.stringify(event) })));
  }
  drop(readyState: number) {
    this.readyState = readyState;
    act(() => this.onerror?.());
  }
}

const follow = (over = false) =>
  renderHook(({ over }) => useRunEvents("r1", over), { initialProps: { over } });
const latest = () => FakeSource.all.at(-1)!;
const seqs = (events: RunEvent[]) => events.map(({ seq }) => seq);
const events = log([0, "RunCreated"], [1, "StepStarted"], [2, "StepFailed"], [2, "RunFailed"]);

beforeEach(() => {
  vi.useFakeTimers();
  FakeSource.all = [];
  vi.stubGlobal("EventSource", FakeSource);
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

test("collects events and ignores ones it already has", () => {
  const { result } = follow();
  act(() => latest().onopen?.());
  latest().send(events[0]!, events[1]!, events[1]!, events[0]!, events[2]!);
  expect(seqs(result.current.events)).toEqual([1, 2, 3]);
  expect(result.current.connected).toBe(true);
});

test("asks again from where it stopped when the API was down", () => {
  const { result } = follow();
  latest().send(events[0]!, events[1]!);
  latest().drop(2);
  expect(result.current.connected).toBe(false);
  expect(FakeSource.all).toHaveLength(1);
  act(() => vi.advanceTimersByTime(3000));
  expect(FakeSource.all).toHaveLength(2);
  expect(latest().url).toBe("/api/runs/r1/stream?after=2");
});

test("leaves a dropped connection to the browser", () => {
  follow();
  latest().drop(0);
  act(() => vi.advanceTimersByTime(60_000));
  expect(FakeSource.all).toHaveLength(1);
});

test("stops at the end of the run", () => {
  const { rerender } = follow();
  latest().send(...events);
  rerender({ over: true });
  expect(latest().readyState).toBe(2);
  act(() => vi.advanceTimersByTime(60_000));
  expect(FakeSource.all).toHaveLength(1);
});

test("follows a failed run again once it is continued", () => {
  const { result, rerender } = follow();
  latest().send(...events);
  rerender({ over: true });
  rerender({ over: false });
  expect(latest().url).toBe("/api/runs/r1/stream?after=4");
  latest().send({ ...events[0]!, seq: 5, type: "RunResumed" });
  expect(seqs(result.current.events)).toEqual([1, 2, 3, 4, 5]);
});

test("reads all of a finished run that failed and was continued before", () => {
  const { result } = follow(true);
  const more = [5, 6].map((seq) => ({ ...events[0]!, seq, type: "RunResumed" }));
  latest().send(...events, ...more, { ...events[0]!, seq: 7, type: "RunCompleted" });
  expect(seqs(result.current.events)).toEqual([1, 2, 3, 4, 5, 6, 7]);
});

test("closes the stream with the page", () => {
  const { unmount } = follow();
  unmount();
  expect(latest().readyState).toBe(2);
});
