import { expect, test } from "vitest";
import { ago, clock, due, duration, money, title } from "@/lib/format";

test.each([
  [-5, "0ms"],
  [340, "340ms"],
  [12_440, "12.4s"],
  [59_960, "1m 0s"],
  [200_000, "3m 20s"],
  [8_040_000, "2h 14m"],
  [273_600_000, "3d 4h"],
])("%i ms reads as %s", (ms, text) => expect(duration(ms)).toBe(text));

test.each([
  [null, "Unknown"],
  [0, "$0"],
  [0.00002, "< $0.0001"],
  [0.00384, "$0.0038"],
  [0.0123, "$0.012"],
  [3.456, "$3.46"],
])("%s dollars reads as %s", (usd, text) => expect(money(usd)).toBe(text));

test("a clock that is slightly behind doesn't show the future", () => {
  expect(ago("2026-01-05T09:00:02Z", Date.parse("2026-01-05T09:00:00Z"))).toBe("just now");
});

test("a clock shows the whole time", () => {
  expect(clock("2026-01-05T09:00:02.858Z")).toMatch(/^\d\d:\d\d:02.858$/);
});

test("a deadline says the day only when it isn't today", () => {
  const now = new Date(2026, 0, 5, 22, 0).getTime();
  const at = (day: number) => due(new Date(2026, 0, day, 21, 53).toISOString(), now);
  expect(at(5)).toMatch(/53/);
  expect(at(5)).not.toContain("tomorrow");
  expect(at(6)).toBe(`${at(5)} tomorrow`);
  expect(at(8)).toMatch(/8.*53/);
});

test("names read like words", () => expect(title("support_triage")).toBe("Support triage"));
