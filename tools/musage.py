#!/usr/bin/env python3
"""Current model-route usage, from the routes' own answers (JR, 2026-11-17).

`/musage` and `/projectstate` both use this. It asks each CLI the way JR does — `claude -p "/usage"`,
`agy -p "/usage"`, `codex login status` — plus the project's own OpenCode Go watchdog, runs them in parallel with
short timeouts, and prints one table. Nothing is written and no model turn is spent (codex's full status turn is
opt-in).

    python3 -m tools.musage [--json] [--timeout S] [--codex-timeout S] [--codex-status]
                            [--only claude,personal,antigravity,antigravity2,codex,go]

Exit 0 when every route answered, 1 when at least one timed out or failed (the table still prints, with the reason).
The percentages are **used** where the source reports used (Claude, OpenCode Go). Antigravity reports **remaining**, so
this tool converts it (`used = 100 - remaining`) and says so in the `note` column. Codex reports no percentage and,
when asked in full, a limit rather than a percentage; when it is exhausted the `note` carries the retry time it
printed.

There are **two Antigravity accounts** (JR, 2026-11-20): `agy` and a second account whose CLI is `agy2`, with the same
arguments and the same models. They are separate routes (`antigravity` and `antigravity2`) because their plan quotas
are separate, and `agy2` may not be installed yet — an absent `agy2` is a stated `not installed` row, not a failed
route, so the table keeps reporting and exit stays 0 until the CLI appears. A missing first-account `agy` is still a
failed route (exit 1), as it always was. A row whose own label says **used** is taken as printed, never inverted; a
row that says (or omits) *remaining* is converted.

Two answers are not percentages and are named as what they are:
- A Claude account that bills per token answers `Estimated cost: $X` instead of plan limits. That row is a **cost**
  row (`cost_usd`, used% columns left empty) whose note says the account reports cost, not plan limits.
- Codex is asked the cheap way by default: `codex login status` (milliseconds, no model turn) reports the signed-in
  state, because `codex exec "/status"` is a real model turn — 30-60 s here, reading the repo in `danger-full-access` —
  and a usage checker must not spend one. `--codex-status` asks it anyway, on codex's own timeout (`--codex-timeout`,
  default 60 s); a run that still does not answer reads `no answer in Ns (the client may be starting up)` with the
  signed-in state, never a bare `exit 124`.

A route left out of `--only` is simply absent from the table and the JSON; it is never run and never printed empty.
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
# JR 2026-12-18, D58: Gemini Helium is the go-to Antigravity model on both accounts; the probe
# defaults to it, and the existing MU_USAGE_AGY_MODEL / MU_USAGE_AGY2_MODEL overrides still win.
AGY_MODEL = os.environ.get("MU_USAGE_AGY_MODEL", "gemini-helium-high")
AGY2_MODEL = os.environ.get("MU_USAGE_AGY2_MODEL", "gemini-helium-high")

DEFAULT_TIMEOUT = 30.0
DEFAULT_CODEX_TIMEOUT = float(os.environ.get("MU_USAGE_CODEX_TIMEOUT", "60"))

SESSION_RE = re.compile(r"Current session:\s*(\d+)%\s*used(?:\s*·\s*resets\s*([^\n]+))?")
WEEK_RE = re.compile(r"Current week[^:]*:\s*(\d+)%\s*used(?:\s*·\s*resets\s*([^\n]+))?")
AGY_ROW_RE = re.compile(r"^(?P<who>[^\t]+)\t(?P<what>[^\t]+)\t(?P<pct>\d+)%\t(?P<reset>\S+)\s*$", re.MULTILINE)
CODEX_LIMIT_RE = re.compile(r"hit your usage limit.*?try again at ([0-9:]+ [AP]M)", re.IGNORECASE | re.DOTALL)
GO_RE = re.compile(r"5h\s*(\d+)%.*?weekly\s*(\d+)%.*?month\s*(\d+)%", re.IGNORECASE | re.DOTALL)
COST_RE = re.compile(r"Estimated cost:\s*\$([0-9]+(?:\.[0-9]+)?)")

# The routes a caller may name, the CLI row name each one prints, and the aliases `--only` accepts.
ROUTE_ORDER = ["claude", "personal", "antigravity", "antigravity2", "codex", "go"]
ROUTE_NAME = {"claude": "claude", "personal": "claude-personal", "antigravity": "antigravity",
              "antigravity2": "antigravity2", "codex": "codex", "go": "opencode-go"}
ROUTE_ALIASES = {"claude": "claude",
                 "personal": "personal", "claude-personal": "personal",
                 "antigravity": "antigravity", "agy": "antigravity",
                 "antigravity2": "antigravity2", "agy2": "antigravity2",
                 "codex": "codex",
                 "go": "go", "opencode-go": "go"}

TIMEOUT = DEFAULT_TIMEOUT
CODEX_TIMEOUT = DEFAULT_CODEX_TIMEOUT


def run(cmd: list[str], timeout: float, env: dict | None = None) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           cwd=str(REPO), env={**os.environ, **(env or {})})
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {timeout:g}s"
    except FileNotFoundError as exc:
        return 127, f"not found: {exc.filename}"


def parse_claude(out: str, route: str = "claude") -> dict:
    """One row from a `claude -p "/usage"` answer.

    Plan limits are the usual shape (session and week, used%). A pay-as-you-go account answers with a cost line
    instead; that is a cost row, not a blank one, and its note says why there are no percentages.
    """
    row = {"route": route, "source": "claude -p /usage"}
    mini, minw = SESSION_RE.search(out), WEEK_RE.search(out)
    if mini:
        row["five_hour"] = int(mini.group(1))
        row["five_hour_reset"] = (mini.group(2) or "").strip()
    if minw:
        row["week"] = int(minw.group(1))
        row["week_reset"] = (minw.group(2) or "").strip()
    cost = COST_RE.search(out)
    if cost:
        row["cost_usd"] = float(cost.group(1))
    if not mini and not minw:
        if cost:
            row["note"] = f"estimated cost ${row['cost_usd']:.4f} · reports cost, not plan limits"
        else:
            row["note"] = (out.strip().splitlines() or ["no answer"])[0][:120]
    return row


def claude(env: dict | None = None) -> dict:
    code, out = run(["claude", "-p", "/usage", "--model", CLAUDE_MODEL], timeout=TIMEOUT, env=env)
    row = parse_claude(out, "claude" if env is None else "claude-personal")
    if code not in (0,) and "note" not in row:
        row["note"] = f"exit {code}"
    return row


def agy_used(what: str, pct: int) -> tuple[int, str]:
    """One Antigravity cell: (used%, which way it was read).

    `agy` labels its rows "… Limit Remaining", so the number is remaining and `used = 100 - pct`. The second account
    (`agy2`) has not been seen on this box yet, so the wording decides rather than an assumption: a row that says
    **used** is taken as printed, and a row that says (or omits) remaining is converted. The bare "Gemini 4 Argon
    Weekly Limit" row `agy` prints is a remaining row too, which is why "omits" keeps agy's own meaning. `used` is
    matched as a word, so a label reading "Unused" is a remaining row and converts (M-2326 F4).
    """
    text = what.lower()
    if re.search(r"\bused\b", text) and "remaining" not in text:
        return pct, "used"
    return 100 - pct, "remaining"


BASIS_NOTE = {"used": "as printed", "remaining": "converted from remaining%",
              "mixed": "mixed used/remaining rows"}


def antigravity_route(binary: str = "agy", route: str = "antigravity") -> dict:
    """One Antigravity account's row, asked with that account's own CLI (`agy` or `agy2`).

    Both accounts take the same arguments and serve the same models; only the binary and the plan quota differ. An
    absent `agy2` is a stated row, never a traceback, and never a failed route — the second account may not be
    installed yet. An absent first-account `agy` is still the failure it always was (M-2326 F1).
    """
    model = AGY_MODEL if route == "antigravity" else AGY2_MODEL
    code, out = run([binary, "-p", "/usage", "--model", model], timeout=TIMEOUT)
    row = {"route": route, "source": f"{binary} -p /usage"}
    # The absent-is-OK path belongs to the second account alone, and only when the binary itself is missing: a child
    # that exits 127 for another reason keeps its output and its `exit 127:` note, so a real outage still fails.
    if code == 127 and route == "antigravity2" and out.strip().lower().startswith("not found:"):
        row["note"] = f"not installed: {binary} is not on PATH (no quota to report)"
        return row
    seen: dict[str, dict] = {}
    basis: set[str] = set()
    models_basis: dict[str, str] = {}
    for m in AGY_ROW_RE.finditer(out):
        who = " ".join(m.group("who").split()).strip().rstrip(":")
        what = m.group("what").lower()
        bucket = "week" if "weekly" in what else ("five_hour" if "five hour" in what else None)
        if bucket is None:
            continue
        used, read_as = agy_used(what, int(m.group("pct")))
        basis.add(read_as)
        previous = models_basis.get(who)
        models_basis[who] = read_as if previous in (None, read_as) else "mixed"
        entry = seen.setdefault(who, {})
        entry[bucket] = used
        entry[bucket + "_reset"] = m.group("reset")
    if seen:
        row["models"] = seen
        row["models_basis"] = models_basis
        row["note"] = (f"used = the figure {binary} prints (its rows say used)" if basis == {"used"}
                       else f"used = 100 - the remaining% {binary} prints")
        row["models_note"] = ("as printed" if basis == {"used"} else "converted from remaining%")
    else:
        row["note"] = (out.strip().splitlines() or ["no answer"])[0][:120]
        if code not in (0,):
            row["note"] = f"exit {code}: {row['note']}"
    return row


def antigravity() -> dict:
    return antigravity_route("agy", "antigravity")


def antigravity2() -> dict:
    """The second Antigravity account: same CLI shape, its own plan quota."""
    return antigravity_route("agy2", "antigravity2")


def codex_login_state(out: str) -> str | None:
    """The signed-in state from `codex login status`, in the words the table wants."""
    low = out.lower()
    if "not logged in" in low:
        return "not signed in"
    if "logged in" in low or "signed in" in low:
        return "signed in"
    return None


def parse_codex(code: int, out: str, timeout: float = DEFAULT_CODEX_TIMEOUT,
                login: str | None = None) -> dict:
    """One row from `codex exec "/status"`.

    A run that never answers is named as that, with the login state when the cheap fallback could report it, rather
    than as `exit 124` — a timeout here is usually the client starting up, not a broken route.
    """
    row = {"route": "codex", "source": "codex exec /status"}
    limit = CODEX_LIMIT_RE.search(out)
    if limit:
        row["note"] = f"limit reached; retry {limit.group(1)}"
        row["limited"] = True
    elif code == 124:
        note = f"no answer in {timeout:g}s (the client may be starting up)"
        row["note"] = f"{note}; {login}" if login else note
        row["limited"] = None
    else:
        row["note"] = (out.strip().splitlines() or ["no answer"])[-1][:120]
        row["limited"] = False
        if code not in (0,):
            row["note"] = f"exit {code}: {row['note']}"
    return row


def codex(spend_turn: bool = False) -> dict:
    """The codex row.

    `codex login status` is the only cheap answer codex has (milliseconds, no model turn), so it is the default and
    reports the signed-in state. `codex exec "/status"` is a real model turn — on this box it spends 30-60 s reading
    the repository in `danger-full-access` — so it runs only when the caller asks for it (`--codex-status`), and then
    it carries the limit/retry line or the "no answer in Ns" note.
    """
    login_code, login_out = run(["codex", "login", "status"], timeout=min(TIMEOUT, 10.0))
    login = codex_login_state(login_out) if login_code == 0 else None
    if not spend_turn:
        row = {"route": "codex", "source": "codex login status", "limited": None}
        if login == "signed in":
            row["note"] = "signed in; codex reports no percentage (see --codex-status)"
        elif login:
            row["note"] = login
        elif login_code == 124:
            row["note"] = f"no answer in {min(TIMEOUT, 10.0):g}s"
        else:
            row["note"] = (login_out.strip().splitlines() or ["no answer"])[0][:120]
        return row
    code, out = run(["codex", "exec", "/status"], timeout=CODEX_TIMEOUT)
    return parse_codex(code, out, CODEX_TIMEOUT, login)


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
    head = [("route", 28), ("5h", 5), ("week", 5), ("month", 6), ("note", 60)]
    line = lambda cells: "  ".join(str(c)[:w].ljust(w) for c, (_, w) in zip(cells, head))
    out = [line([h for h, _ in head]), "-" * sum(w for _, w in head) + "-" * (2 * len(head))]
    for r in rows:
        if r["route"] in ("antigravity", "antigravity2") and "models" in r:
            default = r.get("models_note", "converted from remaining%")
            per_model = r.get("models_basis") or {}
            for who, entry in r["models"].items():
                note = BASIS_NOTE.get(per_model.get(who), default)
                out.append(line([f"{r['route']}:{who}", pct(entry.get("five_hour")), pct(entry.get("week")),
                                 pct(None), note]))
            continue
        if r.get("cost_usd") is not None and all(r.get(k) is None for k in ("five_hour", "week", "month")):
            # A cost answer has no used% columns to fill: the row says what it is instead of looking blank.
            out.append(line([r["route"], "", "", "", r.get("note") or f"estimated cost ${r['cost_usd']:.4f}"]))
            continue
        out.append(line([r["route"], pct(r.get("five_hour")), pct(r.get("week")),
                         pct(r.get("month")), r.get("note", "")]))
    return "\n".join(out)


def select_routes(only: str) -> list[str]:
    """The canonical routes named by `--only`, in table order. An unknown name is an error, not a silent no-op."""
    wanted: list[str] = []
    for token in only.split(","):
        token = token.strip().lower()
        if not token:
            continue
        if token not in ROUTE_ALIASES:
            raise ValueError(f"unknown route {token!r}; choose from {', '.join(ROUTE_ORDER)}")
        key = ROUTE_ALIASES[token]
        if key not in wanted:
            wanted.append(key)
    return [key for key in ROUTE_ORDER if key in wanted]


def main(argv: list[str] | None = None) -> int:
    global TIMEOUT, CODEX_TIMEOUT
    ap = argparse.ArgumentParser(description="Current usage for every model route")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT)
    ap.add_argument("--codex-timeout", type=float, default=CODEX_TIMEOUT,
                    help="timeout for codex's own status turn; the client starts up slower (default 60)")
    ap.add_argument("--codex-status", action="store_true",
                    help="spend codex's status turn (`codex exec /status`) instead of only `codex login status`")
    ap.add_argument("--only", default=",".join(ROUTE_ORDER),
                    help="comma list: claude, personal, antigravity, antigravity2, codex, go (route names work too)")
    args = ap.parse_args(argv)
    TIMEOUT, CODEX_TIMEOUT = args.timeout, args.codex_timeout
    try:
        wanted = select_routes(args.only)
    except ValueError as exc:
        ap.error(str(exc))
    if not wanted:
        ap.error("--only selected no route")
    builders = {"claude": claude,
                "personal": lambda: claude({"CLAUDE_CONFIG_DIR": PERSONAL_CONFIG}),
                "antigravity": antigravity,
                "antigravity2": antigravity2,
                "codex": lambda: codex(args.codex_status),
                "go": opencode_go}
    jobs = {ROUTE_NAME[key]: builders[key] for key in wanted}
    rows: dict[str, dict] = {}
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        futures = {name: pool.submit(fn) for name, fn in jobs.items()}
        for name, fut in futures.items():
            try:
                rows[name] = fut.result()
            except Exception as exc:                                    # noqa: BLE001 - one route never breaks the table
                rows[name] = {"route": name, "note": f"error: {exc!r}"[:120]}
    for row in rows.values():                                          # every row carries the same three fields
        row.setdefault("note", "")
        row.setdefault("limited", None)
        row.setdefault("cost_usd", None)
    table = [rows[ROUTE_NAME[key]] for key in wanted if ROUTE_NAME[key] in rows]
    if args.json:
        print(json.dumps({"routes": table}, indent=1))
    else:
        print(render(table))
        print("\npercentages are USED; Antigravity's are converted from the remaining% agy/agy2 print "
              "(a row that says used is taken as printed)")
    failed = [r["route"] for r in table if str(r.get("note", "")).startswith(("timed out", "not found", "exit",
                                                                             "no answer"))]
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
