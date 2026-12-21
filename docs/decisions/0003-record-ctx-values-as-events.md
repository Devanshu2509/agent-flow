# 3. Record ctx values and tool results as events

Date: 2026-12-21
Status: Accepted

## Context

A step can run more than once: after a crash, a lost lease or a retry. If it reads the clock,
makes an ID or calls a tool directly, the second run sees different values and may repeat a
side effect.

## Decision

Steps get non-deterministic values only through `ctx`:

- `await ctx.now()` and `await ctx.uuid()` append a `MarkerRecorded` event the first time and
  return the recorded value on every later run of the same step.
- `await ctx.call_tool(name, args)` appends `ToolCalled` before calling and `ToolResult` after.
  A recorded result is returned without calling the tool again. A call with no recorded result
  is made again with the same idempotency key, so the tool can recognise it.

Values are matched by position within the step. If a re-run asks for something different at
the same position, the step fails with `NonDeterminismError`, which is not retried. Records are
kept across retries of a step and cleared when the step completes.

## Consequences

- Re-running a step after a crash replays its earlier choices instead of making new ones.
- `ctx` calls are async because each one may write an event, and each write is fenced by the
  worker's lease.
- A crash between a tool's side effect and its `ToolResult` still repeats the call. Phase 2
  closes that gap with the `tool_calls` table keyed by the idempotency key.
