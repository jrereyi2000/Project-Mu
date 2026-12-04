"""Global pytest configuration and Live-DB Firewall (tests/conftest.py).

Enforces strict database isolation across the entire test suite:
1. Live 'madden' database connections are unconditionally blocked with
   LiveDatabaseAccessForbiddenError (a BaseException subclass so `except Exception:`
   blocks in application code cannot swallow unmocked DB access).
2. Unit tests (not marked `@pytest.mark.integration`) are forbidden from opening
   any real PostgreSQL connection unless targeting an explicit per-test scratch DB
   (`mu_scratch_*` / `TX_TEST_DATABASE_URL`).
3. Integration tests (`@pytest.mark.integration`) run exclusively against the
   isolated `madden_test` database (`TEST_DATABASE_URL`), which is automatically
   provisioned by pg_dumping a real franchise database into it — `MADDEN_TEST_SOURCE_DB`
   when set, else `madden_mu2026`, else the old `madden` name (if missing or when
   `--recreate-test-db` is passed). The source is only ever read, and a target that is not
   `madden_test` or a `mu_scratch_*` name is refused before any SQL. The restore runs with
   `psql -v ON_ERROR_STOP=1`, so a SQL error fails the clone instead of reporting success, and
   a dump without pg_dump's completion line is never loaded. A finished clone is marked in the
   database comment (`mu-test-clone-complete source=…`); an existing database is reused only when
   that marker is present, so a leftover, partial or still-building copy is refused rather than
   accepted. A clone that fails after the target was created drops it again and prints ONE
   message naming the source database and the override; integration tests then skip instead of
   running against an empty database. One advisory lock per target keeps two provisioners from
   building or dropping the same copy at once.
"""

from contextlib import contextmanager
import os
from pathlib import Path
import re
import subprocess
import sys
import pytest

# The coordination plane's live database must never be created by a test (audit-c1 L1): its mere existence turns the
# board's dual-write bridge on for every session on PC-1, which happened once during the V2 build. The guard below runs
# for the coord and board-post modules only, so the rest of the suite pays nothing.
LIVE_COORD_DB_MODULES = ("test_mu_coord_", "test_agent_board_post")


def coord_artifact_cleanup(live, coord_dir, existing, *, dir_existed, db_existed):
    """What a coord/board-post test left in the live `data/coord/`, split by whether this run may delete it.

    `created` are files the test itself made (`*.db` it created, and `-wal`/`-shm` beside a `.db` it created); the
    firewall removes them and fails the test. `stranded` are `-wal`/`-shm` files that appeared beside a `.db` that
    already existed when the test started: they may be the **live** database's own write-ahead log, which the test
    opened, so they are reported and never deleted (audit-c1 P4, M-2711) — deleting one after go-live would corrupt a
    live database. `migrate_board`'s historical import is unaffected; this is the test firewall's own policy.
    """
    if not coord_dir.exists():
        return {"created": [], "dir_created": False, "stranded": []}
    created, stranded = [], []
    for path in coord_dir.iterdir():
        if path in existing:
            continue
        sidecar = path.name.endswith((".db-wal", ".db-shm"))
        if not sidecar and path.name.endswith(".db"):
            created.append(path)
        elif sidecar and not db_existed:
            created.append(path)
        elif sidecar:
            stranded.append(path)
    return {"created": created, "dir_created": not dir_existed and coord_dir.exists(), "stranded": stranded}


@pytest.fixture(autouse=True)
def live_coord_db_firewall(request):
    """Fail (and remove) any test in the coord/board-post modules that creates live `data/coord/` artifacts."""
    if not Path(str(request.node.fspath)).name.startswith(LIVE_COORD_DB_MODULES):
        yield
        return
    from tools.mu_coord.schema import default_db_path

    live = default_db_path(env={})
    coord_dir = live.parent
    dir_existed = coord_dir.exists()
    existing = set(coord_dir.iterdir()) if dir_existed else set()
    db_existed = live.exists()
    yield
    result = coord_artifact_cleanup(live, coord_dir, existing, dir_existed=dir_existed, db_existed=db_existed)
    created, dir_created, stranded = result["created"], result["dir_created"], result["stranded"]
    if created or dir_created:
        for path in created:
            try:
                path.unlink()
            except OSError:
                pass
        if dir_created:
            try:
                coord_dir.rmdir()
            except OSError:
                pass
        pytest.fail(
            f"{request.node.nodeid} created live coordination artifacts in {coord_dir} "
            f"({[p.name for p in created] or ['directory']}); a test must pin MU_COORD_DB "
            f"(or MU_COORD_DEFAULT_ROOT) to a tmp path, never the main checkout's"
        )
    if stranded:
        pytest.fail(
            f"{request.node.nodeid} opened the live coordination database and left "
            f"{[p.name for p in stranded]} beside it; they were NOT deleted (audit-c1 P4), because they may be the "
            f"live database's own WAL. A test must pin MU_COORD_DB (or MU_COORD_DEFAULT_ROOT) to a tmp path"
        )


TEST_DB_NAME = os.environ.get("MADDEN_TEST_DB_NAME", "madden_test")
TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL",
    f"host=localhost dbname={TEST_DB_NAME} user=postgres password=postgres",
)
# The franchise database the test copy is cloned from: MADDEN_TEST_SOURCE_DB wins, then the live Mu
# franchise, then the old `madden` name for an older checkout. The source is never written — only pg_dump.
TEST_SOURCE_DB_ENV = "MADDEN_TEST_SOURCE_DB"
TEST_SOURCE_DB_CANDIDATES = ("madden_mu2026", "madden")
TEST_DB_CONTAINER = "madden-db"
# The relation a usable test copy must carry, and the marker a finished clone writes into the database
# comment. Reuse requires the marker (not the relation alone, which exists from the first CREATE of a
# restore), so a leftover, a partially restored copy or a copy another process is still building is never
# mistaken for a ready one.
REQUIRED_CLONE_RELATION = "public.players"
CLONE_MARKER_PREFIX = "mu-test-clone-complete"
# pg_dump's plain-text output ends with this line; a dump without it was cut short and must not be loaded.
CLONE_DUMP_TRAILER = "-- PostgreSQL database dump complete"
_DB_NAME_RE = re.compile(r"^[a-z0-9_]+$")

# Set DATABASE_URL before any test module is imported so module-level constants
# (CONN_INFO, DATABASE_URL, DSN) and default function arguments bind to madden_test
# instead of live madden.
os.environ["DATABASE_URL"] = TEST_DATABASE_URL

import psycopg
from psycopg.rows import dict_row
import psycopg2


class LiveDatabaseAccessForbiddenError(BaseException):
    """Raised when a test attempts to connect to live 'madden' or an unmocked DB in unit mode."""


_ORIG_PSYCOPG_CONNECT = psycopg.connect
_ORIG_PSYCOPG_CONN_CONNECT = psycopg.Connection.connect
_ORIG_PSYCOPG2_CONNECT = psycopg2.connect

_CURRENT_ITEM = None
_IN_TEARDOWN = False
_HAD_INTEGRATION_IN_MODULE = False
_TEST_DB_READY = None  # None = unchecked, True = ready, False = unavailable


def _extract_dbname(conninfo: str = "", kwargs: dict | None = None) -> str:
    kwargs = kwargs or {}
    if "dbname" in kwargs and kwargs["dbname"]:
        return str(kwargs["dbname"]).strip()
    if "database" in kwargs and kwargs["database"]:
        return str(kwargs["database"]).strip()
    s = str(conninfo or "")
    m = re.search(r"dbname\s*=\s*([^\s'\"]+)", s)
    if m:
        return m.group(1).strip()
    m_uri = re.search(r"postgres(?:ql)?://[^/]+/([^\s\?]+)", s)
    if m_uri:
        return m_uri.group(1).strip()
    return ""


def _is_scratch_db(dbname: str) -> bool:
    if not dbname:
        return False
    tx_url = os.environ.get("TX_TEST_DATABASE_URL", "")
    if tx_url and dbname == _extract_dbname(tx_url):
        return True
    return dbname.startswith("mu_scratch_")


def _check_connection_allowed(conninfo: str, kwargs: dict) -> None:
    dbname = _extract_dbname(conninfo, kwargs)

    # 1. Absolute ban on connecting to the live databases: legacy 'madden', the frozen 'madden_2036' archive, and
    #    every franchise database (madden_<slug>, db/franchises.py); only the test database is open to tests —
    #    and only when its name is a permitted test name, so a mis-set MADDEN_TEST_DB_NAME cannot reach a live DB
    if dbname == "madden" or (dbname.startswith("madden_") and not _allowed_test_db_name(dbname)):
        item_name = _CURRENT_ITEM.nodeid if _CURRENT_ITEM is not None else "<collection/import>"
        raise LiveDatabaseAccessForbiddenError(
            f"[{item_name}] Attempted connection to live database {dbname!r} ({conninfo!r}) "
            f"is strictly forbidden during pytest!"
        )

    # Allow explicit scratch databases (e.g. test_debug_api TX_TEST_DATABASE_URL)
    if _is_scratch_db(dbname):
        return

    # 2. Collection/import-time connections are strictly forbidden
    if _CURRENT_ITEM is None:
        raise LiveDatabaseAccessForbiddenError(
            f"[<collection/import>] Attempted database connection at import/collection time "
            f"({conninfo!r}). Move DB calls inside test functions or fixtures."
        )

    # 3. Unit tests (without @pytest.mark.integration) cannot open real DB connections
    is_integration = _CURRENT_ITEM.get_closest_marker("integration") is not None
    if not is_integration and not (_IN_TEARDOWN and _HAD_INTEGRATION_IN_MODULE):
        raise LiveDatabaseAccessForbiddenError(
            f"[{_CURRENT_ITEM.nodeid}] Unit test attempted a real database connection "
            f"({conninfo!r}). Mock the database or mark the test @pytest.mark.integration."
        )


def _guarded_psycopg_connect(conninfo="", *args, **kwargs):
    _check_connection_allowed(conninfo, kwargs)
    return _ORIG_PSYCOPG_CONNECT(conninfo, *args, **kwargs)


def _guarded_psycopg_conn_connect(cls, conninfo="", *args, **kwargs):
    _check_connection_allowed(conninfo, kwargs)
    return _ORIG_PSYCOPG_CONN_CONNECT(conninfo, *args, **kwargs)


def _guarded_psycopg2_connect(dsn=None, *args, **kwargs):
    _check_connection_allowed(dsn or "", kwargs)
    return _ORIG_PSYCOPG2_CONNECT(dsn, *args, **kwargs)


def _database_exists(name: str):
    """True/False for a database on the admin server, or None when that server cannot be reached."""
    admin_dsn = "host=localhost dbname=postgres user=postgres password=postgres connect_timeout=3"
    try:
        with _ORIG_PSYCOPG_CONNECT(admin_dsn, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,))
                return cur.fetchone() is not None
    except Exception:
        return None


def _docker_psql(*args):
    """One psql call inside the Postgres container (tests reach Postgres only through docker)."""
    return subprocess.run(
        ["docker", "exec", TEST_DB_CONTAINER, "psql", "-U", "postgres", *args],
        capture_output=True,
    )


def _available_databases():
    """The container's database names, or None when the container cannot be reached."""
    res = _docker_psql("-Atc", "SELECT datname FROM pg_database")
    if res.returncode != 0:
        return None
    return {line.strip() for line in (res.stdout or b"").decode("utf-8", "replace").splitlines()
            if line.strip()}


def choose_source_database(available, override=None):
    """The database a test copy is cloned from, chosen from the names that exist (a pure choice).

    `MADDEN_TEST_SOURCE_DB` names it explicitly and must exist; otherwise the live Mu franchise is
    preferred and `madden` stays as the last fallback for an older checkout. None means there is nothing
    to clone from — the caller reports which names it tried.
    """
    if override is None:
        override = os.environ.get(TEST_SOURCE_DB_ENV)
    if override:
        return override if override in available else None
    for name in TEST_SOURCE_DB_CANDIDATES:
        if name in available:
            return name
    return None


def _provision_failed(message: str) -> bool:
    """One clear line on stderr and False, so every integration test skips instead of running blind."""
    global _TEST_DB_READY
    _TEST_DB_READY = False
    print(f"[conftest] {message}", file=sys.stderr)
    return False


def _diagnostic(output: bytes, default: str = "no output") -> str:
    """The first non-empty line of a command's stderr, so a failure stays ONE clear message."""
    for line in (output or b"").decode("utf-8", "replace").splitlines():
        if line.strip():
            return line.strip()
    return default


def _allowed_test_db_name(name: str) -> bool:
    """True for the shared test database or an explicit `mu_scratch_*` one.

    The name is dropped, created and interpolated into SQL, so anything else is refused before any
    statement runs. In particular `MADDEN_TEST_DB_NAME=madden_mu2026` must never reach a DROP.
    """
    name = name or ""
    return bool(_DB_NAME_RE.match(name)) and (name == "madden_test" or name.startswith("mu_scratch_"))


def _test_database_has_players(database: str | None = None):
    """True/False whether a database carries the clone's required `players` relation, None if unaskable."""
    database = database or TEST_DB_NAME
    check = _docker_psql("-d", database, "-Atc",
                         f"SELECT to_regclass('{REQUIRED_CLONE_RELATION}') IS NOT NULL")
    if check.returncode != 0:
        return None
    return (check.stdout or b"").strip() == b"t"


def _clone_marker(database: str | None = None):
    """The database comment a finished clone writes: '' when unmarked, None when it cannot be read."""
    database = database or TEST_DB_NAME
    res = _docker_psql(
        "-d", database, "-Atc",
        "SELECT coalesce(shobj_description(oid, 'pg_database'), '') FROM pg_database "
        "WHERE datname = current_database()",
    )
    if res.returncode != 0:
        return None
    return (res.stdout or b"").decode("utf-8", "replace").strip()


def _mark_clone_complete(source: str, database: str | None = None) -> bool:
    """Record that the restore of `source` finished, so the next process can tell a copy from a leftover."""
    database = database or TEST_DB_NAME
    marker = f"{CLONE_MARKER_PREFIX} source={source}".replace("'", "''")
    res = _docker_psql("-c", f'COMMENT ON DATABASE "{database}" IS \'{marker}\';')
    return res.returncode == 0


def _discard_failed_clone() -> str:
    """Drop the target this process created and report what happened, for the one-line message.

    Only the test copy is ever dropped here: this is reached after this process's own DROP+CREATE, so a
    copy that another process finished and marked is never the one being removed (the clone runs under
    the per-target advisory lock). Checking the return code keeps the message honest when the DROP fails.
    """
    try:
        res = _docker_psql("-c", f'DROP DATABASE IF EXISTS "{TEST_DB_NAME}";')
    except Exception as exc:
        return f"could not be dropped ({exc})"
    if res.returncode != 0:
        return f"could not be dropped ({_diagnostic(res.stderr)})"
    return "was dropped"


@contextmanager
def _clone_lock(name: str):
    """Hold the per-target advisory lock while a copy is dropped, built and marked.

    Two provisioners (two pytest runs started together) would otherwise restore into one database, and a
    failed run's cleanup could drop the copy the other has just marked ready. Closing the connection
    releases the lock. When the admin server cannot be reached the guard yields False and the ordinary
    reachability check reports the failure.
    """
    admin_dsn = "host=localhost dbname=postgres user=postgres password=postgres connect_timeout=3"
    conn = None
    try:
        conn = _ORIG_PSYCOPG_CONNECT(admin_dsn, autocommit=True)
        with conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_lock(hashtext(%s))", (name,))
    except Exception:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        conn = None
    try:
        yield conn is not None
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def _ensure_test_database_provisioned(recreate: bool = False) -> bool:
    """Ensures `madden_test` exists and has the schema + seed state, cloned from a real franchise database."""
    global _TEST_DB_READY
    if _TEST_DB_READY is not None and not recreate:
        return _TEST_DB_READY
    if not _allowed_test_db_name(TEST_DB_NAME):
        return _provision_failed(
            f"refusing to use '{TEST_DB_NAME}' as the integration test database: only 'madden_test' or a "
            f"'mu_scratch_*' name of a-z, 0-9 and _ may be dropped or created, and nothing has been run"
        )
    with _clone_lock(TEST_DB_NAME):
        return _provision_test_database(recreate)


def _provision_test_database(recreate: bool) -> bool:
    """The provisioning itself, run under the per-target lock."""
    global _TEST_DB_READY
    exists = _database_exists(TEST_DB_NAME)
    if exists is None:
        return _provision_failed(
            f"cannot reach Postgres on localhost, so the integration database '{TEST_DB_NAME}' cannot be "
            f"provisioned; integration tests skip"
        )
    if exists and not recreate:
        # Re-checked here (not only before the lock): a second process that waited for the lock may have
        # finished the clone in the meantime, and only a marked copy is ready.
        marker = _clone_marker()
        if marker is None:
            return _provision_failed(
                f"cannot read whether the existing integration database '{TEST_DB_NAME}' is a finished "
                f"clone in container '{TEST_DB_CONTAINER}', so it is not accepted as ready; re-run with "
                f"--recreate-test-db to rebuild it"
            )
        if not marker.startswith(f"{CLONE_MARKER_PREFIX} "):
            return _provision_failed(
                f"the existing integration database '{TEST_DB_NAME}' carries no clone marker, so it is a "
                f"leftover from a failed or interrupted clone (or one still being built), not a usable "
                f"copy; re-run with --recreate-test-db (or set {TEST_SOURCE_DB_ENV}=<database> to pick "
                f"another source) to rebuild it"
            )
        if not _test_database_has_players():
            return _provision_failed(
                f"the existing integration database '{TEST_DB_NAME}' is marked complete but does not "
                f"carry '{REQUIRED_CLONE_RELATION}', so it is damaged; re-run with --recreate-test-db to "
                f"rebuild it"
            )
        _TEST_DB_READY = True
        return True

    hint = (f"set {TEST_SOURCE_DB_ENV}=<database> (for example {TEST_SOURCE_DB_CANDIDATES[0]}) to name "
            f"the franchise database to copy, then re-run with --recreate-test-db")
    available = _available_databases()
    if not available:
        return _provision_failed(
            f"cannot list the databases in container '{TEST_DB_CONTAINER}', so '{TEST_DB_NAME}' cannot be "
            f"cloned; {hint}"
        )
    source = choose_source_database(available)
    if source is None:
        return _provision_failed(
            f"no source database to clone '{TEST_DB_NAME}' from: tried "
            f"{', '.join(TEST_SOURCE_DB_CANDIDATES)} of {TEST_SOURCE_DB_ENV}; the container has "
            f"{', '.join(sorted(available))}; {hint}"
        )
    if source == TEST_DB_NAME:
        return _provision_failed(
            f"refusing to clone '{TEST_DB_NAME}' from itself, which would destroy the source database; "
            f"set {TEST_SOURCE_DB_ENV} to a different database (the source is only ever read)"
        )

    try:
        for sql in (f'DROP DATABASE IF EXISTS "{TEST_DB_NAME}";',
                    f'CREATE DATABASE "{TEST_DB_NAME}";'):
            res = _docker_psql("-c", sql)
            if res.returncode != 0:
                raise RuntimeError(_diagnostic(res.stderr) or sql)
    except Exception as exc:
        return _provision_failed(
            f"could not drop and create '{TEST_DB_NAME}': {exc}; {hint}"
        )

    # pg_dump and psql are separate steps: a pipe would report only psql's status and silently leave an
    # empty database. The source is only read; every write lands in the test copy.
    dump = subprocess.run(
        ["docker", "exec", TEST_DB_CONTAINER, "pg_dump", "-U", "postgres", source],
        capture_output=True,
    )
    if dump.returncode != 0:
        outcome = _discard_failed_clone()
        return _provision_failed(
            f"pg_dump of the source database '{source}' failed: {_diagnostic(dump.stderr)}; "
            f"the partial clone of '{TEST_DB_NAME}' {outcome}, so the next run does not reuse it; {hint}"
        )
    if CLONE_DUMP_TRAILER.encode() not in (dump.stdout or b"")[-65536:]:
        # psql exits 0 on a truncated stream (EOF), so a dump cut short would otherwise be marked good.
        outcome = _discard_failed_clone()
        return _provision_failed(
            f"the dump of '{source}' is incomplete (it has no '{CLONE_DUMP_TRAILER}' line), so it was not "
            f"loaded; the empty clone of '{TEST_DB_NAME}' {outcome}; {hint}"
        )
    # -v ON_ERROR_STOP=1: psql's default is to continue after a SQL error and still exit 0, which would
    # report a broken restore as success. With it, the first error makes the restore fail.
    load = subprocess.run(
        ["docker", "exec", "-i", TEST_DB_CONTAINER, "psql", "-U", "postgres", "-q",
         "-v", "ON_ERROR_STOP=1", "-d", TEST_DB_NAME],
        input=dump.stdout, capture_output=True,
    )
    if load.returncode != 0:
        outcome = _discard_failed_clone()
        return _provision_failed(
            f"loading the dump of '{source}' into '{TEST_DB_NAME}' failed: {_diagnostic(load.stderr)}; "
            f"the partial clone of '{TEST_DB_NAME}' {outcome}, so the next run does not reuse it; {hint}"
        )
    if not _test_database_has_players():
        outcome = _discard_failed_clone()
        return _provision_failed(
            f"the clone of '{source}' into '{TEST_DB_NAME}' has no players table, so the dump did not "
            f"copy a schema; the clone of '{TEST_DB_NAME}' {outcome}; {hint}"
        )
    if not _mark_clone_complete(source):
        outcome = _discard_failed_clone()
        return _provision_failed(
            f"the clone of '{source}' into '{TEST_DB_NAME}' was restored but could not be marked complete, "
            f"so it is not accepted as ready; the clone of '{TEST_DB_NAME}' {outcome}; {hint}"
        )

    _TEST_DB_READY = True
    return True


def pytest_addoption(parser):
    parser.addoption(
        "--recreate-test-db",
        action="store_true",
        default=False,
        help=f"Drop and re-clone the integration database ({TEST_DB_NAME}) from {TEST_SOURCE_DB_ENV} "
             f"(else madden_mu2026, else madden) before running integration tests.",
    )


def pytest_configure(config):
    os.environ["DATABASE_URL"] = TEST_DATABASE_URL
    config.addinivalue_line(
        "markers",
        "integration: stateful SQL integration tests running against the isolated madden_test database (never live madden)",
    )
    psycopg.connect = _guarded_psycopg_connect
    psycopg.Connection.connect = classmethod(_guarded_psycopg_conn_connect)
    psycopg2.connect = _guarded_psycopg2_connect

    # Also patch server.api.db_pool so pool.connection() goes through the guarded psycopg.connect
    try:
        import server.api as api_mod

        @contextmanager
        def _guarded_pool_connection(timeout=None):
            with psycopg.connect(api_mod.CONN_INFO, row_factory=dict_row) as conn:
                yield conn

        api_mod.CONN_INFO = TEST_DATABASE_URL
        api_mod.db_pool.connection = _guarded_pool_connection
    except Exception:
        pass


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item, nextitem):
    global _CURRENT_ITEM, _HAD_INTEGRATION_IN_MODULE
    _CURRENT_ITEM = item
    if item.get_closest_marker("integration") is not None:
        _HAD_INTEGRATION_IN_MODULE = True
    try:
        yield
    finally:
        if nextitem is None or getattr(nextitem, "module", None) is not getattr(item, "module", None):
            _HAD_INTEGRATION_IN_MODULE = False
        _CURRENT_ITEM = None


def pytest_runtest_setup(item):
    if item.get_closest_marker("integration") is not None:
        recreate = item.config.getoption("--recreate-test-db") and _TEST_DB_READY is None
        if not _ensure_test_database_provisioned(recreate=recreate):
            pytest.skip(f"Integration database '{TEST_DB_NAME}' is not available")


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_teardown(item, nextitem):
    global _IN_TEARDOWN
    _IN_TEARDOWN = True
    try:
        yield
    finally:
        _IN_TEARDOWN = False


@pytest.fixture(autouse=True)
def disable_fact_gate_in_unit_tests(request, monkeypatch):
    """Unit tests never let the write-time fact gate call a real checker model.

    `SwarmDispatcher._execute_agent` gates every live ARTICLE against its evidence, and a test that drives the
    writer path without injecting a checker would otherwise build a Go client and spend a paid call. A test
    that exercises the gate turns it back on itself with FACT_GATE_ARTICLES=1 (tests/test_swarm_fact_gate.py).
    """
    is_integration = request.node.get_closest_marker("integration") is not None
    if not is_integration:
        monkeypatch.setenv("FACT_GATE_ARTICLES", "0")


@pytest.fixture(autouse=True)
def guard_llm_usage_logging_in_unit_tests(request, monkeypatch):
    """Prevent unit tests from attempting any real llm_usage database logging."""
    is_integration = request.node.get_closest_marker("integration") is not None
    if not is_integration:
        # If the test specifically exercises log_usage / log_response mechanics with mocked DB, don't override
        if "test_log_usage" in request.node.name or "test_log_response" in request.node.name:
            return

        def _noop_log_usage(source, label, model, input_tokens=0, cached_tokens=0, output_tokens=0, thinking_tokens=0):
            return {
                "input_tokens": int(input_tokens or 0),
                "cached_tokens": int(cached_tokens or 0),
                "output_tokens": int(output_tokens or 0),
                "thinking_tokens": int(thinking_tokens or 0),
            }

        def _noop_log_response(source, label, model, resp):
            from db.llm_usage import _usage
            return _usage(resp)

        def _noop_record(self, source, label=None, model=None, capture_folder=None, mode=None):
            totals = self.totals()
            self.take()
            return totals

        try:
            import db.llm_usage
            monkeypatch.setattr(db.llm_usage, "log_usage", _noop_log_usage)
            monkeypatch.setattr(db.llm_usage, "log_response", _noop_log_response)
            monkeypatch.setattr(db.llm_usage.UsageMeter, "record", _noop_record)
        except (ImportError, AttributeError):
            pass

        try:
            import engines.llm_provider
            monkeypatch.setattr(engines.llm_provider, "log_usage", _noop_log_usage)
            monkeypatch.setattr(engines.llm_provider, "log_response", _noop_log_response)
        except (ImportError, AttributeError):
            pass




# ----------------------------------------------------------------- no PC from a test (audit-11 F1) ---
# The live Madden on the Windows side is shared with every other agent session (JR, 2026-11-10: the PC is a
# claimed resource). A test may never start it, end it, press a key into it or ask it anything: a unit test that
# reached `win.call(["kill", ...])` really killed the game on 2026-11-13 (audit-11 M-1442 F1, M-1440). This is the
# single choke point every `tools.madden_pilot.win` caller goes through, plus the process probe `_close_madden`
# uses. A test that drives a FAKE Windows interpreter declares it with MU_ALLOW_WIN_IN_TESTS=1 (and still cannot
# kill or start anything: `win.call` itself refuses `kill`/`run` under pytest — tools/madden_pilot/win.py).
ALLOW_WIN_IN_TESTS_ENV = "MU_ALLOW_WIN_IN_TESTS"


@pytest.fixture(autouse=True)
def no_live_madden_from_tests(monkeypatch):
    """Raise on any test that reaches the real Windows driver or the real Madden process probe."""
    try:
        from tools.madden_pilot import win as winmod
    except ImportError:                      # a checkout without the pilot: nothing to guard
        return
    real_call = winmod.call

    def guarded_call(cmd, *args, **kwargs):
        if os.environ.get(ALLOW_WIN_IN_TESTS_ENV) == "1":
            return real_call(cmd, *args, **kwargs)
        verb = str(list(cmd)[0]) if cmd else "?"
        raise AssertionError(
            f"a test tried to run win_agent {verb!r} against the live PC (command {list(cmd)!r}). "
            f"A test must inject the driver call instead (or set {ALLOW_WIN_IN_TESTS_ENV}=1 when it drives a "
            f"fake interpreter on purpose); see audit-11 M-1440/M-1442 F1.")

    monkeypatch.setattr(winmod, "call", guarded_call)

    try:
        from pipeline.gpu_queue import process_check
    except ImportError:                      # pragma: no cover - the package is always present
        return

    real_running = process_check.is_madden_running
    real_state = process_check.madden_running_state

    def _pinned():
        # The module's own mock hook is the sanctioned way for a test to pin the answer
        # (`mock_process_running` / `set_process_check_mock`); it never runs tasklist.
        return getattr(process_check, "_process_check_mock", None) is not None

    def guarded_running():
        if _pinned():
            return real_running()
        raise AssertionError(
            "a test asked the PC whether Madden is running. Inject `running=` (or `close_madden=`) instead, "
            "or pin the answer with process_check.mock_process_running(...); the real probe is a tasklist "
            "call against the live game (audit-11 M-1442 F1).")

    def guarded_state(*args, **kwargs):
        # The three-state probe (audit-16 N3): `_close_madden`'s default now goes through it.
        if _pinned():
            return real_state(*args, **kwargs)
        raise AssertionError(
            "a test asked the PC whether Madden is running. Inject `running=` (or `close_madden=`) instead, "
            "or pin the answer with process_check.mock_process_running(...); the real probe is a tasklist "
            "call against the live game (audit-11 M-1442 F1).")

    monkeypatch.setattr(process_check, "is_madden_running", guarded_running)
    monkeypatch.setattr(process_check, "madden_running_state", guarded_state)

    # The same three-state probe is what the tuning loop's fresh apply asks before it deletes anything (M-2511).
    # Wrapping only `madden_running_state` left `process_running_state` reachable unpinned, so a future test that
    # reached the clear without a pin would have got the live answer and deleted the real `Mu Tune` (audit-cp
    # LOW-1). The probe's own unit tests drive the real parse with `tasklist` and `subprocess` faked, which asks the
    # PC nothing, so an internals-faked probe is allowed through.
    real_process_state = process_check.process_running_state
    real_find_tasklist = process_check._find_tasklist_exe
    real_subprocess_run = process_check.subprocess.run

    def _probe_internals_faked():
        return (getattr(process_check, "_find_tasklist_exe", None) is not real_find_tasklist
                or getattr(process_check.subprocess, "run", None) is not real_subprocess_run)

    def guarded_process_state(*args, **kwargs):
        if _pinned() or _probe_internals_faked():
            return real_process_state(*args, **kwargs)
        raise AssertionError(
            "a test asked the PC whether Madden or the Mod Manager is running. Inject `running=` (or "
            "`close_madden=`) instead, or pin the answer with process_check.mock_process_running(...); the real "
            "probe is a tasklist call against the live install (M-2511 NEW-3, audit-cp LOW-1).")

    monkeypatch.setattr(process_check, "process_running_state", guarded_process_state)


# ----------------------------------------------------------------- scratch Postgres (savepoint tests) ---
SAVEPOINT_TEST_DSN_ENV = "INBOX_SAVEPOINT_TEST_DSN"


def savepoint_dsn():
    """The DSN the Postgres-only savepoint tests use, or None. `mu_scratch_*` or madden_test only."""
    dsn = os.environ.get(SAVEPOINT_TEST_DSN_ENV)
    if not dsn:
        return None
    name = _extract_dbname(dsn)
    return dsn if (name == "madden_test" or _is_scratch_db(name)) else None


@pytest.fixture
def scratch_pg():
    """A cursor inside a throwaway schema of the savepoint scratch database, dropped afterwards. These tests pin
    behaviour the SQLite fake cannot show: only the PostgreSQL server aborts a transaction on a statement error."""
    dsn = savepoint_dsn()
    if not dsn:
        pytest.skip(f"set {SAVEPOINT_TEST_DSN_ENV} to madden_test or a mu_scratch_* database")
    import psycopg
    import uuid
    schema = "inboxsp_" + uuid.uuid4().hex[:12]
    conn = psycopg.connect(dsn)
    try:
        cur = conn.cursor()
        cur.execute(f"CREATE SCHEMA {schema}")
        cur.execute(f"SET search_path TO {schema}")
        yield cur
    finally:
        conn.rollback()
        with conn.cursor() as c:
            c.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
            conn.commit()
        conn.close()


# ----------------------------------------------------------------- saves-folder firewall (F1, M-3620) ---
@pytest.fixture(autouse=True)
def saves_dir_firewall(tmp_path_factory, monkeypatch):
    """Keep tests off the real PC saves folder (`/mnt/c/.../Madden NFL 27/saves`).

    Sets `MADDEN_SAVES_DIR` and `engines.tuning.season_loop.SAVES_DIR` to a per-test temp folder
    so an unpinned `season_loop.run()` or `jobs.recover_park()` can never touch a live park.
    """
    tmp_saves = tmp_path_factory.mktemp("saves")
    monkeypatch.setenv("MADDEN_SAVES_DIR", str(tmp_saves))
    import engines.tuning.season_loop as season_loop
    monkeypatch.setattr(season_loop, "SAVES_DIR", str(tmp_saves))
