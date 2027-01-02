"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, CirclePause, CircleX, Copy, RotateCw } from "lucide-react";
import Link from "next/link";
import { type ReactNode, useEffect, useRef, useState } from "react";
import { toKinds, toTrail } from "@/lib/activity";
import { ApiError, cancelRun, getRun, replayRun } from "@/lib/api";
import { duration, fullTime, money, title } from "@/lib/format";
import { momentAt } from "@/lib/moment";
import { useWorkflows } from "@/lib/queries";
import { toRows, toScale } from "@/lib/timeline";
import { isOver, type Question, type Run, type RunEvent } from "@/lib/types";
import { useNow } from "@/lib/useNow";
import { useReplay } from "@/lib/useReplay";
import { useRunEvents } from "@/lib/useRunEvents";
import { eventNote, replyIn, runTitle } from "@/lib/words";
import { AnswerButtons, type Outcome } from "./AnswerButtons";
import { Data } from "./Data";
import { EventLog } from "./EventLog";
import { Inspector } from "./Inspector";
import { Notice } from "./Notice";
import { OutcomeNotice } from "./OutcomeNotice";
import { ReplayBar } from "./ReplayBar";
import { Timeline } from "./Timeline";
import { TopBar } from "./TopBar";

const HOME = { href: "/", label: "Runs" };
const TABS = ["Timeline", "Events", "Input", "Output"] as const;

export function RunView({ id }: { id: string }) {
  const run = useQuery({
    queryKey: ["run", id],
    queryFn: () => getRun(id),
    // The stream says when something changed. This only covers a stream that is down.
    refetchInterval: ({ state }) => (state.data && isOver(state.data.status) ? false : 10_000),
  });
  if (run.data) return <Details run={run.data} />;
  const missing = run.error instanceof ApiError && [404, 422].includes(run.error.status);
  return (
    <>
      <TopBar title="Run" parent={HOME} />
      <main className="p-4 md:p-6">
        {run.error ? (
          <Notice bad>{missing ? "There is no run with this address." : run.error.message}</Notice>
        ) : (
          <p className="text-muted">Loading…</p>
        )}
      </main>
    </>
  );
}

function Details({ run }: { run: Run }) {
  const queries = useQueryClient();
  const over = isOver(run.status);
  const { events, connected } = useRunEvents(run.id, over);
  const replay = useReplay(events.length);
  const now = useNow(over ? null : 250);
  const [tab, setTab] = useState<(typeof TABS)[number]>("Timeline");
  const tabs = useRef<(HTMLButtonElement | null)[]>([]);
  const [outcome, setOutcome] = useState<Outcome | null>(null);
  const seen = events.length;

  useEffect(() => {
    if (!seen) return;
    // Events come in bursts, so wait for a quiet moment.
    const timer = setTimeout(() => {
      void queries.invalidateQueries({ queryKey: ["run", run.id] });
      void queries.invalidateQueries({ queryKey: ["questions"] });
    }, 100);
    return () => clearTimeout(timer);
  }, [queries, run.id, seen]);

  const changed = (updated: Run) => queries.setQueryData(["run", run.id], updated);
  const cancel = useMutation({ mutationFn: () => cancelRun(run.id), onSuccess: changed });
  const retry = useMutation({ mutationFn: () => replayRun(run.id), onSuccess: changed });
  const problem = cancel.error ?? retry.error;

  const started = Date.parse(run.created_at);
  const last = events.at(-1);
  const end = over
    ? Date.parse(run.updated_at)
    : Math.max(now, last ? Date.parse(last.created_at) : started);
  const question = run.status === "waiting" ? openQuestion(run.id, events) : null;
  const reply = question && replyIn(question);

  const happened = events.slice(0, replay.at);
  const current = happened.at(-1);
  const moment = momentAt(happened);
  const kinds = toKinds(events.map(toTrail));
  const lost = current?.type === "StepStarted" && kinds[replay.at - 1] === "problem";
  const rows = toRows(events, end);
  const reached = new Set(rows.map((row) => row.id));
  const workflow = useWorkflows().data?.find(
    ({ name, version }) => name === run.workflow && version === run.workflow_version,
  );
  const ahead = over ? [] : (workflow?.steps.filter((id) => !reached.has(id)) ?? []);

  return (
    <>
      <TopBar title={runTitle(run)} parent={HOME}>
        {!over && <CancelButton busy={cancel.isPending} onCancel={() => cancel.mutate()} />}
      </TopBar>
      <main className="flex min-h-[calc(100dvh-58px)] flex-col">
        {(problem || outcome) && (
          <div className="space-y-2 border-b border-line px-4 py-3 md:px-6">
            {problem && <Notice bad>{problem.message}</Notice>}
            {outcome && <OutcomeNotice outcome={outcome} />}
          </div>
        )}
        {question && (
          <Banner
            tone="border-[#4d3c1c] bg-[#2a2317]"
            icon={<CirclePause className="size-[18px] shrink-0 text-amber" />}
            heading={reply ? `The reply to ${reply.to} is ready` : question.prompt}
            note={reply ? "Nothing is sent until you approve it." : "The run waits for your answer."}
          >
            <Link href={`/approvals?q=${question.id}`} className="button">
              {reply ? "Read the reply" : "See details"}
            </Link>
            <AnswerButtons
              question={question}
              // The page itself shows a run carrying on.
              onOutcome={(result) => setOutcome(result.error === undefined ? null : result)}
            />
          </Banner>
        )}
        {run.status === "failed" && (
          <Banner
            tone="border-problem/40 bg-problem/10"
            icon={<CircleX className="size-[18px] shrink-0 text-red" />}
            heading={run.current_step ? `${title(run.current_step)} failed` : "This run failed"}
            note={run.error ?? ""}
          >
            <button
              type="button"
              onClick={() => retry.mutate()}
              disabled={retry.isPending}
              className="button button-main"
            >
              <RotateCw className="size-[15px]" />
              {run.current_step ? `Try ${title(run.current_step)} again` : "Try again"}
            </button>
          </Banner>
        )}

        <dl className="flex gap-x-9 gap-y-2 border-b border-line px-4 py-3 max-md:flex-wrap md:px-6">
          <Fact label="Workflow">
            {title(run.workflow)} v{run.workflow_version}
          </Fact>
          <Fact label={over ? "Took" : "Running for"} mono>
            {duration(end - started)}
          </Fact>
          <Fact label="Tokens in / out" mono show="max-md:hidden">
            {run.tokens_in.toLocaleString()} / {run.tokens_out.toLocaleString()}
          </Fact>
          <Fact label="Model cost" mono>
            {money(run.cost_usd)}
          </Fact>
          <Fact label="Started" show="max-lg:hidden">
            {fullTime(run.created_at)}
          </Fact>
          <Fact label="Run ID" mono show="max-lg:hidden">
            <CopyId id={run.id} />
          </Fact>
        </dl>

        <div className="flex-1 max-md:order-2 xl:grid xl:grid-cols-[minmax(0,1fr)_340px]">
          <div className="min-w-0 pb-4">
            <div
              role="tablist"
              aria-label="Parts of the run"
              className="flex h-[42px] gap-5 border-b border-line px-4 md:px-6"
            >
              {TABS.map((each, index) => (
                <button
                  key={each}
                  type="button"
                  role="tab"
                  aria-selected={each === tab}
                  tabIndex={each === tab ? 0 : -1}
                  ref={(element) => {
                    tabs.current[index] = element;
                  }}
                  onClick={() => setTab(each)}
                  onKeyDown={({ key }) => {
                    const move = { ArrowRight: 1, ArrowLeft: -1 }[key];
                    if (!move) return;
                    const next = (index + move + TABS.length) % TABS.length;
                    setTab(TABS[next]!);
                    tabs.current[next]?.focus();
                  }}
                  className={`border-y-2 border-t-transparent font-medium outline-offset-[-2px] ${
                    each === tab
                      ? "border-cyan text-white"
                      : "border-transparent text-muted hover:text-ink"
                  }`}
                >
                  {each}
                </button>
              ))}
            </div>
            <div role="tabpanel" aria-label={tab}>
              {tab === "Timeline" && (
                <>
                  {rows.length === 0 && (
                    <p className="px-4 py-6 text-muted md:px-6">
                      {connected ? "Waiting for the first event." : "Connecting…"}
                    </p>
                  )}
                  {rows.length > 0 && (
                    <Timeline
                      rows={rows}
                      ahead={ahead}
                      statuses={moment.steps}
                      scale={toScale(rows, started, end)}
                      start={started}
                      end={end}
                      moment={
                        replay.replaying && current
                          ? { seq: current.seq, time: Date.parse(current.created_at) }
                          : null
                      }
                      selected={replay.replaying ? (current?.seq ?? null) : null}
                      onSelect={(seq) => replay.go(events.findIndex((each) => each.seq === seq) + 1)}
                    />
                  )}
                </>
              )}
              {tab === "Events" && (
                <EventLog
                  events={events}
                  kinds={kinds}
                  start={started}
                  until={current?.seq ?? Infinity}
                />
              )}
              {tab === "Input" && (
                <div className="max-w-3xl px-4 py-5 md:px-6">
                  <Data value={run.input} />
                </div>
              )}
              {tab === "Output" && (
                <div className="max-w-3xl px-4 py-5 md:px-6">
                  {run.output ? (
                    <Data value={run.output} />
                  ) : (
                    <p className="text-muted">
                      {over ? "This run ended without one." : "There is one once the run completes."}
                    </p>
                  )}
                </div>
              )}
            </div>
          </div>
          {current && <Inspector event={current} lost={lost} rows={rows} moment={moment} />}
        </div>

        {seen > 0 && (
          <ReplayBar
            kinds={kinds}
            replay={replay}
            caption={current ? eventNote(current, lost) : ""}
            live={!over}
            className="z-20 max-md:order-1 md:sticky md:bottom-0"
          />
        )}
      </main>
    </>
  );
}

function Banner({
  tone,
  icon,
  heading,
  note,
  children,
}: {
  tone: string;
  icon: ReactNode;
  heading: string;
  note: string;
  children: ReactNode;
}) {
  return (
    <section
      className={`flex flex-wrap items-center gap-x-3.5 gap-y-3 border-b px-4 py-3 md:px-6 ${tone}`}
    >
      {icon}
      <div className="min-w-0 flex-1 basis-56">
        <h2 className="text-sm font-semibold wrap-anywhere">{heading}</h2>
        <p className="wrap-anywhere text-muted">{note}</p>
      </div>
      <div className="flex flex-wrap gap-2">{children}</div>
    </section>
  );
}

function Fact({
  label,
  mono = false,
  show = "",
  children,
}: {
  label: string;
  mono?: boolean;
  show?: string;
  children: ReactNode;
}) {
  return (
    <div className={`whitespace-nowrap ${show}`}>
      <dt className="text-[12.5px] text-muted">{label}</dt>
      <dd className={mono ? "number" : ""}>{children}</dd>
    </div>
  );
}

function CopyId({ id }: { id: string }) {
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    if (!copied) return;
    const timer = setTimeout(() => setCopied(false), 1500);
    return () => clearTimeout(timer);
  }, [copied]);
  return (
    <button
      type="button"
      title={id}
      aria-label={copied ? "Copied" : "Copy the run's ID"}
      onClick={() => navigator.clipboard.writeText(id).then(() => setCopied(true), () => {})}
      className="flex items-center gap-2 hover:text-white"
    >
      {id.slice(0, 8)}
      {copied ? (
        <Check className="size-[13px] text-green" />
      ) : (
        <Copy className="size-[13px] text-muted" />
      )}
    </button>
  );
}

function CancelButton({ busy, onCancel }: { busy: boolean; onCancel: () => void }) {
  const [asking, setAsking] = useState(false);
  if (!asking) {
    return (
      <button type="button" onClick={() => setAsking(true)} className="button">
        Cancel run
      </button>
    );
  }
  return (
    <>
      <button
        type="button"
        onClick={onCancel}
        disabled={busy}
        className="button border-problem bg-problem text-white hover:bg-[#e5495a]"
      >
        Stop it for good
      </button>
      <button type="button" onClick={() => setAsking(false)} disabled={busy} className="button">
        Keep
      </button>
    </>
  );
}

function openQuestion(runId: string, events: RunEvent[]): Question | null {
  const asked = events.findLast((event) => event.type === "ApprovalRequested");
  if (!asked) return null;
  const { approval_id, prompt, context, expires_at } = asked.payload;
  const answered = events.some(
    (event) => event.type === "ApprovalDecided" && event.payload.approval_id === approval_id,
  );
  if (answered) return null;
  return {
    id: String(approval_id),
    run_id: runId,
    prompt: String(prompt),
    context: (context ?? {}) as Question["context"],
    created_at: asked.created_at,
    expires_at: typeof expires_at === "string" ? expires_at : null,
  };
}
