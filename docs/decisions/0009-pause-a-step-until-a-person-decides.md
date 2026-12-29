# 9. Pause a step until a person decides

Date: 2026-12-29
Status: Accepted

## Context

Some steps need a person's OK first, like sending a reply a model wrote. That can take hours. A
worker can't sit and wait, and a crash meanwhile must not lose or repeat anything.

## Decision

- A step calls `ctx.ask_person(prompt, context, expires_after)`. The worker saves the question,
  marks the run `waiting` and gives up its lease in one transaction. Nothing runs while it waits.
- A decision and the message that schedules the step again are saved in one transaction. The step
  runs from the top, replays what it already did, and gets the decision back.
- The first decision wins, enforced by a row lock. The same decision again is accepted, so a double
  click is harmless. A different or late one is refused.
- The reaper expires unanswered questions. Only "approved" counts as a yes.
- The question is hashed. If the step asks something else after a code change, the run fails
  instead of using an approval that was given for other text.
- `support_triage` asks before sending any reply from the model. A rejected or expired one goes to
  the `people` queue.
- The API needs a key, and the key decides the tenant. With no keys set, it refuses everyone.

## Consequences

- A step can ask only once. Asking again after changes needs a second step.
- Expiry needs `make reaper` running, and can be up to 15 seconds late.
- The key proves which tenant is calling, but not which person. The `by` name is taken on trust
  until there are user accounts.
- Reviewers can approve or reject, but can't edit the reply.
