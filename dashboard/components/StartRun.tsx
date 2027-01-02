"use client";

import { useMutation } from "@tanstack/react-query";
import { ChevronRight } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { type FormEvent, useRef, useState } from "react";
import { ApiError, startRun } from "@/lib/api";
import { title } from "@/lib/format";
import { useWorkflows } from "@/lib/queries";
import { type Field, toFields, toInput, type Values } from "@/lib/schema";
import type { Json, Workflow } from "@/lib/types";
import { Notice } from "./Notice";
import { TopBar } from "./TopBar";

export function StartRun() {
  const { data, error } = useWorkflows();
  const [picked, setPicked] = useState(useSearchParams().get("workflow"));
  const workflow = data?.find(({ name }) => name === picked) ?? data?.[0];
  return (
    <>
      <TopBar title="Start a run" />
      <main className="max-w-5xl space-y-5 p-4 md:px-8 md:py-7">
        {error && <Notice bad>{error.message}</Notice>}
        {workflow && (
          <div className="grid items-start gap-5 lg:grid-cols-[300px_minmax(0,1fr)]">
            <fieldset className="space-y-2.5">
              <legend className="mb-3 text-sm font-semibold text-muted">Workflow</legend>
              {data?.map((each) => (
                <label
                  key={each.name}
                  className="card block cursor-pointer px-4 py-3 hover:border-edge has-checked:border-ink has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-cyan"
                >
                  <input
                    type="radio"
                    name="workflow"
                    checked={each === workflow}
                    onChange={() => setPicked(each.name)}
                    className="sr-only"
                  />
                  <span className="text-sm font-semibold">{title(each.name)}</span>
                  <span className="mt-1 flex flex-wrap items-center gap-x-1 text-[12.5px] text-muted">
                    {each.steps.map((step, index) => (
                      <span key={step} className="flex items-center gap-1 whitespace-nowrap">
                        {index > 0 && <ChevronRight className="size-3" />}
                        {title(step)}
                      </span>
                    ))}
                  </span>
                </label>
              ))}
            </fieldset>
            <InputForm key={workflow.name} workflow={workflow} />
          </div>
        )}
      </main>
    </>
  );
}

function InputForm({ workflow }: { workflow: Workflow }) {
  const router = useRouter();
  const fields = toFields(workflow.input_schema);
  const [values, setValues] = useState<Values>({});
  const [json, setJson] = useState("{}");
  const [badJson, setBadJson] = useState<string | null>(null);
  // The same key until the input changes, so sending again after a timeout can't start two runs.
  const key = useRef<string | null>(null);
  const start = useMutation({
    mutationFn: (input: Json) =>
      startRun(workflow.name, input, (key.current ??= crypto.randomUUID())),
    onSuccess: (run) => router.push(`/runs/${run.id}`),
  });
  const problems = start.error instanceof ApiError ? start.error.problems : [];
  const problemWith = (name: string) =>
    problems.find(({ field }) => field.startsWith(`body.input.${name}`))?.message;

  function change(name: string, value: string | boolean) {
    key.current = null;
    setValues((before) => ({ ...before, [name]: value }));
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    setBadJson(null);
    if (fields) return start.mutate(toInput(fields, values));
    try {
      const input: unknown = JSON.parse(json);
      if (typeof input !== "object" || !input || Array.isArray(input)) throw new Error();
      start.mutate(input as Json);
    } catch {
      setBadJson('This has to be a JSON object, like {"name": "value"}.');
    }
  }

  return (
    <form onSubmit={submit} className="space-y-5 lg:border-l lg:border-line lg:pl-8">
      {fields?.map((field) => (
        <FormField
          key={field.name}
          field={field}
          value={values[field.name]}
          problem={problemWith(field.name)}
          onChange={(value) => change(field.name, value)}
        />
      ))}
      {!fields && (
        <label className="block">
          Input as JSON
          <textarea
            value={json}
            onChange={(event) => {
              key.current = null;
              setJson(event.target.value);
            }}
            rows={8}
            spellCheck={false}
            className="field mt-1.5 font-mono text-xs"
          />
        </label>
      )}
      {badJson && <Notice bad>{badJson}</Notice>}
      {start.error && (
        <Notice bad>
          {problems.length ? "Some of this isn't right:" : start.error.message}
          {problems.map(({ field, message }) => (
            <span key={field + message} className="block">
              {field.replace(/^body\.(input\.)?/, "")}: {message}
            </span>
          ))}
        </Notice>
      )}
      <button
        type="submit"
        disabled={start.isPending || start.isSuccess}
        className="button button-main h-[38px] px-5 max-md:w-full"
      >
        {start.isPending || start.isSuccess ? "Starting…" : `Start ${title(workflow.name)}`}
      </button>
    </form>
  );
}

function FormField({
  field,
  value = "",
  problem,
  onChange,
}: {
  field: Field;
  value?: string | boolean;
  problem?: string;
  onChange: (value: string | boolean) => void;
}) {
  const shared = {
    required: field.required,
    "aria-invalid": problem ? true : undefined,
    className: `field mt-1.5 ${problem ? "border-problem" : ""}`,
  };
  if (field.kind === "yesno") {
    return (
      <label className="flex items-center gap-2">
        <input
          type="checkbox"
          checked={value === true}
          onChange={(event) => onChange(event.target.checked)}
        />
        {field.label}
      </label>
    );
  }
  const text = String(value);
  return (
    <label className="block">
      <span className="font-medium">{field.label}</span>
      {!field.required && <span className="text-muted"> (optional)</span>}
      {field.hint && <span className="ml-2 text-muted">{field.hint}</span>}
      {field.kind === "choice" && (
        <select {...shared} value={text} onChange={(event) => onChange(event.target.value)}>
          <option value="" />
          {field.choices.map((choice) => (
            <option key={choice}>{choice}</option>
          ))}
        </select>
      )}
      {field.kind === "long" && (
        <textarea
          {...shared}
          rows={6}
          maxLength={field.maxLength}
          value={text}
          onChange={(event) => onChange(event.target.value)}
        />
      )}
      {(field.kind === "text" || field.kind === "number" || field.kind === "integer") && (
        <input
          {...shared}
          type={field.kind === "text" ? "text" : "number"}
          step={field.kind === "integer" ? 1 : "any"}
          maxLength={field.maxLength}
          value={text}
          onChange={(event) => onChange(event.target.value)}
        />
      )}
    </label>
  );
}
