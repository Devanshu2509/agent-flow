import type { ReactNode } from "react";

export function Notice({ children, bad = false }: { children: ReactNode; bad?: boolean }) {
  return (
    <div
      role={bad ? "alert" : "status"}
      className={`rounded-[10px] border px-4 py-3 wrap-anywhere ${
        bad ? "border-problem/50 bg-problem/10" : "border-edge bg-surface"
      }`}
    >
      {children}
    </div>
  );
}
