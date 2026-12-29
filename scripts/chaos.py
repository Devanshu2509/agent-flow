import argparse
import asyncio
import contextlib
import os
import random
import statistics
import subprocess
import sys
import tempfile
import time
import uuid
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from engine import approvals, events
from engine.config import get_settings
from engine.connections import SessionFactory, create_db_engine, create_session_factory
from engine.db import Approval, Run, SentEmail, Ticket, ToolCall
from engine.events import EventType, Json, RecordedEvent
from engine.runs import create_run
from scripts.seed import seed
from workflows import registry
from workflows.support_triage import HANDOFF

PROJECT_ROOT = Path(__file__).resolve().parents[1]

FAST_RECOVERY = {
    "AGENTFLOW_LEASE_SECONDS": "4",
    "AGENTFLOW_HEARTBEAT_SECONDS": "1",
    "AGENTFLOW_CLAIM_IDLE_SECONDS": "6",
    "AGENTFLOW_CLAIM_EVERY_SECONDS": "1",
    "AGENTFLOW_REAPER_INTERVAL_SECONDS": "2",
    "AGENTFLOW_STUCK_AFTER_SECONDS": "30",
    "AGENTFLOW_LOG_LEVEL": "WARNING",
}

# Hundreds of runs on a paid API would get expensive.
FREE = {"AGENTFLOW_LLM": "scripted", "AGENTFLOW_EMBEDDINGS": "words"}

SUBJECTS = ["Refund for my yearly plan", "Password reset link", "Payment failed", "Office dogs"]
MODEL_CALLS = {"support_triage": 3}


@dataclass
class Fleet:
    logs: Path
    workers: list[subprocess.Popen[bytes]] = field(default_factory=list)
    others: list[subprocess.Popen[bytes]] = field(default_factory=list)
    files: list[IO[bytes]] = field(default_factory=list)
    started: int = 0

    def spawn(self, module: str) -> subprocess.Popen[bytes]:
        self.started += 1
        log = (self.logs / f"{module.split('.')[-1]}-{self.started}.log").open("wb")
        self.files.append(log)
        return subprocess.Popen(
            [sys.executable, "-m", module],
            cwd=PROJECT_ROOT,
            env={**os.environ, **FAST_RECOVERY},
            stdout=log,
            stderr=subprocess.STDOUT,
        )

    def start(self, workers: int) -> None:
        self.others = [self.spawn("engine.relay"), self.spawn("engine.reaper")]
        self.workers = [self.spawn("engine.worker") for _ in range(workers)]

    def kill_random_worker(self) -> None:
        victim = random.choice(self.workers)
        victim.kill()
        victim.wait()
        self.workers.remove(victim)
        self.workers.append(self.spawn("engine.worker"))

    def stop(self) -> None:
        for process in self.workers + self.others:
            process.kill()
            process.wait()
        for file in self.files:
            file.close()


def ticket(number: int) -> Json:
    return {
        "email": f"user{number}@example.com",
        "subject": SUBJECTS[number % len(SUBJECTS)],
        "body": f"Hello, can you help me with this? My reference is {number}.",
    }


async def start_runs(sessions: SessionFactory, name: str, count: int) -> list[uuid.UUID]:
    workflow = registry.workflows[name]
    async with sessions() as session, session.begin():
        return [await create_run(session, workflow, ticket(n), "chaos") for n in range(count)]


async def click(sessions: SessionFactory, approval_id: uuid.UUID, by: str) -> None:
    verdict: approvals.Verdict = random.choice(("approved", "approved", "rejected"))
    with contextlib.suppress(approvals.ApprovalClosed):
        async with sessions() as session, session.begin():
            await approvals.decide(session, approval_id, "chaos", verdict, by)


async def review(sessions: SessionFactory, run_ids: list[uuid.UUID]) -> None:
    """Two people answer every question at the same moment, and may well disagree."""
    async with sessions() as session:
        waiting = list(
            await session.scalars(
                select(Approval.id).where(
                    Approval.run_id.in_(run_ids), Approval.status == "pending"
                )
            )
        )
    for approval_id in waiting:
        await asyncio.gather(
            click(sessions, approval_id, "Asha"), click(sessions, approval_id, "Ben")
        )


async def review_problems(session: AsyncSession, run_ids: list[uuid.UUID]) -> list[str]:
    rows = await session.execute(
        select(SentEmail.run_id, SentEmail.body, Approval.status)
        .outerjoin(Approval, Approval.run_id == SentEmail.run_id)
        .where(SentEmail.run_id.in_(run_ids))
    )
    return [
        f"{run_id}: review says {status}, but the email is {body[:40]!r}"
        for run_id, body, status in rows.all()
        if (status == "approved") != (body != HANDOFF)
    ]


async def unfinished(sessions: SessionFactory, run_ids: list[uuid.UUID]) -> int:
    async with sessions() as session:
        count = await session.scalar(
            select(func.count())
            .select_from(Run)
            .where(Run.id.in_(run_ids), Run.status.not_in(("completed", "failed", "cancelled")))
        )
    return int(count or 0)


def problems_in(name: str, run_id: uuid.UUID, history: list[RecordedEvent]) -> list[str]:
    found = []
    seqs = [event.seq for event in history]
    if seqs != list(range(1, len(history) + 1)):
        found.append(f"{run_id}: seq gaps or duplicates {seqs}")
    if not history or history[-1].type != EventType.RUN_COMPLETED:
        last = history[-1].type if history else "nothing"
        found.append(f"{run_id}: ended with {last}, not RunCompleted")
    completed = Counter(
        event.payload["step_id"] for event in history if event.type == EventType.STEP_COMPLETED
    )
    expected = set(registry.workflows[name].steps)
    if set(completed) != expected or any(count != 1 for count in completed.values()):
        found.append(f"{run_id}: step completions {dict(completed)}")
    model_calls = sum(event.type == EventType.LLM_CALLED for event in history)
    if model_calls != MODEL_CALLS.get(name, 0):
        found.append(f"{run_id}: {model_calls} model calls recorded")
    asked = sum(event.type == EventType.APPROVAL_REQUESTED for event in history)
    decided = sum(event.type == EventType.APPROVAL_DECIDED for event in history)
    if asked != decided or asked > 1:
        found.append(f"{run_id}: asked {asked} times, decided {decided} times")
    return found


def replayed_model_calls(history: list[RecordedEvent]) -> int:
    """How many model calls restarted steps read back from the log instead of making again."""
    replayed = finished = 0
    for event in history:
        if event.type == EventType.LLM_CALLED:
            finished += 1
        elif event.type == EventType.STEP_STARTED:
            replayed += finished
        elif event.type == EventType.STEP_COMPLETED:
            finished = 0
    return replayed


async def effect_problems(
    session: AsyncSession, run_ids: list[uuid.UUID], effect: type[SentEmail] | type[Ticket]
) -> list[str]:
    rows = await session.execute(
        select(effect.run_id, func.count())
        .where(effect.run_id.in_(run_ids))
        .group_by(effect.run_id)
    )
    counts = {run_id: count for run_id, count in rows.all()}
    return [
        f"{run_id}: {counts.get(run_id, 0)} rows in {effect.__tablename__}, expected 1"
        for run_id in run_ids
        if counts.get(run_id, 0) != 1
    ]


def percentile(values: list[float], pct: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * pct))]


async def verify(sessions: SessionFactory, name: str, run_ids: list[uuid.UUID], kills: int) -> bool:
    problems: list[str] = []
    totals: Counter[str] = Counter()
    durations: list[float] = []
    replayed = 0
    async with sessions() as session:
        for run_id in run_ids:
            history = await events.load(session, run_id)
            problems += problems_in(name, run_id, history)
            replayed += replayed_model_calls(history)
            totals.update(event.type for event in history)
            durations.append((history[-1].created_at - history[0].created_at).total_seconds())
        email_problems = await effect_problems(session, run_ids, SentEmail)
        ticket_problems = await effect_problems(session, run_ids, Ticket)
        interrupted = await session.scalar(
            select(func.count())
            .select_from(ToolCall)
            .where(ToolCall.run_id.in_(run_ids), ToolCall.attempts > 1)
        )
        if name == "support_triage":
            problems += await review_problems(session, run_ids)
        verdicts = Counter(
            await session.scalars(select(Approval.status).where(Approval.run_id.in_(run_ids)))
        )
    problems += email_problems + ticket_problems

    steps = len(registry.workflows[name].steps)
    reruns = totals[EventType.STEP_STARTED] - totals[EventType.STEP_COMPLETED]
    # A step that asked a person starts a second time to get the answer.
    reruns -= totals[EventType.STEP_FAILED] + totals[EventType.APPROVAL_DECIDED]
    print()
    print(f"runs                {len(run_ids)}")
    print(f"workers killed      {kills}")
    print(f"completed           {totals[EventType.RUN_COMPLETED]}")
    print(
        f"steps completed     {totals[EventType.STEP_COMPLETED]} (expected {steps * len(run_ids)})"
    )
    print(f"retries after error {totals[EventType.STEP_FAILED]}")
    print(f"steps re-run after a crash {reruns}")
    print(f"model calls         {totals[EventType.LLM_CALLED]}")
    print(f"model calls replayed after a crash {replayed}")
    print(f"replies approved    {verdicts['approved']}, rejected {verdicts['rejected']}")
    print(f"side effects started more than once {interrupted}")
    print(f"runs without exactly one email  {len(email_problems)}")
    print(f"runs without exactly one ticket {len(ticket_problems)}")
    print(f"run duration p50    {statistics.median(durations):.1f}s")
    print(f"run duration p95    {percentile(durations, 0.95):.1f}s")
    print()
    if problems:
        print(f"FAILED: {len(problems)} problems")
        for problem in problems[:20]:
            print("  " + problem)
        return False
    print("PASSED: every run completed with a clean event log, one ticket and one email each")
    return True


async def chaos(args: argparse.Namespace) -> bool:
    settings = get_settings()
    db = create_db_engine(settings)
    sessions = create_session_factory(db)
    fleet = Fleet(Path(tempfile.mkdtemp(prefix="agentflow-chaos-")))
    kills = 0
    try:
        await seed(sessions, "chaos")
        fleet.start(args.workers)
        run_ids = await start_runs(sessions, args.workflow, args.runs)
        print(
            f"started {args.runs} {args.workflow} runs on {args.workers} workers,"
            f" logs in {fleet.logs}"
        )

        deadline = time.monotonic() + args.timeout
        next_kill = time.monotonic() + random.uniform(*args.kill_every)
        while (left := await unfinished(sessions, run_ids)) and time.monotonic() < deadline:
            await review(sessions, run_ids)
            if time.monotonic() >= next_kill:
                fleet.kill_random_worker()
                kills += 1
                print(f"killed a worker ({kills} so far), {left} runs unfinished")
                next_kill = time.monotonic() + random.uniform(*args.kill_every)
            await asyncio.sleep(0.5)

        if left:
            print(f"timed out with {left} runs unfinished")
        return await verify(sessions, args.workflow, run_ids, kills) and not left
    finally:
        fleet.stop()
        await db.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description="Kill workers at random while runs are in flight")
    parser.add_argument("--workflow", choices=registry.workflows, default="support_triage")
    parser.add_argument("--runs", type=int, default=50)
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--kill-every", type=float, nargs=2, default=(2.0, 5.0))
    parser.add_argument("--timeout", type=float, default=300.0)
    args = parser.parse_args()
    os.environ.update(FREE)
    passed = asyncio.run(chaos(args))
    sys.exit(0 if passed else 1)


if __name__ == "__main__":
    main()
