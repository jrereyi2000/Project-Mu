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
    def __init__(self, exists, sql_calls=None):
        self._exists = exists
        self._sql_calls = sql_calls if sql_calls is not None else []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.sql = sql
        self._sql_calls.append(sql if params is None else f"{sql} {params}")

    def fetchone(self):
        return (1,) if self._exists else None


class _FakeConn:
    """Stands in for an admin connection: reports the test database missing (or present) and records
    the advisory-lock statement."""

    def __init__(self, exists=False, sql_calls=None):
        self._exists = exists
        self._sql_calls = sql_calls if sql_calls is not None else []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return _FakeCursor(self._exists, self._sql_calls)

    def close(self):
        return None


class _FakeSubprocess:
    """Answers psql/pg_dump the way the container would, recording every docker command."""

    def __init__(self, calls, databases, players=b"t", marker=b"", dump_rc=0, dump_stderr=b"",
                 dump=b"-- dump\n-- PostgreSQL database dump complete\n",
                 load_rc=0, load_stderr=b"", comment_rc=0, comment_stderr=b""):
        self.calls = calls
        self.databases = databases
        self.players = players
        self.marker = marker
        self.dump_rc = dump_rc
        self.dump_stderr = dump_stderr
        self.dump = dump
        self.load_rc = load_rc
        self.load_stderr = load_stderr
        self.comment_rc = comment_rc
        self.comment_stderr = comment_stderr

    def run(self, cmd, *args, **kwargs):
        self.calls.append(list(cmd))
        text = " ".join(str(c) for c in cmd)
        if "SELECT datname FROM pg_database" in text:
            return _Result(stdout="\n".join(self.databases).encode() + b"\n")
        if "to_regclass('public.players')" in text:
            return _Result(stdout=self.players + b"\n")
        if "shobj_description" in text:
            return _Result(stdout=self.marker + b"\n")
        if "COMMENT ON DATABASE" in text:
            return _Result(returncode=self.comment_rc, stderr=self.comment_stderr)
        if "pg_dump" in text:
            return _Result(returncode=self.dump_rc, stdout=self.dump, stderr=self.dump_stderr)
        if kwargs.get("input") is not None:          # the restore: docker exec -i ... psql < dump
            return _Result(returncode=self.load_rc, stderr=self.load_stderr)
        return _Result()


@pytest.fixture
def container(monkeypatch):
    """Offline rig: the admin connection reports the test DB missing (or present), docker answers
    from a named set of databases."""

    def rig(databases, players=b"t", exists=False, marker=b"", **clone_failure):
        calls, sql_calls = [], []
        rig.sql_calls = sql_calls                   # the SQL run on the admin/lock connection
        monkeypatch.setattr(conftest, "_ORIG_PSYCOPG_CONNECT",
                            lambda *a, **k: _FakeConn(exists=exists, sql_calls=sql_calls))
        monkeypatch.setattr(conftest, "subprocess",
                            _FakeSubprocess(calls, databases, players, marker, **clone_failure))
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


def test_an_existing_leftover_without_the_clone_marker_is_not_accepted(container, capsys, monkeypatch):
    """N1 (audit-cp test-clone recheck): existence and `players` are not enough.

    A restore creates `public.players` about 5% of the way in, so a killed restore, one still running in
    another process, or a failed cleanup leaves a copy that passes a relation check. Only a copy that was
    marked complete is reused; anything else returns False with one repair line and never clones.
    """
    monkeypatch.delenv("MADDEN_TEST_SOURCE_DB", raising=False)
    calls = container(["postgres", "madden_test", "madden_mu2026"], players=b"t", exists=True)
    ok = conftest._ensure_test_database_provisioned()
    err = capsys.readouterr().err
    assert ok is False
    assert err.count("\n") == 1                         # ONE clear message
    assert "madden_test" in err                         # names the database
    assert "clone marker" in err                        # says what is missing
    assert "--recreate-test-db" in err                  # says what to do
    assert not any("pg_dump" in " ".join(c) for c in calls)   # nothing cloned behind their back
    assert conftest._TEST_DB_READY is False             # the rest of the run skips, not runs blind


def test_a_marked_clone_that_lost_its_players_table_is_refused(container, capsys, monkeypatch):
    """A marked database whose `players` table has gone is damaged, not ready."""
    monkeypatch.delenv("MADDEN_TEST_SOURCE_DB", raising=False)
    container(["postgres", "madden_test", "madden_mu2026"], players=b"f", exists=True,
              marker=b"mu-test-clone-complete source=madden_mu2026")
    assert conftest._ensure_test_database_provisioned() is False
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and "damaged" in err and "--recreate-test-db" in err


def test_an_existing_marked_clone_is_accepted_without_cloning(container, capsys, monkeypatch):
    """The reuse path stays cheap: a marked, complete test database is ready at once, with no dump."""
    monkeypatch.delenv("MADDEN_TEST_SOURCE_DB", raising=False)
    calls = container(["postgres", "madden_test", "madden_mu2026"], players=b"t", exists=True,
                      marker=b"mu-test-clone-complete source=madden_mu2026")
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


def test_a_successful_clone_is_marked_complete_in_the_database_comment(container, capsys, monkeypatch):
    """N1: the end of a clone writes the marker the reuse path requires, naming the source."""
    monkeypatch.delenv("MADDEN_TEST_SOURCE_DB", raising=False)
    calls = container(["postgres", "madden_test", "madden_mu2026"])
    assert conftest._ensure_test_database_provisioned(recreate=True) is True
    marks = [" ".join(c) for c in calls if "COMMENT ON DATABASE" in " ".join(c)]
    assert len(marks) == 1
    assert "mu-test-clone-complete source=madden_mu2026" in marks[0]
    assert capsys.readouterr().err == ""


def test_a_dump_cut_short_is_never_loaded(container, capsys, monkeypatch):
    """N1: psql exits 0 at EOF, so a dump truncated before pg_dump's completion line would restore a part
    and return success. It is refused before the restore, and the empty target is dropped."""
    monkeypatch.delenv("MADDEN_TEST_SOURCE_DB", raising=False)
    calls = container(["postgres", "madden_test", "madden_mu2026"], dump=b"-- dump\nCOPY public.players ...\n")
    ok = conftest._ensure_test_database_provisioned(recreate=True)
    err = capsys.readouterr().err
    assert ok is False
    assert err.count("\n") == 1
    assert "incomplete" in err and "PostgreSQL database dump complete" in err
    assert not any("psql" in " ".join(c) and "-i" in c for c in calls)   # nothing was restored
    assert sum("DROP DATABASE IF EXISTS" in " ".join(c) for c in calls) == 2


def test_the_clone_runs_under_an_advisory_lock(container, monkeypatch):
    """N3: two provisioners must not drop, restore or mark the same copy at once."""
    monkeypatch.delenv("MADDEN_TEST_SOURCE_DB", raising=False)
    container(["postgres", "madden_test", "madden_mu2026"])
    assert conftest._ensure_test_database_provisioned(recreate=True) is True
    locks = [s for s in container.sql_calls if "pg_advisory_lock" in s]
    assert len(locks) == 1
    assert "madden_test" in locks[0]                     # the lock is per target database


def test_a_live_database_name_is_refused_before_anything_is_run(container, capsys, monkeypatch):
    """N2: MADDEN_TEST_DB_NAME goes into DROP DATABASE, so anything but madden_test/mu_scratch_* is
    refused up front — `madden_mu2026` would otherwise be dropped, destroying the live franchise."""
    monkeypatch.delenv("MADDEN_TEST_SOURCE_DB", raising=False)
    calls = container(["postgres", "madden_mu2026"])
    monkeypatch.setattr(conftest, "TEST_DB_NAME", "madden_mu2026")
    ok = conftest._ensure_test_database_provisioned(recreate=True)
    err = capsys.readouterr().err
    assert ok is False
    assert err.count("\n") == 1
    assert "madden_mu2026" in err and "refusing" in err
    assert calls == []                                   # no DROP, CREATE, dump or psql at all
    assert conftest._TEST_DB_READY is False


def test_a_target_that_is_also_the_source_is_refused_before_the_drop(container, capsys, monkeypatch):
    """N2: cloning a database onto itself would destroy the source; it is refused before the DROP."""
    monkeypatch.setenv("MADDEN_TEST_SOURCE_DB", "mu_scratch_same")
    calls = container(["postgres", "mu_scratch_same"])
    monkeypatch.setattr(conftest, "TEST_DB_NAME", "mu_scratch_same")
    assert conftest._ensure_test_database_provisioned(recreate=True) is False
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and "from itself" in err
    assert not any("DROP DATABASE" in " ".join(c) for c in calls)


def test_a_scratch_database_name_is_allowed(container, capsys, monkeypatch):
    """The guard passes the names tests are supposed to use: an explicit mu_scratch_* target."""
    monkeypatch.delenv("MADDEN_TEST_SOURCE_DB", raising=False)
    calls = container(["postgres", "madden_mu2026"])
    monkeypatch.setattr(conftest, "TEST_DB_NAME", "mu_scratch_ok")
    assert conftest._ensure_test_database_provisioned(recreate=True) is True
    assert any('DROP DATABASE IF EXISTS "mu_scratch_ok"' in " ".join(c) for c in calls)
