import { forward } from "@/lib/forward";

type Context = RouteContext<"/api/[...path]">;

async function handle(request: Request, context: Context): Promise<Response> {
  return forward(request, (await context.params).path);
}

export { handle as GET, handle as POST };
