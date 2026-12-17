"""Evidence-scored observation layer for the agentic Madden pilot (PILOT_AGENTIC_PLAN §2.2).

Pure read-only view over one frame + the pilot's state. It never presses a key, never changes
the catalog's classification and adds no live behaviour with ``MU_PILOT_AGENT=off``:

* :class:`Candidate` / :class:`HeaderRead` / :class:`Observation` are the typed data model.
* :func:`observe.header_report` wraps the existing deterministic header rules
  (``jobs.read_header`` plus ``header_band.header_ink``/``header_dim``) into a proof-tagged
  reading: ``proved`` only when the hard rules proved year/week, ``unproven`` when a WEEK
  header lacks a digit/year, ``none`` when no header is on screen.
* :func:`screens.match_report` (in ``screens.py``, additive) scores every screen's evidence.
* :func:`build` assembles an :class:`Observation` from the pilot/frame without mutating them.
* :func:`candidate_for_unknown` returns display/diagnosis candidates only; a candidate below
  the 0.85 score threshold (or with a ``none``-word conflict) must never authorize a confirm.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tools.madden_pilot import header_band, occlusion, screens

UNKNOWN = screens.UNKNOWN


@dataclass(frozen=True)
class Candidate:
    screen: str
    score: float
    matched: tuple[str, ...]
    missing: tuple[str, ...]
    source: str                    # "primary" | "also" | "unknown_signature"

    def as_dict(self) -> dict:
        return {"screen": self.screen, "score": self.score, "matched": list(self.matched),
                "missing": list(self.missing), "source": self.source}


@dataclass(frozen=True)
class HeaderRead:
    year: int | None
    week: int | None
    phase: str | None
    proof: str                     # "proved" | "unproven" | "none"
    ink: int | None
    dim: bool
    source: str                    # "ocr" | "band" | "glued" | "carried" | "none"

    def as_dict(self) -> dict:
        return {"year": self.year, "week": self.week, "phase": self.phase,
                "proof": self.proof, "ink": self.ink, "dim": self.dim,
                "source": self.source}


_EMPTY_HEADER = HeaderRead(None, None, None, "none", None, False, "none")


@dataclass(frozen=True)
class Observation:
    step: int = 0
    frame_id: str = ""
    png: str | None = None
    screen: str = UNKNOWN
    candidates: tuple[Candidate, ...] = ()
    known_unknown: str | None = None
    highlight: str | None = None
    header: HeaderRead = _EMPTY_HEADER
    cover: dict | None = None
    partial_covers: tuple[dict, ...] = ()
    expected: tuple[str, ...] = ()
    timing_ms: dict = field(default_factory=dict)
    model: dict | None = None

    def as_dict(self) -> dict:
        return {
            "step": self.step, "frame_id": self.frame_id, "png": self.png,
            "screen": self.screen,
            "candidates": [c.as_dict() if hasattr(c, "as_dict") else dict(c)
                           for c in self.candidates],
            "known_unknown": self.known_unknown, "highlight": self.highlight,
            "header": self.header.as_dict() if hasattr(self.header, "as_dict") else dict(self.header),
            "cover": self.cover,
            "partial_covers": [dict(p) for p in self.partial_covers],
            "expected": list(self.expected), "timing_ms": dict(self.timing_ms),
            "model": self.model,
        }


_HEADER_OCR_DIGIT = re.compile(r"\b20\d\d\b.*\bWEEK\b\s*[0-9IL|!O]{1,2}\b")


def _header_source(frame, read: dict | None) -> str:
    if read is None:
        return "none"
    try:
        if header_band.read_glued_header(frame) is not None:
            return "glued"
    except Exception:                         # noqa: BLE001 - diagnostics never fail a read
        pass
    try:
        if header_band.read_carried_header(frame) is not None:
            return "carried"
    except Exception:                         # noqa: BLE001
        pass
    for line in getattr(frame, "lines", ()) or ():
        if _HEADER_OCR_DIGIT.search(str(line).upper()):
            return "ocr"
    if read.get("phase") != "WEEK" or read.get("week") is not None:
        # The band path fills a week the OCR line dropped; a non-week phase comes from OCR.
        return "ocr" if read.get("week") is None and read.get("phase") != "WEEK" else "band"
    return "band"


def header_report(frame) -> HeaderRead:
    """The frame's header reading with proof/ink/dim/source tags.

    Calls the unchanged deterministic ``jobs.read_header`` (imported lazily so this pure
    module does not load the jobs machinery at import time). Never raises on a frame without
    a PNG or without OCR text.
    """
    if frame is None:
        return _EMPTY_HEADER
    try:
        ink_raw = header_band.header_ink(frame)
    except Exception:                         # noqa: BLE001
        ink_raw = None
    try:
        ink = None if ink_raw is None else int(round(float(ink_raw)))
    except (TypeError, ValueError):
        ink = None
    try:
        dim = bool(header_band.header_dim(frame))
    except Exception:                         # noqa: BLE001
        dim = bool(ink is not None and ink < header_band.INK)
    try:
        from tools.madden_pilot import jobs
        read = jobs.read_header(frame)
    except Exception:                         # noqa: BLE001
        read = None
    if not isinstance(read, dict):
        return HeaderRead(None, None, None, "none", ink, dim, "none")
    year = read.get("year")
    week = read.get("week")
    phase = read.get("phase")
    try:
        year = None if year is None else int(year)
    except (TypeError, ValueError):
        year = None
    try:
        week = None if week is None else int(week)
    except (TypeError, ValueError):
        week = None
    if phase == "WEEK":
        proved = year is not None and week is not None
    else:
        proved = bool(phase)
    proof = "proved" if proved else "unproven"
    return HeaderRead(year=year, week=week, phase=phase, proof=proof, ink=ink, dim=dim,
                      source=_header_source(frame, read))


def candidate_for_unknown(frame, catalog, allowed_screens=None, min_score: float = 0.85):
    """Candidate rows for display/diagnosis on an UNKNOWN frame (never authorize a confirm).

    Only allowed screen names at or above the 0.85 score floor are returned; a candidate with a
    ``none``-word conflict scores 0 in ``screens.match_report`` and is excluded there. This
    function is diagnostic only: the executor still requires the deterministic catalog match and
    every existing guard before any key.
    """
    threshold = max(float(min_score), 0.85)
    allowed = None if allowed_screens is None else {str(s) for s in allowed_screens}
    rows = screens.match_report(frame, catalog)
    out = []
    for candidate in rows:
        if candidate.source == "unknown_signature":
            continue
        if allowed is not None and candidate.screen not in allowed:
            continue
        if candidate.score < threshold:
            continue
        out.append(candidate)
    return out


def _frame_id(pilot, frame, step: int | None) -> tuple[str, int]:
    step_value = step if step is not None else getattr(pilot, "step", 0)
    try:
        step_value = int(step_value or 0)
    except (TypeError, ValueError):
        step_value = 0
    run_dir = getattr(pilot, "run_dir", None)
    run_name = str(run_dir) if run_dir is not None else "run"
    digest = (getattr(frame, "hash", None) or getattr(frame, "digest", None)
              or getattr(pilot, "last_digest", None) or "")
    digest = str(digest)[:8]
    return f"{run_name}:{step_value}:{digest}", step_value


def _windows_for(pilot) -> tuple[list[dict], list | None]:
    if pilot is None:
        return [], None
    driver = getattr(pilot, "driver", None)
    call = getattr(driver, "call", None)
    if call is None:
        return [], None
    try:
        out = call(["windows"])
    except Exception:                         # noqa: BLE001 - a probe never fails an observation
        return [], None
    if not isinstance(out, dict) or out.get("ok") is False:
        return [], None
    windows = [w for w in (out.get("windows") or []) if isinstance(w, dict)]
    return windows, None


def _game_rect(pilot, windows: list[dict], cover: dict | None):
    if cover and cover.get("game_rect"):
        return list(cover["game_rect"])
    title = str(getattr(pilot, "title", "Madden NFL 27") or "").lower()
    for window in windows:
        if str(window.get("exe") or "").lower() == occlusion.GAME_EXE:
            rect = window.get("rect")
            if rect:
                return list(rect)
    for window in windows:
        if title and title in str(window.get("title") or "").lower() and window.get("rect"):
            return list(window["rect"])
    return None


def build(pilot, frame, screen=None, *, expected: Any = None, catalog: dict | None = None,
          candidates: Any = None, highlight: str | None = None,
          header: HeaderRead | None = None, cover: Any = None,
          partial_covers: Any = None, timing_ms: dict | None = None,
          model: dict | None = None, step: int | None = None,
          known_unknown: Any = None, windows: list[dict] | None = None) -> Observation:
    """Build an :class:`Observation` from the pilot and a frame (pure read, no press)."""
    cat = catalog if catalog is not None else getattr(pilot, "catalog", None)
    if cat is None:
        cat = screens.load_catalog()
    screen_name = screen if screen is not None else getattr(pilot, "screen", None)
    screen_name = UNKNOWN if screen_name is None else str(screen_name)
    frame_id, step_value = _frame_id(pilot, frame, step)

    if candidates is None:
        if cat is not None and frame is not None:
            candidates = screens.match_report(frame, cat)
        else:
            candidates = ()
    candidate_tuple = tuple(
        item if isinstance(item, Candidate) else Candidate(**item)
        if isinstance(item, dict) else item for item in candidates)

    if known_unknown is None:
        if screen_name == UNKNOWN and cat is not None and frame is not None:
            try:
                known_unknown, _entry = screens.unknown_signature(frame, cat)
            except Exception:                 # noqa: BLE001
                known_unknown = None
        else:
            known_unknown = None
    elif known_unknown is True:
        try:
            known_unknown, _entry = screens.unknown_signature(frame, cat)
        except Exception:                     # noqa: BLE001
            known_unknown = None

    if highlight is None and screen_name != UNKNOWN and pilot is not None:
        highlighted = getattr(pilot, "highlighted", None)
        if callable(highlighted):
            try:
                highlight = highlighted(frame=frame, screen=screen_name)
            except Exception:                 # noqa: BLE001 - reading never fails observation
                highlight = None

    header_read = header if header is not None else header_report(frame)

    if cover is None and pilot is not None:
        probe = getattr(pilot, "covered", None)
        if callable(probe):
            try:
                cover = probe()
            except Exception:                 # noqa: BLE001
                cover = None

    windows_list = windows
    if windows_list is None:
        windows_list, _ = _windows_for(pilot)
    game_rect = _game_rect(pilot, windows_list, cover if isinstance(cover, dict) else None)
    if partial_covers is None:
        if windows_list and game_rect:
            try:
                partial_covers = occlusion.partial_covers(
                    windows_list, game_rect, getattr(frame, "words", None) if frame else None,
                    getattr(frame, "size", None) if frame else None)
            except Exception:                 # noqa: BLE001
                partial_covers = ()
        else:
            partial_covers = ()
    partial_tuple = tuple(dict(item) if isinstance(item, dict) else item
                          for item in (partial_covers or ()))

    if expected is None:
        expected = getattr(pilot, "expected", ()) or ()
    if isinstance(expected, str):
        expected = (expected,)
    expected_tuple = tuple(str(item) for item in expected)

    if timing_ms is None:
        timing_ms = (getattr(frame, "timing_ms", None) or getattr(pilot, "timing_ms", None) or {})
        if not timing_ms and isinstance(cover, dict):
            timing_ms = {}

    png = getattr(frame, "png", None) if frame is not None else None
    if png is None and pilot is not None:
        png = getattr(pilot, "last_png", None)

    return Observation(
        step=step_value, frame_id=frame_id, png=None if png is None else str(png),
        screen=screen_name, candidates=candidate_tuple,
        known_unknown=known_unknown, highlight=highlight,
        header=header_read, cover=dict(cover) if isinstance(cover, dict) else cover,
        partial_covers=partial_tuple, expected=expected_tuple,
        timing_ms=dict(timing_ms or {}), model=model,
    )
