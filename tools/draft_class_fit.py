"""Rookie-class shape fit: report a draft class against the expected shape
(DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN.md §2.5; PROJECT_SPEC §3.3c).

Reads a draft class read-only and prints the band table, the position table, the dev shares and one verdict
line per gate from engines/draft_class_shape.compare. It writes nothing: the gate reports, it never corrects.

  python3 -m tools.draft_class_fit --draft-season 2030 [--json] [--db DSN]
  python3 -m tools.draft_class_fit --rows class.json [--json]        # offline, no database

The class comes from the database: `draft_prospects` (pick, position, OVR, height, weight, age),
`player_seasons` (the dev trait, joined on `season = draft_season`, never a later year; M-4951 F1) and
`scout_prospect_ratings` (the hidden ratings, matched by `prospect_key` or by pgid). `--rows` reads the same row dicts from a JSON list instead, which is
how a class is checked without a database; `--help` and `--rows` need neither a database nor a network.
"""
import argparse
import json
import os
import sys

from engines import draft_class_shape as shape

DEFAULT_DSN = "host=localhost dbname=madden user=postgres password=postgres"


# ------------------------------------------------------------------ reading ----
def resolve_dsn(db=None):
    """A DSN from --db (a DSN, or a bare database name) or DATABASE_URL; the same reading
    tools/repair_redraft_facts uses."""
    if not db:
        return os.environ.get("DATABASE_URL", DEFAULT_DSN)
    if "=" in db or "://" in db:
        return db
    return f"host=localhost dbname={db} user=postgres password=postgres"


def open_readonly(dsn):
    """A connection every statement on which is refused if it tries to write: the gate only reads."""
    import psycopg
    return psycopg.connect(dsn, autocommit=True, options="-c default_transaction_read_only=on")


def _placeholder(conn):
    """`?` on a sqlite3 fixture connection, `%s` on psycopg (the CLI's own database)."""
    return "?" if type(conn).__module__.split(".")[0] == "sqlite3" else "%s"


def _json(value):
    return json.loads(value) if isinstance(value, (str, bytes)) else value


def read_rows(conn, draft_season):
    """The class's rows as `compare` takes them, read-only. `conn` is a psycopg connection or a DB-API
    connection with the same tables (the tests pass a sqlite fixture); nothing is written."""
    from engines.scouting_value import prospect_key
    ph = _placeholder(conn)
    cur = conn.cursor() if hasattr(conn, "cursor") else conn
    cur.execute(f"""SELECT d.id, d.full_name, d.position, d.projected_pick, d.ovr, d.height_in, d.weight,
                           d.age, ps.dev_trait, p.madden_pgid
                    FROM draft_prospects d
                    LEFT JOIN players p ON p.id = d.player_id
                    LEFT JOIN player_seasons ps ON ps.player_id = d.player_id AND ps.season = d.draft_season
                    WHERE d.draft_season = {ph}
                    ORDER BY d.id""", (draft_season,))
    prospects = cur.fetchall()
    ratings_by_key, ratings_by_pgid = {}, {}
    try:
        cur.execute(f"SELECT prospect_key, pgid, ratings FROM scout_prospect_ratings WHERE draft_season = {ph}",
                    (draft_season,))
        for key, pgid, ratings in cur.fetchall():
            ratings = _json(ratings) or {}
            if key:
                ratings_by_key[key] = ratings
            if pgid is not None:
                ratings_by_pgid[int(pgid)] = ratings
    except Exception:
        # A database without the hidden-ratings table (a scanned class) has no ratings to check; the gate's
        # self-consistency section reports the count instead of failing.
        if hasattr(conn, "rollback"):
            conn.rollback()
        ratings_by_key, ratings_by_pgid = {}, {}

    out = []
    for (_id, name, position, pick, ovr, height, weight, age, dev, madden_pgid) in prospects:
        key = prospect_key(draft_season, name, position)
        ratings = ratings_by_key.get(key)
        if ratings is None and madden_pgid is not None:
            ratings = ratings_by_pgid.get(int(madden_pgid))
        out.append({"name": name, "position": position, "pick": pick, "ovr": ovr, "dev_trait": dev,
                    "height": height, "weight": weight, "age": age, "ratings": ratings})
    return out


def rows_from_file(path):
    """The `--rows` file: a JSON list of the same row dicts."""
    with open(path) as fh:
        rows = json.load(fh)
    if not isinstance(rows, list):
        raise SystemExit(f"{path}: expected a JSON list of row dicts")
    return rows


# ---------------------------------------------------------------- printing ----
def _num(value, digits=1):
    if value is None:
        return "-"
    if isinstance(value, float):
        # A share reads at three decimals, an OVR at one: 0.1 vs 0.1 hides a real 2-point gap.
        if digits == 1 and abs(value) < 1:
            digits = 3
        return f"{value:.{digits}f}"
    return str(value)


def _flag(entry):
    if entry.get("skipped"):
        return "SKIP"
    return "PASS" if entry["pass"] else "FAIL"


def _band_table(section):
    lines = [f"  {'band':10} {'n':>3} {'mean':>6} {'exp':>6} {'sd':>5} {'exp sd':>6}  gate"]
    for e in section["entries"]:
        lines.append(f"  {e['gate']:10} {e['n']:>3} {_num(e['actual']):>6} {_num(e['expected']):>6} "
                     f"{_num(e.get('actual_sd')):>5} {_num(e.get('expected_sd')):>6}  {_flag(e)}")
    return lines


def _entry_table(heading, columns, entries, width=10, digits=1):
    lines = [f"  {columns[0]:{width}} {'n':>3} " + " ".join(f"{c:>7}" for c in columns[1:]) + "  gate"]
    for e in entries:
        lines.append(f"  {str(e['gate']):{width}} {e['n']:>3} "
                     + " ".join(f"{_num(e.get(k), digits):>7}" for k in columns[1:]) + f"  {_flag(e)}")
    return [heading] + lines


def verdict_lines(sections):
    """One line per gate, then the class verdict."""
    lines = []
    for name in shape.SECTION_NAMES:
        section = sections[name]
        failing = [e for e in section["entries"] if not e["pass"]]
        if section.get("skipped"):
            detail = section.get("reason") or "nothing to judge"
            lines.append(f"GATE {name:16} SKIP   {detail}")
        elif failing:
            worst = failing[0]
            detail = f"{worst['gate']}: actual {_num(worst['actual'])} vs expected {_num(worst['expected'])}"
            if worst.get("tolerance"):
                detail += f" (±{_num(worst['tolerance'])})"
            lines.append(f"GATE {name:16} FAIL   {detail} ({len(failing)} failing)")
        else:
            lines.append(f"GATE {name:16} PASS   {len(section['entries'])} checked")
    lines.append(f"VERDICT {'PASS' if shape.verdict(sections) else 'FAIL'}")
    return lines


def report(rows, sections, draft_season=None, source=None):
    rated = sum(1 for r in rows if r.get("ovr") is not None)
    dev_unknown = sections["dev"].get("unknown", 0)
    head = f"class {draft_season if draft_season is not None else '(rows file)'}: {len(rows)} rows"
    head += f", {rated} with an OVR"
    if source:
        head += f" — {source}"
    lines = [head]
    if dev_unknown:
        lines.append(f"  {dev_unknown} rows carry no dev trait (unlinked or Hidden): counted unknown, not Normal")
    lines += [""] + _band_table(sections["level"])
    lines += [""] + _entry_table("Position shape (mean OVR by group)",
                                 ("group", "actual", "expected", "tolerance"), sections["position"]["entries"])
    comp = sections["composition"]
    lines += [""] + _entry_table("Composition (share of the class by group, vs real NFL drafts 2015-2026)",
                                 ("group", "actual", "expected"), comp["entries"], width=12, digits=3)
    if comp.get("class_size"):
        lines.append(f"  class size {comp['class_size']}")
    lines += [""] + _entry_table("Dev shares",
                                 ("trait", "actual", "expected"), sections["dev"]["entries"], width=12,
                                 digits=3)
    phys = sections["physicals"]["entries"]
    lines += [""] + _entry_table("Physicals (share inside the group's band)",
                                 ("gate", "actual", "expected"), phys, width=14, digits=2)
    sc = sections["self_consistency"]
    lines += [""] + _entry_table("Self-consistency (share of rows inside ±1 OVR)",
                                 ("gate", "actual", "expected"), sc["entries"], width=14, digits=3)
    skipped = sc.get("skipped_no_ratings", 0)
    if skipped:
        lines.append(f"  {skipped} rows carry no ratings: skipped by self-consistency")
    failures = (sc["entries"][0].get("failures") or []) if sc["entries"] else []
    for f in failures[:5]:
        lines.append(f"  {f['name']} ({f['position']}): stored {_num(f['ovr'])} vs predicted {f['predicted']}")
    if len(failures) > 5:
        lines.append(f"  … and {len(failures) - 5} more")
    lines += [""] + verdict_lines(sections)
    return "\n".join(lines)


def as_json(rows, sections, draft_season=None, source=None):
    return {
        "draft_season": draft_season,
        "source": source,
        "row_count": len(rows),
        "verdict": shape.verdict(sections),
        "verdicts": {name: sections[name]["pass"] for name in shape.SECTION_NAMES},
        "sections": sections,
        "expected": shape.EXPECTED,
    }


# --------------------------------------------------------------------- CLI ----
def main(argv=None, connect=None, weights=None):
    """The CLI. `connect` and `weights` are injection points for a caller with its own connection and weights
    document (the tests use them); the CLI itself opens the read-only database and loads the stored weights."""
    ap = argparse.ArgumentParser(prog="python3 -m tools.draft_class_fit",
                                 description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--draft-season", type=int, help="the draft class (league season + 1) to read")
    ap.add_argument("--rows", metavar="FILE", help="a JSON list of row dicts, read instead of the database")
    ap.add_argument("--db", metavar="DSN", help=f"a database DSN or name (default DATABASE_URL, else {DEFAULT_DSN})")
    ap.add_argument("--json", action="store_true", help="print the tables and verdicts as JSON")
    a = ap.parse_args(argv)
    if not a.rows and a.draft_season is None:
        ap.error("one of --draft-season or --rows is required")

    if a.rows:
        rows = rows_from_file(a.rows)
        source = a.rows
    else:
        conn = (connect or open_readonly)(resolve_dsn(a.db))
        try:
            rows = read_rows(conn, a.draft_season)
        finally:
            if hasattr(conn, "close"):
                conn.close()
        source = f"database, draft_season {a.draft_season}"

    sections = shape.compare(rows, weights=weights)
    if a.json:
        print(json.dumps(as_json(rows, sections, a.draft_season, source), indent=1, default=str))
    else:
        print(report(rows, sections, a.draft_season, source))
    return 0


if __name__ == "__main__":
    sys.exit(main())
