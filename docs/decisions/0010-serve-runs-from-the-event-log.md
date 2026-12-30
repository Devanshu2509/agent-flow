# 10. Serve runs from the event log

Date: 2026-12-30
Status: Accepted

## Context

People need to start runs, watch them live, stop them and continue failed ones, over HTTP. Requests
get lost and retried, connections drop, and a worker may be busy with the run at the same moment.

## Decision

- `POST /runs` requires an `Idempotency-Key`. The same key returns the same run, enforced by a unique
  constraint. The same key with a different request is refused.
- The live stream reads the event log, asking for anything after the last `seq` it sent, twice a
  second. `seq` is also the Server-Sent Events id, so a client that reconnects continues where it
  stopped. Redis pub/sub would be faster, but it drops messages, so the log would still have to be
  read to fill the gaps.
- Cancelling locks the run, adds `RunCancelled` and takes away the worker's lease in one
  transaction. The worker can't save anything after that, and its next heartbeat stops the step.
- Replaying a failed run adds `RunResumed` and schedules the failed step again with fresh attempts.
  Everything recorded stays, so finished steps, model answers and tool calls aren't repeated. A tool
  call that ended the run is made again under its old idempotency key.
- A workflow can declare its input as a Pydantic model. The API checks it before starting a run.
- There is no `POST /workflows`. Workflows are Python code that ships with the workers, so uploading
  a definition would describe something no worker can run.

## Consequences

- Updates can be half a second late, and every open stream costs two small queries a second. With
  thousands of viewers, one listener per API process should feed them all.
- Cancelling can't undo a tool call that is already under way. That one call may still finish.
- A failed run whose step code changed too much can't be replayed. The recorded calls no longer
  match, so it fails again and has to be started fresh.
- A browser's `EventSource` can't send an API key header. The dashboard has to pass the stream
  through its own server, which also keeps the key out of the browser.
