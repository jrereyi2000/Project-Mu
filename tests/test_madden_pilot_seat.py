"""Unit tests for Seat 2 HTTP bridge routing in ``tools/madden_pilot/win.py`` and ``jobs.py``."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from tools.madden_pilot import jobs, win


def _start_fake_seat(handler_cls):
    srv = HTTPServer(("127.0.0.1", 0), handler_cls)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, f"http://127.0.0.1:{srv.server_port}"


def test_seat_url_reads_env(monkeypatch):
    monkeypatch.delenv(win.SEAT_URL_ENV, raising=False)
    monkeypatch.delenv(win.SEAT_LOCAL_ENV, raising=False)
    assert win.seat_url() is None
    monkeypatch.setenv(win.SEAT_URL_ENV, "  http://127.0.0.1:17420/  ")
    assert win.seat_url() == "http://127.0.0.1:17420"


def test_seat_url_defaults_to_virtual_seat_when_bridge_healthy(monkeypatch):
    monkeypatch.delenv(win.SEAT_URL_ENV, raising=False)
    monkeypatch.delenv(win.SEAT_LOCAL_ENV, raising=False)
    monkeypatch.setattr(win, "under_test", lambda: False)
    monkeypatch.setattr(win, "_probe_seat", lambda url: url == win.DEFAULT_SEAT_URL)
    assert win.seat_url() == win.DEFAULT_SEAT_URL

    monkeypatch.setattr(win, "_probe_seat", lambda url: False)
    assert win.seat_url() is None


def test_seat_url_local_opt_out_skips_probe(monkeypatch):
    probed = []
    monkeypatch.setattr(win, "under_test", lambda: False)
    monkeypatch.setattr(win, "_probe_seat", lambda url: probed.append(url) or True)

    monkeypatch.setenv(win.SEAT_LOCAL_ENV, "1")
    monkeypatch.delenv(win.SEAT_URL_ENV, raising=False)
    assert win.seat_url() is None

    monkeypatch.delenv(win.SEAT_LOCAL_ENV, raising=False)
    monkeypatch.setenv(win.SEAT_URL_ENV, "local")
    assert win.seat_url() is None
    assert probed == []


def test_win_call_routes_to_seat_bridge_and_converts_paths(monkeypatch, tmp_path):
    seen = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def do_POST(self):
            raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            seen["req"] = json.loads(raw.decode())
            body = json.dumps({"ok": True, "windows": [{"title": "Madden NFL 27"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv, url = _start_fake_seat(Handler)
    try:
        monkeypatch.setenv(win.ALLOW_IN_TESTS_ENV, "1")
        monkeypatch.setenv(win.SEAT_URL_ENV, url)
        monkeypatch.setattr(win, "to_windows_path", lambda p: f"W:\\{Path(p).name}")
        out_png = tmp_path / "frame.png"
        res = win.call(["look", "--title", "^Madden NFL 27$", "--out", str(out_png)])
        assert res["ok"] is True
        assert seen["req"]["args"] == ["look", "--title", "^Madden NFL 27$", "--out", "W:\\frame.png"]
        assert seen["req"]["timeout"] == win.DEFAULT_TIMEOUT_S
    finally:
        srv.shutdown()
        srv.server_close()


def test_win_call_raises_winerror_on_seat_failure(monkeypatch):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def do_POST(self):
            body = json.dumps({"ok": False, "error": "no matching window"}).encode()
            self.send_response(422)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv, url = _start_fake_seat(Handler)
    try:
        monkeypatch.setenv(win.ALLOW_IN_TESTS_ENV, "1")
        monkeypatch.setenv(win.SEAT_URL_ENV, url)
        with pytest.raises(win.WinError, match="no matching window"):
            win.call(["windows"])
    finally:
        srv.shutdown()
        srv.server_close()


def test_refuse_under_test_blocks_kill_and_run_even_with_seat_url(monkeypatch):
    monkeypatch.setenv(win.ALLOW_IN_TESTS_ENV, "1")
    monkeypatch.setenv(win.SEAT_URL_ENV, "http://127.0.0.1:17420")
    with pytest.raises(win.WinError, match="refusing win_agent 'kill'"):
        win.call(["kill", "--name", "Madden27.exe"])
    with pytest.raises(win.WinError, match="refusing win_agent 'run'"):
        win.call(["run", "--exe", "C:\\foo.exe"])


def test_default_launch_runner_uses_seat_bridge_when_configured(monkeypatch):
    monkeypatch.setenv(win.SEAT_URL_ENV, "http://127.0.0.1:17420")
    monkeypatch.setattr(jobs, "manager_dir", lambda: "/mnt/c/Madden27Modding/MMC")
    monkeypatch.setattr(win, "to_windows_path", lambda p: "C:\\Madden27Modding\\MMC\\MMCModManager.exe")
    calls = []
    monkeypatch.setattr(win, "call", lambda cmd, timeout=None: calls.append(cmd) or {"ok": True})
    runner = jobs._default_launch_runner("Mu Tune")
    runner(["ignored"])
    assert calls == [["run", "--exe", "C:\\Madden27Modding\\MMC\\MMCModManager.exe", "--args", "-launch", "Mu Tune"]]
