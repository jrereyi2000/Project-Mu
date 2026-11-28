"""The `check` crop box: find the head in an in-game `APPEARANCE -> HEAD` frame (plan §2.7).

An in-game capture is the **whole 1080p screen** — the `PLAYER_EDIT_APPEARANCE` page with `HEAD`
selected, a lit 3D close-up on the right and the page's own menu around it. Comparing that frame
with a player's headshot asked ArcFace to match a portrait-plus-torso render against a face crop, so
the cosine measured the framing as much as the likeness (tier-t-capture, board M-1892). This module
turns such a frame into a head crop, and **refuses** anything that is not one, before any scoring
happens: no score is better than a wrong one.

The rule has two halves, both deterministic (no model, no download, no randomness) and both
testable on a still frame:

1. **The page's own chrome.** The selected `HEAD` tile is a near-white rounded plate at a fixed
   screen position, the `PHYSIQUE` row beneath it is the unselected dark plate, and the
   `APPEARANCE` tab in the top strip is the highlighted one. A frame whose chrome does not read
   that way is not this page and is refused (`not_an_appearance_head_frame`). The save-changes /
   discard modal dims all three, so a modal frame is refused too.
2. **A lit head in the render panel.** The character is lit against a dark backdrop, so the head is
   the largest bright region in the upper part of the panel: bright means luma above the panel's
   own median plus `LIT_MARGIN` (the backdrop sets the median, so a dark-skinned player still
   separates), the region must sit wholly above `BLOB_BOTTOM_MAX_SHARE` of the frame height (arms
   and jersey are lower), be roughly as tall as it is wide, and be head-sized. The largest such
   region is the face; the crop box is built from its **width** (which a face-plus-neck blob does
   not inflate) and its top (the forehead, because hair is dark): `PAD_X` half-widths either side,
   `PAD_TOP` of a width above it for hair, `PAD_BOTTOM` of a width below it for the chin and jaw.

Everything is expressed as fractions of the frame, so a 720p capture crops the same as a 1080p one,
and the returned box is in source pixels. `head_crop` reports what it saw (`reason`, `box`, the
measured chrome means and the face blob) so `check` can write it into `qa.csv`.

Measured on `data/facescan/cohorts/buf_12/in_game/_route/08_appearance_head_coker.png` (1920x1080,
the route's one real head frame): face blob 217x224 at (1116, 262), crop box `(1083, 132, 1366,
555)` — 283x423, the head from just above the hair to the chin. The nine other frames of that route
(hub, user-team list, actions, status report, roster, injury list, both save-changes modals) are
refused, which is what the route evidence should say: none of them is a head render.

Offline by construction: Pillow/OpenCV are imported inside the call, so the module imports on a
machine with no imaging stack and the failure is a refusal, not an ImportError.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# --- the page's layout, as fractions of the frame --------------------------------------------------

#: The selected `HEAD` tile's plate (probe sits inside it), and the `PHYSIQUE` row under it.
HEAD_TILE = (0.075, 0.105, 0.28, 0.14)
PHYSIQUE_TILE = (0.075, 0.185, 0.28, 0.22)
#: The highlighted `APPEARANCE` tab in the top strip.
APPEARANCE_TAB = (0.361, 0.009, 0.431, 0.051)
#: The 3D character's panel: right of the left menu column, under the tab strip, over the hints.
RENDER_PANEL = (0.30, 0.06, 0.98, 0.94)

#: The selected tile is near-white; the unselected one is the dark plate (measured 215.8 / 37.2).
HEAD_TILE_MIN_MEAN = 170.0
HEAD_OVER_DARK_ROW_MIN = 100.0
APPEARANCE_TAB_MIN_MEAN = 120.0

#: The frame has to be a 16:9 game capture; the layout fractions assume it.
FRAME_ASPECT = 16.0 / 9.0
FRAME_ASPECT_TOLERANCE = 0.03
MIN_FRAME_WIDTH = 320

# --- the head in the render panel ------------------------------------------------------------------

#: Bright = luma above the panel's own median plus this margin (measured backdrop median 21/255).
LIT_MARGIN = 34.0
#: A face blob smaller than this share of the frame is noise (a HUD portrait is ~0.1%).
MIN_BLOB_SHARE = 0.004
#: A head is about as tall as it is wide; a torso or an arm band is not.
BLOB_ASPECT = (0.5, 1.5)
#: Arms, jersey and the hint bar live below this share of the frame height.
BLOB_BOTTOM_MAX_SHARE = 0.62
#: A head seen with its neck is one blob that can cross the line above by the neck's own height.
#: It is still a head when its top sits in the upper part of the frame and its height is
#: head-scale; a torso's top is at or below the shoulders, and it is taller than a head.
#: (Measured 2026-11-28 on PC-1's `APPEARANCE -> HEAD`: the head-plus-neck blob was 230x377 at
#: (1207,295), bottom 672 against a 670 limit — two pixels over, the only reason it was refused.)
NECK_TOP_MAX_SHARE = 0.45
NECK_HEIGHT_MAX_SHARE = 0.45
#: Direct cap on how far a head-with-neck blob may cross `BLOB_BOTTOM_MAX_SHARE` (Bass's real
#: `152.png` is +0.0022*H, while Bishop's merged shoulder blob in `213.png` hits +0.1022*H).
NECK_OVERSHOOT_MAX_SHARE = 0.04
#: A head's width, as a share of the frame width (the measured face is 217/1920 = 0.113).
HEAD_WIDTH_SHARE = (0.04, 0.30)

#: Box geometry, in units of the measured face width: half-width, up for hair, down for the jaw.
PAD_X = 0.65
PAD_TOP = 0.60
PAD_BOTTOM = 1.35

#: `qa.csv`'s `score_kind` values: what the number in `cosine` actually compared.
SCORE_HEAD_TO_HEADSHOT = "head_to_headshot"
SCORE_QA_CSV = "qa_csv"
SCORE_NONE = "no_score"


@dataclass(frozen=True)
class HeadCrop:
    """One frame's verdict: a head box in source pixels, or why there is none.

    `ok` is true only when a crop was taken (and, for `crop_head`, written). `reason` names the
    refusal and carries its numbers, so `check` can put it straight into `qa.csv`'s `note`.
    `frame_size`, `chrome` and `blob` are the measurements the verdict rests on.
    """

    ok: bool
    box: tuple[int, int, int, int] | None = None
    reason: str = ""
    frame_size: tuple[int, int] | None = None
    chrome: dict[str, float] = field(default_factory=dict)
    blob: tuple[int, int, int, int] | None = None
    out: str | None = None

    @property
    def box_csv(self) -> str:
        """The box as `qa.csv` records it: `x0,y0,x1,y1`, or empty when there is none."""
        return "" if self.box is None else ",".join(str(v) for v in self.box)

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "box": list(self.box) if self.box else None,
            "box_csv": self.box_csv,
            "reason": self.reason,
            "frame_size": list(self.frame_size) if self.frame_size else None,
            "chrome": dict(self.chrome),
            "blob": list(self.blob) if self.blob else None,
            "out": self.out,
        }


def _fraction_box(box: tuple[float, float, float, float], width: int, height: int):
    x0, y0, x1, y1 = box
    return int(round(x0 * width)), int(round(y0 * height)), int(round(x1 * width)), int(round(y1 * height))


def _mean(gray, box: tuple[int, int, int, int]) -> float:
    import numpy as np  # noqa: PLC0415 - the imaging stack is optional at import time

    x0, y0, x1, y1 = box
    patch = gray[y0:y1, x0:x1]
    return float(np.mean(patch)) if patch.size else 0.0


def _refuse(reason: str, *, size=None, chrome=None, blob=None) -> HeadCrop:
    return HeadCrop(False, None, reason, size, dict(chrome or {}), blob)


def _chrome_verdict(gray, width: int, height: int) -> tuple[bool, dict[str, float], str]:
    """Is this the `APPEARANCE -> HEAD` page? Returns (ok, measurements, refusal reason)."""
    head_mean = _mean(gray, _fraction_box(HEAD_TILE, width, height))
    physique_mean = _mean(gray, _fraction_box(PHYSIQUE_TILE, width, height))
    tab_mean = _mean(gray, _fraction_box(APPEARANCE_TAB, width, height))
    chrome = {"head_tile": round(head_mean, 2), "physique_tile": round(physique_mean, 2),
              "appearance_tab": round(tab_mean, 2)}
    if head_mean < HEAD_TILE_MIN_MEAN:
        return False, chrome, (
            f"not an APPEARANCE -> HEAD frame: the HEAD tile is not the selected (near-white) one "
            f"(mean {head_mean:.0f}/255, needs {HEAD_TILE_MIN_MEAN:.0f})"
        )
    if head_mean - physique_mean < HEAD_OVER_DARK_ROW_MIN:
        return False, chrome, (
            f"not an APPEARANCE -> HEAD frame: HEAD and PHYSIQUE read alike "
            f"({head_mean:.0f} vs {physique_mean:.0f}/255, needs a {HEAD_OVER_DARK_ROW_MIN:.0f} gap)"
        )
    if tab_mean < APPEARANCE_TAB_MIN_MEAN:
        return False, chrome, (
            f"not an APPEARANCE -> HEAD frame: the APPEARANCE tab is not the highlighted one "
            f"(mean {tab_mean:.0f}/255, needs {APPEARANCE_TAB_MIN_MEAN:.0f}; a modal dims it)"
        )
    return True, chrome, ""


def _head_blob(gray, width: int, height: int) -> tuple[tuple[int, int, int, int] | None, float, str]:
    """The largest lit, head-shaped region in the upper render panel: ((x, y, w, h), threshold, why)."""
    import cv2  # noqa: PLC0415 - optional at import time
    import numpy as np  # noqa: PLC0415

    px0, py0, px1, py1 = _fraction_box(RENDER_PANEL, width, height)
    panel = gray[py0:py1, px0:px1]
    if panel.size == 0:
        return None, 0.0, "the render panel is empty at this frame size"
    threshold = float(np.median(panel)) + LIT_MARGIN

    mask = np.zeros((height, width), dtype=np.uint8)
    mask[py0:py1, px0:px1] = (panel > threshold).astype(np.uint8)
    count, _, stats, _ = cv2.connectedComponentsWithStats(mask, 8)

    min_area = MIN_BLOB_SHARE * width * height
    bottom_limit = BLOB_BOTTOM_MAX_SHARE * height
    neck_limit = bottom_limit + NECK_OVERSHOOT_MAX_SHARE * height
    candidates: list[tuple[int, int, int, int, int]] = []
    rejected = 0
    for index in range(1, count):
        x, y, w, h, area = (int(v) for v in stats[index][:5])
        if area < min_area:
            continue
        if y + h > bottom_limit and not (
                y <= NECK_TOP_MAX_SHARE * height
                and h <= NECK_HEIGHT_MAX_SHARE * height
                and y + h <= neck_limit):
            rejected += 1
            continue
        if not (BLOB_ASPECT[0] <= w / float(h) <= BLOB_ASPECT[1]):
            rejected += 1
            continue
        if not (HEAD_WIDTH_SHARE[0] * width <= w <= HEAD_WIDTH_SHARE[1] * width):
            rejected += 1
            continue
        candidates.append((area, x, y, w, h))
    if not candidates:
        why = "no lit head in the render panel"
        if rejected:
            why += f" ({rejected} bright region(s) were not head-shaped or sat too low)"
        return None, threshold, why
    candidates.sort(key=lambda row: (-row[0], row[2], row[1]))
    _, x, y, w, h = candidates[0]
    return (x, y, w, h), threshold, ""


def head_crop(frame: Path | str, *, out_png: Path | str | None = None) -> HeadCrop:
    """Find the head in one in-game frame, optionally writing the crop to `out_png`.

    Returns a `HeadCrop`; `ok` is false and `reason` explains for a frame that is not an
    `APPEARANCE -> HEAD` render (a menu, a list, a modal, an unreadable file) — callers must not
    score one. The box is in the frame's own pixels.
    """
    import cv2  # noqa: PLC0415 - optional at import time

    path = Path(frame)
    if not path.is_file():
        return _refuse(f"no frame at {path}")
    image = cv2.imread(str(path))
    if image is None or getattr(image, "size", 0) == 0:
        return _refuse(f"unreadable frame: {path.name} is not an image OpenCV can read")
    height, width = int(image.shape[0]), int(image.shape[1])
    size = (width, height)
    aspect = width / float(height) if height else 0.0
    if width < MIN_FRAME_WIDTH:
        return _refuse(f"frame is {width}x{height}, smaller than the {MIN_FRAME_WIDTH}px minimum", size=size)
    if abs(aspect - FRAME_ASPECT) > FRAME_ASPECT_TOLERANCE:
        return _refuse(
            f"frame is {width}x{height} (aspect {aspect:.2f}), not a 16:9 game capture", size=size
        )

    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    ok, chrome, why = _chrome_verdict(gray, width, height)
    if not ok:
        return _refuse(why, size=size, chrome=chrome)

    blob, threshold, why = _head_blob(gray, width, height)
    chrome["lit_threshold"] = round(threshold, 2)
    if blob is None:
        return _refuse(f"APPEARANCE -> HEAD frame, but {why}", size=size, chrome=chrome)
    x, y, w, h = blob

    px0, py0, px1, py1 = _fraction_box(RENDER_PANEL, width, height)
    centre = x + w / 2.0
    box = (
        max(px0, int(round(centre - PAD_X * w))),
        max(py0, int(round(y - PAD_TOP * w))),
        min(px1, int(round(centre + PAD_X * w))),
        min(py1, int(round(y + PAD_BOTTOM * w))),
    )
    if box[2] - box[0] < 8 or box[3] - box[1] < 8:
        return _refuse(f"head box {box} collapsed at this frame size", size=size, chrome=chrome, blob=blob)

    out = None
    if out_png is not None:
        target = Path(out_png)
        target.parent.mkdir(parents=True, exist_ok=True)
        crop = image[box[1]:box[3], box[0]:box[2]]
        if not cv2.imwrite(str(target), crop):
            return _refuse(f"could not write the head crop to {target}", size=size, chrome=chrome, blob=blob)
        out = str(target)
    return HeadCrop(True, box, "", size, chrome, blob, out)
