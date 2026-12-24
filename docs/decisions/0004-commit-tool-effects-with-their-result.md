# 4. Commit a tool's effect together with its result

Date: 2026-12-23
Status: Accepted

## Context

Looking up an idempotency key before a side effect isn't enough. If the effect happens and the
worker dies before saving "succeeded", the next worker finds an unfinished call and repeats it.

## Decision

Tools declare `side_effect=True`. For those, the engine:

1. Commits a `tool_calls` row with status `started`, or bumps `attempts` if one exists.
2. Opens a transaction, locks the row, and returns the stored response if it already succeeded.
3. Runs the tool with that same transaction, sets `succeeded` with the response, and commits.

`send_email` and `create_ticket` are mocks that write to `sent_emails` and `tickets`, so the
effect and its result commit or roll back as one. Those tables have no unique constraint on the
idempotency key, so a duplicate would show up in the chaos test instead of being hidden.

A re-run that calls a tool with different arguments fails with `NonDeterminismError`. Otherwise
the new arguments would produce a new key and get past the check.

## Consequences

- Effects stored in our Postgres happen exactly once, even if a worker dies at any point.
- For an outside service, step 3 can't include its effect. The tool must pass the idempotency
  key to a provider that deduplicates on it. Without that, a crash can still repeat the call.
- The transaction stays open while the tool runs, holding one database connection per call.
