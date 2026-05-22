/**
 * FTS5 full-text search index for wiki.
 *
 * SQLite FTS5 virtual table lives in wiki/.fts/index.db. Indexes all .md
 * files. Incremental: each `wiki_write` / `wiki_delete` / `wiki_append_idea`
 * updates the index for that file. Initial bulk index runs on first start
 * (or if the table is empty).
 *
 * Tokenizer: `unicode61 remove_diacritics 2` — handles Cyrillic/Latin
 * unified, case-insensitive, accent-insensitive.
 *
 * Search: BM25 ranking by default, returns snippets with `<mark>...</mark>`
 * around match phrases.
 */
import { promises as fs } from 'node:fs';
import nodeFs from 'node:fs';
import path from 'node:path';
import { Database } from 'bun:sqlite';

export interface FtsIndex {
  search: (query: string, limit: number) => Array<{ path: string; snippet: string; score: number }>;
  indexFile: (relPath: string) => Promise<void>;
  removeFile: (relPath: string) => void;
  reindexAll: () => Promise<{ indexed: number; durationMs: number }>;
}

export function initFtsIndex(wikiRoot: string): FtsIndex {
  const ftsDir = path.join(wikiRoot, '.fts');
  try {
    nodeFs.mkdirSync(ftsDir, { recursive: true });
  } catch {
    /* exists */
  }
  const db = new Database(path.join(ftsDir, 'index.db'));
  db.exec(`
    CREATE VIRTUAL TABLE IF NOT EXISTS wiki_fts USING fts5(
      path,
      content,
      tokenize = 'unicode61 remove_diacritics 2'
    );
  `);

  const insertStmt = db.prepare('INSERT INTO wiki_fts(path, content) VALUES (?, ?)');
  const deleteStmt = db.prepare('DELETE FROM wiki_fts WHERE path = ?');
  const searchStmt = db.prepare(`
    SELECT path,
           snippet(wiki_fts, 1, '<mark>', '</mark>', '…', 24) as snippet,
           bm25(wiki_fts) as score
    FROM wiki_fts
    WHERE wiki_fts MATCH ?
    ORDER BY bm25(wiki_fts)
    LIMIT ?
  `);

  async function indexFile(relPath: string): Promise<void> {
    const full = path.join(wikiRoot, relPath);
    deleteStmt.run(relPath);
    try {
      const content = await fs.readFile(full, 'utf8');
      insertStmt.run(relPath, content);
    } catch {
      /* file removed — already deleted from index, that's fine */
    }
  }

  function removeFile(relPath: string): void {
    deleteStmt.run(relPath);
  }

  async function reindexAll(): Promise<{ indexed: number; durationMs: number }> {
    const start = Date.now();
    db.exec('DELETE FROM wiki_fts');
    let count = 0;
    async function walk(d: string): Promise<void> {
      const entries = await fs.readdir(d, { withFileTypes: true });
      for (const e of entries) {
        if (e.name.startsWith('.')) continue;
        const full = path.join(d, e.name);
        if (e.isDirectory()) {
          await walk(full);
        } else if (e.name.endsWith('.md')) {
          const content = await fs.readFile(full, 'utf8');
          const rel = path.relative(wikiRoot, full);
          insertStmt.run(rel, content);
          count++;
        }
      }
    }
    await walk(wikiRoot);
    return { indexed: count, durationMs: Date.now() - start };
  }

  function search(query: string, limit: number): Array<{ path: string; snippet: string; score: number }> {
    try {
      return searchStmt.all(query, limit) as Array<{ path: string; snippet: string; score: number }>;
    } catch (err) {
      // FTS5 MATCH syntax errors (e.g. malformed query) — fall back to LIKE
      const likeStmt = db.prepare(
        'SELECT path, substr(content, 1, 240) as snippet, 0 as score FROM wiki_fts WHERE content LIKE ? LIMIT ?',
      );
      return likeStmt.all('%' + query + '%', limit) as Array<{
        path: string;
        snippet: string;
        score: number;
      }>;
    }
  }

  // Auto-bulk-index on first start if table is empty
  const count = (db.prepare('SELECT COUNT(*) as c FROM wiki_fts').get() as { c: number }).c;
  if (count === 0) {
    console.log(`[wiki-mcp] FTS5 index empty, bulk-indexing wiki...`);
    reindexAll().then(({ indexed, durationMs }) => {
      console.log(`[wiki-mcp] FTS5 indexed ${indexed} files in ${durationMs}ms`);
    });
  } else {
    console.log(`[wiki-mcp] FTS5 index has ${count} files (will incremental update)`);
  }

  return { search, indexFile, removeFile, reindexAll };
}
