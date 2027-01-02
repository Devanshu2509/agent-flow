import { useSyncExternalStore } from "react";

const KEY = "agentflow.name";
const listeners = new Set<() => void>();

function subscribe(listener: () => void) {
  listeners.add(listener);
  window.addEventListener("storage", listener);
  return () => {
    listeners.delete(listener);
    window.removeEventListener("storage", listener);
  };
}

function save(name: string) {
  localStorage.setItem(KEY, name);
  listeners.forEach((listener) => listener());
}

/** The name this browser's answers are signed with. Empty until someone gives one. */
export function useName(): [string, (name: string) => void] {
  const name = useSyncExternalStore(
    subscribe,
    () => localStorage.getItem(KEY) ?? "",
    () => "",
  );
  return [name, save];
}
