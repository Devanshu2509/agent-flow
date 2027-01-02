import Link from "next/link";
import { questionTitle } from "@/lib/words";
import type { Outcome } from "./AnswerButtons";
import { Notice } from "./Notice";

export function OutcomeNotice({ outcome }: { outcome: Outcome }) {
  const name = <span className="font-medium">{questionTitle(outcome.question)}</span>;
  return (
    <Notice bad={outcome.error !== undefined}>
      {outcome.error !== undefined ? (
        <>
          {name}: {outcome.error}
        </>
      ) : (
        <>
          {outcome.verdict === "approved" ? "Approved" : "Rejected"}: {name}.{" "}
          <Link href={`/runs/${outcome.question.run_id}`} className="underline underline-offset-2">
            Watch the run carry on
          </Link>
        </>
      )}
    </Notice>
  );
}
