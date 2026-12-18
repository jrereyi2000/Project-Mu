"""A zero-dependency MCP server for the coordination plane: JSON-RPC 2.0 over stdio and over HTTP.

Every harness Project Mu runs can speak MCP, but the Python `mcp` package is **not installed** in the project venv
(§0 S7), and adding a dependency to reach one's own SQLite file would be a poor trade: PC-2 runs Python 3.12 with the
same requirements, and Wave 2 must not change `requirements.txt`. So this module implements the slice of the Model
Context Protocol the plane needs, in the standard library plus the client — no `mcp`, no FastAPI, no uvicorn — and the
same code answers two transports:

- **stdio**, for a harness that launches a server as a child: `python3 -m tools.mu_coord mcp-stdio`, one JSON-RPC
  request or notification per line, one JSON-RPC response per line (a notification gets no line).
- **HTTP**, for a remote client: `POST /mcp` on the FastAPI daemon (`server.py`) hands the body to the same
  `McpServer.handle_raw`, so PC-2 and PC-1 see identical tools and resources.

The contract is the plan's (§2.5): **14 tools** (`coord_register` … `coord_get_artifact`) and **5 resources**
(`coord://status`, `coord://board`, `coord://leases`, `coord://tasks/open`, `coord://decisions/open`), with
`initialize` negotiating `2025-03-26` or `2024-11-05`. Two behaviours are deliberate and tested:

- **Invalid arguments are a JSON-RPC error, never a crash.** A missing required argument, a wrong type, an out-of-range
  number, an unknown property value or an unknown tool answers `-32602` with the reason, and the loop keeps reading.
- **A refusal inside a tool is `isError: true`, not an exception.** A lease conflict or an unknown artifact is a normal
  answer a model can read and act on, so it comes back as tool content; only a malformed *request* is `-32602`.

Tools go through `CoordClient`, so the same server works on PC-1 (local database) and on PC-2 (`MU_COORD_URL` over
Tailscale) without a second implementation.
"""

from __future__ import annotations

import json
import sqlite3
import sys

from tools.mu_coord.client import CoordClient
from tools.mu_coord.store import CoordError, DatabaseBusyError, is_sqlite_busy

SERVER_NAME = "mu-coord"
SERVER_VERSION = "1.0.0"
SUPPORTED_PROTOCOL_VERSIONS = ("2025-03-26", "2024-11-05")
LATEST_PROTOCOL_VERSION = SUPPORTED_PROTOCOL_VERSIONS[0]

# JSON-RPC 2.0's five standard codes; the two it defines for us are the ones a model can act on.
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603


class JsonRpcError(Exception):
    """A JSON-RPC error to return as-is: `code` and one plain `message`."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


# ---------------------------------------------------------------------------------------------------- schemas ---
# A deliberately small JSON-Schema subset: object properties with a scalar/array type, `required`, `enum`,
# `minimum`/`maximum`, and `items` for a string or integer array. That is all this server's tools need, and a
# hand-written validator keeps the module dependency-free.

def _prop(kind, description, **extra):
    schema = {"type": kind, "description": description}
    schema.update(extra)
    return schema


_STRING = "string"
_INTEGER = "integer"
_BOOLEAN = "boolean"
_ARRAY = "array"
_STRING_ARRAY = {"type": _ARRAY, "items": {"type": _STRING}}
_INTEGER_ARRAY = {"type": _ARRAY, "items": {"type": _INTEGER}}

_TOOL_SPECS = [
    {
        "name": "coord_register",
        "description": "Register (or refresh) this session on the coordination plane before it claims or posts. A "
                       "label that already signed off is refused unless allow_reopen is true.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "label": _prop(_STRING, "kebab-case session label, e.g. builder-110"),
                "model": _prop(_STRING, "exact model id, e.g. deepseek-v4.1-flash"),
                "agent_class": _prop(_STRING, "model class", enum=["deepseek", "opus", "codex", "argon", "hydrogen",
                                                                   "neon", "argon2", "hydrogen2", "neon2", "muse",
                                                                   "kimi", "qwen", "minimax", "glm53", "unknown"]),
                # No "human": the human role may close an audit task or force a lease, so an MCP caller may never
                # claim it (audit-c1 M1 / audit-h W3-M3). JR's own authority arrives only through the server's
                # MU_COORD_JR_TOKEN, never through a tool argument.
                "role": _prop(_STRING, "the work this session does",
                              enum=["builder", "auditor", "orchestrator", "pc_driver", "researcher",
                                    "pc1", "pc2"]),
                "box": _prop(_STRING, "the machine", enum=["pc1", "pc2"]),
                "pid": _prop(_INTEGER, "local OS process id (optional)"),
                "harness": _prop(_STRING, "claude | opencode | codex | agy | agy2 | human (optional)"),
                "conversation_id": _prop(_STRING, "harness thread/session id (optional)"),
                "allow_reopen": _prop(_BOOLEAN, "reuse a label that already signed off (default false)"),
            },
            "required": ["label", "model", "agent_class", "role", "box"],
        },
    },
    {
        "name": "coord_heartbeat",
        "description": "Refresh this session's heartbeat; its unexpired leases are renewed by their own TTL. Use "
                       "status='paused' when quota runs out and 'active' to resume.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "label": _prop(_STRING, "session label"),
                "status": _prop(_STRING, "switch the session state", enum=["active", "paused"]),
            },
            "required": ["label"],
        },
    },
    {
        "name": "coord_signoff",
        "description": "Sign this session off: releases its leases (keeping detached PID runs), closes its own "
                       "QUESTIONs and posts the one SIGN-OFF message, all in one transaction.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "label": _prop(_STRING, "session label"),
                "landed": _prop(_STRING, "what landed (shas)"),
                "open_items": _prop(_STRING, "what is open and who owns it"),
                "summary": _prop(_STRING, "one extra line, if any"),
            },
            "required": ["label"],
        },
    },
    {
        "name": "coord_claim_lease",
        "description": "Claim a resource (`pc:pc1`, `file:tools/...`, `db:madden_mu2026`) for this session, or renew "
                       "it if this session already holds it. A live lease held by someone else is a conflict naming "
                       "the holder; claiming pc:pc1 for a Madden launch warns pc:pc2's holder automatically.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "resource_key": _prop(_STRING, "the resource, e.g. pc:pc1"),
                "holder_label": _prop(_STRING, "the claiming session label"),
                "box": _prop(_STRING, "the machine the job runs on", enum=["pc1", "pc2"]),
                "purpose": _prop(_STRING, "why it is claimed"),
                "ttl_seconds": _prop(_INTEGER, "lease length in seconds (default 1800, 10800 for PC runs)",
                                     minimum=1),
                "owner_pid": _prop(_INTEGER, "PID of a detached run (optional; checked only on its own box)"),
                "lease_kind": _prop(_STRING, "general | file | db | madden_launch | harness (default general)"),
            },
            "required": ["resource_key", "holder_label", "box", "purpose"],
        },
    },
    {
        "name": "coord_renew_lease",
        "description": "Extend a lease this session still holds and whose fencing token is current. A stale token is "
                       "refused, and an expired lease must be claimed again (which issues a new token).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "resource_key": _prop(_STRING, "the resource"),
                "holder_label": _prop(_STRING, "the holding session label"),
                "fencing_token": _prop(_INTEGER, "the token the claim returned"),
                "ttl_seconds": _prop(_INTEGER, "new lease length in seconds (default 1800)", minimum=1),
            },
            "required": ["resource_key", "holder_label", "fencing_token"],
        },
    },
    {
        "name": "coord_release_lease",
        "description": "Release a lease. Its holder always may; an orchestrator or the human may release an expired "
                       "or detached-PID lease, and a cross-box release needs force=true.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "resource_key": _prop(_STRING, "the resource"),
                "actor_label": _prop(_STRING, "who is releasing"),
                "caller_box": _prop(_STRING, "the releasing machine", enum=["pc1", "pc2"]),
                "force": _prop(_BOOLEAN, "record an explicit forced release (default false)"),
                "reason": _prop(_STRING, "why, for the audit stream"),
            },
            "required": ["resource_key", "actor_label"],
        },
    },
    {
        "name": "coord_post",
        "description": "Post a message to the plane. Every recipient is resolved: an active session gets a pending "
                       "delivery, an unknown or signed-off label gets a dead-letter row and the reply says why.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "sender_label": _prop(_STRING, "the posting session label"),
                "sender_model": _prop(_STRING, "exact model id"),
                "kind": _prop(_STRING, "message kind",
                              enum=["NOTICE", "CLAIM", "ANSWER", "QUESTION", "HANDOFF", "RELEASE", "SIGN-OFF"]),
                "summary": _prop(_STRING, "full message text; the compact summary is capped at 1500 characters"),
                "topic": _prop(_STRING, "general | audit | builds | pc1 | pc2 | decisions | infra"),
                "to_labels": _prop(_ARRAY, "exact session labels, or ['all']", items={"type": _STRING}),
                "to_roles": _prop(_ARRAY, "roles: all, auditor, builder, orchestrator, pc_driver (pc1/pc2), "
                                          "researcher, jr", items={"type": _STRING}),
                "reply_to": _prop(_INTEGER, "message id being answered"),
                "trace_id": _prop(_STRING, "correlation id across fix/recheck rounds"),
                "artifact_path": _prop(_STRING, "pc1:<repo-relative path> or art:ART-NNNN"),
                # An MCP caller is always an agent: `principal='human'` is JR's and needs the server's
                # MU_COORD_JR_TOKEN, which no tool argument can supply (audit-c1 M1 / audit-h W3-M3).
                "principal": _prop(_STRING, "always agent; the human principal is JR's and is never a tool argument",
                                   enum=["agent"]),
            },
            "required": ["sender_label", "sender_model", "kind", "summary"],
        },
    },
    {
        "name": "coord_show",
        "description": "Read a message and its full body by board number.",
        "inputSchema": {
            "type": "object",
            "properties": {"id": _prop(_STRING, "board number, e.g. M-2840")},
            "required": ["id"],
        },
    },
    {
        "name": "coord_inbox",
        "description": "Read this session's unread messages, plus dead-letter notices for messages it sent. Messages "
                       "stay pending until acknowledged with coord_ack.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "label": _prop(_STRING, "session label"),
                "include_acked": _prop(_BOOLEAN, "include already-acknowledged messages (default false)"),
                "topics": _prop(_ARRAY, "only these topics", items={"type": _STRING}),
                "limit": _prop(_INTEGER, "at most this many per group (default 50)", minimum=1),
            },
            "required": ["label"],
        },
    },
    {
        "name": "coord_ack",
        "description": "Acknowledge message deliveries so they leave the inbox; returns how many changed.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "label": _prop(_STRING, "session label"),
                "message_ids": {"type": _ARRAY, "items": {"type": _INTEGER},
                                "description": "numeric message ids from coord_inbox"},
            },
            "required": ["label", "message_ids"],
        },
    },
    {
        "name": "coord_task_create",
        "description": "Create a task in the open work/audit queue (monotonic T-NNNN id). assigned_role decides who "
                       "claims it; blocked_by gates it until those tasks close.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "kind": _prop(_STRING, "fix | audit | pc_run | plan_unit | decision_followup"),
                "title": _prop(_STRING, "one line"),
                "assigned_role": _prop(_STRING, "builder | auditor | orchestrator | pc1 | pc2 | jr"),
                "created_by": _prop(_STRING, "who asked for it"),
                "trace_id": _prop(_STRING, "correlation id across fix/recheck rounds"),
                "files": _prop(_ARRAY, "claimed/affected repo-relative paths", items={"type": _STRING}),
                "branch_name": _prop(_STRING, "git branch carrying the work"),
                "report_path": _prop(_STRING, "pc1:<repo-relative path> or art:ART-NNNN"),
                "blocked_by": _prop(_ARRAY, "task ids that must close first", items={"type": _STRING}),
                "summary": _prop(_STRING, "detail beyond the title"),
            },
            "required": ["kind", "title", "assigned_role", "created_by"],
        },
    },
    {
        "name": "coord_task_update",
        "description": "Move a task. state='claimed' is the atomic competing-consumer claim (only one caller can win); "
                       "any other state is a lifecycle transition, and an audit verdict (closed, ready_to_merge) can "
                       "only be set by an auditor or the human.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": _prop(_STRING, "T-NNNN"),
                "actor_label": _prop(_STRING, "the acting session label"),
                "state": _prop(_STRING, "the new state",
                               enum=["open", "claimed", "in_review", "ready_to_merge", "partial", "closed",
                                     "blocked_jr", "canceled"]),
                "branch_name": _prop(_STRING, "git branch to hand off"),
                "commit_sha": _prop(_STRING, "the commit that lands the work"),
                "report_path": _prop(_STRING, "pc1:<repo-relative path> or art:ART-NNNN"),
                "summary": _prop(_STRING, "what changed since the last state"),
            },
            "required": ["task_id", "actor_label", "state"],
        },
    },
    {
        "name": "coord_put_artifact",
        "description": "Store a small (≤128 KiB) UTF-8 text brief, receipt or report in the database, addressable as "
                       "art:ART-NNNN, so the other box reads it immediately without scp.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "box": _prop(_STRING, "the machine the artifact comes from", enum=["pc1", "pc2"]),
                "content_text": _prop(_STRING, "the text itself (≤131072 UTF-8 bytes)"),
                "created_by": _prop(_STRING, "who produced it"),
                "rel_path": _prop(_STRING, "optional repo-relative path it documents"),
                "content_type": _prop(_STRING, "text/markdown by default"),
            },
            "required": ["box", "content_text", "created_by"],
        },
    },
    {
        "name": "coord_get_artifact",
        "description": "Read a stored artifact, content included (art:ART-NNNN).",
        "inputSchema": {
            "type": "object",
            "properties": {"artifact_id": _prop(_STRING, "ART-NNNN or art:ART-NNNN")},
            "required": ["artifact_id"],
        },
    },
]

_RESOURCE_SPECS = [
    {
        "uri": "coord://status",
        "name": "Coordination status",
        "description": "Sessions, live leases, the open queue, open decisions, recent messages and DLQ warnings.",
        "mimeType": "application/json",
    },
    {
        "uri": "coord://board",
        "name": "Board (compact projection)",
        "description": "The compact read-only Markdown projection of the coordination plane.",
        "mimeType": "text/markdown",
    },
    {
        "uri": "coord://leases",
        "name": "Live leases",
        "description": "Every unexpired lease with holder, box, PID, purpose and seconds remaining.",
        "mimeType": "application/json",
    },
    {
        "uri": "coord://tasks/open",
        "name": "Open tasks",
        "description": "The open work and audit queue (open, claimed, in_review, ready_to_merge, partial, blocked_jr).",
        "mimeType": "application/json",
    },
    {
        "uri": "coord://decisions/open",
        "name": "Open decisions",
        "description": "Decisions awaiting JR, and the agents' proposals that are not decisions yet.",
        "mimeType": "application/json",
    },
]

TOOL_NAMES = tuple(spec["name"] for spec in _TOOL_SPECS)
RESOURCE_URIS = tuple(spec["uri"] for spec in _RESOURCE_SPECS)


# ------------------------------------------------------------------------------------------------- validation ---

_SCALAR_TYPES = {
    "string": (str,),
    "integer": (int,),
    "number": (int, float),
    "boolean": (bool,),
}


def _type_name(value):
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def _validate_arguments(schema, arguments, tool_name):
    """Check `arguments` against the tool's small schema; return the values to pass, or raise `-32602`.

    Only declared properties are passed through, so a client that sends an extra field cannot reach a store method
    with an unexpected keyword. `None` means "not given" for an optional property, which keeps the tool schemas
    readable for the model while the store sees its own defaults.
    """
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        raise JsonRpcError(INVALID_PARAMS,
                           f"{tool_name}: arguments must be a JSON object, not {_type_name(arguments)}")
    properties = schema.get("properties") or {}
    for name in schema.get("required") or ():
        if name not in arguments or arguments[name] is None:
            raise JsonRpcError(INVALID_PARAMS, f"{tool_name}: missing required argument '{name}'")
    cleaned = {}
    for name, value in arguments.items():
        if name not in properties or value is None:
            continue
        declared = properties[name]
        expected = declared.get("type")
        if expected == "array":
            if not isinstance(value, list):
                raise JsonRpcError(INVALID_PARAMS,
                                   f"{tool_name}: '{name}' must be an array, not {_type_name(value)}")
            item_type = (declared.get("items") or {}).get("type")
            if item_type:
                for item in value:
                    if not isinstance(item, _SCALAR_TYPES[item_type]) or (
                            item_type == "integer" and isinstance(item, bool)):
                        raise JsonRpcError(INVALID_PARAMS,
                                           f"{tool_name}: every item of '{name}' must be {item_type}, "
                                           f"found {_type_name(item)}")
        elif expected in _SCALAR_TYPES:
            allowed = _SCALAR_TYPES[expected]
            if not isinstance(value, allowed) or (expected == "integer" and isinstance(value, bool)):
                raise JsonRpcError(INVALID_PARAMS,
                                   f"{tool_name}: '{name}' must be {expected}, not {_type_name(value)}")
        choices = declared.get("enum")
        if choices is not None and value not in choices:
            raise JsonRpcError(INVALID_PARAMS,
                               f"{tool_name}: '{name}' is {value!r}; expected one of {', '.join(map(str, choices))}")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if declared.get("minimum") is not None and value < declared["minimum"]:
                raise JsonRpcError(INVALID_PARAMS,
                                   f"{tool_name}: '{name}' must be at least {declared['minimum']}, not {value}")
            if declared.get("maximum") is not None and value > declared["maximum"]:
                raise JsonRpcError(INVALID_PARAMS,
                                   f"{tool_name}: '{name}' must be at most {declared['maximum']}, not {value}")
        cleaned[name] = value
    return cleaned


# ------------------------------------------------------------------------------------------------ the server ---

def _error(request_id, code, message):
    """One JSON-RPC error object."""
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def _text_result(value):
    """A tool result carrying one JSON text block; `isError` is false."""
    return {"content": [{"type": "text", "text": json.dumps(value, indent=1, ensure_ascii=False, default=str)}],
            "isError": False}


class McpServer:
    """The JSON-RPC 2.0 dispatcher: one object for stdio and for `POST /mcp`, holding one `CoordClient`."""

    def __init__(self, client: CoordClient):
        self.client = client
        self._tools = {spec["name"]: spec for spec in _TOOL_SPECS}
        self._handlers = {
            "coord_register": self._register,
            "coord_heartbeat": self._heartbeat,
            "coord_signoff": self._signoff,
            "coord_claim_lease": self._claim_lease,
            "coord_renew_lease": self._renew_lease,
            "coord_release_lease": self._release_lease,
            "coord_post": self._post,
            "coord_show": lambda args: self.client.get_message(args["id"]),
            "coord_inbox": self._inbox,
            "coord_ack": self._ack,
            "coord_task_create": self._task_create,
            "coord_task_update": self._task_update,
            "coord_put_artifact": self._put_artifact,
            "coord_get_artifact": self._get_artifact,
        }

    # -- transport --------------------------------------------------------------------------------------------

    def handle_raw(self, payload):
        """One request line/body of JSON text (or bytes, or an already-decoded object) to a JSON-RPC response.

        A notification returns None (JSON-RPC 2.0: no response), and so does a batch that contained only
        notifications. A batch returns a list of responses.
        """
        if isinstance(payload, (bytes, bytearray)):
            try:
                payload = payload.decode("utf-8")
            except UnicodeDecodeError as exc:
                return _error(None, PARSE_ERROR, f"request is not UTF-8: {exc}")
        if isinstance(payload, str):
            try:
                message = json.loads(payload)
            except ValueError as exc:
                return _error(None, PARSE_ERROR, f"parse error: {exc}")
        else:
            message = payload
        if isinstance(message, list):
            if not message:
                return _error(None, INVALID_REQUEST, "an empty batch is not a request")
            responses = [response for response in (self.handle(item) for item in message) if response is not None]
            return responses or None
        return self.handle(message)

    def handle(self, message):
        """One decoded JSON-RPC message to a response, or None when it is a notification."""
        if not isinstance(message, dict):
            return _error(None, INVALID_REQUEST, f"a request must be a JSON object, not {_type_name(message)}")
        has_id = "id" in message
        request_id = message.get("id")
        method = message.get("method")
        if not isinstance(method, str) or not method:
            return _error(request_id, INVALID_REQUEST, "a request needs a 'method' string")
        params = message.get("params")
        if params is None:
            params = {}
        if not isinstance(params, dict):
            return _error(request_id, INVALID_REQUEST, "params must be a JSON object")
        try:
            result = self._dispatch(method, params)
        except JsonRpcError as exc:
            return _error(request_id, exc.code, exc.message)
        except CoordError as exc:                            # a store refusal outside a tool call
            return _error(request_id, INTERNAL_ERROR, str(exc))
        except Exception as exc:                             # noqa: BLE001 - the loop must never die
            return _error(request_id, INTERNAL_ERROR, f"{type(exc).__name__}: {exc}")
        if not has_id:
            return None
        return {"jsonrpc": "2.0", "id": request_id, "result": result}

    def _dispatch(self, method, params):
        if method == "initialize":
            return self._initialize(params)
        if method in ("notifications/initialized", "notifications/cancelled"):
            return {}
        if method == "ping":
            return {}
        if method == "tools/list":
            return {"tools": _TOOL_SPECS}
        if method == "tools/call":
            return self._call_tool(params)
        if method == "resources/list":
            return {"resources": _RESOURCE_SPECS}
        if method == "resources/templates/list":
            return {"resourceTemplates": []}
        if method == "prompts/list":
            return {"prompts": []}
        if method == "resources/read":
            return self._read_resource(params)
        raise JsonRpcError(METHOD_NOT_FOUND, f"this server does not implement {method!r}")

    def _initialize(self, params):
        """Negotiate the protocol: the client's version when it is supported, else the newest one we speak."""
        requested = str(params.get("protocolVersion") or "").strip()
        version = requested if requested in SUPPORTED_PROTOCOL_VERSIONS else LATEST_PROTOCOL_VERSION
        return {
            "protocolVersion": version,
            "capabilities": {
                "tools": {"listChanged": False},
                "resources": {"subscribe": False, "listChanged": False},
            },
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            "instructions": (
                "Project Mu's coordination plane. Register with coord_register, claim what you will touch with "
                "coord_claim_lease, read coord_inbox before working, post with coord_post, and coord_signoff when "
                "you stop. coord://board is the compact board; coord://status is the whole plane."
            ),
        }

    def _call_tool(self, params):
        """`tools/call`: invalid arguments are `-32602`; a refusal inside the tool is `isError` content."""
        name = params.get("name")
        if not isinstance(name, str) or not name:
            raise JsonRpcError(INVALID_PARAMS, "tools/call needs a tool 'name'")
        spec = self._tools.get(name)
        if spec is None:
            raise JsonRpcError(INVALID_PARAMS, f"unknown tool {name!r}; this server has {', '.join(TOOL_NAMES)}")
        arguments = _validate_arguments(spec["inputSchema"], params.get("arguments"), name)
        try:
            return _text_result(self._handlers[name](arguments))
        except (DatabaseBusyError, sqlite3.OperationalError) as exc:
            if isinstance(exc, sqlite3.OperationalError) and not is_sqlite_busy(exc):
                raise
            return {
                "content": [{"type": "text", "text": f"DatabaseBusy: {exc}"}],
                "structuredContent": {"error": "DatabaseBusy", "message": str(exc)},
                "isError": True,
            }
        except CoordError as exc:
            return {"content": [{"type": "text", "text": str(exc)}], "isError": True}

    def _read_resource(self, params):
        """`resources/read`: the five projection resources, as text."""
        uri = params.get("uri")
        if not isinstance(uri, str) or not uri:
            raise JsonRpcError(INVALID_PARAMS, "resources/read needs a 'uri'")
        if uri not in RESOURCE_URIS:
            raise JsonRpcError(INVALID_PARAMS,
                               f"unknown resource {uri!r}; this server has {', '.join(RESOURCE_URIS)}")
        try:
            mime, text = self._resource_text(uri)
        except CoordError as exc:
            raise JsonRpcError(INTERNAL_ERROR, str(exc)) from None
        return {"contents": [{"uri": uri, "mimeType": mime, "text": text}]}

    def _resource_text(self, uri):
        if uri == "coord://board":
            return "text/markdown", self.client.board()
        if uri == "coord://status":
            return "application/json", _json_text(self.client.status())
        if uri == "coord://leases":
            return "application/json", _json_text(self.client.status().get("leases") or [])
        if uri == "coord://tasks/open":
            return "application/json", _json_text((self.client.status().get("tasks") or {}).get("queue") or [])
        return "application/json", _json_text(self.client.list_decisions(status="open"))

    # -- the 13 tools -----------------------------------------------------------------------------------------

    def _register(self, args):
        return self.client.register_session(
            args["label"], args["model"], args["agent_class"], args["role"], args["box"],
            pid=args.get("pid"), harness=args.get("harness"), conversation_id=args.get("conversation_id"),
            allow_reopen=bool(args.get("allow_reopen", False)),
        )

    def _heartbeat(self, args):
        return self.client.heartbeat(args["label"], status=args.get("status"))

    def _signoff(self, args):
        return self.client.sign_off(args["label"], landed=args.get("landed"), open_items=args.get("open_items"),
                                    summary=args.get("summary") or "")

    def _claim_lease(self, args):
        return self.client.claim_lease(
            args["resource_key"], args["holder_label"], args["box"], args["purpose"],
            ttl_seconds=int(args.get("ttl_seconds") or 1800), owner_pid=args.get("owner_pid"),
            lease_kind=args.get("lease_kind") or "general",
        )

    def _renew_lease(self, args):
        return self.client.renew_lease(args["resource_key"], args["holder_label"], args["fencing_token"],
                                       ttl_seconds=int(args.get("ttl_seconds") or 1800))

    def _release_lease(self, args):
        return self.client.release_lease(
            args["resource_key"], args["actor_label"], caller_box=args.get("caller_box"),
            force=bool(args.get("force", False)), reason=args.get("reason") or "",
        )

    def _post(self, args):
        return self.client.post_message(
            args["sender_label"], args["sender_model"], args["kind"], args["summary"],
            topic=args.get("topic") or "general", to_labels=args.get("to_labels"), to_roles=args.get("to_roles"),
            reply_to=args.get("reply_to"), trace_id=args.get("trace_id"),
            artifact_path=args.get("artifact_path"), principal=args.get("principal") or "agent",
        )

    def _inbox(self, args):
        return self.client.get_inbox(args["label"], include_acked=bool(args.get("include_acked", False)),
                                     topics=args.get("topics"), limit=int(args.get("limit") or 50))

    def _ack(self, args):
        return {"acked": self.client.ack_messages(args["label"], args["message_ids"])}

    def _task_create(self, args):
        return self.client.create_task(
            args["kind"], args["title"], args["assigned_role"], args["created_by"],
            trace_id=args.get("trace_id"), files=args.get("files"), branch_name=args.get("branch_name"),
            report_path=args.get("report_path"), blocked_by=args.get("blocked_by"),
            summary=args.get("summary") or "",
        )

    def _task_update(self, args):
        if args["state"] == "claimed":
            # `claimed` is the competing-consumer claim, not a plain transition: the compare-and-set is what makes
            # exactly one of N racing auditors win, so it must be the store's atomic path. `claim_task` takes only the
            # owner, so any metadata the caller also sent (`branch_name`, `commit_sha`, `report_path`, `summary`) is
            # applied in a second, same-state transition rather than silently dropped (audit-h W3-L2).
            claimed = self.client.claim_task(args["task_id"], args["actor_label"])
            extra = {name: args.get(name) for name in ("branch_name", "commit_sha", "report_path", "summary")
                     if args.get(name) is not None}
            if extra:
                return self.client.transition_task(args["task_id"], args["actor_label"], "claimed", **extra)
            return claimed
        return self.client.transition_task(
            args["task_id"], args["actor_label"], args["state"], branch_name=args.get("branch_name"),
            commit_sha=args.get("commit_sha"), report_path=args.get("report_path"), summary=args.get("summary"),
        )

    def _put_artifact(self, args):
        return self.client.put_artifact(args["box"], args["content_text"], args["created_by"],
                                        rel_path=args.get("rel_path"),
                                        content_type=args.get("content_type") or "text/markdown")

    def _get_artifact(self, args):
        return self.client.get_artifact(args["artifact_id"])


def _json_text(value):
    return json.dumps(value, indent=2, ensure_ascii=False, default=str)


# -------------------------------------------------------------------------------------------------- stdio loop ---

def serve_stdio(client, *, stdin=None, stdout=None):
    """Serve JSON-RPC over stdio until EOF: one request or notification per line, one response line per request.

    Nothing is written for a notification, and a malformed line answers `-32700` and the loop continues — a harness
    that sends one bad request must not lose the conversation.
    """
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    server = McpServer(client)
    for line in stdin:
        text = line.strip()
        if not text:
            continue
        response = server.handle_raw(text)
        if response is None:
            continue
        stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
        stdout.flush()
