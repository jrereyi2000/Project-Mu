"""The tuning ledger's CLI (CLOSE_OUT_CHECKLIST P6-03; the record P6-05's freeze declaration cites).

  python3 -m tools.tuning_ledger add --constant NAME --value V --version V1 [--unit u] [--season N] [--scope s]
                                     [--report PATH] [--run LABEL] [--note TEXT] [--replace] [--set-by WHO]
  python3 -m tools.tuning_ledger populate [--from-json PATH | --from-clearances DIR | --canonical]
                                          [--recipe PATH] [--no-recipe-check] [--replace] [--set-by WHO]
  python3 -m tools.tuning_ledger export [--out PATH] [--from-clearances DIR | --canonical] [--recipe PATH]
                                        [--no-recipe-check] [--set-by WHO] [--include-db-meta]
  python3 -m tools.tuning_ledger show [--constant NAME] [--version V1] [--json]
  python3 -m tools.tuning_ledger diff V1 V2
  python3 -m tools.tuning_ledger freeze --version V [--report PATH] [--run LABEL] [--note TEXT] [--replace]

`show` prints the latest row per constant (the newest `set_at`), or one constant's, or one version's. `diff`
prints what changed between two versions — the table a freeze declaration cites. `freeze` marks a version as the
frozen one; a frozen version's rows are immutable, so a change after P6-05 needs a new version. `populate`
restores the whole snapshot: its constants and, after them, the freeze declarations it carries, so a rebuild of
`data/tuning/frozen.json` keeps the P6-05 freeze and `populate` then `export` is byte-identical to it; an offline
`export` carries the committed declarations too. `populate` is a rebuild, not a freeze: a snapshot whose
declaration names a different declarer is refused (M-4787 F2), and only `freeze --replace` re-declares a version.

Writes go to a `mu_scratch_*` database only, the rule the tuning tools share, and every write prints the target
it wrote to. Reads are allowed anywhere. The store and its varchar/type rules live in
`engines/tuning/tuning_ledger.py`; this file only parses arguments, opens the connection and prints.

Exit 0 ok, 1 a ledger conflict (a duplicate version without --replace, a frozen version, a version with no rows),
2 bad input (a missing or non-scratch DSN, an undeclared constant, a value the declaration refuses, bad arguments).
"""
import argparse
import json
import os
import re
import sys

from engines.tuning import tuning_ledger as led

WRITE_PREFIX = "mu_scratch_"
DEFAULT_DSN = "host=localhost dbname=madden user=postgres password=postgres"


def _connect(dsn):
    import psycopg
    return psycopg.connect(dsn)


def _dbname(conn, dsn):
    info = getattr(conn, "info", None)
    name = getattr(info, "dbname", None) if info is not None else None
    if name:
        return name
    for token in str(dsn).replace(";", " ").split():
        if token.startswith("dbname="):
            return token.split("=", 1)[1].strip("'\"")
    try:
        cur = conn.cursor()
        cur.execute("SELECT current_database()")
        row = cur.fetchone()
        value = row[0] if not isinstance(row, dict) else next(iter(row.values()))
        return value or "?"
    except Exception:                       # noqa: BLE001 - the caller prints "?" rather than crashing
        return "?"


def _redact_dsn(dsn):
    text = str(dsn or "")
    text = re.sub(r"://([^:@/\s]+):([^@/\s]+)@", r"://\1:***@", text)
    text = re.sub(r"(?i)(\bpassword\s*=\s*)(?:'[^']*'|\"[^\"]*\"|\S+)", r"\1***", text)
    return text


def _write_target(conn, dsn):
    name = _dbname(conn, dsn)
    if not str(name).startswith(WRITE_PREFIX):
        raise PermissionError(f"refusing {name!r}: the tuning ledger writes only to a {WRITE_PREFIX}* database "
                              f"(a read-only `show`/`diff` runs anywhere); DSN {_redact_dsn(dsn)}")
    print(f"target: {name}")
    return name


def _json_value(value):
    if value is None or isinstance(value, (int, float, bool, str)):
        return value
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _json_rows(rows):
    return [{key: _json_value(value) for key, value in row.items()} for row in rows]


def _table(rows, columns):
    if not rows:
        print("no rows")
        return
    widths = {column: max(len(column), *(len(str(_json_value(row.get(column),))) for row in rows))
              for column in columns}
    print("  ".join(column.ljust(widths[column]) for column in columns).rstrip())
    for row in rows:
        print("  ".join(str(_json_value(row.get(column),)).ljust(widths[column]) for column in columns).rstrip())


def _add(args, conn):
    cur = conn.cursor()
    _write_target(conn, args.dsn)
    row = led.record(cur, args.constant, args.value, args.version, unit=args.unit, season=args.season,
                     scope=args.scope, report_path=args.report, run_label=args.run, note=args.note,
                     set_by=args.set_by, replace=args.replace)
    conn.commit()
    print(f"recorded {row['constant_name']} = {row['value']} ({row['value_type']}"
          f"{', ' + row['unit'] if row['unit'] else ''}) at version {row['version']} (id {row['id']})")
    if row["report_path"]:
        print(f"receipt: {row['report_path']}" + (f" (run {row['run_label']})" if row["run_label"] else ""))
    return 0


def _show(args, conn):
    cur = conn.cursor()
    rows = led.show(cur, constant=args.constant, version=args.version)
    if args.json:
        print(json.dumps(_json_rows(rows), indent=2))
        return 0
    columns = (("constant_name", "version", "value", "value_type", "unit", "set_by", "report_path", "run_label")
               if args.version is None else
               ("constant_name", "version", "value", "value_type", "unit", "set_by", "report_path"))
    _table(rows, columns)
    return 0


def _diff(args, conn):
    cur = conn.cursor()
    changes = led.diff(cur, args.version_a, args.version_b)
    moved = [change for change in changes if change["status"] != "same"]
    if args.json:
        print(json.dumps(changes, indent=2, default=_json_value))
        return 0
    print(f"{args.version_a} -> {args.version_b}: {len(moved)} of {len(changes)} constants differ")
    rows = []
    for change in moved:
        rows.append({
            "constant_name": change["constant_name"],
            "status": change["status"],
            "before": None if change["before"] is None else change["before"]["value"],
            "after": None if change["after"] is None else change["after"]["value"],
        })
    _table(rows, ("constant_name", "status", "before", "after"))
    return 0


def _freeze(args, conn):
    cur = conn.cursor()
    _write_target(conn, args.dsn)
    row = led.freeze(cur, args.version, set_by=args.set_by, report_path=args.report, run_label=args.run,
                     note=args.note, replace=args.replace)
    conn.commit()
    print(f"frozen: version {row['version']} by {row['frozen_by']} at {row['frozen_at']}")
    if row["note"]:
        print(f"note: {row['note']}")
    return 0


def _committed_freezes(path=None):
    """The freeze declarations the committed snapshot carries (`data/tuning/frozen.json` by default). The
    declaration is part of the committed record, so an export built offline carries it too."""
    json_path = path or os.path.join(str(led._REPO_ROOT), "data", "tuning", "frozen.json")
    try:
        with open(json_path, encoding="utf-8") as fh:
            payload = json.load(fh)
    except OSError as err:
        raise led.LedgerError(f"cannot read {json_path}: {err}") from err
    freezes = payload.get("freezes") or []
    if not isinstance(freezes, list):
        raise led.LedgerError(f"{json_path}: expected a 'freezes' list")
    return freezes


def _snapshot_json_path(args):
    """The snapshot JSON a populate reads: `--from-json`, else the committed default. None for a canonical build."""
    if args.from_json is not None:
        return args.from_json
    if args.canonical or args.from_clearances is not None:
        return None
    return os.path.join(str(led._REPO_ROOT), "data", "tuning", "frozen.json")


def _load_entries_for_populate(args):
    if args.from_json is not None and (args.from_clearances is not None or args.canonical):
        raise led.LedgerError("--from-json cannot be combined with --canonical or --from-clearances")
    if args.from_clearances is not None:
        return led.canonical_entries(
            clearances_dir=args.from_clearances,
            recipe_path=args.recipe,
            verify_recipe=not args.no_recipe_check,
        )
    if args.canonical:
        return led.canonical_entries(
            recipe_path=args.recipe,
            verify_recipe=not args.no_recipe_check,
        )
    if args.recipe is not None or args.no_recipe_check:
        raise led.LedgerError(
            "--recipe and --no-recipe-check are only meaningful with --canonical or --from-clearances "
            "(the default --from-json path loads a pre-built snapshot JSON)"
        )
    json_path = _snapshot_json_path(args)
    try:
        with open(json_path, encoding="utf-8") as fh:
            payload = json.load(fh)
    except OSError as err:
        raise led.LedgerError(f"cannot read {json_path}: {err}") from err
    entries = payload.get("constants")
    if not isinstance(entries, list):
        raise led.LedgerError(f"{json_path}: expected a 'constants' list")
    p4_verified = (payload.get("sources") or {}).get("p4_supersim", {}).get("recipe_verified")
    if p4_verified is False:
        out = []
        for entry in entries:
            item = dict(entry)
            note = str(item.get("note") or "")
            if item.get("version") == "p4-final" and "recipe_verified=false" not in note:
                item["note"] = f"{note}; recipe_verified=false" if note else "recipe_verified=false"
            out.append(item)
        return out
    return entries


def _load_snapshot_for_populate(args):
    """(constants, freezes) for populate. A snapshot file carries its own declarations; a canonical build carries
    the committed ones, because the freeze is part of the committed record and a rebuild must not lose it."""
    entries = _load_entries_for_populate(args)
    json_path = _snapshot_json_path(args)
    freezes = _committed_freezes(json_path) if json_path is not None else _committed_freezes()
    return entries, freezes


def _populate(args, conn):
    cur = conn.cursor()
    _write_target(conn, args.dsn)
    entries, freezes = _load_snapshot_for_populate(args)
    rows = led.populate_entries(cur, entries, set_by=args.set_by, replace=args.replace, freezes=freezes)
    conn.commit()
    print(f"populated {len(rows)} constant rows")
    if freezes:
        print(f"restored {len(freezes)} freeze declarations")
    return 0


def _export(args, conn):
    recipe_info = led._verify_p4_recipe(
        args.recipe if args.recipe is not None else led._DEFAULT_RECIPE,
        verify_recipe=not args.no_recipe_check,
    )
    if conn is not None:
        snapshot = led.export_snapshot(
            conn.cursor(),
            include_db_meta=args.include_db_meta,
            recipe_verified=recipe_info["recipe_verified"],
            recipe_path=recipe_info["recipe_path"],
            recipe_sha256=recipe_info["recipe_sha256"],
            recipe_map=recipe_info["recipe_map"],
        )
    else:
        actor_value = led.actor(args.set_by)
        entries = led.canonical_entries(
            clearances_dir=args.from_clearances,
            recipe_path=args.recipe,
            verify_recipe=not args.no_recipe_check,
        )
        for entry in entries:
            entry["set_by"] = entry.get("set_by") or actor_value
        snapshot = led.export_snapshot(
            entries=entries,
            freezes=_committed_freezes(),
            recipe_verified=recipe_info["recipe_verified"],
            recipe_path=recipe_info["recipe_path"],
            recipe_sha256=recipe_info["recipe_sha256"],
        )
    rendered = json.dumps(snapshot, indent=2) + "\n"
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(rendered)
        print(f"exported {snapshot['constant_count']} constants to {args.out}")
    else:
        sys.stdout.write(rendered)
    return 0


def main(argv=None, connect=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dsn", default=os.environ.get("DATABASE_URL"), help="PostgreSQL DSN (default DATABASE_URL)")
    verbs = parser.add_subparsers(dest="command", required=True)

    def dsn_option(sub, suppress_default=True):
        """`--dsn` after the verb too; SUPPRESS keeps the top-level value when it is not repeated."""
        kwargs = {"default": argparse.SUPPRESS} if suppress_default else {}
        sub.add_argument("--dsn", help="PostgreSQL DSN (default DATABASE_URL)", **kwargs)

    add = verbs.add_parser("add", help="record one constant's value under a version")
    dsn_option(add)
    add.add_argument("--constant", required=True)
    add.add_argument("--value", required=True)
    add.add_argument("--version", required=True)
    add.add_argument("--unit")
    add.add_argument("--season", type=int)
    add.add_argument("--scope")
    add.add_argument("--report", help="the report or receipt that justifies the value (never inferred)")
    add.add_argument("--run", help="the run label that set it (never inferred)")
    add.add_argument("--note")
    add.add_argument("--replace", action="store_true", help="overwrite the (constant, version) row in place")
    add.add_argument("--set-by", help="who set it (default MU_SET_BY, else MU_AGENT_MODEL)")

    populate = verbs.add_parser("populate", help="populate a scratch ledger from frozen.json or clearances")
    dsn_option(populate)
    populate.add_argument("--from-json", help="snapshot JSON path (default data/tuning/frozen.json)")
    populate.add_argument("--from-clearances", help="PROTORUNC clearances directory (builds canonical entries)")
    populate.add_argument("--canonical", action="store_true", help="build canonical entries from default clearances/receipts")
    populate.add_argument("--recipe", help="path to Mu_MuSupersimP4Final recipe.json for --canonical/--from-clearances")
    populate.add_argument("--no-recipe-check", action="store_true",
                          help="skip P4 supersim recipe.json verification for --canonical/--from-clearances")
    populate.add_argument("--replace", action="store_true", help="overwrite existing (constant, version) rows")
    populate.add_argument("--set-by", help="who set it (default MU_SET_BY, else MU_AGENT_MODEL)")

    export = verbs.add_parser("export", help="export the tuning ledger as mu-tuning-ledger-v1 JSON")
    dsn_option(export)
    export.add_argument("--out", help="write JSON to PATH (default stdout)")
    export.add_argument("--from-clearances", help="build offline from clearances dir without reading a DB")
    export.add_argument("--canonical", action="store_true", help="build offline from default clearances/receipts without a DB")
    export.add_argument("--recipe", help="path to Mu_MuSupersimP4Final recipe.json for offline canonical export")
    export.add_argument("--no-recipe-check", action="store_true", help="skip P4 supersim recipe.json verification (recorded in export)")
    export.add_argument("--include-db-meta", action="store_true", help="include row id and set_at/frozen_at timestamps")
    export.add_argument("--set-by", help="who set it for offline export (default MU_SET_BY, else MU_AGENT_MODEL)")

    show = verbs.add_parser("show", help="the latest row per constant, one constant, or one version")
    dsn_option(show)
    show.add_argument("--constant")
    show.add_argument("--version")
    show.add_argument("--json", action="store_true")

    diff = verbs.add_parser("diff", help="what changed between two versions")
    dsn_option(diff)
    diff.add_argument("version_a")
    diff.add_argument("version_b")
    diff.add_argument("--json", action="store_true")

    freeze = verbs.add_parser("freeze", help="mark a version as the frozen one")
    dsn_option(freeze)
    freeze.add_argument("--version", required=True)
    freeze.add_argument("--report")
    freeze.add_argument("--run")
    freeze.add_argument("--note")
    freeze.add_argument("--replace", action="store_true")
    freeze.add_argument("--set-by")

    args = parser.parse_args(argv)
    offline_export = args.command == "export" and (args.canonical or args.from_clearances is not None)
    if not args.dsn and not offline_export:
        parser.error("no DSN: pass --dsn or set DATABASE_URL")

    handler = {"add": _add, "populate": _populate, "export": _export,
               "show": _show, "diff": _diff, "freeze": _freeze}[args.command]
    conn = None
    if not offline_export:
        try:
            conn = (connect or _connect)(args.dsn)
        except Exception as err:            # noqa: BLE001 - a bad DSN is a bad request, not a traceback
            print(f"cannot connect to {_redact_dsn(args.dsn)!r}: {err}", file=sys.stderr)
            return 2
    try:
        return handler(args, conn)
    except PermissionError as err:
        print(str(err), file=sys.stderr)
        return 2
    except (led.DuplicateEntry, led.FrozenVersion, led.MissingVersion) as err:
        print(str(err), file=sys.stderr)
        return 1
    except led.LedgerError as err:
        print(str(err), file=sys.stderr)
        return 2
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:               # noqa: BLE001 - a fake or already-closed connection is fine
                pass


if __name__ == "__main__":
    sys.exit(main())
