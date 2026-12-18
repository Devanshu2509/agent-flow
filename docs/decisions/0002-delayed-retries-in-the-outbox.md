# 2. Keep delayed retries in the outbox, not a Redis sorted set

Date: 2026-12-18
Status: Accepted

## Context

A failed step is retried after a backoff delay. The original plan kept delayed steps in a Redis
sorted set (`agentflow:delayed`) scored by due time, with a scheduler process moving due items
onto the steps stream.

Redis with `appendfsync everysec` can lose about a second of writes on a crash, and the sorted
set would be a second place that has to agree with the event log.

## Decision

Give each outbox row an `available_at` time. A retry writes `StepFailed`, the next
`StepScheduled` and an outbox row with `available_at = now() + backoff` in one transaction.
The relay only publishes rows that are due.

## Consequences

- One less process and one less Redis structure. A delayed retry is as durable as any other
  committed write.
- Retry timing depends on the relay's polling interval (200 ms idle), which is fine for
  backoffs measured in seconds.
- Delayed rows sit in the unpublished part of the outbox. At large volume the relay query
  would need an index on `available_at`; not needed at demo scale.
