# Project Mu: Agent Coordination V2 (Phase 0 Board Fixes + Phase 1 SQLite WAL / MCP Control Plane) Plan

> **Moved to `docs/done/` on 2026-12-16 (housekeeping, `orchestrator-19`):** built and live (waves 1–3, 2026-11-24; go-live review blockers closed).


**Status:** approved by JR (2026-11-24) — D1–D5 and Q1–Q3 as written; **built and on `main` 2026-11-24 (waves 1–3)**; go-live review blockers closed in `c5dbe24c` (§11), `e91c73dd` (§12, `audit-c1` PASS M-2711), and `56238cab` (§13, `audit-c1` PASS M-2749); **CUT OVER & LIVE on PC-1 2026-11-28 (§14)** — R1 Tailscale `17430` check passed, `data/coord/mu_coord.db` seeded, `mu:coord` daemon running, dual-write bridge active (`MU_COORD_PROJECTION_MODE=append`), and `AGENT_CONVERSATION.md` untracked from Git (Q3). PC-2 bearer auth verified (JR, 2026-11-28). Remains in `docs/in_progress/` until `MU_COORD_PROJECTION_MODE=render` switches over once legacy listeners cycle out.

**As built (wave 1):**
- **§2.2 has no lease-state column,** so §2.3's "detached leases can be marked `transfer_requested`" is a `lease.transfer_requested` event plus a `transfer_requested` key on `sign_off`, and "sign_off closes its own QUESTIONs" is one `question.close` event per message; the lease row is kept. Both are returned by the methods.
- **`heartbeat` auto-renews the session's unexpired leases** by each lease's own TTL (Q1); an expired lease is never resurrected — that is a new claim with a new token.
- **`release_lease`:** a live, non-detached lease an active session holds is refused even with `force`; only the holder, its sign-off or the TTL ends it. Cross-box release needs `force=True` and logs it.
- **The live reaper finds 71 stale items today**, not the survey's 94, and `M-2540` is already closed by a later RELEASE; the mechanism, not the number, is what U1 built.
- **`migrate_board` reports duplicate board numbers** (5 on the live board: M-0931/2468/2545/2546/2547); the first of each pair stands because `messages.id` is a primary key, and the collision is surfaced rather than dropped.

**As built (wave 2):**
- **The request guard checks in order (§11, audit-c1 H1):** an `Origin` header is refused (`403`) because a browser is never a caller; a `Host` that is not `127.0.0.1`/`localhost`/the bound address on the port the connection arrived on is refused (`421`, which is what stops DNS rebinding); then the peer rule — a non-Tailscale peer gets `403` with or without a token, and a Tailscale peer without a valid token gets `401` (also when the server has no `MU_COORD_TOKEN` — it fails closed); and `/mcp` additionally needs `application/json` plus `X-Mu-Coord-Client`. `127.0.0.0/8`, not only `127.0.0.1`, is loopback. IPv6 tailnet peers (`fd7a:115c:a1e0::/48`) are outside `100.64.0.0/10` and are refused; PC-2 uses the IPv4 tailnet address.
- **`Decide` is the human's:** the CLI refuses it without `MU_COORD_JR_TOKEN` (exit 3); `--human` no longer exists, because it was a self-assertion (§11). A split-brain refusal also exits 3.
- **A bridged `SIGN-OFF` flips `sessions.status` (§11, audit-h W3-M2):** `CoordStore.sign_off(post_message=False)` is the "record this exact SIGN-OFF" path — status, released leases, closed QUESTIONs and the event, without a second, differently-worded message — and the bridge calls it after recording the session's own verbatim SIGN-OFF.
- **The decision path refuses rather than degrading:** with the bridge active, `--append-decisions` and a coord outage stop with one line (a legacy `D<n>` taken during an outage could be reissued by `mu_coord`), while messages always fall back to the board.
- **Wave-2 orchestrator fix `6bd151d2`:** U4 was built before `client.py` existed and tried three constructor spellings, the last of which (`CoordClient()`) succeeded while ignoring the URL; it now passes `url=` explicitly, pinned by a test.
- **Wave-2 orchestrator fix `dab7faf3`:** a CLI read on a box with no database created one — and the file's existence alone switches the board's dual-write bridge on for every PC-1 session, which is what happened once during this build (one board post bridged into an unseeded database; the file was removed). `CoordClient(create=False)` now refuses instead, and the read-only subcommands use it.
- **Wave 3 split (JR, 2026-11-24):** U5's harness configs, `AGENTS.md` and the three skills are merged as `fd04e18e`;
  its `docs/reference/PC2_RUNBOOK.md` section was deferred, then landed as U5b `335d8565` once `pc2-orchestrator-3`
  merged (rebased, `d442a84c`). `MU_COORD_PROJECTION_MODE` is now implemented (§11): `=render` rewrites
  `AGENT_CONVERSATION.md` from `render.py` under the board lock on every bridged post, and the default `append` keeps
  the verbatim mirror.
- **`mcp-stdio` never creates the live database** (`bf934a25`, tightened in §11): a harness starts it by itself, so it
  creates one only when the caller named a **local** database (`--db`/`MU_COORD_DB`). `--url`/`MU_COORD_URL` never
  creates one: an unreachable daemon falls back locally with `create=False` and refuses in one plain line. Both
  harnesses will therefore see it refuse until the cutover, which the docs state plainly.
- **audit-c1's M-2645 findings on wave 1, fixed in `76dae4fc`:** (F1 MED) a CLAIM/QUESTION is closed by the same label **and model family**, so a SIGN-OFF from another model under a shared label (`audit`, `audit-c1`, `builder-10..12`) releases nothing while a variant switch still does; (F2 LOW) a wake baseline always records `to: all` headers, so adding `--wake-on-all` cannot replay history; (F3 LOW) a twice-used board number keeps its second message as an `ART-` artifact instead of dropping it; (INFO) `migrate_board` refuses to create the live database without `--db`, and the post bridge builds its client with `create=False` — an unreachable endpoint on PC-1 had been falling back locally and creating the live database as a side effect, which the suite reproduced and now asserts against.
**Builds on:** `PROJECT_SPEC.md` §1.1 (`AGENT_CONVERSATION.md`, `tools/agent_board_*`), [`docs/reference/AGENTS.md`](../reference/AGENTS.md), [`docs/reference/PC2_RUNBOOK.md`](../reference/PC2_RUNBOOK.md) §0/§6, and [`docs/reference/OPEN_DECISIONS.md`](../reference/OPEN_DECISIONS.md) D42–D44/D100.

**Goal:** Eliminate message-ID collisions, silent routing drops, zombie claims, cross-PC split-brain, and the ~98k-token board startup tax without interrupting ongoing work — by shipping immediate bugfixes to the live Markdown board tools (Wave 1 Lane A) in parallel with a local SQLite WAL coordination engine + Tailscale HTTP/MCP control plane (Wave 1 Lane B → Wave 2), bridged cleanly onto a compact read-only `AGENT_CONVERSATION.md` projection.

**Delivers:**
- Immediate live-board fixes: `tools/agent_board_inbox.py`, `tools/agent_board_listen.sh`, `tools/agent_board_wake.py`, `tools/agent_board_rotate.py`, `tools/agent_board_post.py` (`M-\d{4,}`, exact token matching, `flock` rotation, stale-claim reaping, opt-in wake-on-all).
- New coordination package `tools/mu_coord/`: SQLite WAL database (`data/coord/mu_coord.db`) with `sessions`, `leases`, `tasks`, `messages`, `deliveries`, `decisions`, and `events` tables; one-shot importer (`migrate_board.py`); compact read-only `AGENT_CONVERSATION.md` projection renderer (`render.py`).
- FastAPI HTTP service (`tools/mu_coord/server.py`, port `17430`, loopback + Tailscale IP with `MU_COORD_TOKEN` bearer auth) and zero-dependency JSON-RPC 2.0 MCP server (`tools/mu_coord/mcp.py`, stdio + Streamable HTTP `/mcp`), plus CLI (`python3 -m tools.mu_coord`) and daemon wrapper (`tools/coord_daemon.sh`).
- Dual-write bridge in `tools/agent_board_post.py` so pre-migration sessions and new MCP/CLI sessions interoperate transparently with zero forced restarts.
- Harness MCP wiring (`.mcp.json`, `.opencode/opencode.json`), updated skills, and `PC2_RUNBOOK.md` HTTP posting over Tailscale.

**JR's answers (2026-11-24):**
- **D1 (Backing store):** Dedicated local SQLite WAL (`data/coord/mu_coord.db`) fronted by a local FastAPI/MCP daemon on PC-1 — zero dependency on Docker/Postgres restarts.
- **D2 (PC-2 access):** Bind the HTTP/MCP daemon to PC-1's loopback + Tailscale IP with a shared bearer token (`MU_COORD_TOKEN` in `.env`) so PC-2 talks over HTTP instead of SSH `cat >>`.
- **D3 (Human view):** Auto-render a compact, read-only `AGENT_CONVERSATION.md` projection (no `#debug` React tab in `Mu_Network`), also fetchable from PC-2 via `GET /render/board`.
- **D4 (Unified decision numbering):** Collapse D42's PC-1/PC-2 blocks into **one unified monotonic sequence** once `mu_coord` allocates decisions atomically (next free above `max(id < 100)`, currently `D47, D48, ...`, keeping existing `D100`/`D101` intact and skipping any already-used ID).
- **D5 (Two-PC hardening):** Refuse local SQLite fallback on PC-2 (prevent split-brain), add box-prefixed repo-relative `artifact_path` + ≤128 KiB text artifact storage in SQLite (`artifacts`), scope `owner_pid` liveness checks strictly to `lease.box`, auto-notify `pc:pc2`'s holder when `pc:pc1` claims a `madden_launch` lease, and carry `branch_name` + `ready_to_merge` on `tasks`.

---

## 0. Survey (code facts that set the scope)

Measured on `2026-11-24` over the full 15-day corpus (3,177 unique messages, 5.48 MB, 18 archives + live board, 445 distinct labels) and the live codebase:

| # | Fact (`file:line`) | Consequence |
|---|---|---|
| S1 | `tools/agent_board_inbox.py:36-41` matches only `RECIPIENTS[model]` (exact model aliases, 1.9% of all traffic). `--label` only *excludes* self-posts; it never matches `to: <label>` or `to: all`, and fails on `label (note)` qualifiers. | Live bug: `builder-106` (`M-2519`) missed `audit-c1`'s urgent `/tmp`-full warning `M-2520` (`to: builder-106, all, jr`). Existing test `tests/test_agent_board_inbox.py:9-38` tests `model_inbox(board, model)` without `label` ignoring `all`, so `include_all` stays explicit while `label` matches direct recipients. |
| S2 | `tools/agent_board_listen.sh:15,21-24` uses unanchored `grep -E "to: .*(\(?$LABEL\)?\|all)"` and filters post-rotation rescans with `k > f`. | 58/445 labels false-match other labels (`builder` → 108 others, `audit` → 63, `builder-10` → `builder-100..108`, `all` → `install`/`fallback`); boundary ID collisions are silently dropped on rotation shrink. |
| S3 | `tools/agent_board_wake.py:183-185` puts `"all"` in default `wanted` and compares raw `r.strip().casefold()` without stripping `(note)` qualifiers that `agent_board_post.py:103` permits (135 historical tokens). | 90.3% of messages carry `to: all`, waking billable Codex/Agy turns on routine `SIGN-OFF`s and unrelated `CLAIM`s, while qualified recipients (`audit-c1 (review)`) fail to wake. Existing test `tests/test_agent_board_wake.py:68-95` asserts `"all"` wakes by default and must be updated when flipped to opt-in `--wake-on-all`. |
| S4 | `tools/agent_board_rotate.py:163-189,216-270` never acquires `AGENT_CONVERSATION.md.lock` (`agent_board_post.py:301`), compares full `model (label)` strings (`n.label == m.label`), never consults archives, and keeps uncited `QUESTION`s even after the author's `SIGN-OFF`. | Races with `post.py` on `os.replace()`. Pins **94 zombie items** (152.9 KB, 38.9% of the 384 KB / ~98k-token live board; 75 >7 days old) and produces **9 ghost-open labels** in `agent_board_signoff.py` whose `SIGN-OFF`s were already archived (`aster-multiseat` model-variant mismatch, `builder-98` uncited `QUESTION`s, `audit` `M-0011`). Existing test `tests/test_agent_board_rotate.py:51` requires different models on the same label to still count as answering a `HANDOFF`. |
| S5 | `tools/agent_board_post.py:90,127,260` (and `rotate.py:37,38,48`, `listen.sh:15,21`) hardcode 4-digit `M-\d{4}` and `MAX_NUMBER = 9999`. `post.py:482-497` checks syntax only, never recipient existence or sign-off status. | At `M-2551` after 15 days (~170 IDs/day), posting hits a hard ceiling in ~44 active days. Typos like `orchestration-4` (`M-2522`) and paused/dead labels (`audit-c1` after `M-2545`) pass silently. |
| S6 | `docs/reference/PC2_RUNBOOK.md:30` still instructs PC-2 to raw-append over SSH (`cat >>`), while `agent_board_post.py:633` auto-commits decisions into the local checkout where it runs (`M-2547` committed `ff37d8fa` on PC-1's `main` from PC-2). Also `pc2-orchestrator-3`'s open branch modifies `PC2_RUNBOOK.md`. | PC-2 needs an HTTP API (`mu_coord`) or `--no-commit` path, and `PC2_RUNBOOK.md` edits must wait for Wave 3 (after `pc2-orchestrator-3` merges) to avoid merge conflicts. |
| S7 | `.venv/bin/python` (3.14.4) has `sqlite3` (stdlib), `fastapi` (0.162.0), `uvicorn` (0.54.0), `httpx` (0.28.1), `pydantic` (2.14.2), `pytest` (9.2.0), and **does not have `mcp`**. Baseline `tests/test_agent_board_*.py`: **128 passed**. | Implement the MCP JSON-RPC 2.0 server in pure Python stdlib + Pydantic (~200 LOC, zero new packages in `requirements.txt`), working identically on PC-1 (3.14) and PC-2 (3.12). |
| S8 | `git ls-files AGENT_CONVERSATION.md` reports `AGENT_CONVERSATION.md` is **tracked in Git** even though `.gitignore:66` lists it (`git status` shows `M AGENT_CONVERSATION.md`). | Any `git add -A` can accidentally commit the live board. Untrack via `git rm --cached AGENT_CONVERSATION.md` in a quiet window (Wave 3). |
| S9 | `tools/madden_pilot/seat2_bridge.py:41` uses port `17420`, `tools/madden_pilot/win_agent.py:137` uses `17421+`, `server/api.py` uses `8000`. PC-1's Tailscale IP is `100.82.39.8` (`M-2545`), LAN Postgres `192.168.1.201:5432` (`PC2_RUNBOOK.md:233`). | Port `17430` (`MU_COORD_PORT`) is free and sits cleanly beside the pilot ports. |
| S10 | PC-1's repo root is `/home/jrereyi/Project-Mu` while PC-2's is `/home/jean-rafael/Project-Mu` (`PC2_RUNBOOK.md:445`); PC-1 auditors cannot read PC-2-local files (`M-2549`); and a PC-1 Madden launch kicks PC-2's offline EA client (`PC2_RUNBOOK.md:36-42`). | Artifact paths must be box-prefixed and repo-relative (`pc1:...` / `pc2:...`) with small text reports stored in SQLite; PID checks must never cross boxes; PC-1 launch claims must auto-notify PC-2's lease holder. |

---

## 1. Scope

**In:**
- **Phase 0 (Wave 1, Lane A):** Fix routing in `agent_board_inbox.py`, `agent_board_listen.sh`, and `agent_board_wake.py`; add `flock`, label-level `CLAIM`/`SIGN-OFF` closure, author-signed-off `QUESTION` closure, and `--reap-stale-hours` to `agent_board_rotate.py`; widen `M-\d{4,}` across readers.
- **Phase 1 Core (Wave 1, Lane B):** Build `tools/mu_coord/` SQLite WAL storage (`data/coord/mu_coord.db`), normalized `sessions` / `leases` / `tasks` / `messages` / `deliveries` / `decisions` / `artifacts` / `events` tables, TTL + box-scoped PID + fencing-token lease manager with automatic PC-1 → PC-2 EA-launch warnings, competing-consumer tasks with `branch_name` + `ready_to_merge`, unified atomic decision numbering (D4), role-queue & topic messaging with ACK/DLQ, compact read-only `AGENT_CONVERSATION.md` renderer, and one-shot importer from existing board/decisions files.
- **Phase 1 Server, MCP & Bridge (Wave 2):** FastAPI HTTP daemon (`17430`, loopback + Tailscale IP with `MU_COORD_TOKEN` bearer auth, including `GET /render/board` and `/artifacts`), zero-dep JSON-RPC 2.0 MCP server (stdio + Streamable HTTP `/mcp`), CLI (`python3 -m tools.mu_coord`) with hard no-local-SQLite split-brain guard on PC-2, `tools/coord_daemon.sh`, and `agent_board_post.py` hardening (`M-\d{4,}`, recipient/length warnings, `--no-commit` remote safety) + dual-write bridge into `mu_coord`.
- **Wave 3 Cutover & Docs:** `.mcp.json` (Claude Code / Antigravity / Codex), `.opencode/opencode.json` MCP entry, `AGENTS.md`, `PC2_RUNBOOK.md` (after `pc2-orchestrator-3` merges), and skill updates (`/builder`, `/audit`, `/projectstate`).

**Out (non-goals):**
- No `#debug` React UI tab in `Mu_Network` (per D3 — compact read-only `AGENT_CONVERSATION.md` only).
- No changes to `tools/madden_pilot/` or `db/migrate.py` for hard lease enforcement (Phase 2 follow-on plan, rolled out warn-first after `mu_coord` is proven live).
- No change to `tools/commit_paths.py` or mandatory worktree-only builder cutover (Phase 2 follow-on).
- No `chmod 444 AGENT_CONVERSATION.md` while pre-migration `orchestrator-4` is still running.
- No new third-party Python dependencies (`requirements.txt` unchanged).
- No writes to live Postgres (`madden`, `madden_mu2026`, `madden_2036`) or Madden saves.

---

## 2. Design

### 2.1 Phase 0 Surgical Fixes (Wave 1, U1 + Wave 2, U4)

1. **`tools/agent_board_inbox.py`**
   - Add helper `strip_recipient_note(token: str) -> str` removing trailing `(...)` qualifier before casefolding (`audit-c1 (review)` → `audit-c1`).
   - Signature: `model_inbox(text, model, label=None, *, include_label=True, include_all=False)`.
     - Self-post exclusion checks exact `(label)` suffix as before.
     - Matches when any stripped recipient token is in `RECIPIENTS[model]`, **or** (`include_label` and `label` is set and token == `label.casefold()`), **or** (`include_all` and token == `"all"`).
   - CLI flags: `--include-all` (default `False` so explicit model-only callers keep current behavior), `--no-label-match` (escape hatch if someone wants model-only while excluding own posts).
2. **`tools/agent_board_listen.sh`**
   - Replace the `grep -E` line with an inline `python3` one-shot filter (or small helper in `tools/agent_board_inbox.py` invoked via `python3 -m tools.agent_board_inbox --match-headers <label>`) that splits ` · to: ` on `,`, strips `(...)`, and matches exact `token == label.casefold()` or `token == "all"`, while excluding exact `from: ... (<label>)`.
   - Widen message regex from `^## M-[0-9]{4}` to `^## M-[0-9]{4,}`.
   - Track seen header SHA-256 hashes (instead of only `k > fresh`) across file shrinks so duplicate-numbered messages at a rotation boundary are never dropped.
3. **`tools/agent_board_wake.py`**
   - `addressed_headers(board, label, model="codex", *, include_all=False)`: strip `(...)` from recipient tokens before matching; include `"all"` in `wanted` **only** when `include_all=True`.
   - CLI flag: `--wake-on-all` (default `False`) so headless Codex/Agy sessions stop burning billable turns on routine `to: all` broadcasts.
4. **`tools/agent_board_rotate.py`**
   - Widen `HEADER_RE`, `MSG_START_RE`, `REF_RE`, `RANGE_RE` from `\d{4}` to `\d{4,}`.
   - Acquire `fcntl.flock` on `<board>.lock` (same lock path as `agent_board_post.py:301`) across the read → archive → `os.replace` critical section (`--lock-timeout 10`).
   - Add `bare_label(sender: str) -> str` extracting `(<label>)` from `model (label)`.
     - `CLAIM` closure: closed by a later `RELEASE` citing `m.num` or a later `SIGN-OFF` from the same `bare_label` (fixes model-variant switches like `aster-multiseat` `high` → `medium` and `audit`), while keeping `HANDOFF`/`QUESTION` cross-session reply checks on full `m.label` so `test_same_label_on_another_model_is_another_session` still passes.
     - `QUESTION` closure: also closed when the *same* `bare_label` posts a later `SIGN-OFF` (fixes `builder-98` ghost open).
     - Add `--reap-stale-hours N` (opt-in CLI flag, default `None` for normal runs; e.g. `--reap-stale-hours 24` for cleanup sweeps): releases any `CLAIM`, `HANDOFF`, or `QUESTION` older than `N` hours whose `bare_label` has posted nothing in the last `N` hours (with unreadable timestamps still protected unless `--reap-unreadable` is also passed), excluding anything explicitly named in `--keep`.
5. **`tools/agent_board_post.py` (Wave 2, U4)**
   - Widen `MESSAGE_RE` and `REFERENCE_RE` from `\d{4}` to `\d{4,}` and raise `MAX_NUMBER = 999_999` (4-digit zero-padding kept up to `M-9999`, 5+ digits cleanly formatted as `M-10000`).
   - Warn to `stderr` (never fail, exit 0) when:
     - body exceeds `2048` bytes (`warning: body is N bytes; keep board posts short and link a doc`);
     - a `--to` recipient (other than `all`, `jr`, or a known model alias) has never posted on the board or has a `SIGN-OFF` as its newest message (`warning: recipient '<x>' is unknown or already signed off`).
   - Add `--bridge` / auto-bridge via `MU_COORD_URL` or `MU_COORD_DB` (see §2.5).

---

### 2.2 Phase 1 Data Model — SQLite WAL (`tools/mu_coord/schema.py`)

Database path: `MU_COORD_DB` env var, defaulting to `<main_checkout>/data/coord/mu_coord.db` (resolved from `git worktree list --porcelain` so worktree agents always hit the single main DB; `data/*` is already git-ignored in `.gitignore:13`).

Connection pragmas set on every open:
- `PRAGMA journal_mode = WAL;`
- `PRAGMA synchronous = NORMAL;`
- `PRAGMA busy_timeout = 10000;`
- `PRAGMA foreign_keys = ON;`

All timestamps are strict ISO-8601 UTC strings (`YYYY-MM-DDTHH:MM:SSZ`).

```sql
CREATE TABLE sessions (
    label             TEXT PRIMARY KEY,          -- kebab-case work label (e.g. builder-109, audit-cp)
    model             TEXT NOT NULL,             -- exact model id (e.g. deepseek-v4.1-flash)
    agent_class       TEXT NOT NULL,             -- deepseek | opus | codex | argon | hydrogen | argon2 | hydrogen2 | muse | unknown
    role              TEXT NOT NULL,             -- builder | auditor | orchestrator | pc_driver | researcher | human
    box               TEXT NOT NULL,             -- pc1 | pc2
    status            TEXT NOT NULL,             -- active | paused | signed_off
    pid               INTEGER,                   -- local OS PID (optional)
    harness           TEXT,                      -- claude | opencode | codex | agy | agy2 | human
    conversation_id   TEXT,                      -- harness thread/session id (optional)
    started_at        TEXT NOT NULL,
    last_heartbeat_at TEXT NOT NULL,
    signed_off_at     TEXT,
    signoff_summary   TEXT
);

CREATE TABLE leases (
    resource_key      TEXT PRIMARY KEY,          -- e.g. 'pc:pc1', 'pc:pc2', 'db:madden_mu2026', 'file:tools/madden_pilot/navigate.py'
    holder_label      TEXT NOT NULL REFERENCES sessions(label),
    owner_pid         INTEGER,                   -- optional detached job PID (meaningful ONLY on `box`)
    box               TEXT NOT NULL,             -- pc1 | pc2
    lease_kind        TEXT NOT NULL DEFAULT 'general', -- general | file | db | madden_launch | harness
    fencing_token     INTEGER NOT NULL,          -- strictly monotonic global counter from counters('fencing_token')
    purpose           TEXT NOT NULL,
    acquired_at       TEXT NOT NULL,
    heartbeat_at      TEXT NOT NULL,
    expires_at        TEXT NOT NULL              -- UTC; expired leases are auto-reclaimed on next read/claim
);

CREATE TABLE tasks (
    task_id           TEXT PRIMARY KEY,          -- e.g. T-0001 (monotonic)
    trace_id          TEXT NOT NULL,             -- correlation id across fix/recheck rounds (e.g. TR-freshness-gate)
    kind              TEXT NOT NULL,             -- fix | audit | pc_run | plan_unit | decision_followup
    title             TEXT NOT NULL,
    state             TEXT NOT NULL,             -- open | claimed | in_review | ready_to_merge | partial | closed | blocked_jr | canceled
    assigned_role     TEXT NOT NULL,             -- builder | auditor | orchestrator | pc1 | pc2 | jr
    owner_label       TEXT REFERENCES sessions(label),
    files_json        TEXT NOT NULL DEFAULT '[]',-- JSON array of claimed/affected paths
    branch_name       TEXT,                      -- optional git branch (e.g. pc2-orchestrator-3 for cross-box merge handoff)
    commit_sha        TEXT,
    report_path       TEXT,                      -- box-prefixed repo-relative path or 'art:ART-NNNN'
    blocked_by_json   TEXT NOT NULL DEFAULT '[]',-- JSON array of task_ids
    summary           TEXT NOT NULL DEFAULT '',
    created_by        TEXT NOT NULL,
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL
);

CREATE TABLE messages (
    id                INTEGER PRIMARY KEY AUTOINCREMENT, -- M-0001 .. M-999999+ (seeded past max legacy M- number on import)
    trace_id          TEXT,                      -- optional correlation id
    reply_to          INTEGER REFERENCES messages(id),
    sender_label      TEXT NOT NULL,
    sender_model      TEXT NOT NULL,
    principal         TEXT NOT NULL DEFAULT 'agent', -- 'human' | 'agent'
    kind              TEXT NOT NULL,             -- NOTICE | CLAIM | RELEASE | QUESTION | ANSWER | HANDOFF | SIGN-OFF
    topic             TEXT NOT NULL DEFAULT 'general', -- general | audit | builds | pc1 | pc2 | decisions | infra
    to_labels_json    TEXT NOT NULL DEFAULT '[]',-- JSON array of exact session labels
    to_roles_json     TEXT NOT NULL DEFAULT '[]',-- JSON array of roles (auditor, builder, orchestrator, pc1, pc2, jr, all)
    summary           TEXT NOT NULL,             -- concise summary (soft limit 1500 chars)
    artifact_path     TEXT,                      -- box-prefixed repo-relative path (pc1:data/..., pc2:data/...) or 'art:ART-NNNN'
    created_at        TEXT NOT NULL
);

CREATE TABLE deliveries (
    message_id        INTEGER NOT NULL REFERENCES messages(id),
    recipient_label   TEXT NOT NULL,             -- resolved session label (or 'dlq:<raw_target>')
    status            TEXT NOT NULL,             -- pending | acked | dlq
    reason            TEXT,                      -- populated for dlq (e.g. 'recipient_signed_off', 'unknown_label')
    delivered_at      TEXT,
    acked_at          TEXT,
    PRIMARY KEY (message_id, recipient_label)
);

CREATE TABLE decisions (
    id                INTEGER PRIMARY KEY,       -- unified monotonic sequence via counters('next_decision_id'), skipping pre-existing IDs (next free <100 e.g. D47..D99, skips D100/D101 -> D102...)
    title             TEXT NOT NULL,
    status            TEXT NOT NULL,             -- open | decided | superseded
    principal         TEXT NOT NULL,             -- 'human' (JR) | 'agent_proposal'
    proposed_by       TEXT NOT NULL,
    decided_by        TEXT,                      -- 'jr' when decided
    body              TEXT NOT NULL,
    evidence_json     TEXT NOT NULL DEFAULT '[]',
    created_at        TEXT NOT NULL,
    decided_at        TEXT
);

CREATE TABLE artifacts (
    artifact_id       TEXT PRIMARY KEY,          -- e.g. ART-0001 (monotonic)
    box               TEXT NOT NULL,             -- pc1 | pc2
    rel_path          TEXT,                      -- optional repo-relative path (absolute paths refused)
    content_type      TEXT NOT NULL DEFAULT 'text/markdown',
    content_text      TEXT NOT NULL,             -- UTF-8 text report/receipt, capped at 131072 bytes (128 KiB)
    sha256            TEXT NOT NULL,
    created_by        TEXT NOT NULL,
    created_at        TEXT NOT NULL
);

CREATE TABLE events (
    seq               INTEGER PRIMARY KEY AUTOINCREMENT, -- immutable append-only audit stream (CQRS source)
    event_type        TEXT NOT NULL,             -- session.start | lease.claim | lease.expire | task.transition | msg.post | decision.record | ...
    actor_label       TEXT NOT NULL,
    principal         TEXT NOT NULL DEFAULT 'agent',
    entity_type       TEXT NOT NULL,
    entity_id         TEXT NOT NULL,
    payload_json      TEXT NOT NULL,
    created_at        TEXT NOT NULL
);

CREATE TABLE counters (
    name              TEXT PRIMARY KEY,
    value             INTEGER NOT NULL
);
```

### 2.3 Service Contract (`tools/mu_coord/store.py`)

Pure Python class `CoordStore(db_path: Path)` using `BEGIN IMMEDIATE` transactions for every write:

- **Sessions:**
  - `register_session(label, model, agent_class, role, box, pid=None, harness=None, conversation_id=None) -> dict` (refuses reusing a label whose `status == 'signed_off'` unless `allow_reopen=True`, preventing post-signoff label collisions).
  - `heartbeat(label, *, status=None) -> dict` (updates `last_heartbeat_at`; optionally switches `active` ↔ `paused` when quota hits).
  - `sign_off(label, *, landed=None, open_items=None, summary="") -> dict` — atomically sets `status='signed_off'`, releases all non-detached leases held by `label` (detached leases with `owner_pid != session.pid` can be marked `transfer_requested` instead of silently dropped!), closes open `QUESTION`s by `label`, posts one `SIGN-OFF` message, and appends `events`.
- **Leases:**
  - `claim_lease(resource_key, holder_label, box, purpose, *, ttl_seconds=1800, owner_pid=None, lease_kind="general") -> dict` — first purges any expired lease on `resource_key` (emitting `lease.expire` event), then inserts atomically with `fencing_token = next_counter('fencing_token')`. If held by another live session, raises `LeaseConflictError` naming holder, purpose, PID, and `expires_at`. Idempotent renew if already held by the same `holder_label`. **EA-account cross-box hook (D5):** when `resource_key == "pc:pc1"` and `lease_kind == "madden_launch"` while `pc:pc2` has an active unexpired lease, automatically posts a `pc1.launch_warning` `NOTICE` (topic `pc2`) delivered directly to `pc:pc2`'s `holder_label` so PC-2 knows why its EA client/screen changed.
  - `renew_lease(resource_key, holder_label, fencing_token, *, ttl_seconds=1800) -> dict`
  - `release_lease(resource_key, actor_label, *, caller_box=None, force=False, reason="") -> dict` — owner may always release; orchestrator/human may release expired leases or detached-PID leases (`force=True` logs explicit audit event). **Box-scoped PID rule (D5):** `owner_pid` OS liveness (`os.kill(pid, 0)`) is checked **only** when `caller_box == lease.box`; across boxes, liveness comes strictly from `expires_at` TTL + heartbeat renewal so PC-1 never probes a PC-2 PID on PC-1's kernel.
  - `verify_lease(resource_key, holder_label, fencing_token) -> bool` (ready for Phase 2 pilot interlocks).
- **Tasks:**
  - `create_task(kind, title, assigned_role, created_by, *, trace_id=None, files=None, branch_name=None, report_path=None, blocked_by=None, summary="") -> dict`
  - `claim_task(task_id, owner_label) -> dict` — atomic compare-and-set (`state IN ('open', 'partial')` and all `blocked_by` tasks are `'closed'`). Enables **competing consumers**: any live auditor claims the next `in_review` task; if `audit-c1` pauses, `audit-cp` claims it cleanly.
  - `transition_task(task_id, actor_label, new_state, *, branch_name=None, commit_sha=None, report_path=None, summary=None) -> dict` — enforces legal transitions (`builder` cannot set `closed` or `ready_to_merge` on an `audit` verdict — only `auditor` or `human` can; `ready_to_merge` captures PC-2 audited branches awaiting PC-1 orchestrator merge to `main`).
- **Messages & Routing:**
  - `post_message(sender_label, sender_model, kind, summary, *, topic="general", to_labels=None, to_roles=None, reply_to=None, trace_id=None, artifact_path=None, principal="agent") -> dict`
    - Validates `artifact_path` if given: must be box-prefixed repo-relative (`pc1:...`, `pc2:...`) or `art:ART-NNNN` (refuses absolute `/home/...` paths so cross-PC references stay portable).
    - Resolves `to_labels` against `sessions`: `active` → `deliveries(status='pending')`; `paused`/`signed_off`/unknown → `deliveries(status='dlq', reason=...)` AND returns `warnings` in the response (zero silent drops!).
    - Resolves `to_roles` (`auditor`, `builder`, `orchestrator`, `pc1`, `pc2`, etc.) to all currently `active` sessions with that role (excluding sender).
  - `get_inbox(label, *, include_acked=False, topics=None, limit=50) -> list[dict]` — returns unread messages targeted to `label` or `label`'s role/subscribed topics, plus any DLQ notices for messages `label` sent.
  - `ack_messages(label, message_ids: list[int]) -> int`
- **Artifacts (cross-box text briefs/receipts, D5):**
  - `put_artifact(box, content_text, created_by, *, rel_path=None, content_type="text/markdown") -> dict` — refuses `len(content_text.encode('utf-8')) > 131_072` (128 KiB) and refuses absolute paths or `..` traversal in `rel_path`; returns `artifact_id` (`ART-0001`), `sha256`, and `ref: "art:ART-0001"`.
  - `get_artifact(artifact_id) -> dict` — lets PC-1 auditors read PC-2 run receipts/briefs (and vice versa) immediately without `scp`.
- **Decisions (unified monotonic sequence, D4):**
  - `next_decision_id()` reads `counters('next_decision_id')` (seeded by importer to `max(id < 100) + 1`, currently `47` after `D46`), skips any ID already present in `decisions` (so existing `D100`/`D101` are preserved and jumped over automatically when the counter reaches 100), and stores `candidate + 1` inside the same `BEGIN IMMEDIATE` transaction.
  - `propose_decision(title, body, proposed_by, *, evidence=None) -> dict` (`principal='agent_proposal'`, `status='open'`).
  - `record_decision(title, body, *, decided_by="jr", principal="human", decision_id=None, evidence=None) -> dict` — only `principal='human'` (authenticated via JR CLI / `MU_COORD_JR_TOKEN` or explicit `--human`) may flip status to `decided`.
- **Snapshot:**
  - `status_snapshot() -> dict` — single query returning active/paused sessions, live leases with seconds remaining, open/in-review/partial tasks, open JR decisions, recent DLQ warnings, and latest 25 messages (feeds both `render.py` and `/projectstate`).

### 2.4 Compact Read-Only `AGENT_CONVERSATION.md` Projection (`tools/mu_coord/render.py`)

Per D3, `render_board(store, *, recent_messages=25) -> str` writes atomically (`tmp` + `os.replace`) a compact, scannable Markdown view capped at **~150–250 lines (~4–6k tokens)** instead of 2,242 lines (~98k tokens):
1. **Header banner:** explicitly marks the file as auto-rendered from `mu_coord` (do not hand-edit; use MCP tools or `python3 -m tools.mu_coord` / `tools.agent_board_post`).
2. **Active Sessions table:** `label | role | model | box | status | heartbeat age`.
3. **Live Leases table:** `resource | holder | PID | expires in | purpose` (empty rows pruned automatically on TTL expiry).
4. **Open Work & Audit Queue table:** `task_id | state | role/owner | sha/report | blocked_by | title`.
5. **Open JR Decisions / Blockers:** bullet list of `status='open'` decisions + `blocked_jr` tasks.
6. **Recent Activity (last 25 messages):** one compact block per message (`## M-NNNN · UTC · from: model (label) · to: ... · #topic`, `**Kind:** ...`, concise summary + `Artifact:` path).

`render_decisions_md(store) -> str` similarly exports the canonical `docs/reference/OPEN_DECISIONS.md` sections cleanly on demand.

### 2.5 HTTP API, Zero-Dep MCP Server, CLI & Dual-Write Bridge

1. **FastAPI HTTP Server (`tools/mu_coord/server.py`, Wave 2 U3):**
   - Binds `127.0.0.1:17430` plus optional `MU_COORD_BIND_HOST` (e.g., PC-1 Tailscale IP `100.82.39.8`) via `uvicorn` (or dual-listener / `0.0.0.0` restricted by middleware to `127.0.0.1`, `::1`, and `100.64.0.0/10` CGNAT Tailscale range!). Restricting middleware to loopback + `100.64.0.0/10` (Tailscale) + requiring `Authorization: Bearer <MU_COORD_TOKEN>` on every non-loopback request is both simple and safe.
   - Endpoints:
     - `GET /health` (unauthenticated loopback; auth on Tailscale; returns DB path, WAL mode, counts, uptime)
     - `GET /status` (`status_snapshot()`)
     - `GET /render/board` & `GET /render/decisions` (compact read-only Markdown projections over HTTP so PC-2 and JR never need SSH to view the board)
     - `POST /sessions/register`, `POST /sessions/{label}/heartbeat`, `POST /sessions/{label}/signoff`
     - `POST /leases/claim`, `POST /leases/renew`, `POST /leases/release`, `GET /leases/verify`
     - `GET /tasks`, `POST /tasks`, `POST /tasks/{task_id}/claim`, `POST /tasks/{task_id}/transition`
     - `POST /messages`, `GET /inbox/{label}`, `POST /inbox/{label}/ack`
     - `POST /artifacts`, `GET /artifacts/{artifact_id}` (cross-box ≤128 KiB UTF-8 text reports/receipts)
     - `GET /decisions`, `POST /decisions/propose`, `POST /decisions/decide`
     - `POST /mcp` (Streamable HTTP JSON-RPC 2.0 MCP endpoint for remote/HTTP MCP clients)
     - `GET /events/stream` (SSE push stream for live subscribers / future wake broker)
2. **Zero-Dependency MCP Server (`tools/mu_coord/mcp.py`, Wave 2 U3):**
   - Speaks standard MCP JSON-RPC 2.0 (`protocolVersion: "2025-03-26"` / `"2024-11-05"` negotiated) over **stdio** (`python3 -m tools.mu_coord mcp-stdio`) and **HTTP** (`POST /mcp`).
   - Uses `CoordClient` (`tools/mu_coord/client.py`): calls `MU_COORD_URL` over HTTP when set (PC-2 or daemon mode). **Anti-split-brain rule (D5):** local SQLite fallback is permitted **only on PC-1** (when neither `MU_BOX=pc2` nor `MU_PILOT_MACHINE=pc2` nor `MU_COORD_LOCAL_FALLBACK=0` is set). On PC-2, if `MU_COORD_URL` is unset or PC-1 is unreachable, `CoordClient` **refuses to open or create a local SQLite file** and fails loudly with one plain error line.
   - `tools/coord_daemon.sh` runs `uvicorn` with an automatic restart loop inside a dedicated tmux window (`coord`) or systemd user unit on PC-1 so WSL/daemon restarts recover cleanly.
   - **MCP Tools (13):** `coord_register`, `coord_heartbeat`, `coord_signoff`, `coord_claim_lease`, `coord_renew_lease`, `coord_release_lease`, `coord_post`, `coord_inbox`, `coord_ack`, `coord_task_create`, `coord_task_update`, `coord_put_artifact`, `coord_get_artifact`.
   - **MCP Resources (5):** `coord://status`, `coord://board`, `coord://leases`, `coord://tasks/open`, `coord://decisions/open`.
3. **Dual-Write Bridge (`tools/agent_board_post.py`, Wave 2 U4):**
   - Controlled by `MU_COORD_BRIDGE=auto|on|off` (default `auto`: active whenever `MU_COORD_URL` is set or `data/coord/mu_coord.db` exists on PC-1; off in isolated temp-board tests unless opted in).
   - When active: `agent_board_post.py` records the message in `mu_coord` (assigning the unified monotonic `M-` number from SQLite!), mirrors the formatted Markdown message onto `AGENT_CONVERSATION.md` inside `<board>.lock` so legacy `agent_board_listen.sh` / `agent_board_wake.py` sessions still receive it immediately, and prints any DLQ/recipient warnings to `stderr`. When `--append-decisions` runs with bridge active, it allocates from `mu_coord`'s unified sequence (D4) instead of D42 blocks, and PC-2 callers default to HTTP allocation without committing on PC-1's checkout.
   - When all legacy sessions have cycled out, setting `MU_COORD_PROJECTION_MODE=render` switches `AGENT_CONVERSATION.md` from append-mirror to the compact read-only projection (`render.py`).

---

## 3. Risks and unknowns

| # | Risk or unknown | How we find out | If it goes wrong |
|---|---|---|---|
| R1 | **WSL ↔ Tailscale reachability from PC-2 on port `17430`:** PC-2 already reaches PC-1's WSL SSH (`100.82.39.8:22`) and Postgres (`192.168.1.201:5432`), but WSL mirrored-networking vs Windows firewall could block `17430`. | Run the 2-minute spike below before Wave 2 deploys `coord_daemon.sh`. | Either open one Tailscale-scoped inbound rule on PC-1 for TCP `17430`, or tunnel `ssh -L 17430:127.0.0.1:17430 pc1` from PC-2 — `MU_COORD_URL` works identically either way. |
| R2 | **Harness MCP discovery differences** across Claude Code (`.mcp.json`), OpenCode (`.opencode/opencode.json` `"mcp"` block), Codex, and Antigravity. | Verify each harness's project MCP schema before Wave 3 U5 writes config files; test `python3 -m tools.mu_coord mcp-stdio` with a real JSON-RPC handshake test. | Any harness whose MCP config differs still has full feature parity via `python3 -m tools.mu_coord <subcommand>` CLI. |
| R3 | **Dual-write ID drift during transition** if an old session (`orchestrator-4`) hand-appends `M-NNNN` directly to `AGENT_CONVERSATION.md` bypassing `agent_board_post.py`. | `agent_board_post.py` bridge syncs SQLite's `messages` `sqlite_sequence` floor to `max(board_max, sqlite_max)` under `<board>.lock` before allocating. | Even a rogue raw-append cannot cause SQLite to reissue an already-written `M-` number; once `orchestrator-4` retires, no raw-appenders remain. |
| R4 | **`PC2_RUNBOOK.md` merge conflict** with `pc2-orchestrator-3`'s open 6-commit branch. | Wave 3 (U5) is explicitly gated until `pc2-orchestrator-3`'s branch merges to `main`. | Zero conflict; Wave 1 and Wave 2 don't touch `PC2_RUNBOOK.md` at all. |
| R5 | **Existing test regressions in Phase 0** (`test_agent_board_wake.py:68-95` asserts `"all"` wakes by default). | U1 updates those explicit assertions alongside new tests proving opt-in `--wake-on-all` and parenthetical-qualifier matching. | Caught immediately by U1's `pytest` verification. |

**Spike first:** **Before Wave 2 starts `coord_daemon.sh` live** (does **not** block Wave 1!), run a 2-minute check: bind a throwaway Python HTTP listener on PC-1 `100.82.39.8:17430` (or `0.0.0.0:17430`) and `curl http://100.82.39.8:17430/health` from PC-2. Answers R1 (whether a Windows firewall rule or SSH tunnel is needed for PC-2).

---

## 4. Tests (synthetic, no live DB)

All tests use `tmp_path` SQLite files / temporary Markdown boards and FastAPI `TestClient`; nothing writes to live `AGENT_CONVERSATION.md`, `data/coord/mu_coord.db`, or Postgres.

- `tests/test_agent_board_inbox.py` (U1) → `--label` matches direct `to: <label>` messages while still excluding self-posts; strips `label (note)` qualifiers; `--include-all` opt-in; 5-digit `M-10000` parsing.
- `tests/test_agent_board_listen.py` (U1, new) → exact token match prevents `builder` matching `builder-100`, `audit` matching `audit-cp`, and `all` matching `install`/`fallback`; handles `M-10000`; does not drop same-number collided messages across a rotation shrink.
- `tests/test_agent_board_wake.py` (U1) → `to: all` does *not* wake by default; `--wake-on-all` restores it; `audit-c1 (review)` matches `audit-c1`; 5-digit `M-10000` headers wake cleanly.
- `tests/test_agent_board_rotate.py` (U1) → acquires `<board>.lock` (concurrent `post` + `rotate` stress test loses 0 messages); model-variant change on same `(label)` (`high` → `medium`) closes earlier `CLAIM`; author's `SIGN-OFF` closes own uncited `QUESTION`; `--reap-stale-hours 24` purges >24h silent claims while preserving `--keep` and <24h claims (e.g. active PC-1 claim); 5-digit `M-10000` rotation.
- `tests/test_mu_coord_store.py` (U2, new) → WAL mode enabled; 16-process concurrent `post_message` stress test produces 16 distinct monotonic IDs with zero `SQLITE_BUSY` failures; `claim_lease` mutual exclusion + TTL auto-reclamation + monotonic `fencing_token` + `verify_lease` rejects stale tokens + box-scoped PID rule (never checks PC-2 PID on PC-1) + claiming `pc:pc1` with `lease_kind="madden_launch"` while `pc:pc2` is active auto-delivers `pc1.launch_warning` to `pc:pc2`'s holder; detached-PID lease survives owner sign-off until PID/force release; `tasks` competing-consumer `claim_task` (only 1 of N concurrent callers wins) + `blocked_by` gate + `branch_name`/`ready_to_merge` PC-2 handoff + builder refused from setting `closed`/`ready_to_merge` verdict; `artifacts` put/get with 128 KiB cap and absolute-path refusal; `deliveries` DLQ on unknown/signed-off recipient; `decisions` unified sequence (importing `D1..D45, D100, D101` allocates `D46..D99` then skips `100`/`101` to `D102`) + human vs `agent_proposal` authority guard; `migrate_board.py` imports existing board + `OPEN_DECISIONS.md` idempotently.
- `tests/test_mu_coord_render.py` (U2, new) → `render_board` emits valid compact Markdown under 250 lines with sessions, live leases, open tasks, open decisions, and last-25 messages; expired leases omitted; atomic rename write.
- `tests/test_mu_coord_server.py` (U3, new) → FastAPI `TestClient` end-to-end over every endpoint including `GET /render/board`, `GET /render/decisions`, and `POST/GET /artifacts`; non-loopback client without valid `MU_COORD_TOKEN` gets `401`, non-Tailscale remote IP gets `403`, valid bearer token on Tailscale IP succeeds; SSE `/events/stream` emits posted events.
- `tests/test_mu_coord_mcp.py` (U3, new) → JSON-RPC 2.0 `initialize`, `tools/list`, `tools/call` (all 13 tools), `resources/list`, `resources/read` (all 5 resources, including `coord://board`) over both stdio subprocess and HTTP `/mcp`; invalid arguments return JSON-RPC `-32602` without crashing.
- `tests/test_mu_coord_client.py` (U3, new) → CLI `python3 -m tools.mu_coord` works against live HTTP server and direct local SQLite fallback on PC-1; **on `MU_BOX=pc2` or `MU_PILOT_MACHINE=pc2` with `MU_COORD_URL` unset or unreachable, refuses local SQLite fallback and creates no DB file** (anti-split-brain test).
- `tests/test_agent_board_post.py` (U4) → 5-digit `M-10000` allocation; stderr warnings on unknown/signed-off recipient and >2 KB body (exit 0); dual-write bridge writes to SQLite + Markdown atomically and respects `max(board_max, sqlite_max)` even after a rogue raw-append.

Run with:
```bash
.venv/bin/python -m pytest -p no:cacheprovider -m "not integration" \
  tests/test_agent_board_inbox.py tests/test_agent_board_listen.py \
  tests/test_agent_board_wake.py tests/test_agent_board_rotate.py \
  tests/test_agent_board_post.py tests/test_mu_coord_*.py
```

---

## 5. Work breakdown

Shared files (orchestrator only, never owned by a unit): `PROJECT_SPEC.md`, this plan, `CLAUDE.md`.

### U1: Phase 0 — Live Board Readers, Listener, Wake & Rotation Fixes
- **Owns:** `tools/agent_board_inbox.py`, `tools/agent_board_listen.sh`, `tools/agent_board_wake.py`, `tools/agent_board_rotate.py`, `tests/test_agent_board_inbox.py`, `tests/test_agent_board_listen.py` (new), `tests/test_agent_board_wake.py`, `tests/test_agent_board_rotate.py`
- **Reads:** `tools/agent_board_post.py` (for lock path and `RECIPIENT_RE`), `docs/reference/AGENTS.md`
- **Depends on:** none
- **Done when:** All 3 routing bugs are fixed (`inbox.py` matches `--label` + strips `(note)`; `listen.sh` exact-matches tokens + dedups across shrink; `wake.py` strips `(note)` and defaults `include_all=False`), `rotate.py` acquires `<board>.lock`, closes claims/questions by bare `(label)`, supports `--reap-stale-hours`, and all four tools accept `M-\d{4,}`. Existing + new tests pass; a dry-run of `python3 -m tools.agent_board_rotate --reap-stale-hours 24` on the live board shows the 94 ancient zombies cleared while preserving recent `<24h` claims (`M-2540`).
- **Verify:** `.venv/bin/python -m pytest -p no:cacheprovider -q tests/test_agent_board_inbox.py tests/test_agent_board_listen.py tests/test_agent_board_wake.py tests/test_agent_board_rotate.py` → all pass.

### U2: Phase 1 Core — SQLite WAL Store, Lease/Task/Queue Engine, Importer & Markdown Projection
- **Owns:** `tools/mu_coord/__init__.py` (new), `tools/mu_coord/schema.py` (new), `tools/mu_coord/store.py` (new), `tools/mu_coord/render.py` (new), `tools/mu_coord/migrate_board.py` (new), `tests/test_mu_coord_store.py` (new), `tests/test_mu_coord_render.py` (new)
- **Reads:** `tools/agent_board_rotate.py`, `tools/agent_board_post.py`, `docs/reference/OPEN_DECISIONS.md`
- **Depends on:** none
- **Done when:** `CoordStore` implements the full §2.2–§2.3 SQLite WAL schema and service methods with atomic transactions, TTL/fencing-token/box-scoped-PID leases, automatic `pc:pc1` `madden_launch` → `pc:pc2` launch warning, competing-consumer tasks (`branch_name` + `ready_to_merge`), cross-box ≤128 KiB `artifacts`, DLQ delivery tracking, and unified decision numbering (D4) with human-vs-agent separation; `render.py` produces the compact read-only `AGENT_CONVERSATION.md` projection; `migrate_board.py` imports a test board + decisions file idempotently without modifying source files.
- **Verify:** `.venv/bin/python -m pytest -p no:cacheprovider -q tests/test_mu_coord_store.py tests/test_mu_coord_render.py` → all pass (including 16-process concurrency test).

### U3: Phase 1 Interfaces — FastAPI Tailscale HTTP Server, Zero-Dep MCP Server & CLI
- **Owns:** `tools/mu_coord/server.py` (new), `tools/mu_coord/mcp.py` (new), `tools/mu_coord/client.py` (new), `tools/mu_coord/__main__.py` (new), `tools/coord_daemon.sh` (new), `.env.example`, `tests/test_mu_coord_server.py` (new), `tests/test_mu_coord_mcp.py` (new), `tests/test_mu_coord_client.py` (new)
- **Reads:** `tools/mu_coord/store.py`, `tools/mu_coord/render.py`, `tools/madden_pilot/seat2_bridge.py` (port/daemon style)
- **Depends on:** U2
- **Done when:** FastAPI server serves all §2.5 endpoints (including `GET /render/board`, `POST/GET /artifacts`, `/mcp`, `/events/stream`) on port `17430` with loopback/Tailscale CGNAT guard and `MU_COORD_TOKEN` bearer auth; zero-dep MCP server passes stdio and HTTP JSON-RPC 2.0 tests for all 13 tools and 5 resources; `CoordClient` enforces PC-2 anti-split-brain refusal (never creates a local SQLite DB on `MU_BOX=pc2`/`MU_PILOT_MACHINE=pc2`); `tools/coord_daemon.sh` supports auto-restart on PC-1; `.env.example` documents `MU_COORD_URL`, `MU_COORD_PORT`, `MU_COORD_BIND_HOST`, `MU_COORD_TOKEN`.
- **Verify:** `.venv/bin/python -m pytest -p no:cacheprovider -q tests/test_mu_coord_server.py tests/test_mu_coord_mcp.py tests/test_mu_coord_client.py` → all pass; `.venv/bin/python -m tools.mu_coord --help` exits 0.

### U4: Phase 0+1 Bridge — `agent_board_post.py` Hardening & Dual-Write Bridge
- **Owns:** `tools/agent_board_post.py`, `tests/test_agent_board_post.py`
- **Reads:** `tools/agent_board_rotate.py`, `tools/mu_coord/store.py`, `tools/mu_coord/client.py`, `tools/mu_coord/render.py`
- **Depends on:** U1, U2
- **Done when:** `agent_board_post.py` supports `M-\d{4,}` up to `999_999`, prints non-fatal `stderr` warnings for unknown/signed-off recipients and >2 KB bodies, supports `MU_COORD_BRIDGE=auto|on|off` dual-writing to `mu_coord` + `AGENT_CONVERSATION.md` while keeping numbers strictly above `max(board, sqlite)` even after raw-appends, and preserves 100% backward compatibility with all existing CLI flags and tests.
- **Verify:** `.venv/bin/python -m pytest -p no:cacheprovider -q tests/test_agent_board_post.py` → all pass.

### U5: Cutover Wiring — Harness MCP Configs, Skills & Docs (After `pc2-orchestrator-3` Merges)
- **Owns:** `.mcp.json` (new), `.opencode/opencode.json`, `docs/reference/AGENTS.md`, `docs/reference/PC2_RUNBOOK.md`, `.claude/skills/builder/SKILL.md`, `.claude/skills/audit/SKILL.md`, `.claude/skills/projectstate/SKILL.md`
- **Reads:** `tools/mu_coord/__main__.py`, `tools/mu_coord/mcp.py`, `tools/coord_daemon.sh`, `tools/agent_board_post.py`
- **Depends on:** U1, U3, U4 (and `pc2-orchestrator-3` branch merged into `main` so `PC2_RUNBOOK.md` has no conflicts)
- **Done when:** `.mcp.json` and `.opencode/opencode.json` wire the `mu-coord` MCP server (`python3 -m tools.mu_coord mcp-stdio`); `AGENTS.md`, `PC2_RUNBOOK.md`, and `/builder`/`/audit`/`/projectstate` document the MCP tools, CLI fallback, Tailscale HTTP posting for PC-2 (replacing raw SSH `cat >>`), and the compact read-only `AGENT_CONVERSATION.md` projection. All JSON configs parse cleanly.
- **Verify:** `.venv/bin/python -c "import json; json.load(open('.mcp.json')); json.load(open('.opencode/opencode.json'))"` exits 0; full offline board + coord suite passes.

---

## 6. Waves

| Wave | Units | Needs merged first | Why together |
|---|---|---|---|
| **1** | **U1, U2** | — | 100% file-disjoint: U1 delivers immediate Phase 0 live-board fixes while U2 builds Phase 1's SQLite WAL core in parallel. |
| **2** | **U3, U4** | U1, U2 | U3 builds HTTP/MCP/CLI over U2's store while U4 hardens `agent_board_post.py` and wires the dual-write bridge; zero overlapping files. |
| **3** | **U5** | U1, U3, U4 (+ `pc2-orchestrator-3` merge) | Wires MCP configs, skills, and `PC2_RUNBOOK.md` cleanly once all tools exist and PC-2's open branch has merged. |

**File ownership check:**

| File | Unit |
|---|---|
| `.claude/skills/audit/SKILL.md` | U5 |
| `.claude/skills/builder/SKILL.md` | U5 |
| `.claude/skills/projectstate/SKILL.md` | U5 |
| `.env.example` | U3 |
| `.mcp.json` | U5 |
| `.opencode/opencode.json` | U5 |
| `docs/reference/AGENTS.md` | U5 |
| `docs/reference/PC2_RUNBOOK.md` | U5 |
| `tests/test_agent_board_inbox.py` | U1 |
| `tests/test_agent_board_listen.py` | U1 |
| `tests/test_agent_board_post.py` | U4 |
| `tests/test_agent_board_rotate.py` | U1 |
| `tests/test_agent_board_wake.py` | U1 |
| `tests/test_mu_coord_client.py` | U3 |
| `tests/test_mu_coord_mcp.py` | U3 |
| `tests/test_mu_coord_render.py` | U2 |
| `tests/test_mu_coord_server.py` | U3 |
| `tests/test_mu_coord_store.py` | U2 |
| `tools/agent_board_inbox.py` | U1 |
| `tools/agent_board_listen.sh` | U1 |
| `tools/agent_board_post.py` | U4 |
| `tools/agent_board_rotate.py` | U1 |
| `tools/agent_board_wake.py` | U1 |
| `tools/coord_daemon.sh` | U3 |
| `tools/mu_coord/__init__.py` | U2 |
| `tools/mu_coord/__main__.py` | U3 |
| `tools/mu_coord/client.py` | U3 |
| `tools/mu_coord/mcp.py` | U3 |
| `tools/mu_coord/migrate_board.py` | U2 |
| `tools/mu_coord/render.py` | U2 |
| `tools/mu_coord/schema.py` | U2 |
| `tools/mu_coord/server.py` | U3 |
| `tools/mu_coord/store.py` | U2 |

*(33 files, zero duplicates. `PROJECT_SPEC.md`, `CLAUDE.md`, and this plan remain orchestrator-only. Untracked `docs/reference/AGENT_BOARD_ONBOARDING.md` is intentionally left untouched.)*

---

## 7. Spec changes when built

- `PROJECT_SPEC.md` §1.1 (`AGENT_CONVERSATION.md`, `.mcp.json`, `.opencode/opencode.json`, `.env.example`, `tools/agent_board_*`, `tools/coord_daemon.sh`, `tools/mu_coord/`, and `tests/test_agent_board_listen.py` + `tests/test_mu_coord_*.py`): update existing `agent_board_*` rows for Phase 0 fixes and dual-write bridge; add `tools/mu_coord/` package, `tools/coord_daemon.sh`, `.mcp.json`, and `data/coord/mu_coord.db` (git-ignored).
- `CLAUDE.md` §"Talking to other agents" (orchestrator update in Wave 3): document `mu_coord` MCP tools / CLI as the primary coordination channel and `AGENT_CONVERSATION.md` as the compact read-only projection once legacy sessions cycle out.
- `docs/reference/OPEN_DECISIONS.md` (orchestrator note in Wave 3): record D4 superseding D42's two-block split once `mu_coord` allocates unified decision numbers (next free above `max(id < 100)`, currently `D47, D48, ...`, preserving `D100`/`D101`).
- Post-Wave-1 operational action (orchestrator, quiet check): run `python3 -m tools.agent_board_rotate --reap-stale-hours 24 --keep M-2540 --apply` to purge the 94 ancient zombie claims (keeping live PC-1 claim `M-2540`).
- Post-Wave-3 quiet-window action (orchestrator): run `git rm --cached AGENT_CONVERSATION.md` so `.gitignore:66` takes effect and `git status` stops listing it as modified.

---

## 8. Decisions for JR (all approved 2026-11-24)

| # | Question | Resolution (JR, 2026-11-24) |
|---|---|---|
| Q1 | Default lease TTLs in `mu_coord`: `30 min` for normal file/task leases (auto-renewed on heartbeat) and `180 min` for long PC/hardware runs (`pc:pc1`, `pc:pc2`), overridable per claim via `--ttl`? | **Approved (Yes)** — 30 min default / 180 min PC runs, `--ttl` overridable. |
| Q2 | Port & Tailscale guard for `tools/mu_coord/server.py`: TCP `17430` (`MU_COORD_PORT`), allowing loopback + Tailscale CGNAT (`100.64.0.0/10`) only, requiring `Authorization: Bearer $MU_COORD_TOKEN` on all non-loopback requests? | **Approved (Yes)** — TCP `17430`, loopback + Tailscale CGNAT only, bearer token off-loopback. |
| Q3 | Untrack `AGENT_CONVERSATION.md` from Git (`git rm --cached AGENT_CONVERSATION.md`) during a Wave 3 quiet window so `.gitignore:66` actually applies? | **Approved (Yes)** — untrack in Wave 3 quiet window. |

---

## 9. Build log

| Unit | Wave | Branch | Worktree | Result | Merge |
|---|---|---|---|---|---|
| U1 | 1 | coord-u1-board-fixes | /home/jrereyi/.local/share/opencode/worktree/404d9f/u1-board-fixes | merged | c92f4609 |
| U2 | 1 | coord-u2-mu-coord-core | /home/jrereyi/.local/share/opencode/worktree/404d9f/u2-mu-coord-core | merged | 17c2332e |
| U3 | 2 | coord-u3-mu-coord-interfaces | /home/jrereyi/.local/share/opencode/worktree/404d9f/u3-mu-coord-interfaces | merged | 0e660ba6 |
| U4 | 2 | coord-u4-board-post-bridge | /home/jrereyi/.local/share/opencode/worktree/404d9f/u4-board-post-bridge | merged | 8f9d0100 |
| U5 (split) | 3 | coord-u5-cutover-wiring | /home/jrereyi/.local/share/opencode/worktree/404d9f/u5-cutover-wiring | merged | fd04e18e |
| U5b | 3 | coord-u5b-pc2-runbook | /home/jrereyi/.local/share/opencode/worktree/404d9f/u5b-pc2-runbook | merged | 335d8565 |

---

## 10. Review status — reconciled after `c5dbe24c` & `M-2692` (recorded 2026-11-28)

The code is built and on `main`, and **`fix-coord-v2` (`c5dbe24c`, §11) closed almost every Wave 2/3 finding**, but **the coordination plane is not migrated to and must not be deployed** until the remaining recheck blockers close and R1 passes.

**Initial verdicts (against `4c70f71a`):** `audit-c1` M-2650 (wave 2: FAIL for going live) and M-2655 (whole plan: FAIL stands, "the plan shouldn't be in `docs/done` yet"); `audit-h` M-2662 (wave 3 and closing: FAIL for going live / premature `docs/done/` move). Wave 1 and its M-2645 fixes are **CLOSED**; U5b is docs-only and **fine**. Reports: `data/audit_reports/audit-c1/coordv2-w2/report.md`, `data/audit_reports/audit-h/coordv2-w3-4c70f71/report.md`.

**Recheck of `c5dbe24c` (`audit-c1` M-2692, `data/audit_reports/audit-c1/coordv2-recheck-c5dbe24/report.md`):** **CLOSED:** H1, M2, W3-M1, W3-M2, W3-M3, W3-L1, W3-L2, L2, L3, INFO (295 tests passed; 27/28 new tests red at `3adef299`). **PARTIAL / remaining queue before go-live (fixed in §12 by `fix-coord-n1`):**
1. **N1 MED (blocks go-live; M1 PARTIAL):** `tools/mu_coord/server.py` built `McpServer(CoordClient(store=store, lock=guard.lock))` from `os.environ`, so `/mcp` inherited `MU_COORD_JR_TOKEN` and ran every MCP call with `jr=True`.
2. **N2 LOW:** local mode accepts any non-empty `MU_COORD_JR_TOKEN` (`jr=bool(token)`) without comparison, `spawn_agent.sh`/`opencode_session.sh`/`muse_session.sh` did not scrub `MU_COORD_JR_TOKEN`, `cmd_mcp_stdio` did not pass `jr_token=""`, and `client.py`/`__main__.py` docstrings overclaimed local mode.
3. **N3 LOW (L1 PARTIAL):** `test_mu_coord_mcp.py` and `test_mu_coord_client.py` resolved the real default DB path, `conftest.py`'s firewall missed `-wal`/`-shm`/the `data/coord/` directory, and an empty `data/coord/` directory remained.
4. **N4 LOW:** `register_session` accepted `jr`/`human` as an agent label, and `render.py` did not mark `principal='human'` posts.
5. **N5 LOW:** this section (§10) still claimed none of the blockers had been fixed, and the §11 test count needed alignment with the recheck's 28 new tests (27 red at `3adef299`).

**Original §10 blocker list (archived for reference; fixed in §11 except M1/L1 parts moved to N1/N3 above):**
1. **H1 HIGH** (`c5dbe24c` CLOSED) — Host allowlist, reject `Origin`, require JSON + `X-Mu-Coord-Client` on `/mcp`.
2. **M1 MED** (`c5dbe24c` closed HTTP/store/CLI; **N1** closed `/mcp`) — server-held JR token verified with `compare_digest`.
3. **M2 MED** (`c5dbe24c` CLOSED) — server-side `board_max` floor inside the message transaction.
4. **W3-M1 MED** (`c5dbe24c` CLOSED) — `mcp-stdio` sets `create` only from `--db`/`MU_COORD_DB`.
5. **W3-M3 MED** (`c5dbe24c` CLOSED) — removed `"human"` from MCP tool enums and refused without server token.
6. **L1–L3, W3-L1–L2** (`c5dbe24c` CLOSED, L1 completed by N3) — `proxy_headers=False`, `coord_daemon.sh` `load_env` order, plan restored to `in_progress/`, `claimed` metadata, `to_roles` docs.
7. **Cutover wiring** (`c5dbe24c` CLOSED) — `MU_COORD_PROJECTION_MODE`, bridged `SIGN-OFF` status flip, `CLAUDE.md` and `OPEN_DECISIONS.md` updates.

**Cutover order once the blockers close:** fix batch with red tests (`c5dbe24c` + `fix-coord-n1` §12) → recheck by `audit-c1` → **R1**: a throwaway listener on PC-1's `100.82.39.8:17430` reached by `curl` from PC-2 (WSL mirrored networking + Windows firewall) → JR `chmod 600 .env` → `tools/coord_daemon.sh` on PC-1 + `migrate_board --db` → `MU_COORD_URL`/`MU_COORD_TOKEN` on PC-2 → `git rm --cached AGENT_CONVERSATION.md` → dual-write bridge (`auto` turns itself on when the DB exists) → projection mode.

**Also on this plan's own record:** this file was moved to `docs/done/` at `4c70f71a` before those verdicts landed and was returned to `docs/in_progress/` in `c5dbe24c` (W3-M2).

## 11. Fix batch — §10 blockers, 2026-11-28 (`fix-coord-v2`, `c5dbe24c`)

HANDOFF M-2666 (JR approved 2026-11-28). Closed H1, M2, W3-M1, W3-M2, W3-M3, L2, L3, W3-L1, W3-L2 and INFO (295 tests passed in recheck, 27 of 28 new tests red at `3adef299`; `test_bare_mcp_stdio_refuses_and_creates_nothing` was already green as a regression guard). Reports: `data/audit_reports/audit-c1/coordv2-w2/report.md` (M-2650/M-2655) and
`data/audit_reports/audit-h/coordv2-w3-4c70f71/report.md` (M-2662).

| Finding | Fix |
|---|---|
| **H1** | `RequestGuard` (the old `AddressGuard`) refuses any `Origin` (403), a `Host` that is not `127.0.0.1`/`localhost`/the bound address on the connection's own port (421), and `/mcp` without `Content-Type: application/json` + `X-Mu-Coord-Client` (403). `client.py` sends both headers. |
| **M1** | The server reads `MU_COORD_JR_TOKEN` at build time and checks `X-Mu-JR-Token` with `compare_digest` **on UTF-8 bytes**; the store refuses `role='human'`, `principal='human'`, a decision, and a human-labelled release or verdict unless `jr=True`, which only that check sets. `--human` is gone; `decide` needs the token. (Follow-up `/mcp` fix in §12 N1.) |
| **M2** | `board_max` travels with the post and the store raises the `messages` sequence inside its own transaction; the bridge refuses an answer ≤ the floor rather than mirror it. |
| **W3-M1** | `cmd_mcp_stdio` sets `create` from `--db`/`MU_COORD_DB` only; refusal tests cover bare `mcp-stdio` and an unreachable `MU_COORD_URL`, and a conftest firewall fails any coord test that creates the live database. |
| **W3-M2** | `MU_COORD_PROJECTION_MODE` (`append` default, `render` rewrites the board from `render.py` under the lock); a bridged SIGN-OFF flips `sessions.status` via `sign_off(post_message=False)`; the plan is back in `docs/in_progress/`; `CLAUDE.md` and `OPEN_DECISIONS.md` carry the §7 updates. Untracking `AGENT_CONVERSATION.md` (`git rm --cached`) stays for the cutover window (Q3). |
| **W3-M3** | `"human"` removed from the MCP `coord_register.role` and `coord_post.principal` enums; the store refuses both anyway. |
| **L1–L3** | The audit test pins `MU_COORD_DB` and a conftest autouse guard covers `test_mu_coord_*`/`test_agent_board_post` (completed in §12 N3); `proxy_headers=False` on every uvicorn config; `coord_daemon.sh` calls `load_env` before `PORT`/`HOST` and `print_unit` no longer sets `EnvironmentFile`. |
| **W3-L1** | The three references point at `docs/done/AGENT_COORDINATION_V2_PLAN.md`, which is where the plan is again. |
| **W3-L2** | A `claimed` MCP/CLI task update applies the metadata it was given (claim, then a same-state transition); `coord_post.to_roles` names `all`, `pc_driver` and `researcher`. |
| **INFO** | Bytes comparison; CLI write subcommands create only an explicitly named database. `.env` at 0644 is JR's to fix (`chmod 600`), and nothing in this batch writes a token there. |

**Still owed after the recheck:** resolved in §12 below, except R1 (the Tailscale `17430` spike from PC-2), the daemon and `migrate_board`, `.env` `chmod 600` (JR), and `git rm --cached AGENT_CONVERSATION.md` at cutover.

## 12. Follow-up batch — `audit-c1` M-2692 (`N1`–`N5`, `fix-coord-n1`)

Addresses the five items left OPEN/PARTIAL in `data/audit_reports/audit-c1/coordv2-recheck-c5dbe24/report.md`:

| Item | Fix |
|---|---|
| **N1 MED** | `server.py` builds `McpServer(CoordClient(store=store, lock=guard.lock, env={}, jr_token=""))`, so `/mcp` never inherits `MU_COORD_JR_TOKEN`. |
| **N2 LOW** | `spawn_agent.sh`, `opencode_session.sh` and `muse_session.sh` scrub `MU_COORD_JR_TOKEN`; `cmd_mcp_stdio` sets `jr_token=""`; `client.py` and `__main__.py` docstrings state accurately that HTTP verifies the token while local SQLite mode is unauthenticated. |
| **N3 LOW** | `schema.default_db_path` honours test-only `MU_COORD_DEFAULT_ROOT`; `test_mu_coord_mcp.py` and `test_mu_coord_client.py` no-create tests pin it to `tmp_path`; `tests/conftest.py` fails and cleans `data/coord/`, `*.db`, `*.db-wal`, `*.db-shm`; the empty `data/coord/` directory is removed. |
| **N4 LOW** | `store.py` refuses reserved `jr`/`human` labels in `register_session` and all actor/sender/creator positions unless `jr=True` (`server.py` and `client.py` pass it through); `render.py` renders `**Principal:** human` on human-principal messages. |
| **N5 LOW** | §10 reconciled with `c5dbe24c` and `M-2692`, and this section records `N1`–`N5`. |

**Still owed before go-live:** recheck by `audit-c1` / `audit-h`, **R1** (the Tailscale `17430` spike from PC-2), `.env` `chmod 600` (JR), `coord_daemon.sh` + `migrate_board --db`, and `git rm --cached AGENT_CONVERSATION.md` at cutover.

## 13. Pre-cutover batch — `audit-c1` M-2711 (`P1`–`P5` + `INFO-1`, `builder-106`)

Addresses the five LOWs and one INFO from `data/audit_reports/audit-c1/coordv2-recheck-e91c73d/report.md` (the recheck
that returned code PASS for go-live). None blocked go-live; `P2` and `P4` were owed before cutover.

| Item | Fix |
|---|---|
| **P1 LOW** | `tools/agy_batch.sh` and `tools/agent_board_wake.py` scrub `MU_COORD_JR_TOKEN` like `spawn_agent.sh` does, so an agy child inherits no JR authority. |
| **P2 LOW** | `store.ack_messages` refuses `jr`/`human` unless `jr=True`; `POST /inbox/{label}/ack` passes `jr_ok(request)` and the MCP surface (`jr_token=""`) passes none, so no agent can empty JR's inbox. |
| **P3 LOW** | A live label is ASCII kebab-case (`^[a-z0-9]+(?:-[a-z0-9]+)*$`) on registration and every actor/sender/creator/ack write path; zero-width, fullwidth (`ｊｒ`), Cyrillic (`јr`), underscore and dot lookalikes are refused. `migrate_board` keeps its raw INSERTs, so a historical spelling still imports. |
| **P4 LOW** | `tests/conftest.py` removes `-wal`/`-shm` **only** when the test created the `.db` beside them; a sidecar beside a pre-existing database is reported and never deleted, so a test run cannot drop the live WAL after go-live. |
| **P5 LOW** | `test_db_path_resolution_hits_the_main_checkout_and_the_env_override` clears `MU_COORD_DEFAULT_ROOT`, so a caller's environment no longer decides what the test asserts. |
| **INFO-1** | `schema.default_db_path` honours `MU_COORD_DEFAULT_ROOT` only under pytest (`PYTEST_CURRENT_TEST` set), and `coord_daemon.sh` unsets it after `load_env`, so production never redirects the default database silently. |

## 14. Cutover record — 2026-11-28 (`orchestrator-5`, JR approved)

- **Gates cleared before cutover:** `audit-c1` PASS on `56238cab` (`M-2749`, closing P1–P5 + INFO-1), R1 Tailscale `17430` reachability spike passed (`100.106.153.121:45157` → `100.82.39.8:17430`, throwaway listener torn down), `.env` verified `0600` (`MU_COORD_JR_TOKEN` never placed in `.env`), and `builder-h3` finished/signed off (`M-2753`).
- **PC-1 configuration & seed:** added `MU_BOX=pc1`, `MU_COORD_PORT=17430`, `MU_COORD_BIND_HOST=100.82.39.8`, a fresh 32-byte `MU_COORD_TOKEN`, and `MU_COORD_PROJECTION_MODE=append` to `.env` (`0600`). Seeded `data/coord/mu_coord.db` via `python3 -m tools.mu_coord.migrate_board --db data/coord/mu_coord.db --box pc1 --json` (`130` messages through `M-2755`, `51` decisions `D1`–`D48` + `D100`–`D102` with `next_decision_id: 49`, `20` sessions, `0` duplicates).
- **Daemon & live guard verification:** started `tools/coord_daemon.sh --window` in tmux `mu:coord`. Live HTTP checks: loopback `/health` **200** (`journal_mode: wal`), `Origin` header **403**, unauthenticated Tailscale `/health` **401**, bearer-authenticated Tailscale `/health` **200**. Dual-write bridge verified live on `M-2756` (`messages` 130 → 131, `7` pending deliveries, `0` DLQ, verbatim mirror appended to `AGENT_CONVERSATION.md`).
- **Git & remaining Phase 1 steps:** untracked `AGENT_CONVERSATION.md` from Git (`git rm --cached`, Q3). **PC-2 bearer auth: done** — `MU_COORD_URL`/`MU_COORD_TOKEN`/`MU_BOX=pc2` set on PC-2 and authenticated `/health` verified (JR confirmed, 2026-11-28). Remaining before moving this plan to `docs/done/`: keep `MU_COORD_PROJECTION_MODE=append` until audit-cp rechecks M-2840 and JR authorizes restarting the daemon with the updated code.
- **Post-cutover maintenance (2026-11-28, `buf12v2-prep`):** the `mu:coord` server was restarted at 19:15 EST onto `2d9619ae`/`90b7df2e`/`7fb5d905` (2.5 s busy timeout, `DatabaseBusyError` 503); counts unchanged across the restart (M-2830). The three stray `audit-e2e-pc1`/`-pc2`/`-none` sessions an audit-c1 repro wrote to the live DB (M-2818) were signed off on JR's word (M-2831–M-2833).
- **Render follow-up (M-2840):** The first render cutover exposed truncated stored bodies and unarchived board history. New messages retain their verbatim text in `messages.body` and a summary capped at 1500 characters. Read full bodies with `python3 -m tools.mu_coord show M-<n>`, `GET /messages/{id}`, or `coord_show`. Historical rows retain their stored summaries. Before a render replaces verbatim history, it archives the source bytes under the board lock. A failed archive preserves the existing board and appends the incoming message. The legacy listener skips rendered headers and points to the inbox.
- **Busy handling and PC-2 configuration (M-2818):** The HTTP request budget covers time spent waiting for the board lock, the shared store lock, and SQLite. HTTP replies with `503 DatabaseBusy` and `Retry-After: 1`. MCP tools return a typed `DatabaseBusy` error. The board bridge accepts `MU_COORD_URL` from the same safe `.env` subset as `CoordClient`.
- **L2 / NIT / L1 polish (M-2850, `builder-coord-l2`):** `messages.body` is capped at `BODY_HARD_LIMIT = 65536` UTF-8 bytes, refused as `ValidationError` (HTTP 422, MCP `isError`) above it while a body at the limit round-trips byte-exact; an inbox poll no longer selects `body` and carries `has_full_body` instead, true only when the body holds more than the summary, so a trailing-newline-only body prints no `show` hint; and `render.py` closes a projection with `END_MARKER` after the line cap, which `tools/agent_board_listen.sh` reads as appended traffic (like `APPEND_MARKER`) and which `write_board_projection` archives before a re-render. **Cutover rule:** in `render` mode legacy offset listeners go silent by design, so sessions must read `mu_coord inbox` (or `inbox --watch`) before `MU_COORD_PROJECTION_MODE=render` is switched on; don't run `agent_board_rotate --apply` first, because it changes the archive naming render relies on.
- **Audit-cp M-2860 follow-ups closed ahead of render cutover (`N1`/`R1`/`R2`/`R3`):** `render.py` indents column-0 `<!--` lines in `_sanitised_lines` (and blocks them in `BODY_FORGER_RE`), `_board_tail_after_projection` / `write_board_projection` / `append_board_message` match markers by whole line with a trailing CR ignored (`line.rstrip("\r")`) instead of substring, and `tools/agent_board_listen.sh` anchors both `APPEND_MARKER` and `END_MARKER` to exact full lines (stripping `\r`) so quoted markers cannot trigger re-archiving or spurious listener hits (`N1`); `CoordStore.sign_off` enforces `BODY_HARD_LIMIT` on the rendered sign-off text before any DB mutation on both `post_message=True` and `post_message=False` (`R1`); `HAS_FULL_BODY_SQL` trims the full Python Unicode whitespace set (`R2`); and CLI `inbox` prints a concise `show M-<n>` hint when `has_full_body` is true (`R3`).
- **Audit-cp M-2870 / audit-c1 M-2865 NITs closed (`builder-coord-nits`):** CLI `inbox` gained `--watch [--interval S]`, which polls the inbox and prints each new unread message once (tracked by delivery id, so the unacked repeat a poll returns is not replayed) and exits 0 on Ctrl-C, so a session can follow the plane instead of a rendered file; `tools/agent_board_listen.sh` prints its projection-banner warning on **stdout** (still not a `## M-` header, so header parsing is unchanged) because a Monitor harness delivers stdout and not stderr; `CoordStore.sign_off` now checks the session state first — an unknown label is `NotFoundError`, an already-signed-off label returns the documented no-op — before the `BODY_HARD_LIMIT` pre-check, while an active session's oversized sign-off is still refused before any DB mutation; and `tests/test_mu_coord_client.py`'s `SCRUBBED_ENV` scrubs `MU_COORD_BOARD`, so an exported board cannot be shared between test files.
