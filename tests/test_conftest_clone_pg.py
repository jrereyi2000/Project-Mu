"""The test-DB clone's real-Postgres guards (audit-cp `test-clone-2ec3ef1.md` N1/N2/N3).

These are the expensive, honest counterparts of `test_conftest_provisioning.py`: real docker, real
`pg_dump`/`psql`, real advisory locks. Every database they touch is a private `mu_scratch_test_clone_*`
name that is dropped again; the clone source is only ever read. They fail on `2ec3ef10`:

- N1: a dump cut short (psql exits 0 at EOF) was restored and the copy accepted;
- N1: a second provisioner accepted a copy another process was still restoring;
- N2: `MADDEN_TEST_DB_NAME=madden_mu2026`, and a target that is also the source, reached the `DROP`;
- N3: there was no per-target lock to serialise two provisioners.
"""
import os
import subprocess
import sys
import time

import pytest

from tests import conftest

pytestmark = pytest.mark.integration

SOURCE = os.environ.get("MADDEN_TEST_SOURCE_DB") or conftest.TEST_SOURCE_DB_CANDIDATES[0]
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class _Result:
    def __init__(self, returncode=0, stdout=b"", stderr=b""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class _Recorder:
    """Delegates to the real subprocess module and records the docker commands."""

    calls = []

    @classmethod
    def run(cls, cmd, *args, **kwargs):
        cls.calls.append(list(cmd))
        return subprocess.run(cmd, *args, **kwargs)


class _TruncatingDump(_Recorder):
    """Cuts every pg_dump output at the end of the `CREATE TABLE public.players` statement.

    That is the audit's silent case (killed_restore.log): psql receives valid SQL up to EOF, exits 0, and
    the copy has `players` but almost nothing else.
    """

    @classmethod
    def run(cls, cmd, *args, **kwargs):
        res = _Recorder.run(cmd, *args, **kwargs)
        if "pg_dump" not in cmd:
            return res
        data = res.stdout or b""
        anchor = data.find(b"CREATE TABLE public.players")
        end = data.find(b"\n);", anchor) if anchor >= 0 else -1
        cut = data[: end + 3] if end >= 0 else data[: len(data) // 2]
        return _Result(res.returncode, cut, res.stderr)


@pytest.fixture
def clone_target(monkeypatch):
    """Point provisioning at a private scratch target, and drop it (and anything it left) afterwards."""
    made = []

    def aim(suffix: str) -> str:
        target = f"mu_scratch_test_clone_{suffix}"
        made.append(target)
        monkeypatch.setattr(conftest, "TEST_DB_NAME", target)
        monkeypatch.setattr(conftest, "_TEST_DB_READY", None)
        return target

    yield aim

    for target in made:
        conftest._docker_psql("-c", f'DROP DATABASE IF EXISTS "{target}";')


def _table_count(database: str) -> int:
    res = conftest._docker_psql(
        "-d", database, "-Atc",
        "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE c.relkind = 'r' AND n.nspname = 'public'",
    )
    return int((res.stdout or b"0").decode().strip() or 0)


def _marker() -> str:
    """The clone marker, or '' on a checkout that does not write one (so the parent fails behaviourally)."""
    return getattr(conftest, "_clone_marker", lambda: "")() or ""


def _players(database: str) -> int:
    res = conftest._docker_psql("-d", database, "-Atc", "SELECT count(*) FROM players")
    return int((res.stdout or b"0").decode().strip() or 0)


def test_a_full_clone_is_marked_and_a_new_process_reuses_it_without_dumping(clone_target, monkeypatch):
    """N1 positive path: the clone ends marked, carries the source's tables and rows, and the next process
    (fresh cache, default invocation) reuses it with no pg_dump at all."""
    target = clone_target("reuse")
    assert conftest._ensure_test_database_provisioned(recreate=True) is True
    assert _marker().startswith("mu-test-clone-complete source=")
    tables, players = _table_count(target), _players(target)
    assert players > 0

    _Recorder.calls = []
    monkeypatch.setattr(conftest, "subprocess", _Recorder)
    monkeypatch.setattr(conftest, "_TEST_DB_READY", None)
    assert conftest._ensure_test_database_provisioned() is True
    assert not any("pg_dump" in " ".join(c) for c in _Recorder.calls)
    assert (_table_count(target), _players(target)) == (tables, players)


def test_a_dump_cut_short_is_refused_and_leaves_nothing_to_reuse(clone_target, capsys, monkeypatch):
    """N1: psql exits 0 on EOF, so a truncated dump used to be restored and accepted. It must be refused
    before the restore, and the empty target dropped so no partial copy is left behind."""
    target = clone_target("truncated")
    monkeypatch.setattr(conftest, "subprocess", _TruncatingDump)
    assert conftest._ensure_test_database_provisioned(recreate=True) is False
    assert conftest._database_exists(target) is False
    err = capsys.readouterr().err
    assert "incomplete" in err and err.count("\n") == 1

    # with the partial copy gone, the next process clones afresh and ends with the complete one
    monkeypatch.setattr(conftest, "subprocess", subprocess)
    monkeypatch.setattr(conftest, "_TEST_DB_READY", None)
    assert conftest._ensure_test_database_provisioned() is True
    assert _players(target) > 0
    assert _marker().startswith("mu-test-clone-complete ")


def test_a_markerless_leftover_is_refused_on_reuse(clone_target, capsys, monkeypatch):
    """N1: the shape a killed restore leaves — `public.players` exists, no marker. A new process must
    refuse it (one line, naming the repair) instead of running the integration suite against it, and must
    leave it alone rather than dropping a database it did not create."""
    target = clone_target("leftover")
    assert conftest._docker_psql("-c", f'CREATE DATABASE "{target}";').returncode == 0
    assert conftest._docker_psql(
        "-d", target, "-c", "CREATE TABLE players (id int); INSERT INTO players VALUES (1);"
    ).returncode == 0

    _Recorder.calls = []
    monkeypatch.setattr(conftest, "subprocess", _Recorder)
    monkeypatch.setattr(conftest, "_TEST_DB_READY", None)
    assert conftest._ensure_test_database_provisioned() is False
    err = capsys.readouterr().err
    assert "clone marker" in err and "--recreate-test-db" in err and err.count("\n") == 1
    assert not any("pg_dump" in " ".join(c) for c in _Recorder.calls)
    assert conftest._database_exists(target) is True
    assert _players(target) == 1                     # untouched, so it can be inspected or re-cloned


def test_a_second_process_never_accepts_a_clone_that_is_still_being_built(clone_target):
    """N1/N3: while another process is restoring, `players` already exists, so the old check accepted a
    part-built copy (86 of 202 tables, 0 player rows). The lock makes the second process wait for the
    first to finish and mark the copy, so it reuses a complete copy instead."""
    target = clone_target("concurrent")
    child = (
        "import os, sys; sys.path.insert(0, %r); "
        "from tests import conftest; "
        "print(conftest._ensure_test_database_provisioned(recreate=True))" % REPO_ROOT
    )
    env = dict(os.environ, MADDEN_TEST_DB_NAME=target,
               TEST_DATABASE_URL=f"host=localhost dbname={target} user=postgres password=postgres",
               MADDEN_TEST_SOURCE_DB=SOURCE)
    proc = subprocess.Popen([sys.executable, "-c", child], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        # wait until the restore has created `players`, i.e. the point where the old check said "ready"
        deadline = time.time() + 60
        while time.time() < deadline:
            if conftest._test_database_has_players(target) is True:
                break
            time.sleep(0.2)
        conftest._TEST_DB_READY = None
        accepted = conftest._ensure_test_database_provisioned()
        seen = (_players(target), _table_count(target))   # what the racing process was ready to run on
        out, err = proc.communicate(timeout=120)
    finally:
        if proc.poll() is None:
            proc.kill()
    assert accepted is True                         # waited for the lock, then reused the finished copy
    assert seen[0] > 0, f"accepted a copy with {seen[0]} players and {seen[1]} tables"   # not the 0-row partial
    assert _marker().startswith("mu-test-clone-complete ")
    assert "True" in out, err


def test_a_live_database_name_is_refused_before_any_drop(clone_target, capsys, monkeypatch):
    """N2: `MADDEN_TEST_DB_NAME=madden_mu2026` used to be picked as its own clone source and dropped.
    It is refused before any SQL, and the live franchise still exists."""
    out = conftest._docker_psql("-d", "madden_mu2026", "-Atc", "SELECT count(*) FROM players")
    before = (out.stdout or b"").strip()
    assert out.returncode == 0, "madden_mu2026 must be readable for this check"

    monkeypatch.setattr(conftest, "TEST_DB_NAME", "madden_mu2026")
    monkeypatch.setattr(conftest, "_TEST_DB_READY", None)
    assert conftest._ensure_test_database_provisioned(recreate=True) is False
    err = capsys.readouterr().err
    assert "refusing" in err and err.count("\n") == 1
    assert conftest._database_exists("madden_mu2026") is True
    again = conftest._docker_psql("-d", "madden_mu2026", "-Atc", "SELECT count(*) FROM players")
    assert (again.stdout or b"").strip() == before


def test_a_target_that_is_also_the_source_is_refused_before_the_drop(clone_target, capsys, monkeypatch):
    """N2: cloning a database onto itself destroys it (the DROP runs before the dump). Refused."""
    target = clone_target("self")
    assert conftest._docker_psql("-c", f'CREATE DATABASE "{target}";').returncode == 0
    assert conftest._docker_psql(
        "-d", target, "-c", "CREATE TABLE players (id int); INSERT INTO players VALUES (1), (2), (3);"
    ).returncode == 0

    monkeypatch.setenv("MADDEN_TEST_SOURCE_DB", target)
    monkeypatch.setattr(conftest, "_TEST_DB_READY", None)
    assert conftest._ensure_test_database_provisioned(recreate=True) is False
    err = capsys.readouterr().err
    assert "from itself" in err and err.count("\n") == 1
    assert conftest._database_exists(target) is True
    assert _players(target) == 3
