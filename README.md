# Project Mu

Project Mu is an automated media engine and simulation network for a simulated NFL
universe. It loads Madden 27 PC franchise saves, updates the PostgreSQL league
database, runs statistical/management engines, generates newsroom articles, and serves
the Mu_Network web frontend and `#debug` control API. See `PROJECT_SPEC.md` for the
architecture, data model, engines, and repository layout.

## Prerequisites

- **Python**: a repo `.venv` with `requirements.txt` installed (`python3 -m venv .venv`
  then `.venv/bin/pip install -r requirements.txt`).
- **Node.js 26**: install with `npm install` in `Mu_Network/` (frontend) and
  `pipeline/save_reader/` (PC save reader).
- **PostgreSQL**: create a database, apply `db/init_db.sql`, then seed it with
  `db/seed_clean_db.py`.
- **Environment**: copy `.env.example` to `.env` and fill in the placeholders
  (`DATABASE_URL`, `OPENCODE_GO_API_KEY`, `DEBUG_TOKEN`, etc.). Text/tool loops
  use the OpenCode Go allowance, or explicit local Ollama (`OLLAMA_HOST`);
  local embeddings/headshots and the subscription image tools need no paid API key.

```bash
createdb madden
psql -d madden -f db/init_db.sql
.venv/bin/python -m db.seed_clean_db
```

## Key commands

```bash
# Watch Madden PC saves and run load -> engines -> articles (see --help)
.venv/bin/python -m pipeline.watch_save --saves-dir <dir>

# Load a snapshotted save directly (dry-run unless --commit)
.venv/bin/python -m pipeline.load_save <save.json> [--commit]

# Run post-save engines/articles on the current database state
.venv/bin/python -m pipeline.weekly_engines [--mode weekly] [--no-articles]

# Run the newsroom weekly article slate
.venv/bin/python -m newsroom.weekly_run

# Serve the FastAPI backend (port 8000)
.venv/bin/python -m uvicorn server.api:app --host 0.0.0.0 --port 8000 --reload

# Frontend dev server (Mu_Network, Vite on port 8443)
cd Mu_Network && npm run dev

# Coordination plane CLI (board, leases, tasks)
.venv/bin/python -m tools.mu_coord --help
```

## Tests

```bash
# Offline Python suite (no PostgreSQL integration tests)
.venv/bin/python -m pytest -m "not integration"

# PC save reader JS tests
node --test pipeline/save_reader/test/*.test.mjs

# pip dependency check
.venv/bin/python -m pip check
```

PostgreSQL integration tests use the `madden_test` database only.
