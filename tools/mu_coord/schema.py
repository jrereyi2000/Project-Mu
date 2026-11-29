"""Where the coordination database lives, how a connection to it is opened, and its schema.

Project Mu's agents coordinate through one SQLite file in **write-ahead-log mode** (AGENT_COORDINATION_V2_PLAN §2.2,
D1): `data/coord/mu_coord.db` under the **main checkout**, fronted by the local `mu_coord` daemon. Every session —
including one running in a git worktree — resolves that one path, because a per-worktree database would be a second
coordinator and two coordinators disagree (the split brain D5 exists to prevent).

Three things live here, each with a reason:

- **The path resolver.** `MU_COORD_DB` wins; otherwise `<main checkout>/data/coord/mu_coord.db`, where the main
  checkout comes from `git worktree list --porcelain` (the first worktree is the main one). Nothing is created at
  import time: importing this module is safe from a read-only checkout, from a test, and from a machine that has no
  database yet.
- **`connect(db_path)`**, which applies the four pragmas every open needs. WAL lets a reader keep reading while a
  writer writes; `synchronous=NORMAL` is the WAL pairing that keeps a commit atomic without an fsync per write;
  `busy_timeout=10000` is what makes sixteen concurrent `BEGIN IMMEDIATE` writers queue instead of failing with
  `SQLITE_BUSY`; `foreign_keys=ON` makes a lease on an unregistered label an error rather than a dangling row.
- **`init_schema(conn)`**, the eight tables and the indexes the queries in `store.py` actually use.

Timestamps are strict ISO-8601 UTC (`YYYY-MM-DDTHH:MM:SSZ`) everywhere — never the board's local
`date '+%Y-%m-%d %H:%M %Z'` stamp — so two boxes and a rendering helper compare them as strings and as instants without
a timezone argument.
"""

from __future__ import annotations

import os
import sqlite3
import subprocess
from datetime import datetime, timezone
from pathlib import Path

# The environment variable that overrides the database path (PC-2 in daemon mode, a test that wants a scratch file).
DB_ENV_VAR = "MU_COORD_DB"
# Optional board projection target override (used by CLI/tests; under pytest default projection is disabled).
BOARD_ENV_VAR = "MU_COORD_BOARD"
# Test-only override for `default_db_path` so no-target CLI/MCP tests never resolve to the real checkout (audit-c1 N3).
DEFAULT_ROOT_ENV_VAR = "MU_COORD_DEFAULT_ROOT"
# pytest's per-test marker: `MU_COORD_DEFAULT_ROOT` is honoured only when it is set (audit-c1 INFO-1/M-2711), so a
# leftover override in a shell or `.env` can never redirect the daemon or a board post in production.
TEST_RUN_ENV_VAR = "PYTEST_CURRENT_TEST"
# Where the database sits relative to the main checkout; `data/*` is already git-ignored (.gitignore:13).
DB_RELATIVE_PATH = Path("data") / "coord" / "mu_coord.db"
BOARD_RELATIVE_PATH = Path("AGENT_CONVERSATION.md")
# How long SQLite retries a locked write before it reports SQLITE_BUSY. WAL has one writer at a time; the queue is
# what lets sixteen concurrent posters take turns instead of failing.
BUSY_TIMEOUT_MS = 10_000
# Applied on every connection, in this order. `journal_mode` is persistent in the file, but setting it on every open
# makes a database copied without its `-wal` sidecar still open in WAL mode.
PRAGMAS = (
    "PRAGMA journal_mode = WAL",
    "PRAGMA synchronous = NORMAL",
    f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}",
    "PRAGMA foreign_keys = ON",
)

_TS_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


# ----------------------------------------------------------------------------------------------- timestamps ---

def utc_now() -> datetime:
    """The current instant, second-resolution and timezone-aware (UTC)."""
    return datetime.now(timezone.utc).replace(microsecond=0)


def to_iso(moment: datetime | None = None) -> str:
    """`moment` (default: now) as the one timestamp shape the schema stores."""
    moment = utc_now() if moment is None else moment
    if moment.tzinfo is not None:
        moment = moment.astimezone(timezone.utc)
    return moment.strftime(_TS_FORMAT)


def from_iso(text: str) -> datetime:
    """A stored timestamp back to an aware UTC datetime; raises ValueError on anything else."""
    return datetime.strptime(text, _TS_FORMAT).replace(tzinfo=timezone.utc)


def iso_age_seconds(text: str | None, *, now: datetime | None = None) -> float | None:
    """Seconds since a stored timestamp, or None when it is missing or unreadable."""
    if not text:
        return None
    try:
        moment = from_iso(text)
    except ValueError:
        return None
    now = now or utc_now()
    return max(0.0, (now - moment).total_seconds())


# --------------------------------------------------------------------------------------------- the path ---

def main_checkout(start: Path | str | None = None) -> Path | None:
    """The repo's main worktree, or None when `start` (default: this checkout) is not in a git repo.

    `git worktree list --porcelain` puts the main worktree first, which is how the board tools find the one live
    `AGENT_CONVERSATION.md` and how a worktree session reaches the one live database. The session's working
    directory decides which repo; this module's own checkout (`tools/mu_coord/../..`) is the fallback for a caller
    that runs from somewhere else entirely.
    """
    here = Path(__file__).resolve().parents[2]
    seen: list[Path] = []
    for where in (Path(start) if start is not None else Path.cwd(), here):
        resolved = Path(where).resolve()
        if resolved in seen:
            continue
        seen.append(resolved)
        try:
            done = subprocess.run(
                ["git", "-C", str(resolved), "worktree", "list", "--porcelain"],
                capture_output=True, text=True, check=True,
            )
        except (OSError, subprocess.CalledProcessError):
            continue
        for line in done.stdout.splitlines():
            if line.startswith("worktree "):
                return Path(line[len("worktree "):].strip())
    return None


def default_db_path(start: Path | str | None = None, *, env: dict | None = None) -> Path:
    """`<main checkout>/data/coord/mu_coord.db`, or `$MU_COORD_DEFAULT_ROOT/data/coord/mu_coord.db` under pytest.

    **`MU_COORD_DEFAULT_ROOT` is honoured only in a test run** (audit-c1 INFO-1, M-2711): every production path
    (`server.py`, `client.py`, `agent_board_post.py`) resolves its database through here, so an override left in a
    shell or in `.env` would silently point the daemon or a board post at a different database — a redirect nobody
    asked for. pytest exports `PYTEST_CURRENT_TEST`, and a subprocess it starts inherits it, so a test (or a CLI test
    run) still gets the tmp path; `tools/coord_daemon.sh` also unsets the variable.
    """
    env_map = os.environ if env is None else env
    override = (env_map.get(DEFAULT_ROOT_ENV_VAR) or "").strip()
    if override and env_map.get(TEST_RUN_ENV_VAR):
        return Path(override) / DB_RELATIVE_PATH
    root = main_checkout(start) or Path(__file__).resolve().parents[2]
    return root / DB_RELATIVE_PATH


def resolve_db_path(db_path: Path | str | None = None, *, env: dict | None = None) -> Path:
    """The database to use: an explicit path, else `$MU_COORD_DB`, else the main checkout's default.

    Resolution never touches disk, so a caller can print the answer (or a test can assert it) without creating a
    database. PC-1's daemon, the CLI and the store all come through here, which is what keeps one database live.
    """
    if db_path:
        return Path(db_path)
    env = os.environ if env is None else env
    stated = (env.get(DB_ENV_VAR) or "").strip()
    if stated:
        return Path(stated)
    return default_db_path(env=env)


def default_board_path(start: Path | str | None = None, *, env: dict | None = None,
                       db_path: Path | str | None = None, ignore_pytest: bool = False) -> Path | None:
    """`<main checkout>/AGENT_CONVERSATION.md` outside pytest ONLY when `db_path` is the live default DB.

    Under pytest (`PYTEST_CURRENT_TEST` in `os.environ` or `env`, unless `ignore_pytest=True`), or when `db_path` /
    `MU_COORD_DB` points at a non-default or scratch database, returning None ensures no test or scratch CLI call
    can accidentally project into the live `AGENT_CONVERSATION.md` unless `board_path=...` or `MU_COORD_BOARD` is given.
    """
    env_map = os.environ if env is None else env
    if not ignore_pytest and (env_map.get(TEST_RUN_ENV_VAR) or os.environ.get(TEST_RUN_ENV_VAR)):
        return None
    resolved_db = resolve_db_path(db_path, env=env_map)
    live_db = default_db_path(start, env=env_map)
    if os.path.realpath(os.fspath(resolved_db)) != os.path.realpath(os.fspath(live_db)):
        return None
    root = main_checkout(start) or Path(__file__).resolve().parents[2]
    return root / BOARD_RELATIVE_PATH


def resolve_board_path(board_path: Path | str | bool | None = None, *, env: dict | None = None,
                       db_path: Path | str | None = None, ignore_pytest: bool = False) -> Path | None:
    """The board file to project into, or None when projection is disabled (pytest, scratch DB, or `board_path=False`)."""
    if board_path is False:
        return None
    if board_path is not None:
        text = str(board_path).strip()
        return Path(text) if text else None
    env_map = os.environ if env is None else env
    stated = (env_map.get(BOARD_ENV_VAR) or "").strip()
    if stated:
        return Path(stated)
    return default_board_path(env=env_map, db_path=db_path, ignore_pytest=ignore_pytest)


# ------------------------------------------------------------------------------------------- connection ---

def connect(db_path: Path | str, *, busy_timeout_ms: int = BUSY_TIMEOUT_MS) -> sqlite3.Connection:
    """Open `db_path` in WAL mode with the four pragmas applied, creating its directory if needed.

    `isolation_level=None` puts transactions under the caller's hand: `store.py` wraps every write in an explicit
    `BEGIN IMMEDIATE`, which takes the write lock up front so two writers queue at the start of the transaction
    instead of one of them failing to upgrade a read lock halfway through. `check_same_thread=False` lets a
    long-lived server hand the store to a worker thread; one connection still has one transaction at a time, so a
    caller that shares a store across threads serialises its own calls (the HTTP server does).
    """
    timeout_ms = max(0, int(busy_timeout_ms))
    path = Path(db_path)
    if path.parent and str(path.parent) not in ("", "."):
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), isolation_level=None, timeout=timeout_ms / 1000.0,
                           check_same_thread=False)
    conn.row_factory = sqlite3.Row
    for pragma in PRAGMAS:
        conn.execute(pragma)
    if timeout_ms != BUSY_TIMEOUT_MS:
        conn.execute(f"PRAGMA busy_timeout = {timeout_ms}")
    return conn


# ----------------------------------------------------------------------------------------------- the schema ---

# §2.2's eight tables, verbatim in names, columns, types and defaults, plus the counters table that hands out the
# monotonic ids (fencing tokens, task ids, artifact ids, the unified decision sequence).
SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS sessions (
    label             TEXT PRIMARY KEY,
    model             TEXT NOT NULL,
    agent_class       TEXT NOT NULL,
    role              TEXT NOT NULL,
    box               TEXT NOT NULL,
    status            TEXT NOT NULL,
    pid               INTEGER,
    harness           TEXT,
    conversation_id   TEXT,
    started_at        TEXT NOT NULL,
    last_heartbeat_at TEXT NOT NULL,
    signed_off_at     TEXT,
    signoff_summary   TEXT
);

CREATE TABLE IF NOT EXISTS leases (
    resource_key      TEXT PRIMARY KEY,
    holder_label      TEXT NOT NULL REFERENCES sessions(label),
    owner_pid         INTEGER,
    box               TEXT NOT NULL,
    lease_kind        TEXT NOT NULL DEFAULT 'general',
    fencing_token     INTEGER NOT NULL,
    purpose           TEXT NOT NULL,
    acquired_at       TEXT NOT NULL,
    heartbeat_at      TEXT NOT NULL,
    expires_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
    task_id           TEXT PRIMARY KEY,
    trace_id          TEXT NOT NULL,
    kind              TEXT NOT NULL,
    title             TEXT NOT NULL,
    state             TEXT NOT NULL,
    assigned_role     TEXT NOT NULL,
    owner_label       TEXT REFERENCES sessions(label),
    files_json        TEXT NOT NULL DEFAULT '[]',
    branch_name       TEXT,
    commit_sha        TEXT,
    report_path       TEXT,
    blocked_by_json   TEXT NOT NULL DEFAULT '[]',
    summary           TEXT NOT NULL DEFAULT '',
    created_by        TEXT NOT NULL,
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    trace_id          TEXT,
    reply_to          INTEGER REFERENCES messages(id),
    sender_label      TEXT NOT NULL,
    sender_model      TEXT NOT NULL,
    principal         TEXT NOT NULL DEFAULT 'agent',
    kind              TEXT NOT NULL,
    topic             TEXT NOT NULL DEFAULT 'general',
    to_labels_json    TEXT NOT NULL DEFAULT '[]',
    to_roles_json     TEXT NOT NULL DEFAULT '[]',
    summary           TEXT NOT NULL,
    body              TEXT,
    artifact_path     TEXT,
    created_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS deliveries (
    message_id        INTEGER NOT NULL REFERENCES messages(id),
    recipient_label   TEXT NOT NULL,
    status            TEXT NOT NULL,
    reason            TEXT,
    delivered_at      TEXT,
    acked_at          TEXT,
    PRIMARY KEY (message_id, recipient_label)
);

CREATE TABLE IF NOT EXISTS decisions (
    id                INTEGER PRIMARY KEY,
    title             TEXT NOT NULL,
    status            TEXT NOT NULL,
    principal         TEXT NOT NULL,
    proposed_by       TEXT NOT NULL,
    decided_by        TEXT,
    body              TEXT NOT NULL,
    evidence_json     TEXT NOT NULL DEFAULT '[]',
    created_at        TEXT NOT NULL,
    decided_at        TEXT
);

CREATE TABLE IF NOT EXISTS artifacts (
    artifact_id       TEXT PRIMARY KEY,
    box               TEXT NOT NULL,
    rel_path          TEXT,
    content_type      TEXT NOT NULL DEFAULT 'text/markdown',
    content_text      TEXT NOT NULL,
    sha256            TEXT NOT NULL,
    created_by        TEXT NOT NULL,
    created_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    seq               INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type        TEXT NOT NULL,
    actor_label       TEXT NOT NULL,
    principal         TEXT NOT NULL DEFAULT 'agent',
    entity_type       TEXT NOT NULL,
    entity_id         TEXT NOT NULL,
    payload_json      TEXT NOT NULL,
    created_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS counters (
    name              TEXT PRIMARY KEY,
    value             INTEGER NOT NULL
);

-- The queries `store.py` and `render.py` actually run: a session list by status and role, a live-lease scan by
-- expiry, the open-task queue by state, an inbox by recipient, DLQ warnings by status, and the event stream by type.
CREATE INDEX IF NOT EXISTS idx_sessions_status      ON sessions(status);
CREATE INDEX IF NOT EXISTS idx_sessions_role        ON sessions(role);
CREATE INDEX IF NOT EXISTS idx_sessions_box         ON sessions(box);
CREATE INDEX IF NOT EXISTS idx_leases_holder        ON leases(holder_label);
CREATE INDEX IF NOT EXISTS idx_leases_expires       ON leases(expires_at);
CREATE INDEX IF NOT EXISTS idx_tasks_state          ON tasks(state);
CREATE INDEX IF NOT EXISTS idx_tasks_role           ON tasks(assigned_role);
CREATE INDEX IF NOT EXISTS idx_tasks_owner          ON tasks(owner_label);
CREATE INDEX IF NOT EXISTS idx_tasks_trace          ON tasks(trace_id);
CREATE INDEX IF NOT EXISTS idx_messages_sender      ON messages(sender_label);
CREATE INDEX IF NOT EXISTS idx_messages_kind        ON messages(kind);
CREATE INDEX IF NOT EXISTS idx_messages_created     ON messages(created_at);
CREATE INDEX IF NOT EXISTS idx_messages_trace       ON messages(trace_id);
CREATE INDEX IF NOT EXISTS idx_deliveries_recipient ON deliveries(recipient_label, status);
CREATE INDEX IF NOT EXISTS idx_deliveries_status    ON deliveries(status);
CREATE INDEX IF NOT EXISTS idx_decisions_status     ON decisions(status);
CREATE INDEX IF NOT EXISTS idx_artifacts_creator    ON artifacts(created_by);
CREATE INDEX IF NOT EXISTS idx_artifacts_box        ON artifacts(box);
CREATE INDEX IF NOT EXISTS idx_events_type          ON events(event_type);
CREATE INDEX IF NOT EXISTS idx_events_entity        ON events(entity_type, entity_id);
CREATE INDEX IF NOT EXISTS idx_events_created       ON events(created_at);
"""


def init_schema(conn: sqlite3.Connection) -> None:
    """Create the tables and indexes when they are absent; safe to call on every open, and on an existing database."""
    conn.executescript(SCHEMA_SQL)
    if any(row[1] == "body" for row in conn.execute("PRAGMA table_info(messages)")):
        return
    # Recheck inside the writer transaction in case a second process opened the old schema with us.
    conn.execute("BEGIN IMMEDIATE")
    try:
        if not any(row[1] == "body" for row in conn.execute("PRAGMA table_info(messages)")):
            conn.execute("ALTER TABLE messages ADD COLUMN body TEXT")
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def table_names(conn: sqlite3.Connection) -> set[str]:
    """The tables present, for a caller that wants to prove the schema exists without writing to it."""
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    return {row[0] for row in rows}
