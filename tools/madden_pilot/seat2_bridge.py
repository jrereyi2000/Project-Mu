"""Local loopback HTTP bridge for running ``win_agent.py`` inside Aster Seat 2 (``MuAgent``).

Self-contained (imports nothing from the repo) so it can be run directly under the Windows
venv interpreter inside Seat 2's interactive session::

    C:\\Madden27Modding\\MuPilot\\venv\\Scripts\\pythonw.exe seat2_bridge.py

WSL callers set ``MU_PILOT_SEAT_URL=http://127.0.0.1:17420`` so ``tools/madden_pilot/win.py``
routes every ``win_agent`` command into Seat 2 instead of spawning a Session-1 process.
"""
from __future__ import annotations

import ctypes
import getpass
import json
import os
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HOST = "127.0.0.1"
PORT = int(os.environ.get("MU_SEAT2_PORT", "17420"))
WIN_AGENT = str(Path(__file__).resolve().with_name("win_agent.py"))


def _session_id() -> int:
    sid = ctypes.c_uint(0)
    ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(sid))
    return int(sid.value)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send(self, code: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/health":
            self._send(200, {
                "ok": True,
                "user": getpass.getuser(),
                "session_id": _session_id(),
                "pid": os.getpid(),
                "python": sys.executable,
            })
            return
        self._send(404, {"ok": False, "error": "not found"})

    def do_POST(self):
        if self.path != "/call":
            self._send(404, {"ok": False, "error": "not found"})
            return
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        try:
            req = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            self._send(400, {"ok": False, "error": f"bad json: {exc}"})
            return
        args = [str(x) for x in req.get("args", [])]
        timeout = float(req.get("timeout", 60))
        try:
            proc = subprocess.run(
                [sys.executable, WIN_AGENT, *args],
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            self._send(504, {"ok": False, "error": f"win_agent timed out after {timeout}s"})
            return
        lines = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
        if not lines:
            self._send(500, {
                "ok": False,
                "error": f"win_agent produced no JSON (rc={proc.returncode}): {proc.stderr.strip()}",
            })
            return
        try:
            data = json.loads(lines[-1])
        except json.JSONDecodeError:
            self._send(500, {"ok": False, "error": f"non-JSON stdout: {lines[-1]}"})
            return
        self._send(200 if data.get("ok") else 422, data)


if __name__ == "__main__":
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    srv.serve_forever()
