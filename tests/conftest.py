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
   `--recreate-test-db` is passed). The source is only ever read. A clone that cannot
   be made or that lands without the `players` table prints one message naming the
   source database and the override, and the integration tests skip instead of running
   against an empty database.
"""

from contextlib import contextmanager
import os
import re
import subprocess
import sys
import pytest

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
    #    every franchise database (madden_<slug>, db/franchises.py); only madden_test is open to tests
    if dbname == "madden" or (dbname.startswith("madden_") and dbname != TEST_DB_NAME):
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


def _ensure_test_database_provisioned(recreate: bool = False) -> bool:
    """Ensures `madden_test` exists and has the schema + seed state, cloned from a real franchise database."""
    global _TEST_DB_READY
    if _TEST_DB_READY is not None and not recreate:
        return _TEST_DB_READY

    exists = _database_exists(TEST_DB_NAME)
    if exists is None:
        return _provision_failed(
            f"cannot reach Postgres on localhost, so the integration database '{TEST_DB_NAME}' cannot be "
            f"provisioned; integration tests skip"
        )
    if exists and not recreate:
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

    try:
        for sql in (f"DROP DATABASE IF EXISTS {TEST_DB_NAME};", f"CREATE DATABASE {TEST_DB_NAME};"):
            res = _docker_psql("-c", sql)
            if res.returncode != 0:
                raise RuntimeError((res.stderr or b"").decode("utf-8", "replace").strip() or sql)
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
        return _provision_failed(
            f"pg_dump of the source database '{source}' failed: "
            f"{(dump.stderr or b'').decode('utf-8', 'replace').strip() or 'no output'}; {hint}"
        )
    load = subprocess.run(
        ["docker", "exec", "-i", TEST_DB_CONTAINER, "psql", "-U", "postgres", "-q", "-d", TEST_DB_NAME],
        input=dump.stdout, capture_output=True,
    )
    if load.returncode != 0:
        return _provision_failed(
            f"loading the dump of '{source}' into '{TEST_DB_NAME}' failed: "
            f"{(load.stderr or b'').decode('utf-8', 'replace').strip() or 'no output'}; {hint}"
        )
    check = _docker_psql("-d", TEST_DB_NAME, "-Atc", "SELECT to_regclass('public.players') IS NOT NULL")
    if check.returncode != 0 or (check.stdout or b"").strip() != b"t":
        return _provision_failed(
            f"the clone of '{source}' into '{TEST_DB_NAME}' has no players table, so the dump did not "
            f"copy a schema; {hint}"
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
