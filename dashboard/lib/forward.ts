const LOCAL = /^(localhost|127\.0\.0\.1)(:\d+)?$/;
const SECTIONS = new Set(["runs", "workflows", "approvals"]);
const PASSED_ON = ["accept", "content-type", "idempotency-key", "last-event-id"];
const TIMEOUT_MS = 15_000;

function refuse(status: number, code: string, message: string): Response {
  return Response.json({ error: { code, message, details: [] } }, { status });
}

/** Hands a browser's request to the AgentFlow API and adds the API key on the way. */
export async function forward(request: Request, path: string[]): Promise<Response> {
  // There is no login here, so only pages this server gave to this computer may use the key.
  const host = request.headers.get("host") ?? "";
  if (!LOCAL.test(host)) {
    return refuse(403, "forbidden", "The dashboard only works on the computer it runs on.");
  }
  if (request.method !== "GET" && request.headers.get("origin") !== `http://${host}`) {
    return refuse(403, "forbidden", "This request came from another site.");
  }
  if (!SECTIONS.has(path[0] ?? "") || path.some((part) => part === "." || part === "..")) {
    return refuse(404, "not_found", "There is nothing here.");
  }

  const key = process.env.AGENTFLOW_API_KEY;
  if (!key) {
    return refuse(
      503,
      "not_configured",
      "The dashboard has no API key. Set AGENTFLOW_API_KEY in dashboard/.env.local and restart it.",
    );
  }

  const url = new URL(process.env.AGENTFLOW_API_URL ?? "http://localhost:8000");
  url.pathname = `/${path.map(encodeURIComponent).join("/")}`;
  url.search = new URL(request.url).search;

  const headers = new Headers({ "X-API-Key": key });
  for (const name of PASSED_ON) {
    const value = request.headers.get(name);
    if (value) headers.set(name, value);
  }

  // A stream stays open for as long as the page does.
  const streaming = path.at(-1) === "stream";
  const signal = streaming
    ? request.signal
    : AbortSignal.any([request.signal, AbortSignal.timeout(TIMEOUT_MS)]);
  let answer: Response;
  try {
    answer = await fetch(url, {
      method: request.method,
      headers,
      body: request.method === "GET" ? undefined : await request.text(),
      cache: "no-store",
      redirect: "manual",
      signal,
    });
  } catch {
    return refuse(502, "api_unreachable", "The API isn't answering. Is `make api` running?");
  }
  return new Response(answer.body, {
    status: answer.status,
    headers: {
      "Content-Type": answer.headers.get("content-type") ?? "application/json",
      // no-transform: compressing a stream would hold its events back.
      "Cache-Control": "no-store, no-transform",
    },
  });
}
