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
    """Stands in for the admin connection: the test database is reported missing, nothing is opened."""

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

    def __init__(self, calls, databases, players=b"t"):
        self.calls = calls
        self.databases = databases
        self.players = players

    def run(self, cmd, *args, **kwargs):
        self.calls.append(list(cmd))
        text = " ".join(str(c) for c in cmd)
        if "SELECT datname FROM pg_database" in text:
            return _Result(stdout="\n".join(self.databases).encode() + b"\n")
        if "to_regclass('public.players')" in text:
            return _Result(stdout=self.players + b"\n")
        if "pg_dump" in text:
            return _Result(stdout=b"-- dump\n")
        return _Result()


@pytest.fixture
def container(monkeypatch):
    """Offline rig: no admin connection, docker answers from a named set of databases."""

    def rig(databases, players=b"t"):
        calls = []
        monkeypatch.setattr(conftest, "_ORIG_PSYCOPG_CONNECT", lambda *a, **k: _FakeConn())
        monkeypatch.setattr(conftest, "subprocess", _FakeSubprocess(calls, databases, players))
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
