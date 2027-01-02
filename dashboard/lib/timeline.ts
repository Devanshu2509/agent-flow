import { toTrail } from "./activity";
import { isEnding, type Json, type RunEvent } from "./types";
import { decision } from "./words";

export type SpanKind = "work" | "wait" | "failed" | "interrupted";

export interface Span {
  kind: SpanKind;
  start: number;
  end: number;
  attempt: number;
  note: string | null;
  open: boolean;
}

interface Line {
  spans: Span[];
  /** The first and the latest event that belong to it. */
  first: number;
  last: number;
}

export interface Call extends Line {
  kind: "model" | "tool";
  name: string;
  note: string;
  cost: number | null;
  done: boolean;
}

export interface Row extends Line {
  id: string;
  calls: Call[];
}

const LOST = "The worker stopped. Another one took over here.";

/** One row per step, with a span for every stretch of work or waiting, and the calls it made. */
export function toRows(events: RunEvent[], now: number): Row[] {
  const rows = new Map<string, Row>();
  let asked = 0;

  for (const event of events) {
    const at = Date.parse(event.created_at);
    const { payload, seq } = event;
    if (isEnding(event)) {
      for (const row of rows.values()) for (const line of [row, ...row.calls]) close(line, at);
      continue;
    }
    if (event.type === "RunResumed") {
      // The call that ended the run is made again, without being recorded as a new one.
      const call = [...rows.values()].at(-1)?.calls.at(-1);
      if (call?.spans.at(-1)?.kind === "failed") call.done = false;
      continue;
    }
    const id = toTrail(event).step_id;
    if (id === null) continue;
    const row = rows.get(id) ?? { id, spans: [], calls: [], first: seq, last: seq };
    rows.set(id, row);
    row.last = seq;
    const attempt = Number(payload.attempt ?? row.spans.at(-1)?.attempt ?? 1);
    const open = (line: Line, kind: SpanKind) =>
      line.spans.push({ kind, start: at, end: Math.max(at, now), attempt, note: null, open: true });
    // A tool that hasn't answered yet is called again when its step is.
    const call = row.calls.at(-1);
    const unanswered = call && !call.done ? [call] : [];

    switch (event.type) {
      case "StepStarted":
        for (const line of [row, ...unanswered]) {
          close(line, at, "interrupted", LOST);
          open(line, "work");
        }
        break;
      case "ToolCalled": {
        const note = brief(payload.args as Json | undefined);
        const name = String(payload.tool);
        const made: Call = {
          kind: "tool",
          name,
          note,
          cost: null,
          done: false,
          spans: [],
          first: seq,
          last: seq,
        };
        open(made, "work");
        row.calls.push(made);
        break;
      }
      case "ToolResult":
        if (!call) break;
        close(call, at, payload.error == null ? undefined : "failed", text(payload.error));
        call.done = true;
        call.last = seq;
        break;
      case "LLMCalled": {
        asked += 1;
        // Only its end is recorded, along with how long it took.
        const earliest = row.spans.at(-1)?.start ?? at;
        const start = Math.max(earliest, at - Number(payload.latency_ms ?? 0));
        row.calls.push({
          kind: "model",
          name: `Model call ${asked}`,
          note: "",
          cost: payload.cost_usd as number | null,
          done: true,
          spans: [{ kind: "work", start, end: at, attempt, note: null, open: false }],
          first: seq,
          last: seq,
        });
        break;
      }
      case "ApprovalRequested":
        close(row, at);
        open(row, "wait");
        break;
      case "ApprovalDecided":
        close(row, at, undefined, decision(payload));
        break;
      case "StepCompleted":
        close(row, at);
        break;
      case "StepFailed":
        for (const line of [row, ...unanswered]) {
          close(line, at, "failed", text(payload.error) ?? "Failed");
        }
        break;
    }
  }
  return [...rows.values()];
}

function close(line: Line, at: number, kind?: SpanKind, note: string | null = null) {
  const span = line.spans.at(-1);
  if (!span?.open) return;
  Object.assign(span, { end: at, open: false, kind: kind ?? span.kind, note: note ?? span.note });
}

const text = (value: unknown) => (value == null ? null : String(value));

/** The first argument that fits on a line, which is usually the one that says it all. */
function brief(args: Json = {}): string {
  return Object.values(args).find((value) => typeof value === "string")?.toString() ?? "";
}

export const spent = (spans: Span[]) =>
  spans.reduce((sum, { start, end }) => sum + end - start, 0);

/** Where to draw the time labels: [time, seconds since the start]. */
export function toTicks(scale: Scale, start: number, end: number): { at: number; label: number }[] {
  const ticks: { at: number; label: number }[] = [];
  const shown = end - start - scale.gaps.reduce((sum, { ms }) => sum + ms, 0);
  const every = STEPS.find((step) => shown / step <= 6) ?? STEPS.at(-1)!;
  // A long wait in the middle would otherwise mean thousands of labels nobody can see.
  for (const [from, to] of scale.shown) {
    let label = Math.ceil((from - start) / every) * every;
    for (; start + label <= to && ticks.length < 12; label += every) {
      const at = scale.at(start + label);
      // Gaps are labelled too, so a tick needs room before the next one.
      const room = Math.min(1, ...scale.gaps.map((gap) => gap.from).filter((from) => from >= at)) - at;
      if (at - (ticks.at(-1)?.at ?? -1) > 0.1 && room > 0.08) ticks.push({ at, label });
    }
  }
  return ticks;
}

const STEPS = [0.1, 0.25, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800, 3600].map(
  (seconds) => seconds * 1000,
);

export interface Gap {
  from: number;
  to: number;
  ms: number;
}

export interface Scale {
  /** Where a moment sits, from 0 to 1. */
  at: (time: number) => number;
  gaps: Gap[];
  /** The stretches drawn at their real length. */
  shown: [number, number][];
}

const SHORTEST_GAP = 1000;

/** A time scale where long stretches with nobody working are cut short, so that a reply waiting
 * overnight doesn't hide the two seconds of work around it. */
export function toScale(rows: Pick<Row, "spans">[], start: number, end: number): Scale {
  const busy: [number, number][] = [];
  const working = rows
    .flatMap((row) => row.spans)
    .filter((span) => span.kind === "work" || span.kind === "failed")
    .sort((a, b) => a.start - b.start);
  for (const span of working) {
    const last = busy.at(-1);
    if (last && span.start <= last[1]) last[1] = Math.max(last[1], span.end);
    else busy.push([span.start, span.end]);
  }

  const longest = Math.max(
    SHORTEST_GAP,
    busy.reduce((sum, [from, to]) => sum + to - from, 0) / 4,
  );
  const points: { time: number; shown: number }[] = [{ time: start, shown: 0 }];
  const cut: [number, number][] = [];
  const add = (time: number, limit = Infinity) => {
    const last = points.at(-1)!;
    const length = time - last.time;
    if (length <= 0) return;
    if (length > limit) cut.push([last.time, time]);
    points.push({ time, shown: last.shown + Math.min(length, limit) });
  };
  for (const [from, to] of busy) {
    add(from, longest);
    add(to);
  }
  add(end, longest);

  const total = points.at(-1)!.shown || 1;
  const at = (time: number) => {
    const next = points.findIndex((point) => point.time >= time);
    if (next === 0) return 0;
    if (next === -1) return 1;
    const [before, after] = [points[next - 1]!, points[next]!];
    const share = (time - before.time) / (after.time - before.time);
    return (before.shown + share * (after.shown - before.shown)) / total;
  };
  const shown: [number, number][] = [];
  let from = start;
  for (const [gapStart, gapEnd] of [...cut, [end, end] as const]) {
    if (gapStart > from) shown.push([from, gapStart]);
    from = gapEnd;
  }
  return {
    at,
    shown,
    gaps: cut.map(([from, to]) => ({ from: at(from), to: at(to), ms: to - from })),
  };
}
