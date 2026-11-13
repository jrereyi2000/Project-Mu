"""Observability and timeout guards for the weekly media (newsroom) step (P8-17).

On 2026-11-12 a live weekly run reached `Step 8: newsroom articles`, then printed nothing for twelve minutes,
wrote no `llm_usage` row, and was killed at 21 min 28 s (`docs/CLOSE_OUT_CHECKLIST.md` P8-17). Two properties of
the media step made that possible; this module fixes both without touching model routing, prompt content,
article logic or the order of the weekly steps.

**Progress was invisible.** `run_weekly_swarm` and the desks under it report progress with bare `print()`, and
Python block-buffers `print()` whenever stdout is a pipe or a file — which it is for the weekly ingest child,
whose stdout is the parent's redirected log (`pipeline/watch_save.run_ingest` inherits it). Every progress line
of the media step therefore sat in an 8 KB buffer, and the SIGTERM that ended the run discarded it.
`line_buffer_stdout()` makes stdout line-buffered so the lines already in the code land in the run's log, and
`Heartbeat` prints the stage it is in every minute whatever the code underneath is doing.

**Nothing was bounded.** Every Gemini/OpenCode Go client in the media path was built without
`http_options.timeout`, which google-genai hands to httpx as `timeout=None` — no timeout at all. A stalled
response blocks its worker thread for ever, and a call's `llm_usage` row is written only once it returns, so a
stalled call looks exactly like the P8-17 run: no log line, no usage row, no end. `http_options()` gives those
clients a per-request timeout (`MU_MEDIA_CALL_TIMEOUT_S`, default 300 s), so a stalled call raises, the worker
reports it, and the slate carries on. The same value reaches the clients the media step does *not* build:
`engines.llm_provider.call_gemini` now times its own client with it (`engines.llm_provider.call_timeout_ms`),
which is the client a Gemini writer's takes extraction and every Ollama→Gemini fallback use. The bound is one
HTTP request, not one article: an article allowed 50 automatic tool calls can still run for hours of
answering-but-slow responses, and the heartbeat is what makes that visible.

`bounded_db_environment()` bounds every database connection the run opens — not only the five that pass
`db_connect_kwargs()`, and not only the advisory-lock connection, which never waits on a lock. libpq reads
`PGCONNECT_TIMEOUT` and `PGOPTIONS` at connect time on any thread, so the dispatcher's article workers,
`db_tools`, `fantasy_tools`, `social_publish` and `DatabaseHandler` are covered too; both values are restored
when the run returns. `db_connect_kwargs()` keeps bounding a connect where a caller builds its own connection.

The database guard is process-wide, not per-thread: every connection any thread opens while it is held inherits
these bounds, and two overlapping runs can restore out of order and leave the last value set after both return.
That cannot happen on the live path, where `pipeline.watch_save --ingest` runs the media step as its only work;
in a long-lived host such as `pipeline/main.py`, which runs the swarm on a background thread, it can, and the
bounds it leaves are benign (a shorter connect timeout and a finite lock timeout).

These guards are hardening, not a diagnosis: the P8-17 run cannot be reproduced offline. What the next live run
does is name the stage that was silent — the heartbeat says where it is, and the timeout says which call or lock
gave up.
"""
import contextlib
import os
import re
import sys
import threading
import time

from engines.llm_provider import (
    CALL_TIMEOUT_ENV,
    DEFAULT_CALL_TIMEOUT_S,
    GO_LIMIT_MARKERS,
    RATE_LIMIT_WORDS,
    call_timeout_ms,
    call_timeout_seconds,
)

HEARTBEAT_ENV = "MU_MEDIA_HEARTBEAT_S"
CONNECT_TIMEOUT_ENV = "MU_MEDIA_DB_CONNECT_TIMEOUT_S"
LOCK_TIMEOUT_ENV = "MU_MEDIA_DB_LOCK_TIMEOUT_S"
RETRY_ATTEMPTS_ENV = "MU_MEDIA_RETRY_ATTEMPTS"

DEFAULT_HEARTBEAT_S = 60.0        # the longest a weekly run's log may be silent while a media stage is working
DEFAULT_CONNECT_TIMEOUT_S = 30.0  # one database connection attempt
DEFAULT_LOCK_TIMEOUT_S = 120.0    # one row/table lock acquisition; a longer wait is an anomaly worth failing on
DEFAULT_RETRY_ATTEMPTS = 4        # google-genai's HttpRetryOptions default (3 retries); 1 turns retries off

# The status codes a media-step client retries. A 429 is a rate limit and a 5xx a transient server error,
# so each is worth a bounded backoff; a 4xx like 400 is a malformed request and never retried.
RETRY_HTTP_STATUS_CODES = [429, 500, 502, 503, 504]


def _seconds(name: str, default: float, minimum: float) -> float:
    """A positive number of seconds from `name`, or `default`. A malformed value is the default, never a crash."""
    raw = os.environ.get(name)
    try:
        value = float(raw) if raw not in (None, "") else float(default)
    except (TypeError, ValueError):
        value = float(default)
    if value != value or value < minimum:            # NaN or too small
        return float(default)
    return value


def heartbeat_seconds() -> float:
    return _seconds(HEARTBEAT_ENV, DEFAULT_HEARTBEAT_S, 0.05)


def connect_timeout_seconds() -> float:
    return _seconds(CONNECT_TIMEOUT_ENV, DEFAULT_CONNECT_TIMEOUT_S, 1.0)


def lock_timeout_seconds() -> float:
    return _seconds(LOCK_TIMEOUT_ENV, DEFAULT_LOCK_TIMEOUT_S, 1.0)


def retry_attempts() -> int:
    """`MU_MEDIA_RETRY_ATTEMPTS`, an int; a malformed value or unset is the default 4. `=1` turns retries off."""
    raw = os.environ.get(RETRY_ATTEMPTS_ENV)
    try:
        value = int(raw) if raw not in (None, "") else DEFAULT_RETRY_ATTEMPTS
    except (TypeError, ValueError):
        value = DEFAULT_RETRY_ATTEMPTS
    return value


def retry_options():
    """`types.HttpRetryOptions` for a media-step client: 4 attempts on 429/5xx, exponential-jitter backoff.

    The wait is the SDK's `wait_exponential_jitter` only (Spike S1): `Retry-After` is ignored, and the
    SDK also retries `httpx.TimeoutException` and `ConnectError` whatever the status list says, so a stalled
    call costs up to `attempts` x the per-request timeout before it raises.
    """
    from google.genai import types
    return types.HttpRetryOptions(
        attempts=retry_attempts(),
        initial_delay=2.0,
        max_delay=60.0,
        exp_base=2.0,
        jitter=1.0,
        http_status_codes=RETRY_HTTP_STATUS_CODES,
    )


def http_options(**extra) -> dict:
    """`http_options=` for a media-step `genai.Client`: the per-request timeout, the HTTP retry policy,
    plus whatever the caller sets."""
    return {"timeout": call_timeout_ms(), "retry_options": retry_options(), **extra}


def gemini_client(api_key: str | None = None, **extra):
    """A Gemini client for the media step, with the per-request timeout and HTTP retries. Same key, same
    endpoint as before."""
    from google import genai
    return genai.Client(api_key=api_key, http_options=http_options(**extra))


def is_rate_limit_text(text: str) -> bool:
    """True when `text` is a transient per-minute/request rate limit, not the spent Go allowance.

    A 429, `resource_exhausted`, `rate limit` or `too many requests` wording is a transient throttle and is
    worth one more try. But a used-up Go weekly/monthly allowance also answers 429, and retrying it is
    pointless (R3): when the text names the allowance the same way `go_allowance_error` does
    (`engines/llm_provider.py:104-139`, `GO_LIMIT_MARKERS` / `RATE_LIMIT_WORDS`), it is not a rate limit, so
    this returns False and the post keeps the run's usual one-attempt treatment instead of a retry.
    """
    t = (text or "").lower()
    hit = "429" in t or "resource_exhausted" in t or "rate limit" in t or "too many requests" in t
    if not hit:
        return False
    allowance_markers = tuple(m for m in GO_LIMIT_MARKERS if m != "quota") \
        if any(word in t for word in RATE_LIMIT_WORDS) else GO_LIMIT_MARKERS
    return not any(marker in t for marker in allowance_markers)


def model_client(provider: str | None, api_key: str | None = None, label: str = "media"):
    """The client a media-step text call runs on, carrying the per-request timeout.

    The provider decision is the caller's (the same `resolve_provider`/`model_provider` answer the call itself
    will use), so this changes no routing: it only builds the client that decision already chose. A model with no
    client of ours (Ollama, or Gemini without a key) gets None and the call keeps its own path.
    """
    provider = (provider or "").strip().lower()
    if provider == "go":
        from newsroom.tool_loop.go_transport import go_client
        return go_client(label=label)
    if provider == "gemini":
        return gemini_client(api_key)
    return None


def db_connect_kwargs(lock_timeout: bool = False) -> dict:
    """Keyword arguments for a media-step `psycopg.connect`: bounded connect, optionally bounded lock waits.

    libpq's `connect_timeout` defaults to "wait for ever", and a session's `lock_timeout` defaults to 0 (wait for
    ever), so either one can turn one stuck server or one stale row lock into the P8-17 signature.
    """
    kwargs = {"connect_timeout": int(connect_timeout_seconds())}
    if lock_timeout:
        kwargs["options"] = db_lock_timeout_options()
    return kwargs


def db_lock_timeout_options() -> str:
    """The libpq `options` value that sets this session's `lock_timeout`."""
    return f"-c lock_timeout={int(lock_timeout_seconds() * 1000)}"


PG_CONNECT_ENV = "PGCONNECT_TIMEOUT"
PG_OPTIONS_ENV = "PGOPTIONS"


def _pg_options_with_lock_timeout(existing: str | None) -> str:
    """`existing` PGOPTIONS with this run's `lock_timeout` last, so it wins over an earlier one."""
    kept = re.sub(r"-c\s*lock_timeout=\S+", "", existing or "").strip()
    return f"{kept} {db_lock_timeout_options()}".strip()


@contextlib.contextmanager
def bounded_db_environment():
    """Bound every database connection the media run opens, and restore the environment when it returns.

    `db_connect_kwargs()` only reaches the connects that pass it: the weekly run's own two and the summaries'
    two. The article workers (`swarm_dispatcher`), `db_tools`, `fantasy_tools`, `social_publish` and
    `DatabaseHandler` open about eighty more with no timeout, and `lock_timeout` on the advisory-lock connection
    covers a connection that never waits on a lock (P8-17, F2). libpq reads `PGCONNECT_TIMEOUT` and `PGOPTIONS`
    when a connection is opened, on any thread, so setting them here bounds all of those without touching each
    call site. An existing positive `PGCONNECT_TIMEOUT` is kept (the operator's own bound; `0` is replaced,
    because it means wait for ever); an existing `PGOPTIONS` keeps its other settings and gets this run's
    `lock_timeout` appended. Both are restored in a `finally`, because `run_weekly_swarm` can also run inside a
    long-lived process.
    """
    previous = {name: os.environ.get(name) for name in (PG_CONNECT_ENV, PG_OPTIONS_ENV)}
    try:
        existing = previous[PG_CONNECT_ENV]
        try:
            bounded_already = existing not in (None, "") and float(existing) > 0
        except (TypeError, ValueError):
            bounded_already = False
        if not bounded_already:                  # keep an operator's real bound; never keep "0" (wait for ever)
            os.environ[PG_CONNECT_ENV] = str(int(connect_timeout_seconds()))
        os.environ[PG_OPTIONS_ENV] = _pg_options_with_lock_timeout(previous[PG_OPTIONS_ENV])
        yield
    finally:
        for name, value in previous.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def line_buffer_stdout(stream=None) -> bool:
    """Ask stdout to flush on every newline, so a media-step progress line reaches the log immediately.

    Returns True when the stream supports it; a captured or exotic stream simply keeps Python's default, and the
    heartbeat's own prints (which always flush) still cover it.
    """
    target = stream if stream is not None else sys.stdout
    reconfigure = getattr(target, "reconfigure", None)
    if reconfigure is None:
        return False
    try:
        reconfigure(line_buffering=True)
        return True
    except (ValueError, OSError):                    # closed or already-detached stream
        return False


def log(message: str, stream=None) -> None:
    """One flushed `[Newsroom]` line, in the shape the weekly run's other log lines already use."""
    target = stream if stream is not None else sys.stdout
    print(f"[Newsroom] {message}", file=target, flush=True)


class Heartbeat:
    """Prints the stage a long media step is in, and how long it has been there, every `interval` seconds.

    A daemon thread, so it can never keep the process alive; `stage()` also logs the transition immediately, so
    the log names what is running before the first beat. `beats` counts the lines printed, for tests.
    """

    def __init__(self, interval: float | None = None, stream=None):
        self.interval = heartbeat_seconds() if interval is None else max(0.05, float(interval))
        self.stream = stream
        self._stage = "starting"
        self._stage_started = time.monotonic()
        self._stop = threading.Event()
        self._thread = None
        self.beats = 0

    @property
    def stage_name(self) -> str:
        return self._stage

    def elapsed(self) -> float:
        """Seconds spent in the current stage."""
        return time.monotonic() - self._stage_started

    def stage(self, name: str) -> None:
        self._stage = name
        self._stage_started = time.monotonic()
        log(f"stage: {name}", self.stream)

    def beat_once(self) -> None:
        self.beats += 1
        log(f"heartbeat: {self._stage} — still running after {self.elapsed():.0f}s", self.stream)

    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                self.beat_once()
            except Exception:            # a full disk or a closed stream ends one beat, never the heartbeat
                pass

    def __enter__(self):
        self._thread = threading.Thread(target=self._loop, name="media-heartbeat", daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
        return False
