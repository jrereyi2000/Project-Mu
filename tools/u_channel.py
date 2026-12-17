#!/usr/bin/env python3
"""The U-channel: a covert, DM-only side channel for uncensored sessions and JR.

Why it exists.  The main board is fine for most work, but body-reference prompts
speak in terms the sanitized public wording avoids, and the detail is noise to
everyone not building them.  So the channel keeps the detail here and leaves one
sanitized pointer line per message on the plane (topic `u`, DM recipients only).

The rules this module enforces (docs/reference/U_CHANNEL.md):

* every member label ends in `-u` and its peer is the same label without it;
* the topic is always `u`;
* membership is an explicit registry entry plus a handshake from the peer or JR;
* a non-registered label cannot post, read or be addressed;
* bodies live in the channel (artifact + local archive); the plane only carries a
  one-line pointer, so the public board never sees the full text.

Registry and message archive, all git-ignored:

    data/coord/u/labels.json      the registry (members, status, handshakes)
    data/coord/u/messages.jsonl   one metadata line per channel message
    data/coord/u/messages/U-0001.md   the body of U-0001
    data/coord/u/state/<label>.json   read cursors, so `inbox` is unread-only

Commands: init, register, join, post, inbox, watch, leave, public-notice,
status.  Run `python3 -m tools.u_channel <command> --help` for the flags.
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIR_ENV = "MU_U_CHANNEL_DIR"
CHANNEL = "u"
TOPIC = "u"
SUFFIX = "-u"
JR = "jr"
MODEL = "deepseek-v4-1-flash-uncensored"
KINDS = ("NOTICE", "QUESTION", "ANSWER", "HANDOFF", "RELEASE", "CLAIM")
POINTER_MAX = 200
BODY_MAX = 120_000

LABEL_RE = re.compile(r"^[a-z0-9][a-z0-9-]*[a-z0-9]$")

# Terms that the sanitized public wording avoids, with the neutral replacement.
# The scanner warns on a hit; `public-notice --strict` refuses instead.
EXPLICIT_TERMS = {
    "areola": "areola (neutral: keep, or say chest proportions)",
    "nipple": "nipple",
    "underboob": "under-chest",
    "cleavage": "front line",
    "bust": "chest / upper-torso proportion",
    "bustline": "chest-line proportion",
    "bra": "plain undergarment (top)",
    "bralette": "plain undergarment (top)",
    "panty": "plain undergarment (bottom)",
    "panties": "plain undergarment (bottom)",
    "thong": "brief-style plain undergarment",
    "g-string": "brief-style plain undergarment",
    "bodysuit": "one-piece plain undergarment",
    "crotch": "lower front of the garment",
    "pelvis": "hip line",
    "glute": "rear proportion",
    "glutes": "rear proportion",
    "gluteal": "rear proportion",
    "buttocks": "rear",
    "rump": "rear",
    "cameltoe": "front seam",
    "cup size": "cup size",
}
TERM_RE = re.compile("|".join(sorted((re.escape(t) for t in EXPLICIT_TERMS), key=len, reverse=True)),
                     re.IGNORECASE)


# --------------------------------------------------------------------------- store

class UError(RuntimeError):
    """A refused channel operation, with the fix in the message."""


def channel_dir() -> Path:
    override = os.environ.get(DIR_ENV)
    return Path(override).expanduser().resolve() if override else ROOT / "data" / "coord" / CHANNEL


def _dry(args) -> bool:
    """--dry-run, or MU_U_DRY_RUN=1 for a whole test run, keeps everything off the plane."""
    return bool(getattr(args, "dry_run", False)) or os.environ.get("MU_U_DRY_RUN") == "1"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@contextmanager
def _lock(root: Path):
    root.mkdir(parents=True, exist_ok=True)
    with open(root / ".lock", "a+") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def _write_atomic(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _empty_registry() -> dict:
    return {"version": 1, "channel": CHANNEL, "topic": TOPIC, "suffix": SUFFIX,
            "next_message": 1, "members": {JR: {"label": JR, "status": "joined", "role": "human",
                                                "joined_at": _now(), "handshake": {"by": "jr", "via": "jr"}}}}


def load_registry(root: Path, *, create: bool = False) -> dict:
    path = root / "labels.json"
    if not path.exists():
        if not create:
            raise UError(f"no channel registry at {path}; run `init` (or `join`, which creates one)")
        _write_atomic(path, json.dumps(_empty_registry(), indent=2) + "\n")
    return json.loads(path.read_text(encoding="utf-8"))


def save_registry(root: Path, registry: dict):
    _write_atomic(root / "labels.json", json.dumps(registry, indent=2) + "\n")


def _check_label(label: str) -> str:
    """A channel identity is a session label ending in `-u`, its plain peer, or `jr`."""
    label = (label or "").strip()
    if label == JR:
        return label
    if not LABEL_RE.match(label):
        raise UError(f"{label!r} is not a kebab-case label")
    return label


def peer_of(label: str) -> str:
    return label[: -len(SUFFIX)] if label.endswith(SUFFIX) else label


def require_suffix(label: str) -> str:
    """A label that *joins* must end in `-u`; the plain peer is only ever addressed, never registered."""
    label = _check_label(label)
    if not label.endswith(SUFFIX) or len(label) <= len(SUFFIX):
        raise UError(f"{label!r} does not carry the channel suffix {SUFFIX!r}; a session joins as "
                     f"{label}{SUFFIX}")
    return label


def members(registry: dict, status: str | None = "joined") -> dict:
    out = registry.get("members", {})
    return {k: v for k, v in out.items() if status is None or v.get("status") == status}


def identity(registry: dict, name: str, *, joined: bool = True) -> dict:
    """Resolve `name` to a member entry: the `-u` session itself, or a member's plain peer."""
    name = _check_label(name)
    entry = registry.get("members", {}).get(name)
    if entry is None:
        twins = [e for e in registry.get("members", {}).values() if e.get("peer") == name]
        twin = next((e for e in twins if e.get("status") == "joined"), twins[0] if twins else None)
        if twin is None:
            member = name if name.endswith(SUFFIX) else name + SUFFIX
            raise UError(f"{name!r} is not in the registry; a session joins with `register {member}` then "
                         f"`join {member} --by <peer|jr>`")
        entry = {"label": twin["peer"], "peer": twin["peer"], "status": twin.get("status"), "twin": twin["label"],
                 "model": twin.get("model") or MODEL}
    if joined and entry.get("status") != "joined":
        raise UError(f"{name!r} is {entry.get('status') or 'pending'}, not joined; a peer or JR approves with "
                     f"`join {name} --by <peer|jr>`")
    return entry


def recipient(registry: dict, name: str) -> dict:
    """A recipient may be `jr`, a joined `-u` member, or a registered peer whose twin has not joined yet.

    The plain peer is what an unjoined or already-joined parent session is addressed by, and letting it
    receive before it joins is what makes the handshake itself deliverable.
    """
    name = _check_label(name)
    if name == JR:
        return identity(registry, name)
    if registry.get("members", {}).get(name) is not None:
        return identity(registry, name)
    twin = next((e for e in registry.get("members", {}).values() if e.get("peer") == name), None)
    if twin is None:
        raise UError(f"{name!r} is not in the registry; a session joins with `register {name}{SUFFIX}` then "
                     f"`join {name}{SUFFIX} --by <peer|jr>`")
    return {"label": name, "peer": name, "status": twin.get("status"), "twin": twin["label"]}


# --------------------------------------------------------------------------- plane

def _client():
    from tools.mu_coord.client import CoordClient
    return CoordClient()


def _plane_register(client, label: str, model: str):
    client.register_session(label, model, "deepseek", "researcher", os.environ.get("MU_BOX", "pc1"),
                            harness="opencode", conversation_id=os.environ.get("MU_OPENCODE_SESSION"),
                            allow_reopen=True)


def _plane_post(client, *, label: str, model: str, kind: str, pointer: str, to: list[str], artifact: str):
    return client.post_message(label, model, kind, pointer, topic=TOPIC, to_labels=to, artifact_path=artifact)


# --------------------------------------------------------------------------- messages

def _allocate(root: Path, registry: dict) -> str:
    number = int(registry.get("next_message") or 1)
    registry["next_message"] = number + 1
    return f"U-{number:04d}"


def _record(root: Path, record: dict, body: str):
    (root / "messages").mkdir(parents=True, exist_ok=True)
    _write_atomic(root / "messages" / f"{record['id']}.md", body if body.endswith("\n") else body + "\n")
    with open(root / "messages.jsonl", "a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, separators=(",", ":")) + "\n")


def read_records(root: Path) -> list[dict]:
    path = root / "messages.jsonl"
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            out.append(json.loads(line))
    return out


def read_body(root: Path, message_id: str) -> str:
    path = root / "messages" / f"{message_id}.md"
    if not path.exists():
        raise UError(f"no stored body for {message_id}")
    return path.read_text(encoding="utf-8")


def _state_path(root: Path, label: str) -> Path:
    return root / "state" / f"{label}.json"


def load_state(root: Path, label: str) -> dict:
    path = _state_path(root, label)
    if not path.exists():
        return {"read": []}
    return json.loads(path.read_text(encoding="utf-8"))


def save_state(root: Path, label: str, state: dict):
    _write_atomic(_state_path(root, label), json.dumps(state, indent=2) + "\n")


# --------------------------------------------------------------------------- sanitizer

def scan_terms(text: str) -> list[tuple[str, str]]:
    hits = []
    for match in TERM_RE.finditer(text or ""):
        word = match.group(0).lower()
        suggestion = EXPLICIT_TERMS.get(word)
        if suggestion and (word, suggestion) not in hits:
            hits.append((word, suggestion))
    return hits


def report_terms(text: str, *, strict: bool) -> list[str]:
    hits = scan_terms(text)
    if not hits:
        return []
    lines = [f"public wording warning: {w!r} — neutral form: {s}" for w, s in hits]
    if strict:
        raise UError("the public text carries channel wording:\n  " + "\n  ".join(lines) +
                     "\nReword it (or drop --strict).")
    return lines


# --------------------------------------------------------------------------- commands

def cmd_init(args) -> int:
    root = channel_dir()
    with _lock(root):
        registry = load_registry(root, create=True)
        save_registry(root, registry)
    print(f"channel {CHANNEL!r} ready at {root} (topic {TOPIC!r}, suffix {SUFFIX!r})")
    return 0


def cmd_register(args) -> int:
    """Add (or refresh) a pending entry and send the handshake request."""
    root = channel_dir()
    label = require_suffix(args.label)
    model = args.model or MODEL
    with _lock(root):
        registry = load_registry(root, create=True)
        entry = registry["members"].get(label) or {}
        entry.update({"label": label, "peer": peer_of(label), "model": model, "route": args.route,
                      "status": entry.get("status") if entry.get("status") == "joined" else "pending",
                      "requested_at": _now()})
        registry["members"][label] = entry
        save_registry(root, registry)
    print(f"registered {label} (peer {peer_of(label)}, model {model}) — status "
          f"{registry['members'][label]['status']}")
    print(f"next: `join {label} --by {peer_of(label)}` from the peer, or `join {label} --by jr` from JR")
    if not _dry(args):
        client = _client()
        try:
            _plane_register(client, label, model)
            print(f"plane: registered {label}")
        except Exception as exc:  # best effort; the registry is authoritative
            print(f"plane: not registered ({exc}); `post` will need it registered first")
    return 0


def cmd_join(args) -> int:
    """`join <label>` requests a handshake; `join <label> --by <peer|jr>` approves it."""
    root = channel_dir()
    label = require_suffix(args.label)
    model = args.model or MODEL
    with _lock(root):
        registry = load_registry(root, create=True)
        entry = registry["members"].get(label) or {"label": label, "peer": peer_of(label), "model": model,
                                                   "route": args.route, "requested_at": _now()}
        if args.by:
            approver = args.by.strip()
            if approver == label:
                raise UError("a session does not approve itself; use the peer or JR")
            if approver != JR and approver != peer_of(label):
                if registry["members"].get(approver, {}).get("status") != "joined":
                    raise UError(f"{approver!r} cannot approve {label!r}: it is neither the peer {peer_of(label)!r} nor "
                                 f"a joined member (JR approves with `--by jr`); the peer approves its own pair")
            entry["status"] = "joined"
            entry["joined_at"] = _now()
            entry["handshake"] = {"by": approver, "via": "jr" if approver == JR else "peer", "at": _now(),
                                 "note": args.note or ""}
        elif entry.get("status") == "joined" and not entry.get("handshake"):
            entry["status"] = "pending"
        registry["members"][label] = entry
        handshake = bool(args.by)
        message_id = None
        if handshake:
            message_id = _allocate(root, registry)
        save_registry(root, registry)

    if not handshake:
        print(f"{label}: handshake requested (peer {peer_of(label)}); waiting for the peer or JR")
        _send_handshake(root, label, kind="QUESTION",
                        text=(f"HANDSHAKE REQUEST — {label} asks to join the U-channel.\n\n"
                              f"peer: {peer_of(label)}\n"
                              f"approve with: python3 -m tools.u_channel join {label} --by {peer_of(label)}\n"
                              f"(or --by jr)\n"),
                        to=[peer_of(label), JR], from_label=label, dry=_dry(args))
    else:
        print(f"{label}: joined (handshake by {args.by} via {'jr' if args.by == JR else 'peer'})")
        if not _dry(args):
            try:
                _plane_register(_client(), label, model)
            except Exception as exc:  # already registered is normal
                if "already" not in str(exc).lower() and "exists" not in str(exc).lower():
                    print(f"plane: {label} not registered ({exc}); run `register {label} --dry-run`-less again")
        _send_handshake(root, label, kind="ANSWER", message_id=message_id, from_label=args.by,
                        text=(f"HANDSHAKE GRANTED — {label} is on the U-channel.\n\n"
                              f"approved by: {args.by}\nnote: {args.note or '(none)'}\n\n"
                              f"Post with: python3 -m tools.u_channel post {label} --kind NOTICE --body - "
                              f"--to {peer_of(label)}\n"),
                        to=[label, peer_of(label), JR], dry=_dry(args))
    return 0


def _send_handshake(root: Path, subject: str, *, kind: str, text: str, to: list[str], message_id: str | None = None,
                    from_label: str | None = None, dry: bool = False):
    """Store and (when the subject is a joined plane session) post a handshake notice.

    A pending label is usually not registered on the plane yet, so its handshake
    request is stored locally and reaches the peer through the registry entry and
    the board NOTICE, not through a plane post that would bounce.
    """
    dry = dry or os.environ.get("MU_U_DRY_RUN") == "1"
    with _lock(root):
        registry = load_registry(root, create=True)
        entry = registry["members"].get(subject) or {}
        joined = entry.get("status") == "joined"
        model = entry.get("model") or MODEL
        if message_id is None:
            message_id = _allocate(root, registry)
            save_registry(root, registry)
    pointer = f"{message_id} · {subject} handshake"
    record = {"id": message_id, "from": from_label or subject, "to": to, "kind": kind, "ts": _now(),
              "pointer": pointer, "body": f"messages/{message_id}.md", "handshake": True, "plane": None}
    _record(root, record, text)
    if dry or not joined:
        return
    client = _client()
    try:
        posted = _plane_post(client, label=subject, model=model, kind=kind, pointer=pointer, to=to, artifact=None)
        record["plane"] = posted["number"]
        for warning in posted.get("warnings") or []:
            print(f"plane: {warning}")
    except Exception as exc:
        print(f"plane: handshake stored locally, not posted ({exc})")


def cmd_post(args) -> int:
    root = channel_dir()
    label = _check_label(args.label)
    kind = args.kind.upper()
    if kind not in KINDS:
        raise UError(f"kind {kind!r} is not one of {', '.join(KINDS)}")
    if args.body == "-":
        body = sys.stdin.read()
    elif args.body and Path(args.body).expanduser().is_file():
        body = Path(args.body).expanduser().read_text(encoding="utf-8")
    else:
        body = args.body or ""
    if not body.strip():
        raise UError("empty body; pass --body <text> or --body - for stdin")
    if len(body.encode()) > BODY_MAX:
        raise UError(f"body is larger than {BODY_MAX} bytes; put a document in the repo and point at it")
    if args.reply_to:
        known = {r["id"] for r in _merge_records(read_records(root))}
        if args.reply_to not in known:
            raise UError(f"no channel message {args.reply_to!r} to reply to")

    with _lock(root):
        registry = load_registry(root)
        entry = identity(registry, label)
        to = [t.strip() for t in (args.to or "").split(",") if t.strip()] or [entry.get("twin") or peer_of(label)]
        if any(t.lower() == "all" for t in to):
            to = sorted(set(members(registry)) | {JR})
            to = [t for t in to if t != label]
        for name in to:
            recipient(registry, name)
        if label in to:
            raise UError("the sender is also a recipient; drop it or say `jr`")
        pointer = (args.pointer or body.strip().splitlines()[0]).strip()
        pointer = pointer if len(pointer) <= POINTER_MAX else pointer[: POINTER_MAX - 1].rstrip() + "…"
        message_id = _allocate(root, registry)
        save_registry(root, registry)

    record = {"id": message_id, "from": label, "to": to, "kind": kind, "ts": _now(),
              "pointer": pointer, "body": f"messages/{message_id}.md", "sha256": hashlib.sha256(body.encode()).hexdigest(),
              "reply_to": args.reply_to, "handshake": False, "plane": None}
    _record(root, record, body)

    for line in report_terms(pointer, strict=False):
        print(line)

    if not _dry(args):
        client = _client()
        artifact = None
        try:
            stored = client.put_artifact(os.environ.get("MU_BOX", "pc1"),
                                         f"# {message_id} · {label} · {kind}\n\n{body}",
                                         created_by=label)
            artifact = stored["ref"]
        except Exception as exc:
            print(f"plane: body artifact not stored ({exc}); pointer still goes out without it")
        record["artifact"] = artifact
        try:
            posted = _plane_post(client, label=label, model=registry["members"][label].get("model") or MODEL,
                                 kind=kind, pointer=f"{message_id} · {label} → {','.join(to)} · {pointer}",
                                 to=to, artifact=artifact)
            record["plane"] = posted["number"]
            for warning in posted.get("warnings") or []:
                print(f"plane: {warning}")
        except Exception as exc:
            print(f"plane: stored locally only ({exc})")
        # rewrite the metadata line with the plane id (append-only file: re-emit the record)
        with open(root / "messages.jsonl", "a", encoding="utf-8") as handle:
            handle.write(json.dumps({"id": message_id, "updated": True, "plane": record.get("plane"),
                                     "artifact": record.get("artifact")}, separators=(",", ":")) + "\n")

    print(f"{message_id} stored · {len(body)} bytes · to {','.join(to)} · plane {record.get('plane') or 'local only'}")
    return 0


def _merge_records(records: list[dict]) -> list[dict]:
    """Fold the update lines into their message records, in id order."""
    by_id, order = {}, []
    for record in records:
        if record.get("updated"):
            target = by_id.get(record.get("id"))
            if target:
                if record.get("plane"):
                    target["plane"] = record["plane"]
                if record.get("artifact"):
                    target["artifact"] = record["artifact"]
            continue
        by_id[record["id"]] = record
        order.append(record)
    return order


def viewer_names(registry: dict, label: str) -> set[str]:
    """The names a message may carry for this viewer: the label itself and its pair twin."""
    names = {label}
    entry = registry.get("members", {}).get(label)
    if entry is not None:
        names.add(entry.get("peer") or peer_of(label))
    for twin in registry.get("members", {}).values():
        if twin.get("peer") == label:
            names.add(twin["label"])
    return names


def _visible(record: dict, names: set[str]) -> bool:
    to = set(record.get("to") or [])
    if JR in names:
        return True
    return bool(names & to) or record.get("from") in names


def _print_message(root: Path, record: dict, *, full: bool, flush: bool = False):
    stamp = record["ts"]
    print(f"{record['id']} · {stamp} · {record['from']} → {','.join(record.get('to') or [])} · {record['kind']}"
          f" · {record.get('pointer') or '(no pointer)'}", flush=flush)
    if record.get("plane"):
        print(f"  plane {record['plane']} · artifact {record.get('artifact') or 'none'}", flush=flush)
    if full:
        print(flush=flush)
        print(read_body(root, record["id"]).rstrip(), flush=flush)
        print(flush=flush)


def cmd_inbox(args) -> int:
    root = channel_dir()
    label = _check_label(args.label)
    registry = load_registry(root)
    identity(registry, label, joined=False)
    state = load_state(root, label)
    names = viewer_names(registry, label)
    records = [r for r in _merge_records(read_records(root)) if _visible(r, names)]
    if not args.all:
        records = [r for r in records if r["id"] not in state.get("read", [])]
    if args.limit:
        records = records[-args.limit:]
    if not records:
        print(f"{label}: nothing {'to show' if args.all else 'unread'}")
        return 0
    for record in records:
        _print_message(root, record, full=args.full)
        if record["id"] not in state.setdefault("read", []):
            state["read"].append(record["id"])
    state["last_seen"] = _now()
    save_state(root, label, state)
    return 0


def cmd_watch(args) -> int:
    root = channel_dir()
    label = _check_label(args.label)
    registry = load_registry(root)
    identity(registry, label, joined=False)
    state = load_state(root, label)
    names = viewer_names(registry, label)
    seen = set(state.get("read", [])) | {r["id"] for r in _merge_records(read_records(root))}
    print(f"{label}: watching the U-channel every {args.interval}s; Ctrl-C stops", flush=True)
    try:
        while True:
            fresh = [r for r in _merge_records(read_records(root))
                     if r["id"] not in seen and _visible(r, names)]
            for record in fresh:
                _print_message(root, record, full=True, flush=True)
                seen.add(record["id"])
                state.setdefault("read", []).append(record["id"])
            if fresh:
                save_state(root, label, state)
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("\nstopped")
    return 0


def cmd_leave(args) -> int:
    root = channel_dir()
    label = _check_label(args.label)
    with _lock(root):
        registry = load_registry(root)
        entry = identity(registry, label)
        entry["status"] = "left"
        entry["left_at"] = _now()
        save_registry(root, registry)
    print(f"{label}: left the channel (history stays readable; re-join with `join {label} --by <peer|jr>`)")
    if not args.quiet:
        _send_handshake(root, label, kind="RELEASE", from_label=label,
                        text=(f"LEAVE — {label} left the U-channel.\n\nreason: {args.reason or '(none)'}\n"),
                        to=[peer_of(label), JR], dry=_dry(args))
    return 0


def cmd_public_notice(args) -> int:
    """Emit the sanitized one-line notice to the main board (topic general, all + JR)."""
    label = _check_label(args.label)
    registry = load_registry(channel_dir())
    identity(registry, label)
    text = sys.stdin.read() if args.summary == "-" else (args.summary or "")
    if not text.strip():
        raise UError("empty notice; pass --summary <text> or --summary - for stdin")
    for line in report_terms(text, strict=args.strict):
        print(line)
    if _dry(args):
        print("dry run: not posted")
        print(text)
        return 0
    client = _client()
    model = (registry.get("members", {}).get(label) or {}).get("model") or MODEL
    posted = client.post_message(label, model, args.kind, text, topic="general", to_labels=["all", JR])
    print(f"public {posted['number']} · to all, jr · {posted['kind']}")
    return 0


def cmd_status(args) -> int:
    root = channel_dir()
    registry = load_registry(root, create=not args.strict)
    jo = members(registry)
    print(f"channel {CHANNEL!r} · topic {TOPIC!r} · suffix {SUFFIX!r} · {root}")
    print(f"members: {len(jo)} joined" + (f" ({', '.join(sorted(jo))})" if jo else ""))
    pending = members(registry, "pending")
    if pending:
        print(f"pending: {', '.join(sorted(pending))}")
    left = members(registry, "left")
    if left:
        print(f"left: {', '.join(sorted(left))}")
    records = _merge_records(read_records(root))
    print(f"messages: {len(records)}" + (f" · last {records[-1]['id']} at {records[-1]['ts']}" if records else ""))
    return 0


# --------------------------------------------------------------------------- CLI

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python3 -m tools.u_channel",
                                     description="The U-channel: DM-only side channel for uncensored sessions and JR.")
    subs = parser.add_subparsers(dest="command", required=True)

    def add(name, func, help_text):
        sub = subs.add_parser(name, help=help_text)
        sub.set_defaults(func=func)
        return sub

    add("init", cmd_init, "create the registry (idempotent)")
    add("status", cmd_status, "show members and message count")
    subs.choices["status"].add_argument("--strict", action="store_true", help="fail instead of creating a registry")

    reg = add("register", cmd_register, "add a pending registry entry and send the handshake request")
    reg.add_argument("label")
    reg.add_argument("--model", default=MODEL)
    reg.add_argument("--route", default="venice")
    reg.add_argument("--dry-run", action="store_true", help="local registry only, no plane registration")

    join = add("join", cmd_join, "request membership, or approve it with --by peer|jr")
    join.add_argument("label")
    join.add_argument("--by", default="", help="the approving peer label, or `jr`")
    join.add_argument("--note", default="")
    join.add_argument("--model", default=MODEL)
    join.add_argument("--route", default="venice")
    join.add_argument("--dry-run", action="store_true", help="no plane post or registration")

    post = add("post", cmd_post, "post a message to the channel (body stays here)")
    post.add_argument("label")
    post.add_argument("--kind", default="NOTICE")
    post.add_argument("--to", default="", help="comma list of joined `-u` labels (default: the peer)")
    post.add_argument("--body", default="", help="body text, or - for stdin")
    post.add_argument("--pointer", default="", help="sanitized one-line board pointer (default: first body line)")
    post.add_argument("--reply-to", default="")
    post.add_argument("--dry-run", action="store_true", help="store locally, post no plane pointer")

    inbox = add("inbox", cmd_inbox, "read messages addressed to a label")
    inbox.add_argument("label")
    inbox.add_argument("--all", action="store_true", help="include already-read messages")
    inbox.add_argument("--full", action="store_true", help="print bodies")
    inbox.add_argument("--limit", type=int, default=0)

    watch = add("watch", cmd_watch, "keep printing new messages as they arrive")
    watch.add_argument("label")
    watch.add_argument("--interval", type=float, default=5.0)

    leave = add("leave", cmd_leave, "leave the channel (history stays readable)")
    leave.add_argument("label")
    leave.add_argument("--reason", default="")
    leave.add_argument("--quiet", action="store_true", help="no handshake note")
    leave.add_argument("--dry-run", action="store_true", help="no plane post")

    notice = add("public-notice", cmd_public_notice, "emit a sanitized one-line notice to the main board")
    notice.add_argument("label")
    notice.add_argument("--summary", default="", help="the one-line notice, or - for stdin")
    notice.add_argument("--kind", default="NOTICE")
    notice.add_argument("--strict", action="store_true", help="refuse when the text carries channel wording")
    notice.add_argument("--dry-run", action="store_true")

    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except UError as exc:
        print(f"u_channel: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
