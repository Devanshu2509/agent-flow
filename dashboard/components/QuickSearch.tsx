"use client";

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { CirclePause, CircleX, type LucideIcon, Plus, Search } from "lucide-react";
import { useRouter } from "next/navigation";
import {
  createContext,
  type KeyboardEvent,
  type ReactNode,
  useContext,
  useEffect,
  useRef,
  useState,
} from "react";
import { listRuns, searchRuns } from "@/lib/api";
import { title } from "@/lib/format";
import { useQuestions, useSummary, useWorkflows } from "@/lib/queries";
import type { RunListed } from "@/lib/types";
import { runNote, runTitle } from "@/lib/words";
import { StatusIcon } from "./Status";
import { Trail } from "./Trail";

const Opener = createContext<() => void>(() => {});

export const useQuickSearch = () => useContext(Opener);

export function QuickSearch({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(false);
  useEffect(() => {
    function onKey(event: globalThis.KeyboardEvent) {
      if (event.key.toLowerCase() !== "k" || !(event.ctrlKey || event.metaKey)) return;
      event.preventDefault();
      setOpen((before) => !before);
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  return (
    <Opener value={() => setOpen(true)}>
      {children}
      {open && <Palette onClose={() => setOpen(false)} />}
    </Opener>
  );
}

interface Choice {
  id: string;
  href: string;
  label: string;
  note: string;
  icon: ReactNode;
  run?: RunListed;
}

const action = (href: string, label: string, note: string, Icon: LucideIcon): Choice => ({
  id: `go-${href}`,
  href,
  label,
  note,
  icon: <Icon className="size-[18px] shrink-0 text-muted" />,
});

function Palette({ onClose }: { onClose: () => void }) {
  const router = useRouter();
  const input = useRef<HTMLInputElement>(null);
  const [text, setText] = useState("");
  const wanted = useSettled(text.trim(), 150);
  const [at, setAt] = useState(0);

  const runs = useQuery({
    queryKey: ["search", wanted],
    queryFn: () =>
      wanted ? searchRuns(wanted) : listRuns({}, null, 5).then((page) => page.runs),
    placeholderData: keepPreviousData,
  });
  const waiting = useQuestions().data?.length ?? 0;
  const failed = useSummary().data?.by_status.failed ?? 0;
  const workflows = useWorkflows().data ?? [];

  useEffect(() => {
    const before = document.activeElement;
    input.current?.focus();
    return () => {
      if (before instanceof HTMLElement) before.focus();
    };
  }, []);

  const found: Choice[] = (runs.data ?? []).map((run) => ({
    id: run.id,
    href: `/runs/${run.id}`,
    label: runTitle(run),
    note: runNote(run),
    icon: <StatusIcon value={run.status} />,
    run,
  }));
  const matches = ({ label }: Choice) =>
    wanted.toLowerCase().split(/\s+/).every((word) => label.toLowerCase().includes(word));
  const actions = [
    action("/approvals", "Go through what’s waiting", waiting ? `${waiting} to answer` : "", CirclePause),
    ...workflows.map(({ name }) =>
      action(`/start?workflow=${encodeURIComponent(name)}`, `Start a ${title(name)} run`, "", Plus),
    ),
    action("/?status=failed", "Show failed runs", failed ? String(failed) : "", CircleX),
  ].filter(matches);
  const choices = [...found, ...actions];
  const current = choices[Math.min(at, choices.length - 1)];

  function pick(choice: Choice | undefined) {
    // What is listed can be the answer to what was typed a moment ago.
    if (!choice || (choice.run && (runs.isPlaceholderData || wanted !== text.trim()))) return;
    onClose();
    router.push(choice.href);
  }

  function onKeyDown(event: KeyboardEvent) {
    const move = { ArrowDown: 1, ArrowUp: -1 }[event.key];
    if (move && choices.length) {
      setAt((Math.min(at, choices.length - 1) + move + choices.length) % choices.length);
    } else if (event.key === "Enter") pick(current);
    else if (event.key === "Escape") onClose();
    // There is nothing else to tab to, and the page behind is out of reach.
    else if (event.key !== "Tab") return;
    event.preventDefault();
  }

  const group = (label: string, items: Choice[]) =>
    items.length > 0 && (
      <div role="group" aria-label={label}>
        <div className="px-4 pt-3 pb-1 text-[12.5px] text-muted">{label}</div>
        {items.map((choice) => (
          <div
            key={choice.id}
            id={choice.id}
            role="option"
            aria-selected={choice === current}
            onMouseMove={() => setAt(choices.indexOf(choice))}
            onClick={() => pick(choice)}
            ref={(element) => {
              if (choice === current) element?.scrollIntoView?.({ block: "nearest" });
            }}
            className={`mx-1.5 flex h-11 cursor-pointer items-center gap-2.5 rounded-lg px-3 text-sm ${
              choice === current ? "bg-[#383838]" : ""
            }`}
          >
            {choice.icon}
            <span className="shrink-0 font-medium max-sm:shrink max-sm:truncate">{choice.label}</span>
            <span className="truncate text-[13px] text-muted max-sm:hidden">{choice.note}</span>
            <span className="ml-auto flex shrink-0 items-center gap-2">
              {choice.run && (
                <span className="max-sm:hidden">
                  <Trail events={choice.run.trail} />
                </span>
              )}
              {choice === current && <kbd className="max-sm:hidden">Enter</kbd>}
            </span>
          </div>
        ))}
      </div>
    );

  return (
    <div
      className="fixed inset-0 z-50 bg-[#0f0f0f]/70 px-3 pt-[12vh] max-sm:pt-3"
      onMouseDown={(event) => event.target === event.currentTarget && onClose()}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Quick search"
        className="mx-auto flex max-h-[76vh] w-full max-w-[660px] flex-col overflow-hidden rounded-[13px] border border-[#484848] bg-surface shadow-2xl shadow-black"
      >
        <label className="flex h-[58px] shrink-0 items-center gap-3 border-b border-[#383838] px-4">
          <Search className="size-[19px] text-muted" />
          <input
            ref={input}
            value={text}
            maxLength={100}
            onChange={(event) => {
              setText(event.target.value);
              setAt(0);
            }}
            onKeyDown={onKeyDown}
            role="combobox"
            aria-expanded
            aria-controls="quick-choices"
            aria-activedescendant={current?.id}
            aria-label="Find a run or do something"
            placeholder="Find a run or do something"
            autoComplete="off"
            spellCheck={false}
            className="w-full bg-transparent text-[17px] caret-cyan outline-none placeholder:text-muted"
          />
        </label>
        <div id="quick-choices" role="listbox" aria-label="Results" className="overflow-y-auto pb-2">
          {runs.error && <p className="px-4 pt-3 text-rose">{runs.error.message}</p>}
          {runs.data?.length === 0 && wanted && !runs.isPlaceholderData && (
            <p className="px-4 pt-4 pb-1 text-muted">No run mentions “{wanted}”.</p>
          )}
          {group(wanted ? "Runs" : "Latest runs", found)}
          {group("Do something", actions)}
        </div>
        <div className="flex shrink-0 gap-4 border-t border-[#383838] px-4 py-2.5 text-[12.5px] text-muted max-sm:hidden">
          <span>
            <kbd>↑</kbd> <kbd>↓</kbd> Move
          </span>
          <span>
            <kbd>Enter</kbd> Open
          </span>
          <span>
            <kbd>Esc</kbd> Close
          </span>
        </div>
      </div>
    </div>
  );
}

/** The value once it has stopped changing. */
function useSettled(value: string, ms: number): string {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), ms);
    return () => clearTimeout(timer);
  }, [value, ms]);
  return settled;
}
