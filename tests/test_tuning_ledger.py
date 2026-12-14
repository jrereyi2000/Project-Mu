"""The tuning ledger (CLOSE_OUT_CHECKLIST P6-03's machinery; P6-05 freezes against it).

Offline: the migration is built in an in-memory SQLite database behind the shared psycopg-like FakeCursor, and
the CLI runs over the same cursor through an injected connect function, so record/show/diff/freeze are exercised
without a server. The integration test applies the migration twice on a throwaway `mu_scratch_*` PostgreSQL
database selected by `MU_TUNING_LEDGER_TEST_DSN` (skipped without it).

The contract the tests pin: one row per (constant, version), a value validated against its declared type, the
report path and run label accepted explicitly, a frozen version immutable, and `diff` reporting what a freeze
declaration will cite.
"""
import copy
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
    constants = payload["constants"]
    assert payload["constant_count"] == len(constants) == 2530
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
    # P6-05 (M-4771, M-4772 F1): the declaration is committed with the constants and is what a rebuild restores.
    # M-4787 F1: JR's 2026-12-13 follow-up froze genscale-1 too (M-4786), so the snapshot carried 14 declarations.
    # M-4911/M-4912 (2026-12-14): the post-freeze version fatrot-1 adds 2 constants (the accepted P7 fatigue
    # fields), for 2,530 constants and 15 declarations.
    frozen = payload["freezes"]
    assert len(frozen) == 15
    assert {row["version"] for row in frozen} == {
        "protorunc-1", "p4-final", "p5-12", "p3-04a", "m-3766", "m-4718", "p4-05", "p7-01", "signed_ovr_75",
        "v3", "v1", "p8-10", "p1-10", "genscale-1", "fatrot-1",
    }
    for row in frozen:
        assert row["frozen_by"] == "JR"
        if row["version"] == "fatrot-1":
            assert row["run_label"] == "fatigue-rotation-1"
            assert row["report_path"] == "docs/reference/FATIGUE_ROTATION_PROBE.md"
        else:
            assert row["run_label"] == "P6-05"
            # genscale-1's declaration cites the follow-up declaration document; the 13 P6-05 declarations cite Run B.
            expected_report = ("docs/reference/P6_05_FREEZE_DECLARATION.md" if row["version"] == "genscale-1"
                               else "data/tuning/seasons/RPLY/decisions_2028.md")
            assert row["report_path"] == expected_report
        assert row["note"]
    # M-4911: JR accepted P7 (HBSubstitutionFatigueThreshold 0.4, MultiplierRb 2.3) for fatrot-1.
    fatrot = {r["constant_name"]: r for r in constants if r["version"] == "fatrot-1"}
    assert set(fatrot) == {"supersim_fatigue.HBSubstitutionFatigueThreshold", "supersim_fatigue.MultiplierRb"}
    assert fatrot["supersim_fatigue.HBSubstitutionFatigueThreshold"]["value"] == "0.4"
    assert fatrot["supersim_fatigue.MultiplierRb"]["value"] == "2.3"
    for row in fatrot.values():
        assert row["unit"] is None and row["scope"] == "supersim" and row["season"] == 2026
        assert row["report_path"] == "docs/reference/FATIGUE_ROTATION_PROBE.md"
        assert row["run_label"] == "fatigue-rotation-1"
        assert "M-4911" in row["note"]
    # M-4772 F3: the offseason generation constants are declared under genscale-1, and M-4786 froze that version.
    for name in ("OFFSEASON_TUNE_RANGE[0]", "OFFSEASON_TUNE_RANGE[1]", "OFFSEASON_TUNE_MAX_NEW",
                 "OFFSEASON_TUNE_MAX_OPEN", "OFFSEASON_PASSES", "OFFSEASON_TUNE_THETA_SCALE",
                 "draft_room.MAX_DRAFT_DAY_PROPOSALS", "draft_room.TUNE_MAX_DRAFT_DAY_PROPOSALS"):
        assert by_name[name]["version"] == "genscale-1", name
    assert "genscale-1" in {row["version"] for row in frozen}


def test_clearance_entries_verifies_report_sha256_and_flattens(tmp_path):
    led.declare("synthetic_feature.close_score_window", "float")
    led.declare("synthetic_feature.max_depth_score_shift", "float")
    led.declare("synthetic_feature.max_scheme_score_shift", "float")
    led.declare("synthetic_feature.weights.youth_developer", "float")
    led.declare("synthetic_feature.weights.team_vision", "float")
    led.declare("synthetic_feature.weights.scheme_tendency", "float")
    report = tmp_path / "features_2026.md"
    report.write_text("# Feature report\n", encoding="utf-8")
    digest = hashlib.sha256(report.read_bytes()).hexdigest()
    cdir = tmp_path / "clearances"
    cdir.mkdir()
    doc = {
        "schema": "personality-feature-clearance-v1",
        "feature": "synthetic_feature",
        "version": "synthetic-1",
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
    (cdir / "synthetic_feature.json").write_text(json.dumps(doc), encoding="utf-8")
    entries = led.clearance_entries(cdir)
    assert len(entries) == 6
    assert {e["constant_name"]: e["value"] for e in entries}["synthetic_feature.close_score_window"] == "5"
    assert "config_sha256=" in entries[0]["note"]

    doc["report_sha256"] = "0" * 64
    (cdir / "synthetic_feature.json").write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(led.LedgerError, match="report_sha256"):
        led.clearance_entries(cdir)


def test_cli_populate_and_export_roundtrip_from_frozen_json(monkeypatch, capsys, tmp_path):
    cli, connect, cur = _cli(monkeypatch)
    frozen_path = os.path.join(ROOT, "data", "tuning", "frozen.json")
    assert cli.main(["populate", "--from-json", frozen_path, "--dsn", "x"], connect=connect) == 0
    out = capsys.readouterr().out
    assert "populated 2530 constant rows" in out
    assert "restored 15 freeze declarations" in out

    out_json = tmp_path / "exported.json"
    assert cli.main(["export", "--dsn", "x", "--out", str(out_json)], connect=connect) == 0
    assert "exported 2530 constants" in capsys.readouterr().out
    assert json.loads(out_json.read_text(encoding="utf-8")) == json.loads(open(frozen_path, encoding="utf-8").read())
    assert len(led.show(cur)) == 2528 and len(led.all_rows(cur)) == 2530
    assert {row["version"] for row in led.list_freezes(cur)} == {
        row["version"] for row in json.loads(open(frozen_path, encoding="utf-8").read())["freezes"]
    }


def test_fatrot_1_round_trips_through_add_freeze_and_export(monkeypatch, capsys, tmp_path):
    """M-4911/M-4912 (FATIGUE_ROTATION_PROBE_PLAN U6): fatrot-1 is a post-freeze version beside the frozen 14.

    Rebuild the pre-fatrot-1 ledger from the committed snapshot (2,528 constants, 14 declarations), record the
    two accepted fatigue rows with their report path and run label, freeze the version by JR, and export: the
    rebuilt file equals the committed `frozen.json` (2,530 constants, 15 declarations) byte for byte."""
    cli, connect, cur = _cli(monkeypatch)
    frozen_path = os.path.join(ROOT, "data", "tuning", "frozen.json")
    committed = json.loads(open(frozen_path, encoding="utf-8").read())
    fatrot_rows = [r for r in committed["constants"] if r["version"] == "fatrot-1"]
    fatrot_freeze = next(f for f in committed["freezes"] if f["version"] == "fatrot-1")
    assert len(fatrot_rows) == 2 and fatrot_freeze["frozen_by"] == "JR"

    prior = copy.deepcopy(committed)
    prior["constants"] = [r for r in prior["constants"] if r["version"] != "fatrot-1"]
    prior["freezes"] = [f for f in prior["freezes"] if f["version"] != "fatrot-1"]
    prior["constant_count"] = len(prior["constants"])
    prior_path = tmp_path / "frozen_before_fatrot_1.json"
    prior_path.write_text(json.dumps(prior), encoding="utf-8")
    assert prior["constant_count"] == 2528 and len(prior["freezes"]) == 14

    assert cli.main(["populate", "--from-json", str(prior_path), "--dsn", "x"], connect=connect) == 0
    out = capsys.readouterr().out
    assert "populated 2528 constant rows" in out
    assert "restored 14 freeze declarations" in out

    for row in fatrot_rows:
        assert cli.main([
            "add", "--constant", row["constant_name"], "--value", row["value"], "--version", "fatrot-1",
            "--season", str(row["season"]), "--scope", row["scope"], "--report", row["report_path"],
            "--run", row["run_label"], "--note", row["note"], "--set-by", row["set_by"], "--dsn", "x",
        ], connect=connect) == 0
        capsys.readouterr()
    assert cli.main([
        "freeze", "--version", "fatrot-1", "--report", fatrot_freeze["report_path"],
        "--run", fatrot_freeze["run_label"], "--note", fatrot_freeze["note"],
        "--set-by", fatrot_freeze["frozen_by"], "--dsn", "x",
    ], connect=connect) == 0
    capsys.readouterr()

    # The frozen version is immutable the moment it is declared.
    assert cli.main(["add", "--constant", "supersim_fatigue.MultiplierRb", "--value", "2.1", "--version",
                     "fatrot-1", "--replace", "--dsn", "x"], connect=connect) == 1
    assert "fatrot-1 is frozen" in capsys.readouterr().err

    out_json = tmp_path / "frozen_fatrot_1.json"
    assert cli.main(["export", "--dsn", "x", "--out", str(out_json)], connect=connect) == 0
    assert "exported 2530 constants" in capsys.readouterr().out
    assert json.loads(out_json.read_text(encoding="utf-8")) == committed
    assert out_json.read_bytes() == open(frozen_path, "rb").read()
    assert len(led.show(cur)) == 2528 and len(led.all_rows(cur)) == 2530
    fatrot_out = {r["constant_name"]: r for r in json.loads(out_json.read_text())["constants"]
                  if r["version"] == "fatrot-1"}
    assert fatrot_out["supersim_fatigue.HBSubstitutionFatigueThreshold"]["value"] == "0.4"
    assert fatrot_out["supersim_fatigue.MultiplierRb"]["value"] == "2.3"
    assert fatrot_out["supersim_fatigue.MultiplierRb"]["report_path"] == "docs/reference/FATIGUE_ROTATION_PROBE.md"
    assert len(led.list_freezes(cur)) == 15


def test_populate_restores_the_freeze_and_refuses_to_change_it(monkeypatch, capsys):
    """M-4772 F1/F2: after `populate` a frozen version is immutable, and its legacy constant cannot be replaced."""
    cli, connect, cur = _cli(monkeypatch)
    frozen_path = os.path.join(ROOT, "data", "tuning", "frozen.json")
    assert cli.main(["populate", "--from-json", frozen_path, "--dsn", "x"], connect=connect) == 0
    capsys.readouterr()
    assert led.is_frozen(cur, "v3") and led.is_frozen(cur, "p4-final")
    assert cli.main(["add", "--constant", "TALK_STALL", "--value", "0.5", "--version", "v3", "--replace",
                     "--dsn", "x"], connect=connect) == 1
    assert "v3 is frozen" in capsys.readouterr().err
    assert led.show(cur, constant="TALK_STALL", version="v3")[0]["value"] == "0.6"


def test_populate_restates_a_frozen_version_only_when_it_is_identical(monkeypatch, capsys, tmp_path):
    """A rebuild may re-state a frozen version, never edit it: a changed value under a frozen version is refused."""
    cli, connect, cur = _cli(monkeypatch)
    frozen_path = os.path.join(ROOT, "data", "tuning", "frozen.json")
    payload = json.loads(open(frozen_path, encoding="utf-8").read())
    assert cli.main(["populate", "--from-json", frozen_path, "--dsn", "x"], connect=connect) == 0
    capsys.readouterr()

    # Identical snapshot: a rebuild with --replace re-states the frozen rows and the declaration.
    assert cli.main(["populate", "--from-json", frozen_path, "--dsn", "x", "--replace"], connect=connect) == 0
    out = capsys.readouterr().out
    assert "populated 2530 constant rows" in out and "restored 15 freeze declarations" in out
    assert len(led.list_freezes(cur)) == 15

    # A snapshot that would change a frozen constant is refused, and the stored row keeps its value.
    tampered = copy.deepcopy(payload)
    for row in tampered["constants"]:
        if row["constant_name"] == "TALK_STALL":
            row["value"] = "0.5"
    tampered_path = tmp_path / "frozen_tampered.json"
    tampered_path.write_text(json.dumps(tampered), encoding="utf-8")
    assert cli.main(["populate", "--from-json", str(tampered_path), "--dsn", "x", "--replace"],
                    connect=connect) == 1
    assert "v3 is frozen" in capsys.readouterr().err
    assert led.show(cur, constant="TALK_STALL", version="v3")[0]["value"] == "0.6"


def test_populate_twice_refuses_the_duplicate_and_changes_nothing(monkeypatch, capsys, tmp_path):
    """M-4787 F1: with every version frozen a second populate without --replace re-states them and exits 0,
    changing nothing; the duplicate refusal is kept on a snapshot that leaves a version unfrozen."""
    cli, connect, cur = _cli(monkeypatch)
    frozen_path = os.path.join(ROOT, "data", "tuning", "frozen.json")
    assert cli.main(["populate", "--from-json", frozen_path, "--dsn", "x"], connect=connect) == 0
    capsys.readouterr()
    before = {(row["constant_name"], row["version"]): row["value"] for row in led.show(cur)}
    # Every version is frozen now, so nothing is a new row: the rebuild re-states the identical ledger.
    assert cli.main(["populate", "--from-json", frozen_path, "--dsn", "x"], connect=connect) == 0
    assert "populated 2530 constant rows" in capsys.readouterr().out
    after = {(row["constant_name"], row["version"]): row["value"] for row in led.show(cur)}
    assert after == before and len(led.list_freezes(cur)) == 15

    # The refusal is still enforced where it can be reached: a version the snapshot leaves unfrozen, on a fresh
    # ledger (a populate never un-freezes what is already declared).
    cli, connect, cur = _cli(monkeypatch)
    payload = json.loads(open(frozen_path, encoding="utf-8").read())
    payload["freezes"] = [row for row in payload["freezes"] if row["version"] != "genscale-1"]
    unfrozen = tmp_path / "frozen_genscale_unfrozen.json"
    unfrozen.write_text(json.dumps(payload), encoding="utf-8")
    assert cli.main(["populate", "--from-json", str(unfrozen), "--dsn", "x"], connect=connect) == 0
    capsys.readouterr()
    assert not led.is_frozen(cur, "genscale-1") and len(led.list_freezes(cur)) == 14
    before = {(row["constant_name"], row["version"]): row["value"] for row in led.show(cur)}
    assert cli.main(["populate", "--from-json", str(unfrozen), "--dsn", "x"], connect=connect) == 1
    err = capsys.readouterr().err
    assert "is already recorded" in err and "pass --replace" in err
    assert {(row["constant_name"], row["version"]): row["value"] for row in led.show(cur)} == before
    assert len(led.list_freezes(cur)) == 14


def test_populate_refuses_to_rewrite_a_freeze_declaration(monkeypatch, capsys, tmp_path):
    """M-4787 F2: a rebuild is not a freeze. A snapshot whose declarations name another declarer is refused, with
    and without --replace, and every stored version still says JR."""
    cli, connect, cur = _cli(monkeypatch)
    frozen_path = os.path.join(ROOT, "data", "tuning", "frozen.json")
    assert cli.main(["populate", "--from-json", frozen_path, "--dsn", "x"], connect=connect) == 0
    capsys.readouterr()
    payload = json.loads(open(frozen_path, encoding="utf-8").read())
    for row in payload["freezes"]:
        row["frozen_by"] = "someone-else"
    hostile = tmp_path / "frozen_someone_else.json"
    hostile.write_text(json.dumps(payload), encoding="utf-8")
    for extra in ([], ["--replace"]):
        assert cli.main(["populate", "--from-json", str(hostile), "--dsn", "x", *extra],
                        connect=connect) == 1
        err = capsys.readouterr().err
        assert "already frozen by JR" in err and "freeze --replace" in err
        assert {row["frozen_by"] for row in led.list_freezes(cur)} == {"JR"}
        assert len(led.list_freezes(cur)) == 15


def test_populate_refuses_a_freeze_for_a_version_with_no_rows(monkeypatch, capsys, tmp_path):
    """A snapshot declaring a freeze for a version it carries no constants for is refused, never half-restored."""
    cli, connect, _cur = _cli(monkeypatch)
    frozen_path = os.path.join(ROOT, "data", "tuning", "frozen.json")
    payload = json.loads(open(frozen_path, encoding="utf-8").read())
    payload["freezes"].append({"version": "ghost-1", "frozen_by": "JR",
                               "report_path": "docs/reference/P6_05_FREEZE_DECLARATION.md",
                               "run_label": "P6-05", "note": "no rows behind it"})
    ghost = tmp_path / "frozen_ghost.json"
    ghost.write_text(json.dumps(payload), encoding="utf-8")
    assert cli.main(["populate", "--from-json", str(ghost), "--dsn", "x"], connect=connect) == 1
    assert "no row of the tuning ledger carries version ghost-1" in capsys.readouterr().err


def test_cli_populate_refuses_non_scratch_database(monkeypatch, capsys):
    cli, connect, _cur = _cli(monkeypatch, name="madden_mu2026")
    frozen_path = os.path.join(ROOT, "data", "tuning", "frozen.json")
    assert cli.main(
        ["populate", "--from-json", frozen_path, "--dsn", "host=localhost dbname=madden_mu2026 password=supersecret"],
        connect=connect,
    ) == 2
    err = capsys.readouterr().err
    assert "mu_scratch_" in err
    assert "supersecret" not in err
    assert "password=***" in err

    assert cli.main(
        ["populate", "--from-json", frozen_path, "--dsn", "postgresql://postgres:supersecret@localhost/madden_mu2026"],
        connect=connect,
    ) == 2
    err = capsys.readouterr().err
    assert "supersecret" not in err
    assert "postgres:***@localhost" in err


def test_frozen_json_matches_live_code_constants():
    import dataclasses
    from engines import draft_room, free_agency_engine, gm_trade_engine, progression, retirement_policy, transactions_engine
    from engines.gm_direction import SLOTS as gm_direction_slots
    from engines.inbox import voice as inbox_voice
    from engines.tuning import supersim_loop
    from newsroom import press_agents
    from personality import features as pf
    from pipeline import league_office

    frozen_path = os.path.join(ROOT, "data", "tuning", "frozen.json")
    payload = json.loads(open(frozen_path, encoding="utf-8").read())
    frozen = {row["constant_name"]: row["value"] for row in payload["constants"]}
    assert set(led.DECLARED) == set(frozen) == {r["constant_name"] for r in payload["constants"]}

    live_map = {
        "TALK_STALL": gm_trade_engine.TALK_STALL,
        "IN_SEASON_TARGET": gm_trade_engine.IN_SEASON_TARGET,
        "IN_SEASON_TUNE_TARGET": gm_trade_engine.IN_SEASON_TUNE_TARGET,
        "MAX_NEW_PER_WEEK": gm_trade_engine.MAX_NEW_PER_WEEK,
        "MAX_OPEN": gm_trade_engine.MAX_OPEN,
        "IN_SEASON_MAX_OPEN": gm_trade_engine.IN_SEASON_MAX_OPEN,
        "MAX_BLOCKBUSTERS": gm_trade_engine.MAX_BLOCKBUSTERS,
        "OFFSEASON_TUNE_RANGE[0]": gm_trade_engine.OFFSEASON_TUNE_RANGE[0],
        "OFFSEASON_TUNE_RANGE[1]": gm_trade_engine.OFFSEASON_TUNE_RANGE[1],
        "OFFSEASON_TUNE_MAX_NEW": gm_trade_engine.OFFSEASON_TUNE_MAX_NEW,
        "OFFSEASON_TUNE_MAX_OPEN": gm_trade_engine.OFFSEASON_TUNE_MAX_OPEN,
        "OFFSEASON_PASSES": gm_trade_engine.OFFSEASON_PASSES,
        "OFFSEASON_TUNE_THETA_SCALE": gm_trade_engine.OFFSEASON_TUNE_THETA_SCALE,
        "draft_room.MAX_DRAFT_DAY_PROPOSALS": draft_room.MAX_DRAFT_DAY_PROPOSALS,
        "draft_room.TUNE_MAX_DRAFT_DAY_PROPOSALS": draft_room.TUNE_MAX_DRAFT_DAY_PROPOSALS,
        "supersim_loop.NOISE_FLOOR": supersim_loop.NOISE_FLOOR,
        "supersim_loop.GAIN": supersim_loop.GAIN,
        "retirement.policy_version": retirement_policy.CALIBRATED_POLICY_VERSION,
        "retirement.active_policy_version": retirement_policy.CALIBRATED_ACTIVE_POLICY_VERSION,
        "retirement.active_guards.signed_ovr_min": league_office.RETIRE_ACTIVE_SIGNED_OVR_MIN,
        "retirement.active_guards.signed_max_age": league_office.RETIRE_ACTIVE_SIGNED_MAX_AGE,
        "free_agency.family_travel_weight": free_agency_engine.FAMILY_TRAVEL_W,
        "free_agency.ego_facility_penalty": free_agency_engine.EGO_PENALTY,
        "free_agency.high_ego_threshold": free_agency_engine.HIGH_EGO,
        "free_agency.facility_refusal_band": free_agency_engine.REFUSAL_BAND,
        "free_agency.org_contention_weight": free_agency_engine.ORG_CONTENTION_W,
        "free_agency.org_facility_weight": free_agency_engine.ORG_FACILITY_W,
        "free_agency.vet_age": free_agency_engine.VET_AGE,
        "free_agency.ego_room_worst": free_agency_engine.EGO_ROOM_WORST,
        "transactions.roster_limit": transactions_engine.ROSTER_LIMIT,
        "transactions.offseason_roster_limit": transactions_engine.OFFSEASON_ROSTER_LIMIT,
        "inbox.INBOX_LLM_BUDGET_S": inbox_voice.INBOX_LLM_BUDGET_S,
        "press.BASE_PATIENCE": press_agents.BASE_PATIENCE,
    }
    for idx, val in enumerate(progression.AGE_BAND_OFFSET):
        live_map[f"progression.AGE_BAND_OFFSET[{idx}]"] = val
    for grp, floor in gm_direction_slots.items():
        live_map[f"retirement.active_guards.position_floor[{grp}]"] = floor

    for name, raw_val in live_map.items():
        assert led.canonical_value(name, raw_val) == frozen[name], name

    # Recipe constants (all 2,184 ebx-set ops) against committed recipe.json
    recipe = json.loads(open(os.path.join(ROOT, "data", "mod_builds", "mu_supersim_p4_final", "recipe.json"), encoding="utf-8").read())
    by_key = {(op["asset"].rsplit("/", 1)[-1], op["path"]): op["value"]
              for op in recipe["ops"] if op.get("op") == "ebx-set"}
    assert len(by_key) == 2184
    for (asset, field), val in by_key.items():
        name = f"{asset}.{field}"
        assert led.canonical_value(name, val) == frozen[name], name
    for name, expected, _note in led._P4_SUPERSIM_CONSTANTS:
        asset, field = name.split(".", 1)
        assert led.canonical_value(name, expected) == frozen[name]

    # All 189 retirement.{policy,active_policy}.* rows from live retirement_policy
    ret_count = 0
    for branch, pol in (
        ("policy", retirement_policy.calibrated_policy()),
        ("active_policy", retirement_policy.calibrated_active_policy()),
    ):
        d = dataclasses.asdict(pol)
        d.pop("version", None)
        for name, val in led._flatten_config(d, f"retirement.{branch}"):
            assert led.canonical_value(name, val) == frozen[name], name
            ret_count += 1
    assert ret_count == 189

    # All 291 PROTORUNC clearance rows against personality.features.DEFAULT_CONFIGS
    clearance_count = 0
    for feat in sorted(led._PROTORUNC_CLEARANCE_MANIFEST):
        cfg = pf.DEFAULT_CONFIGS[feat]
        for name, val in led._flatten_config(cfg, feat):
            assert led.canonical_value(name, val) == frozen[name], name
            clearance_count += 1
    assert clearance_count == 291


def test_canonical_entries_reads_live_engine_constants(monkeypatch):
    from engines import free_agency_engine, gm_trade_engine, progression
    from pipeline import league_office

    monkeypatch.setattr(gm_trade_engine, "MAX_OPEN", 10)
    monkeypatch.setattr(league_office, "RETIRE_ACTIVE_SIGNED_OVR_MIN", 78)
    monkeypatch.setattr(league_office, "RETIRE_ACTIVE_SIGNED_MAX_AGE", 36)
    monkeypatch.setattr(free_agency_engine, "VET_AGE", 31)
    monkeypatch.setattr(free_agency_engine, "EGO_ROOM_WORST", "D")
    monkeypatch.setattr(progression, "AGE_BAND_OFFSET", (-0.80, -0.76, -0.65, -0.28, -0.19, -0.19))
    by_name = {e["constant_name"]: e["value"] for e in led.canonical_entries()}
    assert by_name["MAX_OPEN"] == "10"
    assert by_name["retirement.active_guards.signed_ovr_min"] == "78"
    assert by_name["retirement.active_guards.signed_max_age"] == "36"
    assert by_name["free_agency.vet_age"] == "31"
    assert by_name["free_agency.ego_room_worst"] == "D"
    assert by_name["progression.AGE_BAND_OFFSET[0]"] == "-0.8"


def _copy_protorunc_tree(tmp_path):
    import shutil

    src_root = os.path.join(ROOT, "data", "tuning", "seasons", "PROTORUNC")
    dst_root = tmp_path / "data" / "tuning" / "seasons" / "PROTORUNC"
    shutil.copytree(os.path.join(src_root, "clearances"), dst_root / "clearances")
    report = dst_root / "features_2026.md"
    shutil.copy2(os.path.join(src_root, "features_2026.md"), report)
    return dst_root / "clearances", report


def test_clearance_entries_fails_closed_on_tampering_and_missing_files(tmp_path):
    cdir, report = _copy_protorunc_tree(tmp_path)
    # Rewrite clearance report_path to point inside tmp_path so fallback isn't masking missing report tests
    for p in sorted(cdir.glob("*.json")):
        d = json.loads(p.read_text(encoding="utf-8"))
        d["report_path"] = str(report)
        p.write_text(json.dumps(d), encoding="utf-8")

    # 1. Config value edited (trust.cap = 99) -> LedgerError
    rel_path = cdir / "relationships.json"
    rel_doc = json.loads(rel_path.read_text(encoding="utf-8"))
    orig_rel = json.dumps(rel_doc)
    rel_doc["config"]["trust"]["cap"] = 99.0
    rel_path.write_text(json.dumps(rel_doc), encoding="utf-8")
    with pytest.raises(led.LedgerError, match="config_sha256"):
        led.clearance_entries(cdir)
    rel_path.write_text(orig_rel, encoding="utf-8")

    # 2. Dropped key in config -> LedgerError
    rel_doc = json.loads(rel_path.read_text(encoding="utf-8"))
    del rel_doc["config"]["trust"]["cap"]
    rel_path.write_text(json.dumps(rel_doc), encoding="utf-8")
    with pytest.raises(led.LedgerError, match="expected 47 entries"):
        led.clearance_entries(cdir)
    rel_path.write_text(orig_rel, encoding="utf-8")

    # 3. Missing report_sha256 -> LedgerError
    rel_doc = json.loads(rel_path.read_text(encoding="utf-8"))
    del rel_doc["report_sha256"]
    rel_path.write_text(json.dumps(rel_doc), encoding="utf-8")
    with pytest.raises(led.LedgerError, match="missing report_sha256"):
        led.clearance_entries(cdir)
    rel_path.write_text(orig_rel, encoding="utf-8")

    # 4. _PROTORUNC_SHA256 mismatch (modified report + matching report_sha256 on protorunc-1) -> LedgerError
    report_bytes = report.read_bytes()
    tampered_report = report_bytes + b"\n# tampered\n"
    report.write_bytes(tampered_report)
    tampered_sha = hashlib.sha256(tampered_report).hexdigest()
    orig_docs = {}
    for p in sorted(cdir.glob("*.json")):
        orig_docs[p] = p.read_text(encoding="utf-8")
        d = json.loads(orig_docs[p])
        d["report_sha256"] = tampered_sha
        p.write_text(json.dumps(d), encoding="utf-8")
    with pytest.raises(led.LedgerError, match="expected"):
        led.clearance_entries(cdir)
    for p, txt in orig_docs.items():
        p.write_text(txt, encoding="utf-8")
    report.write_bytes(report_bytes)

    # 5. Report file missing everywhere (with real or bogus report_sha256) -> LedgerError
    report.unlink()
    for p in sorted(cdir.glob("*.json")):
        d = json.loads(p.read_text(encoding="utf-8"))
        d["report_path"] = str(tmp_path / "nonexistent" / "features_2026.md")
        p.write_text(json.dumps(d), encoding="utf-8")
    with pytest.raises(led.LedgerError, match="report file not found"):
        led.clearance_entries(cdir)

    rel_doc = json.loads(rel_path.read_text(encoding="utf-8"))
    rel_doc["report_sha256"] = "f" * 64
    rel_path.write_text(json.dumps(rel_doc), encoding="utf-8")
    with pytest.raises(led.LedgerError, match="report file not found"):
        led.clearance_entries(cdir)


def test_canonical_entries_refuses_missing_clearance_file(tmp_path):
    cdir, _report = _copy_protorunc_tree(tmp_path)
    (cdir / "trade_requests.json").unlink()
    with pytest.raises(led.LedgerError, match="missing PROTORUNC clearances: trade_requests"):
        led.canonical_entries(clearances_dir=cdir)


def test_p4_recipe_verification_fails_closed_and_supports_flags(monkeypatch, capsys, tmp_path):
    cli, connect, _cur = _cli(monkeypatch)
    missing_recipe = tmp_path / "missing_recipe.json"
    with pytest.raises(led.LedgerError, match="recipe not found"):
        led.canonical_entries(recipe_path=missing_recipe)

    bad_recipe = tmp_path / "bad_recipe.json"
    recipe_src = json.loads(
        open(os.path.join(ROOT, "data", "mod_builds", "mu_supersim_p4_final", "recipe.json"), encoding="utf-8").read()
    )
    for op in recipe_src["ops"]:
        if op.get("op") == "ebx-set" and op["asset"].endswith("supersim_pass_play") and op["path"] == "short_pass_yardage":
            op["value"] = 9.0
    bad_recipe.write_text(json.dumps(recipe_src), encoding="utf-8")
    with pytest.raises(led.LedgerError, match="short_pass_yardage"):
        led.canonical_entries(recipe_path=bad_recipe)

    out_missing = tmp_path / "missing_out.json"
    assert cli.main(
        ["export", "--canonical", "--no-recipe-check", "--recipe", str(missing_recipe), "--out", str(out_missing)],
        connect=connect,
    ) == 2
    assert "recipe not found" in capsys.readouterr().err
    assert not out_missing.exists()

    out_skip = tmp_path / "skip_recipe.json"
    assert cli.main(
        ["export", "--canonical", "--no-recipe-check", "--recipe", str(bad_recipe), "--out", str(out_skip)],
        connect=connect,
    ) == 0
    capsys.readouterr()
    exported_skip = json.loads(out_skip.read_text(encoding="utf-8"))
    assert exported_skip["sources"]["p4_supersim"]["recipe_verified"] is False
    assert exported_skip["sources"]["p4_supersim"]["recipe_sha256"] is None
    by_name_skip = {r["constant_name"]: r["value"] for r in exported_skip["constants"]}
    assert by_name_skip["supersim_pass_play.short_pass_yardage"] == "9"

    out_ok = tmp_path / "with_recipe.json"
    valid_recipe = os.path.join(ROOT, "data", "mod_builds", "mu_supersim_p4_final", "recipe.json")
    assert cli.main(["export", "--canonical", "--recipe", valid_recipe, "--out", str(out_ok)], connect=connect) == 0
    exported_ok = json.loads(out_ok.read_text(encoding="utf-8"))
    assert exported_ok["sources"]["p4_supersim"]["recipe_verified"] is True
    assert exported_ok["sources"]["p4_supersim"]["recipe_sha256"] == led._P4_RECIPE_SHA256


def test_repo_rel_normalizes_foreign_prefix_in_export(tmp_path):
    assert led._repo_rel("/some/other/worktree/data/tuning/seasons/PROTORUNC/features_2026.md") == (
        "data/tuning/seasons/PROTORUNC/features_2026.md"
    )
    cdir, _report = _copy_protorunc_tree(tmp_path)
    p = cdir / "coach_loop.json"
    doc = json.loads(p.read_text(encoding="utf-8"))
    doc["report_path"] = "/foreign/host/checkout/data/tuning/seasons/PROTORUNC/features_2026.md"
    p.write_text(json.dumps(doc), encoding="utf-8")
    entries = led.clearance_entries(cdir, require_all_protorunc=True)
    coach_entries = [e for e in entries if e["scope"] == "coach_loop"]
    assert coach_entries[0]["report_path"] == "data/tuning/seasons/PROTORUNC/features_2026.md"


@needs_pg
def test_pg_populate_and_export_roundtrip_byte_identical_to_frozen_json(monkeypatch, capsys, tmp_path):
    import psycopg
    from tools import tuning_ledger as cli

    monkeypatch.setenv("MU_SET_BY", "builder-162")
    frozen_path = os.path.join(ROOT, "data", "tuning", "frozen.json")
    out_json = tmp_path / "pg_exported.json"
    with psycopg.connect(PG_DSN, autocommit=True) as conn:
        name = conn.execute("SELECT current_database()").fetchone()[0]
        assert name.startswith("mu_scratch_")
        conn.execute("DROP TABLE IF EXISTS tuning_ledger_freezes, tuning_ledger")
        conn.execute(open(MIGRATION).read())

    assert cli.main(["populate", "--from-json", frozen_path, "--dsn", PG_DSN], connect=None) == 0
    out = capsys.readouterr().out
    assert "populated 2530 constant rows" in out
    assert "restored 15 freeze declarations" in out
    assert cli.main(["export", "--dsn", PG_DSN, "--out", str(out_json)], connect=None) == 0
    assert "exported 2530 constants" in capsys.readouterr().out
    assert out_json.read_bytes() == open(frozen_path, "rb").read()

    # M-4772 F2: the restored declaration is enforced — a frozen version refuses a replace right after populate.
    assert cli.main(["add", "--constant", "TALK_STALL", "--value", "0.5", "--version", "v3", "--replace",
                     "--dsn", PG_DSN], connect=None) == 1
    assert "v3 is frozen" in capsys.readouterr().err
    assert cli.main(["show", "--constant", "TALK_STALL", "--dsn", PG_DSN, "--json"], connect=None) == 0
    assert json.loads(capsys.readouterr().out)[0]["value"] == "0.6"

    with psycopg.connect(PG_DSN, autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM tuning_ledger_freezes").fetchone()[0] == 15
        conn.execute("DROP TABLE IF EXISTS tuning_ledger_freezes, tuning_ledger")


@needs_pg
def test_pg_a_snapshot_freezing_a_version_with_no_rows_leaves_no_half_written_ledger(monkeypatch, capsys, tmp_path):
    """A failed populate rolls back whole (the CLI commits only on success), so a bad declaration writes nothing."""
    import psycopg
    from tools import tuning_ledger as cli

    monkeypatch.setenv("MU_SET_BY", "builder-221")
    frozen_path = os.path.join(ROOT, "data", "tuning", "frozen.json")
    payload = json.loads(open(frozen_path, encoding="utf-8").read())
    payload["freezes"].append({"version": "ghost-1", "frozen_by": "JR",
                               "report_path": "docs/reference/P6_05_FREEZE_DECLARATION.md",
                               "run_label": "P6-05", "note": "no rows behind it"})
    ghost = tmp_path / "pg_frozen_ghost.json"
    ghost.write_text(json.dumps(payload), encoding="utf-8")

    with psycopg.connect(PG_DSN, autocommit=True) as conn:
        name = conn.execute("SELECT current_database()").fetchone()[0]
        assert name.startswith("mu_scratch_")
        conn.execute("DROP TABLE IF EXISTS tuning_ledger_freezes, tuning_ledger")
        conn.execute(open(MIGRATION).read())

    assert cli.main(["populate", "--from-json", str(ghost), "--dsn", PG_DSN], connect=None) == 1
    assert "no row of the tuning ledger carries version ghost-1" in capsys.readouterr().err
    with psycopg.connect(PG_DSN, autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM tuning_ledger").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM tuning_ledger_freezes").fetchone()[0] == 0
        conn.execute("DROP TABLE IF EXISTS tuning_ledger_freezes, tuning_ledger")


def test_clearance_manifest_rejects_version_rename_tamper(monkeypatch, capsys, tmp_path):
    """M-4005 NEW-1: manifest checks key off feature, so renaming version to protorunc-2 cannot bypass."""
    cli, connect, _cur = _cli(monkeypatch)
    cdir, _report = _copy_protorunc_tree(tmp_path)
    req_path = cdir / "trade_requests.json"
    doc = json.loads(req_path.read_text(encoding="utf-8"))
    doc["version"] = "protorunc-2"
    doc["config"]["baseline_probability"] = 0.16
    req_path.write_text(json.dumps(doc), encoding="utf-8")

    with pytest.raises(led.LedgerError, match="protorunc-1"):
        led.canonical_entries(clearances_dir=cdir)
    out_json = tmp_path / "tampered.json"
    assert cli.main(["export", "--from-clearances", str(cdir), "--out", str(out_json)], connect=connect) == 2
    assert "protorunc-1" in capsys.readouterr().err
    assert not out_json.exists()


def test_cli_export_canonical_is_byte_identical_to_frozen_json(monkeypatch, capsys, tmp_path):
    """M-4005 NEW-1: offline `export --canonical` produces bytes identical to data/tuning/frozen.json."""
    cli, connect, _cur = _cli(monkeypatch)
    monkeypatch.setenv("MU_SET_BY", "builder-162")
    frozen_path = os.path.join(ROOT, "data", "tuning", "frozen.json")
    out_json = tmp_path / "canonical.json"
    assert cli.main(["export", "--canonical", "--out", str(out_json)], connect=connect) == 0
    assert "exported 2530 constants" in capsys.readouterr().out
    # M-4772 F1: the committed P6-05 declaration travels with an offline export, not only with a DB export.
    assert len(json.loads(out_json.read_text(encoding="utf-8"))["freezes"]) == 15
    assert out_json.read_bytes() == open(frozen_path, "rb").read()


def test_p4_recipe_sha256_and_db_export_fail_closed(monkeypatch, capsys, tmp_path):
    """M-4005 NEW-2: _verify_p4_recipe checks _P4_RECIPE_SHA256, and DB export never fabricates recipe_verified."""
    cli, connect, cur = _cli(monkeypatch)
    # 1. Non-constant edit to recipe.json still fails _P4_RECIPE_SHA256 check
    rec_copy = tmp_path / "recipe_extra.json"
    recipe_src = json.loads(
        open(os.path.join(ROOT, "data", "mod_builds", "mu_supersim_p4_final", "recipe.json"), encoding="utf-8").read()
    )
    recipe_src["extra_tamper"] = True
    rec_copy.write_text(json.dumps(recipe_src), encoding="utf-8")
    with pytest.raises(led.LedgerError, match="recipe_sha256"):
        led._verify_p4_recipe(rec_copy)
    with pytest.raises(led.LedgerError, match="recipe_sha256"):
        led.canonical_entries(recipe_path=rec_copy)

    # 2. Direct export_snapshot(cur) defaults unverified and refuses recipe_verified=True without sha or p4 rows
    led.record(cur, "TALK_STALL", "0.6", "v3", set_by="builder-162")
    direct = led.export_snapshot(cur)
    assert direct["sources"]["p4_supersim"]["recipe_verified"] is False
    assert direct["sources"]["p4_supersim"]["recipe_sha256"] is None
    with pytest.raises(led.LedgerError, match="requires recipe_sha256"):
        led.export_snapshot(cur, recipe_verified=True)
    with pytest.raises(led.LedgerError, match="DB p4-final missing 2184"):
        led.export_snapshot(cur, recipe_verified=True, recipe_sha256=led._P4_RECIPE_SHA256)

    # 3. populate --canonical --no-recipe-check --recipe /nonexistent is refused (N-2);
    #    populate --canonical --no-recipe-check followed by export --dsn stays unverified
    cli2, connect2, _cur2 = _cli(monkeypatch)
    missing = tmp_path / "nonexistent_recipe.json"
    assert cli2.main(
        ["populate", "--canonical", "--no-recipe-check", "--recipe", str(missing), "--dsn", "x"],
        connect=connect2,
    ) == 2
    assert "recipe not found" in capsys.readouterr().err
    assert cli2.main(
        ["populate", "--canonical", "--no-recipe-check", "--dsn", "x"],
        connect=connect2,
    ) == 0
    capsys.readouterr()
    out_unverified = tmp_path / "db_after_nocheck.json"
    assert cli2.main(["export", "--dsn", "x", "--out", str(out_unverified)], connect=connect2) == 0
    capsys.readouterr()
    payload = json.loads(out_unverified.read_text(encoding="utf-8"))
    assert payload["sources"]["p4_supersim"]["recipe_verified"] is False
    assert payload["sources"]["p4_supersim"]["recipe_sha256"] is None
    frozen_bytes = open(os.path.join(ROOT, "data", "tuning", "frozen.json"), "rb").read()
    assert out_unverified.read_bytes() != frozen_bytes

    # 4. export --dsn with --recipe /nonexistent fails closed; --no-recipe-check exports unverified
    assert cli2.main(["export", "--dsn", "x", "--recipe", str(missing)], connect=connect2) == 2
    capsys.readouterr()
    out_nocheck = tmp_path / "db_nocheck.json"
    assert cli2.main(["export", "--dsn", "x", "--no-recipe-check", "--out", str(out_nocheck)], connect=connect2) == 0
    capsys.readouterr()
    p_nocheck = json.loads(out_nocheck.read_text(encoding="utf-8"))
    assert p_nocheck["sources"]["p4_supersim"]["recipe_verified"] is False
    assert p_nocheck["sources"]["p4_supersim"]["recipe_sha256"] is None


@needs_pg
def test_pg_populate_no_recipe_check_does_not_export_verified(monkeypatch, capsys, tmp_path):
    import psycopg
    from tools import tuning_ledger as cli

    monkeypatch.setenv("MU_SET_BY", "builder-162")
    out_json = tmp_path / "pg_unverified.json"
    with psycopg.connect(PG_DSN, autocommit=True) as conn:
        name = conn.execute("SELECT current_database()").fetchone()[0]
        assert name.startswith("mu_scratch_")
        conn.execute("DROP TABLE IF EXISTS tuning_ledger_freezes, tuning_ledger")
        conn.execute(open(MIGRATION).read())

    missing = tmp_path / "nonexistent_recipe.json"
    assert cli.main(
        ["populate", "--canonical", "--no-recipe-check", "--recipe", str(missing), "--dsn", PG_DSN],
        connect=None,
    ) == 2
    assert "recipe not found" in capsys.readouterr().err
    assert cli.main(
        ["populate", "--canonical", "--no-recipe-check", "--dsn", PG_DSN],
        connect=None,
    ) == 0
    capsys.readouterr()
    assert cli.main(["export", "--dsn", PG_DSN, "--out", str(out_json)], connect=None) == 0
    capsys.readouterr()
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["sources"]["p4_supersim"]["recipe_verified"] is False
    assert payload["sources"]["p4_supersim"]["recipe_sha256"] is None
    assert out_json.read_bytes() != open(os.path.join(ROOT, "data", "tuning", "frozen.json"), "rb").read()

    with psycopg.connect(PG_DSN, autocommit=True) as conn:
        conn.execute("DROP TABLE IF EXISTS tuning_ledger_freezes, tuning_ledger")


def test_import_does_not_read_recipe_json_and_declared_matches_recipe(tmp_path):
    """M-4057 N-1: importing tuning_ledger does not touch recipe.json; _load_recipe_ebx raises LedgerError."""
    import subprocess
    import sys

    probe = (
        "import pathlib, sys\n"
        "orig = pathlib.Path.read_text\n"
        "def guarded(self, *a, **kw):\n"
        "    if self.name == 'recipe.json':\n"
        "        raise AssertionError(f'unexpected recipe.json read at import: {self}')\n"
        "    return orig(self, *a, **kw)\n"
        "pathlib.Path.read_text = guarded\n"
        "from engines.tuning import tuning_ledger as led\n"
        "assert len(led.DECLARED) == 2528, len(led.DECLARED)\n"
    )
    res = subprocess.run([sys.executable, "-c", probe], cwd=ROOT, capture_output=True, text=True, check=False)
    assert res.returncode == 0, res.stderr

    with pytest.raises(led.LedgerError, match="cannot read P4 recipe"):
        led._load_recipe_ebx(tmp_path / "missing_recipe.json")

    recipe = json.loads(
        open(os.path.join(ROOT, "data", "mod_builds", "mu_supersim_p4_final", "recipe.json"), encoding="utf-8").read()
    )
    by_key = {(op["asset"].rsplit("/", 1)[-1], op["path"]): op["value"]
              for op in recipe["ops"] if op.get("op") == "ebx-set"}
    assert len(by_key) == 2184
    primary_expected = {n: exp for n, exp, _note in led._P4_SUPERSIM_CONSTANTS}
    for (asset, field), val in by_key.items():
        name = f"{asset}.{field}"
        decl = led.declaration(name)
        if name in primary_expected:
            assert led.canonical_value(name, val) == led.canonical_value(name, primary_expected[name])
            continue
        expected_type = "bool" if isinstance(val, bool) else ("float" if isinstance(val, float) else "int")
        assert decl.value_type == expected_type, (name, decl.value_type, expected_type)


def test_new2_db_export_refuses_tampered_p4_rows_and_default_populate_flags(monkeypatch, capsys, tmp_path):
    """M-4057 NEW-2: default from-json populate refuses --no-recipe-check/--recipe; DB export verifies p4-final values."""
    # (c) Default-path repro: populate --no-recipe-check --recipe /nonexistent (no --canonical) is refused
    cli0, connect0, cur0 = _cli(monkeypatch)
    missing = tmp_path / "nonexistent_recipe.json"
    assert cli0.main(["populate", "--no-recipe-check", "--recipe", str(missing), "--dsn", "x"], connect=connect0) == 2
    assert "--canonical or --from-clearances" in capsys.readouterr().err
    assert led.show(cur0) == []

    assert cli0.main(["populate", "--no-recipe-check", "--dsn", "x"], connect=connect0) == 2
    assert "--canonical or --from-clearances" in capsys.readouterr().err
    frozen_path = os.path.join(ROOT, "data", "tuning", "frozen.json")
    valid_recipe = os.path.join(ROOT, "data", "mod_builds", "mu_supersim_p4_final", "recipe.json")
    assert cli0.main(["populate", "--from-json", frozen_path, "--recipe", valid_recipe, "--dsn", "x"], connect=connect0) == 2
    assert "--canonical or --from-clearances" in capsys.readouterr().err

    # (a) populate --canonical (which now restores the P6-05 freeze), tamper a p4-final row with raw SQL — the
    # ledger's own `add --replace` refuses the frozen version — then export --dsn -> exit 2
    cli1, connect1, cur1 = _cli(monkeypatch)
    assert cli1.main(["populate", "--canonical", "--dsn", "x"], connect=connect1) == 0
    capsys.readouterr()
    assert cli1.main(
        ["add", "--constant", "supersim_pass_play.short_pass_yardage", "--value", "9.5",
         "--version", "p4-final", "--replace", "--dsn", "x"],
        connect=connect1,
    ) == 1
    assert "p4-final is frozen" in capsys.readouterr().err
    cur1.execute(
        "UPDATE tuning_ledger SET value = %s WHERE constant_name = %s AND version = %s",
        ("9.5", "supersim_pass_play.short_pass_yardage", "p4-final"),
    )
    out_a = tmp_path / "tampered_add.json"
    assert cli1.main(["export", "--dsn", "x", "--out", str(out_a)], connect=connect1) == 2
    err_a = capsys.readouterr().err
    assert "supersim_pass_play.short_pass_yardage=9.5 != recipe 4.5" in err_a
    assert not out_a.exists()

    # (b) populate --from-json with a tampered p4-final value (recipe_verified left true), then export --dsn -> exit 2
    cli2, connect2, _cur2 = _cli(monkeypatch)
    tampered_frozen = tmp_path / "frozen_tampered.json"
    doc = json.loads(open(frozen_path, encoding="utf-8").read())
    for row in doc["constants"]:
        if row["constant_name"] == "supersim_pass_play.throwto_weight_playbook_odds":
            row["value"] = "85"
    tampered_frozen.write_text(json.dumps(doc), encoding="utf-8")
    assert cli2.main(["populate", "--from-json", str(tampered_frozen), "--dsn", "x"], connect=connect2) == 0
    capsys.readouterr()
    out_b = tmp_path / "tampered_json.json"
    assert cli2.main(["export", "--dsn", "x", "--out", str(out_b)], connect=connect2) == 2
    err_b = capsys.readouterr().err
    assert "supersim_pass_play.throwto_weight_playbook_odds=85 != recipe 40" in err_b
    assert not out_b.exists()


@needs_pg
def test_pg_new2_db_export_refuses_add_and_from_json_tamper_and_default_flags(monkeypatch, capsys, tmp_path):
    import psycopg
    from tools import tuning_ledger as cli

    monkeypatch.setenv("MU_SET_BY", "builder-165")
    frozen_path = os.path.join(ROOT, "data", "tuning", "frozen.json")
    missing = tmp_path / "nonexistent_recipe.json"

    with psycopg.connect(PG_DSN, autocommit=True) as conn:
        name = conn.execute("SELECT current_database()").fetchone()[0]
        assert name.startswith("mu_scratch_")
        conn.execute("DROP TABLE IF EXISTS tuning_ledger_freezes, tuning_ledger")
        conn.execute(open(MIGRATION).read())

    try:
        # (c) default from-json path refuses --no-recipe-check / --recipe
        assert cli.main(["populate", "--no-recipe-check", "--recipe", str(missing), "--dsn", PG_DSN], connect=None) == 2
        assert "--canonical or --from-clearances" in capsys.readouterr().err

        # (a) populate --canonical (restoring the freeze), tamper a p4-final row with raw SQL, export --dsn -> exit 2
        assert cli.main(["populate", "--canonical", "--dsn", PG_DSN], connect=None) == 0
        capsys.readouterr()
        assert cli.main(
            ["add", "--constant", "supersim_pass_play.short_pass_yardage", "--value", "9.5",
             "--version", "p4-final", "--replace", "--dsn", PG_DSN],
            connect=None,
        ) == 1
        assert "p4-final is frozen" in capsys.readouterr().err
        with psycopg.connect(PG_DSN, autocommit=True) as conn:
            conn.execute(
                "UPDATE tuning_ledger SET value = '9.5' WHERE constant_name = %s AND version = %s",
                ("supersim_pass_play.short_pass_yardage", "p4-final"),
            )
        out_a = tmp_path / "pg_tampered_add.json"
        assert cli.main(["export", "--dsn", PG_DSN, "--out", str(out_a)], connect=None) == 2
        assert "supersim_pass_play.short_pass_yardage=9.5 != recipe 4.5" in capsys.readouterr().err
        assert not out_a.exists()

        # (b) populate --from-json tampered frozen.json, export --dsn -> exit 2
        with psycopg.connect(PG_DSN, autocommit=True) as conn:
            conn.execute("TRUNCATE tuning_ledger, tuning_ledger_freezes RESTART IDENTITY")
        tampered_frozen = tmp_path / "pg_frozen_tampered.json"
        doc = json.loads(open(frozen_path, encoding="utf-8").read())
        for row in doc["constants"]:
            if row["constant_name"] == "supersim_pass_play.throwto_weight_playbook_odds":
                row["value"] = "85"
        tampered_frozen.write_text(json.dumps(doc), encoding="utf-8")
        assert cli.main(["populate", "--from-json", str(tampered_frozen), "--dsn", PG_DSN], connect=None) == 0
        capsys.readouterr()
        out_b = tmp_path / "pg_tampered_json.json"
        assert cli.main(["export", "--dsn", PG_DSN, "--out", str(out_b)], connect=None) == 2
        assert "supersim_pass_play.throwto_weight_playbook_odds=85 != recipe 40" in capsys.readouterr().err
        assert not out_b.exists()
    finally:
        with psycopg.connect(PG_DSN, autocommit=True) as conn:
            conn.execute("DROP TABLE IF EXISTS tuning_ledger_freezes, tuning_ledger")


def test_f1_db_export_ignores_tampered_cwd_recipe_and_uses_verified_recipe(monkeypatch, capsys, tmp_path):
    """M-4072 F-1: DB export compares against the exact sha-verified recipe, ignoring CWD data/ or /x/data/ splits."""
    cli, connect, _cur = _cli(monkeypatch)
    frozen_path = os.path.join(ROOT, "data", "tuning", "frozen.json")
    repo_recipe_path = os.path.join(ROOT, "data", "mod_builds", "mu_supersim_p4_final", "recipe.json")

    # 1. CWD trap: tampered CWD data/.../recipe.json + tampered frozen_85.json in DB -> export --dsn must exit 2
    cwd_recipe = tmp_path / "data" / "mod_builds" / "mu_supersim_p4_final" / "recipe.json"
    cwd_recipe.parent.mkdir(parents=True)
    rec = json.loads(open(repo_recipe_path, encoding="utf-8").read())
    for op in rec["ops"]:
        if op.get("op") == "ebx-set" and op["asset"].rsplit("/", 1)[-1] == "supersim_pass_play" and op["path"] == "throwto_weight_playbook_odds":
            op["value"] = 85
    cwd_recipe.write_text(json.dumps(rec), encoding="utf-8")

    f_doc = json.loads(open(frozen_path, encoding="utf-8").read())
    for row in f_doc["constants"]:
        if row["constant_name"] == "supersim_pass_play.throwto_weight_playbook_odds" and row["version"] == "p4-final":
            row["value"] = "85"
    tampered_frozen = tmp_path / "frozen_85.json"
    tampered_frozen.write_text(json.dumps(f_doc), encoding="utf-8")

    monkeypatch.chdir(tmp_path)
    assert cli.main(["populate", "--from-json", str(tampered_frozen), "--dsn", "x"], connect=connect) == 0
    capsys.readouterr()
    out_cwd = tmp_path / "cwd_out.json"
    assert cli.main(["export", "--dsn", "x", "--out", str(out_cwd)], connect=connect) == 2
    assert "supersim_pass_play.throwto_weight_playbook_odds=85 != recipe 40" in capsys.readouterr().err
    assert not out_cwd.exists()

    # Direct verify_p4_rows_against_recipe("data/...") also ignores CWD tampered recipe
    assert led._resolve_recipe_path("data/mod_builds/mu_supersim_p4_final/recipe.json") == led._REPO_ROOT / "data/mod_builds/mu_supersim_p4_final/recipe.json"

    # Valid repo DB exported from CWD with tampered CWD data/.../recipe.json succeeds (ignores CWD recipe)
    cli_ok, connect_ok, _cur_ok = _cli(monkeypatch)
    assert cli_ok.main(["populate", "--from-json", frozen_path, "--dsn", "x"], connect=connect_ok) == 0
    capsys.readouterr()
    out_ok = tmp_path / "cwd_clean_out.json"
    assert cli_ok.main(["export", "--dsn", "x", "--out", str(out_ok)], connect=connect_ok) == 0
    capsys.readouterr()
    assert json.loads(out_ok.read_text(encoding="utf-8")) == json.loads(open(frozen_path, encoding="utf-8").read())

    # 2. --recipe /x/data/... variant: compares DB rows against that exact --recipe copy, not repo root's copy
    cli2, connect2, _cur2 = _cli(monkeypatch)
    ext_recipe = tmp_path / "ext" / "data" / "mod_builds" / "mu_supersim_p4_final" / "recipe.json"
    ext_recipe.parent.mkdir(parents=True)
    ext_doc = json.loads(open(repo_recipe_path, encoding="utf-8").read())
    target_name = None
    orig_val = None
    for op in ext_doc["ops"]:
        if op.get("op") == "ebx-set":
            name = f"{op['asset'].rsplit('/', 1)[-1]}.{op['path']}"
            if name not in led._P4_SUPERSIM_NAMES and isinstance(op["value"], int):
                target_name = name
                orig_val = op["value"]
                op["value"] = orig_val + 7
                break
    assert target_name is not None
    ext_bytes = json.dumps(ext_doc).encode("utf-8")
    ext_recipe.write_bytes(ext_bytes)
    monkeypatch.setitem(led._verify_p4_recipe.__kwdefaults__, "expected_sha256", hashlib.sha256(ext_bytes).hexdigest())

    assert cli2.main(["populate", "--from-json", frozen_path, "--dsn", "x"], connect=connect2) == 0
    capsys.readouterr()
    out_ext = tmp_path / "ext_out.json"
    assert cli2.main(["export", "--dsn", "x", "--recipe", str(ext_recipe), "--out", str(out_ext)], connect=connect2) == 2
    assert f"{target_name}={orig_val} != recipe {orig_val + 7}" in capsys.readouterr().err
    assert not out_ext.exists()


@needs_pg
def test_pg_f1_db_export_ignores_tampered_cwd_recipe(monkeypatch, capsys, tmp_path):
    """M-4072 F-1 on real PG: path_split.sh CWD trap refuses tampered DB and accepts valid DB."""
    import psycopg
    from tools import tuning_ledger as cli

    monkeypatch.setenv("MU_SET_BY", "builder-167")
    frozen_path = os.path.join(ROOT, "data", "tuning", "frozen.json")
    repo_recipe_path = os.path.join(ROOT, "data", "mod_builds", "mu_supersim_p4_final", "recipe.json")

    cwd_recipe = tmp_path / "data" / "mod_builds" / "mu_supersim_p4_final" / "recipe.json"
    cwd_recipe.parent.mkdir(parents=True)
    rec = json.loads(open(repo_recipe_path, encoding="utf-8").read())
    for op in rec["ops"]:
        if op.get("op") == "ebx-set" and op["asset"].rsplit("/", 1)[-1] == "supersim_pass_play" and op["path"] == "throwto_weight_playbook_odds":
            op["value"] = 85
    cwd_recipe.write_text(json.dumps(rec), encoding="utf-8")

    f_doc = json.loads(open(frozen_path, encoding="utf-8").read())
    for row in f_doc["constants"]:
        if row["constant_name"] == "supersim_pass_play.throwto_weight_playbook_odds" and row["version"] == "p4-final":
            row["value"] = "85"
    tampered_frozen = tmp_path / "pg_frozen_85.json"
    tampered_frozen.write_text(json.dumps(f_doc), encoding="utf-8")

    with psycopg.connect(PG_DSN, autocommit=True) as conn:
        name = conn.execute("SELECT current_database()").fetchone()[0]
        assert name.startswith("mu_scratch_")
        conn.execute("DROP TABLE IF EXISTS tuning_ledger_freezes, tuning_ledger")
        conn.execute(open(MIGRATION).read())

    try:
        monkeypatch.chdir(tmp_path)
        assert cli.main(["populate", "--from-json", str(tampered_frozen), "--dsn", PG_DSN], connect=None) == 0
        capsys.readouterr()
        out_bad = tmp_path / "pg_cwd_out.json"
        assert cli.main(["export", "--dsn", PG_DSN, "--out", str(out_bad)], connect=None) == 2
        assert "supersim_pass_play.throwto_weight_playbook_odds=85 != recipe 40" in capsys.readouterr().err
        assert not out_bad.exists()
    finally:
        with psycopg.connect(PG_DSN, autocommit=True) as conn:
            conn.execute("DROP TABLE IF EXISTS tuning_ledger_freezes, tuning_ledger")


def test_f2_malformed_recipe_json_exits_2_without_traceback(monkeypatch, capsys, tmp_path):
    """M-4072 F-2: invalid JSON or malformed ops in P4 recipe raises LedgerError (exit 2) without traceback."""
    cli, connect, _cur = _cli(monkeypatch)
    bad_json = tmp_path / "bad_recipe.json"
    bad_json.write_text("{not json", encoding="utf-8")
    bad_ops = tmp_path / "bad_ops.json"
    bad_ops.write_text(json.dumps({"ops": [{"op": "ebx-set"}]}), encoding="utf-8")

    out_path = tmp_path / "never.json"
    for argv in (
        ["export", "--canonical", "--recipe", str(bad_json), "--out", str(out_path)],
        ["export", "--canonical", "--no-recipe-check", "--recipe", str(bad_json), "--out", str(out_path)],
        ["export", "--dsn", "x", "--recipe", str(bad_json), "--out", str(out_path)],
        ["populate", "--canonical", "--recipe", str(bad_json), "--dsn", "x"],
        ["export", "--canonical", "--recipe", str(bad_ops), "--out", str(out_path)],
    ):
        assert cli.main(argv, connect=connect) == 2
        err = capsys.readouterr().err
        assert "cannot read P4 recipe" in err
        assert "Traceback" not in err
        assert not out_path.exists()

