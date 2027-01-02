"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useEffect, useEffectEvent, useState } from "react";
import { decide } from "@/lib/api";
import type { Question, Verdict } from "@/lib/types";
import { useName } from "@/lib/useName";
import { yesLabel } from "@/lib/words";

export type Outcome =
  | { question: Question; verdict: Verdict; error?: undefined }
  | { question: Question; error: string };

interface Props {
  question: Question;
  comment?: string;
  /** Lets Ctrl+Enter approve. */
  shortcut?: boolean;
  onOutcome: (outcome: Outcome) => void;
  className?: string;
}

const REST_MS = 600;

/** Approve and reject. When the question under it changes, it rests for a moment, so that a double
 * click can't answer the next one unread. */
export function AnswerButtons(props: Props) {
  const { id } = props.question;
  const [shown, setShown] = useState(id);
  const [resting, setResting] = useState(false);
  if (shown !== id) {
    setShown(id);
    setResting(true);
  }
  useEffect(() => {
    if (!resting) return;
    const timer = setTimeout(() => setResting(false), REST_MS);
    return () => clearTimeout(timer);
  }, [resting, id]);
  return <Buttons key={id} {...props} resting={resting} />;
}

function Buttons({
  question,
  comment = "",
  shortcut = false,
  onOutcome,
  className = "",
  resting,
}: Props & { resting: boolean }) {
  const queries = useQueryClient();
  const [name, saveName] = useName();
  const [asking, setAsking] = useState<Verdict | null>(null);
  const [typed, setTyped] = useState("");

  const answer = useMutation({
    mutationFn: ({ verdict, by }: { verdict: Verdict; by: string }) =>
      decide(question.id, verdict, by, comment.trim()),
    onSuccess: (_, { verdict }) => onOutcome({ question, verdict }),
    onError: (error) => onOutcome({ question, error: error.message }),
    // After a refusal too: someone else may have answered first.
    onSettled: () => {
      for (const key of [["questions"], ["run", question.run_id], ["runs"], ["summary"]]) {
        void queries.invalidateQueries({ queryKey: key });
      }
    },
  });
  const locked = resting || answer.isPending || answer.isSuccess;

  function choose(verdict: Verdict) {
    if (locked) return;
    if (name) answer.mutate({ verdict, by: name });
    else setAsking(verdict);
  }

  function signAndSend(event: FormEvent) {
    event.preventDefault();
    const by = typed.trim();
    if (!asking || !by || locked) return;
    saveName(by);
    setAsking(null);
    answer.mutate({ verdict: asking, by });
  }

  const onKey = useEffectEvent((event: KeyboardEvent) => {
    if (event.key !== "Enter" || !(event.ctrlKey || event.metaKey) || event.repeat) return;
    if (!shortcut || asking || document.querySelector("[aria-modal=true]")) return;
    event.preventDefault();
    choose("approved");
  });
  useEffect(() => {
    const listen = (event: KeyboardEvent) => onKey(event);
    window.addEventListener("keydown", listen);
    return () => window.removeEventListener("keydown", listen);
  }, []);

  const label = (verdict: Verdict) => (verdict === "approved" ? yesLabel(question) : "Reject");
  if (asking) {
    return (
      <form onSubmit={signAndSend} className={`flex flex-wrap items-center gap-2 ${className}`}>
        <input
          autoFocus
          value={typed}
          onChange={(event) => setTyped(event.target.value)}
          aria-label="Your name"
          placeholder="Your name, to sign the answer"
          maxLength={200}
          autoComplete="name"
          className="field h-[38px] min-w-44 flex-1 py-0"
        />
        <button type="submit" disabled={!typed.trim()} className="button button-main">
          {label(asking)}
        </button>
        <button type="button" onClick={() => setAsking(null)} className="button">
          Back
        </button>
      </form>
    );
  }
  return (
    <div className={`flex gap-2 ${className}`}>
      <button type="button" disabled={locked} onClick={() => choose("rejected")} className="button">
        Reject
      </button>
      <button
        type="button"
        disabled={locked}
        onClick={() => choose("approved")}
        className="button button-main flex-1"
      >
        {label("approved")}
        {shortcut && <kbd className="max-lg:hidden">Ctrl Enter</kbd>}
      </button>
    </div>
  );
}
