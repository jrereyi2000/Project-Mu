"""`mu_coord`: Project Mu's coordination plane — one SQLite WAL store, its compact Markdown projection, its importer.

The live Markdown board (`AGENT_CONVERSATION.md`) works because it is simple: one file, append-only, every session reads
it. It also fails in four specific ways once sixteen sessions share it (AGENT_COORDINATION_V2_PLAN §0): a number is
picked before the lock is taken (collisions), a message to a dead or misspelled label is dropped without a trace, a
claim outlives its session (zombies), and a startup read costs ~98k tokens. This package is the other half of the fix,
built in Phase 1: a local SQLite database in write-ahead-log mode that allocates ids atomically, routes every message to
a real delivery or a dead-letter row with a reason, gives every claim a TTL and a fencing token, and renders the board
as a compact read-only projection.

The pieces, all stdlib (no FastAPI, no uvicorn, no MCP in this layer — Wave 2's interfaces sit on top):

- `schema` — the database path (one per repo, always the main checkout's), the WAL connection pragmas, and the eight
  tables plus `counters`.
- `store.CoordStore` — the service contract: sessions, leases (`claim`/`renew`/`release`/`verify`), tasks
  (competing consumers), messages and deliveries (ACK/DLQ), artifacts, decisions (one unified sequence), and
  `status_snapshot`.
- `render.render_board` / `render.render_decisions_md` — the compact projection and the decision export, plus
  `write_atomic` for the caller that writes them.
- `migrate_board` — a one-shot, idempotent importer that reads the existing Markdown board and decision file and never
  modifies either.

    from tools.mu_coord import CoordStore, schema
    with CoordStore(schema.resolve_db_path()) as store:
        store.post_message("builder-1", "deepseek-v4.1-flash", "NOTICE", "starting the store work", to_labels=["all"])
"""

from tools.mu_coord import schema
from tools.mu_coord.render import render_board, render_decisions_md, write_atomic
from tools.mu_coord.store import (
    ARTIFACT_MAX_BYTES,
    KINDS,
    CoordError,
    CoordStore,
    DatabaseBusyError,
    FencingTokenError,
    LeaseConflictError,
    NotPermittedError,
    NotFoundError,
    SessionSignedOffError,
    TaskConflictError,
    TaskTransitionError,
    ValidationError,
)

__all__ = [
    "ARTIFACT_MAX_BYTES",
    "KINDS",
    "CoordError",
    "CoordStore",
    "DatabaseBusyError",
    "FencingTokenError",
    "LeaseConflictError",
    "NotPermittedError",
    "NotFoundError",
    "SessionSignedOffError",
    "TaskConflictError",
    "TaskTransitionError",
    "ValidationError",
    "render_board",
    "render_decisions_md",
    "schema",
    "write_atomic",
]
