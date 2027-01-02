import type { Json } from "./types";

export interface Field {
  name: string;
  label: string;
  hint: string | null;
  kind: "text" | "long" | "number" | "integer" | "yesno" | "choice";
  choices: string[];
  required: boolean;
  maxLength?: number;
}

export type Values = Record<string, string | boolean>;

/** Turns a workflow's input schema into form fields. Null when it needs more than a plain form. */
export function toFields(schema: Json | null): Field[] | null {
  if (!schema || typeof schema.properties !== "object" || !schema.properties) return null;
  const required = new Set(schema.required as string[] | undefined);
  const fields: Field[] = [];
  for (const [name, rules] of Object.entries(schema.properties as Record<string, Json>)) {
    const kind = kindOf(rules);
    if (!kind) return null;
    fields.push({
      name,
      kind,
      label: String(rules.title ?? name),
      hint: typeof rules.description === "string" ? rules.description : null,
      choices: kind === "choice" ? (rules.enum as string[]) : [],
      required: required.has(name),
      maxLength: typeof rules.maxLength === "number" ? rules.maxLength : undefined,
    });
  }
  return fields;
}

function kindOf(rules: Json): Field["kind"] | null {
  if (Array.isArray(rules.enum)) {
    return rules.enum.every((choice) => typeof choice === "string") ? "choice" : null;
  }
  switch (rules.type) {
    case "string":
      return Number(rules.maxLength ?? 0) > 1000 ? "long" : "text";
    case "number":
    case "integer":
      return rules.type;
    case "boolean":
      return "yesno";
    default:
      return null;
  }
}

/** Leaves out what was left empty, so the workflow's own defaults apply. */
export function toInput(fields: Field[], values: Values): Json {
  const input: Json = {};
  for (const { name, kind } of fields) {
    const value = values[name];
    if (value === undefined || value === "") continue;
    input[name] = kind === "number" || kind === "integer" ? Number(value) : value;
  }
  return input;
}
