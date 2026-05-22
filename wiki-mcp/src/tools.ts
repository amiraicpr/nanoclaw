/**
 * Wiki MCP tools implementation.
 *
 * Tools: wiki_read, wiki_write, wiki_list, wiki_search, wiki_append_idea,
 * wiki_delete (soft-delete to .trash/), wiki_history (git log).
 *
 * Path safety: every path is resolved against wikiRoot and re-checked to
 * prevent traversal (../../etc/passwd, /absolute/escape).
 *
 * Writes are auto-committed to git (if wiki is a git repo) with metadata
 * commit message including tool name and client id. See gitCommit helper.
 *
 * Search is backed by FTS5 SQLite index that's rebuilt on first call and
 * incrementally updated on each wiki_write. Fallback to grep walk if FTS
 * index is unavailable.
 */
import { promises as fs } from 'node:fs';
import path from 'node:path';
import { Database } from 'bun:sqlite';
import { spawnSync } from 'node:child_process';

import type { FtsIndex } from './fts.js';

export interface AuditLogger {
  run: (tool: string, args: string, status: string, durationMs: number, clientId: string) => void;
}

export const tools = [
  {
    name: 'wiki_read',
    description:
      'Read a file from the global wiki. Path is relative to wiki root (e.g. "idea-vault/content-ideas.md", "journal/2026-05-11.md"). Returns the full file text.',
    inputSchema: {
      type: 'object',
      properties: {
        path: { type: 'string', description: 'File path relative to wiki root' },
      },
      required: ['path'],
    },
  },
  {
    name: 'wiki_write',
    description:
      'Write to a wiki file. Modes: "create" (fail if exists), "overwrite" (replace), "append" (add to end). Auto-creates parent directories. Use this to record journal entries, ideas, source ingests, etc.',
    inputSchema: {
      type: 'object',
      properties: {
        path: { type: 'string', description: 'File path relative to wiki root' },
        content: { type: 'string', description: 'Content to write' },
        mode: {
          type: 'string',
          enum: ['create', 'overwrite', 'append'],
          default: 'overwrite',
          description: 'Write mode',
        },
      },
      required: ['path', 'content'],
    },
  },
  {
    name: 'wiki_list',
    description:
      'List files and directories in the wiki. Returns relative paths. If recursive=true, walks subdirectories. Dot-prefixed dirs (.audit, .trash) are skipped in recursive mode.',
    inputSchema: {
      type: 'object',
      properties: {
        dir: { type: 'string', description: 'Directory relative to wiki root, "" for root', default: '' },
        recursive: { type: 'boolean', default: false },
      },
    },
  },
  {
    name: 'wiki_search',
    description:
      'Full-text search across all .md files in wiki. Returns up to `limit` matching files with first matching line snippet. Case-insensitive substring match.',
    inputSchema: {
      type: 'object',
      properties: {
        query: { type: 'string', description: 'Search query (substring, case-insensitive)' },
        limit: { type: 'number', default: 10, description: 'Max results' },
      },
      required: ['query'],
    },
  },
  {
    name: 'wiki_delete',
    description:
      'Soft-delete a wiki file by moving it to .trash/<ISO-timestamp>-<basename>. Original path is preserved in the trash filename for reverse lookup. Not destructive — recoverable via shell mv from .trash/.',
    inputSchema: {
      type: 'object',
      properties: {
        path: { type: 'string', description: 'File path relative to wiki root' },
      },
      required: ['path'],
    },
  },
  {
    name: 'wiki_history',
    description:
      'Show git log for a wiki file (or whole wiki if path omitted). Returns recent commits with timestamp, message, and SHA. Wiki must be a git repo (auto-initialized on first start).',
    inputSchema: {
      type: 'object',
      properties: {
        path: { type: 'string', description: 'File path relative to wiki root, or empty for whole wiki' },
        limit: { type: 'number', default: 10, description: 'Max commits' },
      },
    },
  },
  {
    name: 'wiki_append_idea',
    description:
      'Append a new idea to one of the wiki copilki: "content" (content-ideas.md, for TG/IG/YT content agents) or "dev" (dev-ideas.md, for supervisor/octo). Auto-formats with YYYY-MM-DD header, source, tag, summary.',
    inputSchema: {
      type: 'object',
      properties: {
        vault: { type: 'string', enum: ['content', 'dev'], description: 'Which copilka to write to' },
        title: { type: 'string', description: 'Short idea title (5-10 words)' },
        source: { type: 'string', description: 'Source URL or context (e.g. "голосовое от Шахруза 2026-05-11")' },
        tags: {
          type: 'array',
          items: { type: 'string' },
          description: 'Hashtags without # (e.g. ["content-marketing", "ai"])',
        },
        summary: { type: 'string', description: '1-3 sentences explaining the idea' },
        application: {
          type: 'array',
          items: { type: 'string' },
          description: 'Bullet points of possible applications',
        },
        notes: { type: 'string', description: 'Additional notes / development direction (optional)' },
      },
      required: ['vault', 'title', 'source', 'tags', 'summary'],
    },
  },
];

export function initAuditDb(wikiRoot: string): AuditLogger {
  const auditDir = path.join(wikiRoot, '.audit');
  // mkdir sync at init — no await context here
  try {
    require('node:fs').mkdirSync(auditDir, { recursive: true });
  } catch {
    /* exists */
  }
  const db = new Database(path.join(auditDir, 'audit.db'));
  // Create base table first (without client_id index — added after migration).
  db.exec(`
    CREATE TABLE IF NOT EXISTS audit (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      timestamp TEXT NOT NULL,
      tool TEXT NOT NULL,
      args TEXT,
      status TEXT NOT NULL,
      duration_ms INTEGER NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_audit_timestamp ON audit(timestamp);
  `);
  // Schema migration: add client_id column if it didn't exist (pre-2026-05-11 audits).
  // Done before creating client_id index to handle both fresh DBs and old DBs.
  try {
    db.exec('ALTER TABLE audit ADD COLUMN client_id TEXT NOT NULL DEFAULT ""');
  } catch {
    /* already exists — ok */
  }
  // Now safe to index by client_id.
  db.exec('CREATE INDEX IF NOT EXISTS idx_audit_client ON audit(client_id)');
  const stmt = db.prepare(
    'INSERT INTO audit (timestamp, client_id, tool, args, status, duration_ms) VALUES (?, ?, ?, ?, ?, ?)',
  );
  return {
    run: (tool, args, status, durationMs, clientId) => {
      stmt.run(new Date().toISOString(), clientId, tool, args, status, durationMs);
    },
  };
}

function safePath(wikiRoot: string, p: string): string {
  const full = path.resolve(wikiRoot, p);
  if (!full.startsWith(wikiRoot + path.sep) && full !== wikiRoot) {
    throw new Error(`Path escape attempted: ${p}`);
  }
  return full;
}

/**
 * Auto-commit a wiki write to git. Silent if wiki is not a git repo.
 * Commit message format: `[<tool>][<client>] <path>` so audit log + git log
 * give two complementary views.
 */
function gitCommit(wikiRoot: string, tool: string, client: string, target: string): void {
  const gitDir = path.join(wikiRoot, '.git');
  if (!require('node:fs').existsSync(gitDir)) return;
  try {
    spawnSync('git', ['-C', wikiRoot, 'add', target], { stdio: 'ignore' });
    spawnSync(
      'git',
      [
        '-C',
        wikiRoot,
        'commit',
        '-m',
        `[${tool}][${client}] ${target}`,
        '--allow-empty-message',
        '--quiet',
      ],
      { stdio: 'ignore', env: { ...process.env, GIT_AUTHOR_NAME: client, GIT_COMMITTER_NAME: client, GIT_AUTHOR_EMAIL: `${client}@wiki-mcp`, GIT_COMMITTER_EMAIL: `${client}@wiki-mcp` } },
    );
  } catch {
    // best-effort; do not fail the write
  }
}

/**
 * Ensure wiki is a git repo. Auto-init on first call; idempotent.
 * Called once at server startup from initAuditDb (renamed initWikiBackends).
 */
export function ensureGitRepo(wikiRoot: string): void {
  const gitDir = path.join(wikiRoot, '.git');
  if (require('node:fs').existsSync(gitDir)) return;
  try {
    spawnSync('git', ['-C', wikiRoot, 'init', '--quiet'], { stdio: 'ignore' });
    // Add .audit/ and .trash/ to gitignore to keep history clean of state files
    const gitignore = path.join(wikiRoot, '.gitignore');
    const lines = ['.audit/', '.trash/', '.fts/'];
    let existing = '';
    try {
      existing = require('node:fs').readFileSync(gitignore, 'utf8');
    } catch {
      /* not exist */
    }
    const missing = lines.filter((l) => !existing.includes(l));
    if (missing.length > 0) {
      require('node:fs').writeFileSync(gitignore, (existing ? existing + '\n' : '') + missing.join('\n') + '\n');
    }
    // Initial commit
    spawnSync('git', ['-C', wikiRoot, 'add', '.'], { stdio: 'ignore' });
    spawnSync(
      'git',
      ['-C', wikiRoot, 'commit', '-m', 'wiki-mcp init', '--allow-empty', '--quiet'],
      { stdio: 'ignore', env: { ...process.env, GIT_AUTHOR_NAME: 'wiki-mcp', GIT_COMMITTER_NAME: 'wiki-mcp', GIT_AUTHOR_EMAIL: 'wiki-mcp@local', GIT_COMMITTER_EMAIL: 'wiki-mcp@local' } },
    );
  } catch (err) {
    console.error('[wiki-mcp] ensureGitRepo failed:', err);
  }
}

export async function handleCall(
  params: { name: string; arguments?: Record<string, unknown> },
  wikiRoot: string,
  _audit: AuditLogger,
  client: string,
  fts?: FtsIndex,
): Promise<{ content: Array<{ type: 'text'; text: string }> }> {
  const { name, arguments: args = {} } = params;

  if (name === 'wiki_read') {
    const fp = safePath(wikiRoot, String(args.path));
    const content = await fs.readFile(fp, 'utf8');
    return { content: [{ type: 'text', text: content }] };
  }

  if (name === 'wiki_write') {
    const fp = safePath(wikiRoot, String(args.path));
    const mode = (args.mode as string) ?? 'overwrite';
    const content = String(args.content ?? '');
    await fs.mkdir(path.dirname(fp), { recursive: true });

    if (mode === 'create') {
      try {
        await fs.access(fp);
        throw new Error(`File exists: ${args.path} (use mode=overwrite to replace)`);
      } catch (err) {
        if ((err as NodeJS.ErrnoException).code !== 'ENOENT') throw err;
      }
      await fs.writeFile(fp, content);
    } else if (mode === 'append') {
      await fs.appendFile(fp, content);
    } else {
      await fs.writeFile(fp, content);
    }

    gitCommit(wikiRoot, 'wiki_write', client, String(args.path));
    if (fts && String(args.path).endsWith('.md')) {
      await fts.indexFile(String(args.path));
    }

    return {
      content: [{ type: 'text', text: `OK wrote ${args.path} (mode=${mode}, ${content.length} bytes)` }],
    };
  }

  if (name === 'wiki_delete') {
    const fp = safePath(wikiRoot, String(args.path));
    await fs.access(fp); // throws if not exist
    const trashDir = path.join(wikiRoot, '.trash');
    await fs.mkdir(trashDir, { recursive: true });
    const stamp = new Date().toISOString().replace(/[:.]/g, '-');
    const trashName = `${stamp}-${String(args.path).replace(/\//g, '__')}`;
    const trashPath = path.join(trashDir, trashName);
    await fs.rename(fp, trashPath);
    gitCommit(wikiRoot, 'wiki_delete', client, String(args.path));
    if (fts) fts.removeFile(String(args.path));
    return {
      content: [{ type: 'text', text: `OK soft-deleted ${args.path} → .trash/${trashName}` }],
    };
  }

  if (name === 'wiki_history') {
    const target = args.path ? String(args.path) : '';
    const limit = Number(args.limit ?? 10);
    const gitArgs = ['-C', wikiRoot, 'log', `-n`, String(limit), '--pretty=format:%h | %ai | %an | %s'];
    if (target) {
      gitArgs.push('--', target);
    }
    const result = spawnSync('git', gitArgs, { encoding: 'utf8' });
    if (result.status !== 0) {
      return { content: [{ type: 'text', text: `Git not initialized in wiki (no history)` }] };
    }
    return {
      content: [
        { type: 'text', text: result.stdout.trim() || 'No commits' },
      ],
    };
  }

  if (name === 'wiki_list') {
    const dir = safePath(wikiRoot, String(args.dir ?? ''));
    const recursive = Boolean(args.recursive);

    if (recursive) {
      const items: string[] = [];
      async function walk(d: string): Promise<void> {
        const entries = await fs.readdir(d, { withFileTypes: true });
        for (const e of entries) {
          if (e.name.startsWith('.')) continue; // skip .audit, .trash, etc
          const full = path.join(d, e.name);
          const rel = path.relative(wikiRoot, full);
          if (e.isDirectory()) {
            items.push(rel + '/');
            await walk(full);
          } else {
            items.push(rel);
          }
        }
      }
      await walk(dir);
      return { content: [{ type: 'text', text: items.join('\n') }] };
    }

    const entries = await fs.readdir(dir, { withFileTypes: true });
    const lines = entries
      .filter((e) => !e.name.startsWith('.'))
      .map((e) => (e.isDirectory() ? `${e.name}/` : e.name));
    return { content: [{ type: 'text', text: lines.join('\n') }] };
  }

  if (name === 'wiki_search') {
    const query = String(args.query);
    const limit = Number(args.limit ?? 10);

    if (fts) {
      // FTS5 path — BM25 ranking + snippets with <mark> highlighting
      const results = fts.search(query, limit);
      if (results.length === 0) {
        return { content: [{ type: 'text', text: 'No matches' }] };
      }
      const lines = results.map((r) => `${r.path}\n  ${r.snippet}`);
      return { content: [{ type: 'text', text: lines.join('\n\n') }] };
    }

    // Fallback: grep walk (FTS not initialized — should not happen in production)
    const lq = query.toLowerCase();
    const results: string[] = [];
    async function walk(d: string): Promise<void> {
      if (results.length >= limit) return;
      const entries = await fs.readdir(d, { withFileTypes: true });
      for (const e of entries) {
        if (results.length >= limit) return;
        if (e.name.startsWith('.')) continue;
        const full = path.join(d, e.name);
        if (e.isDirectory()) {
          await walk(full);
        } else if (e.name.endsWith('.md')) {
          const content = await fs.readFile(full, 'utf8');
          if (content.toLowerCase().includes(lq)) {
            const rel = path.relative(wikiRoot, full);
            const matchLine = content.split('\n').find((l) => l.toLowerCase().includes(lq)) ?? '';
            results.push(`${rel}: ${matchLine.trim().slice(0, 120)}`);
          }
        }
      }
    }
    await walk(wikiRoot);
    return {
      content: [
        { type: 'text', text: results.length > 0 ? results.join('\n') : 'No matches' },
      ],
    };
  }

  if (name === 'wiki_append_idea') {
    const vault = String(args.vault);
    if (vault !== 'content' && vault !== 'dev') {
      throw new Error(`Invalid vault: ${vault} (must be "content" or "dev")`);
    }
    const fileName = vault === 'content' ? 'idea-vault/content-ideas.md' : 'idea-vault/dev-ideas.md';
    const fp = safePath(wikiRoot, fileName);

    const date = new Date().toISOString().slice(0, 10);
    const tags = (args.tags as string[]).map((t) => '#' + t.replace(/^#+/, '')).join(' ');
    const applicationBullets = ((args.application as string[]) ?? []).map((a) => `- ${a}`).join('\n');

    const entry = [
      `\n## ${date} — ${args.title}`,
      ``,
      `**Источник:** ${args.source}`,
      `**Tag:** ${tags}`,
      ``,
      `**Суть:** ${args.summary}`,
      ``,
      `**Возможное применение:**`,
      applicationBullets || '- (TBD)',
      ``,
      args.notes ? `**Дальнейшее развитие:** ${args.notes}` : '',
      `---`,
    ]
      .filter((s) => s !== null && s !== undefined)
      .join('\n');

    // Prepend (newest on top) — read existing, find first ## header, insert before
    let existing = '';
    try {
      existing = await fs.readFile(fp, 'utf8');
    } catch {
      // file doesn't exist — write fresh with stub header
      existing = `---\ntitle: "Копилка идей (${vault})"\ntype: idea-vault\ncreated: ${date}\nupdated: ${date}\n---\n\n# ${vault === 'content' ? '📚 Копилка идей для контента' : '🔧 Копилка идей для разработки'}\n\nНовые записи — сверху файла.\n\n---\n`;
    }

    // Insert entry right after the first --- separator line that closes the intro
    const sep = '\n---\n';
    const firstSep = existing.indexOf(sep, existing.indexOf('---', 1) + 3); // skip frontmatter --- pair
    let newContent: string;
    if (firstSep === -1) {
      newContent = existing + entry + '\n';
    } else {
      newContent =
        existing.slice(0, firstSep + sep.length) + entry + '\n' + existing.slice(firstSep + sep.length);
    }

    await fs.writeFile(fp, newContent);
    gitCommit(wikiRoot, 'wiki_append_idea', client, fileName);
    if (fts) await fts.indexFile(fileName);
    return {
      content: [
        {
          type: 'text',
          text: `OK appended idea "${args.title}" to ${fileName} (vault=${vault}, tags=${tags})`,
        },
      ],
    };
  }

  throw new Error(`Unknown tool: ${name}`);
}
