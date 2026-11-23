# AgentFlow

Durable execution engine for AI agent workflows. Runs survive crashed workers, retries and
restarts, and side effects happen exactly once.

Work in progress.

## Requirements

- [uv](https://docs.astral.sh/uv/) (installs Python 3.12 for you)
- Docker with Compose
- GNU make

## Getting started

```bash
uv sync
make up
make test
```
