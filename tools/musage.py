#!/usr/bin/env python3
"""Current model-route usage, from the routes' own answers (JR, 2026-11-17).

`/musage` and `/projectstate` both use this. It asks each CLI the way JR does — `claude -p "/usage"`,
`agy -p "/usage"`, `codex exec "/status"` — plus the project's own OpenCode Go watchdog, runs them in parallel with
short timeouts, and prints one table. Nothing is written and no model turn is spent beyond the CLI's own status
command.

    python3 -m tools.musage [--json] [--timeout S] [--only claude,personal,antigravity,codex,go]

Exit 0 when every route answered, 1 when at least one timed out or failed (the table still prints, with the reason).
The percentages are **used** where the source reports used (Claude, OpenCode Go). Antigravity reports **remaining**, so
this tool converts it (`used = 100 - remaining`) and says so in the `note` column. Codex reports a limit rather than a
percentage; when it is exhausted the `note` carries the retry time it printed.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PERSONAL_CONFIG = os.environ.get("MU_CLAUDE_PERSONAL_CONFIG_DIR", str(Path.home() / ".claude-secondary"))
CLAUDE_MODEL = os.environ.get("MU_USAGE_CLAUDE_MODEL", "claude-opus-5-5")
AGY_MODEL = os.environ.get("MU_USAGE_AGY_MODEL", "gemini-4-hydrogen-high")

SESSION_RE = re.compile(r"Current session:\s*(\d+)%\s*used(?:\s*·\s*resets\s*([^\n]+))?")
WEEK_RE = re.compile(r"Current week[^:]*:\s*(\d+)%\s*used(?:\s*·\s*resets\s*([^\n]+))?")
AGY_ROW_RE = re.compile(r"^(?P<who>[^\t]+)\t(?P<what>[^\t]+)\t(?P<pct>\d+)%\t(?P<reset>\S+)\s*$", re.MULTILINE)
CODEX_LIMIT_RE = re.compile(r"hit your usage limit.*?try again at ([0-9:]+ [AP]M)", re.IGNORECASE | re.DOTALL)
GO_RE = re.compile(r"5h\s*(\d+)%.*?weekly\s*(\d+)%.*?month\s*(\d+)%", re.IGNORECASE | re.DOTALL)


def run(cmd: list[str], timeout: float, env: dict | None = None) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           cwd=str(REPO), env={**os.environ, **(env or {})})
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {timeout:g}s"
    except FileNotFoundError as exc:
        return 127, f"not found: {exc.filename}"


def claude(env: dict | None = None) -> dict:
    code, out = run(["claude", "-p", "/usage", "--model", CLAUDE_MODEL], timeout=TIMEOUT, env=env)
    row = {"route": "claude" if env is None else "claude-personal", "source": "claude -p /usage"}
    mini, minw = SESSION_RE.search(out), WEEK_RE.search(out)
    if mini:
        row["five_hour"] = int(mini.group(1))
        row["five_hour_reset"] = (mini.group(2) or "").strip()
    if minw:
        row["week"] = int(minw.group(1))
        row["week_reset"] = (minw.group(2) or "").strip()
    if not mini and not minw:
        row["note"] = (out.strip().splitlines() or ["no answer"])[0][:120]
    if code not in (0,) and "note" not in row:
        row["note"] = f"exit {code}"
    return row


def antigravity() -> dict:
    code, out = run(["agy", "-p", "/usage", "--model", AGY_MODEL], timeout=TIMEOUT)
    row = {"route": "antigravity", "source": "agy -p /usage"}
    seen: dict[str, dict] = {}
    for m in AGY_ROW_RE.finditer(out):
        who = " ".join(m.group("who").split()).strip().rstrip(":")
        what = m.group("what").lower()
        remaining = int(m.group("pct"))
        bucket = "week" if "weekly" in what else ("five_hour" if "five hour" in what else None)
        if bucket is None:
            continue
        entry = seen.setdefault(who, {})
        entry[bucket] = 100 - remaining            # the CLI reports REMAINING; report USED
        entry[bucket + "_reset"] = m.group("reset")
    if seen:
        row["models"] = seen
        row["note"] = "used = 100 - the remaining% agy prints"
    else:
        row["note"] = (out.strip().splitlines() or ["no answer"])[0][:120]
    if code not in (0,) and not seen:
        row["note"] = f"exit {code}: {row['note']}"
    return row


def codex() -> dict:
    code, out = run(["codex", "exec", "/status"], timeout=TIMEOUT)
    row = {"route": "codex", "source": "codex exec /status"}
    limit = CODEX_LIMIT_RE.search(out)
    if limit:
        row["note"] = f"limit reached; retry {limit.group(1)}"
        row["limited"] = True
    else:
        row["note"] = (out.strip().splitlines() or ["no answer"])[-1][:120]
        row["limited"] = False
    if code not in (0,) and not limit:
        row["note"] = f"exit {code}: {row['note']}"
    return row


def opencode_go() -> dict:
    code, out = run([sys.executable, "-m", "tools.go_usage"], timeout=max(10, TIMEOUT / 2))
    row = {"route": "opencode-go", "source": "tools.go_usage"}
    m = GO_RE.search(out)
    if m:
        row.update(five_hour=int(m.group(1)), week=int(m.group(2)), month=int(m.group(3)))
        row["note"] = "5h / weekly / monthly allowance"
    else:
        row["note"] = (out.strip().splitlines() or ["no answer"])[0][:120]
    if code not in (0,) and "note" not in row:
        row["note"] = f"exit {code}"
    return row


def pct(value) -> str:
    return "—" if value is None else f"{value}%"


def render(rows: list[dict]) -> str:
    head = [("route", 28), ("5h", 5), ("week", 5), ("month", 6), ("note", 40)]
    line = lambda cells: "  ".join(str(c)[:w].ljust(w) for c, (_, w) in zip(cells, head))
    out = [line([h for h, _ in head]), "-" * sum(w for _, w in head) + "-" * (2 * len(head))]
    for r in rows:
        if r["route"] == "antigravity" and "models" in r:
            for who, entry in r["models"].items():
                out.append(line([f"antigravity:{who}", pct(entry.get("five_hour")), pct(entry.get("week")),
                                 pct(None), "converted from remaining%"]))
            continue
        out.append(line([r["route"], pct(r.get("five_hour")), pct(r.get("week")),
                         pct(r.get("month")), r.get("note", "")]))
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    global TIMEOUT
    ap = argparse.ArgumentParser(description="Current usage for every model route")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--timeout", type=float, default=30.0)
    ap.add_argument("--only", default="claude,personal,antigravity,codex,go",
                    help="comma list: claude,personal,antigravity,codex,go")
    args = ap.parse_args(argv)
    TIMEOUT = args.timeout
    wanted = {w.strip() for w in args.only.split(",") if w.strip()}
    jobs = {}
    if "claude" in wanted:
        jobs["claude"] = lambda: claude()
    if "personal" in wanted:
        jobs["claude-personal"] = lambda: claude({"CLAUDE_CONFIG_DIR": PERSONAL_CONFIG})
    if "antigravity" in wanted:
        jobs["antigravity"] = antigravity
    if "codex" in wanted:
        jobs["codex"] = codex
    if "go" in wanted:
        jobs["opencode-go"] = opencode_go
    rows: dict[str, dict] = {}
    with ThreadPoolExecutor(max_workers=len(jobs) or 1) as pool:
        futures = {name: pool.submit(fn) for name, fn in jobs.items()}
        for name, fut in futures.items():
            try:
                rows[name] = fut.result()
            except Exception as exc:                                    # noqa: BLE001 - one route never breaks the table
                rows[name] = {"route": name, "note": f"error: {exc!r}"[:120]}
    order = ["claude", "claude-personal", "antigravity", "codex", "opencode-go"]
    table = [rows[k] for k in order if k in rows]
    if args.json:
        print(json.dumps({"routes": table}, indent=1))
    else:
        print(render(table))
        print("\npercentages are USED; Antigravity's are converted from the remaining% agy prints")
    failed = [r["route"] for r in table if str(r.get("note", "")).startswith(("timed out", "not found", "exit"))]
    return 1 if failed else 0


TIMEOUT = 30.0
if __name__ == "__main__":
    sys.exit(main())
