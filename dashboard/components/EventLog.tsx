"use client";

import { useState } from "react";
import { KINDS, type Kind } from "@/lib/activity";
import { clock, duration, money } from "@/lib/format";
import type { RunEvent } from "@/lib/types";

const VIEWS = [
  { label: "Everything", types: null },
  { label: "Model calls", types: ["LLMCalled"] },
  { label: "Tool calls", types: ["ToolCalled", "ToolResult"] },
  { label: "Decisions", types: ["ApprovalRequested", "ApprovalDecided"] },
] as const;

interface Props {
  events: RunEvent[];
  kinds: Kind[];
  start: number;
  /** The last event that has happened, while replaying. */
  until: number;
}

export function EventLog({ events, kinds, start, until }: Props) {
  const [view, setView] = useState(0);
  const types: readonly string[] | null = VIEWS[view]!.types;
  const shown = events
    .map((event, index) => ({ event, kind: kinds[index]! }))
    .filter(({ event }) => !types || types.includes(event.type));
  return (
    <section>
      <div className="flex flex-wrap gap-1 px-2.5 py-2 md:px-[18px]">
        {VIEWS.map(({ label }, index) => (
          <button
            key={label}
            type="button"
            aria-pressed={index === view}
            onClick={() => setView(index)}
            className={`h-[30px] rounded-md px-2.5 font-medium ${
              index === view ? "bg-raised text-white" : "text-muted hover:text-ink"
            }`}
          >
            {label}
          </button>
        ))}
      </div>
      {shown.length === 0 && <p className="px-6 py-8 text-muted">Nothing here yet.</p>}
      <ol>
        {shown.map(({ event, kind }) => (
          <li
            key={event.seq}
            className={`border-t border-surface ${event.seq > until ? "opacity-45" : ""}`}
          >
            <details>
              <summary className="flex items-center gap-3 px-4 py-2 outline-offset-[-2px] hover:bg-surface md:px-6">
                <i className={`size-2 shrink-0 rounded-[2px] ${KINDS[kind].color}`} />
                <span className="number w-6 shrink-0 text-right text-xs text-muted">{event.seq}</span>
                <span
                  className="number w-[68px] shrink-0 text-xs text-muted max-sm:hidden"
                  title={clock(event.created_at)}
                >
                  +{duration(Date.parse(event.created_at) - start)}
                </span>
                <span className="w-[138px] shrink-0 font-mono text-[13px] tracking-tight">
                  {event.type}
                </span>
                <span className="truncate text-muted">{summary(event)}</span>
              </summary>
              <pre className="mx-4 mb-3 overflow-x-auto rounded-lg border border-line bg-well p-3 font-mono text-xs text-soft md:mx-6">
                {JSON.stringify(event.payload, null, 2)}
              </pre>
            </details>
          </li>
        ))}
      </ol>
    </section>
  );
}

function summary({ type, payload }: RunEvent): string {
  const parts: unknown[] = [];
  switch (type) {
    case "LLMCalled":
      parts.push(
        payload.model,
        `${payload.tokens_in} in, ${payload.tokens_out} out`,
        money(payload.cost_usd as number | null),
        duration(Number(payload.latency_ms)),
      );
      break;
    case "ToolCalled":
      parts.push(payload.tool, JSON.stringify(payload.args));
      break;
    case "ToolResult":
      parts.push(payload.tool, payload.error ?? JSON.stringify(payload.result));
      break;
    case "ApprovalDecided":
      parts.push(payload.status, payload.by && `by ${payload.by}`, payload.comment);
      break;
    default:
      parts.push(
        payload.step_id,
        Number(payload.attempt) > 1 && `attempt ${payload.attempt}`,
        payload.error,
        payload.prompt,
      );
  }
  return parts.filter(Boolean).join(" · ");
}
