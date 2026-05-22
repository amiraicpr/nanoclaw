/**
 * Plane MCP Server — exposes a Plane workspace as tools.
 *
 * Required env:
 *   PLANE_BASE_URL       e.g. https://plane.cprmedia.org
 *   PLANE_API_KEY        plane_api_… token from Plane → settings → API tokens
 *   PLANE_WORKSPACE_SLUG e.g. cpr-ai-lab
 * Optional:
 *   PORT                 default 10260
 *   HOST                 default 127.0.0.1 (use 0.0.0.0 for Docker bridge access)
 *   PLANE_MCP_TOKEN      bearer token clients must present (recommended)
 *
 * Architecture is the same as wiki-mcp: Bun.serve + WebStandard
 * StreamableHTTP MCP transport + a Server with tool handlers. Each
 * incoming HTTP request spins up a fresh server (per-request, like
 * wiki-mcp does) so we get clean per-call lifecycle and no shared
 * state between concurrent agents.
 */
import { Server } from "@modelcontextprotocol/sdk/server/index.js";
import { WebStandardStreamableHTTPServerTransport } from "@modelcontextprotocol/sdk/server/webStandardStreamableHttp.js";

import { registerTools } from "./tools.js";
import { config } from "./api.js";

const PORT = Number(process.env.PORT ?? 10260);
const HOST = process.env.HOST ?? "127.0.0.1";
const AUTH_TOKEN = process.env.PLANE_MCP_TOKEN;

function buildServer(): Server {
  const server = new Server(
    { name: "plane-mcp", version: "0.1.0" },
    { capabilities: { tools: {} } },
  );
  registerTools(server);
  return server;
}

Bun.serve({
  port: PORT,
  hostname: HOST,
  async fetch(req) {
    if (AUTH_TOKEN) {
      const auth = req.headers.get("authorization");
      if (auth !== `Bearer ${AUTH_TOKEN}`) {
        return new Response("Unauthorized", { status: 401 });
      }
    }

    const transport = new WebStandardStreamableHTTPServerTransport({
      sessionIdGenerator: undefined,
      enableJsonResponse: true,
    });
    const server = buildServer();
    await server.connect(transport);

    try {
      return await transport.handleRequest(req);
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      console.error("[plane-mcp] handleRequest error:", msg);
      return new Response(JSON.stringify({ error: msg }), {
        status: 500,
        headers: { "content-type": "application/json" },
      });
    }
  },
});

console.log(`[plane-mcp] listening on http://${HOST}:${PORT}`);
console.log(`[plane-mcp] PLANE_BASE_URL=${config.baseUrl}`);
console.log(`[plane-mcp] PLANE_WORKSPACE_SLUG=${config.defaultSlug}`);
console.log(`[plane-mcp] auth=${AUTH_TOKEN ? "bearer-token-required" : "open (no token set — set PLANE_MCP_TOKEN in prod)"}`);
