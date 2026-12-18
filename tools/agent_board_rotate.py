"""Archive old, closed messages from AGENT_CONVERSATION.md so new sessions don't read the whole board.

Run by an auditor session (/audit) while no build wave is active (JR, 2026-11-10). Messages move verbatim to
docs/agent_board_archive/ (git-ignored, like the board) and keep their M- numbers. What stays on the board:

- the header (everything before the first message);
- the last --keep-last messages (default 40), by position in the file, not by timestamp;
- every CLAIM its owner hasn't released: no later message from the same `(label)` with RELEASE in its Kind that cites
  it, and no later SIGN-OFF from that label, and no SIGN-OFF in the claim's own Kind (a message that signs off holds
  nothing, M-0862) — unless an orchestrator's RELEASE cites it and the claim is stale (older than
  STALE_CLAIM_HOURS, its label silent since, no SIGN-OFF), which is how a dead session's claim is cleared;
- every HANDOFF (or its older spelling HANDOVER) or QUESTION no later message from another label cites; a QUESTION is
  also closed by a later SIGN-OFF from its own `(label)` — the author declaring it will not be answered;
- anything named with --keep.

A `(label)` is the work label, not the model id: `gemini-helium-high (aster-multiseat)` and
`gemini-helium-medium (aster-multiseat)` (or the older `gemini-4-hydrogen-*` ids) are one session, so a
model-variant switch no longer leaves the earlier
CLAIM open for ever. A HANDOFF/QUESTION reply is still judged on the full `model (label)` pair, because a reply from
another model on the same label is another session answering (and the existing test says so).

--reap-stale-hours N (opt-in) is the cleanup sweep: an open CLAIM, HANDOFF or QUESTION older than N hours whose
`(label)` has posted nothing in the last N hours is released as stale, so a board that accumulated zombies can be
shrunk in one deliberate run. An unreadable timestamp is never evidence of staleness unless --reap-unreadable is also
given, and --keep still wins.

The whole read → archive → os.replace runs under the board's own `<board>.lock`, the lock tools/agent_board_post.py
takes, so a post can never land in the file being swapped. Rotation waits --lock-timeout seconds (default 10) for it.

The open-item rules are deliberately loose in the "keep" direction: a wrongly kept message costs a few lines, a wrongly
archived open claim lets someone edit a claimed file. Dry run by default; --apply writes, and a dry run takes the
lock only if the lock file already exists (it writes nothing, so it never creates one).

    python3 -m tools.agent_board_rotate                  # show what would move and what stays open
    python3 -m tools.agent_board_rotate --apply [--keep M-0187 ...] [--keep-last 40]
    python3 -m tools.agent_board_rotate --apply --reap-stale-hours 24 [--keep M-2540 ...]

Appends that land while it runs are kept: the board is replaced by rename, and any bytes another agent appended to the
old file before the rename are copied onto the new one.
"""

import argparse
import contextlib
import fcntl
import os
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta

BOARD = "/home/jrereyi/Project-Mu/AGENT_CONVERSATION.md"
ARCHIVE_DIR = "/home/jrereyi/Project-Mu/docs/agent_board_archive"

# Number, the middle field (the timestamp the writer stamped), and the sender. The sender is the whole
# "model (label)" pair: claude-opus-5-5 (audit) and gemini (audit) are different sessions.
# `M-\d{4,}`: the board reaches M-10000 inside this code's life (S5), and a five-digit number is still a header.
HEADER_RE = re.compile(r"^## (M-\d{4,}) · ([^\n]*?) · from: ([^(\n]*\([^)\n]+\))", re.M)
MSG_START_RE = re.compile(r"^## M-\d{4,} ", re.M)
# The number of a message the loose start pattern accepted, whatever its header's other fields look like.
NUM_RE = re.compile(r"^## (M-\d{4,}) ")
# The Kind line often carries its Re: on the same line ("**Kind:** NOTICE / RELEASE · **Re:** M-0458 (CLAIM)").
# Read the whole field to the end of the line and cut the Re: off it, or the Re: text lands in the Kind and a
# "(CLAIM)" in it reads as an open claim. Reading only up to the first separator (the old regex) also dropped every
# kind after it, so "NOTICE · SIGN-OFF" read as a NOTICE and "NOTICE · CLAIM" as a NOTICE that held nothing.
KIND_RE = re.compile(r"^\*\*Kind:\*\*[ \t]*(.*)$", re.M)
# The Re: that follows the kinds in the same field, usually inside the bold ("NOTICE · **CLAIM · Re:** M-0982 …").
KIND_STOP_RE = re.compile(r"(?i)\bRe:")
# The header's kinds are separated by a middle dot, a slash, a plus or a comma ("NOTICE / RELEASE / SIGN-OFF").
KIND_SPLIT_RE = re.compile(r"[·/+]|,(?=\s|$)")
REF_RE = re.compile(r"M-(\d{4,})")
# "M-0245 … M-0252", "M-0245..M-0252", "M-0245–M-0252", "M-0245 to M-0252"
RANGE_RE = re.compile(r"M-(\d{4,})\s*(?:…|\.\.\.?|–|—|-|to)\s*M-(\d{4,})")
# The `(label)` of a sender: the work label, the same across model variants.
SENDER_LABEL_RE = re.compile(r"\(([^()]*)\)")
# The reasoning-effort suffix a model id carries (`gemini-helium-high`, `gemini-4-hydrogen-high`, `...-xhigh`);
# a variant switch on one label is the same session, so it is stripped before two senders' model families are compared.
MODEL_VARIANT_RE = re.compile(r"-(?:low|medium|high|xhigh)$")
# One home for the board's older spellings of a kind: parse_kinds normalises them, so every reader of a Kind (this
# tool's open-item rules and the sign-off hint) sees the same token.
KIND_ALIASES = {"HANDOVER": "HANDOFF"}
# The orchestrator's label, "deepseek-v4.1-flash (orchestrator-4)". It may record the release of a claim whose owner
# is gone; STALE_CLAIM_HOURS is how long the owner must have been silent for that to be allowed (JR, 2026-11-17).
ORCHESTRATOR_RE = re.compile(r"\(orchestrator-\d+\)")
STALE_CLAIM_HOURS = 24
LOCK_POLL_SECONDS = 0.05


@dataclass
class Message:
    num: str
    label: str
    kind: str
    text: str
    refs: set = field(default_factory=set)
    kinds: tuple = ()


def parse_kinds(field):
    """(display, kinds) for a Kind field: the field as the board shows it, and every kind it names.

    A Kind is one or more of the header's kinds, separated by ·, /, + or a comma, usually with markdown bold and
    often with a Re: on the same line ("NOTICE · QUESTION · **RELEASE** · **Re:** M-1110 (my CLAIM)"). The kinds
    are matched one by one (`"SIGN-OFF" in msg.kinds`), never as a substring of the whole field: stopping at the
    first separator lost every later kind, and a "(CLAIM)" in a qualifier would read as a live claim.

    HANDOVER is normalised to HANDOFF here, once, and the display field keeps the word the message used. The board
    wrote a hand-off that way three times (M-0326, M-0399, M-1011) and every one is the HANDOFF the header defines
    (audit, M-1189). One normalisation is what stops rotation's open_items and the sign-off hint drifting apart by
    each checking both spellings for itself.
    """
    text = KIND_STOP_RE.split((field or "").replace("**", " "), 1)[0]
    display = " ".join(text.split()).strip(" ·/+,—–-")
    tokens = KIND_SPLIT_RE.split(re.sub(r"\([^)]*\)", " ", display))
    kinds = tuple(KIND_ALIASES.get(t.strip().upper(), t.strip().upper()) for t in tokens if t.strip())
    return display, kinds


def header_fields(chunk):
    """(number, timestamp, sender) from a message's own header line; ("", "", "") when it has none.

    The same pattern split_board matches with, so a message the board parser accepted is read here the same way.
    A message with no readable header has label "?" in split_board, and no timestamp or sender here.
    """
    h = HEADER_RE.match(chunk)
    return (h.group(1), h.group(2).strip(), h.group(3).strip()) if h else ("", "", "")


def bare_label(sender):
    """The `(label)` half of a board sender, `model (label)` → `label`, casefolded; "" when there is none.

    A session may change model id without changing work — `gemini-helium-high (aster-multiseat)` to
    `gemini-helium-medium (aster-multiseat)` — and that is the same session holding the same files. Claims and
    questions are closed on this; hand-off and question *replies* stay on the full `model (label)` pair, which the
    existing rule requires (`test_same_label_on_another_model_is_another_session`).
    """
    found = SENDER_LABEL_RE.findall(sender or "")
    return found[-1].strip().casefold() if found else (sender or "").strip().casefold()


def sender_family(sender):
    """`(label, model family)` for a board sender, so one label on another model is another session.

    A label is shared across models — `audit` ran claude, gemini and gpt; `audit-c1` claude then gemini — so a
    SIGN-OFF from a different model under the same label releases nothing of another session's. A model *variant*
    switch (`gemini-helium-high` -> `-medium`, or the older `gemini-4-hydrogen-high` -> `-medium`) is the same
    session and does close it, which is the case
    `aster-multiseat` needed. The family is the model id with its `-low|-medium|-high|-xhigh` suffix removed.
    """
    found = SENDER_LABEL_RE.findall(sender or "")
    label = found[-1].strip().casefold() if found else ""
    model = MODEL_VARIANT_RE.sub("", (sender or "").split("(")[0].strip()).strip().casefold()
    return (label or model, model)


def split_board(text):
    starts = [m.start() for m in MSG_START_RE.finditer(text)]
    if not starts:
        return text, []
    header, msgs = text[: starts[0]], []
    for i, s in enumerate(starts):
        chunk = text[s : starts[i + 1] if i + 1 < len(starts) else len(text)]
        h = HEADER_RE.match(chunk)
        n = NUM_RE.match(chunk)
        num = n.group(1) if n else ""
        label = h.group(3).strip() if h else "?"
        k = KIND_RE.search(chunk)
        kind, kinds = parse_kinds(k.group(1) if k else "")
        refs = {f"M-{n}" for n in REF_RE.findall(chunk)}
        for a, b in RANGE_RE.findall(chunk):
            low, high = int(a), int(b)
            if low < high and high - low < 200:
                width = max(4, len(a), len(b))
                refs |= {f"M-{n:0{width}d}" for n in range(low, high + 1)}
        refs.discard(num)
        msgs.append(Message(num, label, kind, chunk, refs, kinds))
    return header, msgs


def message_time(m):
    """The message's own stamp as a naive local datetime, or None when it has none readable.

    Accepts both board-local timestamps (`YYYY-MM-DD HH:MM TZ`) and ISO UTC timestamps
    (`YYYY-MM-DDTHH:MM:SSZ` / `+00:00`) from `mu_coord` projections, converting aware timestamps
    to naive local time so comparisons against `datetime.now()` stay valid.
    The board carries a few unreadable stamps (`2026-11-11 08:0?`, the literal `${NOW}` of an unexpanded heredoc).
    An unreadable stamp is never evidence of staleness, so every caller that asks "is this old?" keeps the claim.
    """
    stamp = header_fields(m.text)[1]
    if not stamp:
        return None
    try:
        return datetime.strptime(stamp[:16], "%Y-%m-%d %H:%M")
    except ValueError:
        pass
    if "T" in stamp or ":" in stamp:
        try:
            normalized = stamp[:-1] + "+00:00" if stamp.endswith(("Z", "z")) else stamp
            parsed = datetime.fromisoformat(normalized)
            if parsed.tzinfo is not None:
                return parsed.astimezone().replace(tzinfo=None)
            return parsed
        except ValueError:
            return None
    return None


def released_by_orchestrator(m, later, now):
    """True when an orchestrator's RELEASE cites this CLAIM and the claim is stale (JR, 2026-11-17).

    The board header's rule is "only the owner or the orchestrator releases a claim", but open_items honoured only
    the owner — a later message from the claim's *own* label. So an orchestrator recording the death of
    `builder-9`'s or `p2-tuning`'s claim changed nothing, and those claims stayed for ever: the floor of ~84 open
    messages that stopped every rotation from shrinking the file (M-1828 recorded four such releases and none of
    them took effect; M-1848 and M-1911 counted the cost).

    Staleness is what makes it safe, and every part of it is required: the claim is older than
    STALE_CLAIM_HOURS, its label has posted nothing in the last STALE_CLAIM_HOURS, and there is no SIGN-OFF from
    that label (the ordinary rule already releases that case, so it never reaches here). Silence is measured over
    the window, not "since this exact claim": a label that died after its fifth claim leaves all five dead, and
    requiring silence since each one left the older four on the board for ever (the simulation of 2026-11-17 kept
    45 of them with a per-claim rule and 8 with this one). A live session's claim cannot be dropped by another
    session's notice, and an unreadable stamp proves nothing, so the claim stays.
    """
    if not any(ORCHESTRATOR_RE.search(n.label) and "RELEASE" in n.kinds and m.num in n.refs for n in later):
        return False
    for n in later:
        if bare_label(n.label) != bare_label(m.label):
            continue
        spoken = message_time(n)
        if spoken is None or now - spoken < timedelta(hours=STALE_CLAIM_HOURS):
            return False
    born = message_time(m)
    return born is not None and now - born >= timedelta(hours=STALE_CLAIM_HOURS)


def open_items(msgs, now=None):
    """{index: reason} for CLAIMs, HANDOFFs and QUESTIONs that still look open.

    Kinds are read from parse_kinds, so HANDOVER has already been normalised to HANDOFF and this is the only place
    the open-item rules live.
    """
    now = now or datetime.now()
    reasons = {}
    for i, m in enumerate(msgs):
        later = msgs[i + 1 :]
        if "CLAIM" in m.kinds and "SIGN-OFF" not in m.kinds:
            # A message's own SIGN-OFF releases its own CLAIM: by the header a SIGN-OFF "is the declaration that
            # the session holds nothing", so "NOTICE / SIGN-OFF / CLAIM" (M-0862) cannot still hold files. Only a
            # later message used to count, which kept that one on the board forever while the sign-off report
            # called the same label signed off.
            # The owner is the `(label)`, not the model id: a session that switched model variant still releases
            # its own claim (aster-multiseat, high → medium).
            released = any(
                sender_family(n.label) == sender_family(m.label)
                and ("SIGN-OFF" in n.kinds or ("RELEASE" in n.kinds and m.num in n.refs))
                for n in later
            )
            if not released:
                released = released_by_orchestrator(m, later, now)
            if not released:
                reasons[i] = f"CLAIM by {m.label}, not released"
        if "HANDOFF" in m.kinds or "QUESTION" in m.kinds:
            # A reply is still judged on the full `model (label)` pair: another model on the same label is another
            # session (existing test). A QUESTION alone is additionally closed by its author's later SIGN-OFF: the
            # author has declared it will not be answered, so it is not open work for anybody else.
            answered = any(n.label != m.label and m.num in n.refs for n in later)
            if not answered and "QUESTION" in m.kinds:
                answered = any(
                    sender_family(n.label) == sender_family(m.label) and "SIGN-OFF" in n.kinds for n in later
                )
            if not answered:
                reasons[i] = f"{'HANDOFF' if 'HANDOFF' in m.kinds else 'QUESTION'} from {m.label}, no reply cites it"
    return reasons


def reap_stale(msgs, reasons, hours, *, now=None, unreadable=False, keep=frozenset()):
    """Drop from `reasons` every item older than `hours` whose `(label)` has been silent for `hours`.

    This is the opt-in cleanup sweep (`--reap-stale-hours`), not the ordinary rule: it says "nobody is coming back
    for this", which only elapsed time and silence can support. An item whose own stamp is unreadable proves no
    age, and a label whose activity cannot be read proves no silence, so both keep it unless `unreadable` says
    those unreadable stamps count as old/silent (`--reap-unreadable`). `keep` is `--keep`: never reaped.
    """
    now = now or datetime.now()
    window = timedelta(hours=hours)
    reaped = {}
    for i in sorted(reasons):
        m = msgs[i]
        if m.num in keep:
            continue
        born = message_time(m)
        if born is None and not unreadable:
            continue
        if born is not None and now - born < window:
            continue
        quiet = True
        for n in msgs:
            if bare_label(n.label) != bare_label(m.label):
                continue
            spoken = message_time(n)
            if spoken is None:
                if unreadable:
                    continue
                quiet = False
                break
            if now - spoken < window:
                quiet = False
                break
        if quiet:
            reaped[i] = reasons.pop(i)
    return reaped


def plan(msgs, keep_last, keep, *, reap_hours=None, reap_unreadable=False, now=None):
    """(stay, move, reasons, reaped): the indices that stay and move, why each stayed, and what the reaper released."""
    reasons = open_items(msgs, now)
    reaped = {}
    if reap_hours is not None:
        reaped = reap_stale(msgs, reasons, reap_hours, now=now, unreadable=reap_unreadable, keep=set(keep))
    for i, m in enumerate(msgs):
        if m.num in keep:
            reasons.setdefault(i, "--keep")
    tail = set(range(max(0, len(msgs) - keep_last), len(msgs)))
    stay = sorted(tail | set(reasons))
    move = [i for i in range(len(msgs)) if i not in tail and i not in reasons]
    return stay, move, reasons, reaped


def first_line(m):
    return m.text.split("\n", 1)[0][3:]


@contextlib.contextmanager
def board_lock(path, timeout, *, create=True):
    """An exclusive flock on the board's `<board>.lock`, held for the block; raises RuntimeError on timeout.

    It is the same lock file tools/agent_board_post.py takes, so a post and a rotation cannot both win: the post
    either waits for the swap or lands afterwards, never into the file being replaced. `create=False` (a dry run,
    which writes nothing) takes the lock only when it already exists, so a read-only run never leaves a `.lock`
    behind beside a board it was only asked to inspect.
    """
    if not create and not os.path.exists(path):
        yield None
        return
    try:
        handle = open(path, "a+", encoding="utf-8")
    except OSError as exc:
        raise RuntimeError(f"cannot open the board lock {path}: {exc}")
    deadline = time.monotonic() + max(0.0, timeout)
    try:
        while True:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise RuntimeError(f"cannot take the board lock {path} within {timeout:g}s; nothing archived")
                time.sleep(LOCK_POLL_SECONDS)
        yield handle
    finally:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            handle.close()


def rotate(a):
    """One rotation under the caller's lock: report what moves, and with `--apply` write the archive and swap."""
    fd = os.open(a.board, os.O_RDONLY)
    with os.fdopen(fd, "r", encoding="utf-8", closefd=False) as f:
        text = f.read()
    read_len = len(text.encode("utf-8"))
    header, msgs = split_board(text)
    stay, move, reasons, reaped = plan(msgs, a.keep_last, set(a.keep),
                                       reap_hours=a.reap_stale_hours,
                                       reap_unreadable=a.reap_unreadable)

    older_open = [i for i in sorted(reasons) if i < len(msgs) - a.keep_last]
    print(f"{len(msgs)} messages: {len(move)} to archive, {len(stay)} stay "
          f"({len(stay) - len(older_open)} newest + {len(older_open)} older ones still open).")
    if a.reap_stale_hours is not None:
        print(f"Reaped as stale (silent for {a.reap_stale_hours:g}h): {len(reaped)}")
        for i in sorted(reaped):
            print(f"  {first_line(msgs[i])}\n      -> {reaped[i]}")
    print("\nStaying as open (check these; pass --keep for anything else still live):")
    for i in older_open:
        print(f"  {first_line(msgs[i])}\n      -> {reasons[i]}")
    if not move:
        print("\nNothing to archive.")
        os.close(fd)
        return 0
    lo, hi = msgs[move[0]].num, msgs[move[-1]].num
    out = os.path.join(a.archive_dir, f"AGENT_CONVERSATION_{lo}_to_{hi}.md")
    print(f"\nArchive: {out}")
    if not a.apply:
        print("Dry run; nothing written. Re-run with --apply.")
        os.close(fd)
        return 0

    os.makedirs(a.archive_dir, exist_ok=True)
    if os.path.exists(out):
        sys.exit(f"{out} already exists; refusing to overwrite")
    stamp = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M %Z")
    arch = (f"# Agent board archive: {lo} to {hi}\n\nMoved verbatim from {a.board} on {stamp} by "
            f"tools/agent_board_rotate.py. Messages that were still open, and the newest ones, stayed on the board, "
            f"so a few numbers in this range are there instead.\n\n---\n\n")
    arch += "".join(msgs[i].text for i in move)
    new = header + "".join(msgs[i].text for i in stay)
    # Nothing lost: every message is in exactly one of the two.
    assert sorted(move + stay) == list(range(len(msgs)))
    assert len(arch) > len("".join(msgs[i].text for i in move)) and new.startswith(header)

    with open(out, "w", encoding="utf-8") as f:
        f.write(arch)
    tmp = a.board + ".rotate-tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(new)
        os.lseek(fd, read_len, os.SEEK_SET)
        late = os.read(fd, 1 << 24)
        if late:
            f.write(late.decode("utf-8"))
    os.replace(tmp, a.board)
    # A writer that opened the old file just before the rename lands in the old inode; copy that across too. The
    # board lock keeps a `post` out of this window, but a hand append (`cat >>`) takes no lock.
    os.lseek(fd, read_len + len(late), os.SEEK_SET)
    later = os.read(fd, 1 << 24)
    os.close(fd)
    if later:
        with open(a.board, "a", encoding="utf-8") as f:
            f.write(later.decode("utf-8"))
    print(f"Done: archived {len(move)} messages; the board kept {len(stay)}"
          f"{' plus late appends' if late or later else ''}.")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--apply", action="store_true", help="write the archive and the trimmed board (default: dry run)")
    ap.add_argument("--keep-last", type=int, default=40, help="always keep this many of the newest messages")
    ap.add_argument("--keep", nargs="*", default=[], help="extra message numbers to keep, e.g. M-0187")
    ap.add_argument("--board", default=BOARD)
    ap.add_argument("--archive-dir", default=ARCHIVE_DIR)
    ap.add_argument("--lock-timeout", type=float, default=10,
                    help="seconds to wait for the board's own .lock (default 10)")
    ap.add_argument("--reap-stale-hours", type=float, default=None, metavar="N",
                    help="opt-in sweep: release CLAIM/HANDOFF/QUESTION items older than N hours whose label has "
                         "posted nothing in those N hours")
    ap.add_argument("--reap-unreadable", action="store_true",
                    help="with --reap-stale-hours, treat an unreadable timestamp as old/silent instead of proof")
    a = ap.parse_args(argv)

    try:
        with board_lock(a.board + ".lock", a.lock_timeout, create=a.apply):
            return rotate(a)
    except RuntimeError as exc:
        sys.exit(str(exc))


if __name__ == "__main__":
    sys.exit(main())
