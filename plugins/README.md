# NanoClaw Plugins

Self-contained extensions to NanoClaw that live alongside the host but are
deployed/operated independently. Each plugin is its own subdirectory with its
own runtime stack (Python, Go, whatever) and its own README explaining setup,
configuration, and how it integrates with NanoClaw.

## What qualifies as a plugin

- **Has its own dependencies.** A Python collector, a Go indexer, a Node
  worker — anything that isn't part of the NanoClaw Node/TS host code.
- **Talks to NanoClaw via well-defined boundaries.** Typical contracts:
  - Container mounts (host plugin dir → agent's `/workspace/extra/<name>/`).
  - subprocess shell-outs from NanoClaw scripts (e.g. `pnpm exec tsx
    scripts/userbot-collect-for-cpr.ts` invoked by the plugin's Python).
  - Shared SQLite files in the plugin's own `data/` dir.
- **Has its own lifecycle.** Its own cron/launchd job, its own logs, its own
  database. NanoClaw doesn't restart it.

## Layout convention

```
plugins/
├── README.md                       (this file)
├── <plugin-name>/
│   ├── README.md                   purpose, setup, integration points
│   ├── CLAUDE.md                   agent-facing context (if any)
│   ├── config.yaml or .env.example configuration template
│   ├── data/                       runtime data (db, logs) — gitignored
│   ├── src/                        source code
│   └── .venv/ or node_modules/     runtime deps — gitignored
```

## Existing plugins

| Plugin | Stack | Purpose |
|--------|-------|---------|
| [cpr-media-analytics](./cpr-media-analytics/) | Python 3.14 | Tashkent media monitoring: RSS + Web scraping + Telegram via userbot bridge → SQLite. Analysis via Claude Haiku 4.5. |

## Adding a new plugin

1. `mkdir plugins/<name>/`
2. Drop a README explaining what it does + setup
3. If it needs to be reached by agent containers: add a mount in the relevant
   `groups/<group>/container.json` `additionalMounts` (host: `plugins/<name>`,
   container: `/workspace/extra/<name>`).
4. If it needs cron: put plist template under `plugins/<name>/launchd/` so the
   user can install it.
5. If the agent should know how to interact with it: add a skill under
   `container/skills/<name>/SKILL.md`.
