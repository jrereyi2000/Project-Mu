"""The integration test database is cloned from a real franchise database, and a failed clone says so.

M-0956 test-infra (a): conftest cloned `madden`, which no longer exists, through a `pg_dump | psql` pipe
whose status was psql's — so a fresh test database was empty and integration tests failed with a missing
`players` table (or skipped). These tests are offline: the admin probe and every docker call are replaced,
so no Postgres server is touched and no real database is dropped or written.
"""
import pytest

from tests import conftest


class _Result:
    def __init__(self, returncode=0, stdout=b"", stderr=b""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class _FakeCursor:
    def __init__(self, exists):
        self._exists = exists

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.sql = sql

    def fetchone(self):
        return (1,) if self._exists else None


class _FakeConn:
    """Stands in for the admin connection: the test database is reported missing (or already there)."""

    def __init__(self, exists=False):
        self._exists = exists

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return _FakeCursor(self._exists)


class _FakeSubprocess:
    """Answers psql/pg_dump the way the container would, recording every docker command."""

    def __init__(self, calls, databases, players=b"t", dump_rc=0, dump_stderr=b"",
                 load_rc=0, load_stderr=b""):
        self.calls = calls
        self.databases = databases
        self.players = players
        self.dump_rc = dump_rc
        self.dump_stderr = dump_stderr
        self.load_rc = load_rc
        self.load_stderr = load_stderr

    def run(self, cmd, *args, **kwargs):
        self.calls.append(list(cmd))
        text = " ".join(str(c) for c in cmd)
        if "SELECT datname FROM pg_database" in text:
            return _Result(stdout="\n".join(self.databases).encode() + b"\n")
        if "to_regclass('public.players')" in text:
            return _Result(stdout=self.players + b"\n")
        if "pg_dump" in text:
            return _Result(returncode=self.dump_rc, stdout=b"-- dump\n", stderr=self.dump_stderr)
        if kwargs.get("input") is not None:          # the restore: docker exec -i ... psql < dump
            return _Result(returncode=self.load_rc, stderr=self.load_stderr)
        return _Result()


@pytest.fixture
def container(monkeypatch):
    """Offline rig: the admin connection reports the test DB missing (or present), docker answers
    from a named set of databases."""

    def rig(databases, players=b"t", exists=False, **load_failure):
        calls = []
        monkeypatch.setattr(conftest, "_ORIG_PSYCOPG_CONNECT", lambda *a, **k: _FakeConn(exists=exists))
        monkeypatch.setattr(conftest, "subprocess",
                            _FakeSubprocess(calls, databases, players, **load_failure))
        monkeypatch.setattr(conftest, "_TEST_DB_READY", None)
        return calls

    return rig


def test_a_missing_source_database_is_reported_once_and_provisioning_fails(container, capsys, monkeypatch):
    """No franchise database to clone from: one message naming MADDEN_TEST_SOURCE_DB and what to do, and
    False so the integration tests skip instead of running against an empty database."""
    monkeypatch.delenv("MADDEN_TEST_SOURCE_DB", raising=False)
    calls = container(["postgres", "madden_test", "madden_tune_p2c"])
    ok = conftest._ensure_test_database_provisioned(recreate=True)
    err = capsys.readouterr().err
    assert ok is False
    assert err.count("\n") == 1                         # ONE clear message, not a traceback
    assert "MADDEN_TEST_SOURCE_DB" in err               # names the override
    assert "madden_mu2026" in err                       # names what it looked for
    assert "--recreate-test-db" in err                  # says what to do
    assert not any("pg_dump" in " ".join(c) for c in calls)   # nothing was dumped


def test_an_empty_clone_fails_loudly_instead_of_leaving_an_empty_database(container, capsys, monkeypatch):
    """The clone runs but lands without the players table (the pre-fix symptom): say so, naming the source,
    and return False rather than leaving an empty test database behind silently."""
    monkeypatch.delenv("MADDEN_TEST_SOURCE_DB", raising=False)
    container(["postgres", "madden_test", "madden_mu2026"], players=b"f")
    ok = conftest._ensure_test_database_provisioned(recreate=True)
    err = capsys.readouterr().err
    assert ok is False
    assert err.count("\n") == 1
    assert "madden_mu2026" in err and "MADDEN_TEST_SOURCE_DB" in err
    assert "players table" in err


def test_the_source_database_is_maddens_live_franchise_with_madden_as_the_last_fallback(monkeypatch):
    monkeypatch.delenv("MADDEN_TEST_SOURCE_DB", raising=False)
    assert conftest.choose_source_database({"postgres", "madden_mu2026", "madden"}) == "madden_mu2026"
    assert conftest.choose_source_database({"postgres", "madden"}) == "madden"
    assert conftest.choose_source_database({"postgres", "madden_tune_p2c"}) is None
    # MADDEN_TEST_SOURCE_DB names it explicitly and must exist
    assert conftest.choose_source_database({"postgres", "madden_mu2026"},
                                           override="madden_mu2026") == "madden_mu2026"
    assert conftest.choose_source_database({"postgres", "madden_mu2026"},
                                           override="no_such_db") is None


def test_an_existing_clone_that_lacks_players_is_not_accepted_as_ready(container, capsys, monkeypatch):
    """F1 (M-0956 recheck): a fresh pytest process must re-check a test database it finds already there.

    A clone that landed empty was refused, but the empty database stayed behind; the next process saw it
    exist and marked it ready without looking, so the missing-table failures came back. Default invocation
    (`recreate=False`) on a database with no players must return False with one repair line and never clone.
    """
    monkeypatch.delenv("MADDEN_TEST_SOURCE_DB", raising=False)
    calls = container(["postgres", "madden_test", "madden_mu2026"], players=b"f", exists=True)
    ok = conftest._ensure_test_database_provisioned()
    err = capsys.readouterr().err
    assert ok is False
    assert err.count("\n") == 1                         # ONE clear message
    assert "madden_test" in err                         # names the database
    assert "players" in err                             # names what it is missing
    assert "--recreate-test-db" in err                  # says what to do
    assert not any("pg_dump" in " ".join(c) for c in calls)   # nothing cloned behind their back
    assert conftest._TEST_DB_READY is False             # the rest of the run skips, not runs blind


def test_an_existing_populated_clone_is_accepted_without_cloning(container, capsys, monkeypatch):
    """The reuse path stays cheap: a test database that does carry players is ready at once, with no dump."""
    monkeypatch.delenv("MADDEN_TEST_SOURCE_DB", raising=False)
    calls = container(["postgres", "madden_test", "madden_mu2026"], players=b"t", exists=True)
    assert conftest._ensure_test_database_provisioned() is True
    assert capsys.readouterr().err == ""
    assert not any("pg_dump" in " ".join(c) for c in calls)


def test_the_restore_stops_on_the_first_sql_error(container):
    """F2 (M-0956 recheck): psql's default is to keep going after a SQL error and still exit 0, so the
    restore must run with `-v ON_ERROR_STOP=1`; the return-code check alone would miss it."""
    calls = container(["postgres", "madden_test", "madden_mu2026"])
    assert conftest._ensure_test_database_provisioned(recreate=True) is True
    restores = [c for c in calls if "psql" in " ".join(c) and "-i" in c]
    assert len(restores) == 1
    restore = " ".join(restores[0])
    assert "-v ON_ERROR_STOP=1" in restore


def test_a_dump_that_fails_reports_one_line_and_returns_false(container, capsys, monkeypatch):
    """A nonzero pg_dump is a failed clone: one stderr line naming the source, the override and what to do."""
    monkeypatch.delenv("MADDEN_TEST_SOURCE_DB", raising=False)
    container(["postgres", "madden_test", "madden_mu2026"],
              dump_rc=1, dump_stderr=b"pg_dump: error: connection to server failed")
    ok = conftest._ensure_test_database_provisioned(recreate=True)
    err = capsys.readouterr().err
    assert ok is False
    assert err.count("\n") == 1
    assert "madden_mu2026" in err and "MADDEN_TEST_SOURCE_DB" in err
    assert "pg_dump" in err and "connection to server failed" in err


def test_a_restore_that_fails_reports_one_line_and_returns_false(container, capsys, monkeypatch):
    """A nonzero restore is a failed clone too, and the error text is kept so the cause is visible —
    as ONE line, even though psql prints a LINE/caret context after the ERROR."""
    monkeypatch.delenv("MADDEN_TEST_SOURCE_DB", raising=False)
    calls = container(["postgres", "madden_test", "madden_mu2026"], load_rc=3,
                      load_stderr=b'psql:x: ERROR:  column "x" does not exist\n'
                                  b'LINE 1: SELECT x FROM players;\n'
                                  b'               ^\n')
    ok = conftest._ensure_test_database_provisioned(recreate=True)
    err = capsys.readouterr().err
    assert ok is False
    assert err.count("\n") == 1
    assert "madden_mu2026" in err and "MADDEN_TEST_SOURCE_DB" in err
    assert "column" in err and "does not exist" in err
    # and the half-loaded target does not stay behind to be reused (see the next test)
    assert sum("DROP DATABASE IF EXISTS" in " ".join(c) for c in calls) == 2


def test_a_clone_that_fails_after_creating_the_target_drops_it(container, capsys, monkeypatch):
    """F1+F2 cleanup: the target is dropped and created before the dump, so a later failure must drop what
    it made. Otherwise the next process finds a partial copy and (before F1) calls it ready."""
    monkeypatch.delenv("MADDEN_TEST_SOURCE_DB", raising=False)
    calls = container(["postgres", "madden_test", "madden_mu2026"],
                      load_rc=3, load_stderr=b"ERROR:  out of memory")
    assert conftest._ensure_test_database_provisioned(recreate=True) is False
    capsys.readouterr()
    drops = [i for i, c in enumerate(calls) if "DROP DATABASE IF EXISTS" in " ".join(c)]
    loads = [i for i, c in enumerate(calls) if "psql" in " ".join(c) and "-i" in c]
    assert len(drops) == 2 and len(loads) == 1
    assert drops[-1] > loads[0]                          # dropped after the failed restore
