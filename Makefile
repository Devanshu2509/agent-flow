UV ?= uv
RUN := $(UV) run python -m
WEB := pnpm --dir dashboard

.DEFAULT_GOAL := help
.PHONY: help install up down reset logs migrate api relay reaper worker dashboard lint format test test-unit test-integration test-dashboard chaos seed triage load evals

help:
	@printf '  %-18s %s\n' \
		install "install Python dependencies" \
		up "start Postgres and Redis, apply migrations" \
		down "stop containers, keep data" \
		reset "stop containers and delete their data" \
		logs "follow container logs" \
		migrate "apply database migrations" \
		api "run the API on port 8000 with reload" \
		relay "run the outbox relay (outbox table -> Redis)" \
		reaper "requeue runs whose worker died or whose message got lost" \
		worker "run a worker for the workflows in workflows/" \
		dashboard "run the dashboard on port 3000 (needs Node, pnpm and make api)" \
		lint "ruff, format check, mypy" \
		format "auto-format and auto-fix" \
		test "all tests" \
		test-unit "unit tests only, no Docker needed" \
		test-integration "integration tests with Testcontainers" \
		test-dashboard "lint, types and tests of the dashboard" \
		seed "load the sample help articles (needs make up)" \
		triage "send one support ticket through the agent (needs seed, relay, worker)" \
		chaos "kill workers at random during 50 runs and check them (needs make up)"

install:
	$(UV) sync

up: install
	docker compose up -d --wait
	$(RUN) alembic upgrade head

down:
	docker compose down

reset:
	docker compose down --volumes

logs:
	docker compose logs -f

migrate:
	$(RUN) alembic upgrade head

api:
	$(RUN) uvicorn api.main:app --reload --port 8000 --timeout-graceful-shutdown 3

relay:
	$(RUN) engine.relay

reaper:
	$(RUN) engine.reaper

worker:
	$(RUN) engine.worker

dashboard:
	$(WEB) install
	$(WEB) dev

lint:
	$(RUN) ruff check .
	$(RUN) ruff format --check .
	$(RUN) mypy

format:
	$(RUN) ruff format .
	$(RUN) ruff check --fix .

test:
	$(RUN) pytest

test-unit:
	$(RUN) pytest tests/unit

test-integration:
	$(RUN) pytest tests/integration

test-dashboard:
	$(WEB) install
	$(WEB) lint
	$(WEB) types
	$(WEB) test

chaos:
	$(RUN) scripts.chaos

seed:
	$(RUN) scripts.seed

triage:
	$(RUN) scripts.triage

load:
	@echo make load arrives in Phase 4

evals:
	@echo make evals arrives in Phase 4
