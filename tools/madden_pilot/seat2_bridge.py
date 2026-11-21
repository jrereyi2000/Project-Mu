"""Seat 2's loopback agent: a thin wrapper around ``win_agent.serve`` (plan §2.1).

Run it directly under the Windows venv interpreter inside Aster Seat 2's interactive session, exactly
as before::

    C:\\Madden27Modding\\MuPilot\\venv\\Scripts\\pythonw.exe seat2_bridge.py

WSL callers set ``MU_PILOT_SEAT_URL=http://127.0.0.1:17420`` so ``tools/madden_pilot/win.py`` routes
every ``win_agent`` command into Seat 2 instead of spawning a Session-1 process. The bridge is no
longer a process-per-call shim: it imports ``win_agent`` by path and calls
``win_agent.serve(port=17420, state_file=...)``, so Seat 2 answers ``GET /health`` and the
token-guarded ``POST /call`` (and ``POST /shutdown``) with the same code as Seat 1's daemon.

**The state file is the token's home, and it is not in ``%LOCALAPPDATA%``.** Seat 2 runs as
``MuAgent``, and the WSL user cannot read ``C:\\Users\\MuAgent\\AppData\\Local`` (measured "Permission
denied" in the S-B spike; plan R4), so the default is
``C:\\Madden27Modding\\MuPilot\\state\\agent-<session_id>.json``. ``MU_SEAT2_STATE`` overrides the whole
path and ``MU_SEAT2_PORT`` the port (17420 by default).
"""
from __future__ import annotations

import importlib.util
import os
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


def main(argv: list[str] | None = None) -> int:
    agent = load_win_agent()
    return agent.serve(port=PORT, state_file=state_file(agent))


if __name__ == "__main__":
    sys.exit(main())
