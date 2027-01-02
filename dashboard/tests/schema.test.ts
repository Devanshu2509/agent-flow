import { expect, test } from "vitest";
import { toFields, toInput } from "@/lib/schema";

const ticket = {
  type: "object",
  required: ["email", "body"],
  properties: {
    email: { type: "string", title: "Email", maxLength: 320, description: "Who wrote to us." },
    body: { type: "string", title: "Body", maxLength: 20_000 },
    priority: { enum: ["low", "high"], type: "string", title: "Priority" },
    copies: { type: "integer", title: "Copies" },
    urgent: { type: "boolean", title: "Urgent" },
  },
};

test("makes one field for each property", () => {
  expect(toFields(ticket)!.map(({ name, kind, required }) => [name, kind, required])).toEqual([
    ["email", "text", true],
    ["body", "long", true],
    ["priority", "choice", false],
    ["copies", "integer", false],
    ["urgent", "yesno", false],
  ]);
  expect(toFields(ticket)![0]).toMatchObject({ label: "Email", hint: "Who wrote to us." });
});

test.each([
  ["no schema", null],
  ["a nested object", { properties: { customer: { $ref: "#/$defs/Customer" } } }],
  ["a list", { properties: { tags: { type: "array", items: { type: "string" } } } }],
  ["several types", { properties: { id: { anyOf: [{ type: "string" }, { type: "null" }] } } }],
])("falls back to JSON for %s", (_, schema) => {
  expect(toFields(schema)).toBeNull();
});

test("sends numbers as numbers and leaves out what's empty", () => {
  const values = { email: "a@b.c", body: "", copies: "0", urgent: false };
  expect(toInput(toFields(ticket)!, values)).toEqual({ email: "a@b.c", copies: 0, urgent: false });
});
