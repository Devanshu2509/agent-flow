# 11. Put a server between the browser and the API

Date: 2026-12-30
Status: Accepted. One point is changed by [12](0012-show-what-happened-in-every-list.md).

## Context

The dashboard has to start runs, follow them live and answer approvals. The API identifies a tenant by
a key in a header. A browser's `EventSource` can't send that header, and a key inside a web page can be
read by anyone who opens it.

## Decision

- The dashboard is a Next.js app. The browser only talks to its server, which adds the key and passes
  the request on. It forwards runs, workflows and approvals, and nothing else.
- There is no login yet, so the server has to be sure who is asking. It only answers under the names
  `localhost` and `127.0.0.1`, and refuses changes whose `Origin` isn't its own page. Otherwise any
  website open in the same browser could approve things. No other site can show it in a frame.
- The event log is the only live source. Every event has a number, so after a lost connection the page
  asks for what came after the last one it has. Status, tokens and cost are read from the API again
  after new events, instead of being worked out a second time in the browser.
- The timeline is drawn from the same events. A `StepStarted` with no ending before the next one means
  a worker was lost. Nothing in the engine had to be added to show that.
- Long stretches with nobody working are drawn shorter and labelled. At a true scale, a reply waiting
  overnight would make the work around it invisible.
- The start form is built from the workflow's input schema. Schemas with nested objects or lists get a
  JSON box instead.

## Consequences

- Before this can run anywhere but on your own computer, it needs a login. The name typed into an
  approval isn't checked either.
- All of the dashboard's users share one key, so they see one tenant.
- Every open run page holds one connection. Browsers allow about six to one address over HTTP/1.1, so a
  seventh open run page would wait.
