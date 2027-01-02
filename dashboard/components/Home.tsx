"use client";

import { keepPreviousData, useInfiniteQuery } from "@tanstack/react-query";
import { ChevronRight, CirclePause, Plus } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { listRuns } from "@/lib/api";
import { ago, duration, fullTime, money, title } from "@/lib/format";
import { useQuestions, useSummary, useWorkflows } from "@/lib/queries";
import { isOver, type RunListed, type RunStatus, type Summary } from "@/lib/types";
import { useNow } from "@/lib/useNow";
import { runNote, runTitle } from "@/lib/words";
import { Notice } from "./Notice";
import { Queue } from "./Queue";
import { StatusIcon } from "./Status";
import { TopBar } from "./TopBar";
import { Legend, Trail } from "./Trail";

const TABS: { status: RunStatus; label: string; rare?: boolean }[] = [
  { status: "waiting", label: "Needs you" },
  { status: "pending", label: "Queued", rare: true },
  { status: "running", label: "Running" },
  { status: "failed", label: "Failed" },
  { status: "completed", label: "Completed" },
  { status: "cancelled", label: "Cancelled" },
];

export function Home() {
  const params = useSearchParams();
  const status = params.get("status") ?? "";
  const workflow = params.get("workflow") ?? "";
  const summary = useSummary(workflow);
  return (
    <>
      <TopBar title={workflow ? title(workflow) : "Runs"} wideSearch>
        <Link
          href={workflow ? `/start?workflow=${encodeURIComponent(workflow)}` : "/start"}
          className="button button-main max-md:hidden"
        >
          <Plus className="size-4" />
          Start a run
        </Link>
      </TopBar>
      <div className="xl:grid xl:grid-cols-[minmax(0,1fr)_344px]">
        <main className="min-w-0 pb-6">
          <WaitingLink />
          {summary.data && <Totals day={summary.data.last_day} />}
          <Filters status={status} workflow={workflow} summary={summary.data} />
          <Runs key={`${status} ${workflow}`} status={status} workflow={workflow} />
        </main>
        <Queue className="hidden xl:block" />
      </div>
    </>
  );
}

function WaitingLink() {
  const waiting = useQuestions().data?.length ?? 0;
  if (waiting === 0) return null;
  return (
    <Link
      href="/approvals"
      className="mx-3.5 mt-3.5 flex items-center gap-3 rounded-xl border border-[#6b5224] bg-[#2a2317] p-3.5 text-[15px] font-semibold md:mx-6 xl:hidden"
    >
      <CirclePause className="size-[18px] text-amber" />
      {waiting === 1 ? "1 run needs you" : `${waiting} runs need you`}
      <ChevronRight className="ml-auto size-[18px]" />
    </Link>
  );
}

function Totals({ day }: { day: Summary["last_day"] }) {
  const most = Math.max(...day.hourly, 1);
  const tiles = [
    ["Runs in 24 h", day.started.toLocaleString()],
    ["Completed", day.completed.toLocaleString()],
    ["Typical time", day.typical_seconds === null ? "–" : duration(day.typical_seconds * 1000)],
    ["Model cost", money(day.cost_usd)],
  ];
  return (
    <section
      aria-label="Last 24 hours"
      className="flex items-end gap-x-9 gap-y-3 border-b border-line px-4 py-4 max-md:justify-between max-md:gap-x-3 md:px-6"
    >
      {tiles.map(([label, value]) => (
        <dl key={label}>
          <dt className="text-[12.5px] whitespace-nowrap text-muted max-md:text-xs">{label}</dt>
          <dd className="number text-[21px] leading-[1.35] font-medium whitespace-nowrap max-md:text-base">
            {value}
          </dd>
        </dl>
      ))}
      <figure className="min-w-0 flex-1 max-lg:hidden">
        <div
          role="img"
          aria-label={`Runs started in each of the last 24 hours, at most ${Math.max(...day.hourly)} in one`}
          className="flex h-[42px] items-end gap-[3px] border-b border-[#404040]"
        >
          {day.hourly.map((count, hour) => (
            <span
              key={hour}
              title={`${count} ${count === 1 ? "run" : "runs"}, ${hour === 23 ? "in the last hour" : `${24 - hour} h ago`}`}
              className="group flex h-full flex-1 items-end"
            >
              <i
                className="w-full rounded-t-[2px] bg-[#4a4a4a] group-hover:bg-muted"
                style={{ height: count ? `max(3px, ${(count / most) * 100}%)` : 0 }}
              />
            </span>
          ))}
        </div>
        <figcaption className="flex justify-between pt-1 text-[12.5px] text-muted">
          <span>24 h ago</span>
          <span>Runs started each hour</span>
          <span>Now</span>
        </figcaption>
      </figure>
    </section>
  );
}

function Filters({
  status,
  workflow,
  summary,
}: {
  status: string;
  workflow: string;
  summary?: Summary;
}) {
  const router = useRouter();
  const workflows = useWorkflows().data ?? [];
  const counts = summary?.by_status;
  const all = counts && Object.values(counts).reduce((sum, count) => sum + count, 0);
  const address = (to: { status?: string; workflow?: string }) => {
    const query = new URLSearchParams();
    for (const [name, value] of Object.entries({ status, workflow, ...to })) {
      if (value) query.set(name, value);
    }
    return query.size ? `/?${query}` : "/";
  };
  const tab = (value: string, label: string, count: number | undefined) => (
    <Link
      key={value}
      href={address({ status: value })}
      replace
      scroll={false}
      aria-current={status === value ? "true" : undefined}
      className={`flex h-[30px] shrink-0 items-center gap-2 rounded-md px-2.5 font-medium ${
        status === value ? "bg-raised text-white" : "text-muted hover:text-ink"
      }`}
    >
      {label}
      {count !== undefined && (
        <span className="number text-xs opacity-75">{count.toLocaleString()}</span>
      )}
    </Link>
  );
  return (
    <div className="flex items-center gap-1 overflow-x-auto px-2.5 py-2.5 [scrollbar-width:none] md:px-[18px]">
      <nav aria-label="Filter by status" className="flex gap-1">
        {tab("", "All", all)}
        {TABS.filter((each) => !each.rare || counts?.[each.status] || status === each.status).map(
          (each) => tab(each.status, each.label, counts && (counts[each.status] ?? 0)),
        )}
      </nav>
      {workflows.length > 1 && (
        <select
          aria-label="Workflow"
          value={workflow}
          onChange={(event) =>
            router.replace(address({ workflow: event.target.value }), { scroll: false })
          }
          className="ml-auto h-[30px] shrink-0 rounded-md border border-edge bg-page px-2 text-soft md:hidden"
        >
          <option value="">Any workflow</option>
          {workflows.map(({ name }) => (
            <option key={name} value={name}>
              {title(name)}
            </option>
          ))}
        </select>
      )}
    </div>
  );
}

const COLUMNS =
  "grid grid-cols-[30px_minmax(0,1fr)_auto] px-4 md:px-6 lg:grid-cols-[30px_minmax(0,1fr)_224px_84px_72px_92px]";

function Runs({ status, workflow }: { status: string; workflow: string }) {
  const now = useNow(1000);
  const runs = useInfiniteQuery({
    queryKey: ["runs", { status, workflow }],
    queryFn: ({ pageParam }) => listRuns({ status, workflow }, pageParam),
    initialPageParam: null as string | null,
    getNextPageParam: (page) => page.next_cursor,
    // Every loaded page is fetched again, so a longer list is refreshed less often.
    refetchInterval: (query) => 2000 * (query.state.data?.pages.length ?? 1),
    placeholderData: keepPreviousData,
  });
  const found = runs.data?.pages.flatMap((page) => page.runs) ?? [];
  return (
    <>
      {runs.error && (
        <div className="mx-4 mb-3 md:mx-6">
          <Notice bad>{runs.error.message}</Notice>
        </div>
      )}
      {runs.isPending && <Loading />}
      {runs.data && found.length === 0 && <Nothing filtered={Boolean(status || workflow)} />}
      {found.length > 0 && (
        <>
          <div aria-hidden className={`${COLUMNS} pb-1.5 text-[12.5px] text-muted max-lg:hidden`}>
            <span />
            <span className="flex justify-between pr-5">
              Run
              <Legend short className="max-[1439px]:hidden" />
            </span>
            <span>Activity</span>
            <span className="text-right">Time</span>
            <span className="text-right">Cost</span>
            <span className="text-right">Started</span>
          </div>
          <ul>
            {found.map((run) => (
              <RunRow key={run.id} run={run} now={now} />
            ))}
          </ul>
        </>
      )}
      {runs.hasNextPage && (
        <button
          type="button"
          onClick={() => runs.fetchNextPage()}
          disabled={runs.isFetchingNextPage}
          className="button mx-auto mt-5 flex"
        >
          {runs.isFetchingNextPage ? "Loading…" : "Show older runs"}
        </button>
      )}
    </>
  );
}

function RunRow({ run, now }: { run: RunListed; now: number }) {
  const over = isOver(run.status);
  const took = (over ? Date.parse(run.updated_at) : now) - Date.parse(run.created_at);
  return (
    <li
      className={`${COLUMNS} relative items-center border-t border-[#2a2a2a] py-2 has-focus-visible:bg-surface hover:bg-surface max-lg:py-3`}
    >
      <StatusIcon value={run.status} />
      <div className="min-w-0 pr-4">
        <Link
          href={`/runs/${run.id}`}
          className="block truncate text-sm font-medium outline-offset-[-2px] after:absolute after:inset-0"
        >
          {runTitle(run)}
        </Link>
        <p
          className={`truncate text-[12.5px] ${run.status === "failed" ? "text-rose" : "text-muted"}`}
        >
          {runNote(run)}
        </p>
      </div>
      <span className="max-lg:hidden">
        <Trail events={run.trail} />
      </span>
      <span className="number text-right whitespace-nowrap max-lg:text-muted">{duration(took)}</span>
      <span className={`number text-right max-lg:hidden ${run.cost_usd ? "" : "text-muted"}`}>
        {money(run.cost_usd)}
      </span>
      <span className="text-right text-muted max-lg:hidden" title={fullTime(run.created_at)}>
        {ago(run.created_at, now)}
      </span>
    </li>
  );
}

function Nothing({ filtered }: { filtered: boolean }) {
  return (
    <div className="border-t border-[#2a2a2a] px-6 py-20 text-center">
      <p className="text-[15px] font-medium">{filtered ? "No runs here" : "Nothing has run yet"}</p>
      <p className="mt-1 text-muted">
        {filtered ? "No runs match these filters." : "Start one, and you can follow every step."}
      </p>
      <Link href={filtered ? "/" : "/start"} className="button mt-4">
        {filtered ? "Show all runs" : "Start a run"}
      </Link>
    </div>
  );
}

function Loading() {
  return (
    <div role="status" aria-label="Loading runs">
      {[52, 40, 60, 46, 56].map((width) => (
        <div key={width} className={`${COLUMNS} h-[53px] items-center border-t border-[#2a2a2a]`}>
          <i className="size-[18px] rounded-full bg-surface" />
          <i className="h-3 animate-pulse rounded bg-surface" style={{ width: `${width}%` }} />
        </div>
      ))}
    </div>
  );
}
