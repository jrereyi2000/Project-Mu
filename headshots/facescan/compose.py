"""Composite a warped headshot into a base head's colour texture (Tier T, U3).

The keep-mask is the whole quality argument of Tier T. A 2D warp on its own puts
the player's whole face -- including its painted-open eyes -- onto a mesh whose
blink is animated, and the blink breaks ("*when he blinks ... there's not an open
eye as an eyelid*", ``CYBERFACE_TUTORIAL_REVIEW.md`` §3.1 row 8). So the base
head's own **eye/lid region** is never overwritten, and the same rule protects the
ears, the mouth corners and lips, and the neck/collar band where the body's
``skinTone`` meets the texture. Everything else -- skin, cheeks, nose, forehead,
chin -- comes from the photo.

Per-player step::

    paint(base_png, photo, base_landmarks, out_png, src_landmarks)

which warps, tone-matches, composites under the mask, resamples to 2048x2048 and
saves a PNG. ``preview_side_by_side`` writes the base | painted pair JR reviews by
eye before a cohort is built.

Landmark dict contract
----------------------
``keep_mask`` and ``paint`` take the base head's canonical landmarks as a dict
(the shape ``base_heads.canonical_landmarks()`` writes to
``data/facescan/base_heads/<asset>/landmarks.json``)::

    {
      "size": 2048,                  # optional: the square pixel space the points use
      "points": [[x, y], ...],       # 68 iBUG points (or 478), in that space
      "regions": {                   # optional explicit overrides, polygons or bboxes
          "left_eye":  [[x, y], ...],
          "right_eye": [[x, y], ...],
          "lips":      [[x, y], ...],
          "mouth_corners": [[x, y], ...],
          "left_ear":  [[x, y], ...],
          "right_ear": [[x, y], ...],
      },
      "neck_band": [0.82, 1.0],      # y0, y1: fractions of the texture, or pixels
    }

Only ``points`` is needed for a 68-point set: the eyes/lids, lips and mouth
corners are derived from the iBUG indices. Ears are **not** part of the 68-point
set, so an explicit ``left_ear``/``right_ear`` is the designed input; a fallback
band at the jaw ends is used (with a warning) when they are absent. A 478-point
set needs explicit ``regions`` for the eyes and lips, because the iBUG indices do
not mean the same thing there. A missing ``neck_band`` keeps the bottom 18% of the
texture (with a warning).

Every returned ``warnings`` entry is a sentence JR can read in a cohort report.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import cv2
from PIL import Image

from .warp import hsv_or_lab_tone_match, warp_face

__all__ = [
    "PaintError",
    "keep_mask",
    "eye_mask",
    "paint",
    "preview_side_by_side",
]

#: iBUG-68 indices (the order the facescan package uses everywhere).
EYE_LEFT = slice(36, 42)  # image-left eye (the subject's right)
EYE_RIGHT = slice(42, 48)  # image-right eye
LIPS_OUTER = slice(48, 60)
LIPS_INNER = slice(60, 68)
MOUTH_CORNER_LEFT = 48
MOUTH_CORNER_RIGHT = 54
JAW_LEFT = 0
JAW_RIGHT = 16
IBUG_POINT_COUNT = 68

#: The fallback neck band and the warning that goes with it.
_DEFAULT_NECK_BAND = (0.82, 1.0)
#: Minimum share of the texture the mask must cover for ``paint`` to run.
_MIN_MASK_COVERAGE = 1e-4
#: Feather radius default, in pixels at 2048.
_DEFAULT_FEATHER = 8


class PaintError(ValueError):
    """A per-player texture cannot be painted; the message says why."""


def _load_landmarks(landmarks: Any) -> dict:
    """Accept a dict or a path to a landmarks JSON file."""
    if isinstance(landmarks, dict):
        return landmarks
    if isinstance(landmarks, (str, Path)):
        path = Path(landmarks)
        if not path.exists():
            raise PaintError(f"landmarks file not found: {path}")
        try:
            with path.open("r", encoding="utf-8") as handle:
                loaded = json.load(handle)
        except (OSError, json.JSONDecodeError) as exc:
            raise PaintError(f"cannot read landmarks file {path}: {exc}") from exc
        if not isinstance(loaded, dict):
            raise PaintError(f"landmarks file {path} must hold a JSON object")
        return loaded
    raise PaintError(f"landmarks must be a dict or a JSON path, got {type(landmarks).__name__}")


def _landmark_space(landmarks: dict, size: int) -> tuple[float, np.ndarray | None]:
    """Return ``(scale_to_size, points_in_size_space)``; points may be None."""
    source_size = float(landmarks.get("size", size) or size)
    if not np.isfinite(source_size) or source_size <= 0:
        raise PaintError(f"landmarks 'size' must be a positive number, got {source_size!r}")
    scale = float(size) / source_size

    raw = landmarks.get("points", landmarks.get("landmarks"))
    if raw is None:
        return scale, None
    try:
        points = np.asarray(raw, dtype=np.float64)
    except (TypeError, ValueError) as exc:
        raise PaintError("landmarks 'points' must be an (N, 2) array") from exc
    if points.ndim != 2 or points.shape[1] != 2:
        raise PaintError(f"landmarks 'points' must be an (N, 2) array, got shape {points.shape}")
    if points.size == 0:
        return scale, None
    if not np.isfinite(points).all():
        raise PaintError("landmarks 'points' contain NaN or infinite values")
    if points.max() <= 1.5 and points.min() >= -1.5:
        # A normalised landmark file: scale to its own space, then to `size`.
        points = points * source_size
    return scale, points * scale


def _region_mask(spec: Any, size: int, scale: float, *, value: int = 1) -> np.ndarray:
    """Rasterise a region spec -- a polygon ``(N, 2)`` or a bbox ``[x0, y0, x1, y1]``."""
    arr = np.asarray(spec, dtype=np.float64)
    mask = np.zeros((size, size), dtype=np.uint8)
    if arr.size == 0:
        return mask

    if arr.ndim == 1:
        if arr.size != 4:
            raise PaintError(f"a region bbox needs 4 values, got {arr.size}")
        x0, y0, x1, y1 = arr * scale
        left = int(np.clip(np.floor(min(x0, x1)), 0, size))
        right = int(np.clip(np.ceil(max(x0, x1)), 0, size))
        top = int(np.clip(np.floor(min(y0, y1)), 0, size))
        bottom = int(np.clip(np.ceil(max(y0, y1)), 0, size))
        if left < right and top < bottom:
            mask[top:bottom, left:right] = value
        return mask

    if arr.ndim == 2 and arr.shape[1] == 2 and arr.shape[0] >= 3:
        polygon = np.rint(arr * scale).astype(np.int32)
        cv2.fillPoly(mask, [polygon], value)
        return mask

    raise PaintError(
        "a region must be a polygon of at least 3 [x, y] points or a "
        f"[x0, y0, x1, y1] bbox, got shape {arr.shape}"
    )


def _dilate(mask: np.ndarray, radius: int) -> np.ndarray:
    """Grow a uint8 mask by ``radius`` pixels, without shrinking its core."""
    radius = int(max(0, radius))
    if radius == 0:
        return mask
    size = 2 * radius + 1
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size))
    return cv2.dilate(mask, kernel)


def _polygon_height(points: np.ndarray) -> float:
    return float(points[:, 1].max() - points[:, 1].min())


def _derived_eye_mask(points: np.ndarray, size: int) -> np.ndarray:
    """The eye/lid region from the iBUG-68 landmarks, dilated to include the lids."""
    mask = np.zeros((size, size), dtype=np.uint8)
    for eye_slice in (EYE_LEFT, EYE_RIGHT):
        polygon = np.asarray(points[eye_slice], dtype=np.float64)
        # Lids sit just outside the eye aperture; 0.45x its height keeps them and
        # stops short of the brow.
        radius = int(round(max(4.0, 0.45 * _polygon_height(polygon))))
        one = np.zeros((size, size), dtype=np.uint8)
        cv2.fillPoly(one, [np.rint(polygon).astype(np.int32)], 1)
        mask = np.maximum(mask, _dilate(one, radius))
    return mask


def eye_mask(landmarks: dict, size: int) -> np.ndarray:
    """The base's own eye/lid region as a float mask (1.0 inside, 0.0 outside).

    This is the region Tier T must never take from the photo; ``keep_mask`` always
    includes it and ``paint`` verifies the finished texture against it.
    """
    landmarks = _load_landmarks(landmarks)
    size = int(size)
    scale, points = _landmark_space(landmarks, size)
    regions = landmarks.get("regions") or {}
    if not isinstance(regions, dict):
        raise PaintError("landmarks 'regions' must be an object of named regions")

    mask = np.zeros((size, size), dtype=np.uint8)
    used = False
    for key in ("left_eye", "right_eye"):
        if key in regions:
            mask = np.maximum(mask, _region_mask(regions[key], size, scale))
            used = True
    if used:
        return mask.astype(np.float32)

    if points is None or len(points) != IBUG_POINT_COUNT:
        raise PaintError(
            "landmark set has no eye/lid region: supply explicit 'regions.left_eye' "
            "and 'regions.right_eye' (the iBUG indices only mean something on a 68-point "
            "set), because "
            "a painted-open eye breaks the blink"
        )
    mask = _derived_eye_mask(points, size)
    if mask.sum() == 0:
        raise PaintError(
            "landmark set produced an empty eye/lid region, so the blink cannot be "
            "protected; check the eye landmarks"
        )
    return mask.astype(np.float32)


def _derived_lip_mask(points: np.ndarray, size: int, mask: np.ndarray) -> np.ndarray:
    """Lips (outer and inner) plus the mouth corners, dilated to the soft edge."""
    outer = np.asarray(points[LIPS_OUTER], dtype=np.float64)
    inner = np.asarray(points[LIPS_INNER], dtype=np.float64)
    height = _polygon_height(outer)
    radius = int(round(max(3.0, 0.30 * height)))

    one = np.zeros((size, size), dtype=np.uint8)
    cv2.fillPoly(one, [np.rint(outer).astype(np.int32)], 1)
    cv2.fillPoly(one, [np.rint(inner).astype(np.int32)], 1)

    corner_radius = int(round(max(6.0, 0.35 * height)))
    for index in (MOUTH_CORNER_LEFT, MOUTH_CORNER_RIGHT):
        centre = np.rint(points[index]).astype(np.int32)
        cv2.circle(one, (int(centre[0]), int(centre[1])), corner_radius, 1, thickness=-1)

    return np.maximum(mask, _dilate(one, radius))


def _fallback_ear_regions(points: np.ndarray) -> list[np.ndarray]:
    """A jaw-end band per side, used only when the landmarks carry no ear regions."""
    jaw_left = points[JAW_LEFT]
    jaw_right = points[JAW_RIGHT]
    face_width = abs(float(jaw_right[0] - jaw_left[0]))
    face_top = float(points[:, 1].min())
    face_bottom = float(points[:, 1].max())
    face_height = max(1.0, face_bottom - face_top)
    band_width = 0.10 * face_width
    band_height = 0.34 * face_height

    regions = []
    for jaw, direction in ((jaw_left, -1.0), (jaw_right, 1.0)):
        if direction < 0:
            x0 = float(jaw[0]) - 0.90 * band_width
        else:
            x0 = float(jaw[0]) - 0.10 * band_width
        x1 = x0 + band_width
        y0 = float(jaw[1]) - 0.55 * band_height
        y1 = y0 + band_height
        regions.append(np.array([x0, y0, x1, y1], dtype=np.float64))
    return regions


def keep_mask(
    landmarks: dict,
    size: int,
    feather: int = _DEFAULT_FEATHER,
    *,
    warnings: list[str] | None = None,
) -> np.ndarray:
    """Float 0..1 mask of what the base head keeps; 1.0 = base wins, 0.0 = photo wins.

    Covered unconditionally: the base's own **eyes and lids**, its **ears**, the
    **mouth corners and lips**, and the **neck/collar band**. Everything else is
    the photo's to paint.

    The mask is hard (exactly 1.0) over those regions and feathers *outwards*
    only, so a blur never eats into the eye/lid core: the eyelid rule is enforced
    by construction and re-checked by :func:`paint`.

    ``warnings`` may be a list the caller supplies; notes about a fallback region
    (no explicit ears, no explicit neck band) are appended to it.
    """
    notes: list[str] = []
    landmarks = _load_landmarks(landmarks)
    size = int(size)
    if size <= 0:
        raise PaintError(f"size must be a positive integer, got {size}")
    scale, points = _landmark_space(landmarks, size)
    regions = landmarks.get("regions") or {}
    if not isinstance(regions, dict):
        raise PaintError("landmarks 'regions' must be an object of named regions")

    hard = eye_mask(landmarks, size).astype(np.uint8)
    eyes = hard.astype(np.float32)

    # Lips and mouth corners: explicit region wins, else derived from iBUG-68.
    if "lips" in regions or "mouth_corners" in regions:
        for key in ("lips", "mouth_corners"):
            if key in regions:
                hard = np.maximum(hard, _region_mask(regions[key], size, scale))
    elif points is not None and len(points) == IBUG_POINT_COUNT:
        hard = _derived_lip_mask(points, size, hard)
    else:
        raise PaintError(
            "landmark set has no lip region: supply explicit 'regions.lips' and "
            "'regions.mouth_corners' (the iBUG indices only mean something on a 68-point set)"
        )

    # Ears: explicit region wins, else a fallback band at the jaw ends.
    explicit_ears = [regions[key] for key in ("left_ear", "right_ear") if key in regions]
    if explicit_ears:
        for spec in explicit_ears:
            hard = np.maximum(hard, _region_mask(spec, size, scale))
        if len(explicit_ears) == 1:
            notes.append("only one ear region is given; the other ear is left to the photo")
    elif points is not None and len(points) == IBUG_POINT_COUNT:
        for bbox in _fallback_ear_regions(points):
            hard = np.maximum(hard, _region_mask(bbox, size, 1.0))
        notes.append(
            "no explicit ear regions in the landmarks; kept a fallback band at the jaw "
            "ends (author 'regions.left_ear'/'right_ear' on the canonical layout)"
        )
    else:
        notes.append("no ear regions in the landmarks; the ears are left to the photo")

    # Neck/collar band: explicit polygon/bbox or a y range, else the bottom band.
    neck = landmarks.get("neck_band")
    if neck is None:
        y0, y1 = _DEFAULT_NECK_BAND
        band = np.zeros((size, size), dtype=np.uint8)
        band[int(round(y0 * size)) : int(round(y1 * size)), :] = 1
        hard = np.maximum(hard, band)
        notes.append(
            "no neck_band in the landmarks; kept the bottom 18% of the texture so the "
            "body skin tone does not fight the painted neck"
        )
    else:
        neck_arr = np.asarray(neck, dtype=np.float64)
        if neck_arr.ndim == 1 and neck_arr.size == 2:
            y0, y1 = neck_arr
            if max(abs(y0), abs(y1)) <= 1.5:
                y0, y1 = y0 * size, y1 * size
            else:
                y0, y1 = y0 * scale, y1 * scale
            band = np.zeros((size, size), dtype=np.uint8)
            top = int(np.clip(np.floor(min(y0, y1)), 0, size))
            bottom = int(np.clip(np.ceil(max(y0, y1)), 0, size))
            if top < bottom:
                band[top:bottom, :] = 1
            hard = np.maximum(hard, band)
        else:
            hard = np.maximum(hard, _region_mask(neck, size, scale))

    if int(hard.sum()) == 0:
        raise PaintError(
            "the keep-mask covers nothing: the landmark regions are empty, so there is "
            "nothing safe to keep from the base head"
        )

    # The eye/lid region is inside the mask unconditionally.
    hard = np.maximum(hard, (eyes > 0).astype(np.uint8))

    mask = hard.astype(np.float32)
    feather = int(feather)
    if feather > 0:
        # Blur outwards only: np.maximum with the hard core keeps every kept pixel
        # at exactly 1.0 while the edge ramps down over `feather` pixels.
        sigma = max(0.5, feather / 2.0)
        soft = cv2.GaussianBlur(mask, (0, 0), sigmaX=sigma, sigmaY=sigma)
        mask = np.maximum(mask, soft)
        mask = np.maximum(mask, (eyes > 0).astype(np.float32))

    mask = np.clip(mask, 0.0, 1.0).astype(np.float32)
    if (eyes > 0).any() and float(mask[eyes > 0].min()) < 1.0:
        raise PaintError(
            "the eye/lid region is not fully inside the keep-mask; refusing to paint a "
            "face whose blink would break"
        )

    if warnings is not None:
        warnings.extend(notes)
    return mask


def _open_rgba(size: tuple[int, int], path: Path) -> tuple[np.ndarray, bool]:
    """Load an image as RGBA at ``size``, and say whether the source had alpha."""
    if not path.exists():
        raise PaintError(f"image not found: {path}")
    try:
        with Image.open(path) as image:
            had_alpha = image.mode in ("RGBA", "LA") or "transparency" in image.info
            rgba = image.convert("RGBA")
            if rgba.size != size:
                rgba = rgba.resize(size, Image.Resampling.LANCZOS)
            return np.asarray(rgba, dtype=np.uint8).copy(), had_alpha
    except OSError as exc:
        raise PaintError(f"cannot read image {path}: {exc}") from exc


def _seam_reference(base_rgb: np.ndarray, mask: np.ndarray, *, limit: int = 20000) -> np.ndarray:
    """The base's own skin pixels in the mask's soft edge -- what the photo must meet."""
    hard = (mask >= 0.999).astype(np.uint8)
    ring = np.zeros_like(hard)
    for radius in (9, 17, 33, 65):
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * radius + 1, 2 * radius + 1))
        ring = (cv2.dilate(hard, kernel) > 0) & ~(hard > 0)
        if int(ring.sum()) >= 200:
            break
    # Prefer the feathered edge itself: base skin the photo will blend into.
    soft = (mask > 0.02) & (mask < 0.98)
    if int(soft.sum()) >= 200:
        ring = soft
    if int(ring.sum()) == 0:
        return np.zeros((0, 3), dtype=np.uint8)
    pixels = base_rgb[ring][:, :3]
    if pixels.shape[0] > limit:
        step = int(np.ceil(pixels.shape[0] / limit))
        pixels = pixels[::step]
    return pixels


def paint(
    base_png: Path,
    photo: Path,
    base_landmarks: dict,
    out_png: Path,
    src_landmarks=None,
    *,
    feather: int = _DEFAULT_FEATHER,
    out_size: int = 2048,
) -> dict:
    """Paint one player's headshot into a base head's colour texture.

    Steps, in order: warp the photo onto the base's canonical landmarks; tone-match
    the warped skin to the base's skin beside the mask edge; composite under the
    keep-mask; verify the eye/lid region is byte-identical to the base; write the
    PNG at ``out_size``.

    ``base_landmarks`` is the dict described in the module docstring (or a path to
    its JSON). ``src_landmarks`` is the same point set detected on the photo, in
    photo pixels; it is **required** -- this module does not ship a landmark
    detector, because detection needs a model and the painter must stay offline.

    Returns ``{"ok": True, "out": <path as str>, "mask_coverage": <float>,
    "warnings": [<str>, ...]}``.

    ``mask_coverage`` is the share of the 2048x2048 texture the base keeps
    (mask >= 0.5). Raises :class:`PaintError` (a ``ValueError``) when it cannot
    paint safely -- no photo landmarks, an empty keep-mask, or an eye/lid region
    that is not fully kept. It never writes the output on a refusal.
    """
    base_png = Path(base_png)
    photo = Path(photo)
    out_png = Path(out_png)
    out_size = int(out_size)

    base_landmarks = _load_landmarks(base_landmarks)
    if src_landmarks is None:
        raise PaintError(
            "photo landmarks are required: detect the 68/478-point landmarks on the "
            "headshot first and pass them as src_landmarks (the painter is offline and "
            "runs no detector)"
        )
    if not photo.exists():
        raise PaintError(f"headshot not found: {photo}")

    warnings: list[str] = []
    mask = keep_mask(base_landmarks, out_size, feather, warnings=warnings)
    coverage = float((mask >= 0.5).mean())
    if coverage < _MIN_MASK_COVERAGE:
        raise PaintError(
            f"the keep-mask covers almost nothing (coverage={coverage:.2e}); refusing to "
            "paint, because the base's eyes, lips, ears and neck would not be protected"
        )

    eyes = eye_mask(base_landmarks, out_size)
    if float(eyes.max()) <= 0.0:
        raise PaintError("the base landmarks have no eye/lid region; refusing to paint")
    if float(mask[eyes > 0].min()) < 1.0:
        raise PaintError(
            "the eye/lid region is not fully inside the keep-mask; refusing to paint a "
            "face whose blink would break"
        )

    base, base_had_alpha = _open_rgba((out_size, out_size), base_png)

    dst_points = _landmark_points_in_size(base_landmarks, out_size)
    src_points = _landmark_points_in_photo(src_landmarks)
    warped = warp_face(photo, src_points, dst_points, out_size=out_size)

    reference = _seam_reference(base, mask)
    if reference.shape[0] == 0:
        warnings.append(
            "no base skin pixels beside the mask edge to tone-match against; the photo's "
            "own tone is used (a neck seam may show)"
        )
        tone_matched = warped
    else:
        tone_matched = hsv_or_lab_tone_match(warped, reference)

    base_f = base.astype(np.float32)
    photo_f = tone_matched.astype(np.float32)
    alpha = photo_f[..., 3] / 255.0
    weight = np.clip((1.0 - mask) * alpha, 0.0, 1.0)
    blended = base_f * (1.0 - weight[..., None]) + photo_f * weight[..., None]
    composite = np.where(weight[..., None] > 0.0, blended, base_f)
    composite = np.clip(np.rint(composite), 0, 255).astype(np.uint8)

    keep = eyes > 0
    if not np.array_equal(composite[keep], base[keep]):
        # The one rule Tier T cannot break. Losing this means a saved texture would
        # show a painted-open eye on a mesh that blinks.
        raise AssertionError(
            "the painted texture took pixels from the photo inside the eye/lid region; "
            "refusing to write a face whose blink would break"
        )

    out_png.parent.mkdir(parents=True, exist_ok=True)
    if base_had_alpha:
        Image.fromarray(composite, "RGBA").save(out_png, format="PNG")
    else:
        Image.fromarray(composite[..., :3], "RGB").save(out_png, format="PNG")

    return {
        "ok": True,
        "out": str(out_png),
        "mask_coverage": round(coverage, 6),
        "warnings": warnings,
    }


def _landmark_points_in_size(landmarks: dict, size: int) -> np.ndarray:
    """The base landmarks as an ``(N, 2)`` pixel array in ``size`` space."""
    _, points = _landmark_space(landmarks, size)
    if points is None or len(points) < 3:
        raise PaintError("the base landmarks need at least 3 points to warp onto")
    return points


def _landmark_points_in_photo(src_landmarks) -> np.ndarray:
    """The photo landmarks as an ``(N, 2)`` pixel array in the photo's own space."""
    if isinstance(src_landmarks, (str, Path)):
        src_landmarks = _load_landmarks(src_landmarks)
    if isinstance(src_landmarks, dict):
        if "points" not in src_landmarks and "landmarks" not in src_landmarks:
            raise PaintError("the photo landmarks dict has no 'points'")
        source_size = float(src_landmarks.get("size", 0) or 0)
        raw = src_landmarks.get("points", src_landmarks.get("landmarks"))
        points = np.asarray(raw, dtype=np.float64)
        if points.ndim != 2 or points.shape[1] != 2:
            raise PaintError("the photo landmarks must be an (N, 2) array")
        if source_size > 0 and points.size and points.max() <= 1.5:
            points = points * source_size
        return points
    try:
        points = np.asarray(src_landmarks, dtype=np.float64)
    except (TypeError, ValueError) as exc:
        raise PaintError("the photo landmarks must be an (N, 2) array") from exc
    if points.ndim != 2 or points.shape[1] != 2 or points.shape[0] < 3:
        raise PaintError(
            f"the photo landmarks must be at least 3 [x, y] points, got shape {points.shape}"
        )
    if not np.isfinite(points).all():
        raise PaintError("the photo landmarks contain NaN or infinite values")
    return points


def preview_side_by_side(
    base_png: Path,
    out_png: Path,
    dest_png: Path,
    height: int = 1024,
) -> Path:
    """Write ``base | painted`` side by side, flattened on grey, for JR's eye review.

    Both textures are flattened over neutral grey (their alpha would otherwise read
    as the viewer's background) and scaled to one square, so a tone or keep-mask
    mistake is visible without applying a mod.
    """
    height = int(height)
    if height <= 0:
        raise PaintError(f"height must be a positive integer, got {height}")

    def flatten(path: Path) -> np.ndarray:
        rgba, _ = _open_rgba((height, height), path)
        alpha = rgba[..., 3:4].astype(np.float64) / 255.0
        rgb = rgba[..., :3].astype(np.float64)
        return np.clip(np.rint(rgb * alpha + 128.0 * (1.0 - alpha)), 0, 255).astype(np.uint8)

    left = flatten(Path(base_png))
    right = flatten(Path(out_png))
    gap = max(4, height // 128)
    canvas = np.full((height, 2 * height + gap, 3), 40, dtype=np.uint8)
    canvas[:, :height] = left
    canvas[:, height + gap :] = right

    dest_png = Path(dest_png)
    dest_png.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(canvas, "RGB").save(dest_png, format="PNG")
    return dest_png
