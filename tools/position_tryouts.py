"""Combine position tryouts: plan, apply and report a draft class's CB -> S moves
(docs/done/POSITION_TRYOUTS_PLAN.md §2.6; PROJECT_SPEC §3.3g, §2.21a).

  python3 -m tools.position_tryouts plan   --draft-season N [--db DSN] [--json]
  python3 -m tools.position_tryouts apply  --draft-season N [--db DSN] [--save PATH] [--out PATH] [--dry-run] [--json]
  python3 -m tools.position_tryouts report --draft-season N [--db DSN] [--json]

`plan` is read-only: it prints the class's tryout candidates, the thresholds read from the class's own distribution
and the position-group composition before/after. `apply` records the COMBINE tryout events and the board move through
pipeline.scouting_tryouts.record(apply=True), and when --save is given writes the `Position`/`PlayerType` save edits
through pipeline.save_tryouts.apply into a NEW save file (the input save is never written; --out defaults to
`<save>.tryouts`). `report` reads the stored tryout events back. `--dry-run` prints
the plan and writes neither events nor save edits. `--help` needs no database.

The database work stays inside this tool; the offline tests pass a sqlite fixture connection through `connect` and
inject the writer/reader.
"""
import argparse
import json
import os
import sqlite3
import sys

from engines import position_tryouts as pt
from engines import scouting_value as sv
from pipeline import save_tryouts
from pipeline import scouting_tryouts as st

DEFAULT_DSN = "host=localhost dbname=madden user=postgres password=postgres"


# ------------------------------------------------------------------ reading ----
def resolve_dsn(db=None):
    """A DSN from --db (a DSN, or a bare database name) or DATABASE_URL; the same reading
    tools/draft_class_fit uses."""
    if not db:
        return os.environ.get("DATABASE_URL", DEFAULT_DSN)
    if "=" in db or "://" in db:
        return db
    return f"host=localhost dbname={db} user=postgres password=postgres"


def open_readonly(dsn):
    """A connection every statement on which is refused if it tries to write: plan/report only read."""
    import psycopg
    return psycopg.connect(dsn, autocommit=True, options="-c default_transaction_read_only=on")


def open_writable(dsn):
    import psycopg
    return psycopg.connect(dsn)


def _placeholder(cur):
    """`?` on a sqlite cursor (tests), `%s` on psycopg (the CLI's own database)."""
    if isinstance(cur, sqlite3.Cursor) or type(cur).__module__.split(".")[0] in ("sqlite3", "_sqlite3"):
        return "?"
    return "%s"


def _payload(value):
    if isinstance(value, (str, bytes, bytearray)):
        try:
            return json.loads(value)
        except ValueError:
            return None
    return value


def stored_tryouts(cur, draft_season):
    """The class's stored combine tryout events, read back: COMBINE events whose payload carries
    from_position/to_position (the engine's own combine events are not tryouts)."""
    ph = _placeholder(cur)
    cur.execute(f"""SELECT step, prospect_key, team_id, payload, headline, blurb, seq
                    FROM scout_events
                    WHERE draft_season = {ph} AND kind = 'COMBINE'
                    ORDER BY step, prospect_key, seq""", (draft_season,))
    out = []
    for step, key, team_id, payload, headline, blurb, seq in cur.fetchall():
        parsed = _payload(payload)
        if not isinstance(parsed, dict) or not ("from_position" in parsed or "to_position" in parsed):
            continue
        out.append({"draft_season": draft_season, "step": step, "prospect_key": key, "team_id": team_id,
                    "payload": parsed, "headline": headline, "blurb": blurb, "seq": seq})
    return out


# ---------------------------------------------------------------- printing ----
def plan_summary(plan, draft_season):
    """The JSON-able summary of scouting_tryouts.plan: step, class thresholds, candidates, composition."""
    rows = plan.get("rows") or []
    from_position = pt.FAMILIES[st.DEFAULT_FAMILY]["from_position"]
    thresholds = pt.thresholds(rows, from_position)
    return {
        "draft_season": draft_season,
        "step": plan.get("step"),
        "thresholds": thresholds,
        "candidates": [dict(c) for c in plan.get("candidates") or ()],
        "before": plan.get("before") or {},
        "after": plan.get("after") or {},
    }


def _pct(value):
    return f"{100.0 * float(value or 0.0):.1f}%"


def format_plan(summary):
    cands = summary.get("candidates") or []
    lines = [f"class {summary.get('draft_season')}: combine step {summary.get('step')}, "
             f"{len(cands)} tryout candidate(s)"]
    thr = summary.get("thresholds") or {}
    if thr:
        lines.append(f"  thresholds ({thr.get('position')}, n={thr.get('n')}): speed floor {thr.get('speed_floor')}, "
                     f"weight floor {thr.get('weight_floor')}, OVR cap {thr.get('ovr_cap')}")
    if not cands:
        lines.append("no combine tryouts")
    else:
        for c in cands:
            lines.append(f"  {c.get('name')}: {c.get('from_position')} -> {c.get('to_position')}, "
                         f"OVR {c.get('ovr_before')} -> {c.get('ovr_after')} ({c.get('reason')})")
    before, after = summary.get("before") or {}, summary.get("after") or {}
    groups = sorted(set(before) | set(after))
    if groups:
        lines.append("  composition: " + "; ".join(
            f"{g} {_pct(before.get(g))} -> {_pct(after.get(g))}" for g in groups))
    else:
        lines.append("  composition: (empty class)")
    return "\n".join(lines)


def format_report(events, draft_season):
    if not events:
        return f"class {draft_season}: no combine tryouts"
    lines = [f"class {draft_season}: {len(events)} combine tryout(s)"]
    for ev in events:
        p = ev.get("payload") or {}
        ovr_before = p.get("_ovr_before", p.get("ovr_before"))
        ovr_after = p.get("_ovr_after", p.get("ovr_after"))
        lines.append(f"  step {ev.get('step')} {ev.get('prospect_key')}: "
                     f"{p.get('from_position')} -> {p.get('to_position')} "
                     f"(OVR {ovr_before} -> {ovr_after}, team {ev.get('team_id')}) — "
                     f"{ev.get('headline')}")
    return "\n".join(lines)


def _candidate_key(candidate, draft_season):
    key = candidate.get("prospect_key")
    if not key:
        key = sv.prospect_key(draft_season, candidate.get("name"), candidate.get("from_position"))
    return key


# --------------------------------------------------------------------- CLI ----
def _open(connect, dsn, readonly):
    """(connection, owned): an injected connection is never closed by the tool."""
    if connect is not None:
        return connect(dsn), False
    return (open_readonly if readonly else open_writable)(dsn), True


def _close(conn, owned):
    if owned and hasattr(conn, "close"):
        conn.close()


def main(argv=None, connect=None, writer=None, reader=None, weights=None):
    """The CLI. `connect`, `writer`, `reader` and `weights` are injection points for the offline tests; the CLI
    itself opens the database (read-only for plan/report/dry-run) and loads the stored weights."""
    ap = argparse.ArgumentParser(prog="python3 -m tools.position_tryouts", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)

    def add_common(p, with_out=False):
        p.add_argument("--draft-season", type=int, required=True, help="the draft class (league season + 1)")
        p.add_argument("--db", metavar="DSN", help=f"a database DSN or name (default DATABASE_URL, else {DEFAULT_DSN})")
        p.add_argument("--save", metavar="PATH", help="the Madden save (apply writes a new file; never this one)")
        p.add_argument("--dry-run", action="store_true", help="print the plan and write neither events nor save edits")
        p.add_argument("--json", action="store_true", help="print the result as JSON")
        if with_out:
            p.add_argument("--out", metavar="PATH", help="the new save file for apply (default <save>.tryouts)")

    add_common(sub.add_parser("plan", help="show the class's tryout candidates and composition (read-only)"))
    apply_parser = sub.add_parser("apply", help="record the tryout events and, with --save, write the save edits")
    add_common(apply_parser, with_out=True)
    apply_parser.add_argument("--db-only", action="store_true",
                              help="apply to the database only, with no --save edits (must be stated explicitly)")
    add_common(sub.add_parser("report", help="read the stored tryout events back"))
    a = ap.parse_args(argv)
    if a.command == "apply":
        if not a.db:
            ap.error("apply needs an explicit --db (a DSN or database name)")
        if a.save and a.db_only:
            ap.error("apply: --save and --db-only are mutually exclusive")
        if not a.dry_run and not a.save and not a.db_only:
            ap.error("apply needs --save PATH to write the save edits, or --db-only to move only the database")

    if a.command == "plan":
        conn, owned = _open(connect, resolve_dsn(a.db), readonly=True)
        try:
            cur = conn.cursor() if hasattr(conn, "cursor") else conn
            p = st.plan(cur, a.draft_season, weights=weights)
            summary = plan_summary(p, a.draft_season)
        finally:
            _close(conn, owned)
        if a.json:
            print(json.dumps(summary, indent=1, default=str))
        else:
            print(format_plan(summary))
        return 0

    if a.command == "report":
        conn, owned = _open(connect, resolve_dsn(a.db), readonly=True)
        try:
            cur = conn.cursor() if hasattr(conn, "cursor") else conn
            events = stored_tryouts(cur, a.draft_season)
        finally:
            _close(conn, owned)
        if a.json:
            print(json.dumps(events, indent=1, default=str))
        else:
            print(format_report(events, a.draft_season))
        return 0

    # apply
    conn, owned = _open(connect, resolve_dsn(a.db), readonly=a.dry_run)
    cur = conn.cursor() if hasattr(conn, "cursor") else conn
    lines = []
    try:
        p = st.plan(cur, a.draft_season, weights=weights)
        summary = plan_summary(p, a.draft_season)
        if a.dry_run:
            # F18: a dry run builds the edits too, so a refused move is visible before anything is written.
            edits = save_tryouts.edits_for(p["candidates"], weights=weights, rows=p["rows"], log_fn=lines.append)
            summary = dict(summary, save_edits=len(list(save_tryouts.writable_edits(edits))),
                           refused=edits.refused)
            if a.json:
                print(json.dumps(dict(summary, dry_run=True), indent=1, default=str))
            else:
                text = format_plan(summary)
                print(text)
                for entry in edits.refused:
                    print(f"  would refuse: {entry.get('name') or entry.get('pgid')}: {entry.get('reason')}")
            return 0
        stored = st.stored_tryouts(cur, a.draft_season)
        save_result = None
        if stored:
            rows = st._read_rows(cur, a.draft_season)
            moves = st.moves_from_stored(cur, a.draft_season, stored, rows)
            st.reapply_stored(cur, a.draft_season, rows, moves, log=lines.append)
            rep = {"written": 0, "skipped_existing": len(stored), "moved": 0,
                   "step": stored[0].get("step") or st.combine_step(a.draft_season)}
            if a.save:
                save_result = save_tryouts.apply(
                    a.save, moves, a.out, weights=weights, rows=rows,
                    writer=writer, reader=reader, log_fn=lines.append)
        else:
            edits = save_tryouts.edits_for(p["candidates"], weights=weights, rows=p["rows"], log_fn=lines.append)
            accepted_pgids, player_types = [], {}
            for edit in save_tryouts.writable_edits(edits):
                accepted_pgids.append(str(edit[0]))
                player_types[str(edit[0])] = edit[1].get("PlayerType")
            accepted = set(accepted_pgids)
            new_moves = [c for c in p["candidates"]
                         if c.get("pgid") is not None and str(c.get("pgid")) in accepted]
            rep = st.record(cur, a.draft_season, p["step"], new_moves, apply=True, log=lines.append,
                            player_types=player_types) if new_moves else \
                {"written": 0, "skipped_existing": 0, "moved": 0, "step": p["step"]}
            if a.save and new_moves:
                save_result = save_tryouts.apply(
                    a.save, new_moves, a.out, weights=weights, rows=p["rows"],
                    writer=writer, reader=reader, log_fn=lines.append)
        if save_result is not None and not save_result.get("verified"):
            if hasattr(conn, "rollback"):
                conn.rollback()
            if a.json:
                print(json.dumps({"plan": summary, "record": rep, "save": save_result, "log": lines},
                                 indent=1, default=str))
            else:
                for line in lines:
                    print(line)
                print(f"save: {save_result['written']} player(s) written to {save_result['out_path']} "
                      f"(verified: {save_result['verified']})")
                for mismatch in save_result.get("mismatches") or ():
                    print(f"  mismatch: {mismatch}")
            return 1
        if hasattr(conn, "commit"):
            conn.commit()
    except Exception:
        if hasattr(conn, "rollback"):
            conn.rollback()
        raise
    finally:
        _close(conn, owned)

    if a.json:
        print(json.dumps({"plan": summary, "record": rep, "save": save_result, "log": lines},
                         indent=1, default=str))
    else:
        if not p["candidates"]:
            print("no combine tryouts")
        for line in lines:
            print(line)
        print(f"recorded: {rep['written']} tryout event(s), {rep['moved']} prospect(s) moved, "
              f"{rep['skipped_existing']} skipped")
        if save_result is not None:
            print(f"save: {save_result['written']} player(s) written to {save_result['out_path']} "
                  f"(verified: {save_result['verified']})")
            for mismatch in save_result.get("mismatches") or ():
                print(f"  mismatch: {mismatch}")
        elif a.save:
            print("save: no save edits written")
    return 0

if __name__ == "__main__":
    sys.exit(main())
