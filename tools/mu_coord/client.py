"""`CoordClient`: one way to call the coordination plane, whether it is local or over Tailscale.

The store (`store.CoordStore`) is a local SQLite handle, which is right for PC-1 and wrong for PC-2: two boxes each
opening their own `mu_coord.db` would be two coordinators, and the whole point of the plane is that there is one
(AGENT_COORDINATION_V2_PLAN §2.5, D2/D5). So every interface above the store — the MCP tools, the CLI, and the HTTP
server's own `/mcp` endpoint — talks through this class, which chooses its transport once, at construction:

- **`MU_COORD_URL` set** (PC-2, or any caller in daemon mode): every call is one JSON request to PC-1's daemon over
  Tailscale, carrying `Authorization: Bearer $MU_COORD_TOKEN` when a token is set. There are no third-party imports
  here (`urllib` only), because PC-2 must not need FastAPI to use the plane.
- **`MU_COORD_URL` unset**: the caller opens the local database through `CoordStore` — **but only on PC-1.**

**The anti-split-brain rule (D5).** A local SQLite fallback is permitted only on PC-1. When `MU_BOX=pc2` or
`MU_PILOT_MACHINE=pc2` or `MU_COORD_LOCAL_FALLBACK=0` is set and `MU_COORD_URL` is unset or unreachable, the client
refuses **before it opens anything**, so no database file is created, and fails with one plain line naming the fix.
A wrong token is a reachable daemon answering 401, not an outage: that raises and never falls back, because a silent
local copy is exactly the split brain the rule exists to prevent.

Errors from the HTTP transport are re-raised as the **same** `store.CoordError` subclasses the local store raises (the
server sends the exception's class name in its JSON body), so a caller written against `CoordStore` behaves the same
either way: a lease conflict is a `LeaseConflictError` over HTTP too, not a bare status code.
"""

from __future__ import annotations

import json
import os
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from tools.mu_coord.render import (
    DEFAULT_BOARD_LOCK_TIMEOUT,
    commit_and_project,
    projection_mode as resolve_projection_mode,
    render_board,
    render_decisions_md,
    try_project_board,
)
from tools.mu_coord.schema import TEST_RUN_ENV_VAR, main_checkout, resolve_board_path, resolve_db_path
from tools.mu_coord.store import (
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

# The two environment variables the client's transport hangs on, plus the three that decide whether a local
# database is allowed at all (D5). `MU_BOX` is the box's name; `MU_PILOT_MACHINE` is the pilot's older spelling of
# the same fact; `MU_COORD_LOCAL_FALLBACK=0` forbids a local file even on PC-1 (a caller that wants the daemon
# only, so a stopped daemon is an error rather than a second coordinator).
URL_ENV = "MU_COORD_URL"
TOKEN_ENV = "MU_COORD_TOKEN"
# JR's own secret, read from JR's environment only (never stored in `.env` and never printed; audit-c1 M1/N2):
# over HTTP it is sent as `X-Mu-JR-Token` and verified with `compare_digest` against the daemon's secret. Local
# SQLite mode is unauthenticated (no server secret to compare against), so any non-empty token sets `jr=True` unless
# the caller suppresses it with `jr_token=""` (which `/mcp` and `mcp-stdio` always do).
JR_TOKEN_ENV = "MU_COORD_JR_TOKEN"
JR_TOKEN_HEADER = "X-Mu-JR-Token"
# The custom header an HTTP `/mcp` caller sends; the server refuses a request without it (audit-c1 H1).
CLIENT_HEADER = "X-Mu-Coord-Client"
CLIENT_VALUE = "mu-coord/1.0"
BOX_ENV = "MU_BOX"
PILOT_BOX_ENV = "MU_PILOT_MACHINE"
LOCAL_FALLBACK_ENV = "MU_COORD_LOCAL_FALLBACK"

# The only `.env` keys `CoordClient` falls back to when `env=None` and unset in `os.environ`.
# `MU_COORD_JR_TOKEN`, `MU_COORD_DEFAULT_ROOT`, `MU_COORD_DB`, `MU_COORD_BOARD`, and unrelated app secrets
# (e.g. `EXAMPLE_API_KEY`) are deliberately excluded.
SAFE_DOTENV_KEYS = frozenset({
    BOX_ENV,
    URL_ENV,
    TOKEN_ENV,
    "MU_COORD_PROJECTION_MODE",
    LOCAL_FALLBACK_ENV,
})

PC2_TOKENS = frozenset({"pc2", "pc-2", "2"})
FALLBACK_OFF_TOKENS = frozenset({"0", "false", "off", "no"})
# Where PC-1's daemon answers from PC-2 (S9/M-2545): the message names it so the fix is one copy-paste away.
DEFAULT_REMOTE_URL = "http://100.82.39.8:17430"
DEFAULT_TIMEOUT = 10.0
# Proving the daemon answers uses the health endpoint and a shorter leash than a normal call: a client start-up
# should not hang for ten seconds on a laptop whose Tailscale is down.
PING_TIMEOUT = 3.0

# The HTTP status the server puts on each refusal, mapped back to the class the local store raises.
_ERROR_CLASSES = {
    cls.__name__: cls
    for cls in (NotFoundError, ValidationError, SessionSignedOffError, LeaseConflictError, FencingTokenError,
                TaskConflictError, TaskTransitionError, NotPermittedError, DatabaseBusyError)
}
_ERROR_CLASSES["DatabaseBusy"] = DatabaseBusyError


class TransportError(CoordError):
    """The daemon could not be reached at all (connection refused, DNS, timeout): an outage, not a refusal."""


class SplitBrainError(CoordError):
    """A local database was refused on a box that must use PC-1's daemon; no file was opened or created."""


# ----------------------------------------------------------------------------------------------------- policy ---

def local_fallback_allowed(env=None):
    """`(allowed, reason)` for opening a local database, from the D5 environment.

    A reason is returned only when the answer is no, and it is a complete sentence naming the setting that decided
    it, because it ends up in one plain error line for a person on PC-2.
    """
    env = os.environ if env is None else env
    box = (env.get(BOX_ENV) or "").strip().casefold()
    pilot = (env.get(PILOT_BOX_ENV) or "").strip().casefold()
    fallback = (env.get(LOCAL_FALLBACK_ENV) or "").strip().casefold()
    if box in PC2_TOKENS:
        return False, (f"{BOX_ENV}={env.get(BOX_ENV)} names PC-2, which must not keep its own coordination database")
    if pilot in PC2_TOKENS:
        return False, (f"{PILOT_BOX_ENV}={env.get(PILOT_BOX_ENV)} names PC-2, which must not keep its own "
                       f"coordination database")
    if fallback in FALLBACK_OFF_TOKENS:
        return False, f"{LOCAL_FALLBACK_ENV}={env.get(LOCAL_FALLBACK_ENV)} forbids a local coordination database"
    return True, ""


def _split_brain_message(reason):
    """One plain line: what was refused, why, and the exact fix."""
    return (f"refusing a local mu_coord database: {reason}. Set {URL_ENV}={DEFAULT_REMOTE_URL} (PC-1's daemon over "
            f"Tailscale) so both boxes share one coordinator; a local file here would split the board in two.")


def _normalise_url(value):
    """`host:port` gets an `http://` scheme; a trailing slash is dropped so path joining stays simple."""
    text = str(value or "").strip()
    if not text:
        return ""
    if "://" not in text:
        text = f"http://{text}"
    return text.rstrip("/")


def _token_from(env, token):
    return (token if token is not None else (env.get(TOKEN_ENV) or "")).strip()


def _jr_token_from(env, token):
    return (token if token is not None else (env.get(JR_TOKEN_ENV) or "")).strip()


def _parse_dotenv_value(raw_value):
    """Parse one `.env` value, stripping trailing `# comment` outside quotes while preserving `#` inside quotes."""
    val = raw_value.strip()
    if not val:
        return ""
    if val[0] in ('"', "'"):
        quote = val[0]
        chars = []
        i = 1
        while i < len(val):
            ch = val[i]
            if quote == '"' and ch == "\\" and i + 1 < len(val) and val[i + 1] in ('"', "\\", "#"):
                chars.append(val[i + 1])
                i += 2
                continue
            if ch == quote:
                rest = val[i + 1 :].strip()
                if not rest or rest.startswith("#"):
                    return "".join(chars)
                return val
            chars.append(ch)
            i += 1
        return val
    if val.startswith("#"):
        return ""
    return re.split(r"\s+#", val, maxsplit=1)[0].strip()


def read_safe_dotenv(env_file=None, *, env=None):
    """Read only `SAFE_DOTENV_KEYS` from `<main checkout>/.env` (or `env_file`), failing soft on errors.

    Under pytest (`PYTEST_CURRENT_TEST` set), the repo's real `.env` is NOT read automatically unless `env_file` is
    passed explicitly, so PC-1's live `.env` cannot pollute unit tests. `MU_COORD_JR_TOKEN` is never read.
    """
    env_map = os.environ if env is None else env
    if env_file is None:
        if env_map.get(TEST_RUN_ENV_VAR) or os.environ.get(TEST_RUN_ENV_VAR):
            return {}
        root = main_checkout() or Path(__file__).resolve().parents[2]
        path = root / ".env"
    else:
        path = Path(env_file)
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return {}
    parsed = {}
    for line in raw.splitlines():
        text = line.rstrip("\r").strip()
        if not text or text.startswith("#") or "=" not in text:
            continue
        key, _, value = text.partition("=")
        key = key.strip()
        if key not in SAFE_DOTENV_KEYS:
            continue
        parsed[key] = _parse_dotenv_value(value)
    return parsed


def _build_env(env=None, env_file=None):
    """Process environment (`os.environ` + safe `.env` fallback) when `env is None`, else the explicit `env` verbatim."""
    if env is not None:
        return dict(env)
    merged = dict(os.environ)
    for key, value in read_safe_dotenv(env_file=env_file, env=merged).items():
        if key not in merged:
            merged[key] = value
    return merged


# ---------------------------------------------------------------------------------------------------- client ---

class CoordClient:
    """Calls the coordination plane over HTTP (`MU_COORD_URL`) or on the local store (PC-1 only).

    Constructing the client decides the transport and, in HTTP mode, proves the daemon answers once (`GET /health`)
    so a misconfigured PC-2 fails at start-up with one line instead of on its first post. `store=` (with an optional
    `lock=`) embeds an existing local store instead — the HTTP server does that for its `/mcp` endpoint, so one
    SQLite connection is shared under one lock rather than opened twice.
    """

    def __init__(self, *, url=None, token=None, db_path=None, env=None, store=None, lock=None, timeout=None,
                 create=True, jr_token=None, env_file=None, board_path=None, projection_mode=None,
                 projection_timeout=None):
        self._env_arg = env
        self._env_file = env_file
        self.env = _build_env(env, env_file=env_file)
        self.timeout = float(timeout or DEFAULT_TIMEOUT)
        self.create = bool(create)
        self.warning = ""
        self.mode = "local"
        self.base_url = ""
        effective_db = store.db_path if store is not None else resolve_db_path(db_path, env=self.env)
        self.board_path = resolve_board_path(board_path, env=self.env, db_path=effective_db)
        self.projection_mode = projection_mode
        self.projection_timeout = (
            DEFAULT_BOARD_LOCK_TIMEOUT if projection_timeout is None else projection_timeout
        )
        self.token = _token_from(self.env, token)
        # JR's authority when this process holds it: sent over HTTP as `X-Mu-JR-Token` (verified by the daemon), or
        # `jr=bool(self.jr_token)` in unauthenticated local mode. `/mcp` and `mcp-stdio` pass `jr_token=""`.
        self.jr_token = _jr_token_from(self.env, jr_token)
        self._lock = lock if lock is not None else threading.RLock()
        self._store = None
        self._owns_store = False

        if store is not None:                                   # in-process embedding: the caller owns the store
            self._store = store
            self.base_url = ""
            self.mode = "local"
            return

        stated_url = _normalise_url(url if url is not None else self.env.get(URL_ENV))
        if stated_url:
            self.base_url = stated_url
            try:
                self._probe()
            except TransportError as exc:
                allowed, reason = local_fallback_allowed(self.env)
                if not allowed:
                    raise SplitBrainError(_split_brain_message(f"{stated_url} did not answer ({exc}) and "
                                                               f"{reason}")) from None
                self._open_local(db_path)
                self.warning = (f"{URL_ENV}={stated_url} did not answer ({exc}); using the local database "
                                f"{self._store.db_path}")
            else:
                self.mode = "http"
            return

        allowed, reason = local_fallback_allowed(self.env)
        if not allowed:
            raise SplitBrainError(_split_brain_message(f"{URL_ENV} is not set and {reason}"))
        self._open_local(db_path)

    # -- plumbing ---------------------------------------------------------------------------------------------

    def _open_local(self, db_path):
        path = Path(db_path) if db_path else resolve_db_path(env=self.env)
        # A READ must not create the database (2026-11-24): `CoordStore` creates the file and its directory, and the
        # mere existence of `data/coord/mu_coord.db` switches `agent_board_post.py`'s dual-write bridge on for every
        # session on PC-1. So the read-only subcommands pass `create=False` and get one plain line instead of a new,
        # unseeded live database; the daemon and `migrate_board.py` are what create it.
        if not self.create and not path.is_file():
            raise CoordError(f"no coordination database at {path}; start the daemon (tools/coord_daemon.sh) or run "
                             f"python3 -m tools.mu_coord.migrate_board, or pass --db")
        self._store = CoordStore(path)
        self._owns_store = True
        self.mode = "local"

    def _probe(self):
        """`GET /health`: proves the daemon answers. A 401 is a wrong token, not an outage, so it raises for real."""
        self._request("GET", "/health", timeout=min(self.timeout, PING_TIMEOUT))

    def close(self):
        """Close a store this client opened; an embedded store belongs to the caller and is left open."""
        if self._store is not None and self._owns_store:
            self._store.close()
            self._owns_store = False

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.close()
        return False

    def _request(self, method, path, *, params=None, body=None, raw=False, timeout=None):
        """One HTTP call; `raw` returns the body text (the Markdown renders), otherwise the decoded JSON."""
        url = f"{self.base_url}{path}"
        if params:
            clean = {name: value for name, value in params.items() if value is not None}
            if clean:
                url = f"{url}?{urllib.parse.urlencode(clean, doseq=True)}"
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = urllib.request.Request(url, data=data, method=method)
        if data is not None:
            request.add_header("Content-Type", "application/json")
        request.add_header(CLIENT_HEADER, CLIENT_VALUE)
        if self.token:
            request.add_header("Authorization", f"Bearer {self.token}")
        if self.jr_token:
            request.add_header(JR_TOKEN_HEADER, self.jr_token)
        try:
            with urllib.request.urlopen(request, timeout=timeout or self.timeout) as response:
                text = response.read().decode("utf-8", "replace")
                status = response.status
        except urllib.error.HTTPError as exc:
            self._raise_http(exc.code, exc.read().decode("utf-8", "replace"))
            raise                                            # unreachable: _raise_http always raises
        except (urllib.error.URLError, OSError) as exc:
            raise TransportError(f"{url}: {getattr(exc, 'reason', exc)}") from None
        if status == 204 or not text.strip():
            return None if not raw else ""
        if raw:
            return text
        try:
            return json.loads(text)
        except ValueError:
            raise CoordError(f"{url} answered with something that is not JSON: {text[:200]!r}") from None

    @staticmethod
    def _raise_http(status, text):
        """Turn a refusal into the store's own exception class, so both transports behave alike."""
        name, message = "", ""
        try:
            payload = json.loads(text)
        except ValueError:
            payload = None
        if isinstance(payload, dict):
            detail = payload.get("detail")
            if isinstance(detail, dict):
                name = str(detail.get("error") or "")
                message = str(detail.get("message") or "")
            elif isinstance(detail, str):
                message = detail
            elif detail is None:
                message = str(payload.get("message") or "")
        message = message or f"the daemon answered HTTP {status}"
        error_class = _ERROR_CLASSES.get(name)
        if error_class is not None:
            raise error_class(message)
        if status == 404:
            raise NotFoundError(message)
        if status == 403:
            raise NotPermittedError(message)
        if status == 409:
            raise CoordError(message)                        # a conflict whose class the server did not name
        if status in (400, 422):
            raise ValidationError(message)
        if status == 401:
            raise CoordError(f"the daemon rejected this caller: {message}. Check {TOKEN_ENV} matches PC-1's")
        if status == 503:
            raise DatabaseBusyError(message)
        raise CoordError(message)

    def _local(self, name, *args, **kwargs):
        """Call a `CoordStore` method through the shared lock; the store is one connection, not a thread pool."""
        with self._lock:
            return getattr(self._store, name)(*args, **kwargs)

    def _effective_projection_mode(self):
        explicit = self.projection_mode() if callable(self.projection_mode) else self.projection_mode
        return explicit

    def _projection_env(self):
        """The environment for projection decisions, re-reading `.env` per write when `env` was not explicit.

        A long-lived local writer (PC-1's `mu_coord mcp-stdio` servers) used to snapshot `.env` once at start, so a
        `MU_COORD_PROJECTION_MODE` flip on disk never reached it (audit-c5 M-5387 M1). When the caller passed no
        explicit `env`, rebuild the safe-os.environ-plus-`.env` view each time; an explicit `env` (the server's
        `/mcp` `env={}`, tests) stays fixed and keeps ignoring `.env`.
        """
        if self._env_arg is not None:
            return self.env
        return _build_env(None, env_file=self._env_file)

    def _project_after_write(self, *, message=None, on_render_only=False):
        """Project a local write to `self.board_path` when configured; fail-soft and never raises."""
        if self.mode != "local" or self.board_path is None or self._store is None:
            return []
        env = self._projection_env()
        explicit = self._effective_projection_mode()
        if on_render_only and resolve_projection_mode(explicit=explicit, env=env) != "render":
            return []
        return try_project_board(self.board_path, store=self._store, lock=self._lock, message=message,
                                 mode=explicit, env=env, timeout=self.projection_timeout)

    # -- sessions ---------------------------------------------------------------------------------------------

    def register_session(self, label, model, agent_class, role, box, pid=None, harness=None, conversation_id=None,
                         *, allow_reopen=False):
        """Register (or refresh) a session; a signed-off label needs `allow_reopen=True`."""
        if self.mode == "local":
            result = self._local("register_session", label, model, agent_class, role, box, pid=pid, harness=harness,
                                 conversation_id=conversation_id, allow_reopen=allow_reopen, jr=bool(self.jr_token))
            self._project_after_write(on_render_only=True)
            return result
        return self._request("POST", "/sessions/register", body={
            "label": label, "model": model, "agent_class": agent_class, "role": role, "box": box, "pid": pid,
            "harness": harness, "conversation_id": conversation_id, "allow_reopen": allow_reopen,
        })

    def heartbeat(self, label, *, status=None):
        """Refresh a heartbeat (and its leases); `status` switches active ↔ paused."""
        if self.mode == "local":
            result = self._local("heartbeat", label, status=status, jr=bool(self.jr_token))
            self._project_after_write(on_render_only=True)
            return result
        return self._request("POST", f"/sessions/{urllib.parse.quote(label, safe='')}/heartbeat",
                             body={"status": status})

    def sign_off(self, label, *, landed=None, open_items=None, summary="", record_message=True, project=True,
                 board_max=None):
        """Sign a session off: status, leases, own QUESTIONs and the SIGN-OFF message, atomically.

        `record_message=False` flips the status without posting a second SIGN-OFF, which is what the board bridge asks
        for after it has recorded the session's own verbatim message (audit-h W3-M2).
        """
        if self.mode == "local":
            if project and record_message and self.board_path is not None:
                return commit_and_project(
                    self.board_path,
                    lambda floor: self._local(
                        "sign_off", label, landed=landed, open_items=open_items, summary=summary,
                        post_message=True, jr=bool(self.jr_token), board_max=floor,
                    ),
                    store=self._store,
                    lock=self._lock,
                    caller_board_max=board_max,
                    mode=self._effective_projection_mode(),
                    env=self._projection_env(),
                    timeout=self.projection_timeout,
                    project=True,
                    extract_message=lambda res: res.get("message") if isinstance(res, dict) else None,
                )
            result = self._local("sign_off", label, landed=landed, open_items=open_items, summary=summary,
                                 post_message=record_message, jr=bool(self.jr_token), board_max=board_max)
            if project:
                self._project_after_write(on_render_only=True)
            return result
        return self._request("POST", f"/sessions/{urllib.parse.quote(label, safe='')}/signoff",
                             body={"landed": landed, "open_items": open_items, "summary": summary,
                                   "record_message": record_message, "project": bool(project),
                                   "board_max": board_max})

    # -- leases -----------------------------------------------------------------------------------------------

    def claim_lease(self, resource_key, holder_label, box, purpose, *, ttl_seconds=1800, owner_pid=None,
                    lease_kind="general"):
        """Claim a resource, or renew it when the same holder already has it; a live other holder is a conflict."""
        if self.mode == "local":
            result = self._local("claim_lease", resource_key, holder_label, box, purpose, ttl_seconds=ttl_seconds,
                                 owner_pid=owner_pid, lease_kind=lease_kind, jr=bool(self.jr_token))
            self._project_after_write(on_render_only=True)
            return result
        return self._request("POST", "/leases/claim", body={
            "resource_key": resource_key, "holder_label": holder_label, "box": box, "purpose": purpose,
            "ttl_seconds": ttl_seconds, "owner_pid": owner_pid, "lease_kind": lease_kind,
        })

    def renew_lease(self, resource_key, holder_label, fencing_token, *, ttl_seconds=1800):
        """Extend a lease whose fencing token is still current; a stale token is refused."""
        if self.mode == "local":
            result = self._local("renew_lease", resource_key, holder_label, fencing_token, ttl_seconds=ttl_seconds,
                                 jr=bool(self.jr_token))
            self._project_after_write(on_render_only=True)
            return result
        return self._request("POST", "/leases/renew", body={
            "resource_key": resource_key, "holder_label": holder_label, "fencing_token": fencing_token,
            "ttl_seconds": ttl_seconds,
        })

    def release_lease(self, resource_key, actor_label, *, caller_box=None, force=False, reason=""):
        """Release a lease: its holder always; an orchestrator or the human in the cases the store allows."""
        if self.mode == "local":
            result = self._local("release_lease", resource_key, actor_label, caller_box=caller_box, force=force,
                                 reason=reason, jr=bool(self.jr_token))
            self._project_after_write(on_render_only=True)
            return result
        return self._request("POST", "/leases/release", body={
            "resource_key": resource_key, "actor_label": actor_label, "caller_box": caller_box, "force": force,
            "reason": reason,
        })

    def verify_lease(self, resource_key, holder_label, fencing_token):
        """True when that holder still holds that fencing token on a live lease."""
        if self.mode == "local":
            return bool(self._local("verify_lease", resource_key, holder_label, fencing_token))
        answer = self._request("GET", "/leases/verify", params={
            "resource_key": resource_key, "holder_label": holder_label, "fencing_token": fencing_token,
        })
        return bool((answer or {}).get("verified"))

    # -- tasks ------------------------------------------------------------------------------------------------

    def list_tasks(self, *, states=None, assigned_role=None, owner_label=None, kind=None, trace_id=None, limit=200):
        """Tasks filtered by state/role/owner/kind/trace, newest first."""
        if self.mode == "local":
            return self._local("list_tasks", states=states, assigned_role=assigned_role, owner_label=owner_label,
                               kind=kind, trace_id=trace_id, limit=limit)
        state_param = None
        if states:
            state_param = states if isinstance(states, str) else ",".join(states)
        return self._request("GET", "/tasks", params={
            "state": state_param, "assigned_role": assigned_role, "owner_label": owner_label, "kind": kind,
            "trace_id": trace_id, "limit": limit,
        })

    def create_task(self, kind, title, assigned_role, created_by, *, trace_id=None, files=None, branch_name=None,
                    report_path=None, blocked_by=None, summary="", state="open"):
        """Create an open task with a monotonic `T-NNNN` id."""
        if self.mode == "local":
            result = self._local("create_task", kind, title, assigned_role, created_by, trace_id=trace_id, files=files,
                                 branch_name=branch_name, report_path=report_path, blocked_by=blocked_by,
                                 summary=summary, state=state, jr=bool(self.jr_token))
            self._project_after_write(on_render_only=True)
            return result
        return self._request("POST", "/tasks", body={
            "kind": kind, "title": title, "assigned_role": assigned_role, "created_by": created_by,
            "trace_id": trace_id, "files": files, "branch_name": branch_name, "report_path": report_path,
            "blocked_by": blocked_by, "summary": summary, "state": state,
        })

    def claim_task(self, task_id, owner_label):
        """Claim a task atomically (open|partial, blockers closed); one of N competing callers wins."""
        if self.mode == "local":
            result = self._local("claim_task", task_id, owner_label, jr=bool(self.jr_token))
            self._project_after_write(on_render_only=True)
            return result
        return self._request("POST", f"/tasks/{urllib.parse.quote(task_id, safe='')}/claim",
                             body={"owner_label": owner_label})

    def transition_task(self, task_id, actor_label, new_state, *, branch_name=None, commit_sha=None,
                        report_path=None, summary=None):
        """Move a task to `new_state`, enforcing the lifecycle and the audit-verdict rule."""
        if self.mode == "local":
            result = self._local("transition_task", task_id, actor_label, new_state, branch_name=branch_name,
                                 commit_sha=commit_sha, report_path=report_path, summary=summary,
                                 jr=bool(self.jr_token))
            self._project_after_write(on_render_only=True)
            return result
        return self._request("POST", f"/tasks/{urllib.parse.quote(task_id, safe='')}/transition", body={
            "actor_label": actor_label, "state": new_state, "branch_name": branch_name,
            "commit_sha": commit_sha, "report_path": report_path, "summary": summary,
        })

    # -- messages ---------------------------------------------------------------------------------------------

    def post_message(self, sender_label, sender_model, kind, summary, *, topic="general", to_labels=None,
                     to_roles=None, reply_to=None, trace_id=None, artifact_path=None, principal="agent",
                     board_max=None, project=True):
        """Post a message; the reply carries its deliveries (pending or DLQ with a reason) and any warnings.

        `board_max` is the Markdown board's highest number: the server raises the `messages` sequence to it in the same
        transaction, so the `M-` it answers with is strictly above the board (audit-c1 M2/R3). `project=False` opts out
        of projecting onto `AGENT_CONVERSATION.md` (used by `tools/agent_board_post.py`, which already holds the lock).
        """
        if self.mode == "local":
            return commit_and_project(
                self.board_path,
                lambda floor: self._local(
                    "post_message", sender_label, sender_model, kind, summary, topic=topic,
                    to_labels=to_labels, to_roles=to_roles, reply_to=reply_to, trace_id=trace_id,
                    artifact_path=artifact_path, principal=principal, jr=bool(self.jr_token),
                    board_max=floor,
                ),
                store=self._store,
                lock=self._lock,
                caller_board_max=board_max,
                mode=self._effective_projection_mode(),
                env=self._projection_env(),
                timeout=self.projection_timeout,
                project=bool(project),
            )
        return self._request("POST", "/messages", body={
            "sender_label": sender_label, "sender_model": sender_model, "kind": kind, "summary": summary,
            "topic": topic, "to_labels": to_labels, "to_roles": to_roles, "reply_to": reply_to,
            "trace_id": trace_id, "artifact_path": artifact_path, "principal": principal, "board_max": board_max,
            "project": bool(project),
        })

    def get_message(self, message_id):
        """Read a message, including its body when stored."""
        if self.mode == "local":
            return self._local("get_message", message_id)
        return self._request("GET", f"/messages/{urllib.parse.quote(str(message_id), safe='')}")

    def get_inbox(self, label, *, include_acked=False, topics=None, limit=50):
        """The label's unread messages plus its own dead-letter notices."""
        if self.mode == "local":
            return self._local("get_inbox", label, include_acked=include_acked, topics=topics, limit=limit)
        return self._request("GET", f"/inbox/{urllib.parse.quote(label, safe='')}", params={
            "include_acked": include_acked,
            "topics": ",".join(topics) if topics else None,
            "limit": limit,
        })

    def ack_messages(self, label, message_ids):
        """Acknowledge pending deliveries; returns how many changed.

        Audit-c1 P2 (M-2711): the local path passes the caller's JR authority (`jr=bool(self.jr_token)`, false for the
        MCP surface), and the HTTP path carries `X-Mu-JR-Token` when it has one so the server's `jr_ok(request)` decides.
        """
        if self.mode == "local":
            return int(self._local("ack_messages", label, message_ids, jr=bool(self.jr_token)))
        answer = self._request("POST", f"/inbox/{urllib.parse.quote(label, safe='')}/ack",
                               body={"message_ids": list(message_ids)})
        return int((answer or {}).get("acked", 0))

    # -- artifacts --------------------------------------------------------------------------------------------

    def put_artifact(self, box, content_text, created_by, *, rel_path=None, content_type="text/markdown"):
        """Store a ≤128 KiB UTF-8 text brief/receipt for the other box to read without `scp`."""
        if self.mode == "local":
            return self._local("put_artifact", box, content_text, created_by, rel_path=rel_path,
                               content_type=content_type, jr=bool(self.jr_token))
        return self._request("POST", "/artifacts", body={
            "box": box, "content_text": content_text, "created_by": created_by, "rel_path": rel_path,
            "content_type": content_type,
        })

    def get_artifact(self, artifact_id):
        """Read a stored artifact, content included."""
        if self.mode == "local":
            return self._local("get_artifact", artifact_id)
        return self._request("GET", f"/artifacts/{urllib.parse.quote(artifact_id, safe='')}")

    # -- decisions --------------------------------------------------------------------------------------------

    def list_decisions(self, *, status=None, limit=500):
        """Decisions by status (or all), oldest number first."""
        if self.mode == "local":
            return self._local("list_decisions", status=status, limit=limit)
        return self._request("GET", "/decisions", params={"status": status, "limit": limit})

    def propose_decision(self, title, body, proposed_by, *, evidence=None, decision_id=None):
        """Record an agent's proposal; only the human can make it a decision."""
        if self.mode == "local":
            result = self._local("propose_decision", title, body, proposed_by, evidence=evidence,
                                 decision_id=decision_id, jr=bool(self.jr_token))
            self._project_after_write(on_render_only=True)
            return result
        return self._request("POST", "/decisions/propose", body={
            "title": title, "body": body, "proposed_by": proposed_by, "evidence": evidence,
            "decision_id": decision_id,
        })

    def record_decision(self, title, body, *, decided_by="jr", principal="human", decision_id=None, evidence=None):
        """Record JR's decision; only JR's own token authorises it, and any other principal is refused."""
        if self.mode == "local":
            result = self._local("record_decision", title, body, decided_by=decided_by, principal=principal,
                                 decision_id=decision_id, evidence=evidence, jr=bool(self.jr_token))
            self._project_after_write(on_render_only=True)
            return result
        return self._request("POST", "/decisions/decide", body={
            "title": title, "body": body, "decided_by": decided_by, "principal": principal,
            "decision_id": decision_id, "evidence": evidence,
        })

    # -- whole-plane reads ------------------------------------------------------------------------------------

    def status(self):
        """The `status_snapshot()` dict: sessions, live leases, open work, open decisions, recent messages."""
        if self.mode == "local":
            return self._local("status_snapshot")
        return self._request("GET", "/status")

    def board(self):
        """The compact read-only board projection as Markdown."""
        if self.mode == "local":
            with self._lock:
                return render_board(self._store)
        return self._request("GET", "/render/board", raw=True)

    def decisions_md(self):
        """The canonical decisions export as Markdown."""
        if self.mode == "local":
            with self._lock:
                return render_decisions_md(self._store)
        return self._request("GET", "/render/decisions", raw=True)

    def health(self):
        """The daemon's `/health` body, or the local equivalent: DB path, journal mode, counts, uptime."""
        if self.mode == "http":
            return self._request("GET", "/health")
        with self._lock:
            conn = self._store.conn
            journal = conn.execute("PRAGMA journal_mode").fetchone()[0]
            counts = {
                table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in ("sessions", "leases", "tasks", "messages", "deliveries", "decisions", "artifacts",
                              "events")
            }
            return {"status": "ok", "mode": "local", "db_path": str(self._store.db_path),
                    "journal_mode": str(journal).lower(), "counts": counts, "uptime_seconds": 0}
