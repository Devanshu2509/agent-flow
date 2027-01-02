import { Pause, Play, SkipBack, SkipForward } from "lucide-react";
import { KINDS, type Kind } from "@/lib/activity";
import type { useReplay } from "@/lib/useReplay";
import { Legend } from "./Trail";

interface Props {
  kinds: Kind[];
  replay: ReturnType<typeof useReplay>;
  caption: string;
  live: boolean;
  className?: string;
}

const TALL = 38 / 18;

export function ReplayBar({ kinds, replay, caption, live, className = "" }: Props) {
  const { at, go, playing, replaying } = replay;
  const total = kinds.length;
  const small = "button w-[34px] px-0 max-md:size-[42px]";
  return (
    <section
      aria-label="Replay"
      className={`grid gap-x-6 gap-y-3.5 border-line bg-side px-4 py-3.5 max-md:border-b md:grid-cols-[auto_minmax(0,1fr)_auto] md:items-center md:border-t md:px-6 ${className}`}
    >
      <div className="flex items-center gap-2 max-md:order-2">
        <button type="button" onClick={() => go(at - 1)} disabled={at <= 1} aria-label="Previous event" className={small}>
          <SkipBack className="size-[15px]" />
        </button>
        <button
          type="button"
          onClick={replay.toggle}
          disabled={total < 2}
          aria-label={playing ? "Pause" : "Play"}
          className="button button-main size-[42px] rounded-full px-0"
        >
          {playing ? <Pause className="size-[17px]" /> : <Play className="size-[17px]" />}
        </button>
        <button type="button" onClick={() => go(at + 1)} disabled={!replaying} aria-label="Next event" className={small}>
          <SkipForward className="size-[15px]" />
        </button>
        <span className="number ml-1.5 whitespace-nowrap">
          {at} <span className="text-muted">/ {total}</span>
        </span>
        {replaying && (
          <button type="button" onClick={replay.latest} className="button ml-auto md:hidden">
            {live ? "Back to live" : "To the end"}
          </button>
        )}
      </div>

      <div className="min-w-0">
        <div className="relative flex h-[46px] items-center justify-between rounded-md has-focus-visible:outline-2 has-focus-visible:outline-offset-4 has-focus-visible:outline-cyan">
          {kinds.map((kind, index) => (
            <i
              key={index}
              className={`max-w-2 min-w-px flex-1 rounded-[2px] ${KINDS[kind].color} ${
                index >= at ? "opacity-35" : ""
              } ${index === at - 1 ? "outline-2 outline-offset-2 outline-white" : ""} ${
                total <= 60 ? "mx-0.5" : ""
              }`}
              style={{ height: KINDS[kind].height * TALL }}
            />
          ))}
          <input
            type="range"
            min={1}
            max={Math.max(total, 1)}
            value={at}
            onChange={(event) => go(Number(event.target.value))}
            aria-label="Event"
            aria-valuetext={`${at} of ${total}: ${caption}`}
            className="absolute inset-0 m-0 w-full cursor-pointer opacity-0"
          />
        </div>
        <div className="mt-2 flex items-center gap-4 text-[12.5px] text-muted">
          <span className="truncate text-ink">{caption}</span>
          <Legend className="ml-auto max-xl:hidden" />
        </div>
      </div>

      <div className="w-[134px] max-md:hidden">
        {replaying ? (
          <button type="button" onClick={replay.latest} className="button w-full">
            {live && <i className="size-[7px] rounded-full bg-green ring-3 ring-green/20" />}
            {live ? "Back to live" : "To the end"}
          </button>
        ) : (
          live && (
            <p className="flex items-center justify-center gap-2.5 text-muted">
              <i className="size-[7px] rounded-full bg-green ring-3 ring-green/20" />
              Live
            </p>
          )
        )}
      </div>
    </section>
  );
}
