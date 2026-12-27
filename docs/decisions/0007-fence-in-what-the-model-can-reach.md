# 7. Fence in what a model can reach

Date: 2026-12-26
Status: Accepted

## Context

`http_get` takes an address and `sql_query` takes SQL, both written by a model. The model can be
wrong, or talked into something by text it has read. Asking it nicely in the prompt isn't enough.

## Decision

`http_get`:

- Reads https pages on listed sites only. The list is empty until someone fills it in.
- Doesn't follow redirects, because one could lead to a site that isn't listed.
- Stops after 10 seconds or 500 KB, and returns up to 15,000 characters of text.

`sql_query`:

- Runs on a throwaway in-memory SQLite copy of a small demo shop. It has no connection to our own
  database. A read-only login on Postgres would need its grants kept right forever.
- SQLite's authorizer allows reads and a short list of functions. Everything else is refused.
- Stops after 2 seconds, 50 rows, 30 columns or 15,000 characters.

Refusals go back to the model as a failed call with the reason, so it can try something else.

## Consequences

- A site that is down is reported to the model. It doesn't fail or retry the step.
- Allowed sites are trusted. Text from them still reaches the model and can influence it.
- `sql_query` can read every customer in the shop, so it must not be given to an agent that
  answers one of them.
