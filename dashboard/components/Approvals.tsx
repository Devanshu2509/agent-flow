"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowRight, BookOpen, ChevronDown, ChevronUp, Send, Ticket, UserRound } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { type ReactNode, useEffect, useEffectEvent, useState } from "react";
import { toTrail } from "@/lib/activity";
import { getRun, INBOX_LIMIT, listEvents } from "@/lib/api";
import { due, fullTime, title } from "@/lib/format";
import { useQuestions } from "@/lib/queries";
import type { Question, RunEvent } from "@/lib/types";
import { useName } from "@/lib/useName";
import { useNow } from "@/lib/useNow";
import { questionTitle, replyIn } from "@/lib/words";
import { AnswerButtons, type Outcome } from "./AnswerButtons";
import { Data } from "./Data";
import { Notice } from "./Notice";
import { OutcomeNotice } from "./OutcomeNotice";
import { TopBar } from "./TopBar";
import { Trail } from "./Trail";

/** One question at a time, next to what is needed to answer it. */
export function Approvals() {
  const asked = useSearchParams().get("q");
  const { data, error } = useQuestions();
  const [picked, setPicked] = useState<{ id: string | null; from: string | null }>({
    id: asked,
    from: asked,
  });
  // Another link to this page was followed while it was open.
  if (picked.from !== asked) setPicked({ id: asked, from: asked });
  const [answered, setAnswered] = useState<ReadonlySet<string>>(new Set());
  const [outcome, setOutcome] = useState<Outcome | null>(null);
  const [comment, setComment] = useState("");

  const open = data?.filter(({ id }) => !answered.has(id)) ?? [];
  const index = picked.id === null ? 0 : open.findIndex(({ id }) => id === picked.id);
  const current = open[index];
  // Kept, because the list could change under someone who is still reading.
  if (current && picked.id === null) setPicked({ ...picked, id: current.id });

  function show(question: Question | undefined) {
    setPicked({ id: question?.id ?? null, from: asked });
    setComment("");
  }

  function onOutcome(result: Outcome) {
    setOutcome(result);
    if (result.error !== undefined) return;
    const { id } = result.question;
    setAnswered((before) => new Set(before).add(id));
    const at = open.findIndex((question) => question.id === id);
    show(open[at + 1] ?? open[at - 1]);
  }

  const onKey = useEffectEvent((event: KeyboardEvent) => {
    const { target } = event;
    const typing = target instanceof HTMLElement && target.closest("input, textarea, select");
    if (typing || event.ctrlKey || event.metaKey || event.altKey) return;
    if (event.key === "j" && open[index + 1]) show(open[index + 1]);
    if (event.key === "k" && index > 0) show(open[index - 1]);
  });
  useEffect(() => {
    const listen = (event: KeyboardEvent) => onKey(event);
    window.addEventListener("keydown", listen);
    return () => window.removeEventListener("keydown", listen);
  }, []);

  const many = data?.length === INBOX_LIMIT ? `${open.length}+` : open.length;
  return (
    <div className="flex flex-col md:h-dvh">
      <TopBar title={current ? questionTitle(current) : "Approvals"}>
        {current && (
          <>
            <span className="whitespace-nowrap text-muted">
              {index + 1} of {many}
              <span className="max-md:hidden"> waiting</span>
            </span>
            <button
              type="button"
              aria-label="Previous"
              disabled={index === 0}
              onClick={() => show(open[index - 1])}
              className="button max-md:w-10 max-md:px-0"
            >
              <ChevronUp className="size-[15px]" />
              <kbd className="max-md:hidden">K</kbd>
            </button>
            <button
              type="button"
              aria-label="Next"
              disabled={index === open.length - 1}
              onClick={() => show(open[index + 1])}
              className="button max-md:w-10 max-md:px-0"
            >
              <ChevronDown className="size-[15px]" />
              <kbd className="max-md:hidden">J</kbd>
            </button>
          </>
        )}
      </TopBar>
      {(outcome || error) && (
        <div className="space-y-2 border-b border-line px-4 py-3 md:px-8">
          {error && <Notice bad>{error.message}</Notice>}
          {outcome && <OutcomeNotice outcome={outcome} />}
        </div>
      )}
      {current && (
        <>
          <Reading key={current.id} question={current} />
          <AnswerBar
            question={current}
            comment={comment}
            onComment={setComment}
            onOutcome={onOutcome}
          />
        </>
      )}
      {data && !current && (
        <main className="m-auto px-6 py-24 text-center">
          <p className="text-[15px] font-medium">
            {open.length ? "This one no longer needs an answer" : "Nothing needs an answer"}
          </p>
          <p className="mt-1 text-muted">
            {open.length
              ? "Someone else answered it, or its run ended."
              : "Runs that wait for a person show up here."}
          </p>
          {open.length > 0 ? (
            <button type="button" onClick={() => show(open[0])} className="button button-main mt-4">
              Show the next one
            </button>
          ) : (
            <Link href="/" className="button mt-4">
              See all runs
            </Link>
          )}
        </main>
      )}
    </div>
  );
}

function Reading({ question }: { question: Question }) {
  const reply = replyIn(question);
  const { ticket } = question.context;
  return (
    <main className="min-h-0 flex-1 max-md:pb-44 md:grid md:grid-cols-2">
      <section className="px-4 py-5 md:overflow-y-auto md:px-8 md:py-6">
        {reply ? (
          <>
            {typeof ticket === "string" && (
              <>
                <Heading>{reply.to} wrote</Heading>
                <p className="mb-8 text-base leading-relaxed wrap-anywhere whitespace-pre-wrap">
                  {ticket}
                </p>
              </>
            )}
            <Heading>The reply to send</Heading>
            <div className="card overflow-hidden">
              <dl className="grid grid-cols-[64px_minmax(0,1fr)] gap-y-0.5 border-b border-[#383838] px-[18px] py-3">
                <dt className="text-muted">To</dt>
                <dd className="wrap-anywhere">{reply.to}</dd>
                <dt className="text-muted">Subject</dt>
                <dd className="wrap-anywhere">Re: {reply.subject}</dd>
              </dl>
              <p className="p-[18px] text-base leading-[1.65] wrap-anywhere whitespace-pre-wrap">
                {reply.reply}
              </p>
            </div>
          </>
        ) : (
          <>
            <Heading>{question.prompt}</Heading>
            <div className="card p-[18px]">
              <Data value={question.context} />
            </div>
          </>
        )}
      </section>
      <Background question={question} />
    </main>
  );
}

function Background({ question }: { question: Question }) {
  const run = useQuery({ queryKey: ["run", question.run_id], queryFn: () => getRun(question.run_id) });
  const events = useQuery({
    queryKey: ["events", question.run_id],
    queryFn: () => listEvents(question.run_id),
  });
  const reply = replyIn(question);
  const triage = run.data?.workflow === "support_triage" && reply;
  const outputs = Object.assign({}, ...(run.data?.steps.map(({ output }) => output) ?? []));
  const sources = (question.context.sources as string[] | undefined) ?? [];
  const passages = passagesOf(events.data ?? [], sources);
  const sorted = [
    ["Category", outputs.category],
    ["Priority", outputs.priority],
    ["Customer", outputs.tier],
  ].filter((fact): fact is [string, string] => typeof fact[1] === "string");
  return (
    <section
      aria-label="Background"
      className="space-y-7 border-line bg-side px-4 py-5 max-md:border-t md:overflow-y-auto md:border-l md:px-8 md:py-6"
    >
      {sources.length > 0 && (
        <div>
          <Heading>What the reply is based on</Heading>
          <div className="space-y-2.5">
            {sources.map((source) => (
              <article key={source} className="card px-4 py-3.5 text-sm leading-[1.65] text-soft">
                <h3 className="flex items-center gap-2 font-semibold text-ink">
                  <BookOpen className="size-4 shrink-0 text-violet" />
                  {source}
                </h3>
                {passages
                  .filter((passage) => passage.title === source)
                  .map(({ text }) => (
                    <p key={text} className="mt-2 wrap-anywhere whitespace-pre-wrap">
                      {text}
                    </p>
                  ))}
              </article>
            ))}
          </div>
        </div>
      )}
      {sorted.length > 0 && (
        <div>
          <Heading>How the ticket was sorted</Heading>
          <dl className="grid grid-cols-[110px_minmax(0,1fr)] gap-y-2">
            {sorted.map(([name, value]) => (
              <div key={name} className="contents">
                <dt className="text-muted">{name}</dt>
                <dd>{title(value)}</dd>
              </div>
            ))}
          </dl>
        </div>
      )}
      {triage && (
        <div>
          <Heading>If you approve</Heading>
          <ul className="space-y-2.5">
            <Effect icon={<Ticket />}>A ticket is opened under {title(String(outputs.category))}</Effect>
            <Effect icon={<Send />}>This reply goes to {reply.to}</Effect>
          </ul>
          <div className="h-6" />
          <Heading>If you reject</Heading>
          <ul className="space-y-2.5">
            <Effect icon={<UserRound />}>The ticket goes to a person, with your comment</Effect>
            <Effect icon={<Send />}>{reply.to} is told that someone will reply soon</Effect>
          </ul>
        </div>
      )}
      <div className="flex items-center gap-4 border-t border-line pt-4">
        {events.data && <Trail events={events.data.map(toTrail)} />}
        <Link
          href={`/runs/${question.run_id}`}
          className="ml-auto flex items-center gap-2 whitespace-nowrap text-muted hover:text-ink"
        >
          See the full run
          <ArrowRight className="size-[15px]" />
        </Link>
      </div>
    </section>
  );
}

function AnswerBar({
  question,
  comment,
  onComment,
  onOutcome,
}: {
  question: Question;
  comment: string;
  onComment: (comment: string) => void;
  onOutcome: (outcome: Outcome) => void;
}) {
  const now = useNow(60_000);
  return (
    <div className="z-20 flex flex-wrap items-center gap-x-3.5 gap-y-2.5 border-t border-[#3b3b3b] bg-side px-4 py-3.5 max-md:fixed max-md:inset-x-0 max-md:bottom-[calc(4rem+env(safe-area-inset-bottom))] md:px-8 md:py-[18px]">
      <SignedAs />
      <input
        value={comment}
        onChange={(event) => onComment(event.target.value)}
        maxLength={2000}
        aria-label="Comment"
        placeholder="Add a comment (optional)"
        className="field h-[38px] max-w-[360px] min-w-40 flex-1 max-md:max-w-none"
      />
      {question.expires_at && (
        <span
          title={fullTime(question.expires_at)}
          className="text-[12.5px] text-muted max-xl:hidden"
        >
          Rejected if unanswered by {due(question.expires_at, now)}
        </span>
      )}
      <AnswerButtons
        question={question}
        comment={comment}
        shortcut
        onOutcome={onOutcome}
        className="ml-auto max-md:w-full"
      />
    </div>
  );
}

function SignedAs() {
  const [name, save] = useName();
  const [typed, setTyped] = useState<string | null>(null);
  if (!name) return null;
  if (typed === null) {
    return (
      <span className="text-muted max-md:hidden">
        Answering as{" "}
        <button
          type="button"
          onClick={() => setTyped(name)}
          title="Change the name"
          className="font-medium text-ink decoration-dotted underline-offset-4 hover:underline"
        >
          {name}
        </button>
      </span>
    );
  }
  const finish = () => {
    if (typed.trim()) save(typed.trim());
    setTyped(null);
  };
  return (
    <input
      autoFocus
      value={typed}
      onChange={(event) => setTyped(event.target.value)}
      onBlur={finish}
      onKeyDown={(event) => {
        if (event.key === "Enter") finish();
        if (event.key === "Escape") setTyped(null);
      }}
      maxLength={200}
      aria-label="Your name"
      className="field h-[38px] w-44"
    />
  );
}

const Heading = ({ children }: { children: ReactNode }) => (
  <h2 className="mb-3 text-sm font-semibold wrap-anywhere text-muted">{children}</h2>
);

const Effect = ({ icon, children }: { icon: ReactNode; children: ReactNode }) => (
  <li className="flex gap-2.5 wrap-anywhere [&>svg]:mt-px [&>svg]:size-[17px] [&>svg]:shrink-0 [&>svg]:text-muted">
    {icon}
    <span className="min-w-0">{children}</span>
  </li>
);

interface Passage {
  title: string;
  text: string;
}

/** What the agent read in the articles the reply names. */
function passagesOf(events: RunEvent[], sources: string[]): Passage[] {
  const found = new Map<string, Passage>();
  for (const { type, payload } of events) {
    if (type !== "ToolResult" || payload.tool !== "search_docs") continue;
    const { results = [] } = (payload.result ?? {}) as { results?: Passage[] };
    for (const passage of results) {
      if (sources.includes(passage.title)) found.set(passage.text, passage);
    }
  }
  return [...found.values()];
}
