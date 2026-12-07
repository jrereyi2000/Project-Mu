"""The tuning ledger (CLOSE_OUT_CHECKLIST P6-03's machinery; P6-05 freezes against it).

Offline: the migration is built in an in-memory SQLite database behind the shared psycopg-like FakeCursor, and
the CLI runs over the same cursor through an injected connect function, so record/show/diff/freeze are exercised
without a server. The integration test applies the migration twice on a throwaway `mu_scratch_*` PostgreSQL
database selected by `MU_TUNING_LEDGER_TEST_DSN` (skipped without it).

The contract the tests pin: one row per (constant, version), a value validated against its declared type, the
report path and run label accepted explicitly, a frozen version immutable, and `diff` reporting what a freeze
declaration will cite.
"""
import hashlib
import json
import os
import re
import sqlite3

import pytest

from db import migrate
from engines.tuning import tuning_ledger as led
from tests.test_inbox_store import FakeCursor, sqlite_ddl

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
MIGRATION = os.path.join(ROOT, "db", "migrations", "2027_03_01_tuning_ledger.sql")
INIT_DB = os.path.join(ROOT, "db", "init_db.sql")
VERSION = "2027_03_01_tuning_ledger"
FILENAME = "2027_03_01_tuning_ledger.sql"


# ----------------------------------------------------------------------------------------------- fixtures ---

@pytest.fixture(autouse=True)
def restore_declared():
    """A test may declare its own constants; the shipped registry comes back afterwards."""
    saved = dict(led.DECLARED)
    try:
        yield
    finally:
        led.DECLARED.clear()
        led.DECLARED.update(saved)


def _db(installed=True):
    conn = sqlite3.connect(":memory:", isolation_level=None)
    conn.execute("CREATE TABLE schema_migrations (version TEXT PRIMARY KEY, filename TEXT NOT NULL)")
    if installed:
        conn.executescript(sqlite_ddl(open(MIGRATION).read()))
    return conn, FakeCursor(conn)


class _FakeConn:
    """What the CLI needs from a psycopg connection, over the fake cursor."""

    def __init__(self, cur, dbname):
        self._cur = cur
        self.info = type("Info", (), {"dbname": dbname})()
        self.committed = 0

    def cursor(self):
        return self._cur

    def commit(self):
        self.committed += 1

    def close(self):
        pass


def _cli(monkeypatch, name="mu_scratch_tuning_ledger_cli"):
    conn, cur = _db()
    monkeypatch.setenv("MU_SET_BY", "builder-53")
    from tools import tuning_ledger as cli
    connect = lambda dsn: _FakeConn(cur, name)  # noqa: E731
    return cli, connect, cur


# ------------------------------------------------------------------------------------- value validation ---

def test_declared_constants_validate_their_types():
    assert led.canonical_value("TALK_STALL", "0.60") == "0.6"
    assert led.canonical_value("TALK_STALL", 0.64) == "0.64"
    led.declare("TEST_COUNT", "int", unit="count")
    assert led.canonical_value("TEST_COUNT", "7") == "7"
    with pytest.raises(led.InvalidValue):
        led.canonical_value("TEST_COUNT", "7.5")
    with pytest.raises(led.InvalidValue):
        led.canonical_value("TEST_COUNT", "seven")


def test_bool_and_enum_values_are_validated():
    led.declare("TEST_FLAG", "bool")
    assert led.canonical_value("TEST_FLAG", "TRUE") == "true"
    assert led.canonical_value("TEST_FLAG", "no") == "false"
    with pytest.raises(led.InvalidValue):
        led.canonical_value("TEST_FLAG", "maybe")
    led.declare("TEST_MODE", "enum", values=("ANCHOR", "FIRM"))
    assert led.canonical_value("TEST_MODE", "FIRM") == "FIRM"
    with pytest.raises(led.InvalidValue) as err:
        led.canonical_value("TEST_MODE", "LOOSE")
    assert "ANCHOR" in str(err.value) and "FIRM" in str(err.value)


def test_an_undeclared_constant_is_refused():
    with pytest.raises(led.UnknownConstant) as err:
        led.canonical_value("NOT_DECLARED_ANYWHERE", "1")
    assert "NOT_DECLARED_ANYWHERE" in str(err.value)


def test_a_constant_declaration_rejects_a_bad_type():
    with pytest.raises(led.LedgerError):
        led.declare("TEST_BAD", "number")


# ---------------------------------------------------------------------------------------------- writing ---

def test_record_returns_the_row_with_its_type_and_unit():
    _conn, cur = _db()
    row = led.record(cur, "TALK_STALL", "0.60", "v9", report_path="docs/reference/TUNING_LEDGER.md",
                     run_label="p3-08-remeasure", note="re-measured", set_by="builder-53", season=2036,
                     scope="planner")
    assert row["constant_name"] == "TALK_STALL"
    assert row["value"] == "0.6"
    assert row["value_type"] == "float"
    assert row["unit"] == "share"
    assert row["version"] == "v9"
    assert row["report_path"] == "docs/reference/TUNING_LEDGER.md"
    assert row["run_label"] == "p3-08-remeasure"
    assert row["set_by"] == "builder-53"
    assert row["season"] == 2036 and row["scope"] == "planner"
    assert row["id"]


def test_nothing_is_inferred_for_the_receipt():
    """No report path or run label is derived: with neither passed, both are NULL."""
    _conn, cur = _db()
    row = led.record(cur, "TALK_STALL", "0.6", "v9", set_by="builder-53")
    assert row["report_path"] is None and row["run_label"] is None and row["unit"] == "share"


def test_a_duplicate_constant_and_version_is_refused():
    _conn, cur = _db()
    first = led.record(cur, "TALK_STALL", "0.6", "v9", set_by="builder-53")
    with pytest.raises(led.DuplicateEntry) as err:
        led.record(cur, "TALK_STALL", "0.64", "v9", set_by="builder-53")
    message = str(err.value)
    assert "TALK_STALL" in message and "v9" in message and "replace" in message
    assert first["id"] == led.show(cur, constant="TALK_STALL")[0]["id"]


def test_replace_overwrites_the_one_row_in_place():
    _conn, cur = _db()
    first = led.record(cur, "TALK_STALL", "0.6", "v9", report_path="old.md", set_by="builder-53")
    second = led.record(cur, "TALK_STALL", "0.64", "v9", report_path="new.md", run_label="remeasure",
                        set_by="builder-53", replace=True)
    assert second["id"] == first["id"]
    assert second["value"] == "0.64"
    assert second["report_path"] == "new.md" and second["run_label"] == "remeasure"
    rows = led.show(cur)
    assert len(rows) == 1


def test_a_frozen_version_is_immutable():
    _conn, cur = _db()
    led.record(cur, "TALK_STALL", "0.6", "v9", set_by="builder-53")
    led.freeze(cur, "v9", set_by="builder-53", note="P6-05 declaration")
    with pytest.raises(led.FrozenVersion):
        led.record(cur, "TALK_STALL", "0.64", "v9", set_by="builder-53", replace=True)


def test_record_many_writes_one_batch_and_one_receipt():
    _conn, cur = _db()
    led.declare("TEST_COUNT", "int")
    rows = led.record_many(cur, [{"constant": "TALK_STALL", "value": "0.6"},
                                 {"constant": "TEST_COUNT", "value": "12"}],
                           version="v9", report_path="docs/reference/TUNING_LEDGER.md", run_label="p3-08",
                           set_by="builder-53")
    assert [r["constant_name"] for r in rows] == ["TALK_STALL", "TEST_COUNT"]
    assert all(r["report_path"] == "docs/reference/TUNING_LEDGER.md" for r in rows)
    assert all(r["run_label"] == "p3-08" for r in rows)


def test_the_actor_is_resolved_and_never_guessed(monkeypatch):
    monkeypatch.delenv("MU_SET_BY", raising=False)
    monkeypatch.delenv("MU_AGENT_MODEL", raising=False)
    _conn, cur = _db()
    with pytest.raises(led.LedgerError) as err:
        led.record(cur, "TALK_STALL", "0.6", "v9")
    assert "MU_SET_BY" in str(err.value) and "MU_AGENT_MODEL" in str(err.value)
    assert led.actor("someone") == "someone"
    monkeypatch.setenv("MU_SET_BY", "env-actor")
    assert led.actor() == "env-actor"


def test_an_uninstalled_ledger_is_named(monkeypatch):
    _conn, cur = _db(installed=False)
    assert led.installed(cur) is False
    with pytest.raises(led.NotInstalled) as err:
        led.record(cur, "TALK_STALL", "0.6", "v9", set_by="builder-53")
    assert VERSION in str(err.value)


def test_a_bad_version_is_refused():
    _conn, cur = _db()
    for bad in ("", "v 1", "v1;drop"):
        with pytest.raises(led.InvalidValue):
            led.record(cur, "TALK_STALL", "0.6", bad, set_by="builder-53")


# ----------------------------------------------------------------------------------- show, diff, freeze ---

def test_show_defaults_to_the_latest_row_per_constant():
    _conn, cur = _db()
    led.declare("TEST_COUNT", "int")
    led.record(cur, "TALK_STALL", "0.6", "v1", set_by="builder-53")
    led.record(cur, "TEST_COUNT", "10", "v1", set_by="builder-53")
    led.record(cur, "TALK_STALL", "0.6", "v2", set_by="builder-53")
    latest = led.show(cur)
    assert [(r["constant_name"], r["version"]) for r in latest] == [("TALK_STALL", "v2"), ("TEST_COUNT", "v1")]
    assert [r["version"] for r in led.show(cur, constant="TALK_STALL")] == ["v2"]
    assert [r["version"] for r in led.show(cur, version="v1")] == ["v1", "v1"]


def test_diff_reports_changed_added_and_removed():
    _conn, cur = _db()
    led.declare("TEST_COUNT", "int")
    led.declare("TEST_RETIRED", "bool")
    led.record_many(cur, [{"constant": "TALK_STALL", "value": "0.6"},
                          {"constant": "TEST_COUNT", "value": "10"},
                          {"constant": "TEST_RETIRED", "value": "true"}],
                    version="v1", set_by="builder-53")
    led.record_many(cur, [{"constant": "TALK_STALL", "value": "0.64"},
                          {"constant": "TEST_COUNT", "value": "10"}],
                    version="v2", set_by="builder-53")
    changes = {c["constant_name"]: c for c in led.diff(cur, "v1", "v2")}
    assert changes["TALK_STALL"]["status"] == "changed"
    assert (changes["TALK_STALL"]["before"]["value"], changes["TALK_STALL"]["after"]["value"]) == ("0.6", "0.64")
    assert changes["TEST_COUNT"]["status"] == "same"
    assert changes["TEST_RETIRED"]["status"] == "removed"
    assert changes["TEST_RETIRED"]["after"] is None


def test_diff_added_and_a_missing_version():
    _conn, cur = _db()
    led.record(cur, "TALK_STALL", "0.6", "v1", set_by="builder-53")
    led.declare("TEST_COUNT", "int")
    led.record_many(cur, [{"constant": "TALK_STALL", "value": "0.6"},
                          {"constant": "TEST_COUNT", "value": "3"}],
                    version="v2", set_by="builder-53")
    changes = {c["constant_name"]: c for c in led.diff(cur, "v1", "v2")}
    assert changes["TEST_COUNT"]["status"] == "added"
    with pytest.raises(led.MissingVersion):
        led.diff(cur, "v1", "v99")


def test_freeze_needs_rows_and_refuses_a_second_declaration():
    _conn, cur = _db()
    with pytest.raises(led.MissingVersion):
        led.freeze(cur, "v9", set_by="builder-53")
    led.record(cur, "TALK_STALL", "0.6", "v9", set_by="builder-53")
    frozen = led.freeze(cur, "v9", set_by="builder-53", report_path="docs/reference/TUNING_LEDGER.md",
                        run_label="p6-05", note="no constant moves without a version bump")
    assert frozen["version"] == "v9" and frozen["frozen_by"] == "builder-53"
    assert led.is_frozen(cur, "v9") is True
    assert led.is_frozen(cur, "v1") is False
    with pytest.raises(led.FrozenVersion):
        led.freeze(cur, "v9", set_by="builder-53")
    again = led.freeze(cur, "v9", set_by="builder-53", note="corrected note", replace=True)
    assert again["note"] == "corrected note"
    assert again["frozen_by"] == "builder-53"


# ---------------------------------------------------------------------------------------------- migration ---

def _statements():
    sql = re.sub(r"--[^\n]*", "", open(MIGRATION).read())
    return [" ".join(s.split()) for s in sql.split(";") if s.strip()]


def test_migration_is_additive_and_idempotent():
    sql = " ".join(open(MIGRATION).read().split())
    assert "CREATE TABLE IF NOT EXISTS tuning_ledger (" in sql
    assert "CREATE TABLE IF NOT EXISTS tuning_ledger_freezes (" in sql
    assert not re.search(r"\b(DROP|ALTER)\b", re.sub(r"--[^\n]*", "", sql))
    assert sql.count("BEGIN;") == 1 and sql.count("COMMIT;") == 1
    assert sql.count("CREATE TABLE IF NOT EXISTS") == 2


def test_migration_makes_one_row_per_constant_and_version():
    body = open(MIGRATION).read()
    assert re.search(r"UNIQUE \(constant_name, version\)", body)
    index = re.search(r"CREATE INDEX IF NOT EXISTS (\w+)\s+ON tuning_ledger \(([^)]*)\)", body)
    assert index, "no latest-version index"
    assert index.group(1) == "tuning_ledger_latest"
    assert "constant_name" in index.group(2) and "set_at DESC" in index.group(2)


def test_migration_declares_every_ledger_column():
    body = open(MIGRATION).read()
    table = body[body.index("CREATE TABLE IF NOT EXISTS tuning_ledger ("):]
    table = table[:table.index(");")]
    for column in led.COLUMNS:
        assert re.search(rf"^\s*{column}\s", table, re.MULTILINE), column
    freezes = body[body.index("CREATE TABLE IF NOT EXISTS tuning_ledger_freezes ("):]
    for column in led.FREEZE_COLUMNS:
        assert re.search(rf"^\s*{column}\s", freezes, re.MULTILINE), column


def test_init_db_mirrors_the_tables_and_records_the_real_checksum():
    init = " ".join(open(INIT_DB).read().split())
    assert "CREATE TABLE IF NOT EXISTS tuning_ledger (" in init
    assert "CREATE TABLE IF NOT EXISTS tuning_ledger_freezes (" in init
    assert "CREATE INDEX IF NOT EXISTS tuning_ledger_latest ON tuning_ledger" in init
    checksum = migrate.checksum(MIGRATION)
    assert checksum == hashlib.sha256(
        open(MIGRATION, "rb").read().replace(b"\r\n", b"\n").replace(b"\r", b"\n")).hexdigest()
    assert f"('{VERSION}', '{FILENAME}', '{checksum}', 'init_db.sql')" in init


# ---------------------------------------------------------------------------------------------------- CLI ---

def test_cli_add_prints_its_target_and_the_row(monkeypatch, capsys):
    cli, connect, _cur = _cli(monkeypatch)
    assert cli.main(["add", "--constant", "TALK_STALL", "--value", "0.6", "--version", "v9",
                     "--report", "docs/reference/TUNING_LEDGER.md", "--run", "p3-08", "--dsn", "x"],
                    connect=connect) == 0
    out = capsys.readouterr().out
    assert "mu_scratch_tuning_ledger_cli" in out
    assert "TALK_STALL" in out and "0.6" in out and "v9" in out


def test_cli_refuses_a_non_scratch_target(monkeypatch, capsys):
    cli, connect, _cur = _cli(monkeypatch, name="madden_tune_p2g")
    assert cli.main(["add", "--constant", "TALK_STALL", "--value", "0.6", "--version", "v9",
                     "--dsn", "x"], connect=connect) == 2
    err = capsys.readouterr().err
    assert "mu_scratch_" in err and "madden_tune_p2g" in err


def test_cli_duplicate_is_exit_1_and_replace_works(monkeypatch, capsys):
    cli, connect, _cur = _cli(monkeypatch)
    base = ["add", "--constant", "TALK_STALL", "--value", "0.6", "--version", "v9", "--dsn", "x"]
    assert cli.main(base, connect=connect) == 0
    capsys.readouterr()
    assert cli.main(base, connect=connect) == 1
    assert "replace" in capsys.readouterr().err
    assert cli.main(base + ["--replace"], connect=connect) == 0


def test_cli_show_json_and_diff(monkeypatch, capsys):
    cli, connect, _cur = _cli(monkeypatch)
    assert cli.main(["add", "--constant", "TALK_STALL", "--value", "0.6", "--version", "v1",
                     "--dsn", "x"], connect=connect) == 0
    assert cli.main(["add", "--constant", "TALK_STALL", "--value", "0.64", "--version", "v2",
                     "--dsn", "x"], connect=connect) == 0
    capsys.readouterr()
    assert cli.main(["show", "--json", "--dsn", "x"], connect=connect) == 0
    rows = json.loads(capsys.readouterr().out)
    assert len(rows) == 1 and rows[0]["version"] == "v2"
    assert cli.main(["diff", "v1", "v2", "--dsn", "x"], connect=connect) == 0
    out = capsys.readouterr().out
    assert "TALK_STALL" in out and "changed" in out and "0.6" in out and "0.64" in out


def test_cli_freeze(monkeypatch, capsys):
    cli, connect, _cur = _cli(monkeypatch)
    assert cli.main(["add", "--constant", "TALK_STALL", "--value", "0.6", "--version", "v9",
                     "--dsn", "x"], connect=connect) == 0
    capsys.readouterr()
    assert cli.main(["freeze", "--version", "v9", "--note", "P6-05", "--dsn", "x"], connect=connect) == 0
    assert "frozen" in capsys.readouterr().out.lower()
    assert cli.main(["freeze", "--version", "v9", "--dsn", "x"], connect=connect) == 1


def test_cli_needs_a_dsn(monkeypatch):
    cli, connect, _cur = _cli(monkeypatch)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(SystemExit) as err:
        cli.main(["show"], connect=connect)
    assert err.value.code == 2


def test_cli_reports_a_bad_connection_cleanly(monkeypatch, capsys):
    cli, _connect, _cur = _cli(monkeypatch)

    def boom(dsn):
        raise RuntimeError("no route to host")

    assert cli.main(["show", "--dsn", "x"], connect=boom) == 2
    assert "cannot connect" in capsys.readouterr().err


# --------------------------------------------------------------------------- real Postgres, opt-in by DSN ---

PG_DSN = os.environ.get("MU_TUNING_LEDGER_TEST_DSN")
needs_pg = pytest.mark.skipif(not PG_DSN, reason="set MU_TUNING_LEDGER_TEST_DSN to a mu_scratch_* database")


@needs_pg
def test_migration_and_writer_on_real_postgres():
    import psycopg

    with psycopg.connect(PG_DSN, autocommit=True) as conn:
        name = conn.execute("SELECT current_database()").fetchone()[0]
        assert name.startswith("mu_scratch_"), f"refusing {name}: the ledger test builds a scratch database only"
        conn.execute("DROP TABLE IF EXISTS tuning_ledger_freezes, tuning_ledger")
        sql = open(MIGRATION).read()
        conn.execute(sql)
        conn.execute(sql)          # idempotent
        cur = conn.cursor()
        row = led.record(cur, "TALK_STALL", "0.60", "v1", report_path="docs/reference/TUNING_LEDGER.md",
                         run_label="p3-08", set_by="builder-53")
        assert row["value"] == "0.6" and row["unit"] == "share"
        with pytest.raises(led.DuplicateEntry):
            led.record(cur, "TALK_STALL", "0.64", "v1", set_by="builder-53")
        replaced = led.record(cur, "TALK_STALL", "0.64", "v1", set_by="builder-53", replace=True)
        assert replaced["id"] == row["id"] and replaced["value"] == "0.64"
        led.record(cur, "TALK_STALL", "0.6", "v2", set_by="builder-53")
        assert [r["version"] for r in led.show(cur, constant="TALK_STALL")] == ["v2"]
        assert [c["status"] for c in led.diff(cur, "v1", "v2")] == ["changed"]
        led.freeze(cur, "v2", set_by="builder-53", note="frozen")
        assert led.is_frozen(cur, "v2")
        with pytest.raises(led.FrozenVersion):
            led.record(cur, "TALK_STALL", "0.62", "v2", set_by="builder-53", replace=True)
        conn.execute("DROP TABLE IF EXISTS tuning_ledger_freezes, tuning_ledger")


# ---------------------------------------------------------------------------- clearances, populate, export ---

def test_frozen_json_snapshot_is_valid_and_canonical():
    frozen_path = os.path.join(ROOT, "data", "tuning", "frozen.json")
    payload = json.loads(open(frozen_path, encoding="utf-8").read())
    assert payload["schema"] == "mu-tuning-ledger-v1"
    assert payload["freezes"] == []
    constants = payload["constants"]
    assert payload["constant_count"] == len(constants) == 338
    seen = set()
    for row in constants:
        name = row["constant_name"]
        decl = led.declaration(name)
        assert row["value_type"] == decl.value_type
        assert row["value"] == led.canonical_value(name, row["value"])
        assert row["version"]
        assert row["report_path"]
        assert row["run_label"]
        assert row["set_by"]
        pair = (name, row["version"])
        assert pair not in seen, f"duplicate pair {pair}"
        seen.add(pair)
    by_name = {r["constant_name"]: r for r in constants}
    assert by_name["TALK_STALL"]["value"] == "0.6" and by_name["TALK_STALL"]["version"] == "v3"
    assert by_name["supersim_pass_play.short_pass_yardage"]["value"] == "4.5"
    assert by_name["retirement.active_guards.signed_ovr_min"]["value"] == "75"
    assert by_name["free_agency.facility_refusal_band"]["value"] == "F"
    assert by_name["transactions.roster_limit"]["value"] == "65"


def test_clearance_entries_verifies_report_sha256_and_flattens(tmp_path):
    report = tmp_path / "features_2026.md"
    report.write_text("# Feature report\n", encoding="utf-8")
    digest = hashlib.sha256(report.read_bytes()).hexdigest()
    cdir = tmp_path / "clearances"
    cdir.mkdir()
    doc = {
        "schema": "personality-feature-clearance-v1",
        "feature": "development_opportunity",
        "version": "protorunc-1",
        "shadow_from": {"season": 2026, "tick": 1},
        "shadow_to": {"season": 2027, "tick": 1},
        "report_path": str(report),
        "report_sha256": digest,
        "source_db": "madden_tune_protorunc",
        "source_label": "CAREER-TUNE-PROTORUNC",
        "source_league_id": 1287775425,
        "config": {
            "close_score_window": 5.0,
            "max_depth_score_shift": 2.0,
            "max_scheme_score_shift": 2.0,
            "weights": {"youth_developer": 0.5, "team_vision": 0.3, "scheme_tendency": 0.2},
        },
    }
    (cdir / "development_opportunity.json").write_text(json.dumps(doc), encoding="utf-8")
    entries = led.clearance_entries(cdir)
    assert len(entries) == 6
    assert {e["constant_name"]: e["value"] for e in entries}["development_opportunity.close_score_window"] == "5"

    doc["report_sha256"] = "0" * 64
    (cdir / "development_opportunity.json").write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(led.LedgerError, match="report_sha256"):
        led.clearance_entries(cdir)


def test_cli_populate_and_export_roundtrip_from_frozen_json(monkeypatch, capsys, tmp_path):
    cli, connect, cur = _cli(monkeypatch)
    frozen_path = os.path.join(ROOT, "data", "tuning", "frozen.json")
    assert cli.main(["populate", "--from-json", frozen_path, "--dsn", "x"], connect=connect) == 0
    assert "populated 338 constant rows" in capsys.readouterr().out

    out_json = tmp_path / "exported.json"
    assert cli.main(["export", "--dsn", "x", "--out", str(out_json)], connect=connect) == 0
    assert "exported 338 constants" in capsys.readouterr().out
    assert json.loads(out_json.read_text(encoding="utf-8")) == json.loads(open(frozen_path, encoding="utf-8").read())
    assert len(led.show(cur)) == 338


def test_cli_populate_refuses_non_scratch_database(monkeypatch, capsys):
    cli, connect, _cur = _cli(monkeypatch, name="madden_mu2026")
    frozen_path = os.path.join(ROOT, "data", "tuning", "frozen.json")
    assert cli.main(["populate", "--from-json", frozen_path, "--dsn", "x"], connect=connect) == 2
    assert "mu_scratch_" in capsys.readouterr().err
