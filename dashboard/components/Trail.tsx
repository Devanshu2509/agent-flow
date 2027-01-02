import { KINDS, type Kind, LEGEND, toKinds } from "@/lib/activity";
import type { TrailEvent } from "@/lib/types";

const MOST = 40;

/** A run's latest events as small bars. */
export function Trail({ events }: { events: TrailEvent[] }) {
  const kinds = toKinds(events).slice(-MOST);
  const count = (kind: Kind) => kinds.filter((each) => each === kind).length;
  const said = LEGEND.filter((kind) => count(kind) > 0)
    .map((kind) => `${KINDS[kind].label} ${count(kind)}`)
    .join(", ");
  return (
    <span
      role="img"
      title={said}
      aria-label={`Activity: ${said || "none yet"}`}
      className="flex h-[18px] items-center gap-[2px]">
      {kinds.map((kind, index) => (
        <i
          key={index}
          className={`w-[3px] rounded-[1px] ${KINDS[kind].color}`}
          style={{ height: KINDS[kind].height }}
        />
      ))}
    </span>
  );
}

export function Legend({ className = "", short = false }: { className?: string; short?: boolean }) {
  return (
    <span className={`flex items-center gap-3.5 ${className}`}>
      {LEGEND.map((kind) => (
        <span
          key={kind}
          className={`flex items-center gap-1.5 ${kind === "done" && short ? "max-2xl:hidden" : ""}`}
        >
          <i className={`size-[7px] rounded-[2px] ${KINDS[kind].color}`} />
          {KINDS[kind].label}
        </span>
      ))}
    </span>
  );
}
