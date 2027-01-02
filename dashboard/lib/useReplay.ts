import { useEffect, useState } from "react";

const TICK_MS = 450;

/** Steps through the first `total` events. A position of null means the latest one. */
export function useReplay(total: number) {
  const [position, setPosition] = useState<number | null>(null);
  const [playing, setPlaying] = useState(false);

  useEffect(() => {
    if (!playing) return;
    const timer = setInterval(() => {
      setPosition((now) => (now === null || now + 1 >= total ? null : now + 1));
    }, TICK_MS);
    return () => clearInterval(timer);
  }, [playing, total]);

  // Reaching the end goes back to following the run.
  if (playing && position === null) setPlaying(false);

  function go(to: number) {
    setPlaying(false);
    setPosition(to >= total ? null : Math.max(1, to));
  }

  return {
    /** How many events have happened at this point. */
    at: position ?? total,
    replaying: position !== null,
    playing,
    go,
    latest: () => go(total),
    toggle() {
      if (!playing && position === null) setPosition(1);
      setPlaying(!playing && total > 1);
    },
  };
}
