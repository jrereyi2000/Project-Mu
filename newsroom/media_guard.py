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

**Nothing was bounded.** Every Gemini/OpenCode Go client in the media path is built without
`http_options.timeout`, which google-genai hands to httpx as `timeout=None` — no timeout at all. A stalled
response blocks its worker thread for ever, and a call's `llm_usage` row is written only once it returns, so a
stalled call looks exactly like the P8-17 run: no log line, no usage row, no end. `http_options()` gives those
clients a per-request timeout (`MU_MEDIA_CALL_TIMEOUT_S`, default 300 s), so a stalled call raises, the worker
reports it, and the slate carries on. `db_connect_kwargs()` bounds a connection attempt the same way, and
`db_lock_timeout_options()` turns a row-lock wait into an error that names the timeout instead of a silent hang.

These guards are hardening, not a diagnosis: the P8-17 run cannot be reproduced offline. What the next live run
does is name the stage that was silent — the heartbeat says where it is, and the timeout says which call or lock
gave up.
"""
import os
import sys
import threading
import time

HEARTBEAT_ENV = "MU_MEDIA_HEARTBEAT_S"
CALL_TIMEOUT_ENV = "MU_MEDIA_CALL_TIMEOUT_S"
CONNECT_TIMEOUT_ENV = "MU_MEDIA_DB_CONNECT_TIMEOUT_S"
LOCK_TIMEOUT_ENV = "MU_MEDIA_DB_LOCK_TIMEOUT_S"

DEFAULT_HEARTBEAT_S = 60.0        # the longest a weekly run's log may be silent while a media stage is working
DEFAULT_CALL_TIMEOUT_S = 300.0    # one model request; an article answer with tools is tens of seconds
DEFAULT_CONNECT_TIMEOUT_S = 30.0  # one database connection attempt
DEFAULT_LOCK_TIMEOUT_S = 120.0    # one row/table lock acquisition; a longer wait is an anomaly worth failing on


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


def call_timeout_seconds() -> float:
    return _seconds(CALL_TIMEOUT_ENV, DEFAULT_CALL_TIMEOUT_S, 1.0)


def call_timeout_ms() -> int:
    """`HttpOptions.timeout`, which google-genai takes in milliseconds."""
    return int(call_timeout_seconds() * 1000)


def connect_timeout_seconds() -> float:
    return _seconds(CONNECT_TIMEOUT_ENV, DEFAULT_CONNECT_TIMEOUT_S, 1.0)


def lock_timeout_seconds() -> float:
    return _seconds(LOCK_TIMEOUT_ENV, DEFAULT_LOCK_TIMEOUT_S, 1.0)


def http_options(**extra) -> dict:
    """`http_options=` for a media-step `genai.Client`: the per-request timeout plus whatever the caller sets."""
    return {"timeout": call_timeout_ms(), **extra}


def gemini_client(api_key: str | None = None, **extra):
    """A Gemini client for the media step, with the per-request timeout. Same key, same endpoint as before."""
    from google import genai
    return genai.Client(api_key=api_key, http_options=http_options(**extra))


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
            self.beat_once()

    def __enter__(self):
        self._thread = threading.Thread(target=self._loop, name="media-heartbeat", daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
        return False
