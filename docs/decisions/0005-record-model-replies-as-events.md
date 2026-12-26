# 5. Record every model reply as an event

Date: 2026-12-25
Status: Accepted

## Context

An agent step makes several model calls, and each one costs money and gives a different answer
every time. If a worker dies on the third call, starting the step over pays for the first two
again and may take a different path.

## Decision

The agent loop calls models and tools only through `ctx`. Each finished reply is saved as an
`LLMCalled` event with the model, a hash of the prompt, tokens, cost, latency and the reply. A
restarted step gets saved replies back in order and makes only the calls that are missing. If a
prompt's hash differs from the saved one, the run fails with `NonDeterminismError`.

- The provider's own content blocks are stored as a JSON string. Claude checks that earlier
  turns come back unchanged, and JSONB reorders object keys.
- Tool results are turned into text with sorted keys, for the same reason.
- Wrong arguments and unknown tools are recorded too, and shown to the model as failed calls.
  Outages aren't. They fail the step, which is retried and replays up to that point.
- The turn limit and token budget count replayed calls, so a crash doesn't reset them.

## Consequences

- A crash repeats at most the one model call that was in flight. That call is paid for twice.
- An agent can only call the tools it was given, even if the worker has others.
- Changing an agent's prompt or tools while one of its steps is half done fails that run.
- Events get larger, because each one holds a full reply.
