"""tools/p8_scratch_franchise.sh: the guard paths only (M-0952 item 3).

Offline and side-effect free: every case runs `help` (or a guard that refuses before any command), and
a stub `docker` records whether anything got as far as the database. No database is read, written,
dropped or created, and no server is started.
"""
from __future__ import annotations

import http.server
import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "tools" / "p8_scratch_franchise.sh"

DOCKER_STUB = """#!/usr/bin/env bash
printf 'docker %s\\n' "$*" >> "$DOCKER_MARKER"
exit 99
"""


def _run(tmp_path: Path, *args: str, **overrides: str):
    """Run the script with a stub docker; return (result, marker path)."""
    directory = tmp_path / "bin"
    directory.mkdir(exist_ok=True)
    docker = directory / "docker"
    docker.write_text(DOCKER_STUB, encoding="utf-8")
    docker.chmod(0o755)
    marker = tmp_path / "docker-called"
    env = {
        "PATH": f"{directory}:/usr/local/bin:/usr/bin:/bin",
        "HOME": str(tmp_path),
        "LANG": "C.UTF-8",
        "DOCKER_MARKER": str(marker),
        "MU_SCRATCH_DIR": str(tmp_path / "scratch"),
    }
    env.update(overrides)
    result = subprocess.run(
        [str(SCRIPT), *args], cwd=str(REPO_ROOT), env=env,
        capture_output=True, text=True, check=False,
    )
    return result, marker


def test_a_zero_padded_live_port_is_refused_like_eight_thousand(tmp_path: Path) -> None:
    """The guard compares strings, so 08000 used to slip past it (M-0952 item 3a)."""
    result, marker = _run(tmp_path, "status", MU_SCRATCH_PORT="08000")

    assert result.returncode == 2
    assert "refusing port 8000" in result.stderr
    assert not marker.exists()               # nothing reached docker


def test_the_plain_live_port_is_still_refused(tmp_path: Path) -> None:
    result, marker = _run(tmp_path, "status", MU_SCRATCH_PORT="8000")

    assert result.returncode == 2
    assert "refusing port 8000" in result.stderr
    assert not marker.exists()


def test_a_scratch_port_is_accepted(tmp_path: Path) -> None:
    result, _ = _run(tmp_path, "help", MU_SCRATCH_PORT="08011")

    assert result.returncode == 0
    assert "usage: p8_scratch_franchise.sh" not in result.stdout   # usage comes from the header
    assert "up" in result.stdout and "drop" in result.stdout


def test_a_mu_scratch_db_override_is_accepted(tmp_path: Path) -> None:
    """A self-test needs its own copy, so MU_SCRATCH_DB names it (M-0952 item 3b)."""
    result, marker = _run(tmp_path, "help", MU_SCRATCH_DB="mu_scratch_builder_12_selftest")

    assert result.returncode == 0
    assert not marker.exists()


def test_a_real_database_override_is_refused(tmp_path: Path) -> None:
    for name in ("madden_mu2026", "postgres"):
        result, marker = _run(tmp_path, "help", MU_SCRATCH_DB=name)

        assert result.returncode == 2, name
        assert "must be mu_scratch_*" in result.stderr
        assert not marker.exists()


def test_invalid_mu_scratch_db_identifier_is_refused(tmp_path: Path) -> None:
    result, marker = _run(tmp_path, "help", MU_SCRATCH_DB="mu_scratch_bad-name")

    assert result.returncode == 2
    assert "must match" in result.stderr
    assert not marker.exists()


def test_down_refuses_unrelated_listener_even_with_stale_pidfile(tmp_path: Path) -> None:
    """F1: stale $PIDFILE + unrelated listener on :$PORT must refuse and leave listener alive."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    proc = subprocess.Popen(
        [sys.executable, "-c",
         f"import socket, time; s=socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); "
         f"s.bind(('127.0.0.1', {port})); s.listen(1); time.sleep(30)"],
    )
    try:
        # Wait until the listener is bound
        for _ in range(40):
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                    break
            except OSError:
                time.sleep(0.05)

        scratch_dir = tmp_path / "scratch"
        scratch_dir.mkdir(parents=True, exist_ok=True)
        (scratch_dir / "server.pid").write_text("999999\n", encoding="utf-8")

        result, _ = _run(tmp_path, "down", MU_SCRATCH_PORT=str(port))

        assert result.returncode != 0
        assert "not this scratch server" in result.stderr
        assert proc.poll() is None, "unrelated listener was killed"
    finally:
        proc.terminate()
        proc.wait(timeout=5)


def test_take_control_fails_on_http_error(tmp_path: Path) -> None:
    """F3: take-control must exit non-zero when POST /inbox/actors returns 403/500."""
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.endswith("/overview"):
                body = json.dumps({"user_controlled": True}).encode()
            else:
                body = json.dumps({"controlled": None, "candidates": [{"role": "GM", "persona_id": 1}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            self.send_response(403)
            self.end_headers()
            self.wfile.write(b'{"detail":"forbidden"}')

        def log_message(self, *args):
            pass

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        # Stub ps/ss/kill? No, server_up checks server_pid -> listening_pid -> ss -ltnp.
        # Since httpd runs in our own process, ss -ltnp sees our PID; we also need owns_listener
        # not to block server_up (server_up doesn't call owns_listener, only stop_server does).
        result, _ = _run(tmp_path, "take-control", "GM", MU_SCRATCH_PORT=str(port))
        assert result.returncode != 0
    finally:
        httpd.shutdown()
        httpd.server_close()
