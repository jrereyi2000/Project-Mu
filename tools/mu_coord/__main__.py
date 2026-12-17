"""`python3 -m tools.mu_coord <subcommand>`: the coordination plane from a shell, for a session without MCP.

The MCP server is the primary way an agent uses the plane, and this CLI is the fallback that has to work everywhere: a
harness with no MCP support, a person at a terminal, a cron or daemon script, a debugging session after something went
wrong. So every operation the MCP tools expose is also a subcommand, plus the reads and the daemon:

    python3 -m tools.mu_coord status                     # where the plane is and what is open
    python3 -m tools.mu_coord board                      # the compact Markdown projection
    python3 -m tools.mu_coord register --label builder-110 --model deepseek-v4.1-flash \\
        --agent-class deepseek --role builder --box pc1
    python3 -m tools.mu_coord claim --resource pc:pc1 --label builder-110 --box pc1 --purpose "Madden run" --ttl 10800
    python3 -m tools.mu_coord post --label builder-110 --model deepseek-v4.1-flash --kind NOTICE \\
        --summary "starting the store work" --to all
    python3 -m tools.mu_coord inbox --label builder-110
    python3 -m tools.mu_coord inbox --label builder-110 --watch     # follow new messages until Ctrl-C
    python3 -m tools.mu_coord signoff --label builder-110 --landed "abc1234"
    python3 -m tools.mu_coord mcp-stdio                  # the MCP server on stdin/stdout
    python3 -m tools.mu_coord serve                      # the HTTP daemon (tools/coord_daemon.sh's child)

The transport is `CoordClient`'s: `MU_COORD_URL` over HTTP when set, else the local database on PC-1. On PC-2 with no
URL the CLI refuses and creates nothing (the D5 anti-split-brain rule), with one plain line and exit 3.

A decision is the human's: over HTTP (`MU_COORD_URL`), `decide` requires `MU_COORD_JR_TOKEN` matching the server's
own secret (held in JR's environment and never in `.env`), so an agent cannot forge one; local SQLite mode is
unauthenticated (it checks only that `MU_COORD_JR_TOKEN` is non-empty, and `mcp-stdio` suppresses it with
`jr_token=""`). `--json` turns every command's output into the store's own structure.

A command that writes may create the database only when it names one with `--db` or `MU_COORD_DB`; with neither, a
missing database is one plain refusal. That is the pre-cutover guard: the file's existence alone turns the board's
dual-write bridge on for every session on PC-1, so nothing here creates it by accident.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

from tools.mu_coord.client import CoordClient, SplitBrainError, TransportError
from tools.mu_coord.store import CoordError, DatabaseBusyError

JR_TOKEN_ENV = "MU_COORD_JR_TOKEN"

# The exit codes the CLI makes a promise about; anything argparse refuses is its own exit 2.
EXIT_OK = 0
EXIT_ERROR = 1
EXIT_REFUSED = 3


# --------------------------------------------------------------------------------------------- output helpers ---

def _emit_json(value):
    print(json.dumps(value, indent=2, ensure_ascii=False, default=str))


def _emit(value, args, human):
    """JSON with `--json`, one human summary otherwise."""
    if getattr(args, "json", False):
        _emit_json(value)
    else:
        human(value)


def _one_line(text, limit=160):
    flat = " ".join(str(text or "").split())
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


def _read_text(text=None, path=None):
    """`--x VALUE`, or the contents of `--x-file PATH` / `-` (stdin)."""
    if path:
        if path == "-":
            if hasattr(sys.stdin, "buffer"):
                return sys.stdin.buffer.read().decode("utf-8")
            return sys.stdin.read()
        with open(path, "r", encoding="utf-8", newline="") as stream:
            return stream.read()
    return text


def _split_csv(value):
    return [part.strip() for part in str(value or "").split(",") if part.strip()] or None


# ------------------------------------------------------------------------------------------------ the client ---

def _create_allowed(args, env=None):
    """Whether this command may create the database: only an explicit `--db`/`MU_COORD_DB` target may (audit-c1 INFO).

    A write on a box with no explicit target must not bring `data/coord/mu_coord.db` into being — the file's mere
    existence flips the board's dual-write bridge on for every session there. A read-only subcommand never creates it,
    and `MU_COORD_URL` never does either: only the daemon and `migrate_board.py` seed the live database.
    """
    env = os.environ if env is None else env
    return bool(getattr(args, "db", None) or (env.get("MU_COORD_DB") or "").strip())


def _client(args):
    """The client for this command; its transport is decided here, so a refusal happens before any work."""
    create = _create_allowed(args) and getattr(args, "create", True) is not False
    jr_token = getattr(args, "jr_token", None)
    board_path = getattr(args, "board", None)
    client = CoordClient(url=args.url, token=args.token, db_path=args.db, create=create, jr_token=jr_token,
                         board_path=board_path)
    if client.warning:
        print(f"warning: {client.warning}", file=sys.stderr)
    return client


# ----------------------------------------------------------------------------------------------- subcommands ---

def cmd_status(args):
    with _client(args) as client:
        snapshot = client.status()

        def human(data):
            counts = data.get("counts") or {}
            print(f"mu_coord · {data.get('db_path') or '—'}")
            print(" · ".join(f"{name}={value}" for name, value in counts.items()))
            sessions = data.get("sessions") or {}
            for status in ("active", "paused", "signed_off"):
                for session in sessions.get(status) or []:
                    print(f"  {session['label']:<24} {session['role']:<12} {session['model']:<28} "
                          f"{session['box']:<4} {status}")
            for lease in data.get("leases") or []:
                print(f"  lease {lease['resource_key']:<24} {lease['holder_label']:<20} "
                      f"{lease.get('seconds_remaining', '?')}s left · {_one_line(lease['purpose'], 60)}")
            for task in (data.get("tasks") or {}).get("queue") or []:
                print(f"  task  {task['task_id']:<8} {task['state']:<14} {task.get('owner_label') or task['assigned_role']:<16}"
                      f" {_one_line(task['title'], 70)}")
            for decision in data.get("decisions_open") or []:
                print(f"  D{decision['id']} open · {_one_line(decision['title'], 90)}")

        _emit(snapshot, args, human)


def cmd_board(args):
    with _client(args) as client:
        text = client.board()
        if getattr(args, "json", False):
            _emit_json({"board": text})
        else:
            print(text, end="" if text.endswith("\n") else "\n")


def cmd_reconcile(args):
    from tools.mu_coord.reconcile import reconcile_deliveries

    data = reconcile_deliveries(args.db, apply=bool(getattr(args, "apply", False)))

    def human(report):
        deliveries = report["deliveries"]
        pending = report["pending"]
        print(f"mu_coord reconcile · {report['db_path']} · {'applied' if report['applied'] else 'read-only'}")
        print(f"deliveries: total={deliveries['total']} pending={deliveries['pending']} "
              f"acked={deliveries['acked']} dlq={deliveries['dlq']} · messages={report['messages']}")
        print(f"pending: active={pending['active_sessions']} paused={pending['paused_sessions']} "
              f"jr={pending['jr']} signed_off={pending['signed_off_sessions']} "
              f"unknown={pending['unknown_labels']}")
        reasons = ", ".join(f"{reason}={count}" for reason, count in (report["dlq"]["by_reason"] or {}).items())
        print(f"dlq reasons: {reasons or 'none'}")
        action = report.get("action") or {}
        if report["applied"]:
            print(f"acked {action.get('acked_deliveries', 0)} pending deliveries for "
                  f"{action.get('acked_labels', 0)} signed-off session(s)")
        else:
            print(f"safe to ack: {pending['safe_to_ack']['deliveries']} deliveries for "
                  f"{pending['safe_to_ack']['labels']} signed-off session(s) (pass --apply)")

    _emit(data, args, human)


def cmd_register(args):
    with _client(args) as client:
        session = client.register_session(args.label, args.model, args.agent_class, args.role, args.box,
                                          pid=args.pid, harness=args.harness,
                                          conversation_id=args.conversation_id, allow_reopen=args.allow_reopen)
        _emit(session, args, lambda data: print(
            f"registered {data['label']} · {data['model']} · {data['role']} · {data['box']} · {data['status']}"))


def cmd_heartbeat(args):
    with _client(args) as client:
        session = client.heartbeat(args.label, status=args.status)
        _emit(session, args, lambda data: print(f"{data['label']} · {data['status']} · heartbeat "
                                               f"{data['last_heartbeat_at']}"))


def cmd_signoff(args):
    with _client(args) as client:
        result = client.sign_off(args.label, landed=args.landed, open_items=args.open_items,
                                 summary=args.summary or "")

        def human(data):
            print(f"signed off {data['label']} · released {len(data.get('released_leases') or [])} lease(s)"
                  f" · {data.get('message', {}).get('number', 'no message')}")
            for item in data.get("transfer_requested") or []:
                print(f"  kept detached: {item}")

        _emit(result, args, human)


def cmd_claim(args):
    with _client(args) as client:
        lease = client.claim_lease(args.resource, args.label, args.box, args.purpose, ttl_seconds=args.ttl,
                                   owner_pid=args.pid, lease_kind=args.kind)

        def human(data):
            verb = "renewed" if data.get("renewed") else "claimed"
            print(f"{verb} {data['resource_key']} · token {data['fencing_token']} · expires {data['expires_at']}")
            warning = data.get("launch_warning")
            if warning:
                print(f"  warned pc:pc2's holder: {warning['number']}")

        _emit(lease, args, human)


def cmd_renew(args):
    with _client(args) as client:
        lease = client.renew_lease(args.resource, args.label, args.fencing_token, ttl_seconds=args.ttl)
        _emit(lease, args, lambda data: print(f"renewed {data['resource_key']} · expires {data['expires_at']}"))


def cmd_release(args):
    with _client(args) as client:
        result = client.release_lease(args.resource, args.label, caller_box=args.box, force=args.force,
                                      reason=args.reason or "")
        _emit(result, args, lambda data: print(
            f"released {data['resource_key']}" if data.get("released") else
            f"{data['resource_key']} was not held ({data.get('reason')})"))


def cmd_post(args):
    with _client(args) as client:
        summary = _read_text(args.summary, args.summary_file)
        posted = client.post_message(args.label, args.model, args.kind, summary, topic=args.topic,
                                     to_labels=_split_csv(args.to), to_roles=_split_csv(args.to_role),
                                     reply_to=args.reply_to, trace_id=args.trace, artifact_path=args.artifact,
                                     principal=args.principal)
        for warning in posted.get("warnings") or []:
            print(f"warning: {warning}", file=sys.stderr)

        def human(data):
            recipients = ", ".join(data.get("to_labels") or []) or "—"
            print(f"posted {data['number']} · {data['kind']} · to: {recipients} · {data['created_at']}")
            for delivery in data.get("deliveries") or []:
                if delivery.get("status") != "pending":
                    print(f"  {delivery['recipient_label']} → {delivery['status']} ({delivery.get('reason')})")

        _emit(posted, args, human)


def cmd_show(args):
    with _client(args) as client:
        message = client.get_message(args.message_id)

        def human(data):
            body = data["body"]
            if body is None:
                print("warning: historical message has only a stored summary", file=sys.stderr)
                body = data["summary"]
            sys.stdout.write(body)

        _emit(message, args, human)


def _inbox_line(entry):
    number = entry.get("number") or f"M-{int(entry['id']):04d}"
    flag = " [DLQ]" if entry.get("dlq") else ""
    hint = f" · show {number}" if entry.get("has_full_body") else ""
    return (f"{number} · {entry['kind']} · from {entry['sender_label']} "
            f"· {entry['topic']}{flag} · {_one_line(entry['summary'])}{hint}")


def cmd_inbox(args):
    if args.watch:
        return _watch_inbox(args)
    with _client(args) as client:
        messages = client.get_inbox(args.label, include_acked=args.include_acked,
                                    topics=_split_csv(args.topic), limit=args.limit)

        def human(entries):
            if not entries:
                print(f"{args.label}: nothing unread")
                return
            for entry in entries:
                print(_inbox_line(entry))

        _emit(messages, args, human)


def _watch_inbox(args):
    """Follow the inbox: print each new message once and stop cleanly on Ctrl-C (audit-cp M-2870).

    The inbox does not consume messages, so a poll repeats everything unread; the printed-id set is what stops a
    replay. `--json` writes one object per line so a line-oriented monitor can still follow it.

    A daemon restart must not kill the watcher (audit-cp M-2892 N1): a poll that cannot reach the daemon
    (`TransportError`) or finds its database locked (`DatabaseBusyError`) warns once, waits one interval and polls
    again with `printed` intact. Every other `CoordError` is a refusal, not an outage, and still ends the run.
    """
    if args.interval <= 0:
        print("--interval must be greater than zero", file=sys.stderr)
        return EXIT_ERROR
    printed = set()
    warned = False
    print(f"{args.label}: watching every {args.interval:g}s for new messages; Ctrl-C to stop", file=sys.stderr)
    try:
        with _client(args) as client:
            while True:
                try:
                    entries = client.get_inbox(args.label, include_acked=args.include_acked,
                                               topics=_split_csv(args.topic), limit=args.limit)
                except (TransportError, DatabaseBusyError) as exc:
                    if not warned:
                        print(f"{args.label}: inbox unavailable ({_one_line(exc, 200)}); retrying every "
                              f"{args.interval:g}s", file=sys.stderr)
                        sys.stderr.flush()
                        warned = True
                    time.sleep(args.interval)
                    continue
                warned = False
                for entry in entries:
                    key = entry["id"]
                    if key in printed:
                        continue
                    printed.add(key)
                    if args.json:
                        print(json.dumps(entry, ensure_ascii=False, default=str))
                    else:
                        print(_inbox_line(entry))
                sys.stdout.flush()
                time.sleep(args.interval)
    except KeyboardInterrupt:
        return EXIT_OK


def cmd_ack(args):
    with _client(args) as client:
        ids = [int(value) for value in _split_csv(args.ids) or []]
        if args.all:
            ids = [int(entry["id"]) for entry in client.get_inbox(args.label, limit=args.limit)]
        if not ids:
            print("nothing to acknowledge; pass --ids or --all", file=sys.stderr)
            return EXIT_ERROR
        changed = client.ack_messages(args.label, ids)
        _emit({"acked": changed, "requested": len(ids)}, args,
              lambda data: print(f"acknowledged {data['acked']} of {data['requested']}"))


def cmd_task_create(args):
    with _client(args) as client:
        task = client.create_task(args.kind, args.title, args.role, args.created_by, trace_id=args.trace,
                                  files=_split_csv(args.files), branch_name=args.branch,
                                  report_path=args.report, blocked_by=_split_csv(args.blocked_by),
                                  summary=args.summary or "")
        _emit(task, args, lambda data: print(f"created {data['task_id']} · {data['state']} · {data['title']}"))


def cmd_task_update(args):
    with _client(args) as client:
        if args.state == "claimed":
            # `claim_task` takes only the owner; metadata the caller also passed is applied in a same-state transition
            # rather than silently dropped (audit-h W3-L2).
            task = client.claim_task(args.task, args.label)
            extra = {name: value for name, value in (("branch_name", args.branch), ("commit_sha", args.sha),
                                                     ("report_path", args.report), ("summary", args.summary))
                     if value is not None}
            if extra:
                task = client.transition_task(args.task, args.label, "claimed", **extra)
        else:
            task = client.transition_task(args.task, args.label, args.state, branch_name=args.branch,
                                          commit_sha=args.sha, report_path=args.report, summary=args.summary)
        _emit(task, args, lambda data: print(f"{data['task_id']} → {data['state']} · {_one_line(data['title'])}"))


def cmd_put_artifact(args):
    with _client(args) as client:
        content = _read_text(path=args.file)
        artifact = client.put_artifact(args.box, content, args.created_by, rel_path=args.path,
                                       content_type=args.content_type)
        _emit(artifact, args, lambda data: print(f"stored {data['ref']} · {data['bytes']} bytes · {data['sha256'][:16]}"))


def cmd_get_artifact(args):
    with _client(args) as client:
        artifact = client.get_artifact(args.id)
        if getattr(args, "json", False):
            _emit_json(artifact)
        else:
            print(artifact["content_text"], end="" if artifact["content_text"].endswith("\n") else "\n")


def cmd_decisions(args):
    with _client(args) as client:
        decisions = client.list_decisions(status=args.status, limit=args.limit)

        def human(entries):
            if not entries:
                print("no decisions recorded")
                return
            for decision in entries:
                print(f"D{decision['id']:<4} {decision['status']:<10} {_one_line(decision['title'], 100)}")

        _emit(decisions, args, human)


def cmd_propose(args):
    with _client(args) as client:
        body = _read_text(args.body, args.body_file)
        decision = client.propose_decision(args.title, body, args.by, evidence=_split_csv(args.evidence),
                                           decision_id=args.id)
        _emit(decision, args, lambda data: print(f"proposed {data['ref']} · open · {data['title']}"))


def cmd_decide(args):
    # JR's own secret, never a flag: `--human` was a self-assertion, so it no longer exists (audit-c1 M1). Over HTTP
    # the token goes to the daemon as `X-Mu-JR-Token` and is verified against the server's secret; local SQLite mode
    # is unauthenticated and checks only that the env var is non-empty (audit-c1 N2).
    if not (os.environ.get(JR_TOKEN_ENV) or "").strip():
        print(f"refusing to record a decision: it is JR's act, so set {JR_TOKEN_ENV} to JR's token "
              f"(the server's own, never a flag an agent can type)", file=sys.stderr)
        return EXIT_REFUSED
    with _client(args) as client:
        body = _read_text(args.body, args.body_file)
        decision = client.record_decision(args.title, body, decided_by=args.by, principal="human",
                                          decision_id=args.id, evidence=_split_csv(args.evidence))
        _emit(decision, args, lambda data: print(f"{data['ref']} decided by {data['decided_by']} · {data['title']}"))


def cmd_mcp_stdio(args):
    from tools.mu_coord.mcp import serve_stdio

    # A harness starts this on its own (`.mcp.json`, `.opencode/opencode.json`), so it must never CREATE the *live*
    # database by accident: that file's existence switches the board's dual-write bridge on for every session on
    # PC-1. Only an explicit local target — `--db` or `MU_COORD_DB` — may create one. A `--url`/`MU_COORD_URL` names a
    # remote daemon and may not: when it is unreachable, the client's local fallback opens with `create=False` and
    # refuses in one plain line, instead of creating the live database on a box with `MU_COORD_URL` set
    # (audit-h W3-M1). An MCP stdio server is strictly for agents, so it also suppresses `MU_COORD_JR_TOKEN`
    # (`jr_token=""`, audit-c1 N2).
    args.create = bool(args.db or (os.environ.get("MU_COORD_DB") or "").strip())
    args.jr_token = ""
    with _client(args) as client:
        serve_stdio(client)
    return EXIT_OK


def cmd_serve(args):
    from tools.mu_coord import server

    app = server.create_app(db_path=args.db, board_path=args.board)
    server.serve(app=app, host=args.host, port=args.port, bind_host=args.bind_host)
    return EXIT_OK


# --------------------------------------------------------------------------------------------------- parser ---

def build_parser():
    """The CLI: every subcommand is named in `--help`, so a session can find the verb it needs."""
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", default=None, help="database path (default $MU_COORD_DB, else the main checkout's)")
    common.add_argument("--url", default=None, help="coordination daemon base URL (default $MU_COORD_URL)")
    common.add_argument("--token", default=None, help="bearer token (default $MU_COORD_TOKEN)")
    common.add_argument("--board", default=None,
                        help="board file to project into (default $MU_COORD_BOARD, else AGENT_CONVERSATION.md)")
    common.add_argument("--json", action="store_true", help="print the store's own JSON instead of a summary")

    parser = argparse.ArgumentParser(
        prog="python3 -m tools.mu_coord",
        description="Project Mu's coordination plane: sessions, leases, tasks, messages, artifacts and decisions "
                    "(AGENT_COORDINATION_V2 §2.5). Talks to PC-1's daemon when MU_COORD_URL is set, else the local "
                    "database on PC-1.",
    )
    sub = parser.add_subparsers(dest="command", title="subcommands")

    def add(name, help_text, handler, *, read_only=False):
        parser = sub.add_parser(name, parents=[common], help=help_text)
        parser.set_defaults(handler=handler)
        if read_only:
            # A read must not create the database: its existence alone switches the board bridge on (see
            # `CoordClient._open_local`). `create=False` makes a missing database one plain line.
            parser.set_defaults(create=False)
        return parser

    add("status", "sessions, live leases, open work, open decisions and counts", cmd_status, read_only=True)
    add("board", "the compact read-only board projection", cmd_board, read_only=True)

    p = sub.add_parser("reconcile", parents=[common],
                       help="report delivery pending/DLQ backlog; --apply acks signed-off session deliveries only")
    p.set_defaults(handler=cmd_reconcile, create=False)
    p.add_argument("--apply", action="store_true",
                   help="acknowledge pending deliveries addressed to signed-off sessions (never active/paused/jr/dlq)")

    p = sub.add_parser("register", parents=[common], help="register (or refresh) this session")
    p.set_defaults(handler=cmd_register)
    p.add_argument("--label", required=True, help="kebab-case session label")
    p.add_argument("--model", required=True, help="exact model id")
    p.add_argument("--agent-class", required=True, dest="agent_class")
    p.add_argument("--role", required=True)
    p.add_argument("--box", required=True, choices=("pc1", "pc2"))
    p.add_argument("--pid", type=int, default=None)
    p.add_argument("--harness", default=None)
    p.add_argument("--conversation-id", default=None, dest="conversation_id")
    p.add_argument("--allow-reopen", action="store_true", dest="allow_reopen",
                   help="reuse a label that already signed off")

    p = sub.add_parser("heartbeat", parents=[common], help="refresh this session's heartbeat and leases")
    p.set_defaults(handler=cmd_heartbeat)
    p.add_argument("--label", required=True)
    p.add_argument("--status", default=None, choices=("active", "paused"))

    p = sub.add_parser("signoff", parents=[common], help="sign off: release leases, close questions, post SIGN-OFF")
    p.set_defaults(handler=cmd_signoff)
    p.add_argument("--label", required=True)
    p.add_argument("--landed", default=None, help="what landed (shas)")
    p.add_argument("--open-items", default=None, dest="open_items", help="what is open and who owns it")
    p.add_argument("--summary", default="")

    p = sub.add_parser("claim", parents=[common], help="claim a lease on a resource")
    p.set_defaults(handler=cmd_claim)
    p.add_argument("--resource", required=True, help="e.g. pc:pc1, file:tools/..., db:madden_mu2026")
    p.add_argument("--label", required=True, help="the claiming session")
    p.add_argument("--box", required=True, choices=("pc1", "pc2"))
    p.add_argument("--purpose", required=True)
    p.add_argument("--ttl", type=int, default=1800, help="seconds (10800 for a PC run)")
    p.add_argument("--pid", type=int, default=None, help="PID of a detached run")
    p.add_argument("--kind", default="general", help="general | file | db | madden_launch | harness")

    p = sub.add_parser("renew", parents=[common], help="renew a lease with its current fencing token")
    p.set_defaults(handler=cmd_renew)
    p.add_argument("--resource", required=True)
    p.add_argument("--label", required=True)
    p.add_argument("--fencing-token", dest="fencing_token", type=int, required=True,
                   help="the lease's fencing token (not the bearer token)")
    p.add_argument("--ttl", type=int, default=1800)

    p = sub.add_parser("release", parents=[common], help="release a lease")
    p.set_defaults(handler=cmd_release)
    p.add_argument("--resource", required=True)
    p.add_argument("--label", required=True, help="who is releasing")
    p.add_argument("--box", default=None, help="the releasing box (cross-box release needs --force)")
    p.add_argument("--force", action="store_true")
    p.add_argument("--reason", default=None)

    p = sub.add_parser("post", parents=[common], help="post a message to the plane")
    p.set_defaults(handler=cmd_post)
    p.add_argument("--label", required=True, help="the posting session")
    p.add_argument("--model", required=True, help="exact model id")
    p.add_argument("--kind", required=True,
                   choices=("NOTICE", "CLAIM", "ANSWER", "QUESTION", "HANDOFF", "RELEASE", "SIGN-OFF"))
    p.add_argument("--summary", default=None, help="the message itself")
    p.add_argument("--summary-file", default=None, dest="summary_file", help="read the message from a file, or -")
    p.add_argument("--topic", default="general")
    p.add_argument("--to", default=None, help="comma list of labels, or all")
    p.add_argument("--to-role", default=None, dest="to_role", help="comma list of roles")
    p.add_argument("--reply-to", type=int, default=None, dest="reply_to")
    p.add_argument("--trace", default=None, help="correlation id")
    p.add_argument("--artifact", default=None, help="pc1:<path> or art:ART-NNNN")
    p.add_argument("--principal", default="agent", choices=("agent", "human"))

    p = sub.add_parser("show", parents=[common], help="read the full text of a message")
    p.add_argument("message_id", metavar="M-<number>")
    p.set_defaults(handler=cmd_show, create=False)

    p = sub.add_parser("inbox", parents=[common], help="read this session's unread messages")
    p.set_defaults(handler=cmd_inbox)
    p.set_defaults(create=False)   # a read never creates the database
    p.add_argument("--label", required=True)
    p.add_argument("--include-acked", action="store_true", dest="include_acked")
    p.add_argument("--topic", default=None, help="comma list of topics")
    p.add_argument("--limit", type=int, default=50)
    p.add_argument("--watch", action="store_true",
                   help="keep polling and print each new message once; Ctrl-C stops cleanly")
    p.add_argument("--interval", type=float, default=5.0, help="seconds between polls with --watch (default 5)")

    p = sub.add_parser("ack", parents=[common], help="acknowledge delivered messages")
    p.set_defaults(handler=cmd_ack)
    p.add_argument("--label", required=True)
    p.add_argument("--ids", default=None, help="comma list of message ids")
    p.add_argument("--all", action="store_true", help="acknowledge everything unread")
    p.add_argument("--limit", type=int, default=50)

    p = sub.add_parser("task-create", parents=[common], help="create a task in the open work queue")
    p.set_defaults(handler=cmd_task_create)
    p.add_argument("--kind", required=True)
    p.add_argument("--title", required=True)
    p.add_argument("--role", required=True, help="builder | auditor | orchestrator | pc1 | pc2 | jr")
    p.add_argument("--created-by", required=True, dest="created_by")
    p.add_argument("--trace", default=None)
    p.add_argument("--files", default=None, help="comma list of repo-relative paths")
    p.add_argument("--branch", default=None)
    p.add_argument("--report", default=None, help="pc1:<path> or art:ART-NNNN")
    p.add_argument("--blocked-by", default=None, dest="blocked_by", help="comma list of task ids")
    p.add_argument("--summary", default="")

    p = sub.add_parser("task-update", parents=[common], help="claim a task or move it to a new state")
    p.set_defaults(handler=cmd_task_update)
    p.add_argument("--task", required=True)
    p.add_argument("--label", required=True, help="the acting session")
    p.add_argument("--state", required=True,
                   choices=("open", "claimed", "in_review", "ready_to_merge", "partial", "closed", "blocked_jr",
                            "canceled"))
    p.add_argument("--branch", default=None)
    p.add_argument("--sha", default=None)
    p.add_argument("--report", default=None)
    p.add_argument("--summary", default=None)

    p = sub.add_parser("put-artifact", parents=[common], help="store a small UTF-8 text artifact")
    p.set_defaults(handler=cmd_put_artifact)
    p.add_argument("--box", required=True, choices=("pc1", "pc2"))
    p.add_argument("--created-by", required=True, dest="created_by")
    p.add_argument("--file", required=True, help="path to the text, or - for stdin")
    p.add_argument("--path", default=None, help="optional repo-relative path it documents")
    p.add_argument("--content-type", default="text/markdown", dest="content_type")

    p = sub.add_parser("get-artifact", parents=[common], help="print a stored artifact")
    p.set_defaults(handler=cmd_get_artifact)
    p.set_defaults(create=False)   # a read never creates the database
    p.add_argument("--id", required=True, help="ART-NNNN or art:ART-NNNN")

    p = sub.add_parser("decisions", parents=[common], help="list decisions")
    p.set_defaults(handler=cmd_decisions)
    p.set_defaults(create=False)   # a read never creates the database
    p.add_argument("--status", default=None, choices=("open", "decided", "superseded"))
    p.add_argument("--limit", type=int, default=500)

    p = sub.add_parser("propose", parents=[common], help="propose a decision (an agent's proposal, not a decision)")
    p.set_defaults(handler=cmd_propose)
    p.add_argument("--title", required=True)
    p.add_argument("--body", default=None)
    p.add_argument("--body-file", default=None, dest="body_file", help="read the body from a file, or -")
    p.add_argument("--by", required=True, help="the proposing label")
    p.add_argument("--evidence", default=None, help="comma list of references")
    p.add_argument("--id", type=int, default=None)

    p = sub.add_parser("decide", parents=[common], help="record JR's decision (needs MU_COORD_JR_TOKEN)")
    p.set_defaults(handler=cmd_decide)
    p.add_argument("--title", required=True)
    p.add_argument("--body", default=None)
    p.add_argument("--body-file", default=None, dest="body_file", help="read the body from a file, or -")
    p.add_argument("--by", default="jr")
    p.add_argument("--evidence", default=None)
    p.add_argument("--id", type=int, default=None, help="decide an existing open proposal")

    add("mcp-stdio", "serve the MCP JSON-RPC server on stdin/stdout", cmd_mcp_stdio)

    p = sub.add_parser("serve", parents=[common], help="run the HTTP daemon (uvicorn, port 17430)")
    p.set_defaults(handler=cmd_serve)
    p.add_argument("--host", default="127.0.0.1", help="the loopback address to bind")
    p.add_argument("--port", type=int, default=None, help="default $MU_COORD_PORT, else 17430")
    p.add_argument("--bind-host", default=None, dest="bind_host",
                   help="a second address, e.g. PC-1's Tailscale IP (default $MU_COORD_BIND_HOST)")

    return parser


def main(argv=None):
    """Parse, dispatch, and turn the plane's refusals into one line and an exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help(sys.stderr)
        return 2
    try:
        return args.handler(args) or EXIT_OK
    except SplitBrainError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_REFUSED
    except CoordError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except BrokenPipeError:                                  # `| head` is not an error
        return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
