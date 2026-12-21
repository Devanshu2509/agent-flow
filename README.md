# AgentFlow

AgentFlow runs long, multi-step AI agent workflows reliably. If a worker crashes halfway
through a run, another worker picks it up exactly where it stopped, and nothing that already
happened is done a second time.

> **Status:** early build. The foundation is done (schema, API skeleton, tests, CI). The
> execution engine is being built now. See the [roadmap](#roadmap).

## The problem

Say you want an agent to handle support tickets:

1. Read a new ticket
2. Search the help docs
3. Ask an LLM to draft a reply
4. Wait for a person to approve it
5. Send the email

In a demo this works fine. In production things fail all the time. The LLM provider rate-limits
you, a request times out, a deploy restarts the server, a worker process dies.

The dangerous case is a worker that sends the email in step 5 and then crashes before it
records that it did. When the step is retried, **the customer gets the email twice**. The same
goes for opening tickets, charging cards or posting messages. Restarting from the beginning is
no better: you pay for every LLM call again and might get a different answer this time.

Most agent frameworks leave this to you. AgentFlow is built around it.

## How AgentFlow solves it

**Every step is written down as an event.** A run's history lives in an append-only event log
in Postgres, and that log is the source of truth. A worker that picks up a run rebuilds its
state from the history, skips everything already done, and continues from the next step.
Recorded LLM answers are replayed, not requested again.

Three safeguards stop work from happening twice:

| Safeguard | What it prevents |
|---|---|
| **Leases** | Two workers working on the same run at the same time |
| **Unique `(run_id, seq)` on events** | Two writers both recording the same step |
| **Idempotency keys on tool calls** | A real-world action like sending an email being repeated on retry |

Queue messages are only published through a **transactional outbox**, so the database and the
queue can never disagree about what needs doing.

The result is **at-least-once delivery with idempotent handlers**, which gives
**exactly-once effects**. That's the strongest guarantee you can actually get over a network.

## What it will do

- Define a workflow as steps: LLM calls, tool calls, human approvals and timed waits
- Start runs over a REST API and follow them live in a dashboard
- Retry failed steps with exponential backoff and jitter, with a dead-letter queue for steps
  that keep failing
- Pause for human approval without holding a worker, and expire approvals that time out
- Call tools in the MCP format, including RAG search over your own documents with pgvector
- Track tokens, cost and latency per run, with tracing and metrics
- Prove all of it with a chaos test that kills workers at random while 200 runs are in flight

## Tech stack

Python 3.12, FastAPI, SQLAlchemy 2 (async), PostgreSQL 16 with pgvector, Redis 7 Streams,
Alembic, pytest with Testcontainers, and GitHub Actions. Later phases add a Next.js dashboard,
OpenTelemetry, Prometheus, Grafana, k6, and Terraform on AWS.

Design decisions are recorded in [docs/decisions/](docs/decisions/).

## Getting started

You need [uv](https://docs.astral.sh/uv/), Docker with Compose, and GNU make.

```bash
make up      # install dependencies, start Postgres and Redis, apply migrations
make test    # unit tests plus integration tests against real Postgres and Redis
make api     # run the API at http://localhost:8000 (docs at /docs)
make chaos   # start 50 runs, kill workers at random, check every run finishes cleanly
```

Run `make` on its own to see every target. Copy `.env.example` to `.env` to change ports or
credentials. Postgres is on port 5433 by default.

## Roadmap

| Phase | Scope | Status |
|---|---|---|
| 0 | Project setup, schema, API skeleton, tests, CI | ✅ Done |
| 1 | Execution engine: event store, outbox relay, workers with leases, crash recovery, retries, deterministic workflows, chaos test | ✅ Done |
| 2 | Agents and tools: LLM gateway, agent loop, idempotent tools, RAG | Planned |
| 3 | Human approvals, full API with live updates, dashboard | Planned |
| 4 | Tracing, metrics, rate limits, evals in CI, load testing | Planned |
| 5 | AWS deployment with Terraform, results, demo | Planned |

## Results

Chaos test v1 (`make chaos`, laptop, 4 workers, a worker hard-killed every 1–3 seconds):

| Runs | Workers killed | Completed | Steps run twice after a crash | Duplicate or missing events |
|---|---|---|---|---|
| 200 | 44 | 200 / 200 | 36 of 600 | 0 |

Steps re-run after a crash are expected: execution is at-least-once, and recorded `ctx` values
and tool results make the re-run produce the same events. Throughput, p95 latency, duplicate
side effects and eval scores will be added as later phases measure them.
