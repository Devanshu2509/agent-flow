import { title } from "@/lib/format";
import type { Json } from "@/lib/types";

/** Shows a result the way a person would read it: names on top, text with its line breaks. */
export function Data({ value }: { value: Json }) {
  const entries = Object.entries(value);
  if (entries.length === 0) return <p className="text-muted">Empty.</p>;
  return (
    <dl className="space-y-3">
      {entries.map(([name, each]) => (
        <div key={name}>
          <dt className="text-muted">{title(name)}</dt>
          <dd className="wrap-anywhere whitespace-pre-wrap">
            <Value value={each} />
          </dd>
        </div>
      ))}
    </dl>
  );
}

function Value({ value }: { value: unknown }) {
  if (value === null || value === undefined || value === "") {
    return <span className="text-muted">None</span>;
  }
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (Array.isArray(value) && value.every((each) => typeof each === "string")) {
    return value.length ? value.join(", ") : <span className="text-muted">None</span>;
  }
  if (typeof value === "object") {
    return <span className="font-mono text-xs">{JSON.stringify(value, null, 2)}</span>;
  }
  return String(value);
}
