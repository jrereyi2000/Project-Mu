"""Chained driver captures: one call for a whole segment, 30 s bursts underneath.

The driver's `record` writes a JPEG burst of the Madden client area (`win_agent record`, WSL side
`win.call`). Its real unit is a short burst — a process that holds the window for one segment —
and a segment worth inspecting can be far longer than one burst: Madden's halftime show alone runs
over three minutes (measured 2026-11-13: the studio report was still running 180 s in).

So a long capture here is a *chain*: back-to-back bursts into `<dir>/b000`, `<dir>/b001`, …, every
frame kept in order, and a failed burst reported with the frames already written instead of losing
the segment. `MAX_TOTAL_S` (600 s, JRs call 2026-11-13) is the ceiling a single capture may ask
for; `BURST_S` (30 s) is what one driver process is asked to hold.

    result = capture(Path("run/clips"), seconds=600, fps=5, width=960)
    # {"seconds": 600, "asked": 600, "bursts": 20, "frames": 3000, "dir": ..., "error": None}

`call` is injectable so the chain is testable without a PC (`tests/test_madden_pilot_capture.py`),
and `should_stop` lets a caller cut a long capture early (a screen that says the segment is over)
without losing what it already has.
"""
from __future__ import annotations

import math
import re
import time
from pathlib import Path
from typing import Callable

from tools.madden_pilot import win

BURST_S = 30                       # one driver process holds the window this long
MAX_TOTAL_S = win.MAX_RECORD_S     # 600 s: the ceiling one capture may ask for
DEFAULT_FPS = 5                    # 5 fps is what the mod-check clips use (spike-record)
DEFAULT_WIDTH = 960                # the driver's SMALL_WIDTH
TITLE = "Madden NFL 27"

_BURST_NAME = re.compile(r"b\d+")


def _burst_dirs(directory: str | Path) -> list[Path]:
    """The `bNNN` burst directories under `directory`, in numeric order (`b9` before `b10`)."""
    root = Path(directory)
    if not root.is_dir():
        return []
    bursts = [p for p in root.iterdir() if p.is_dir() and _BURST_NAME.fullmatch(p.name)]
    return sorted(bursts, key=lambda p: int(p.name[1:]))


def used(directory: str | Path) -> list[Path]:
    """The `bNNN` bursts already under `directory`, so a caller can refuse an occupied capture dir.

    Public name for the occupied-directory check (capture recheck N1): `watch_game` must refuse
    `--record-seconds` before driving the PC route when `run_dir/clips` already holds a capture,
    because the old run's frames would otherwise be read after a long wait instead of the job
    refusing up front.
    """
    return _burst_dirs(directory)


def _whole_seconds(seconds: float, name: str = "seconds") -> int:
    """A whole second count in 1..MAX_TOTAL_S, or ValueError naming the rule.

    The driver refuses a span below 1 s, so a fractional request (`30.5`, `30.0004`) is refused
    here rather than chained into a burst `win_agent record` would reject (audit M-1272 F2). JR's
    Q1-2 (integer-only vs folding a remainder) is open; this takes the refuse side.
    """
    if isinstance(seconds, bool):
        raise ValueError(f"{name} must be a whole number of seconds 1..{MAX_TOTAL_S}, not {seconds!r}")
    try:
        value = float(seconds)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a whole number of seconds 1..{MAX_TOTAL_S}, not {seconds!r}") from None
    if not math.isfinite(value) or not 1 <= value <= MAX_TOTAL_S:
        raise ValueError(f"{name} must be 1..{MAX_TOTAL_S} seconds, not {seconds!r}")
    if value != int(value):
        raise ValueError(f"{name} must be a whole number of seconds 1..{MAX_TOTAL_S}, not {seconds!r}")
    return int(value)


def _burst_seconds(burst_s: float) -> float:
    """A burst length in 1..MAX_TOTAL_S, or ValueError naming the rule."""
    if isinstance(burst_s, bool):
        raise ValueError(f"burst_s must be 1..{MAX_TOTAL_S} seconds, not {burst_s!r}")
    try:
        value = float(burst_s)
    except (TypeError, ValueError):
        raise ValueError(f"burst_s must be 1..{MAX_TOTAL_S} seconds, not {burst_s!r}") from None
    if not math.isfinite(value) or not 1 <= value <= MAX_TOTAL_S:
        raise ValueError(f"burst_s must be 1..{MAX_TOTAL_S} seconds, not {burst_s!r}")
    return value


def frames(directory: str | Path) -> list[Path]:
    """Every frame of a capture in time order: burst by burst, then by frame index."""
    out: list[Path] = []
    for burst in _burst_dirs(directory):
        out.extend(sorted(burst.glob("frame_*.jpg")))
    return out


def plan(seconds: float, burst_s: float = BURST_S) -> list[float]:
    """Split `seconds` into burst lengths (each 1..BURST_S, the remainder last).

    Whole seconds stay ints so the driver's `--seconds` reads `15`, not `15.0` (its parser takes
    a float either way, but the command line is what a receipt quotes). A split whose last span
    would fall below the driver's 1 s floor is refused, not folded into the burst before it.
    """
    total = _whole_seconds(seconds)
    burst = _burst_seconds(burst_s)
    left = float(total)
    spans: list[float] = []
    while left > 1e-9:
        take = min(burst, left)
        whole = round(take)
        spans.append(whole if abs(take - whole) < 1e-9 else round(take, 3))
        left -= take
    if spans and spans[-1] < 1:
        raise ValueError(f"seconds={total} and burst_s={burst_s!r} leave a burst of "
                         f"{spans[-1]} s; every burst must be at least 1 s")
    return spans


def capture(directory: str | Path, seconds: float, fps: int = DEFAULT_FPS,
            width: int = DEFAULT_WIDTH, burst_s: float = BURST_S,
            call: Callable[[list[str]], dict] | None = None, title: str = TITLE,
            on_burst: Callable[[int, dict], None] | None = None,
            should_stop: Callable[[int], bool] | None = None) -> dict:
    """Record `seconds` of the client area as a chain of bursts into `directory`.

    Refuses a length outside 1..`MAX_TOTAL_S` and an fps outside 1..`win`'s driver cap, so a typo
    cannot ask for an hour of frames. `seconds` must be a whole second count and `directory` must
    not already hold capture bursts: a rerun into a used directory would silently mix two runs
    (audit M-1272 F3), so it is refused and the earlier capture is left intact. A burst that raises
    `win.WinError` ends the capture with `error` set and every frame written so far kept — a
    capture is evidence, so a partial one is still returned rather than thrown away.
    """
    total = _whole_seconds(seconds)
    fps = int(fps)
    if not 1 <= fps <= 10:
        raise ValueError(f"fps must be 1..10, not {fps!r}")
    spans = plan(total, burst_s)
    driver = call or win.call
    root = Path(directory)
    root.mkdir(parents=True, exist_ok=True)
    if _burst_dirs(root):
        raise FileExistsError(f"{root} already holds capture bursts; use a fresh directory")
    bursts = 0
    recorded = 0.0
    error: str | None = None
    for index, span in enumerate(spans):
        if should_stop is not None and should_stop(index):
            break
        out = root / f"b{index:03d}"
        try:
            result = driver(["record", "--title", title, "--dir", str(out),
                             "--seconds", str(span), "--fps", str(fps), "--width", str(width)])
        except Exception as exc:                       # noqa: BLE001 - keep the frames, report it
            error = f"{type(exc).__name__}: {exc}"
            break
        bursts += 1
        recorded += span
        if on_burst is not None:
            on_burst(index, result)
    found = frames(root)
    return {"seconds": round(recorded, 3), "asked": total, "bursts": bursts,
            "fps": fps, "width": width, "dir": str(root), "frames": len(found),
            "first": str(found[0]) if found else None,
            "last": str(found[-1]) if found else None, "error": error}


def newest_burst(directory: str | Path) -> Path | None:
    """The last burst directory of a capture (the one being written), or None."""
    bursts = _burst_dirs(directory)
    return bursts[-1] if bursts else None


def wait_for_frames(directory: str | Path, at_least: int = 1, timeout: float = 30.0,
                    poll: float = 0.5) -> int:
    """Block until a capture directory holds `at_least` frames (or `timeout`); return the count.

    The recorder and the thing it records are two processes, so a caller that starts a capture in
    the background needs "is it writing yet?" without guessing a sleep.
    """
    end = time.monotonic() + timeout
    count = 0
    while time.monotonic() < end:
        count = len(frames(directory))
        if count >= at_least:
            return count
        time.sleep(poll)
    return count


def total_bytes(directory: str | Path) -> int:
    """Bytes a capture occupies (JR: captures are temporary and deleted at session end)."""
    return sum(p.stat().st_size for p in frames(directory))
