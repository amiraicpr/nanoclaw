/**
 * Wiki MCP Server — standalone MCP server exposing global wiki as tools.
 *
 * Required env: WIKI_ROOT (absolute path to wiki directory).
 * Optional env: PORT (default 10256), HOST (default 127.0.0.1), WIKI_MCP_TOKEN.
 *
 * One server instance serves one wiki root. For multi-tenant (multiple clones,
 * each with its own wiki) — run one process per tenant on different ports.
 *
 * Architecture: Bun.serve() HTTP + WebStandardStreamableHTTPServerTransport
 * + standard MCP Server class with tool handlers.
 */
import { Server } from '@modelcontextprotocol/sdk/server/index.js';
import { WebStandardStreamableHTTPServerTransport } from '@modelcontextprotocol/sdk/server/webStandardStreamableHttp.js';
import { CallToolRequestSchema, ListToolsRequestSchema } from '@modelcontextprotocol/sdk/types.js';

import { tools, handleCall, initAuditDb, ensureGitRepo } from './tools.js';
import { initFtsIndex } from './fts.js';

const WIKI_ROOT = process.env.WIKI_ROOT;
if (!WIKI_ROOT) {
  console.error('[wiki-mcp] FATAL: WIKI_ROOT env not set. Refusing to start.');
  console.error('[wiki-mcp] Set WIKI_ROOT to an absolute path to your wiki directory.');
  process.exit(1);
}
const PORT = Number(process.env.PORT ?? 10256);
const HOST = process.env.HOST ?? '127.0.0.1';
const AUTH_TOKEN = process.env.WIKI_MCP_TOKEN;

const audit = initAuditDb(WIKI_ROOT);
ensureGitRepo(WIKI_ROOT);
const fts = initFtsIndex(WIKI_ROOT);

function buildServer(clientId: string) {
  const server = new Server(
    { name: 'wiki-mcp', version: '0.2.0' },
    { capabilities: { tools: {} } },
  );

  server.setRequestHandler(ListToolsRequestSchema, async () => ({ tools }));
  server.setRequestHandler(CallToolRequestSchema, async (req) => {
    const start = Date.now();
    try {
      const result = await handleCall(req.params, WIKI_ROOT!, audit, clientId, fts);
      audit.run(
        req.params.name,
        JSON.stringify(req.params.arguments ?? {}).slice(0, 500),
        'ok',
        Date.now() - start,
        clientId,
      );
      return result;
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      audit.run(
        req.params.name,
        JSON.stringify(req.params.arguments ?? {}).slice(0, 500),
        'err: ' + msg,
        Date.now() - start,
        clientId,
      );
      throw err;
    }
  });

  return server;
}

Bun.serve({
  port: PORT,
  hostname: HOST,
  async fetch(req) {
    if (AUTH_TOKEN) {
      const auth = req.headers.get('authorization');
      if (auth !== `Bearer ${AUTH_TOKEN}`) {
        return new Response('Unauthorized', { status: 401 });
      }
    }

    const clientId =
      req.headers.get('x-agent-id') ??
      req.headers.get('x-client-name') ??
      (req.headers.get('user-agent') ?? '').slice(0, 50) ??
      'unknown';

    const transport = new WebStandardStreamableHTTPServerTransport({
      sessionIdGenerator: undefined,
      enableJsonResponse: true,
    });
    const server = buildServer(clientId);
    await server.connect(transport);

    try {
      return await transport.handleRequest(req);
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      console.error('[wiki-mcp] handleRequest error:', msg);
      return new Response(JSON.stringify({ error: msg }), {
        status: 500,
        headers: { 'content-type': 'application/json' },
      });
    }
  },
});

console.log(`[wiki-mcp] listening on http://${HOST}:${PORT}`);
console.log(`[wiki-mcp] WIKI_ROOT=${WIKI_ROOT}`);
console.log(`[wiki-mcp] auth=${AUTH_TOKEN ? 'bearer-token-required' : 'open (no token set)'}`);
console.log(`[wiki-mcp] client-id source: X-Agent-Id header (or fallback to user-agent)`);
