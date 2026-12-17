"""db/migrate.py: the migration ledger and runner (CLOSE_OUT_CHECKLIST P1-02/P1-03).

Offline: discovery, ordering, checksums, SQL normalization (comments and whitespace against a real change), the
generated db/init_db.sql block, the transaction wrapper and the archive refusal. Integration (needs Postgres): a
fresh db/init_db.sql build reports every migration applied, re-running apply is a no-op, and `madden_test` -- the
fully-migrated database -- matches that fresh build object for object (P1-03); and a comment-only edit to an
applied migration is `applied (comment changed)` and no longer blocks the next pending file, while a real SQL
change still refuses (D4, `2027_02_30_fact_gate.sql`).
"""
import hashlib
import os
import pathlib
import re
import shutil
import subprocess

import pytest

from db import migrate
from tests.test_init_db_schema import CREATE, DROPPED_OBSOLETE_HISTORY_OBJECTS

ROOT = pathlib.Path(__file__).resolve().parents[1]
ADMIN = "host=localhost dbname=postgres user=postgres password=postgres connect_timeout=3"
SCRATCH = "mu_scratch_migrate_ledger"
DRIFT_SCRATCH = "mu_scratch_migrate_drift"
needs_git = pytest.mark.skipif(not shutil.which("git"), reason="git is not installed")

GIT_ENV = {**os.environ, "GIT_AUTHOR_NAME": "mu", "GIT_AUTHOR_EMAIL": "mu@example.invalid",
           "GIT_COMMITTER_NAME": "mu", "GIT_COMMITTER_EMAIL": "mu@example.invalid",
           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}


def _connect(name):
    import psycopg
    return psycopg.connect(f"host=localhost dbname={name} user=postgres password=postgres", autocommit=True)


def _git_dir(tmp_path, files):
    """A throwaway git repository holding `files` as one committed ("applied") version.

    `db.migrate` recovers the applied text of a migration from its own git history (the ledger keeps the hash),
    so a migrations directory outside this repository needs its own history for that."""
    root = tmp_path / "repo"
    root.mkdir()

    def git(*args):
        subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, env=GIT_ENV)

    git("init", "-q")
    for name, text in files.items():
        (root / name).write_text(text)
    git("add", ".")
    git("commit", "-q", "-m", "the applied version")
    return root


def _lf_checksum(text):
    return hashlib.sha256(text.encode().replace(b"\r\n", b"\n").replace(b"\r", b"\n")).hexdigest()


class _LedgerConn:
    """A stand-in for a connection answering only the two reads `applied_rows` makes."""

    def __init__(self, rows):
        self.rows = rows
        self._row = None

    def execute(self, sql, params=()):
        self._row = (1,) if "to_regclass" in sql else None
        return self

    def fetchone(self):
        return self._row

    def fetchall(self):
        return self.rows


# -------------------------------------------------------------------------------------------------- offline ---

def test_migrations_are_discovered_in_filename_order():
    names = [m["filename"] for m in migrate.migrations()]
    assert names == sorted(names)
    assert all(n.endswith(".sql") for n in names)
    assert "2027_02_08_nflpa_report_cards.sql" in names


def test_checksum_ignores_line_endings(tmp_path):
    lf = tmp_path / "lf.sql"
    crlf = tmp_path / "crlf.sql"
    lf.write_bytes(b"BEGIN;\nSELECT 1;\nCOMMIT;\n")
    crlf.write_bytes(b"BEGIN;\r\nSELECT 1;\r\nCOMMIT;\r\n")
    assert migrate.checksum(lf) == migrate.checksum(crlf)


def test_every_migration_has_a_checksum():
    for m in migrate.migrations():
        assert len(m["checksum"]) == 64 and int(m["checksum"], 16) >= 0


# --- comments and whitespace are not a change ---------------------------------------------------------------

def test_normalized_sql_ignores_comment_and_whitespace_changes():
    base = "CREATE TABLE t (\n    id INT\n);\n"
    variants = [
        "-- a header comment\nCREATE TABLE t (\n    id INT\n);\n",
        "CREATE   TABLE t (\r\n\t id INT );\n\n",
        "/* a block comment */\nCREATE TABLE t ( /* inline */ id INT );\n",
        "CREATE TABLE t (\n    id INT\n);\n-- a trailer comment that did not exist before\n",
    ]
    for variant in variants:
        assert migrate.normalized_sql(variant) == migrate.normalized_sql(base), variant


def test_normalized_sql_sees_a_single_changed_token():
    assert migrate.normalized_sql("CREATE TABLE t (id INT);") != \
        migrate.normalized_sql("CREATE TABLE t (id BIGINT);")
    assert migrate.normalized_sql("SELECT 1;") != migrate.normalized_sql("SELECT 2;")
    assert migrate.normalized_sql("-- DROP TABLE t;\nCREATE TABLE t (id INT);") != \
        migrate.normalized_sql("DROP TABLE t;\nCREATE TABLE t (id INT);")


def test_normalized_sql_keeps_quoted_text():
    """A `--`, a `/* */` or a dollar-quoted body inside quotes is data, not a comment: a change there is real."""
    assert migrate.normalized_sql("SELECT 'a -- b';") == migrate.normalized_sql("SELECT 'a -- b'; -- a note")
    assert migrate.normalized_sql("SELECT 'a -- b';") != migrate.normalized_sql("SELECT 'a -- c';")
    assert migrate.normalized_sql("SELECT 'it''s -- fine';") != migrate.normalized_sql("SELECT 'it''s';")
    body = "CREATE FUNCTION f() RETURNS INT AS $$ SELECT 1; -- inner $$ LANGUAGE sql;"
    assert migrate.normalized_sql(body) != migrate.normalized_sql(body.replace("inner", "changed"))
    assert migrate.normalized_sql(body) == migrate.normalized_sql(body + "\n-- a note")
    assert migrate.normalized_sql('SELECT "a -- b";') != migrate.normalized_sql('SELECT "a -- c";')


def test_normalized_sql_keeps_whitespace_inside_quoted_text():
    """Whitespace is layout between tokens, never inside them: a string literal or a quoted identifier keeps its
    bytes, so changing the spacing of stored data (or of a name) is a real change, not a comment edit."""
    assert migrate.normalized_sql("INSERT INTO t VALUES ('a  b');") != \
        migrate.normalized_sql("INSERT INTO t VALUES ('a b');")
    assert migrate.normalized_sql("INSERT INTO t VALUES ('a\nb');") != \
        migrate.normalized_sql("INSERT INTO t VALUES ('a b');")
    assert migrate.normalized_sql("SELECT 'two\twords';") != migrate.normalized_sql("SELECT 'two words';")
    assert migrate.normalized_sql('SELECT 1 AS "two  words";') != migrate.normalized_sql('SELECT 1 AS "two words";')
    body = "CREATE FUNCTION f() RETURNS INT AS $$ SELECT 'a  b' $$ LANGUAGE sql;"
    assert migrate.normalized_sql(body) != migrate.normalized_sql(body.replace("'a  b'", "'a b'"))


def test_normalized_sql_folds_only_postgres_layout():
    """`\\s` is Unicode-aware and Postgres's scanner is not: an NBSP is an identifier character, so a file
    that gains one has changed and must not read as a comment edit."""
    assert migrate.normalized_sql("SELECT a\u00a0b FROM t;") != migrate.normalized_sql("SELECT a b FROM t;")
    assert migrate.normalized_sql("SELECT\t1 \n FROM t;") == migrate.normalized_sql("SELECT 1 FROM t;")


def test_normalized_sql_nests_block_comments_like_postgres():
    """Postgres nests `/* … /* … */ … */`. Ending at the first `*/` puts the scanner out of step with the real
    lexer, and the next `'` then reads as a string while Postgres is still inside the comment, which can turn a
    real change into a comment edit (and a comment edit into drift)."""
    applied = "/* a /* b */ c */ SELECT 'p -- q';\nSELECT 1;"
    assert migrate.normalized_sql(applied) != migrate.normalized_sql("/* a /* b */ c */ SELECT 'p -- r';\nSELECT 1;")
    assert migrate.normalized_sql(applied) == migrate.normalized_sql("/* a /* b */ d */ SELECT 'p -- q';\nSELECT 1;")


def test_normalized_sql_does_not_open_a_dollar_quote_inside_an_identifier():
    """`a$x$` is one identifier to Postgres, so the `$x$` in it is not a quote tag; reading it as one swallows
    the text up to the next `$x$` and can hide a real change inside it."""
    applied = "CREATE TABLE t (a$x$ int);\nINSERT INTO t (col) VALUES ('$x$ -- keep');\n"
    assert migrate.normalized_sql(applied) != migrate.normalized_sql(
        "CREATE TABLE t (a$x$ int);\nINSERT INTO t (col) VALUES ('$x$ -- CHANGED');\n")
    assert migrate.normalized_sql("DO $fn$ BEGIN PERFORM 1; END $fn$;") != \
        migrate.normalized_sql("DO $fn$ BEGIN PERFORM 2; END $fn$;")


def test_normalized_sql_cannot_follow_an_unterminated_file():
    """A file whose quote or comment never closes is not valid SQL, and the scanner cannot say what is comment
    and what is data: it is its own normalized form, so any difference stays drift."""
    unterminated_quote = "SELECT 'a; -- a note\n"
    assert migrate.normalized_sql(unterminated_quote) != migrate.normalized_sql("SELECT 'a; -- b note\n")
    assert migrate.normalized_sql(unterminated_quote) == migrate.normalized_sql(unterminated_quote)
    assert migrate.normalized_sql("SELECT 1; /* never closed\n") != \
        migrate.normalized_sql("SELECT 1; /* never closed either\n")


def test_normalized_sql_keeps_a_function_body_exact():
    """A dollar-quoted body is a quoted run, so even a reformat inside it reads as a change: the classifier
    errs towards refusing (a pending file can be edited freely; an applied one has to be re-applied by hand),
    never towards waving a real edit through."""
    body = ("CREATE FUNCTION f() RETURNS INT AS $$\nBEGIN\n    -- a note\n    RETURN 1;\nEND $$ LANGUAGE plpgsql;")
    reformatted = ("CREATE FUNCTION f() RETURNS INT AS $$\nBEGIN\n\n  -- a different note\n"
                   "        RETURN 1;\nEND $$ LANGUAGE plpgsql;")
    assert migrate.normalized_sql(body) != migrate.normalized_sql(reformatted)
    assert migrate.normalized_sql(body) == migrate.normalized_sql(body + "\n-- a note after the statement")


def test_normalized_checksum_ignores_a_comment_only_edit(tmp_path):
    original = tmp_path / "m.sql"
    original.write_text("-- applied\nCREATE TABLE t (id INT);\n")
    before = migrate.normalized_checksum(original)
    original.write_text("-- edited after it was applied\nCREATE TABLE t (id INT);\n")
    assert migrate.checksum(original) != _lf_checksum("-- applied\nCREATE TABLE t (id INT);\n")
    assert migrate.normalized_checksum(original) == before


def test_the_d4_comment_edit_to_2027_02_30_is_comment_only():
    """D4 (`d7a0fdda`) corrected a comment on an applied migration. Its two committed versions have different
    checksums and the same normalized SQL, which is what makes both databases report the version as
    `applied (comment changed)` rather than drift."""
    rel = "db/migrations/2027_02_30_fact_gate.sql"
    revs = migrate._git("log", "--format=%H", "--", rel, cwd=ROOT)
    if not revs:
        pytest.skip("this checkout has no history for the migration")
    versions = [blob.decode() for blob in
                (migrate._git("show", f"{rev}:{rel}", cwd=ROOT) for rev in revs.decode().split()) if blob]
    current = (ROOT / rel).read_text()
    current_sum = migrate.checksum(ROOT / rel)
    earlier = [v for v in versions if _lf_checksum(v) != current_sum
               and migrate.normalized_sql(v) == migrate.normalized_sql(current)]
    assert earlier, "the pre-D4 version of 2027_02_30 should normalize to the current file's SQL"


def test_a_file_with_no_applied_version_is_still_drift(tmp_path):
    """Without the applied text (no history to match the recorded checksum against) a checksum difference stays
    drift: the tool never guesses that a change was cosmetic."""
    path = tmp_path / "x.sql"
    path.write_text("CREATE TABLE x (id INT);\n")
    assert migrate.comment_only_change(path, "0" * 64) is False


@needs_git
def test_status_reports_the_comment_change_distinctly(tmp_path, monkeypatch):
    """`status_of` gives a comment-only edit its own state, and a real edit stays drift."""
    applied = {"2027_03_01_alpha.sql": "-- the applied comment\nCREATE TABLE alpha (id INT);\n",
               "2027_03_02_beta.sql": "CREATE TABLE beta (id INT);\n",
               "2027_03_03_gamma.sql": "CREATE TABLE gamma (id INT);\n"}
    root = _git_dir(tmp_path, applied)
    checksums = {name: migrate.checksum(root / name) for name in applied}
    (root / "2027_03_01_alpha.sql").write_text("-- a comment added after it was applied\n"
                                               "-- the applied comment\nCREATE TABLE alpha (id INT);\n")
    (root / "2027_03_03_gamma.sql").write_text("CREATE TABLE gamma (id BIGINT);\n")
    (root / "2027_03_04_delta.sql").write_text("CREATE TABLE delta (id INT);\n")
    monkeypatch.setattr(migrate, "MIGRATIONS_DIR", root)
    rows = [(migrate.version_of(name), name, sum_, None, "applied") for name, sum_ in checksums.items()]
    state = {e["version"]: e["state"] for e in migrate.status_of(_LedgerConn(rows))}
    assert state["2027_03_01_alpha"] == "applied (comment changed)"
    assert state["2027_03_02_beta"] == "applied"
    assert state["2027_03_03_gamma"] == "drift"
    assert state["2027_03_04_delta"] == "pending"


def test_the_comment_changed_state_has_its_own_name():
    assert migrate.COMMENT_CHANGED == "applied (comment changed)"


def test_status_output_names_the_comment_change(capsys):
    entries = [{"filename": "2027_03_01_alpha.sql", "state": migrate.COMMENT_CHANGED, "source": "applied"},
               {"filename": "2027_03_03_gamma.sql", "state": "drift", "source": "applied"}]
    migrate._print_status("host=localhost dbname=madden_test user=postgres", entries)
    out = capsys.readouterr().out
    assert "1 applied (comment changed)" in out
    assert "OK*  2027_03_01_alpha.sql (applied); comment changed since it was applied" in out
    assert "DRIFT 2027_03_03_gamma.sql" in out


def test_init_db_ledger_block_lists_every_migration_with_its_checksum():
    init = (ROOT / "db" / "init_db.sql").read_text()
    start = init.index(migrate.BLOCK_START)
    block = init[start:]
    for m in migrate.migrations():
        assert f"('{m['version']}', '{m['filename']}', '{m['checksum']}', 'init_db.sql')" in block, m["filename"]
    assert migrate.BLOCK_START in block and migrate.BLOCK_END in block


def test_only_documented_dropped_objects_are_missing_from_init_db():
    """P1-03: the migration-created objects a fresh db/init_db.sql build lacks are exactly the documented
    history-staging set, keyed by (file, name), and 2027_03_09 drops every one of them on a pre-U14 database."""
    init = (ROOT / "db" / "init_db.sql").read_text().lower()
    missing = set()
    for path in sorted((ROOT / "db" / "migrations").glob("*.sql")):
        for kind, name in CREATE.findall(path.read_text().lower()):
            noun = kind.split()[-1]
            if not re.search(rf"\b{noun}\s+(if\s+not\s+exists\s+)?{name}\b", init):
                missing.add((path.name, name))
    assert missing == DROPPED_OBSOLETE_HISTORY_OBJECTS
    drop = (ROOT / "db" / "migrations" / "2027_03_09_drop_obsolete_history_staging.sql").read_text().lower()
    for _, name in sorted(DROPPED_OBSOLETE_HISTORY_OBJECTS):
        assert re.search(rf"\bdrop\s+(?:table|index)\s+if\s+exists\s+{name}\b", drop), name


def test_sync_init_db_is_idempotent(tmp_path):
    init = tmp_path / "init_db.sql"
    init.write_text((ROOT / "db" / "init_db.sql").read_text())
    assert migrate.sync_init_db(init) is False
    assert init.read_text().count(migrate.BLOCK_START) == 1


def test_strip_outer_transaction_keeps_the_body():
    sql = "-- header\n\nBEGIN;\nCREATE TABLE x (id INT);\nCOMMIT;\n"
    body = migrate._strip_outer_transaction(sql)
    assert "CREATE TABLE x" in body
    assert "BEGIN;" not in body and "COMMIT;" not in body


def test_a_body_without_transaction_is_left_alone():
    assert migrate._strip_outer_transaction("CREATE TABLE x (id INT);\n").startswith("CREATE TABLE x")


@pytest.mark.parametrize("dsn", ["host=localhost dbname=madden_2036", "postgresql://u@h/postgres",
                                 "dbname=template0"])
def test_refused_databases(dsn):
    with pytest.raises(migrate.MigrationError):
        migrate.check_dsn(dsn)


def test_dbname_parsing():
    assert migrate.dbname_of("host=localhost dbname=madden_test user=postgres") == "madden_test"
    assert migrate.dbname_of("postgresql://u@h/mu_scratch_x") == "mu_scratch_x"


# ---------------------------------------------------------------------------------------------- integration ---

@pytest.fixture(scope="module")
def fresh():
    """A database built from db/init_db.sql alone, and a connection to it."""
    import psycopg
    try:
        admin = psycopg.connect(ADMIN, autocommit=True)
    except Exception:
        pytest.skip("no Postgres")
    admin.execute(f"DROP DATABASE IF EXISTS {SCRATCH} WITH (FORCE)")
    admin.execute(f"CREATE DATABASE {SCRATCH}")
    with _connect(SCRATCH) as conn:
        conn.execute((ROOT / "db" / "init_db.sql").read_text())
    yield SCRATCH
    admin.execute(f"DROP DATABASE IF EXISTS {SCRATCH} WITH (FORCE)")
    admin.close()


@pytest.mark.integration
def test_a_fresh_init_db_build_reports_every_migration_applied(fresh):
    with _connect(fresh) as conn:
        entries = migrate.status_of(conn)
        assert entries and all(e["state"] == "applied" for e in entries)
        assert {e["source"] for e in entries} == {"init_db.sql"}
        assert migrate.apply(conn, dry_run=True) == []


@pytest.mark.integration
def test_madden_test_matches_a_fresh_init_db_build(fresh):
    """P1-03: the fully-migrated database (including 2027_03_09_drop_obsolete_history_staging.sql, which
    removes the dead U14 history staging tables on pre-U14 databases) and db/init_db.sql describe the same schema."""
    with _connect("madden_test") as migrated, _connect(fresh) as rebuilt:
        diffs = migrate.compare_schemas(migrate.schema_snapshot(migrated), migrate.schema_snapshot(rebuilt),
                                        ("madden_test", fresh))
    assert diffs == []


@pytest.mark.integration
def test_status_detects_checksum_drift_and_apply_refuses(fresh):
    with _connect(fresh) as conn:
        version = migrate.migrations()[0]["version"]
        conn.execute(f"UPDATE {migrate.LEDGER} SET checksum = 'changed' WHERE version = %s", (version,))
        try:
            state = {e["version"]: e["state"] for e in migrate.status_of(conn)}
            assert state[version] == "drift"
            with pytest.raises(migrate.MigrationError):
                migrate.apply(conn)
        finally:
            conn.execute(f"DELETE FROM {migrate.LEDGER}")
            for m in migrate.migrations():
                conn.execute(f"INSERT INTO {migrate.LEDGER} (version, filename, checksum, source) "
                             f"VALUES (%s, %s, %s, 'init_db.sql')", (m["version"], m["filename"], m["checksum"]))


@pytest.fixture
def drift_db():
    """An empty scratch database per test: each test runs its own files and the ledger it creates, so the two
    cannot share a recorded version."""
    import psycopg
    try:
        admin = psycopg.connect(ADMIN, autocommit=True)
    except Exception:
        pytest.skip("no Postgres")
    admin.execute(f"DROP DATABASE IF EXISTS {DRIFT_SCRATCH} WITH (FORCE)")
    admin.execute(f"CREATE DATABASE {DRIFT_SCRATCH}")
    try:
        with _connect(DRIFT_SCRATCH) as conn:
            yield conn
    finally:
        admin.execute(f"DROP DATABASE IF EXISTS {DRIFT_SCRATCH} WITH (FORCE)")
        admin.close()


@pytest.mark.integration
@needs_git
def test_apply_proceeds_past_a_comment_only_edit(tmp_path, monkeypatch, drift_db):
    """D4's shape: an applied file gains a comment line and a new file follows. `apply` records the new file
    instead of refusing, and the ledger keeps the checksum the first file was applied with."""
    root = _git_dir(tmp_path, {"2027_03_01_alpha.sql": "-- applied\nCREATE TABLE alpha (id INT);\n"})
    applied_checksum = migrate.checksum(root / "2027_03_01_alpha.sql")
    monkeypatch.setattr(migrate, "MIGRATIONS_DIR", root)
    assert migrate.apply(drift_db) == ["2027_03_01_alpha"]
    assert migrate.applied_rows(drift_db)["2027_03_01_alpha"]["checksum"] == applied_checksum

    (root / "2027_03_01_alpha.sql").write_text("-- a comment added after it was applied\n"
                                               "-- applied\nCREATE TABLE alpha (id INT);\n")
    (root / "2027_03_02_beta.sql").write_text("CREATE TABLE beta (id INT);\n")
    assert migrate.apply(drift_db) == ["2027_03_02_beta"]

    rows = migrate.applied_rows(drift_db)
    assert rows["2027_03_01_alpha"]["checksum"] == applied_checksum          # the ledger is not rewritten
    assert rows["2027_03_02_beta"]["checksum"] == migrate.checksum(root / "2027_03_02_beta.sql")
    state = {e["version"]: e["state"] for e in migrate.status_of(drift_db)}
    assert state["2027_03_01_alpha"] == "applied (comment changed)"
    assert state["2027_03_02_beta"] == "applied"
    tables = {r[0] for r in drift_db.execute(
        "SELECT tablename FROM pg_tables WHERE schemaname = 'public'").fetchall()}
    assert {"alpha", "beta"} <= tables


@pytest.mark.integration
@needs_git
def test_apply_still_refuses_a_real_change_to_an_applied_file(tmp_path, monkeypatch, drift_db):
    root = _git_dir(tmp_path, {"2027_03_01_alpha.sql": "CREATE TABLE alpha (id INT);\n"})
    monkeypatch.setattr(migrate, "MIGRATIONS_DIR", root)
    assert migrate.apply(drift_db) == ["2027_03_01_alpha"]

    (root / "2027_03_01_alpha.sql").write_text("CREATE TABLE alpha (id BIGINT);\n")
    (root / "2027_03_02_beta.sql").write_text("CREATE TABLE beta (id INT);\n")
    state = {e["version"]: e["state"] for e in migrate.status_of(drift_db)}
    assert state["2027_03_01_alpha"] == "drift"
    assert state["2027_03_02_beta"] == "pending"
    with pytest.raises(migrate.MigrationError, match="different checksum"):
        migrate.apply(drift_db)
    assert "2027_03_02_beta" not in migrate.applied_rows(drift_db)


@pytest.mark.integration
@needs_git
def test_apply_refuses_a_whitespace_change_inside_a_literal(tmp_path, monkeypatch, drift_db):
    """The one direction the comment-only split must never allow: a real change to a migration's data, however
    small, is drift. A literal's spacing is data, so `apply` refuses and the pending file behind it waits."""
    root = _git_dir(tmp_path, {"2027_03_01_alpha.sql":
                               "CREATE TABLE alpha (label TEXT);\nINSERT INTO alpha (label) VALUES ('a  b');\n"})
    monkeypatch.setattr(migrate, "MIGRATIONS_DIR", root)
    assert migrate.apply(drift_db) == ["2027_03_01_alpha"]

    (root / "2027_03_01_alpha.sql").write_text(
        "CREATE TABLE alpha (label TEXT);\nINSERT INTO alpha (label) VALUES ('a b');\n")
    (root / "2027_03_02_beta.sql").write_text("CREATE TABLE beta (id INT);\n")
    state = {e["version"]: e["state"] for e in migrate.status_of(drift_db)}
    assert state["2027_03_01_alpha"] == "drift"
    assert state["2027_03_02_beta"] == "pending"
    with pytest.raises(migrate.MigrationError, match="different checksum"):
        migrate.apply(drift_db)
    assert "2027_03_02_beta" not in migrate.applied_rows(drift_db)


@pytest.mark.integration
def test_the_wave_1_migrations_are_no_ops_on_a_fresh_init_db_build():
    """P1-03: re-running the newest migrations on db/init_db.sql's build changes no schema object."""
    import psycopg
    scratch = "mu_scratch_migrate_replay"
    try:
        admin = psycopg.connect(ADMIN, autocommit=True)
    except Exception:
        pytest.skip("no Postgres")
    wave = ["2027_01_20_press_conferences.sql", "2027_02_02_owners_scouts_voters.sql",
            "2027_02_06_compensatory_draft_picks.sql", "2027_02_07_staff_contracts_and_full_control.sql",
            "2027_02_07_staff_development_award.sql", "2027_02_08_nflpa_report_cards.sql",
            "2027_02_09_init_db_parity.sql", "2027_03_09_drop_obsolete_history_staging.sql"]
    admin.execute(f"DROP DATABASE IF EXISTS {scratch} WITH (FORCE)")
    admin.execute(f"CREATE DATABASE {scratch}")
    try:
        with _connect(scratch) as conn:
            conn.execute((ROOT / "db" / "init_db.sql").read_text())
            before = migrate.schema_snapshot(conn)
            for name in wave:
                body = migrate._strip_outer_transaction((ROOT / "db" / "migrations" / name).read_text())
                conn.execute("BEGIN;\n" + body + "\n; COMMIT;")
            diffs = migrate.compare_schemas(before, migrate.schema_snapshot(conn))
        assert diffs == []
    finally:
        admin.execute(f"DROP DATABASE IF EXISTS {scratch} WITH (FORCE)")
        admin.close()


@pytest.mark.integration
def test_baseline_records_every_migration(fresh):
    with _connect(fresh) as conn:
        conn.execute(f"DELETE FROM {migrate.LEDGER}")
        done = migrate.baseline(conn)
        assert len(done) == len(migrate.migrations())
        assert all(e["state"] == "applied" and e["source"] == "baseline" for e in migrate.status_of(conn))
        # restore the init_db.sql source for the other tests in this module
        conn.execute(f"DELETE FROM {migrate.LEDGER}")
        for m in migrate.migrations():
            conn.execute(f"INSERT INTO {migrate.LEDGER} (version, filename, checksum, source) "
                         f"VALUES (%s, %s, %s, 'init_db.sql')", (m["version"], m["filename"], m["checksum"]))


def test_the_archive_guard_sees_through_dsn_spellings():
    """B6 (chunk 9): the old regex missed quoted values, URL forms with no host, and PGDATABASE, so a refused
    database could be written to. Strings only: nothing connects to the archive."""
    import os

    from db import migrate as m

    for dsn in ("dbname=madden_2036", "dbname='madden_2036'", "postgresql:///madden_2036",
                "host=localhost user=postgres dbname=madden_2036"):
        with pytest.raises(m.MigrationError):
            m.check_dsn(dsn)
    old = os.environ.get("PGDATABASE")
    os.environ["PGDATABASE"] = "madden_2036"
    try:
        with pytest.raises(m.MigrationError):
            m.check_dsn("host=localhost user=postgres")
    finally:
        if old is None:
            os.environ.pop("PGDATABASE", None)
        else:
            os.environ["PGDATABASE"] = old


def test_apply_with_a_file_that_matches_nothing_is_an_error():
    """B11 (chunk 9): --file with a typo reported 'applied 0 (no-op)' and exited 0."""
    from db import migrate as m

    class Conn:
        def execute(self, sql, params=()):
            if sql == m.LEDGER_DDL or "CREATE TABLE" in sql:
                return self
            self._row = (None,)
            return self

        def fetchone(self):
            return getattr(self, "_row", None)

        def fetchall(self):
            return []

    with pytest.raises(m.MigrationError):
        m.apply(Conn(), only="2027_99_99_typo.sql")
