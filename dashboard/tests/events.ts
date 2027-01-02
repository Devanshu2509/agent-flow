import type { Json, RunEvent } from "@/lib/types";

export const START = Date.parse("2026-01-05T09:00:00Z");

/** Builds a log from [seconds since the start, type, payload]. */
export function log(...entries: [number, string, Json?][]): RunEvent[] {
  return entries.map(([seconds, type, payload = {}], index) => ({
    seq: index + 1,
    type,
    payload,
    created_at: new Date(START + seconds * 1000).toISOString(),
  }));
}
