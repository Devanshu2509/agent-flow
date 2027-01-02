"use client";

import { type ReactNode, useSyncExternalStore } from "react";

const never = () => () => {};

/** For parts that need the browser's clock, storage or freshly loaded data, which the server can't
 * draw the same way. */
export function ClientOnly({ children }: { children: ReactNode }) {
  const ready = useSyncExternalStore(
    never,
    () => true,
    () => false,
  );
  return ready ? children : null;
}
