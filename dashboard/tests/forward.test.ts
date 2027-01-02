import { createServer, type IncomingMessage, type Server, type ServerResponse } from "node:http";
import type { AddressInfo } from "node:net";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { forward } from "@/lib/forward";

let api: Server;
let got: { url?: string; method?: string; headers: IncomingMessage["headers"]; body: string }[];
let answer: (request: IncomingMessage, response: ServerResponse) => void;

beforeEach(async () => {
  got = [];
  answer = (_, response) => response.setHeader("Content-Type", "application/json").end('{"ok":1}');
  api = createServer(async (request, response) => {
    let body = "";
    for await (const part of request) body += part;
    got.push({ url: request.url, method: request.method, headers: request.headers, body });
    answer(request, response);
  });
  await new Promise<void>((ready) => api.listen(0, "127.0.0.1", ready));
  vi.stubEnv("AGENTFLOW_API_URL", `http://127.0.0.1:${(api.address() as AddressInfo).port}`);
  vi.stubEnv("AGENTFLOW_API_KEY", "secret-key");
});

afterEach(() => {
  vi.unstubAllEnvs();
  api.closeAllConnections();
  api.close();
});

const HOST = "localhost:3000";
const ORIGIN = `http://${HOST}`;

function ask(path: string, init: RequestInit = {}, headers: Record<string, string> = {}) {
  const request = new Request(`${ORIGIN}/api/${path}`, {
    ...init,
    headers: { host: HOST, ...headers },
  });
  return forward(request, path.split("?")[0]!.split("/").map(decodeURIComponent));
}

test("adds the key and passes the rest on", async () => {
  const response = await ask(
    "runs?limit=5",
    { method: "POST", body: '{"workflow":"triage"}' },
    { origin: ORIGIN, "idempotency-key": "k1", "content-type": "application/json", cookie: "a=b" },
  );
  expect(await response.json()).toEqual({ ok: 1 });
  expect(got[0]).toMatchObject({ url: "/runs?limit=5", method: "POST", body: '{"workflow":"triage"}' });
  expect(got[0]!.headers).toMatchObject({ "x-api-key": "secret-key", "idempotency-key": "k1" });
  expect(got[0]!.headers.cookie).toBeUndefined();
});

test("a browser can't choose the key", async () => {
  await ask("runs", {}, { "x-api-key": "another-tenant" });
  expect(got[0]!.headers["x-api-key"]).toBe("secret-key");
});

test("the key never comes back to the browser", async () => {
  const response = await ask("runs");
  expect(JSON.stringify([...response.headers]) + (await response.text())).not.toContain("secret-key");
});

test("keeps the API's status and error", async () => {
  answer = (_, response) => {
    response.statusCode = 409;
    response.end('{"error":{"code":"conflict"}}');
  };
  const response = await ask("runs/1/cancel", { method: "POST" }, { origin: ORIGIN });
  expect(response.status).toBe(409);
  expect(await response.json()).toEqual({ error: { code: "conflict" } });
});

test.each([
  ["another site", "https://evil.example"],
  ["another port", "http://localhost:9999"],
  ["no origin at all", undefined],
  ["a hidden origin", "null"],
])("a change from %s is refused", async (_, origin) => {
  const response = await ask(
    "approvals/1",
    { method: "POST", body: "{}" },
    origin ? { origin } : {},
  );
  expect(response.status).toBe(403);
  expect(got).toEqual([]);
});

test.each(["evil.example:3000", "localhost.evil.example", "192.168.1.20:3000", ""])(
  "a page served as %j can't read anything",
  async (host) => {
    const response = await ask("runs", {}, { host });
    expect(response.status).toBe(403);
    expect(got).toEqual([]);
  },
);

test.each(["documents", "docs", "healthz", "runs/../docs", "runs/%2e%2e/docs", "constructor"])(
  "%s isn't passed on",
  async (path) => {
    const request = new Request(`${ORIGIN}/`, { headers: { host: HOST } });
    const response = await forward(request, path.split("/").map(decodeURIComponent));
    expect(response.status).toBe(404);
    expect(got).toEqual([]);
  },
);

test("a slash inside a name stays inside it", async () => {
  await ask("runs/a%2F..%2F..%2Fdocs");
  expect(got[0]!.url).toBe("/runs/a%2F..%2F..%2Fdocs");
});

test("says what to do when there is no key", async () => {
  vi.stubEnv("AGENTFLOW_API_KEY", "");
  const response = await ask("runs");
  expect(response.status).toBe(503);
  expect((await response.json()).error.message).toContain("dashboard/.env.local");
});

test("says so when the API is down", async () => {
  api.close();
  api.closeAllConnections();
  const response = await ask("runs");
  expect(response.status).toBe(502);
  expect((await response.json()).error.code).toBe("api_unreachable");
});

test("a stream arrives as it is sent, and closes with the page", async () => {
  let send!: ServerResponse;
  const gone = new Promise<void>((resolve) => {
    answer = (_, response) => {
      send = response;
      response.on("close", resolve);
      response.setHeader("Content-Type", "text/event-stream");
      response.write("id: 8\ndata: first\n\n");
    };
  });
  const page = new AbortController();
  const response = await ask("runs/1/stream", { signal: page.signal }, { "last-event-id": "7" });
  expect(got[0]!.headers["last-event-id"]).toBe("7");
  expect(response.headers.get("content-type")).toBe("text/event-stream");
  expect(response.headers.get("cache-control")).toContain("no-transform");

  const reader = response.body!.getReader();
  const read = async () => new TextDecoder().decode((await reader.read()).value);
  expect(await read()).toContain("first");
  send.write("data: second\n\n");
  expect(await read()).toContain("second");

  page.abort();
  await gone;
});

test("the answer that ends a stream has no body", async () => {
  answer = (_, response) => {
    response.statusCode = 204;
    response.end();
  };
  const response = await ask("runs/1/stream");
  expect(response.status).toBe(204);
  expect(response.body).toBeNull();
});
