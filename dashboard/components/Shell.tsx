"use client";

import {
  CirclePause,
  Headphones,
  Inbox,
  List,
  type LucideIcon,
  Plus,
  Workflow as WorkflowIcon,
} from "lucide-react";
import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import type { ReactNode } from "react";
import { INBOX_LIMIT } from "@/lib/api";
import { title } from "@/lib/format";
import { useQuestions, useSummary, useWorkflows } from "@/lib/queries";
import { ClientOnly } from "./ClientOnly";
import { Mark } from "./Mark";
import { QuickSearch } from "./QuickSearch";

const LINKS: { href: string; label: string; short: string; icon: LucideIcon }[] = [
  { href: "/", label: "Runs", short: "Runs", icon: List },
  { href: "/approvals", label: "Approvals", short: "Approvals", icon: CirclePause },
  { href: "/start", label: "Start a run", short: "Start", icon: Plus },
];

const ICONS: Record<string, LucideIcon> = { support_triage: Headphones, ticket_intake: Inbox };

const isHere = (href: string, path: string) =>
  href === "/" ? path === "/" || path.startsWith("/runs") : path === href;

export function Shell({ children }: { children: ReactNode }) {
  const path = usePathname();
  // A run's own page needs the room, and has a way back.
  const tabs = !path.startsWith("/runs/");
  return (
    <QuickSearch>
      <div className="md:grid md:grid-cols-[212px_minmax(0,1fr)]">
        <aside className="sticky top-0 hidden h-dvh flex-col gap-0.5 overflow-y-auto border-r border-line bg-side px-3 py-4 md:flex">
          <Link
            href="/"
            className="mb-3.5 flex items-center gap-2.5 px-2 py-0.5 text-[15px] font-semibold"
          >
            <Mark className="size-[22px]" />
            AgentFlow
          </Link>
          <ClientOnly>
            <SideLinks path={path} />
            <Connection />
          </ClientOnly>
        </aside>
        <div className={`min-w-0 ${tabs ? "max-md:pb-[calc(4rem+env(safe-area-inset-bottom))]" : ""}`}>
          {children}
        </div>
      </div>
      {tabs && (
        <ClientOnly>
          <Tabs path={path} />
        </ClientOnly>
      )}
    </QuickSearch>
  );
}

function SideLinks({ path }: { path: string }) {
  const chosen = useSearchParams().get("workflow");
  const workflows = useWorkflows();
  const summary = useSummary();
  const look = (here: boolean) =>
    `flex h-[34px] items-center gap-2.5 rounded-[7px] px-2 font-medium ${
      here ? "bg-raised text-white" : "text-muted hover:bg-surface hover:text-ink"
    }`;
  return (
    <>
      <nav aria-label="Main" className="space-y-0.5">
        {LINKS.map(({ href, label, icon: Icon }) => {
          const here = isHere(href, path) && !(path === "/" && chosen);
          return (
            <Link key={href} href={href} aria-current={here ? "page" : undefined} className={look(here)}>
              <Icon className="size-[17px]" />
              {label}
              {href === "/approvals" && <Waiting className="ml-auto h-[18px] px-[7px]" />}
            </Link>
          );
        })}
      </nav>
      {workflows.data && workflows.data.length > 0 && (
        <nav aria-label="Workflows" className="space-y-0.5">
          <h2 className="px-2 pt-5 pb-1.5 text-[12.5px] text-muted">Workflows</h2>
          {workflows.data.map(({ name }) => {
            const Icon = ICONS[name] ?? WorkflowIcon;
            const here = path === "/" && chosen === name;
            return (
              <Link
                key={name}
                href={`/?workflow=${encodeURIComponent(name)}`}
                aria-current={here ? "page" : undefined}
                className={look(here)}
              >
                <Icon className="size-[17px] shrink-0" />
                <span className="truncate">{title(name)}</span>
                <span className="number ml-auto text-xs">
                  {summary.data && (summary.data.by_workflow[name] ?? 0).toLocaleString()}
                </span>
              </Link>
            );
          })}
        </nav>
      )}
    </>
  );
}

function Waiting({ className }: { className: string }) {
  const waiting = useQuestions().data?.length ?? 0;
  if (waiting === 0) return null;
  return (
    <span
      className={`number flex items-center justify-center rounded-full bg-amber text-xs font-semibold text-[#231600] ${className}`}
    >
      {waiting === INBOX_LIMIT ? `${waiting}+` : waiting}
      <span className="sr-only"> waiting</span>
    </span>
  );
}

function Connection() {
  const { isError, failureCount, isSuccess } = useQuestions();
  const down = isError || failureCount > 0;
  if (!down && !isSuccess) return null;
  return (
    <p role="status" className="mt-auto flex items-center gap-2.5 px-2 pt-4 text-[12.5px] text-muted">
      <i className={`size-[7px] rounded-full ring-3 ${down ? "bg-red ring-red/20" : "bg-green ring-green/20"}`} />
      {down ? "API not answering" : "API connected"}
    </p>
  );
}

function Tabs({ path }: { path: string }) {
  return (
    <nav
      aria-label="Main"
      className="fixed inset-x-0 bottom-0 z-30 flex justify-around border-t border-line bg-side pb-[env(safe-area-inset-bottom)] md:hidden"
    >
      {LINKS.map(({ href, short, icon: Icon }) => {
        const here = isHere(href, path);
        return (
          <Link
            key={href}
            href={href}
            aria-current={here ? "page" : undefined}
            className={`relative flex h-16 w-24 flex-col items-center justify-center gap-1 text-xs ${here ? "text-white" : "text-muted"}`}
          >
            <Icon className="size-[21px]" />
            {short}
            {href === "/approvals" && (
              <Waiting className="absolute top-2 left-[52px] h-4 min-w-4 px-1 text-[11px]" />
            )}
          </Link>
        );
      })}
    </nav>
  );
}
