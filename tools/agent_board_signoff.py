"""Which session labels on AGENT_CONVERSATION.md have not signed off?

A finished session posts exactly one `Kind: SIGN-OFF` message to the board (kind and five-line shape in the board
header, condition in CLAUDE.md § "Talking to other agents" 4, the builder's in .claude/skills/builder/SKILL.md § 5).
A session that has not posted it is still open, and nothing else on the board tells a finished session from an idle
one — that is the defect this tool answers (JR, 2026-11-13).

A label is read once, at its **newest message by file position**: a label is signed off when that message's Kind
names SIGN-OFF — a header can carry several kinds, and "NOTICE · SIGN-OFF" is a sign-off — and open when it has
any message and the newest is not. Position, never the M- number, decides: numbers
are reused, and a rotation keeps the newest 40 messages plus every still-open claim, so an older message can sit
after a newer number. The label is the parenthesised part of `from:` (`deepseek-v4.1-flash (builder-2)` → label
`builder-2`); the model that wrote the newest message is reported alongside it, because the label, not the model,
names the work.

Parsing is tools.agent_board_rotate's own (`split_board` + `header_fields`), so this never disagrees with the
rotation about where a message starts or who sent it.

    python3 -m tools.agent_board_signoff                        # one line per open label, oldest first
    python3 -m tools.agent_board_signoff --json                 # for the orchestrator's sweep
    python3 -m tools.agent_board_signoff --strict --stale-minutes 120

--board defaults to $AGENT_BOARD, else the main checkout's board. --strict exits 1 when any label is open (default
exits 0). --stale-minutes only narrows what is shown, never the gate: a label whose newest message is younger than
N minutes (or carries no readable timestamp) is left out of the report, but --strict still exits 1 while any label
is open, so a sweep can never hide an open session from a gate. A SIGN-OFF whose body names no claim release or no
open-work line (both lines of the five-line shape) is reported as a warning, never a failure.
"""

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime

from tools.agent_board_rotate import BOARD, header_fields, split_board

# "deepseek-v4.1-flash (builder-2)" -> model, label.
SENDER_RE = re.compile(r"^(?P<model>.*?)\s*\((?P<label>[^)]*)\)$")
# A commit sha: 7-40 hex digits that are not part of a longer word (M- numbers and dates are too short to match).
SHA_RE = re.compile(r"(?<![0-9a-fA-F])[0-9a-f]{7,40}(?![0-9a-fA-F])")
# The five-line SIGN-OFF shape's two lines this tool can check: a claim release and an open-work line. Real
# sign-offs word them their own way ("CLAIM RELEASED: P8-17", "Claims: NONE held", "Claims RELEASED", "Awaiting
# re-check, open to audit-c1", "space.json waiting on JR", "What is left on P8-12"), so the check looks for the
# statement, not for the shape's own labels — and only warns when the body names neither wording.
RELEASE_LINE_RE = re.compile(
    r"(?i)\breleased\b|\bclaim release\b|\bno claims?\b"
    r"|\bclaims?\b[^\n]{0,24}?\b(?:none|nothing|free|returned)\b"     # "Claims: none held", "Claims — nothing"
)
OPEN_LINE_RE = re.compile(
    r"(?i)\bopen\b|\bawaiting\b|\bwaiting on\b|\bleft\b|\bown(?:s|er)?\b|\bowed\b|\b(?:not yet|yet to)\b"
)
# Board timestamps are "YYYY-MM-DD HH:MM TZ"; the zone is whatever `date` wrote, so read the clock and ignore it.
STAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}")


@dataclass
class OpenLabel:
    label: str
    model: str
    number: str
    timestamp: str
    kind: str
    age_minutes: float | None
    hint: str


@dataclass
class SignOffWarning:
    number: str
    label: str
    missing: list = field(default_factory=list)


@dataclass
class Report:
    board: str
    labels: int = 0
    signed_off: int = 0
    open_total: int = 0
    open_labels: list = field(default_factory=list)
    warnings: list = field(default_factory=list)


def split_sender(sender):
    """('deepseek-v4.1-flash', 'builder-2') from a board sender; ('', sender) when it is not `model (label)`."""
    m = SENDER_RE.match(sender or "")
    return (m.group("model").strip(), m.group("label").strip()) if m else ("", (sender or "").strip())


def kind_of(msg):
    """The Kind field for display: every kind the header names ("NOTICE · SIGN-OFF"), one line."""
    return (msg.kind or "").strip()


def age_minutes(timestamp, now=None):
    """Minutes since a board timestamp, or None when it has none this tool can read.

    A stamp ahead of this machine's clock (a session whose clock ran ahead) reads 0, not a negative age.
    """
    if not STAMP_RE.match(timestamp or ""):
        return None
    try:
        then = datetime.strptime(timestamp[:16], "%Y-%m-%d %H:%M")
    except ValueError:
        return None
    return max(0.0, round(((now or datetime.now()) - then).total_seconds() / 60.0, 1))


def newest_by_label(messages):
    """{label: (index, message, model)} for each label's newest message, by file position."""
    newest = {}
    for index, msg in enumerate(messages):
        _num, _timestamp, sender = header_fields(msg.text)
        model, label = split_sender(sender or msg.label)
        if not label or label == "?":
            continue
        newest[label] = (index, msg, model)
    return newest


def hint_for(msg):
    """What the newest message says about the label, in the words an orchestrator sweeps for."""
    if "SIGN-OFF" in msg.kinds:
        return "signed off"
    # A live claim outranks a release or a sha in the same message: the label still holds files.
    if "CLAIM" in msg.kinds or "QUESTION" in msg.kinds:
        return "still working"
    if "HANDOFF" in msg.kinds or "HANDOVER" in msg.kinds:
        return "handed over"
    if "RELEASE" in msg.kinds:
        return "looks finished, no SIGN-OFF"
    if "NOTICE" in msg.kinds and SHA_RE.search(msg.text.partition("\n")[2]):
        return "looks finished, no SIGN-OFF"
    return "no SIGN-OFF"


def signoff_warnings(messages):
    """Warnings for SIGN-OFFs that do not carry the five-line shape's release and open-work lines."""
    warnings = []
    for msg in messages:
        if "SIGN-OFF" not in msg.kinds:
            continue
        _num, _timestamp, sender = header_fields(msg.text)
        _model, label = split_sender(sender or msg.label)
        body = msg.text.partition("\n")[2]
        missing = []
        if not RELEASE_LINE_RE.search(body):
            missing.append("claims released")
        if not OPEN_LINE_RE.search(body):
            missing.append("open work")
        if missing:
            warnings.append(SignOffWarning(msg.num, label or "?", missing))
    return warnings


def build_report(text, board, now=None, stale_minutes=None):
    """The report for one board's text. `open_labels` is filtered by stale_minutes; `open_total` is not."""
    _header, messages = split_board(text)
    newest = newest_by_label(messages)
    now = now or datetime.now()
    report = Report(board=board, labels=len(newest), warnings=signoff_warnings(messages))
    for label, (_index, msg, model) in newest.items():
        if "SIGN-OFF" in msg.kinds:
            report.signed_off += 1
            continue
        report.open_total += 1
        _num, timestamp, _sender = header_fields(msg.text)
        age = age_minutes(timestamp, now)
        if stale_minutes is not None and (age is None or age <= stale_minutes):
            continue
        report.open_labels.append(OpenLabel(label, model, msg.num, timestamp, kind_of(msg), age, hint_for(msg)))
    # Oldest first, so the session silent longest is read first; an unreadable timestamp goes last rather than first.
    report.open_labels.sort(key=lambda o: (o.age_minutes is None, -(o.age_minutes or 0.0), o.label))
    return report


def as_dict(report, stale_minutes):
    return {
        "board": report.board,
        "labels": report.labels,
        "signed_off": report.signed_off,
        "open": report.open_total,
        "shown": len(report.open_labels),
        "stale_minutes": stale_minutes,
        "open_labels": [
            {
                "label": o.label,
                "model": o.model,
                "number": o.number,
                "timestamp": o.timestamp,
                "kind": o.kind,
                "age_minutes": o.age_minutes,
                "hint": o.hint,
            }
            for o in report.open_labels
        ],
        "warnings": [
            {"number": w.number, "label": w.label, "missing": list(w.missing)} for w in report.warnings
        ],
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--board", default=os.environ.get("AGENT_BOARD", BOARD),
                    help="board to read (default $AGENT_BOARD, else the main checkout's AGENT_CONVERSATION.md)")
    ap.add_argument("--json", action="store_true", help="machine-readable report for the orchestrator's sweep")
    ap.add_argument("--strict", action="store_true", help="exit 1 when any label is open (default exits 0)")
    ap.add_argument("--stale-minutes", type=float, default=None,
                    help="only show labels whose newest message is older than this many minutes")
    args = ap.parse_args(argv)

    try:
        with open(args.board, "r", encoding="utf-8") as f:
            text = f.read()
    except OSError as exc:
        ap.exit(2, f"Cannot read the agent board {args.board}: {exc}\n")

    report = build_report(text, args.board, stale_minutes=args.stale_minutes)

    if args.json:
        print(json.dumps(as_dict(report, args.stale_minutes), indent=2))
    else:
        for o in report.open_labels:
            age = f"{o.age_minutes:.0f}m" if o.age_minutes is not None else "?m"
            print(f"{o.label}  {o.number}  {o.timestamp or '?'}  {o.kind or '?'}  {age}  {o.hint}")
        for w in report.warnings:
            print(f"warning: {w.number} ({w.label}): SIGN-OFF names no {', no '.join(w.missing)}")
        summary = f"{report.open_total} open, {report.signed_off} signed off, {report.labels} labels"
        if args.stale_minutes is not None:
            summary += (f"; showing {len(report.open_labels)} older than {args.stale_minutes:g}m"
                        f" ({report.open_total - len(report.open_labels)} hidden)")
        if report.warnings:
            summary += f"; {len(report.warnings)} warning(s)"
        print(summary)

    return 1 if args.strict and report.open_total else 0


if __name__ == "__main__":
    sys.exit(main())
