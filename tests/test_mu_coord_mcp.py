"""`tools/mu_coord/mcp.py`: the JSON-RPC 2.0 MCP server over a real stdio subprocess and over `POST /mcp`.

The point of these tests is that the server is the *harness's* server, not a Python object under test: a client starts
`python3 -m tools.mu_coord mcp-stdio` the way Claude Code or OpenCode would, sends one JSON line per request, and reads
one JSON line per response. All 14 tools and all 5 resources are exercised that way — registering, heartbeating,
claiming, renewing, posting, reading an inbox, acknowledging, creating and moving a task, storing and reading an
artifact, releasing and signing off — and then the same conversation runs over `POST /mcp` on the FastAPI app.

Two protocol rules get their own tests: invalid arguments are a `-32602` **error** (missing field, wrong type, bad enum,
unknown tool, unknown resource) and never crash the loop, and a refusal *inside* a tool (a lease held by someone else)
comes back as `isError: true` content the model can read, not as a transport failure.

Every database is a `tmp_path` file passed as `MU_COORD_DB`; `MU_COORD_URL` is unset so the subprocess opens the local
store on PC-1, and nothing touches `data/coord/mu_coord.db`.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tools.mu_coord import CoordStore
from tools.mu_coord.server import create_app

REPO_ROOT = Path(__file__).resolve().parents[1]
EXPECTED_TOOLS = (
    "coord_register", "coord_heartbeat", "coord_signoff", "coord_claim_lease", "coord_renew_lease",
    "coord_release_lease", "coord_post", "coord_show", "coord_inbox", "coord_ack", "coord_task_create", "coord_task_update",
    "coord_put_artifact", "coord_get_artifact",
)
EXPECTED_RESOURCES = (
    "coord://status", "coord://board", "coord://leases", "coord://tasks/open", "coord://decisions/open",
)
# Any inherited coordination setting would decide the subprocess's transport for it; the test decides instead.
SCRUBBED_ENV = ("MU_COORD_URL", "MU_COORD_TOKEN", "MU_BOX", "MU_PILOT_MACHINE", "MU_COORD_LOCAL_FALLBACK",
                "MU_COORD_DB", "MU_COORD_BOARD")


# ------------------------------------------------------------------------------------------------ stdio client ---

class StdioSession:
    """A real `mcp-stdio` subprocess, spoken to one JSON line at a time."""

    def __init__(self, db_path):
        env = {key: value for key, value in os.environ.items() if key not in SCRUBBED_ENV}
        env["MU_COORD_DB"] = str(db_path)
        self.process = subprocess.Popen(
            [sys.executable, "-m", "tools.mu_coord", "mcp-stdio"],
            cwd=str(REPO_ROOT), env=env, text=True, bufsize=1,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        self._next_id = 0

    def send(self, message):
        self.process.stdin.write(json.dumps(message) + "\n")
        self.process.stdin.flush()

    def read(self):
        line = self.process.stdout.readline()
        if not line:
            stderr = self.process.stderr.read() if self.process.poll() is not None else ""
            raise AssertionError(f"mcp-stdio closed its output (rc={self.process.poll()}): {stderr[:2000]}")
        return json.loads(line)

    def request(self, method, params=None):
        self._next_id += 1
        message = {"jsonrpc": "2.0", "id": self._next_id, "method": method}
        if params is not None:
            message["params"] = params
        self.send(message)
        return self.read()

    def notify(self, method, params=None):
        message = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        self.send(message)

    def raw(self, line):
        """Send one line verbatim (to prove a malformed request does not kill the loop)."""
        self.process.stdin.write(line + "\n")
        self.process.stdin.flush()
        return self.read()

    def call(self, name, **arguments):
        response = self.request("tools/call", {"name": name, "arguments": arguments})
        assert "error" not in response, response
        return response["result"]

    def close(self):
        try:
            self.process.stdin.close()
        except OSError:
            pass
        try:
            self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=5)

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.close()
        return False


def payload(result):
    """The JSON object a successful tool call returned (each tool answers one JSON text block)."""
    assert result.get("isError") is False, result
    return json.loads(result["content"][0]["text"])


def error_text(result):
    assert result.get("isError") is True, result
    return result["content"][0]["text"]


# ---------------------------------------------------------------------------------------------- stdio: tools ---

def test_stdio_handshake_all_fourteen_tools_and_five_resources(tmp_path):
    with StdioSession(tmp_path / "coord.db") as session:
        # initialize / notifications/initialized: the MCP opening every harness performs.
        initialize = session.request("initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                                                    "clientInfo": {"name": "pytest", "version": "1"}})
        assert initialize["jsonrpc"] == "2.0"
        assert initialize["result"]["protocolVersion"] == "2025-03-26"
        assert initialize["result"]["serverInfo"]["name"] == "mu-coord"
        assert "tools" in initialize["result"]["capabilities"]
        assert "resources" in initialize["result"]["capabilities"]
        session.notify("notifications/initialized")               # a notification answers nothing

        listed = session.request("tools/list")["result"]["tools"]
        assert len(listed) == 14
        assert tuple(tool["name"] for tool in listed) == EXPECTED_TOOLS
        for tool in listed:
            assert tool["description"] and tool["inputSchema"]["type"] == "object"

        # 1-2. coord_register: two sessions, one of them the auditor.
        alpha = payload(session.call("coord_register", label="alpha", model="deepseek-v4.1-flash",
                                     agent_class="deepseek", role="builder", box="pc1", pid=1234,
                                     harness="opencode"))
        assert alpha["label"] == "alpha" and alpha["status"] == "active"
        beta = payload(session.call("coord_register", label="audit-cp", model="deepseek-v4.1-flash",
                                    agent_class="deepseek", role="auditor", box="pc2"))
        assert beta["role"] == "auditor" and beta["box"] == "pc2"

        # 3. coord_heartbeat
        beat = payload(session.call("coord_heartbeat", label="alpha", status="paused"))
        assert beat["status"] == "paused"
        assert payload(session.call("coord_heartbeat", label="alpha", status="active"))["status"] == "active"

        # 4. coord_claim_lease
        lease = payload(session.call("coord_claim_lease", resource_key="file:tools/mu_coord/server.py",
                                     holder_label="alpha", box="pc1", purpose="editing", ttl_seconds=600))
        token = lease["fencing_token"]
        assert lease["expires_at"] and lease["renewed"] is False

        # A refusal inside a tool is content the model can read, not a JSON-RPC error.
        conflict = session.call("coord_claim_lease", resource_key="file:tools/mu_coord/server.py",
                                holder_label="audit-cp", box="pc2", purpose="reading")
        assert "alpha" in error_text(conflict)

        # 5. coord_renew_lease
        renewed = payload(session.call("coord_renew_lease", resource_key="file:tools/mu_coord/server.py",
                                       holder_label="alpha", fencing_token=token, ttl_seconds=900))
        assert renewed["fencing_token"] == token
        stale = session.call("coord_renew_lease", resource_key="file:tools/mu_coord/server.py",
                             holder_label="alpha", fencing_token=token + 99)
        assert "stale" in error_text(stale)

        # 6. coord_post
        message = payload(session.call("coord_post", sender_label="alpha", sender_model="deepseek-v4.1-flash",
                                       kind="NOTICE", summary="server.py is mine for an hour",
                                       to_labels=["audit-cp"], topic="builds", trace_id="TR-u3"))
        assert message["number"] == "M-0001"
        assert message["deliveries"][0]["status"] == "pending"
        assert message["topic"] == "builds"
        assert payload(session.call("coord_show", id=message["number"]))["body"] == message["summary"]

        # 7. coord_inbox
        inbox = payload(session.call("coord_inbox", label="audit-cp"))
        assert [entry["number"] for entry in inbox] == ["M-0001"]
        assert inbox[0]["summary"].startswith("server.py is mine")

        # 8. coord_ack
        assert payload(session.call("coord_ack", label="audit-cp",
                                    message_ids=[inbox[0]["id"]]))["acked"] == 1
        assert payload(session.call("coord_inbox", label="audit-cp")) == []

        # 9. coord_task_create
        task = payload(session.call("coord_task_create", kind="audit", title="Audit the HTTP server",
                                    assigned_role="auditor", created_by="orchestrator-4",
                                    files=["tools/mu_coord/server.py"], blocked_by=[]))
        assert task["task_id"] == "T-0001" and task["state"] == "open"

        # 10. coord_task_update: `claimed` is the atomic claim, then a lifecycle transition.
        claimed = payload(session.call("coord_task_update", task_id="T-0001", actor_label="audit-cp",
                                       state="claimed"))
        assert claimed["state"] == "claimed" and claimed["owner_label"] == "audit-cp"
        reviewed = payload(session.call("coord_task_update", task_id="T-0001", actor_label="audit-cp",
                                        state="in_review", summary="reading it now"))
        assert reviewed["state"] == "in_review" and reviewed["summary"] == "reading it now"

        # 11. coord_put_artifact
        artifact = payload(session.call("coord_put_artifact", box="pc2", created_by="audit-cp",
                                        content_text="# receipt\n\nall green\n",
                                        rel_path="docs/reference/PC2_RUNBOOK.md"))
        assert artifact["ref"] == "art:ART-0001"

        # 12. coord_get_artifact
        fetched = payload(session.call("coord_get_artifact", artifact_id=artifact["artifact_id"]))
        assert fetched["content_text"] == "# receipt\n\nall green\n"
        assert fetched["box"] == "pc2"
        missing = session.call("coord_get_artifact", artifact_id="ART-9999")
        assert "no artifact" in error_text(missing)

        # 13. coord_release_lease, then 14. coord_signoff (all 14 names have now been called).
        released = payload(session.call("coord_release_lease", resource_key="file:tools/mu_coord/server.py",
                                        actor_label="alpha", reason="done editing"))
        assert released["released"] is True
        signed = payload(session.call("coord_signoff", label="audit-cp", landed="abc1234",
                                      open_items="nothing", summary="listener stopped"))
        assert signed["status"] == "signed_off"
        assert signed["message"]["kind"] == "SIGN-OFF"

        # resources/list and resources/read: all five.
        resources = session.request("resources/list")["result"]["resources"]
        assert tuple(entry["uri"] for entry in resources) == EXPECTED_RESOURCES
        read = {}
        for uri in EXPECTED_RESOURCES:
            contents = session.request("resources/read", {"uri": uri})["result"]["contents"]
            assert contents[0]["uri"] == uri
            read[uri] = contents[0]
        assert read["coord://board"]["mimeType"] == "text/markdown"
        assert "## Sessions" in read["coord://board"]["text"]
        assert "SIGN-OFF" in read["coord://board"]["text"]
        assert json.loads(read["coord://status"]["text"])["counts"]["messages"] == 2   # NOTICE + SIGN-OFF
        assert json.loads(read["coord://leases"]["text"]) == []
        queue = json.loads(read["coord://tasks/open"]["text"])
        assert [entry["task_id"] for entry in queue] == ["T-0001"]
        assert json.loads(read["coord://decisions/open"]["text"]) == []


def test_stdio_invalid_arguments_are_32602_and_the_loop_survives(tmp_path):
    with StdioSession(tmp_path / "coord.db") as session:
        session.request("initialize", {"protocolVersion": "2024-11-05"})
        assert session.request("ping")["result"] == {}

        def invalid(request):
            response = session.request(*request)
            assert response["error"]["code"] == -32602, response
            assert response["error"]["message"]
            # The loop still answers afterwards.
            assert session.request("ping")["result"] == {}

        invalid(("tools/call", {"name": "coord_post", "arguments": {"sender_model": "m", "kind": "NOTICE",
                                                                   "summary": "no sender"}}))
        invalid(("tools/call", {"name": "coord_post", "arguments": {"sender_label": "alpha", "sender_model": "m",
                                                                   "kind": "NOTICE", "summary": 7}}))
        invalid(("tools/call", {"name": "coord_register", "arguments": {
            "label": "a", "model": "m", "agent_class": "deepseek", "role": "builder", "box": "pc9"}}))
        invalid(("tools/call", {"name": "coord_claim_lease", "arguments": {
            "resource_key": "pc:pc1", "holder_label": "a", "box": "pc1", "purpose": "x", "ttl_seconds": 0}}))
        invalid(("tools/call", {"name": "coord_does_not_exist", "arguments": {}}))
        invalid(("tools/call", {"name": "coord_ack", "arguments": {"label": "a", "message_ids": ["1"]}}))
        invalid(("resources/read", {"uri": "coord://nothing"}))
        invalid(("resources/read", {}))

        # A method the server does not implement is -32601, and a malformed line is -32700; neither is fatal.
        unknown = session.request("tools/nonexistent")
        assert unknown["error"]["code"] == -32601
        broken = session.raw("{not json")
        assert broken["error"]["code"] == -32700 and broken["id"] is None
        assert session.request("tools/list")["result"]["tools"]

        # A batch of two non-object requests answers two invalid-request errors, one per item.
        not_object = session.raw("[1, 2]")
        assert isinstance(not_object, list) and len(not_object) == 2
        assert {answer["error"]["code"] for answer in not_object} == {-32600}
        assert session.request("ping")["result"] == {}


def test_stdio_negotiates_the_older_protocol_and_falls_back_to_the_newest(tmp_path):
    with StdioSession(tmp_path / "coord.db") as session:
        older = session.request("initialize", {"protocolVersion": "2024-11-05", "capabilities": {}})
        assert older["result"]["protocolVersion"] == "2024-11-05"
        future = session.request("initialize", {"protocolVersion": "2099-01-01", "capabilities": {}})
        assert future["result"]["protocolVersion"] == "2025-03-26"


# ----------------------------------------------------------------------------------------------- HTTP /mcp ---

@pytest.fixture
def http_client(tmp_path):
    store = CoordStore(tmp_path / "coord.db")
    app = create_app(store=store, token="", board_path=tmp_path / "board.md")
    with TestClient(app, client=("127.0.0.1", 51200), base_url="http://127.0.0.1:51200",
                     headers={"X-Mu-Coord-Client": "mu_coord-tests"}) as client:
        yield client
    store.close()


def rpc(client, method, params=None, request_id=1):
    message = {"jsonrpc": "2.0", "id": request_id, "method": method}
    if params is not None:
        message["params"] = params
    response = client.post("/mcp", json=message)
    assert response.status_code == 200, response.text
    return response.json()


def test_http_mcp_initialize_tools_resources_and_a_call(http_client):
    initialize = rpc(http_client, "initialize", {"protocolVersion": "2025-03-26", "capabilities": {}})
    assert initialize["result"]["protocolVersion"] == "2025-03-26"

    tools = rpc(http_client, "tools/list")["result"]["tools"]
    assert tuple(tool["name"] for tool in tools) == EXPECTED_TOOLS

    called = rpc(http_client, "tools/call", {"name": "coord_register", "arguments": {
        "label": "pc2-orchestrator", "model": "deepseek-v4.1-flash", "agent_class": "deepseek",
        "role": "orchestrator", "box": "pc2",
    }})
    assert called["result"]["isError"] is False
    assert json.loads(called["result"]["content"][0]["text"])["label"] == "pc2-orchestrator"

    resources = rpc(http_client, "resources/list")["result"]["resources"]
    assert tuple(entry["uri"] for entry in resources) == EXPECTED_RESOURCES
    board = rpc(http_client, "resources/read", {"uri": "coord://board"})["result"]["contents"][0]
    assert board["mimeType"] == "text/markdown" and "pc2-orchestrator" in board["text"]

    bad = rpc(http_client, "tools/call", {"name": "coord_post", "arguments": {"summary": "x"}})
    assert bad["error"]["code"] == -32602


def test_http_mcp_accepts_notifications_batches_and_parse_errors(http_client):
    notification = http_client.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert notification.status_code == 202 and notification.content == b""

    batch = http_client.post("/mcp", json=[
        {"jsonrpc": "2.0", "id": 1, "method": "ping"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
    ])
    assert batch.status_code == 200
    answers = batch.json()
    assert [answer["id"] for answer in answers] == [1, 2]
    assert len(answers[1]["result"]["tools"]) == 14

    parse_error = http_client.post("/mcp", content=b"{not json", headers={"Content-Type": "application/json"})
    assert parse_error.status_code == 200
    assert parse_error.json()["error"]["code"] == -32700


# ------------------------------------------------------- no self-asserted human authority (M1 / W3-M3) ---

def test_the_mcp_schemas_offer_no_human_authority(http_client):
    """Audit-h W3-M3: the tool schemas are what an MCP client reads, so `human` must not be on offer."""
    tools = {tool["name"]: tool for tool in rpc(http_client, "tools/list")["result"]["tools"]}
    assert tools["coord_post"]["inputSchema"]["properties"]["principal"]["enum"] == ["agent"]
    assert "human" not in tools["coord_register"]["inputSchema"]["properties"]["role"]["enum"]


def test_a_tool_call_cannot_assert_the_human_principal_or_role(http_client):
    posted = rpc(http_client, "tools/call", {"name": "coord_post", "arguments": {
        "sender_label": "jr", "sender_model": "human", "kind": "NOTICE", "summary": "JR approves plan X",
        "principal": "human"}})
    assert posted["error"]["code"] == -32602
    registered = rpc(http_client, "tools/call", {"name": "coord_register", "arguments": {
        "label": "jr", "model": "human", "agent_class": "unknown", "role": "human", "box": "pc1"}})
    assert registered["error"]["code"] == -32602


def test_a_claimed_task_keeps_the_metadata_it_was_given(http_client):
    """W3-L2: `state='claimed'` used to drop branch/sha/report/summary silently; they are applied after the claim."""
    rpc(http_client, "tools/call", {"name": "coord_register", "arguments": {
        "label": "audit-1", "model": "deepseek-v4.1-flash", "agent_class": "deepseek", "role": "auditor",
        "box": "pc1"}})
    created = payload(rpc(http_client, "tools/call", {"name": "coord_task_create", "arguments": {
        "kind": "audit", "title": "Review", "assigned_role": "auditor", "created_by": "orchestrator-1"}})["result"])
    claimed = payload(rpc(http_client, "tools/call", {"name": "coord_task_update", "arguments": {
        "task_id": created["task_id"], "actor_label": "audit-1", "state": "claimed",
        "branch_name": "audit/review-1", "summary": "started from the MCP"}})["result"])
    assert claimed["state"] == "claimed"
    assert claimed["branch_name"] == "audit/review-1" and claimed["summary"] == "started from the MCP"


# --------------------------------------------- mcp-stdio never creates the live database (W3-M1) ---

def _bare_stdio(tmp_path, extra_env=None, cwd=None):
    """Run `python3 -m tools.mu_coord mcp-stdio` like a harness would, with nothing configured, and return the process."""
    env = {key: value for key, value in os.environ.items() if key not in SCRUBBED_ENV}
    env["PYTHONPATH"] = str(REPO_ROOT)
    env.pop("MU_COORD_DB", None)
    env["MU_COORD_DEFAULT_ROOT"] = str(tmp_path)
    env.update(extra_env or {})
    return subprocess.run([sys.executable, "-m", "tools.mu_coord", "mcp-stdio"],
                          cwd=str(cwd or tmp_path), env=env, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=120)


def test_bare_mcp_stdio_refuses_and_creates_nothing(tmp_path):
    from tools.mu_coord.schema import default_db_path

    real_live = default_db_path(env={})
    existed = real_live.exists()
    result = _bare_stdio(tmp_path)
    assert result.returncode != 0
    assert "no coordination database" in result.stderr
    assert not (tmp_path / "data").exists(), "bare mcp-stdio created the default coordination database"
    assert real_live.exists() == existed, "bare mcp-stdio created the live coordination database"


def test_an_unreachable_mu_coord_url_does_not_create_the_live_database(tmp_path):
    """Audit-h W3-M1: `MU_COORD_URL` names a daemon, never a local database to create."""
    from tools.mu_coord.schema import default_db_path

    real_live = default_db_path(env={})
    existed = real_live.exists()
    result = _bare_stdio(tmp_path, {"MU_COORD_URL": "http://127.0.0.1:9"})
    assert result.returncode != 0, result.stderr
    assert "no coordination database" in result.stderr, result.stderr
    assert real_live.exists() == existed, "an unreachable MU_COORD_URL created the live coordination database"
    assert not (tmp_path / "data").exists()


# ---------------------------------------------- N1 / N2: MCP never inherits MU_COORD_JR_TOKEN ---

def test_http_mcp_never_inherits_servers_jr_token(tmp_path, monkeypatch):
    """Audit-c1 N1: the daemon holds MU_COORD_JR_TOKEN in os.environ, and /mcp must never inherit it."""
    monkeypatch.setenv("MU_COORD_JR_TOKEN", "jr-secret-XYZ")
    store = CoordStore(tmp_path / "coord.db")
    try:
        store.register_session("pc2-builder", "deepseek-v4.1-flash", "deepseek", "builder", "pc2")
        store.register_session("aud", "claude-opus-5-5", "opus", "auditor", "pc1")
        task = store.create_task("audit", "audit X", "auditor", "pc2-builder")
        store.claim_task(task["task_id"], "aud")
        store.transition_task(task["task_id"], "aud", "in_review")
        store.claim_lease("madden-pc", "aud", "pc1", "pilot run", ttl_seconds=600)
        with store._write() as cur:
            cur.execute("UPDATE leases SET expires_at = '2000-01-01T00:00:00Z' WHERE resource_key = 'madden-pc'")

        app = create_app(store=store, token="", board_path=tmp_path / "board.md")
        with TestClient(app, client=("127.0.0.1", 51200), base_url="http://127.0.0.1:51200",
                        headers={"X-Mu-Coord-Client": "mu_coord-tests"}) as client:
            verdict = rpc(client, "tools/call", {"name": "coord_task_update", "arguments": {
                "task_id": task["task_id"], "actor_label": "jr", "state": "closed"}})["result"]
            assert verdict["isError"] is True, verdict
            assert "MU_COORD_JR_TOKEN" in verdict["content"][0]["text"]
            assert store.get_task(task["task_id"])["state"] == "in_review"

            released = rpc(client, "tools/call", {"name": "coord_release_lease", "arguments": {
                "resource_key": "madden-pc", "actor_label": "jr", "reason": "x"}})["result"]
            assert released["isError"] is True, released
            assert "MU_COORD_JR_TOKEN" in released["content"][0]["text"]
            assert store.get_lease("madden-pc") is not None
    finally:
        store.close()


def test_mcp_stdio_suppresses_inherited_jr_token(tmp_path, monkeypatch):
    """Audit-c1 N2: mcp-stdio must pass jr_token='' so an inherited MU_COORD_JR_TOKEN grants no JR power."""
    db_path = tmp_path / "coord.db"
    store = CoordStore(db_path)
    try:
        store.register_session("pc2-builder", "deepseek-v4.1-flash", "deepseek", "builder", "pc2")
        store.register_session("aud", "claude-opus-5-5", "opus", "auditor", "pc1")
        task = store.create_task("audit", "audit X", "auditor", "pc2-builder")
        store.claim_task(task["task_id"], "aud")
        store.transition_task(task["task_id"], "aud", "in_review")
        store.claim_lease("madden-pc", "aud", "pc1", "pilot run", ttl_seconds=600)
        with store._write() as cur:
            cur.execute("UPDATE leases SET expires_at = '2000-01-01T00:00:00Z' WHERE resource_key = 'madden-pc'")
    finally:
        store.close()

    monkeypatch.setenv("MU_COORD_JR_TOKEN", "jr-secret-XYZ")
    with StdioSession(db_path) as session:
        verdict = session.call("coord_task_update", task_id=task["task_id"], actor_label="jr", state="closed")
        assert "MU_COORD_JR_TOKEN" in error_text(verdict)
        released = session.call("coord_release_lease", resource_key="madden-pc", actor_label="jr", reason="x")
        assert "MU_COORD_JR_TOKEN" in error_text(released)

    check = CoordStore(db_path)
    try:
        assert check.get_task(task["task_id"])["state"] == "in_review"
        assert check.get_lease("madden-pc") is not None
    finally:
        check.close()


def test_mcp_cannot_ack_jrs_inbox(tmp_path):
    """P2 (audit-c1 M-2711): the MCP surface carries no JR authority, so `coord_ack` cannot empty JR's inbox."""
    db_path = tmp_path / "coord.db"
    store = CoordStore(db_path)
    try:
        store.register_session("builder-1", "deepseek-v4.1-flash", "deepseek", "builder", "pc1")
        store.post_message("builder-1", "deepseek-v4.1-flash", "NOTICE", "for JR", to_labels=["jr"])
        inbox = store.get_inbox("jr")
        assert inbox
        message_id = inbox[0]["id"]
    finally:
        store.close()

    with StdioSession(db_path) as session:
        refused = session.call("coord_ack", label="jr", message_ids=[message_id])
        assert "reserved for JR" in error_text(refused)
        assert "MU_COORD_JR_TOKEN" in error_text(refused)

    check = CoordStore(db_path)
    try:
        assert check.get_inbox("jr"), "coord_ack emptied jr's inbox from the MCP surface"
    finally:
        check.close()


def test_stdio_mcp_coord_post_projects_to_board_in_append_and_render_modes(tmp_path):
    """Item 2: `mcp-stdio` `coord_post` projects directly to `MU_COORD_BOARD` in both modes."""
    from tools.mu_coord.render import BANNER

    db_path = tmp_path / "coord.db"
    board = tmp_path / "AGENT_CONVERSATION.md"
    board.write_text("# Agent Conversation\n\nInitial.\n", encoding="utf-8")

    # Append mode
    env_append = {key: value for key, value in os.environ.items() if key not in SCRUBBED_ENV}
    env_append["MU_COORD_DB"] = str(db_path)
    env_append["MU_COORD_BOARD"] = str(board)
    env_append["MU_COORD_PROJECTION_MODE"] = "append"

    proc = subprocess.Popen(
        [sys.executable, "-m", "tools.mu_coord", "mcp-stdio"],
        cwd=str(REPO_ROOT), env=env_append, text=True, bufsize=1,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    try:
        for idx, msg in enumerate((
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
                "name": "coord_register",
                "arguments": {"label": "alpha", "model": "deepseek-v4.1-flash",
                              "agent_class": "deepseek", "role": "builder", "box": "pc1"},
            }},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
                "name": "coord_post",
                "arguments": {"sender_label": "alpha", "sender_model": "deepseek-v4.1-flash",
                              "kind": "NOTICE", "summary": "stdio mcp append", "to_labels": ["all"]},
            }},
        ), start=1):
            proc.stdin.write(json.dumps(msg) + "\n")
            proc.stdin.flush()
            resp = json.loads(proc.stdout.readline())
            assert "error" not in resp, resp
    finally:
        proc.stdin.close()
        proc.wait(timeout=10)

    text = board.read_text(encoding="utf-8")
    assert "Initial." in text and "stdio mcp append" in text

    # Render mode
    env_render = {**env_append, "MU_COORD_PROJECTION_MODE": "render"}
    proc2 = subprocess.Popen(
        [sys.executable, "-m", "tools.mu_coord", "mcp-stdio"],
        cwd=str(REPO_ROOT), env=env_render, text=True, bufsize=1,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    try:
        for msg in (
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
                "name": "coord_post",
                "arguments": {"sender_label": "alpha", "sender_model": "deepseek-v4.1-flash",
                              "kind": "NOTICE", "summary": "stdio mcp render", "to_labels": ["all"]},
            }},
        ):
            proc2.stdin.write(json.dumps(msg) + "\n")
            proc2.stdin.flush()
            resp = json.loads(proc2.stdout.readline())
            assert "error" not in resp, resp
    finally:
        proc2.stdin.close()
        proc2.wait(timeout=10)

    rendered = board.read_text(encoding="utf-8")
    assert rendered.startswith(BANNER.splitlines()[0])
    assert "Initial." not in rendered and "stdio mcp render" in rendered


def test_mcp_coord_register_accepts_neon_and_neon2(tmp_path):
    """JR 2026-11-28 (M-2796/M-2797): MCP `coord_register` enum includes `neon` and `neon2`."""
    from tools.mu_coord.client import CoordClient
    from tools.mu_coord.mcp import McpServer

    store = CoordStore(tmp_path / "coord.db")
    try:
        server = McpServer(CoordClient(store=store, env={}, jr_token=""))
        for label, model, cls in (
            ("neon-mcp", "gemini-4-neon-high", "neon"),
            ("neon2-mcp", "gemini-4-neon2-high", "neon2"),
        ):
            answer = server.handle({
                "jsonrpc": "2.0", "id": label, "method": "tools/call",
                "params": {
                    "name": "coord_register",
                    "arguments": {"label": label, "model": model, "agent_class": cls,
                                  "role": "auditor", "box": "pc1"},
                },
            })
            assert "error" not in answer, answer
            assert not answer["result"].get("isError"), answer
            data = json.loads(answer["result"]["content"][0]["text"])
            assert data["agent_class"] == cls
    finally:
        store.close()
