"""The coordination plane over HTTP: a FastAPI app on PC-1's loopback and Tailscale address (port 17430).

PC-2 has no `mu_coord.db` and must never make one (D5). It reaches the plane over Tailscale instead, and this module is
that door: one FastAPI app over `CoordStore`, serving every operation the MCP server and the CLI use, the two compact
Markdown renders, cross-box text artifacts, the MCP JSON-RPC endpoint, and an SSE stream of the `events` table
(AGENT_COORDINATION_V2_PLAN §2.5, Q2).

Two things make it safe enough to bind off-loopback:

- **The request guard.** A request is refused if it carries an `Origin` (a browser is never a caller), if its `Host`
  is not this server (`127.0.0.1`/`localhost`/the bound address, on the port the connection arrived on — DNS
  rebinding fails here), if the peer is neither loopback (`127.0.0.0/8`, `::1`) nor the Tailscale CGNAT range
  `100.64.0.0/10`, or (for `/mcp`) if it is not `application/json` with the `X-Mu-Coord-Client` header that a CORS
  preflight would have to grant (audit-c1 H1). A tailnet peer also needs `Authorization: Bearer $MU_COORD_TOKEN` and
  gets `401` without it, while a caller outside both ranges gets `403` before its token is looked at. Nothing is
  trusted from a header except those checks: the peer address comes from the connection.
- **JR's token is the server's.** `principal='human'`, a decision, the `human` role and a human-authorised release or
  verdict need `X-Mu-JR-Token` equal to this server's `MU_COORD_JR_TOKEN` (never in `.env`, never sent to a client), so
  no agent can assert JR's authority (audit-c1 M1).
- **One store, one writer.** The store is a single SQLite connection (WAL, `BEGIN IMMEDIATE`); the app serialises
  every call through one lock, because a connection is a handle, not a thread pool.

The app is built by `create_app()` and never at import, because importing a module must not open a database: a test,
a `--help`, or a docs build would otherwise create `data/coord/mu_coord.db` on whatever checkout it ran in.

    python3 -m tools.mu_coord serve          # loopback + MU_COORD_BIND_HOST, uvicorn
    tools/coord_daemon.sh                    # the same, under an automatic-restart loop
"""

from __future__ import annotations

import asyncio
import hmac
import ipaddress
import json
import os
import sqlite3
import threading
import time
from contextvars import ContextVar
from ipaddress import IPv4Address, IPv6Address, ip_network

from fastapi import FastAPI, Query, Request, Response
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from tools.mu_coord.client import CoordClient, read_safe_dotenv
from tools.mu_coord.mcp import McpServer
from tools.mu_coord.render import (
    PROJECTION_ENV,
    SERVER_BOARD_LOCK_TIMEOUT,
    commit_and_project,
    projection_mode as resolve_projection_mode,
    render_board,
    render_decisions_md,
    try_project_board,
)
from tools.mu_coord.schema import resolve_board_path, resolve_db_path
from tools.mu_coord.store import (
    CoordError,
    CoordStore,
    DatabaseBusyError,
    is_sqlite_busy,
    FencingTokenError,
    LeaseConflictError,
    NotPermittedError,
    NotFoundError,
    SessionSignedOffError,
    TaskConflictError,
    TaskTransitionError,
    ValidationError,
)

SERVER_VERSION = "1.0.0"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 17430
# Server SQLite busy timeout (audit-c1 N2/M-2805): strictly shorter than CoordClient's 10 s HTTP timeout so a
# contended write lock answers HTTP 503 DatabaseBusy instead of racing the client's socket timeout.
SERVER_BUSY_TIMEOUT_MS = 2_500
_REQUEST_DEADLINE = ContextVar("coord_request_deadline", default=None)
PORT_ENV = "MU_COORD_PORT"
BIND_HOST_ENV = "MU_COORD_BIND_HOST"
TOKEN_ENV = "MU_COORD_TOKEN"
# JR's own secret, held in the server's environment and never in `.env` (audit-c1 M1): it is what makes a decision,
# a `principal='human'` message or a human-role action JR's rather than any agent's. Agents cannot read it, so the
# `human` authority cannot be self-asserted.
JR_TOKEN_ENV = "MU_COORD_JR_TOKEN"
JR_TOKEN_HEADER = "X-Mu-JR-Token"
# The custom header every `/mcp` caller sends (audit-c1 H1): not a CORS-simple header, so a browser page cannot POST
# to the JSON-RPC endpoint without a preflight this server never grants.
CLIENT_HEADER = "X-Mu-Coord-Client"
CLIENT_VALUE = "mu-coord/1.0"

# The only peers that may talk to the plane: this machine, and the tailnet's CGNAT range (Q2). `::1` is here because
# a dual-stack uvicorn accepts a loopback connection as IPv6; a mapped IPv4 address is unwrapped before the test.
LOOPBACK_NETWORKS = (ip_network("127.0.0.0/8"), ip_network("::1/128"))
TAILSCALE_NETWORK = ip_network("100.64.0.0/10")

# Every timestamp in a snapshot is already ISO; the stream polls the events table, so this is only the idle cadence.
EVENT_POLL_SECONDS = 0.2
EVENT_BATCH = 200
DEFAULT_STREAM_TIMEOUT = 300.0

# What each refusal becomes over HTTP. A conflict is a 409 (the caller's view of the world is stale), a validation
# refusal a 422 (FastAPI's own body errors answer 422 too, so a client sees one shape), a permission refusal a 403,
# and anything else a 400 rather than a 500: these are the store's deliberate answers, not crashes.
_ERROR_STATUSES = (
    (NotFoundError, 404),
    (NotPermittedError, 403),
    (ValidationError, 422),
    (LeaseConflictError, 409),
    (TaskConflictError, 409),
    (TaskTransitionError, 409),
    (SessionSignedOffError, 409),
    (FencingTokenError, 409),
)


def _status_for(exc):
    for error_class, status in _ERROR_STATUSES:
        if isinstance(exc, error_class):
            return status
    return 400


# ------------------------------------------------------------------------------------------------ the address ---

def caller_address(scope):
    """The peer address of an ASGI connection as an `ip_address`, or None when it cannot be read.

    A missing `client` is not "trusted": it is a test client or a socket the server could not describe, and it is
    treated as a remote caller by the guard.
    """
    client = scope.get("client")
    if not client:
        return None
    try:
        address = ipaddress.ip_address(str(client[0]))
    except ValueError:
        return None
    if isinstance(address, IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped
    return address


def address_scope(address):
    """`loopback`, `tailscale` or `remote`: which of the guard's three rules applies to a peer."""
    if address is None:
        return "remote"
    if any(address in network for network in LOOPBACK_NETWORKS if network.version == address.version):
        return "loopback"
    if isinstance(address, IPv4Address) and address in TAILSCALE_NETWORK:
        return "tailscale"
    return "remote"


def _bearer_token(scope):
    """The `Authorization: Bearer <token>` value, or '' when absent or of another scheme."""
    for name, value in scope.get("headers") or ():
        if name.lower() == b"authorization":
            text = value.decode("latin-1").strip()
            scheme, _, token = text.partition(" ")
            if scheme.casefold() == "bearer":
                return token.strip()
    return ""


def header_value(scope, name):
    """One request header's value as a str (latin-1, the wire bytes), or '' when the header is absent."""
    wanted = name.lower().encode("latin-1")
    for key, value in scope.get("headers") or ():
        if key.lower() == wanted:
            return value.decode("latin-1").strip()
    return ""


def _same_secret(supplied, expected):
    """Constant-time equality over UTF-8 **bytes** (audit-c1 INFO): `compare_digest` on `str` raises on non-ASCII."""
    return hmac.compare_digest(str(supplied or "").encode("utf-8"), str(expected or "").encode("utf-8"))


def _host_parts(host):
    """A Host header as `(hostname, port-or-None)`: brackets stripped, the name case-folded, the port an int."""
    text = str(host or "").strip()
    if not text:
        return "", None
    if text.startswith("["):                          # an IPv6 literal: [::1]:17430
        end = text.find("]")
        if end < 0:
            return "", None
        name, rest = text[1:end], text[end + 1:]
        port = rest[1:] if rest.startswith(":") else ""
    else:
        name, _, port = text.partition(":")
    return name.strip().casefold(), (int(port) if port.isdigit() else None)


async def _reject(send, status, message, *, error):
    """Answer a refused request with one JSON body and no further processing."""
    body = json.dumps({"detail": {"error": error, "message": message}}).encode("utf-8")
    headers = [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode("ascii"))]
    if status == 401:
        headers.append((b"www-authenticate", b"Bearer"))
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


class RequestGuard:
    """The ASGI guard: who may talk (peer, Host, Origin) and what they must present (bearer token, JSON, client header).

    Audit-c1's H1 (2026-11-24): the loopback listener trusted every loopback request, so **any web page JR's browser
    opened** could `fetch()` a `text/plain` body into `/mcp` (a "simple request", so no preflight) and store a forged
    `coord_post` reading `principal: human`; after a DNS rebind it could also **read** `/status`, `/render/board` and
    `/artifacts/*`. The guard now refuses, in this order:

    1. **any request carrying an `Origin` header** — agents' `urllib` and `curl` send none, so an `Origin` means a
       browser, and a browser is never a legitimate caller of the plane;
    2. **a `Host` that is not this server** — `127.0.0.1[:port]`, `localhost[:port]`, the bound address and the
       configured bind host, with the port the connection actually arrived on (that is what stops DNS rebinding: a
       rebinding page reaches loopback but sends `Host: evil.example`);
    3. **a peer outside loopback and the Tailscale range** (`403`), then the bearer token for a tailnet peer (`401`);
    4. **`/mcp` without `Content-Type: application/json` and `X-Mu-Coord-Client`** (`403`) — the custom header is what
       forces a CORS preflight, so no cross-origin simple request can reach the JSON-RPC endpoint at all.

    Nothing else is trusted from a header: the peer address comes from the connection.
    """

    def __init__(self, app, token="", *, bind_host=""):
        self.app = app
        self.token = str(token or "")
        self.bind_host = str(bind_host or "").strip()

    def _allowed_host_names(self, scope):
        names = {"127.0.0.1", "localhost", "::1"}
        server = scope.get("server") or ()
        if server and server[0]:
            names.add(str(server[0]).strip("[]").casefold())
        if self.bind_host:
            names.add(_host_parts(self.bind_host)[0])
        return names

    def _host_is_ours(self, scope):
        server = scope.get("server") or ()
        expected_port = server[1] if len(server) > 1 else None
        name, port = _host_parts(header_value(scope, "host"))
        if not name or name not in self._allowed_host_names(scope):
            return False
        if expected_port is None:
            return port is None
        return port == int(expected_port)

    async def __call__(self, scope, receive, send):
        if scope.get("type") not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        if header_value(scope, "origin"):
            return await _reject(
                send, 403,
                "the request carries an Origin header, so it came from a web page and not from an agent; the plane "
                "accepts no browser request, whatever its method or body",
                error="Forbidden",
            )
        if not self._host_is_ours(scope):
            return await _reject(
                send, 421,
                f"the Host header {header_value(scope, 'host')!r} is not this server (127.0.0.1, localhost, the bound "
                f"address or {BIND_HOST_ENV}); a DNS-rebinding page reaches loopback but cannot forge the name",
                error="MisdirectedRequest",
            )
        address = caller_address(scope)
        network = address_scope(address)
        if network == "remote":
            return await _reject(
                send, 403,
                f"the caller {address or 'unknown'} is neither loopback nor in the Tailscale range 100.64.0.0/10; "
                f"reach the daemon through its loopback address or over the tailnet",
                error="Forbidden",
            )
        if network == "tailscale":
            if not self.token:
                return await _reject(
                    send, 401,
                    f"a non-loopback request needs a bearer token, but {TOKEN_ENV} is not set on this server; set it "
                    f"in .env so PC-2 can authenticate",
                    error="Unauthorized",
                )
            supplied = _bearer_token(scope)
            if not supplied or not _same_secret(supplied, self.token):
                return await _reject(
                    send, 401,
                    f"a non-loopback request needs Authorization: Bearer ${TOKEN_ENV}; the token sent was "
                    f"{'absent' if not supplied else 'wrong'}",
                    error="Unauthorized",
                )
        if str(scope.get("path") or "") == "/mcp":
            media_type = header_value(scope, "content-type").split(";")[0].strip().casefold()
            if media_type != "application/json":
                return await _reject(
                    send, 403,
                    "POST /mcp needs Content-Type: application/json; a text/plain body is a browser's simple request "
                    "and is never an MCP client",
                    error="Forbidden",
                )
            if not header_value(scope, CLIENT_HEADER):
                return await _reject(
                    send, 403,
                    f"POST /mcp needs the {CLIENT_HEADER} header (any value); it is not CORS-simple, so a web page "
                    f"cannot reach this endpoint without a preflight the server never grants",
                    error="Forbidden",
                )
        token = _REQUEST_DEADLINE.set(time.monotonic() + SERVER_BUSY_TIMEOUT_MS / 1000)
        try:
            return await self.app(scope, receive, send)
        finally:
            _REQUEST_DEADLINE.reset(token)


# The class's old name, kept because docs and earlier code call it "the address guard".
AddressGuard = RequestGuard


# ------------------------------------------------------------------------------------------------- the store ---

class StoreGuard:
    """Serialises every store call: one SQLite connection has one transaction at a time, whatever the threads."""

    def __init__(self, store):
        self.store = store
        self._lock = threading.RLock()
        self._busy_timeout_ms = store.conn.execute("PRAGMA busy_timeout").fetchone()[0]

    @staticmethod
    def projection_timeout(configured):
        deadline = _REQUEST_DEADLINE.get()
        return configured if deadline is None else max(0, min(configured, deadline - time.monotonic()))

    def __enter__(self):
        # AnyIO propagates the ASGI request context into the endpoint worker thread.
        deadline = _REQUEST_DEADLINE.get()
        if deadline is None:
            self._lock.acquire()
            return
        if not self._lock.acquire(timeout=max(0, deadline - time.monotonic())):
            raise DatabaseBusyError("coordination store is busy")
        try:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise DatabaseBusyError("coordination request expired waiting for the busy store")
            timeout_ms = min(self._busy_timeout_ms, int(remaining * 1000))
            self.store.conn.execute(f"PRAGMA busy_timeout = {timeout_ms}")
        except BaseException:
            self._lock.release()
            raise

    def __exit__(self, exc_type, exc, traceback):
        try:
            if _REQUEST_DEADLINE.get() is not None:
                self.store.conn.execute(f"PRAGMA busy_timeout = {self._busy_timeout_ms}")
        finally:
            self._lock.release()

    def run(self, function, *args, **kwargs):
        with self:
            return function(*args, **kwargs)

    def health(self):
        """`/health`: the database file, its journal mode, row counts and the daemon's uptime."""
        with self:
            connection = self.store.conn
            journal = connection.execute("PRAGMA journal_mode").fetchone()[0]
            counts = {
                table: connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in ("sessions", "leases", "tasks", "messages", "deliveries", "decisions", "artifacts",
                              "events")
            }
        return {"status": "ok", "mode": "http", "version": SERVER_VERSION, "db_path": str(self.store.db_path),
                "journal_mode": str(journal).lower(), "counts": counts}

    def events_after(self, seq, limit=EVENT_BATCH):
        """Events with `seq > after`, oldest first, as dicts; the SSE stream's one query."""
        with self._lock:
            rows = self.store.conn.execute(
                "SELECT * FROM events WHERE seq > ? ORDER BY seq LIMIT ?", (int(seq), int(limit))).fetchall()
            return [dict(row) for row in rows]

    def latest_event_seq(self):
        with self:
            row = self.store.conn.execute("SELECT COALESCE(MAX(seq), 0) FROM events").fetchone()
            return int(row[0] or 0)


# ----------------------------------------------------------------------------------------------- body models ---
# Pydantic models are the request schema: FastAPI answers 422 with the field that is wrong, so an agent with a typo in
# a body gets a pointed message rather than the store's generic "required and was empty".

class RegisterBody(BaseModel):
    label: str
    model: str
    agent_class: str
    role: str
    box: str
    pid: int | None = None
    harness: str | None = None
    conversation_id: str | None = None
    allow_reopen: bool = False


class HeartbeatBody(BaseModel):
    status: str | None = None


class SignoffBody(BaseModel):
    landed: str | None = None
    open_items: str | None = None
    summary: str = ""
    # The board bridge records the session's own verbatim SIGN-OFF first and then asks for the status flip alone, so
    # the plane never carries two differently-worded SIGN-OFFs for one session (audit-h W3-M2).
    record_message: bool = True
    project: bool = True
    board_max: int | None = None


class ClaimLeaseBody(BaseModel):
    resource_key: str
    holder_label: str
    box: str
    purpose: str
    ttl_seconds: int = 1800
    owner_pid: int | None = None
    lease_kind: str = "general"


class RenewLeaseBody(BaseModel):
    resource_key: str
    holder_label: str
    fencing_token: int
    ttl_seconds: int = 1800


class ReleaseLeaseBody(BaseModel):
    resource_key: str
    actor_label: str
    caller_box: str | None = None
    force: bool = False
    reason: str = ""


class CreateTaskBody(BaseModel):
    kind: str
    title: str
    assigned_role: str
    created_by: str
    trace_id: str | None = None
    files: list[str] | None = None
    branch_name: str | None = None
    report_path: str | None = None
    blocked_by: list[str] | None = None
    summary: str = ""
    state: str = "open"


class ClaimTaskBody(BaseModel):
    owner_label: str


class TransitionTaskBody(BaseModel):
    actor_label: str
    state: str
    branch_name: str | None = None
    commit_sha: str | None = None
    report_path: str | None = None
    summary: str | None = None


class PostMessageBody(BaseModel):
    sender_label: str
    sender_model: str
    kind: str
    summary: str
    topic: str = "general"
    to_labels: list[str] | None = None
    to_roles: list[str] | None = None
    reply_to: int | None = None
    trace_id: str | None = None
    artifact_path: str | None = None
    principal: str = "agent"
    # The dual-write bridge's floor: the highest `M-` the Markdown board already carries (audit-c1 M2). The store
    # raises the `messages` sequence to it inside the same transaction, so a lagging database cannot reissue one.
    board_max: int | None = None
    # Bridged `tools/agent_board_post.py` calls set `project=False` because they already hold `<board>.lock` and
    # write `AGENT_CONVERSATION.md` themselves. Direct callers default to True.
    project: bool = True


class AckBody(BaseModel):
    message_ids: list[int]


class PutArtifactBody(BaseModel):
    box: str
    content_text: str
    created_by: str
    rel_path: str | None = None
    content_type: str = "text/markdown"


class ProposeDecisionBody(BaseModel):
    title: str
    body: str
    proposed_by: str
    evidence: list[str] | None = None
    decision_id: int | None = None


class DecideDecisionBody(BaseModel):
    title: str
    body: str
    decided_by: str = "jr"
    principal: str = "human"
    evidence: list[str] | None = None
    decision_id: int | None = None


# ---------------------------------------------------------------------------------------------------- app ---

def create_app(*, store=None, db_path=None, token=None, started_at=None, jr_token=None, bind_host=None,
               board_path=None, projection_mode=None, projection_timeout=SERVER_BOARD_LOCK_TIMEOUT,
               busy_timeout_ms=SERVER_BUSY_TIMEOUT_MS):
    """Build the FastAPI app over `store` (or a store on `db_path`/`MU_COORD_DB`).

    `token` defaults to `$MU_COORD_TOKEN` at build time, and `jr_token` to `$MU_COORD_JR_TOKEN`: JR's secret is the
    server's own, read here and never sent to a client, so `principal='human'`, a decision, the `human` role and a
    human-authorised release or verdict need `X-Mu-JR-Token` matching it (audit-c1 M1). `bind_host` is the extra name a
    `Host` header may carry beside `127.0.0.1`/`localhost`. When the app opened the store it owns it; a store passed in
    belongs to the caller (a test, or an embedder) and is left open on shutdown.

    `board_path` defaults to `<main checkout>/AGENT_CONVERSATION.md` outside pytest ONLY when `db_path` matches the
    live default database, and `None` under pytest (`PYTEST_CURRENT_TEST` set) or for any scratch database.
    """
    owns_store = store is None
    if store is None:
        store = CoordStore(resolve_db_path(db_path), busy_timeout_ms=busy_timeout_ms)
    elif busy_timeout_ms is not None:
        cap_ms = max(0, int(busy_timeout_ms))
        row = store.conn.execute("PRAGMA busy_timeout").fetchone()
        current_ms = int(row[0]) if row is not None else cap_ms
        if current_ms > cap_ms:
            store.conn.execute(f"PRAGMA busy_timeout = {cap_ms}")
    guard = StoreGuard(store)
    resolved_board = resolve_board_path(board_path, db_path=store.db_path)

    def _project_env():
        env = dict(os.environ)
        if PROJECTION_ENV not in env:
            dotenv_mode = read_safe_dotenv(env=env).get(PROJECTION_ENV)
            if dotenv_mode is not None:
                env[PROJECTION_ENV] = dotenv_mode
        return env

    def _project(*, message=None, on_render_only=False):
        if resolved_board is None:
            return []
        env = _project_env()
        if on_render_only and resolve_projection_mode(explicit=projection_mode, env=env) != "render":
            return []
        return try_project_board(resolved_board, store=store, lock=guard, message=message,
                                 mode=projection_mode, env=env, timeout=guard.projection_timeout(projection_timeout))

    # `/mcp` is strictly for agents: never inherit the daemon's `os.environ` or `MU_COORD_JR_TOKEN` (audit-c1 N1).
    mcp_server = McpServer(CoordClient(
        store=store, lock=guard, env={}, jr_token="",
        board_path=(resolved_board if resolved_board is not None else False),
        projection_mode=(projection_mode if projection_mode is not None
                         else (lambda: _project_env().get(PROJECTION_ENV))),
        projection_timeout=lambda: guard.projection_timeout(projection_timeout),
    ))
    started = time.time() if started_at is None else float(started_at)
    auth_token = (token if token is not None else os.environ.get(TOKEN_ENV, "")).strip()
    jr_secret = (jr_token if jr_token is not None else os.environ.get(JR_TOKEN_ENV, "")).strip()
    bind = (bind_host if bind_host is not None else os.environ.get(BIND_HOST_ENV, "")).strip()

    def jr_ok(request):
        """True only for a request carrying JR's token; an unset server token authorises nobody."""
        supplied = request.headers.get(JR_TOKEN_HEADER, "")
        return bool(jr_secret) and bool(supplied) and _same_secret(supplied, jr_secret)

    app = FastAPI(title="mu-coord", version=SERVER_VERSION,
                  description="Project Mu's coordination plane (AGENT_COORDINATION_V2 §2.5).")
    app.state.coord_store = store
    app.state.coord_guard = guard
    app.state.coord_owns_store = owns_store
    app.state.coord_jr_token = jr_secret
    app.add_middleware(RequestGuard, token=auth_token, bind_host=bind)

    def busy_response(message):
        return JSONResponse(
            {"detail": {"error": "DatabaseBusy", "message": message}},
            status_code=503,
            headers={"Retry-After": "1"},
        )

    @app.exception_handler(CoordError)
    async def _coord_error(_request: Request, exc: CoordError):
        if isinstance(exc, DatabaseBusyError):
            return busy_response(str(exc))
        return JSONResponse({"detail": {"error": type(exc).__name__, "message": str(exc)}},
                            status_code=_status_for(exc))

    @app.exception_handler(sqlite3.OperationalError)
    async def _sqlite_operational_error(_request: Request, exc: sqlite3.OperationalError):
        if is_sqlite_busy(exc):
            return busy_response(f"coordination database is busy: {exc}")
        raise exc

    # -- health & status ------------------------------------------------------------------------------------

    @app.get("/health")
    def health():
        body = guard.health()
        body["uptime_seconds"] = round(time.time() - started, 3)
        return body

    @app.get("/status")
    def status():
        return guard.run(store.status_snapshot)

    @app.get("/render/board", response_class=PlainTextResponse)
    def render_board_endpoint():
        return guard.run(render_board, store)

    @app.get("/render/decisions", response_class=PlainTextResponse)
    def render_decisions_endpoint():
        return guard.run(render_decisions_md, store)

    # -- sessions -------------------------------------------------------------------------------------------

    @app.post("/sessions/register")
    def register_session(body: RegisterBody, request: Request):
        result = guard.run(store.register_session, body.label, body.model, body.agent_class, body.role, body.box,
                           pid=body.pid, harness=body.harness, conversation_id=body.conversation_id,
                           allow_reopen=body.allow_reopen, jr=jr_ok(request))
        _project(on_render_only=True)
        return result

    @app.post("/sessions/{label}/heartbeat")
    def heartbeat(label: str, request: Request, body: HeartbeatBody | None = None):
        result = guard.run(store.heartbeat, label, status=(body.status if body else None), jr=jr_ok(request))
        _project(on_render_only=True)
        return result

    @app.post("/sessions/{label}/signoff")
    def sign_off(label: str, request: Request, body: SignoffBody | None = None):
        body = body or SignoffBody()
        jr_auth = jr_ok(request)
        if body.project and body.record_message and resolved_board is not None:
            return commit_and_project(
                resolved_board,
                lambda floor: guard.run(
                    store.sign_off, label, landed=body.landed, open_items=body.open_items,
                    summary=body.summary, post_message=True, jr=jr_auth, board_max=floor,
                ),
                store=store,
                lock=guard,
                caller_board_max=body.board_max,
                mode=projection_mode,
                env=_project_env(),
                timeout=guard.projection_timeout(projection_timeout),
                project=True,
                extract_message=lambda res: res.get("message") if isinstance(res, dict) else None,
            )
        result = guard.run(store.sign_off, label, landed=body.landed, open_items=body.open_items,
                           summary=body.summary, post_message=body.record_message, jr=jr_auth,
                           board_max=body.board_max)
        if body.project:
            _project(on_render_only=True)
        return result

    # -- leases ---------------------------------------------------------------------------------------------

    @app.post("/leases/claim")
    def claim_lease(body: ClaimLeaseBody, request: Request):
        result = guard.run(store.claim_lease, body.resource_key, body.holder_label, body.box, body.purpose,
                           ttl_seconds=body.ttl_seconds, owner_pid=body.owner_pid, lease_kind=body.lease_kind,
                           jr=jr_ok(request))
        _project(on_render_only=True)
        return result

    @app.post("/leases/renew")
    def renew_lease(body: RenewLeaseBody, request: Request):
        result = guard.run(store.renew_lease, body.resource_key, body.holder_label, body.fencing_token,
                           ttl_seconds=body.ttl_seconds, jr=jr_ok(request))
        _project(on_render_only=True)
        return result

    @app.post("/leases/release")
    def release_lease(body: ReleaseLeaseBody, request: Request):
        result = guard.run(store.release_lease, body.resource_key, body.actor_label, caller_box=body.caller_box,
                           force=body.force, reason=body.reason, jr=jr_ok(request))
        _project(on_render_only=True)
        return result

    @app.get("/leases/verify")
    def verify_lease(resource_key: str, holder_label: str, fencing_token: int):
        verified = guard.run(store.verify_lease, resource_key, holder_label, fencing_token)
        return {"verified": bool(verified), "resource_key": resource_key, "holder_label": holder_label,
                "fencing_token": fencing_token}

    # -- tasks ----------------------------------------------------------------------------------------------

    @app.get("/tasks")
    def list_tasks(state: str | None = None, assigned_role: str | None = None, owner_label: str | None = None,
                   kind: str | None = None, trace_id: str | None = None, limit: int = 200):
        states = [part.strip() for part in state.split(",") if part.strip()] if state else None
        return guard.run(store.list_tasks, states=states, assigned_role=assigned_role, owner_label=owner_label,
                         kind=kind, trace_id=trace_id, limit=limit)

    @app.post("/tasks")
    def create_task(body: CreateTaskBody, request: Request):
        result = guard.run(store.create_task, body.kind, body.title, body.assigned_role, body.created_by,
                           trace_id=body.trace_id, files=body.files, branch_name=body.branch_name,
                           report_path=body.report_path, blocked_by=body.blocked_by, summary=body.summary,
                           state=body.state, jr=jr_ok(request))
        _project(on_render_only=True)
        return result

    @app.post("/tasks/{task_id}/claim")
    def claim_task(task_id: str, body: ClaimTaskBody, request: Request):
        result = guard.run(store.claim_task, task_id, body.owner_label, jr=jr_ok(request))
        _project(on_render_only=True)
        return result

    @app.post("/tasks/{task_id}/transition")
    def transition_task(task_id: str, body: TransitionTaskBody, request: Request):
        result = guard.run(store.transition_task, task_id, body.actor_label, body.state,
                           branch_name=body.branch_name, commit_sha=body.commit_sha, report_path=body.report_path,
                           summary=body.summary, jr=jr_ok(request))
        _project(on_render_only=True)
        return result

    # -- messages -------------------------------------------------------------------------------------------

    @app.post("/messages")
    def post_message(body: PostMessageBody, request: Request):
        jr_auth = jr_ok(request)
        return commit_and_project(
            resolved_board,
            lambda floor: guard.run(
                store.post_message, body.sender_label, body.sender_model, body.kind, body.summary,
                topic=body.topic, to_labels=body.to_labels, to_roles=body.to_roles,
                reply_to=body.reply_to, trace_id=body.trace_id, artifact_path=body.artifact_path,
                principal=body.principal, jr=jr_auth, board_max=floor,
            ),
            store=store,
            lock=guard,
            caller_board_max=body.board_max,
            mode=projection_mode,
            env=_project_env(),
            timeout=guard.projection_timeout(projection_timeout),
            project=body.project,
        )

    @app.get("/messages/{message_id}")
    def get_message(message_id: str):
        return guard.run(store.get_message, message_id)

    @app.get("/inbox/{label}")
    def get_inbox(label: str, include_acked: bool = False, topics: str | None = None, limit: int = 50):
        topic_list = [part.strip() for part in topics.split(",") if part.strip()] if topics else None
        return guard.run(store.get_inbox, label, include_acked=include_acked, topics=topic_list, limit=limit)

    @app.post("/inbox/{label}/ack")
    def ack_messages(label: str, body: AckBody, request: Request):
        # Audit-c1 P2 (M-2711): JR's inbox is ack-able only with his token, exactly like every other human act.
        return {"acked": guard.run(store.ack_messages, label, body.message_ids, jr=jr_ok(request)), "label": label}

    # -- artifacts ------------------------------------------------------------------------------------------

    @app.post("/artifacts")
    def put_artifact(body: PutArtifactBody, request: Request):
        return guard.run(store.put_artifact, body.box, body.content_text, body.created_by,
                         rel_path=body.rel_path, content_type=body.content_type, jr=jr_ok(request))

    @app.get("/artifacts/{artifact_id}")
    def get_artifact(artifact_id: str):
        return guard.run(store.get_artifact, artifact_id)

    # -- decisions ------------------------------------------------------------------------------------------

    @app.get("/decisions")
    def list_decisions(status: str | None = None, limit: int = 500):
        return guard.run(store.list_decisions, status=status, limit=limit)

    @app.post("/decisions/propose")
    def propose_decision(body: ProposeDecisionBody, request: Request):
        result = guard.run(store.propose_decision, body.title, body.body, body.proposed_by,
                           evidence=body.evidence, decision_id=body.decision_id, jr=jr_ok(request))
        _project(on_render_only=True)
        return result

    @app.post("/decisions/decide")
    def decide_decision(body: DecideDecisionBody, request: Request):
        # A decision is JR's act: without the token the store refuses, and the answer is a 403 naming the token.
        result = guard.run(store.record_decision, body.title, body.body, decided_by=body.decided_by,
                           principal=body.principal, decision_id=body.decision_id, evidence=body.evidence,
                           jr=jr_ok(request))
        _project(on_render_only=True)
        return result

    # -- MCP ------------------------------------------------------------------------------------------------

    @app.post("/mcp")
    async def mcp_endpoint(request: Request):
        """The MCP JSON-RPC endpoint: the same `McpServer` the stdio transport uses."""
        payload = await request.body()
        answer = await run_in_threadpool(mcp_server.handle_raw, payload)
        if answer is None:                                   # a notification, or a batch of only notifications
            return Response(status_code=202)
        return JSONResponse(answer)

    # -- event stream ---------------------------------------------------------------------------------------

    @app.get("/events/stream")
    async def events_stream(since: int | None = Query(None, description="last seq already seen; default: from now"),
                            limit: int | None = Query(None, ge=1, description="stop after this many events"),
                            timeout: float = Query(DEFAULT_STREAM_TIMEOUT, gt=0,
                                                   description="seconds before the stream closes itself")):
        """Server-sent events from the append-only `events` table, for live subscribers and a future wake broker."""
        start = guard.latest_event_seq() if since is None else int(since)

        async def generator():
            last = start
            sent = 0
            deadline = time.monotonic() + float(timeout)
            while True:
                for event in guard.events_after(last):
                    last = max(last, int(event["seq"]))
                    yield (f"id: {event['seq']}\nevent: {event.get('event_type') or 'event'}\n"
                           f"data: {json.dumps(event, default=str)}\n\n")
                    sent += 1
                    if limit is not None and sent >= limit:
                        yield "event: end\ndata: {}\n\n"
                        return
                if time.monotonic() >= deadline:
                    yield "event: timeout\ndata: {}\n\n"
                    return
                yield ": keepalive\n\n"
                await asyncio.sleep(EVENT_POLL_SECONDS)

        return StreamingResponse(generator(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    return app


# ------------------------------------------------------------------------------------------------- serving ---

def _bind_hosts(host, bind_host):
    """The listener addresses: loopback first, then `MU_COORD_BIND_HOST` when it is a different address."""
    hosts = [host or DEFAULT_HOST]
    extra = (bind_host or "").strip()
    if extra and extra not in hosts:
        hosts.append(extra)
    return hosts


def serve(*, app=None, host=DEFAULT_HOST, port=None, bind_host=None):
    """Run uvicorn on loopback plus (optionally) PC-1's Tailscale address, until interrupted.

    `MU_COORD_PORT` (default 17430) and `MU_COORD_BIND_HOST` fill in what the caller did not pass. Two listeners share
    one app and one store, and a shutdown of either asks the other to stop too, so Ctrl-C ends both rather than one.
    """
    import uvicorn

    app = app or create_app()
    port = int(port if port is not None else os.environ.get(PORT_ENV, DEFAULT_PORT))
    bind = bind_host if bind_host is not None else os.environ.get(BIND_HOST_ENV, "")
    # `proxy_headers=False` (audit-c1 L2): uvicorn otherwise trusts `X-Forwarded-For` from a loopback proxy, which
    # would let a header pick the peer the guard checks.
    configs = [uvicorn.Config(app, host=address, port=port, log_level="info", proxy_headers=False)
               for address in _bind_hosts(host, bind)]
    servers = [uvicorn.Server(config) for config in configs]

    async def run_all():
        tasks = [asyncio.create_task(server.serve()) for server in servers]

        async def watch():
            """Propagate a signal-driven shutdown from the listener that received it to the others."""
            while True:
                if any(server.should_exit for server in servers):
                    for server in servers:
                        server.should_exit = True
                    return
                await asyncio.sleep(0.2)

        await asyncio.gather(*tasks, watch())
        for task in tasks:
            if not task.done():
                task.cancel()

    asyncio.run(run_all())


def start_background_server(app, *, host=DEFAULT_HOST, port=0, log_level="warning"):
    """Run `app` under uvicorn in a daemon thread; returns `(server, thread, port)` with the port actually bound.

    Used by the tests and by anything that wants the plane in-process (port 0 picks a free one). Stop it with
    `server.should_exit = True` and join the thread.
    """
    import uvicorn

    config = uvicorn.Config(app, host=host, port=port, log_level=log_level, proxy_headers=False)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="mu-coord-server", daemon=True)
    thread.start()
    deadline = time.time() + 15
    while not server.started:
        if time.time() > deadline:
            raise RuntimeError(f"the mu_coord server on {host}:{port} did not start within 15 s")
        time.sleep(0.01)
    bound = server.servers[0].sockets[0].getsockname()[1]
    return server, thread, bound


if __name__ == "__main__":                                   # `python3 -m tools.mu_coord.server`
    serve()
