import argparse
import asyncio
import json
import time
import uuid

from sqlalchemy import select

from engine import approvals, events
from engine.config import get_settings
from engine.connections import SessionFactory, create_db_engine, create_session_factory
from engine.db import SentEmail
from engine.events import EventType, RecordedEvent
from engine.runs import create_run
from workflows import registry

LAST = {EventType.RUN_COMPLETED, EventType.RUN_FAILED, EventType.RUN_CANCELLED}


def line(event: RecordedEvent) -> str:
    payload = event.payload
    match event.type:
        case EventType.LLM_CALLED:
            detail = (
                f"{payload['model']} {payload['stop']},"
                f" {payload['tokens_in']} in, {payload['tokens_out']} out,"
                f" ${payload['cost_usd']}, {payload['latency_ms']}ms"
            )
        case EventType.TOOL_CALLED:
            detail = f"{payload['tool']} {json.dumps(payload['args'], ensure_ascii=False)[:100]}"
        case EventType.RUN_COMPLETED:
            detail = json.dumps(payload["output"])
        case EventType.APPROVAL_DECIDED:
            detail = f"{payload['status']} by {payload['by'] or 'nobody'}"
        case _:
            detail = str(payload.get("error") or payload.get("tool") or payload.get("step_id", ""))
    return f"{event.seq:>3} {event.type:<16} {detail}"


async def ask(
    sessions: SessionFactory, event: RecordedEvent, tenant_id: str, answer: str | None
) -> None:
    question = event.payload
    print(f"\n{question['prompt']}\n\n{question['context']['reply']}\n")
    while answer not in ("y", "n"):
        answer = (await asyncio.to_thread(input, "Send it? [y/n] ")).strip().lower()
    verdict: approvals.Verdict = "approved" if answer == "y" else "rejected"
    try:
        async with sessions() as session, session.begin():
            await approvals.decide(
                session, uuid.UUID(question["approval_id"]), tenant_id, verdict, "terminal"
            )
    except approvals.ApprovalClosed as closed:
        print(closed)


async def run(
    ticket: dict[str, str], tenant_id: str, timeout_seconds: float, answer: str | None
) -> None:
    db = create_db_engine(get_settings())
    sessions = create_session_factory(db)
    try:
        async with sessions() as session, session.begin():
            run_id = await create_run(
                session, registry.workflows["support_triage"], ticket, tenant_id
            )
        print(f"run {run_id}")
        shown = 0
        deadline = time.monotonic() + timeout_seconds
        while True:
            async with sessions() as session:
                history = await events.load(session, run_id)
            for event in history[shown:]:
                print(line(event))
            if history[-1].type in LAST:
                break
            if len(history) > shown and history[-1].type == EventType.APPROVAL_REQUESTED:
                await ask(sessions, history[-1], tenant_id, answer)
                deadline = time.monotonic() + timeout_seconds
            shown = len(history)
            if time.monotonic() > deadline:
                print("still not finished. Are `make relay` and `make worker` running?")
                return
            await asyncio.sleep(0.3)
        async with sessions() as session:
            email = await session.scalar(select(SentEmail).where(SentEmail.run_id == run_id))
        if email:
            print(f"\nemail to {email.recipient}:\n{email.body}")
    finally:
        await db.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description="Send one support ticket through the agent")
    parser.add_argument("--email", default="asha@example.com")
    parser.add_argument("--subject", default="Refund for my yearly plan")
    parser.add_argument("--body", default="I paid last week. How long until the money arrives?")
    parser.add_argument("--tenant", default="default")
    parser.add_argument("--timeout", type=float, default=120)
    parser.add_argument("--answer", choices=("y", "n"), help="decide without asking")
    args = parser.parse_args()
    ticket = {"email": args.email, "subject": args.subject, "body": args.body}
    asyncio.run(run(ticket, args.tenant, args.timeout, args.answer))


if __name__ == "__main__":
    main()
