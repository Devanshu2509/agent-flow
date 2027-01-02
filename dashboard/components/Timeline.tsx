import { Search, Sparkles, Wrench } from "lucide-react";
import type { ReactNode } from "react";
import { duration, money, title } from "@/lib/format";
import { type Call, type Row, type Scale, type Span, spent, toTicks } from "@/lib/timeline";
import type { StepStatus } from "@/lib/types";
import { StatusIcon, statusLabel } from "./Status";

interface Props {
  rows: Row[];
  /** Steps the run hasn't got to. */
  ahead: string[];
  statuses: Map<string, StepStatus>;
  scale: Scale;
  start: number;
  end: number;
  /** The event being looked at, when that isn't simply the latest one. */
  moment: { seq: number; time: number } | null;
  selected: number | null;
  onSelect: (seq: number) => void;
}

const COLUMNS =
  "grid grid-cols-[minmax(0,1fr)_auto] px-4 md:grid-cols-[228px_minmax(0,1fr)_68px_68px] md:px-6 2xl:grid-cols-[276px_minmax(0,1fr)_68px_68px]";

const LOST =
  "repeating-linear-gradient(135deg, var(--color-problem) 0 4px, #7d3836 4px 8px)";

const LABELS = {
  work: "Working",
  wait: "Waiting for a person",
  failed: "Failed attempt",
  interrupted: "Worker lost",
};

export function Timeline(props: Props) {
  const { rows, ahead, statuses, scale, start, end, moment, selected, onSelect } = props;
  const cutoff = moment?.seq ?? Infinity;
  const line = (each: Row | Call) => ({
    later: each.first > cutoff,
    selected: selected !== null && selected >= each.first && selected <= each.last,
    onSelect: () => onSelect(each.last),
    lane: each.spans.map((span) => (
      <Bar key={span.start} span={span} color={barColor(each, span)} scale={scale} />
    )),
    time: each.spans.length > 0 ? duration(spent(each.spans)) : "",
  });
  return (
    <div className="relative">
      <div aria-hidden className={`pointer-events-none absolute inset-0 max-md:hidden ${COLUMNS}`}>
        <div className="relative col-start-2">
          {scale.gaps.map((gap) => (
            <div
              key={gap.from}
              className="@container absolute inset-y-0 border-x border-dashed border-edge bg-side/70"
              style={{ left: percent(gap.from), width: percent(gap.to - gap.from) }}
            >
              <span className="number absolute inset-x-0 top-1.5 hidden text-center text-xs text-muted @min-[3rem]:block">
                {duration(gap.ms)}
              </span>
            </div>
          ))}
          {toTicks(scale, start, end).map(({ at, label }) => (
            <div
              key={label}
              className="number absolute inset-y-0 border-l border-[#292929] pt-1.5 pl-1.5 text-xs whitespace-nowrap text-muted"
              style={{ left: percent(at) }}
            >
              {tickLabel(label)}
            </div>
          ))}
        </div>
      </div>

      <ol className="relative md:pt-7">
        {rows.map((row) => {
          const here = line(row);
          const calls = row.calls.map((call) => ({ call, ...line(call) }));
          const inCall = calls.some((call) => call.selected);
          const status = here.later ? "unstarted" : (statuses.get(row.id) ?? "unstarted");
          return (
            <li key={row.id}>
              <Line {...here} selected={here.selected && !inCall} cost={costOf(row)}>
                <StatusIcon value={status} />
                <span className="min-w-0 font-medium max-md:text-[14.5px]">
                  <span className="block truncate">
                    {title(row.id)}
                    <Trouble row={row} until={moment?.time ?? Infinity} />
                  </span>
                  <span className="block truncate text-[13px] font-normal text-muted md:hidden">
                    {status === "completed" && row.calls.length ? counted(row.calls) : statusLabel(status)}
                  </span>
                </span>
              </Line>
              {calls.length > 0 && (
                <ol className="max-md:hidden">
                  {calls.map(({ call, ...rest }) => (
                    <li key={call.first}>
                      <Line {...rest} cost={call.cost} nested>
                        <CallIcon call={call} />
                        <span
                          className={`shrink-0 ${call.kind === "tool" ? "font-mono text-[13px] tracking-tight" : ""}`}
                        >
                          {call.name}
                        </span>
                        <span className="truncate text-[12.5px] text-muted">{call.note}</span>
                      </Line>
                    </li>
                  ))}
                </ol>
              )}
            </li>
          );
        })}
        {ahead.map((id) => (
          <li
            key={id}
            className={`${COLUMNS} h-[42px] items-center border-b border-surface text-muted max-md:h-14`}
          >
            <span className="flex items-center gap-2.5 font-medium">
              <StatusIcon value="unstarted" />
              {title(id)}
            </span>
          </li>
        ))}
      </ol>

      {moment && (
        <div
          aria-hidden
          className={`pointer-events-none absolute inset-0 z-10 max-md:hidden ${COLUMNS}`}
        >
          <div className="relative col-start-2">
            <div
              className="absolute top-7 right-0 bottom-0 bg-page/70"
              style={{ left: percent(scale.at(moment.time)) }}
            />
            <div
              className="absolute top-5 bottom-0 -ml-px w-0.5 bg-white before:absolute before:-top-0.5 before:-left-[5px] before:border-[6px] before:border-t-8 before:border-transparent before:border-t-white"
              style={{ left: percent(scale.at(moment.time)) }}
            />
          </div>
        </div>
      )}
    </div>
  );
}

const tickLabel = (ms: number) =>
  ms % 1000 ? `${ms}ms` : ms >= 60_000 ? duration(ms).replace(" 0s", "") : `${ms / 1000}s`;

const percent = (share: number) => `${share * 100}%`;

function Line({
  children,
  lane,
  time,
  cost,
  later,
  selected,
  nested = false,
  onSelect,
}: {
  children: ReactNode;
  lane: ReactNode;
  time: string;
  cost: number | null | undefined;
  later: boolean;
  selected: boolean;
  nested?: boolean;
  onSelect: () => void;
}) {
  const faded = later ? "opacity-50" : "";
  return (
    <div
      className={`${COLUMNS} relative h-[42px] items-center border-b border-surface max-md:h-14 ${
        selected ? "bg-[#2b2b2b]" : "hover:bg-white/[0.025]"
      }`}
    >
      <button
        type="button"
        onClick={onSelect}
        aria-pressed={selected}
        className={`flex min-w-0 items-center gap-2.5 pr-3 text-left outline-offset-[-2px] after:absolute after:inset-0 ${nested ? "pl-[26px]" : ""} ${faded}`}
      >
        {children}
      </button>
      <span aria-hidden className="relative h-full max-md:hidden">
        {lane}
      </span>
      <span className={`number text-right text-[13px] max-md:text-muted ${faded}`}>{time}</span>
      <span className={`number text-right text-[13px] text-muted max-md:hidden ${faded}`}>
        {cost ? money(cost) : ""}
      </span>
    </div>
  );
}

function Bar({ span, color, scale }: { span: Span; color: string; scale: Scale }) {
  const [from, to] = [scale.at(span.start), scale.at(span.end)];
  return (
    <i
      title={[
        `${LABELS[span.kind]}, ${duration(span.end - span.start)}`,
        span.attempt > 1 && `attempt ${span.attempt}`,
        span.note,
      ]
        .filter(Boolean)
        .join("\n")}
      className={`absolute top-[15px] z-[1] h-3 min-w-[3px] rounded-[3px] ${color} ${span.open ? "animate-pulse" : ""}`}
      style={{
        left: `min(${percent(from)}, calc(100% - 3px))`,
        width: `calc(${percent(to - from)} - 1px)`,
        background: span.kind === "interrupted" ? LOST : undefined,
      }}
    />
  );
}

function barColor(line: Row | Call, span: Span): string {
  if (span.kind === "failed" || span.kind === "interrupted") return "bg-problem";
  if (span.kind === "wait") return "bg-person";
  return "kind" in line ? { model: "bg-model", tool: "bg-tool" }[line.kind] : "bg-step";
}

function CallIcon({ call }: { call: Call }) {
  const Icon = call.kind === "model" ? Sparkles : call.name.includes("search") ? Search : Wrench;
  return (
    <Icon
      className={`size-[15px] shrink-0 ${call.kind === "model" ? "text-cyan" : "text-violet"}`}
    />
  );
}

function Trouble({ row, until }: { row: Row; until: number }) {
  const ended = (kind: Span["kind"]) =>
    row.spans.filter((span) => span.kind === kind && span.end <= until).length;
  const [lost, failed] = [ended("interrupted"), ended("failed")];
  const said = [
    lost > 0 && "worker lost",
    failed > 0 && (failed === 1 ? "failed once" : `failed ${failed} times`),
  ].filter(Boolean);
  if (said.length === 0) return null;
  return <span className="ml-2 text-[13px] font-normal text-rose">{said.join(", ")}</span>;
}

function costOf(row: Row): number | null {
  const costs = row.calls.filter((call) => call.kind === "model").map((call) => call.cost);
  return costs.includes(null) ? null : costs.reduce<number>((sum, cost) => sum + cost!, 0);
}

function counted(calls: Call[]): string {
  const model = calls.filter((call) => call.kind === "model").length;
  const tool = calls.length - model;
  const say = (count: number, what: string) => count && `${count} ${what}${count === 1 ? "" : "s"}`;
  return [say(model, "model call"), say(tool, "tool call")].filter(Boolean).join(", ");
}
