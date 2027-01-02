# 12. Show what happened in every list

Date: 2027-01-01
Status: Accepted. Changes one point of [11](0011-put-a-server-between-browser-and-api.md).

## Context

The first dashboard listed a workflow name, a status and a time. To learn what a run was about, or why
it failed, you had to open it. And on a run's page you could see how it ended, but not how it stood at
the moment something went wrong.

## Decision

- `GET /runs` also returns each run's input, output, error, cost and its latest 100 events, as types
  without payloads. That is enough to name a run, say how it is doing and draw its history in one row.
  Long texts are cut to 300 characters, so a page stays small.
- `GET /runs/summary` counts the last 24 hours, and `GET /runs/search` looks through the inputs. Both
  read the existing tables. Nothing is counted ahead of time, so nothing can drift from the log.
- A run's page can be stepped through event by event. The browser works out the steps, the cost so far
  and what a new worker would reuse from the events it already has. ADR 11 left that to the API, but
  the API only knows how a run stands now. The run's totals still come from the API.
- After one question is answered and the next takes its place, the buttons stay off for 0.6 seconds. A
  double click would otherwise approve a reply nobody has read. For the same reason, a question that
  somebody else answered is never swapped for another one without a click.

## Consequences

- The browser repeats a small part of the engine's replay rules. A new event type has to be taught to
  both, and one the browser doesn't know shows up under its plain name.
- Search reads every input of a tenant. That takes about 10 ms for 1,400 runs, but will need an index
  for hundreds of thousands.
