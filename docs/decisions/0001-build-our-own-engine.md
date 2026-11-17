# 1. Build our own durable execution engine

Date: 2026-11-17
Status: Accepted

## Context

AgentFlow runs long, multi-step AI agent workflows that have to survive worker crashes,
retries and restarts without repeating side effects. Temporal, Restate, Inngest and AWS Step
Functions already solve this, and Temporal in particular is the industry reference.

## Decision

Build a small engine by hand on Postgres (append-only event log) and Redis Streams (task queue),
using leases, an outbox and idempotency keys.

The goal of this project is to understand durable execution well enough to explain every
guarantee and its cost, which a hosted product hides.

## Consequences

- We own the hard parts: replay, leases, reaping stuck work, retries, exactly-once effects.
  Each one needs its own tests, and the chaos test is the proof.
- Feature scope stays far below Temporal (no signals, child workflows, versioning tooling,
  multi-region). That is fine for a demo.
- In production I would pick Temporal or a managed equivalent. Having built the core, I can
  explain the trade-offs it makes: determinism rules, history size limits, worker leases.
