"""Seat 2's loopback agent: ``win_agent.serve`` plus Seat 2's own one-shot verbs (plan §2.1).

Run it directly under the Windows venv interpreter inside Aster Seat 2's interactive session, exactly
as before::

    C:\\Madden27Modding\\MuPilot\\venv\\Scripts\\pythonw.exe seat2_bridge.py

WSL callers set ``MU_PILOT_SEAT_URL=http://127.0.0.1:17420`` so ``tools/madden_pilot/win.py`` routes
every ``win_agent`` command into Seat 2 instead of spawning a Session-1 process. Seat 2 answers
``GET /health`` and the token-guarded ``POST /call`` (and ``POST /shutdown``) with Seat 1's daemon
code, by importing ``win_agent`` by path and calling ``win_agent.serve(port=17420, state_file=...)``.

**``run`` and ``record`` are the exception, and they must stay here.** The daemon refuses them with
409 ``one_shot`` so that a launched Madden is never the daemon's child and a 600 s burst never holds
its lock; but Seat 2 needs them to run *inside Seat 2's session*, which is why the old bridge spawned
them. So this bridge replaces the daemon's request handler for the duration of ``serve``: a one-shot
verb is spawned as this bridge's own child (``[sys.executable, win_agent.py, *args]``, the body's
timeout, the last JSON line back, 504 on timeout, 422 when the child says ``ok: false``), and every
other request is handed to ``win_agent``'s handler untouched. The token is checked before either path
runs anything.

**The state file is the token's home, and it is not in ``%LOCALAPPDATA%``.** Seat 2 runs as
``MuAgent``, and the WSL user cannot read ``C:\\Users\\MuAgent\\AppData\\Local`` (measured "Permission
denied" in the S-B spike; plan R4), so the default is
``C:\\Madden27Modding\\MuPilot\\state\\agent-<session_id>-<digest>.json``, the digest being the
first 8 hex of ``win_agent.path_digest()`` (the agent file's own path, so a second checkout writes
its own state file). ``MU_SEAT2_STATE`` overrides the whole path and ``MU_SEAT2_PORT`` the port
(17420 by default).
"""
from __future__ import annotations

import importlib.util
import io
import json
import os
import subprocess
import sys
from pathlib import Path

HOST = "127.0.0.1"
PORT = int(os.environ.get("MU_SEAT2_PORT", "17420"))
WIN_AGENT = Path(__file__).resolve().with_name("win_agent.py")
# Seat 2's state directory, not `%LOCALAPPDATA%`: the WSL user cannot read MuAgent's AppData (R4).
SEAT2_STATE_DIR = r"C:\Madden27Modding\MuPilot\state"
STATE_ENV = "MU_SEAT2_STATE"


def load_win_agent():
    """Import ``win_agent.py`` by file path (it lives beside this file, under Windows Python)."""
    spec = importlib.util.spec_from_file_location("mu_pilot_win_agent_seat2", WIN_AGENT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def state_file(agent) -> str:
    """Seat 2's state file: ``MU_SEAT2_STATE``, else the Seat 2 directory (never ``%LOCALAPPDATA%``)."""
    override = (os.environ.get(STATE_ENV) or "").strip()
    if override:
        return override
    return agent.default_state_file(base=SEAT2_STATE_DIR)


def one_shot(args: list[str], timeout: float) -> tuple[int, dict]:
    """Run one daemon-refused verb as this bridge's child, exactly as the pre-daemon bridge did.

    The child is Seat 2's own interpreter inside Seat 2's session, so ``run`` starts Madden on Seat
    2's desktop and ``record`` films it; nothing is handed back to the daemon. Returns the HTTP
    status and body: 200/422 from the child's last JSON line, 504 on the body's timeout, 500 when the
    child printed no JSON (the old bridge's three failure codes)."""
    try:
        proc = subprocess.run(
            [sys.executable, str(WIN_AGENT), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return 504, {"ok": False, "error": f"win_agent timed out after {timeout}s"}
    lines = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
    if not lines:
        return 500, {
            "ok": False,
            "error": f"win_agent produced no JSON (rc={proc.returncode}): {proc.stderr.strip()}",
        }
    try:
        data = json.loads(lines[-1])
    except json.JSONDecodeError:
        return 500, {"ok": False, "error": f"non-JSON stdout: {lines[-1]}"}
    if not isinstance(data, dict):
        return 500, {"ok": False, "error": f"non-object JSON: {lines[-1]}"}
    return (200 if data.get("ok") else 422), data


def build_handler(agent):
    """``win_agent``'s request handler, with a one-shot ``/call`` run by this bridge instead.

    Only ``POST /call`` is inspected: a ``run``/``record`` body is answered here (after the token
    check), and every other request is rewound onto ``rfile`` and handed to the daemon handler
    unchanged, so its token check, ``/health``, ``/shutdown`` and the 409 rule stay one implementation.
    """

    class BridgeHandler(agent._DaemonHandler):
        def do_POST(self):
            if self.path.rstrip("/") != "/call":
                return super().do_POST()
            if not self._authorised():                 # checked before a child is ever started
                self._send(403, {"ok": False, "error": "bad token"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0") or 0)
            except ValueError:
                length = 0
            raw = self.rfile.read(length) if length > 0 else b"{}"
            req = None
            try:
                req = json.loads(raw.decode("utf-8"))
            except Exception:  # noqa: BLE001 - the daemon handler owns the 400 for a bad body
                req = None
            args = req.get("args", []) if isinstance(req, dict) else []
            verb = str(args[0]) if isinstance(args, list) and args else ""
            if verb in agent.ONE_SHOT_VERBS:
                try:
                    timeout = float(req.get("timeout") or agent.DEFAULT_CALL_TIMEOUT_S)
                except (TypeError, ValueError):
                    self._send(400, {"ok": False, "error": "bad timeout"})
                    return
                if timeout <= 0:
                    timeout = agent.DEFAULT_CALL_TIMEOUT_S
                status, body = one_shot([str(x) for x in args], timeout)
                self._send(status, body)
                return
            # Not a one-shot verb: rewind the body and let win_agent's own handler answer it.
            self.rfile = io.BytesIO(raw)
            return super().do_POST()

    return BridgeHandler


def main(argv: list[str] | None = None) -> int:
    agent = load_win_agent()
    # Replace the daemon's handler for the life of `serve`, and restore it afterwards. `serve` owns
    # the server, the state file and the shutdown path, so Seat 2 keeps Seat 1's lifecycle exactly.
    original = getattr(agent, "_DaemonHandler", None)
    agent._DaemonHandler = build_handler(agent)
    try:
        return agent.serve(port=PORT, state_file=state_file(agent))
    finally:
        if original is not None:
            agent._DaemonHandler = original


if __name__ == "__main__":
    sys.exit(main())
