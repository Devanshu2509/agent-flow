"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronRight, CirclePause, CircleX, RotateCw } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { listRuns, replayRun } from "@/lib/api";
import { ago, title } from "@/lib/format";
import { useQuestions } from "@/lib/queries";
import type { RunListed } from "@/lib/types";
import { useNow } from "@/lib/useNow";
import { questionTitle, replyIn, runNote, runTitle } from "@/lib/words";
import { AnswerButtons, type Outcome } from "./AnswerButtons";
import { Notice } from "./Notice";
import { OutcomeNotice } from "./OutcomeNotice";

const SHOWN = 4;
const DAY_MS = 86_400_000;

/** What a person should look at, next to the list of runs. */
export function Queue({ className }: { className: string }) {
  const now = useNow(10_000);
  const questions = useQuestions();
  const [outcome, setOutcome] = useState<Outcome | null>(null);
  const failed = useQuery({
    queryKey: ["runs", "failed"],
    queryFn: () => listRuns({ status: "failed" }, null, 2),
    refetchInterval: 5000,
  });
  const [first, ...others] = questions.data ?? [];
  const reply = first && replyIn(first);
  const recent = (failed.data?.runs ?? []).filter(
    (run) => now - Date.parse(run.updated_at) < DAY_MS,
  );
  return (
    <aside
      aria-label="Needs you"
      className={`min-h-[calc(100dvh-58px)] border-l border-line bg-side px-3.5 pb-6 ${className}`}
    >
      <h2 className="flex items-center px-1.5 pt-[18px] pb-3 text-[14.5px] font-semibold">
        Needs you
        {others.length > 0 && (
          <Link
            href="/approvals"
            className="ml-auto text-[13px] font-medium text-muted hover:text-ink"
          >
            See all {questions.data!.length}
          </Link>
        )}
      </h2>
      <div className="space-y-2.5">
        {outcome && <OutcomeNotice outcome={outcome} />}
        {questions.data && !first && (
          <p className="card px-4 py-6 text-center text-muted">Nothing is waiting for you.</p>
        )}
        {first && (
          <section className="card border-[#6b5224] px-4 py-3.5">
            <h3 className="flex items-start gap-2.5 text-sm font-semibold">
              <CirclePause className="mt-px size-[18px] shrink-0 text-amber" />
              <Link href={`/approvals?q=${first.id}`} className="min-w-0 wrap-anywhere hover:underline">
                {questionTitle(first)}
              </Link>
            </h3>
            <p className="mt-2 truncate text-muted">
              {reply ? `Reply to ${reply.to}` : first.prompt}
            </p>
            {reply && (
              <p className="mt-2.5 max-h-64 overflow-y-auto leading-[1.55] wrap-anywhere whitespace-pre-wrap text-soft">
                {reply.reply}
              </p>
            )}
            <AnswerButtons
              question={first}
              onOutcome={setOutcome}
              className="mt-3.5 flex-row-reverse"
            />
          </section>
        )}
        {others.slice(0, SHOWN).map((question) => (
          <Link
            key={question.id}
            href={`/approvals?q=${question.id}`}
            className="card flex items-center gap-2 px-4 py-2.5 hover:border-edge"
          >
            <span className="min-w-0">
              <span className="block truncate text-sm font-semibold">{questionTitle(question)}</span>
              <span className="block truncate text-[12.5px] text-muted">
                {[replyIn(question)?.to, ago(question.created_at, now)].filter(Boolean).join(", ")}
              </span>
            </span>
            <ChevronRight className="ml-auto size-[17px] shrink-0 text-muted" />
          </Link>
        ))}
      </div>
      {recent.length > 0 && (
        <>
          <h2 className="px-1.5 pt-6 pb-3 text-[14.5px] font-semibold">Failed</h2>
          <div className="space-y-2.5">
            {recent.map((run) => (
              <FailedRun key={run.id} run={run} />
            ))}
          </div>
        </>
      )}
    </aside>
  );
}

function FailedRun({ run }: { run: RunListed }) {
  const queries = useQueryClient();
  const retry = useMutation({
    mutationFn: () => replayRun(run.id),
    onSettled: () => {
      void queries.invalidateQueries({ queryKey: ["runs"] });
      void queries.invalidateQueries({ queryKey: ["summary"] });
    },
  });
  return (
    <section className="card px-4 py-3.5">
      <h3 className="flex items-start gap-2.5 text-sm font-semibold">
        <CircleX className="mt-px size-[18px] shrink-0 text-red" />
        <Link href={`/runs/${run.id}`} className="min-w-0 wrap-anywhere hover:underline">
          {runTitle(run)}
        </Link>
      </h3>
      <p className="mt-2 mb-3 wrap-anywhere text-soft">
        {runNote(run)}. Finished steps are saved.
      </p>
      {retry.error && (
        <div className="mb-3">
          <Notice bad>{retry.error.message}</Notice>
        </div>
      )}
      <button
        type="button"
        onClick={() => retry.mutate()}
        disabled={retry.isPending || retry.isSuccess}
        className="button w-full"
      >
        <RotateCw className="size-[15px]" />
        {run.current_step ? `Try ${title(run.current_step)} again` : "Try again"}
      </button>
    </section>
  );
}
