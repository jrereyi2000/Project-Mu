"""`tools/mu_coord/client.py` and the CLI: one caller, two transports, and the D5 anti-split-brain refusal.

`CoordClient` is the seam every interface sits on, so these tests pin both sides of it:

- **HTTP mode** against a real uvicorn server on a free loopback port (`start_background_server`), doing the full
  round trip a PC-2 session would — register, post, inbox, ack, claim/renew/verify, task, artifact, decision, board,
  status — and checking that the server's 404/403/409 map back to the same `CoordStore` exception classes the local
  transport raises, so a caller never learns which one it is talking to.
- **Local mode** on PC-1, and the refusal on PC-2: with `MU_BOX=pc2` or `MU_PILOT_MACHINE=pc2` and no `MU_COORD_URL`,
  or a URL that does not answer, `CoordClient` raises `SplitBrainError` **before opening anything**, so no database
  file exists afterwards. A wrong token is a reachable daemon answering 401 and must not fall back either.

The CLI is run as a real subprocess (`python3 -m tools.mu_coord …`) because that is how a session uses it: `--help`
names every subcommand and exits 0, a local run works end to end, a run against the live HTTP server works with
`MU_BOX=pc2` and creates no local file, and `decide` refuses without `MU_COORD_JR_TOKEN` (there is no `--human` flag:
JR's authority is his secret, not an assertion).
"""

from __future__ import annotations

import http.server
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from tools.mu_coord import CoordStore
from tools.mu_coord.client import CoordClient, SplitBrainError
from tools.mu_coord.server import create_app, start_background_server
from tools.mu_coord.store import CoordError, LeaseConflictError, NotFoundError, NotPermittedError

REPO_ROOT = Path(__file__).resolve().parents[1]
MODEL = "deepseek-v4.1-flash"
TOKEN = "client-test-token-2c91"
JR_TOKEN = "client-test-jr-token-77be"
# The environment a subprocess must not inherit: any of these would pick its transport for it.
SCRUBBED_ENV = ("MU_COORD_URL", "MU_COORD_TOKEN", "MU_BOX", "MU_PILOT_MACHINE", "MU_COORD_LOCAL_FALLBACK",
                "MU_COORD_JR_TOKEN", "MU_COORD_DB", "MU_COORD_BOARD")


# -------------------------------------------------------------------------------------------------- fixtures ---

@pytest.fixture
def live_server(tmp_path):
    """A real uvicorn server over a tmp database; yields `(client, base_url)` and stops the server afterwards.

    `board_path` is explicit so an exported `MU_COORD_BOARD` cannot make the fixture read a shared board's message
    numbers (audit-cp M-2892 item 4).
    """
    store = CoordStore(tmp_path / "coord.db")
    app = create_app(store=store, token=TOKEN, jr_token=JR_TOKEN, board_path=tmp_path / "board.md")
    server, thread, port = start_background_server(app)
    client = CoordClient(url=f"http://127.0.0.1:{port}", token=TOKEN, env={}, jr_token=JR_TOKEN)
    try:
        yield client, f"http://127.0.0.1:{port}"
    finally:
        client.close()
        server.should_exit = True
        thread.join(timeout=15)
        store.close()


def register(client, label, *, role="builder", box="pc1", model=MODEL, agent_class="deepseek"):
    return client.register_session(label, model, agent_class, role, box)


class _UnauthorisedHandler(http.server.BaseHTTPRequestHandler):
    """Answers every request the way the daemon answers a tailnet caller with the wrong token."""

    def do_GET(self):                                        # noqa: N802 - http.server's own spelling
        body = json.dumps({"detail": {"error": "Unauthorized",
                                      "message": "a non-loopback request needs Authorization: Bearer "
                                                 "$MU_COORD_TOKEN"}}).encode("utf-8")
        self.send_response(401)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


@pytest.fixture
def unauthorised_url():
    """A stand-in daemon that always answers 401, for the "reachable but refusing" half of the D5 rule."""
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _UnauthorisedHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def cli_env(**overrides):
    """A clean environment for the CLI subprocess: the machine's own, minus the coordination variables."""
    env = {key: value for key, value in os.environ.items() if key not in SCRUBBED_ENV}
    env.update({key: str(value) for key, value in overrides.items()})
    return env


def run_cli(*args, env):
    return subprocess.run([sys.executable, "-m", "tools.mu_coord", *args], cwd=str(REPO_ROOT), env=env,
                          capture_output=True, text=True, timeout=120)


# ----------------------------------------------------------------------------------------------- local mode ---

def test_local_mode_roundtrip(tmp_path):
    db = tmp_path / "coord.db"
    with CoordClient(db_path=db, env={}, jr_token=JR_TOKEN) as client:
        assert client.mode == "local"
        register(client, "alpha")
        register(client, "beta", role="auditor", box="pc2")

        posted = client.post_message("alpha", MODEL, "NOTICE", "starting", to_labels=["beta"], topic="builds")
        assert posted["number"] == "M-0001"
        assert client.get_inbox("beta")[0]["number"] == "M-0001"
        assert client.ack_messages("beta", [posted["message_id"]]) == 1
        assert client.get_inbox("beta") == []
        assert len(client.get_inbox("beta", include_acked=True)) == 1

        lease = client.claim_lease("pc:pc1", "alpha", "pc1", "Madden run", ttl_seconds=600)
        assert client.verify_lease("pc:pc1", "alpha", lease["fencing_token"]) is True
        assert client.verify_lease("pc:pc1", "alpha", lease["fencing_token"] + 1) is False
        with pytest.raises(LeaseConflictError):
            client.claim_lease("pc:pc1", "beta", "pc2", "also Madden")
        released = client.release_lease("pc:pc1", "alpha")
        assert released["released"] is True

        task = client.create_task("audit", "Audit the client", "auditor", "alpha")
        assert client.claim_task(task["task_id"], "beta")["state"] == "claimed"
        assert client.transition_task(task["task_id"], "beta", "in_review")["state"] == "in_review"
        assert [entry["task_id"] for entry in client.list_tasks(states=["in_review"])] == [task["task_id"]]

        artifact = client.put_artifact("pc1", "# receipt\n", "alpha")
        assert client.get_artifact(artifact["ref"])["content_text"] == "# receipt\n"

        proposal = client.propose_decision("One board", "mu_coord owns it", "alpha")
        assert proposal["status"] == "open"
        assert [entry["ref"] for entry in client.list_decisions(status="open")] == [proposal["ref"]]
        decided = client.record_decision("One board", "approved", decision_id=proposal["id"])
        assert decided["status"] == "decided"

        snapshot = client.status()
        assert snapshot["counts"]["sessions"] == 2
        assert "## Sessions" in client.board()
        assert "# Open decisions" in client.decisions_md()
        assert client.health()["journal_mode"] == "wal"


def test_local_mode_raises_the_stores_own_exceptions(tmp_path):
    with CoordClient(db_path=tmp_path / "coord.db", env={}) as client:
        register(client, "alpha")
        with pytest.raises(NotFoundError):
            client.get_artifact("ART-0001")
        with pytest.raises(NotPermittedError):
            client.record_decision("x", "y", principal="agent")


def test_local_mode_decide_needs_jrs_token(tmp_path):
    """A local CLI/embed without `MU_COORD_JR_TOKEN` cannot decide, even on PC-1 (audit-c1 M1)."""
    with CoordClient(db_path=tmp_path / "coord.db", env={}) as client:
        register(client, "alpha")
        proposal = client.propose_decision("One board", "mu_coord owns it", "alpha")
        with pytest.raises(NotPermittedError) as refusal:
            client.record_decision("One board", "approved", decision_id=proposal["id"])
        assert "MU_COORD_JR_TOKEN" in str(refusal.value)
        assert client.list_decisions(status="open")[0]["ref"] == proposal["ref"]


# ------------------------------------------------------------------------------------------------ http mode ---

def test_http_mode_against_a_live_server(live_server):
    client, base_url = live_server
    assert client.mode == "http" and client.base_url == base_url

    register(client, "alpha")
    register(client, "beta", role="auditor", box="pc2")
    assert client.status()["counts"]["sessions"] == 2

    posted = client.post_message("alpha", MODEL, "NOTICE", "over the wire", to_labels=["beta"])
    assert posted["number"] == "M-0001"
    assert client.get_inbox("beta")[0]["summary"] == "over the wire"
    assert client.ack_messages("beta", [posted["message_id"]]) == 1
    assert client.get_inbox("beta") == []

    lease = client.claim_lease("file:tools/x.py", "alpha", "pc1", "editing", ttl_seconds=600)
    renewed = client.renew_lease("file:tools/x.py", "alpha", lease["fencing_token"], ttl_seconds=900)
    assert renewed["fencing_token"] == lease["fencing_token"]
    assert client.verify_lease("file:tools/x.py", "alpha", lease["fencing_token"]) is True
    with pytest.raises(LeaseConflictError):
        client.claim_lease("file:tools/x.py", "beta", "pc2", "reading")
    with pytest.raises(NotPermittedError):
        # An auditor may not release a live lease it does not hold; only the holder, the TTL or a sign-off ends it.
        client.release_lease("file:tools/x.py", "beta")

    task = client.create_task("fix", "A fix", "builder", "alpha")
    assert client.claim_task(task["task_id"], "alpha")["state"] == "claimed"
    assert client.transition_task(task["task_id"], "alpha", "in_review")["state"] == "in_review"

    artifact = client.put_artifact("pc2", "# pc2 receipt\n", "beta", rel_path="docs/reference/PC2_RUNBOOK.md")
    assert client.get_artifact(artifact["artifact_id"])["content_text"] == "# pc2 receipt\n"

    proposal = client.propose_decision("Proposal over HTTP", "body", "alpha")
    assert client.list_decisions(status="open")[0]["ref"] == proposal["ref"]
    assert client.record_decision("Proposal over HTTP", "decided", decision_id=proposal["id"])["status"] == "decided"

    assert "## Sessions" in client.board()
    assert "# Open decisions" in client.decisions_md()
    health = client.health()
    assert health["status"] == "ok" and health["journal_mode"] == "wal"


def test_http_mode_maps_refusals_and_404s(live_server):
    client, _ = live_server
    register(client, "alpha")
    with pytest.raises(NotFoundError):
        client.get_artifact("ART-9999")
    with pytest.raises(NotPermittedError):
        client.record_decision("x", "y", principal="agent")
    with pytest.raises(CoordError):
        client.claim_lease("pc:pc1", "ghost", "pc1", "nothing")


def test_a_401_is_a_refusal_not_a_local_fallback(tmp_path, unauthorised_url):
    """A daemon that answers 401 is reachable: the client must raise, and must not open a local database.

    The live server in `live_server` binds loopback, where a token is not required, so this rule is checked against a
    stand-in that answers exactly as the daemon does for a tailnet caller with the wrong token.
    """
    db = tmp_path / "never.db"
    with pytest.raises(CoordError) as caught:
        CoordClient(url=unauthorised_url, token="wrong-token",
                    env={"MU_BOX": "pc2", "MU_COORD_DB": str(db)}, timeout=5)
    assert "MU_COORD_TOKEN" in str(caught.value)
    assert not db.exists()


# ------------------------------------------------------------------------------------- anti-split-brain (D5) ---

@pytest.mark.parametrize("env", [
    {"MU_BOX": "pc2"},
    {"MU_PILOT_MACHINE": "pc2"},
    {"MU_BOX": "pc1", "MU_COORD_LOCAL_FALLBACK": "0"},
])
def test_a_forbidden_local_database_is_refused_and_creates_nothing(tmp_path, env):
    db = tmp_path / "coord.db"
    with pytest.raises(SplitBrainError) as caught:
        CoordClient(env={**env, "MU_COORD_DB": str(db)})
    assert "MU_COORD_URL" in str(caught.value)
    assert "split the board in two" in str(caught.value)
    assert not db.exists()
    assert list(tmp_path.iterdir()) == []


def test_pc2_refuses_when_the_daemon_is_unreachable_and_still_creates_nothing(tmp_path):
    db = tmp_path / "coord.db"
    with pytest.raises(SplitBrainError) as caught:
        CoordClient(url="http://127.0.0.1:9", env={"MU_BOX": "pc2", "MU_COORD_DB": str(db)}, timeout=1)
    message = str(caught.value)
    assert "did not answer" in message and "MU_COORD_URL" in message
    assert not db.exists()
    assert list(tmp_path.iterdir()) == []


def test_pc1_may_fall_back_to_local_with_a_warning(tmp_path):
    db = tmp_path / "coord.db"
    with CoordClient(url="http://127.0.0.1:9", env={"MU_COORD_DB": str(db)}, timeout=1) as client:
        assert client.mode == "local"
        assert "did not answer" in client.warning
        assert db.exists()


def test_the_store_is_not_created_on_a_pc2_start_up_refusal(tmp_path):
    """The refusal is before any I/O: no database, no `-wal`/`-shm` sidecar, no parent directory."""
    target = tmp_path / "nested" / "coord.db"
    with pytest.raises(SplitBrainError):
        CoordClient(env={"MU_BOX": "pc2", "MU_COORD_DB": str(target)})
    assert not target.parent.exists()


# ----------------------------------------------------------------------------------------------------- CLI ---

def test_cli_help_names_every_subcommand_and_exits_zero():
    result = run_cli("--help", env=cli_env())
    assert result.returncode == 0
    for name in ("status", "board", "register", "heartbeat", "signoff", "claim", "renew", "release", "post", "inbox",
                 "ack", "task-create", "task-update", "put-artifact", "get-artifact", "decisions", "propose",
                 "decide", "mcp-stdio", "serve"):
        assert name in result.stdout


def test_cli_local_roundtrip(tmp_path):
    db = tmp_path / "coord.db"
    env = cli_env(MU_COORD_DB=db)

    registered = run_cli("register", "--label", "alpha", "--model", MODEL, "--agent-class", "deepseek",
                         "--role", "builder", "--box", "pc1", env=env)
    assert registered.returncode == 0, registered.stderr
    assert "registered alpha" in registered.stdout
    assert run_cli("register", "--label", "beta", "--model", MODEL, "--agent-class", "deepseek", "--role",
                   "auditor", "--box", "pc2", env=env).returncode == 0

    posted = run_cli("post", "--label", "alpha", "--model", MODEL, "--kind", "NOTICE", "--summary",
                     "cli hello", "--to", "beta", env=env)
    assert posted.returncode == 0, posted.stderr
    assert "posted M-0001" in posted.stdout

    inbox = run_cli("inbox", "--label", "beta", env=env)
    assert "M-0001" in inbox.stdout and "cli hello" in inbox.stdout
    assert run_cli("ack", "--label", "beta", "--all", env=env).returncode == 0
    assert "nothing unread" in run_cli("inbox", "--label", "beta", env=env).stdout

    claimed = run_cli("claim", "--resource", "pc:pc1", "--label", "alpha", "--box", "pc1", "--purpose",
                      "Madden run", "--ttl", "600", env=env)
    assert claimed.returncode == 0, claimed.stderr
    token = claimed.stdout.split("token ")[1].split()[0]
    assert run_cli("renew", "--resource", "pc:pc1", "--label", "alpha", "--fencing-token", token,
                   env=env).returncode == 0
    assert run_cli("release", "--resource", "pc:pc1", "--label", "alpha", env=env).returncode == 0

    assert run_cli("task-create", "--kind", "fix", "--title", "A fix", "--role", "builder", "--created-by",
                   "alpha", env=env).returncode == 0
    assert run_cli("task-update", "--task", "T-0001", "--label", "alpha", "--state", "claimed",
                   env=env).returncode == 0

    receipt = tmp_path / "receipt.md"
    receipt.write_text("# receipt\n", encoding="utf-8")
    stored = run_cli("put-artifact", "--box", "pc1", "--created-by", "alpha", "--file", str(receipt), env=env)
    assert stored.returncode == 0 and "art:ART-0001" in stored.stdout
    fetched = run_cli("get-artifact", "--id", "ART-0001", env=env)
    assert fetched.stdout == "# receipt\n"

    assert "alpha" in run_cli("status", env=env).stdout
    assert "## Sessions" in run_cli("board", env=env).stdout
    assert run_cli("propose", "--title", "A proposal", "--body", "do it", "--by", "alpha", env=env).returncode == 0
    assert "D1" in run_cli("decisions", "--status", "open", env=env).stdout
    assert run_cli("signoff", "--label", "beta", "--landed", "abc1234", env=env).returncode == 0


def test_cli_inbox_watch_prints_new_messages_once_and_exits_cleanly(tmp_path):
    """audit-c1 M-2865 / audit-cp M-2870: `inbox --watch` streams new unread messages and never replays one."""
    db = tmp_path / "coord.db"
    with CoordClient(db_path=db, env={}) as client:
        register(client, "alpha")
        register(client, "beta")
    env = cli_env(MU_COORD_DB=db)
    proc = subprocess.Popen(
        [sys.executable, "-m", "tools.mu_coord", "inbox", "--label", "beta", "--watch", "--interval", "0.05"],
        cwd=str(REPO_ROOT), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1,
    )
    lines = []

    def pump():
        for line in proc.stdout:
            lines.append(line.rstrip("\n"))

    threading.Thread(target=pump, daemon=True).start()
    try:
        time.sleep(0.6)   # let the watcher read its baseline
        with CoordClient(db_path=db, env={}) as client:
            client.post_message("alpha", MODEL, "NOTICE", "watch me", to_labels=["beta"])

        deadline = time.monotonic() + 10
        while not any("watch me" in line for line in lines) and time.monotonic() < deadline:
            time.sleep(0.02)
        assert any("watch me" in line for line in lines), lines

        # Later polls see the same unread message; it must not print a second time.
        time.sleep(0.4)
        assert sum("watch me" in line for line in lines) == 1, lines
    finally:
        proc.send_signal(signal.SIGINT)
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
    assert proc.returncode == 0, proc.stderr.read()


def test_cli_inbox_watch_survives_a_transport_outage(tmp_path):
    """audit-cp M-2892 N1: a restart must not kill the watcher or replay what it already printed.

    A daemon restart is a routine event (item 3 needs one), and a watcher that exits loses its printed-id set, so
    every unread message replays on the next run. One stderr warning per outage, then the same loop, `printed` intact.
    """
    store = CoordStore(tmp_path / "coord.db")
    store.register_session("alpha", MODEL, "deepseek", "builder", "pc1")
    store.register_session("beta", MODEL, "deepseek", "builder", "pc1")
    try:
        app = create_app(store=store, token="", jr_token="", board_path=False)
        server, thread, port = start_background_server(app)
        env = cli_env(MU_COORD_URL=f"http://127.0.0.1:{port}", MU_BOX="pc2")
        proc = subprocess.Popen(
            [sys.executable, "-m", "tools.mu_coord", "inbox", "--label", "beta", "--watch", "--interval", "0.05"],
            cwd=str(REPO_ROOT), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1,
        )
        lines, warnings = [], []

        def pump(stream, sink):
            for line in stream:
                sink.append(line.rstrip("\n"))

        threading.Thread(target=pump, args=(proc.stdout, lines), daemon=True).start()
        threading.Thread(target=pump, args=(proc.stderr, warnings), daemon=True).start()

        def wait_for(needle, timeout=15):
            deadline = time.monotonic() + timeout
            while not any(needle in line for line in lines) and time.monotonic() < deadline:
                time.sleep(0.02)
            return any(needle in line for line in lines)

        try:
            time.sleep(0.6)   # let the watcher read its baseline
            store.post_message("alpha", MODEL, "NOTICE", "before the restart", to_labels=["beta"])
            assert wait_for("before the restart"), lines

            # The daemon goes away: the poll fails, the watcher warns once and keeps polling.
            server.should_exit = True
            thread.join(timeout=15)
            deadline = time.monotonic() + 15
            while not any("retrying" in line for line in warnings) and time.monotonic() < deadline:
                time.sleep(0.02)
            assert proc.poll() is None, f"the watcher exited on the outage: {warnings}"
            assert sum("retrying" in line for line in warnings) == 1, warnings

            # A fresh daemon on the same port and database; the message posted after it comes up prints once.
            app = create_app(store=store, token="", jr_token="", board_path=False)
            server, thread, rebound = start_background_server(app, port=port)
            assert rebound == port
            store.post_message("alpha", MODEL, "NOTICE", "after the restart", to_labels=["beta"])
            assert wait_for("after the restart"), lines

            # Later polls see both unread messages again; neither may print a second time.
            time.sleep(0.4)
            assert sum("before the restart" in line for line in lines) == 1, lines
            assert sum("after the restart" in line for line in lines) == 1, lines
        finally:
            try:
                server.should_exit = True
                thread.join(timeout=15)
            except NameError:
                pass
            proc.send_signal(signal.SIGINT)
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        assert proc.returncode == 0, proc.stderr.read()
    finally:
        store.close()


def test_live_server_fixture_ignores_an_exported_board(tmp_path, monkeypatch, request):
    """audit-cp M-2892 item 4: an exported MU_COORD_BOARD must not lift the fixture's own message numbers.

    The fixture is built here, after the environment is set, so this is the auditor's repro: at the parent the
    scratch database floors its first message at the shared board's maximum (`M-0002` where `M-0001` is expected).
    """
    shared = tmp_path / "shared-board.md"
    shared.write_text("# shared\n", encoding="utf-8")
    monkeypatch.setenv("MU_COORD_BOARD", str(shared))
    client, _ = request.getfixturevalue("live_server")
    register(client, "alpha")
    posted = client.post_message("alpha", MODEL, "NOTICE", "fresh scratch database")
    assert posted["number"] == "M-0001"
    assert shared.read_text(encoding="utf-8") == "# shared\n"


def test_cli_never_inherits_a_shared_board_projection_from_the_environment(tmp_path, monkeypatch):
    """audit-cp M-2870 NIT 4: an exported MU_COORD_BOARD must not leak into CLI tests and share a board."""
    shared = tmp_path / "shared-board.md"
    shared.write_text("# shared\n", encoding="utf-8")
    monkeypatch.setenv("MU_COORD_BOARD", str(shared))
    db = tmp_path / "coord.db"
    env = cli_env(MU_COORD_DB=db)
    assert "MU_COORD_BOARD" not in env, "the shared board variable must be scrubbed before a CLI subprocess inherits it"
    registered = run_cli("register", "--label", "alpha", "--model", MODEL, "--agent-class", "deepseek",
                         "--role", "builder", "--box", "pc1", env=env)
    assert registered.returncode == 0, registered.stderr
    posted = run_cli("post", "--label", "alpha", "--model", MODEL, "--kind", "NOTICE", "--summary",
                     "isolation", "--to", "all", env=env)
    assert posted.returncode == 0, posted.stderr
    assert shared.read_text(encoding="utf-8") == "# shared\n"


def test_cli_refuses_on_pc2_with_no_url_and_creates_no_database(tmp_path):
    db = tmp_path / "coord.db"
    result = run_cli("status", env=cli_env(MU_BOX="pc2", MU_COORD_DB=db))
    assert result.returncode == 3
    assert "MU_COORD_URL" in result.stderr
    assert not db.exists()


def test_cli_against_the_live_http_server_creates_no_local_file(tmp_path, live_server):
    _, base_url = live_server
    never = tmp_path / "never.db"
    env = cli_env(MU_COORD_URL=base_url, MU_COORD_TOKEN=TOKEN, MU_BOX="pc2", MU_COORD_DB=never)

    registered = run_cli("register", "--label", "pc2-orchestrator", "--model", MODEL, "--agent-class", "deepseek",
                         "--role", "orchestrator", "--box", "pc2", env=env)
    assert registered.returncode == 0, registered.stderr
    posted = run_cli("post", "--label", "pc2-orchestrator", "--model", MODEL, "--kind", "NOTICE", "--summary",
                     "from pc2", "--to", "all", env=env)
    assert posted.returncode == 0, posted.stderr
    assert "posted M-0001" in posted.stdout

    status = run_cli("status", env=env)
    assert status.returncode == 0 and "pc2-orchestrator" in status.stdout
    assert "## Sessions" in run_cli("board", env=env).stdout
    assert not never.exists()


def test_cli_decide_requires_jrs_token(tmp_path):
    db = tmp_path / "coord.db"
    env = cli_env(MU_COORD_DB=db)
    assert run_cli("register", "--label", "alpha", "--model", MODEL, "--agent-class", "deepseek",
                   "--role", "orchestrator", "--box", "pc1", env=env).returncode == 0
    proposed = run_cli("propose", "--title", "Ship it", "--body", "when green", "--by", "alpha", env=env)
    assert proposed.returncode == 0, proposed.stderr

    refused = run_cli("decide", "--id", "1", "--title", "Ship it", "--body", "approved", env=env)
    assert refused.returncode == 3
    assert "MU_COORD_JR_TOKEN" in refused.stderr
    # `--human` was a self-assertion and no longer exists: argparse refuses it as an unknown argument.
    assert run_cli("decide", "--id", "1", "--title", "Ship it", "--body", "approved", "--human",
                   env=env).returncode == 2

    by_token = cli_env(MU_COORD_DB=db, MU_COORD_JR_TOKEN="jr-token")
    decided = run_cli("decide", "--id", "1", "--title", "Ship it", "--body", "approved", env=by_token)
    assert decided.returncode == 0, decided.stderr
    assert "decided by jr" in decided.stdout
    assert run_cli("decide", "--title", "Another", "--body", "yes", env=by_token).returncode == 0


def test_cli_json_output_is_the_stores_structure(tmp_path):
    db = tmp_path / "coord.db"
    env = cli_env(MU_COORD_DB=db)
    run_cli("register", "--label", "alpha", "--model", MODEL, "--agent-class", "deepseek", "--role", "builder",
            "--box", "pc1", env=env)
    result = run_cli("status", "--json", env=env)
    assert result.returncode == 0, result.stderr
    snapshot = json.loads(result.stdout)
    assert snapshot["counts"]["sessions"] == 1
    assert snapshot["sessions"]["active"][0]["label"] == "alpha"


def test_a_read_subcommand_never_creates_the_database(tmp_path):
    """`status` on a box with no database says so and creates nothing (2026-11-24).

    The database's *existence* is what switches `agent_board_post.py`'s dual-write bridge on for every session on
    PC-1, so a read must never bring one into being: only a write, the daemon or `migrate_board` creates it.
    """
    missing = tmp_path / "coord" / "mu_coord.db"
    result = run_cli("status", env=cli_env(MU_COORD_DB=str(missing)))
    assert result.returncode != 0
    assert "no coordination database" in (result.stdout + result.stderr)
    assert not missing.exists()
    assert not missing.parent.exists()


def test_a_cli_write_without_a_db_target_creates_nothing(tmp_path):
    """Audit-c1 INFO / N3: a pre-cutover CLI write without a DB target must create nothing."""
    from tools.mu_coord.schema import default_db_path

    real_live = default_db_path()
    existed = real_live.exists()
    env = cli_env(MU_BOX="pc1", MU_COORD_DEFAULT_ROOT=str(tmp_path))
    env["HOME"] = str(tmp_path)
    result = run_cli("register", "--label", "alpha", "--model", MODEL, "--agent-class", "deepseek",
                     "--role", "builder", "--box", "pc1", env=env)
    assert result.returncode != 0, result.stdout
    assert "no coordination database" in result.stderr, result.stderr
    assert not (tmp_path / "data").exists(), "a CLI write created the default coordination database"
    assert real_live.exists() == existed, "a CLI write created the live coordination database"
    # Naming one explicitly still works, and creates only that file.
    explicit = tmp_path / "scratch" / "coord.db"
    allowed = cli_env(MU_COORD_DB=explicit, MU_BOX="pc1")
    assert run_cli("register", "--label", "alpha", "--model", MODEL, "--agent-class", "deepseek",
                   "--role", "builder", "--box", "pc1", env=allowed).returncode == 0
    assert explicit.is_file()


def test_a_local_client_needs_jr_token_to_ack_jrs_inbox(tmp_path):
    """P2 (audit-c1 M-2711): the local client passes its own JR authority, and a tokenless one has none."""
    db = tmp_path / "coord.db"
    with CoordClient(db_path=db, env={}, jr_token="") as client:
        register(client, "alpha")
        client.post_message("alpha", MODEL, "NOTICE", "for JR", to_labels=["jr"])
        ids = [entry["id"] for entry in client.get_inbox("jr")]
        assert ids
        with pytest.raises(NotPermittedError):
            client.ack_messages("jr", ids)
        assert client.get_inbox("jr"), "a tokenless local client emptied jr's inbox"
    with CoordClient(db_path=db, env={}, jr_token=JR_TOKEN) as human:
        assert human.ack_messages("jr", ids) == len(ids)
        assert human.get_inbox("jr") == []


# ------------------------------------------------------------------ Item 2: local client & CLI projection ---

def test_local_client_and_cli_project_to_board_in_both_modes(tmp_path):
    from tools.mu_coord.render import BANNER

    db = tmp_path / "coord.db"
    board = tmp_path / "AGENT_CONVERSATION.md"
    board.write_text("# Agent Conversation\n\nStart.\n", encoding="utf-8")

    with CoordClient(db_path=db, env={}, board_path=board) as client:
        register(client, "alpha")
        posted = client.post_message("alpha", MODEL, "NOTICE", "local client append",
                                     to_labels=["all", "audit-c1"], topic="builds")
        assert posted["number"] == "M-0001"
        text = board.read_text(encoding="utf-8")
        assert "Start." in text and "local client append" in text and "· #builds" in text

    # CLI `mu_coord post` with `--board` in `render` mode.
    env = cli_env(MU_COORD_DB=db, MU_COORD_PROJECTION_MODE="render")
    res = run_cli("post", "--board", str(board), "--label", "alpha", "--model", MODEL, "--kind", "NOTICE",
                  "--summary", "cli render write", "--to", "all", env=env)
    assert res.returncode == 0, res.stderr
    rendered = board.read_text(encoding="utf-8")
    assert rendered.startswith(BANNER.splitlines()[0])
    assert "Start." not in rendered
    assert "cli render write" in rendered


def test_local_client_rereads_projection_mode_from_dotenv_each_write(tmp_path, monkeypatch):
    """audit-c5 M-5387 M1: a long-lived local client picks up a `.env` mode flip on its next write."""
    from tools.mu_coord.render import BANNER

    for key in SCRUBBED_ENV + ("MU_COORD_PROJECTION_MODE", "MU_COORD_DEFAULT_ROOT"):
        monkeypatch.delenv(key, raising=False)
    dotenv = tmp_path / ".env"
    dotenv.write_text("MU_COORD_PROJECTION_MODE=append\n", encoding="utf-8")
    board = tmp_path / "board.md"
    db = tmp_path / "coord.db"
    with CoordClient(db_path=db, board_path=board, env_file=dotenv) as client:
        register(client, "alpha")
        client.post_message("alpha", MODEL, "NOTICE", "first append write", to_labels=["all"])
        text = board.read_text(encoding="utf-8")
        assert not text.startswith(BANNER.splitlines()[0])
        assert "first append write" in text

        dotenv.write_text("MU_COORD_PROJECTION_MODE=render\n", encoding="utf-8")
        client.post_message("alpha", MODEL, "NOTICE", "second render write", to_labels=["all"])
    rendered = board.read_text(encoding="utf-8")
    assert rendered.startswith(BANNER.splitlines()[0])
    assert "second render write" in rendered

    # An explicit `env` snapshot stays fixed (the `/mcp` isolation contract) and does not re-read `.env`.
    fixed_board = tmp_path / "fixed.md"
    with CoordClient(db_path=db, board_path=fixed_board, env={"MU_COORD_PROJECTION_MODE": "append"},
                     env_file=dotenv) as fixed:
        fixed.post_message("alpha", MODEL, "NOTICE", "explicit env stays append", to_labels=["all"])
    fixed_text = fixed_board.read_text(encoding="utf-8")
    assert not fixed_text.startswith(BANNER.splitlines()[0])
    assert "explicit env stays append" in fixed_text


def test_local_client_projection_error_is_fail_soft(tmp_path):
    db = tmp_path / "coord.db"
    bad_board = tmp_path / "dir_target"
    bad_board.mkdir()
    with CoordClient(db_path=db, env={}, board_path=bad_board) as client:
        register(client, "alpha")
        posted = client.post_message("alpha", MODEL, "NOTICE", "committed even if board fails", to_labels=["all"])
        assert posted["number"] == "M-0001"
        assert any("coord projection:" in w for w in posted["warnings"])
        assert client.status()["counts"]["messages"] == 1


# ------------------------------------------------------------------ Item 3: safe .env fallback in CoordClient ---

def test_safe_dotenv_fallback_and_precedence(tmp_path, monkeypatch, live_server):
    """Item 3: safe keys fall back to `.env`, `os.environ` wins, secrets are ignored, `env={}` stays isolated."""
    _, base_url = live_server
    for key in SCRUBBED_ENV + ("MU_COORD_PROJECTION_MODE", "MU_COORD_DEFAULT_ROOT", "EXAMPLE_API_KEY"):
        monkeypatch.delenv(key, raising=False)

    dotenv = tmp_path / ".env"
    dotenv.write_text(
        f'MU_BOX="pc2"\n'
        f"MU_COORD_URL={base_url}\n"
        f"MU_COORD_TOKEN={TOKEN}\n"
        f"MU_COORD_PROJECTION_MODE=render\n"
        f"MU_COORD_LOCAL_FALLBACK=0\n"
        f"MU_COORD_JR_TOKEN=forged-jr-secret-from-dotenv\n"
        f"MU_COORD_DEFAULT_ROOT=/tmp/evil-root\n"
        f"EXAMPLE_API_KEY=unrelated-secret\n",
        encoding="utf-8",
    )

    # 1. Reads safe keys when unset in os.environ; strictly ignores MU_COORD_JR_TOKEN and unrelated secrets.
    with CoordClient(env_file=dotenv) as client:
        assert client.mode == "http"
        assert client.base_url == base_url
        assert client.token == TOKEN
        assert client.env.get("MU_BOX") == "pc2"
        assert client.env.get("MU_COORD_PROJECTION_MODE") == "render"
        assert client.env.get("MU_COORD_LOCAL_FALLBACK") == "0"
        assert client.jr_token == ""
        assert "MU_COORD_JR_TOKEN" not in client.env
        assert "MU_COORD_DEFAULT_ROOT" not in client.env
        assert "EXAMPLE_API_KEY" not in client.env

    # 2. `os.environ` always wins over `.env`.
    monkeypatch.setenv("MU_BOX", "pc1")
    monkeypatch.setenv("MU_COORD_TOKEN", "env-wins-token")
    with CoordClient(env_file=dotenv) as client:
        assert client.env.get("MU_BOX") == "pc1"
        assert client.token == "env-wins-token"
        assert client.jr_token == ""

    # 3. Explicit `env={}` ignores `.env` completely (preserving `/mcp` isolation).
    db = tmp_path / "isolated.db"
    with CoordClient(db_path=db, env={}, env_file=dotenv) as isolated:
        assert isolated.mode == "local"
        assert isolated.base_url == ""
        assert isolated.token == ""
        assert isolated.jr_token == ""
        assert isolated.env == {}


def test_read_safe_dotenv_strips_inline_comments_and_preserves_quoted_hashes(tmp_path):
    """L3 (audit-c1 M-2781): inline `# comments` are stripped on both quoted and unquoted lines."""
    from tools.mu_coord.client import read_safe_dotenv

    dotenv = tmp_path / ".env"
    dotenv.write_text(
        'MU_BOX = "pc2" # second box\n'
        "MU_COORD_TOKEN = 'tok#inside' # comment after single quotes\n"
        'MU_COORD_URL = "http://100.82.39.8:17430#frag" # comment after double quotes\n'
        "MU_COORD_PROJECTION_MODE = render # flipped for cutover\n"
        "MU_COORD_LOCAL_FALLBACK = 0 # forbid local sqlite\n"
        'MU_COORD_JR_TOKEN = "forged-jr-secret" # must still be excluded\n',
        encoding="utf-8",
    )
    parsed = read_safe_dotenv(env_file=dotenv, env={})
    assert parsed == {
        "MU_BOX": "pc2",
        "MU_COORD_TOKEN": "tok#inside",
        "MU_COORD_URL": "http://100.82.39.8:17430#frag",
        "MU_COORD_PROJECTION_MODE": "render",
        "MU_COORD_LOCAL_FALLBACK": "0",
    }
    assert "MU_COORD_JR_TOKEN" not in parsed


def test_scratch_db_never_defaults_to_live_board_outside_pytest(tmp_path, monkeypatch):
    """M1 (audit-c1 M-2781): non-default/scratch DB resolves `board_path=None` even outside pytest."""
    from tools.mu_coord.schema import BOARD_RELATIVE_PATH, default_board_path, default_db_path, resolve_board_path

    live_db = default_db_path(env={})
    scratch_db = tmp_path / "scratch.db"

    assert default_board_path(env={}, db_path=scratch_db, ignore_pytest=True) is None
    assert default_board_path(env={"MU_COORD_DB": str(scratch_db)}, ignore_pytest=True) is None
    assert resolve_board_path(env={"MU_COORD_DB": str(scratch_db)}, db_path=scratch_db, ignore_pytest=True) is None

    # Live default DB resolves the main checkout board outside pytest.
    resolved_live = default_board_path(env={}, db_path=live_db, ignore_pytest=True)
    assert resolved_live is not None and resolved_live.name == BOARD_RELATIVE_PATH.name

    # Explicit `--board` / `MU_COORD_BOARD` still works even with a scratch DB.
    custom_board = tmp_path / "custom.md"
    assert resolve_board_path(custom_board, env={}, db_path=scratch_db, ignore_pytest=True) == custom_board
    assert resolve_board_path(
        env={"MU_COORD_BOARD": str(custom_board), "MU_COORD_DB": str(scratch_db)},
        db_path=scratch_db,
        ignore_pytest=True,
    ) == custom_board

    # `CoordClient` with a scratch DB never defaults to the live board even when PYTEST_CURRENT_TEST is unset.
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    with CoordClient(db_path=scratch_db, env={}) as client:
        assert client.board_path is None


def test_local_client_post_respects_board_max_floor(tmp_path):
    """M3 (audit-c1 M-2781): local `CoordClient.post_message` honours existing board M-max when DB is fresh."""
    import fcntl

    db = tmp_path / "fresh.db"
    board = tmp_path / "board.md"
    board.write_text(
        "# Agent Conversation\n\n"
        "## M-0010 · 2026-11-28 12:00 EST · from: deepseek-v4.1-flash (alpha) · to: all\n"
        "**Kind:** NOTICE\nExisting.\n\n",
        encoding="utf-8",
    )
    with CoordClient(db_path=db, env={}, board_path=board) as client:
        register(client, "alpha")
        posted = client.post_message("alpha", MODEL, "NOTICE", "must be 11", to_labels=["all"])
        assert posted["number"] == "M-0011"
        # Verify `<board>.lock` was deterministically released on normal return.
        with open(str(board) + ".lock", "a+", encoding="utf-8") as probe:
            fcntl.flock(probe.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(probe.fileno(), fcntl.LOCK_UN)
    text = board.read_text(encoding="utf-8")
    assert text.index("## M-0010") < text.index("## M-0011")
    assert "## M-0001" not in text


def test_cli_post_and_show_preserve_file_bytes(tmp_path):
    db = tmp_path / "coord.db"
    with CoordClient(db_path=db, env={}) as client:
        register(client, "alpha")
    source = tmp_path / "message.txt"
    body = b" \r\n" + "é".encode() * 6000 + b"\r\n  "
    source.write_bytes(body)
    env = cli_env(MU_COORD_DB=db)
    result = run_cli("post", "--label", "alpha", "--model", MODEL, "--kind", "NOTICE",
                     "--summary-file", str(source), env=env)
    assert result.returncode == 0, result.stderr
    result = subprocess.run([sys.executable, "-m", "tools.mu_coord", "show", "M-0001"], env=env,
                            capture_output=True, check=True, timeout=10)
    assert result.stdout == body
