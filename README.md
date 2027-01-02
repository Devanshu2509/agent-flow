# AgentFlow

AgentFlow runs long, multi-step AI agent workflows reliably. If a worker crashes halfway
through a run, another worker picks it up exactly where it stopped, and nothing that already
happened is done a second time.

> **Status:** the execution engine, the agent layer, human approvals, the API and the
> dashboard work. See the [roadmap](#roadmap).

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

## Example: support triage

[`workflows/support_triage.py`](workflows/support_triage.py) looks up the customer, lets an agent
search the help articles and draft a reply, waits for a person to approve it, opens a ticket and
sends the email.

The agent can only search. Code decides who gets the email, and checks that the articles the reply
names really came up in the search. Anything doubtful or rejected goes to a person.

To watch it, run `make seed`, then `make relay` and `make worker` in two terminals and
`make triage` in a third. It shows you the reply and asks before sending. A scripted stand-in plays
the model by default, so it's free and needs no key. For real models, set `AGENTFLOW_LLM=live` and
your credentials in `.env`.

## API

Set `AGENTFLOW_API_KEYS` in `.env` and run `make api`. Every request needs an `X-API-Key` header, and
the key decides which tenant's data you see. You can try it all at http://localhost:8000/docs.

| Method | Path | Purpose |
|---|---|---|
| GET | `/workflows` | What can be started, and the input it needs |
| POST | `/runs` | Start a run. Needs an `Idempotency-Key` header, so a retry can't start it twice |
| GET | `/runs?status=failed&limit=20` | Runs, newest first, page by page |
| GET | `/runs/summary` | Totals of the last 24 hours, and how many runs there are |
| GET | `/runs/search?q=refund` | Runs whose input mentions these words |
| GET | `/runs/{id}` | Status, steps, output, tokens and cost |
| GET | `/runs/{id}/events` | Everything that happened |
| GET | `/runs/{id}/stream` | The same events live, as Server-Sent Events |
| POST | `/runs/{id}/cancel` | Stop a run |
| POST | `/runs/{id}/replay` | Continue a failed run from the step that failed |
| GET | `/approvals?status=pending` | Questions waiting for a person |
| POST | `/approvals/{id}` | `{"decision": "approved", "by": "Asha", "comment": "..."}` |
| POST | `/documents` | Add a help article for the agent to search |

```bash
curl -X POST localhost:8000/runs -H "X-API-Key: $KEY" -H "Idempotency-Key: ticket-42" \
  -H "Content-Type: application/json" -d '{"workflow": "support_triage", "input":
  {"email": "asha@example.com", "subject": "Refund", "body": "When does my refund arrive?"}}'

curl -N localhost:8000/runs/$RUN_ID/stream -H "X-API-Key: $KEY"
```

If the stream drops, send the last `id` you got as `Last-Event-ID` and it carries on from there.
Errors always look like `{"error": {"code": "...", "message": "...", "details": []}}`.

No worker is held while a run waits for a person. If nobody answers within 24 hours, `make reaper`
marks the question expired, and that counts as a no.

## Dashboard

- **Runs:** what each run is about, how it is doing and what it cost, with its history as a strip of
  bars. Whatever needs a person is next to it, ready to answer.
- **A run:** a live timeline of every step, model call and tool call, including the moment one worker
  dies and another takes over. Step back to any event to see what was finished, what had been spent and
  what would happen if it crashed right there.
- **Approvals:** the reply next to the articles it is based on. `J` and `K` move, `Ctrl+Enter` approves.
- **`Ctrl+K`** finds a run by any word in its input.

You need Node 20.9 or newer and [pnpm](https://pnpm.io). Copy `dashboard/.env.example` to
`dashboard/.env.local`, put one of your API keys in it, and with `make api`, `make relay` and
`make worker` running:

```bash
make dashboard    # http://localhost:3000
```

The key stays on the dashboard's server and never reaches the browser. There is no login yet, so it
only answers on the computer it runs on.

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
Alembic, pytest with Testcontainers, and GitHub Actions. The dashboard is Next.js, TypeScript,
Tailwind and TanStack Query. Later phases add OpenTelemetry, Prometheus, Grafana, k6, and Terraform
on AWS.

Design decisions are recorded in [docs/decisions/](docs/decisions/).

## Getting started

You need [uv](https://docs.astral.sh/uv/), Docker with Compose, and GNU make.

```bash
make up      # install dependencies, start Postgres and Redis, apply migrations
make test    # unit tests plus integration tests against real Postgres and Redis
make api     # run the API at http://localhost:8000 (docs at /docs)
make seed    # load the sample help articles for the search_docs tool
make chaos   # start 50 runs, kill workers at random, check every run finishes cleanly
```

Run `make` on its own to see every target. Copy `.env.example` to `.env` to change ports or
credentials. Postgres is on port 5433 by default.

## Roadmap

| Phase | Scope | Status |
|---|---|---|
| 0 | Project setup, schema, API skeleton, tests, CI | ✅ Done |
| 1 | Execution engine: event store, outbox relay, workers with leases, crash recovery, retries, deterministic workflows, chaos test | ✅ Done |
| 2 | Agents and tools: idempotent tools ✅, LLM gateway ✅, agent loop ✅, RAG ✅, `http_get` and `sql_query` tools ✅, support triage ✅ | ✅ Done |
| 3 | Human approvals ✅, full API with live updates ✅, dashboard ✅, research workflow | 🚧 In progress |
| 4 | Tracing, metrics, rate limits, evals in CI, load testing | Planned |
| 5 | AWS deployment with Terraform, results, demo | Planned |

## Results

Chaos test on a laptop with 6 workers, one hard-killed every 1–3 seconds
(`uv run python -m scripts.chaos --workflow ticket_intake --runs 200 --workers 6 --kill-every 1 3`):

| Workflow | Runs completed | Workers killed | Steps re-run after a crash | Duplicate emails | Duplicate tickets | Event log gaps |
|---|---|---|---|---|---|---|
| `ticket_intake` | 200 / 200 | 27 | 24 of 800 | 0 | 0 | 0 |
| `support_triage`, scripted model | 50 / 50 | 27 | 13 of 250 | 0 | 0 | 0 |

In the triage runs, two simulated reviewers answer every question at the same moment. Exactly one
decision counted each time: 39 replies were approved and sent, 11 were rejected and not sent.

Steps can run again after a crash, but recorded results and idempotency keys stop their side
effects from repeating. The email and ticket tools are mocks that write to Postgres. A real
provider would also need to deduplicate on the idempotency key. Throughput, latency and eval
scores will be added as later phases measure them.
