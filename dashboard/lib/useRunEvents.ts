import { useEffect, useRef, useState } from "react";
import { isEnding, type RunEvent } from "./types";

const RETRY_MS = 3000;

/** Follows a run's events. `over` is whether the run has ended, so a run that is continued
 * after failing is followed again. */
export function useRunEvents(runId: string, over: boolean) {
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [connected, setConnected] = useState(false);
  const last = useRef<RunEvent | null>(null);

  useEffect(() => {
    const seenAll = () => last.current !== null && isEnding(last.current);
    if (over && seenAll()) return;
    let source: EventSource;
    let retry: ReturnType<typeof setTimeout>;

    function open() {
      source = new EventSource(`/api/runs/${runId}/stream?after=${last.current?.seq ?? 0}`);
      source.onopen = () => setConnected(true);
      source.onmessage = (message: MessageEvent<string>) => {
        const event = JSON.parse(message.data) as RunEvent;
        if (event.seq <= (last.current?.seq ?? 0)) return;
        last.current = event;
        setEvents((before) => [...before, event]);
      };
      source.onerror = () => {
        setConnected(false);
        // The browser reconnects by itself after a dropped connection, but gives up on an error
        // answer, which is what it gets while the API restarts.
        if (source.readyState === EventSource.CLOSED && !seenAll()) {
          retry = setTimeout(open, RETRY_MS);
        }
      };
    }

    open();
    return () => {
      clearTimeout(retry);
      source.close();
      setConnected(false);
    };
  }, [runId, over]);

  return { events, connected };
}
