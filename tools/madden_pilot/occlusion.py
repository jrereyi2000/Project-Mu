"""Pure window-occlusion overlap helpers for the agentic Madden pilot (PILOT_AGENTIC_PLAN §2.3).

``navigate.covering_window`` answers one question: is a foreign window covering at least half of
Madden's client area (the full-cover refusal)? This module answers the diagnostic question
beside it: *which* foreign windows overlap the game, by how much, and do they cut the OCR word
boxes or the mode rail (the M-4901 partial-console case)?

Everything here is pure geometry over the driver's ``windows`` list (topmost first, as
``win_agent.list_windows`` returns it). It never presses a key and never authorizes one:
``foreign_overlaps`` and ``ocr_box_overlaps`` are diagnostics for ``Observation.partial_covers``
and stop text only. The full-cover refusal remains ``navigate.covering_window``.

The skip rules match ``navigate.covering_window``: the game's own process, minimised windows,
and (unless ``ignore_styles=False``) windows with ``WS_DISABLED`` or ``WS_EX_TRANSPARENT``
(a click-through overlay such as NVIDIA's cannot receive a press and does not replace Madden's
picture). Windows listed after the game window are behind it and cover nothing.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

GAME_EXE = "madden27.exe"
GAME_TITLE = "Madden NFL 27"

# Same style flags as navigate.WS_DISABLED / navigate.WS_EX_TRANSPARENT.
WS_DISABLED = 0x08000000
WS_EX_TRANSPARENT = 0x00000020
COVER_IGNORED_STYLES = ((WS_DISABLED, "style"), (WS_EX_TRANSPARENT, "exstyle"))


@dataclass(frozen=True)
class Overlap:
    title: str
    exe: str | None
    pid: int | None
    rect: tuple[int, int, int, int]
    overlap_px: int
    fraction: float
    hits: tuple[str, ...]


def _rect(values: Any) -> tuple[float, float, float, float] | None:
    """A ``[x, y, w, h]`` rect as floats, or None when malformed/empty."""
    try:
        if isinstance(values, dict):
            values = [values.get("x"), values.get("y"), values.get("w"), values.get("h")]
        x, y, w, h = (float(v) for v in list(values)[:4])
    except (TypeError, ValueError):
        return None
    if w <= 0 or h <= 0:
        return None
    return x, y, w, h


def _intersection(a: tuple[float, float, float, float],
                  b: tuple[float, float, float, float]) -> tuple[float, float, float, float] | None:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    left, top = max(ax, bx), max(ay, by)
    right, bottom = min(ax + aw, bx + bw), min(ay + ah, by + bh)
    if right <= left or bottom <= top:
        return None
    return left, top, right - left, bottom - top


def _area(rect: tuple[float, float, float, float] | None) -> float:
    return 0.0 if rect is None else rect[2] * rect[3]


def _style_flag(window: dict, name: str) -> int:
    value = window.get(name)
    try:
        return int(str(value), 16) if isinstance(value, str) else int(value or 0)
    except (TypeError, ValueError):
        return 0


def _not_drawn_over_the_game(window: dict) -> bool:
    return any(_style_flag(window, attr) & flag for flag, attr in COVER_IGNORED_STYLES)


def _game_index(rows: list[dict], game_rect: tuple[float, float, float, float]) -> int | None:
    for index, window in enumerate(rows):
        if str(window.get("exe") or "").lower() == GAME_EXE:
            return index
    for index, window in enumerate(rows):
        title = str(window.get("title") or "").lower()
        if GAME_TITLE.lower() in title:
            return index
    # No game entry in the list: fall back to a window whose rect is the game rect.
    for index, window in enumerate(rows):
        rect = _rect(window.get("rect"))
        if rect is not None and all(abs(a - b) < 1.0 for a, b in zip(rect, game_rect)):
            return index
    return None


def foreign_overlaps(windows: Iterable[dict] | None,
                     game_rect: Any,
                     *,
                     regions: dict | None = None,
                     min_px: int = 400,
                     ignore_styles: bool = True) -> list[Overlap]:
    """Foreign windows drawn over ``game_rect`` with at least ``min_px`` of overlap.

    ``windows`` is the driver's topmost-first list; only entries *before* the game window are
    drawn above it. Each returned :class:`Overlap` names the window and its client overlap.
    ``hits`` is the subset of ``("ocr", "rail", "client")`` that also intersects the supplied
    ``regions`` (``{"ocr": [[x,y,w,h], ...], "rail": [x0,y0,x1,y1]}``); every returned window
    has ``"client"`` because it overlaps the game client area.

    Pure diagnostics: never authorizes a press.
    """
    rows = [w for w in (windows or []) if isinstance(w, dict)]
    game = _rect(game_rect)
    if not rows or game is None:
        return []
    game_area = _area(game)
    if game_area <= 0:
        return []
    index = _game_index(rows, game)
    above = rows[:index] if index is not None else rows
    game_window = rows[index] if index is not None else {}
    game_pid = game_window.get("pid")

    region_rects: dict[str, list[tuple[float, float, float, float]]] = {}
    if isinstance(regions, dict):
        for name, value in regions.items():
            boxes: list[tuple[float, float, float, float]] = []
            if name == "ocr":
                for item in value or []:
                    rect = _rect(item)
                    if rect is not None:
                        boxes.append(rect)
            else:
                rect = _rect(value)
                if rect is not None:
                    boxes.append(rect)
            if boxes:
                region_rects[str(name)] = boxes

    out: list[Overlap] = []
    for window in above:
        if window.get("minimized"):
            continue
        if ignore_styles and _not_drawn_over_the_game(window):
            continue
        if game_pid is not None and window.get("pid") == game_pid:
            continue
        rect = _rect(window.get("rect"))
        if rect is None:
            continue
        overlap = _intersection(game, rect)
        overlap_px = _area(overlap)
        if overlap_px < max(0, int(min_px)):
            continue
        hits = ["client"]
        for name, boxes in region_rects.items():
            if any(_area(_intersection(rect, box)) > 0 for box in boxes):
                hits.append(name)
        raw_rect = window.get("rect") or []
        try:
            rect_tuple = tuple(int(round(float(v))) for v in list(raw_rect)[:4])
        except (TypeError, ValueError):
            rect_tuple = (0, 0, 0, 0)
        if len(rect_tuple) != 4:
            rect_tuple = (0, 0, 0, 0)
        out.append(Overlap(
            title=str(window.get("title") or "(untitled window)"),
            exe=window.get("exe"),
            pid=window.get("pid"),
            rect=rect_tuple,                                    # type: ignore[arg-type]
            overlap_px=int(round(overlap_px)),
            fraction=round(overlap_px / game_area, 4),
            hits=tuple(hits),
        ))
    return out


def ocr_box_overlaps(windows: Iterable[dict] | None,
                     words: Iterable[Any] | None,
                     frame_size: Any,
                     game_rect: Any) -> list[Overlap]:
    """Foreign windows whose rect intersects any OCR word box on the frame.

    ``words`` is the frame's OCR words (dicts carrying ``"box"``; plain rects are accepted too).
    ``frame_size`` is the frame dimensions (kept for callers/diagnostics; word boxes are already
    in frame/game coordinates). Only windows that hit at least one OCR box are returned, each
    with ``"ocr"`` (and ``"client"``) in ``hits``. Pure diagnostics; never authorizes a press.
    """
    boxes: list[list[float]] = []
    for word in words or []:
        box = word.get("box") if isinstance(word, dict) else word
        rect = _rect(box)
        if rect is not None:
            boxes.append(list(rect))
    if not boxes:
        return []
    overlaps = foreign_overlaps(windows, game_rect, regions={"ocr": boxes},
                                min_px=1, ignore_styles=True)
    return [entry for entry in overlaps if "ocr" in entry.hits]


def partial_covers(windows: Iterable[dict] | None,
                   game_rect: Any,
                   words: Iterable[Any] | None = None,
                   frame_size: Any = None,
                   *,
                   regions: dict | None = None,
                   min_px: int = 400,
                   ignore_styles: bool = True) -> list[dict]:
    """``Observation.partial_covers`` rows: dicts naming each partial foreign overlap.

    A window covering the whole client area (``fraction >= 0.5``) is the full-cover case
    ``navigate.covering_window`` refuses; it is included here as the same geometry so a caller
    has one list, marked with ``"full": true`` when its fraction reaches 0.5. The rows are plain
    JSON-friendly dicts (title/exe/pid/rect/overlap_px/overlap_fraction/hits).
    """
    extra_regions = dict(regions or {})
    if words is not None:
        boxes = [list(word.get("box") if isinstance(word, dict) else word)
                 for word in words
                 if _rect(word.get("box") if isinstance(word, dict) else word) is not None]
        if boxes:
            extra_regions["ocr"] = boxes
    rows = foreign_overlaps(windows, game_rect, regions=extra_regions, min_px=min_px,
                            ignore_styles=ignore_styles)
    out = []
    for entry in rows:
        out.append({
            "title": entry.title,
            "exe": entry.exe,
            "pid": entry.pid,
            "rect": list(entry.rect),
            "overlap_px": entry.overlap_px,
            "overlap_fraction": entry.fraction,
            "fraction": entry.fraction,
            "hits": list(entry.hits),
            "full": entry.fraction >= 0.5,
        })
    return out
