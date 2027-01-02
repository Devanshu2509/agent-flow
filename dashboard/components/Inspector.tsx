import { clock, duration, money, title } from "@/lib/format";
import type { Moment } from "@/lib/moment";
import type { Row } from "@/lib/timeline";
import type { Json, RunEvent } from "@/lib/types";
import { eventNote } from "@/lib/words";
import { Data } from "./Data";

interface Props {
  event: RunEvent;
  lost: boolean;
  rows: Row[];
  moment: Moment;
}

/** Explains the event being looked at, and how the run stood right after it. */
export function Inspector({ event, lost, rows, moment }: Props) {
  const finished = [...moment.steps].filter(([, status]) => status === "completed");
  return (
    <aside aria-label="Details" className="border-line bg-side max-xl:border-t xl:border-l">
      <h2 className="flex min-h-[42px] items-center gap-2 border-b border-line px-4 md:px-6 xl:px-5 py-2 font-semibold text-white">
        <span className="min-w-0 wrap-anywhere">{eventNote(event, lost)}</span>
        <span className="number ml-auto shrink-0 text-xs font-normal text-muted">
          {clock(event.created_at)}
        </span>
      </h2>
      <About event={event} row={rows.find(({ id }) => id === event.payload.step_id)} />
      {moment.step && (
        <section className="border-t border-line px-4 md:px-6 xl:px-5 py-4">
          <h3 className="mb-2 font-semibold">The run at this moment</h3>
          <Facts
            facts={[
              ["Step", title(moment.step)],
              ["Finished", finished.map(([id]) => title(id)).join(", ") || "Nothing yet"],
              ["Cost so far", money(moment.cost)],
              ["If it crashed", moment.afterCrash],
            ]}
          />
        </section>
      )}
    </aside>
  );
}

function About({ event: { seq, type, payload }, row }: { event: RunEvent; row?: Row }) {
  switch (type) {
    case "LLMCalled": {
      const wanted = (payload.tool_calls as { name: string; args: Json }[] | undefined) ?? [];
      return (
        <>
          <Section>
            <Facts
              facts={[
                ["Model", String(payload.model)],
                ["Took", duration(Number(payload.latency_ms ?? 0))],
                ["Tokens", `${count(payload.tokens_in)} in, ${count(payload.tokens_out)} out`],
                ["Cost", money((payload.cost_usd as number | null) ?? null)],
              ]}
            />
          </Section>
          {wanted.map((call, index) => (
            <Section key={index} heading="It asked for">
              <Code label={call.name} value={call.args} />
            </Section>
          ))}
          {payload.text ? (
            <Section heading="It answered">
              <Answer text={String(payload.text)} />
            </Section>
          ) : null}
        </>
      );
    }
    case "ToolCalled":
      return (
        <Section heading="Called with">
          <Code label={String(payload.tool)} value={payload.args as Json} />
        </Section>
      );
    case "ToolResult": {
      const call = row?.calls.find(({ first, last }) => seq >= first && seq <= last);
      return (
        <>
          {call?.note && (
            <Section>
              <Facts facts={[["Asked for", call.note]]} />
            </Section>
          )}
          <Section heading={payload.error == null ? "It returned" : "It failed with"}>
            {payload.error == null ? (
              <Code value={(payload.result ?? {}) as Json} />
            ) : (
              <p className="wrap-anywhere text-rose">{String(payload.error)}</p>
            )}
          </Section>
        </>
      );
    }
    case "ApprovalRequested":
      return (
        <Section heading={String(payload.prompt)}>
          <div className="max-h-80 overflow-y-auto">
            <Data value={(payload.context ?? {}) as Json} />
          </div>
        </Section>
      );
    case "ApprovalDecided":
      return (
        <Section>
          <Facts facts={[["Comment", payload.comment ? String(payload.comment) : "None"]]} />
        </Section>
      );
    case "RunCreated":
      return (
        <Section heading="Input">
          <Data value={(payload.input ?? {}) as Json} />
        </Section>
      );
    case "RunCompleted":
      return (
        <Section heading="Output">
          <Data value={(payload.output ?? {}) as Json} />
        </Section>
      );
    case "RunFailed":
      return (
        <Section>
          <p className="wrap-anywhere text-rose">{String(payload.error ?? "Failed")}</p>
        </Section>
      );
  }
  if (!row) return null;
  return (
    <>
      <Attempts row={row} />
      {type === "StepCompleted" && (
        <Section heading="Saved result">
          <Code value={(payload.output ?? {}) as Json} />
        </Section>
      )}
      {type === "MarkerRecorded" && (
        <Section heading="Saved value">
          <Code value={{ [String(payload.kind)]: payload.value }} />
        </Section>
      )}
    </>
  );
}

function Attempts({ row }: { row: Row }) {
  if (row.spans.length === 0) return null;
  const names = { work: "Worked", wait: "Waited", failed: "Failed", interrupted: "Worker lost" };
  return (
    <Section heading="What the step did">
      <ol className="space-y-1.5">
        {row.spans.map((span) => (
          <li key={`${span.start} ${span.kind}`} className="grid grid-cols-[104px_minmax(0,1fr)]">
            <span className={span.kind === "failed" || span.kind === "interrupted" ? "text-rose" : "text-muted"}>
              {names[span.kind]}
            </span>
            <span>
              <span className="number">{duration(span.end - span.start)}</span>
              {span.note && <span className="block wrap-anywhere text-soft">{span.note}</span>}
            </span>
          </li>
        ))}
      </ol>
    </Section>
  );
}

function Section({ heading, children }: { heading?: string; children: React.ReactNode }) {
  return (
    <section className="px-4 md:px-6 xl:px-5 pt-4 pb-4 [&+&]:pt-0">
      {heading && <h3 className="mb-2 font-semibold">{heading}</h3>}
      {children}
    </section>
  );
}

function Facts({ facts }: { facts: [string, string | null][] }) {
  return (
    <dl className="grid grid-cols-[104px_minmax(0,1fr)] gap-y-1.5">
      {facts.map(
        ([name, value]) =>
          value !== null && (
            <div key={name} className="contents">
              <dt className="text-muted">{name}</dt>
              <dd className="wrap-anywhere">{value}</dd>
            </div>
          ),
      )}
    </dl>
  );
}

function Code({ label, value }: { label?: string; value: Json }) {
  return (
    <pre className="max-h-80 overflow-auto rounded-lg border border-line bg-well px-3 py-2.5 font-mono text-[12.5px] leading-relaxed wrap-anywhere whitespace-pre-wrap text-soft">
      {label && <span className="block text-ink">{label}</span>}
      {Object.entries(value).map(([name, each]) => (
        <span key={name} className="block">
          <span className="text-muted">{name}</span>{" "}
          {typeof each === "string" ? each : JSON.stringify(each, null, 2).replaceAll("\\n", "\n")}
        </span>
      ))}
    </pre>
  );
}

/** Models that were asked for a fixed shape answer in JSON, which reads better taken apart. */
function Answer({ text }: { text: string }) {
  const value = asJson(text);
  if (value) return <Code value={value} />;
  return <p className="max-h-80 overflow-y-auto wrap-anywhere whitespace-pre-wrap">{text}</p>;
}

function asJson(text: string): Json | null {
  try {
    const value: unknown = JSON.parse(text);
    return value && typeof value === "object" && !Array.isArray(value) ? (value as Json) : null;
  } catch {
    return null;
  }
}

const count = (value: unknown) => Number(value ?? 0).toLocaleString();
