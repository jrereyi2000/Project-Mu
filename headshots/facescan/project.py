"""Projection painting: put a front-view photo on a base head through the head's own front render.

Why this replaces the UV-sheet warp (`compose.paint`) as the painter. The UV sheet is not a photo:
it is an unwrap, stretched differently on every head, and one canonical 68-point set stands for all
of them (`canonical.json` measured the heads 0.146 face-widths apart). Warping the photo straight
onto it lands a small decal inside the landmark hull, off the head's own features, with a hard edge,
and the calibration (`calibrate.py`) shows it moves almost no identity: painting a donor's *own*
real photo onto his own head scored no higher than the head unpainted, and a render of a painted
head still looked more like the head's owner than like the photo.

The projection painter works in the one space where a photo and a head agree, a **front view**:

1. `prepare_head` renders the base head from the front twice through `blender_render.py`: once with
   its own texture (`front.png`, where InsightFace finds the 68 landmarks, `front.landmarks.json`)
   and once as a texture-coordinate pass (`front_uv.png`, each pixel naming the texel it shows).
2. `project_paint` warps the photo onto the front render's landmarks (piecewise-affine, with
   forehead and cheek anchors so the face is not a jaw-to-brow decal), builds a soft blend weight
   in that view (the face region, feathered at its edge, the eyes and lids at zero), and
   back-projects colour and weight onto the UV sheet through the coordinate pass, filling the
   sub-pixel gaps by normalised convolution.
3. The projected skin keeps the photo's own colour by default (`tone_match="off"`): the tone bucket
   already chose a base of the player's tone, and on `buf_12` (2026-11-24, iris eyes, 12 players)
   the UV painter's full Lab mean+spread match cost ~0.1 of render cosine (0.221 vs 0.319) and a
   ring-only offset (`"ring"`) scored the same as none (0.311) but read orange. It is de-lit
   (the photo's low-frequency shading swapped for the base texture's), and composited. The eye and
   lid texels are the base's own, byte for byte (the blink rule `compose.paint` enforces too), and
   when the photo's mouth is open (a smile showing teeth) the base keeps its own lips.

Pure numpy/OpenCV once the three files exist; Blender is only needed by `prepare_head`, and its
renderer is injected for tests.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Mapping

import cv2
import numpy as np
from PIL import Image

from .warp import hsv_or_lab_tone_match, warp_face

__all__ = [
    "ProjectError",
    "FRONT_PNG",
    "FRONT_LANDMARKS",
    "FRONT_UV_PNG",
    "head_views",
    "prepare_head",
    "read_uv_pass",
    "extend_landmarks",
    "project_paint",
    "check_eyes",
]

FRONT_PNG = "front.png"
FRONT_LANDMARKS = "front.landmarks.json"
FRONT_UV_PNG = "front_uv.png"
#: The front views render at this size: a 1024 texture's face spans ~400 texels and the render's
#: face ~700 px at 2048, so every face texel is hit by at least one pixel.
VIEW_SIZE = 2048
#: iBUG-68 indices.
JAW = slice(0, 17)
BROWS = slice(17, 27)
NOSE_BRIDGE_TOP = 27
NOSE_TIP = 30
CHIN = 8
EYE_LEFT = slice(36, 42)
EYE_RIGHT = slice(42, 48)
#: How far above the brows the forehead anchors sit, as a share of the brow-to-nose-tip length.
FOREHEAD_RISE = 0.55
#: How far the cheek anchors sit outside the jaw line, as a share of the face width.
CHEEK_SPREAD = 0.06
#: Feather of the blend weight's outer edge, as a share of the face width (in the front view).
EDGE_FEATHER = 0.07
#: Eye/lid exclusion: each eye polygon grows by this share of its own width.
EYE_GROW = 0.55
#: A photo whose inner lips sit further apart than this share of the mouth width shows teeth; its
#: lips are left to the base (a smile painted onto a closed mesh mouth reads as teeth on the lips).
#: Measured 2026-11-24: the `buf_12` AI headshots (closed or barely parted lips) read 0.03-0.11,
#: 17 real ESPN smiles 0.14-0.34.
MOUTH_OPEN_RATIO = 0.12
LIPS_OUTER = slice(48, 60)
#: De-lighting blur, as a share of the texture width (0 turns it off).
DELIGHT_SIGMA = 0.035


class ProjectError(ValueError):
    """A head cannot be projected onto: a missing view, no face in the render, an empty mask."""


# --- the head's front views ------------------------------------------------------------------------

def head_views(head_dir: Path | str) -> dict[str, Path]:
    head_dir = Path(head_dir)
    return {
        "front": head_dir / FRONT_PNG,
        "landmarks": head_dir / FRONT_LANDMARKS,
        "uv": head_dir / FRONT_UV_PNG,
    }


def prepare_head(
    head_dir: Path | str,
    mesh_fbx: Path | str,
    color_png: Path | str,
    *,
    render: Callable[..., Mapping[str, Any]] | None = None,
    detect: Callable[[Path], Mapping[str, Any]] | None = None,
    size: int = VIEW_SIZE,
    refresh: bool = False,
) -> dict:
    """Write `front.png`, `front.landmarks.json` and `front_uv.png` into `head_dir` (idempotent).

    `render(mesh, color, out, size=, view=)` defaults to `preview.render_player`; `detect(path)`
    to `landmarks.detect`. Returns `{ok, views, rendered, error}`; never raises for a render or a
    detection failure, so a library pass records the head and moves on.
    """
    views = head_views(head_dir)
    if render is None:
        from .preview import render_player as render  # noqa: PLC0415 - Blender path, lazily
    if detect is None:
        from .landmarks import detect  # noqa: PLC0415 - InsightFace, lazily
    rendered: list[str] = []
    try:
        for key, view in (("front", "front"), ("uv", "front_uv")):
            if refresh or not views[key].is_file():
                result = render(Path(mesh_fbx), Path(color_png), views[key], size=size, view=view)
                if not result or not result.get("ok"):
                    return {"ok": False, "views": {k: str(v) for k, v in views.items()}, "rendered": rendered,
                            "error": f"{view} render failed: {(result or {}).get('error')}"}
                rendered.append(view)
        if refresh or not views["landmarks"].is_file() or "front" in rendered:
            payload = dict(detect(views["front"]))
            views["landmarks"].write_text(json.dumps(payload, indent=1) + "\n", encoding="utf-8")
            rendered.append("landmarks")
    except Exception as exc:  # noqa: BLE001 - one head's failure is a row, not a crashed library
        return {"ok": False, "views": {k: str(v) for k, v in views.items()}, "rendered": rendered,
                "error": f"{type(exc).__name__}: {exc}"}
    return {"ok": True, "views": {k: str(v) for k, v in views.items()}, "rendered": rendered, "error": None}


def read_uv_pass(path: Path | str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """`(u, v, mask)` from a `front_uv` render: floats in 0..1 and a bool mask of head pixels.

    The blue channel is a constant 0.5 probe. A raw pass reads 0.5 there; a pass a display curve
    was applied to reads ~0.735 (sRGB), and the curve is undone on u and v before they are used.
    """
    image = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
    if image is None or image.ndim != 3 or image.shape[2] != 4:
        raise ProjectError(f"not an RGBA texture-coordinate pass: {path}")
    scale = 65535.0 if image.dtype == np.uint16 else 255.0
    data = image.astype(np.float64) / scale
    mask = data[..., 3] > 0.99
    if not mask.any():
        raise ProjectError(f"the texture-coordinate pass shows no head: {path}")
    probe = float(np.median(data[..., 0][mask]))
    u, v = data[..., 2], data[..., 1]
    if abs(probe - 0.5) > 0.02:
        if abs(probe - 0.7354) > 0.03:
            raise ProjectError(f"texture-coordinate pass probe reads {probe:.3f}: neither raw nor sRGB")
        u, v = _srgb_decode(u), _srgb_decode(v)
    return u, v, mask


def _srgb_decode(channel: np.ndarray) -> np.ndarray:
    return np.where(channel <= 0.04045, channel / 12.92, ((channel + 0.055) / 1.055) ** 2.4)


# --- landmarks -------------------------------------------------------------------------------------

def _points(payload: Mapping[str, Any] | Path | str) -> np.ndarray:
    if not isinstance(payload, Mapping):
        payload = json.loads(Path(payload).read_text(encoding="utf-8"))
    points = np.asarray(payload.get("points"), dtype=np.float64)
    if points.shape != (68, 2):
        raise ProjectError(f"expected 68 landmarks, got shape {points.shape}")
    return points


def extend_landmarks(points: np.ndarray) -> np.ndarray:
    """The 68 points plus forehead and cheek anchors, computed the same way on any face.

    The anchors follow the face's own axes (brow centre to chin is "down"), so the same rule on the
    photo and on the render gives corresponding points, and the warp covers the forehead and the
    cheeks out to the ears instead of stopping at the jaw-to-brow hull.
    """
    points = np.asarray(points, dtype=np.float64)
    down = points[CHIN] - points[BROWS].mean(axis=0)
    length = float(np.linalg.norm(down)) or 1.0
    down /= length
    right = np.array([-down[1], down[0]])
    if np.dot(points[16] - points[0], right) < 0:
        right = -right
    width = float(np.dot(points[16] - points[0], right)) or 1.0
    rise = FOREHEAD_RISE * float(np.linalg.norm(points[NOSE_TIP] - points[BROWS].mean(axis=0)))
    forehead = points[BROWS] - down * rise
    # Two extra anchors at the temples, level with the forehead row, out at the jaw's width.
    temples = np.stack([points[0] - down * rise * 1.4, points[16] - down * rise * 1.4])
    cheeks = []
    centre_x = float(np.dot(points[JAW].mean(axis=0), right))
    for index in (1, 3, 5, 11, 13, 15):
        side = 1.0 if np.dot(points[index], right) > centre_x else -1.0
        cheeks.append(points[index] + right * side * CHEEK_SPREAD * width)
    return np.vstack([points, forehead, temples, np.asarray(cheeks)])


def mouth_open_ratio(points: np.ndarray) -> float:
    """The inner-lip gap over the mouth width, from iBUG points 60-67 (0 for a closed mouth)."""
    points = np.asarray(points, dtype=np.float64)
    width = float(np.linalg.norm(points[54] - points[48])) or 1.0
    gap = np.mean([np.linalg.norm(points[top] - points[bottom]) for top, bottom in ((61, 67), (62, 66), (63, 65))])
    return float(gap) / width


def _lips_mask(points: np.ndarray, shape: tuple[int, int]) -> np.ndarray:
    polygon = np.asarray(points[LIPS_OUTER], dtype=np.float64)
    height = float(polygon[:, 1].max() - polygon[:, 1].min()) or 1.0
    one = np.zeros(shape, dtype=np.uint8)
    cv2.fillPoly(one, [np.rint(polygon).astype(np.int32)], 1)
    grow = max(2, int(round(0.35 * height)))
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * grow + 1, 2 * grow + 1))
    return cv2.dilate(one, kernel)


def _eye_mask(points: np.ndarray, shape: tuple[int, int]) -> np.ndarray:
    mask = np.zeros(shape, dtype=np.uint8)
    for eye in (EYE_LEFT, EYE_RIGHT):
        polygon = points[eye]
        width = float(polygon[:, 0].max() - polygon[:, 0].min()) or 1.0
        one = np.zeros(shape, dtype=np.uint8)
        cv2.fillPoly(one, [np.rint(polygon).astype(np.int32)], 1)
        grow = max(2, int(round(EYE_GROW * width)))
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * grow + 1, 2 * grow + 1))
        mask = np.maximum(mask, cv2.dilate(one, kernel))
    return mask


# --- projection ------------------------------------------------------------------------------------

def _splat(texels_x: np.ndarray, texels_y: np.ndarray, values: np.ndarray, weight: np.ndarray,
           size: int) -> tuple[np.ndarray, np.ndarray]:
    """Accumulate `values * weight` and `weight` on a `size`² texel grid (nearest texel)."""
    flat = texels_y * size + texels_x
    channels = values.shape[1]
    num = np.zeros((size * size, channels), dtype=np.float64)
    den = np.zeros(size * size, dtype=np.float64)
    for channel in range(channels):
        num[:, channel] = np.bincount(flat, weights=values[:, channel] * weight, minlength=size * size)
    den[:] = np.bincount(flat, weights=weight, minlength=size * size)
    hits = np.bincount(flat, minlength=size * size)
    return num.reshape(size, size, channels), den.reshape(size, size), hits.reshape(size, size)


def _fill(num: np.ndarray, den: np.ndarray, hits: np.ndarray, sigma: float) -> tuple[np.ndarray, np.ndarray]:
    """Normalised convolution: fill texels no pixel landed on from their neighbours."""
    blur_num = cv2.GaussianBlur(num, (0, 0), sigma)
    blur_den = cv2.GaussianBlur(den, (0, 0), sigma)
    blur_hits = cv2.GaussianBlur(hits.astype(np.float64), (0, 0), sigma)
    colour = np.where(den[..., None] > 1e-6, num / np.maximum(den, 1e-9)[..., None],
                      blur_num / np.maximum(blur_den, 1e-9)[..., None])
    # Weight: a texel's own mean weight where it was hit, its neighbourhood's elsewhere.
    own = np.where(hits > 0, den / np.maximum(hits, 1), 0.0)
    near = blur_den / np.maximum(blur_hits, 1e-9)
    weight = np.where(hits > 0, own, np.where(blur_hits > 0.05, near, 0.0))
    return colour, np.clip(weight, 0.0, 1.0)


#: The ring offset's colour (a, b) part is capped, in Lab units: a skin tone shift is a few units,
#: and a larger one means the ring caught hair or beard, not skin.
RING_AB_CAP = 6.0
#: Ring pixels further than this (Lab distance) from their side's median are hair, beard or shadow.
RING_SKIN_RADIUS = 14.0


def _ring_shift(photo_rgb: np.ndarray, base_rgb: np.ndarray, ring: np.ndarray, region: np.ndarray) -> np.ndarray:
    """Shift the projected photo by one Lab offset so its own edge skin meets the base's there.

    Like with like: the photo's pixels in the blend-edge ring against the base's in the same ring,
    an offset of medians only. Each side keeps only its skin-like pixels (within `RING_SKIN_RADIUS`
    of its own median), because the ring also crosses the photo's hairline and beard, and the colour
    part of the offset is capped at `RING_AB_CAP`. Matching the whole face's mean and spread to the
    edge (`full`, the UV painter's way) also rescales the face's contrast toward the cheek ring's,
    which flattens features: on `buf_12` it cost ~0.1 of render cosine against the photo.
    """
    def lab(rgb: np.ndarray) -> np.ndarray:
        return cv2.cvtColor(np.clip(rgb, 0, 255).astype(np.uint8), cv2.COLOR_RGB2LAB).astype(np.float32)

    def skin_median(pixels: np.ndarray) -> np.ndarray:
        centre = np.median(pixels, axis=0)
        near = np.linalg.norm(pixels - centre, axis=1) <= RING_SKIN_RADIUS
        return np.median(pixels[near], axis=0) if near.sum() >= 50 else centre

    photo_lab, base_lab = lab(photo_rgb), lab(base_rgb)
    offset = skin_median(base_lab[ring]) - skin_median(photo_lab[ring])
    offset[1:] = np.clip(offset[1:], -RING_AB_CAP, RING_AB_CAP)
    shifted = photo_lab + np.where(region[..., None], offset, 0.0).astype(np.float32)
    return cv2.cvtColor(np.clip(shifted, 0, 255).astype(np.uint8), cv2.COLOR_LAB2RGB).astype(np.float64)


def _delight(photo_rgb: np.ndarray, base_rgb: np.ndarray, region: np.ndarray, sigma: float) -> np.ndarray:
    """Swap the photo's low-frequency luminance for the base texture's inside `region`.

    The photo is lit (studio key, shadowed sides); a game texture is albedo, lit again by the
    engine. Keeping the photo's detail but the base's broad shading stops the head from being lit
    twice. Works in Lab L only, so the tone match's colour stays.
    """
    if sigma <= 0 or not region.any():
        return photo_rgb
    weight = region.astype(np.float32)
    def lab(rgb: np.ndarray) -> np.ndarray:
        return cv2.cvtColor(np.clip(rgb, 0, 255).astype(np.uint8), cv2.COLOR_RGB2LAB).astype(np.float32)
    photo_lab, base_lab = lab(photo_rgb), lab(base_rgb)
    def masked_blur(channel: np.ndarray) -> np.ndarray:
        num = cv2.GaussianBlur(channel * weight, (0, 0), sigma)
        den = cv2.GaussianBlur(weight, (0, 0), sigma)
        return num / np.maximum(den, 1e-6)
    shading_photo = masked_blur(photo_lab[..., 0])
    shading_base = masked_blur(base_lab[..., 0])
    photo_lab[..., 0] = np.where(region, photo_lab[..., 0] - shading_photo + shading_base, photo_lab[..., 0])
    out = cv2.cvtColor(np.clip(photo_lab, 0, 255).astype(np.uint8), cv2.COLOR_LAB2RGB)
    return out.astype(np.float64)


def check_eyes(composite: np.ndarray, base: np.ndarray, eyes: np.ndarray) -> None:
    """Raise unless every eye/lid texel of `composite` equals the base's (the blink rule)."""
    if not np.array_equal(composite[eyes], base[eyes]):
        raise AssertionError("the projected texture changed an eye/lid texel; refusing to write it")


def project_paint(
    base_png: Path | str,
    photo: Path | str,
    photo_landmarks: Mapping[str, Any] | Path | str,
    head_dir: Path | str,
    out_png: Path | str,
    *,
    delight_sigma: float = DELIGHT_SIGMA,
    edge_feather: float = EDGE_FEATHER,
    tone_match: bool | str = "off",
) -> dict:
    """Paint `photo` onto the base head's `_color` texture by front-view projection.

    `head_dir` holds the head's three front views (`prepare_head`). Returns `{ok, out,
    coverage, eye_texels, warnings}`; raises `ProjectError` when it cannot paint safely (no
    views, no face, an empty blend region). The eye/lid texels are verified byte-identical to the
    base before anything is written.
    """
    base_png, photo, out_png = Path(base_png), Path(photo), Path(out_png)
    views = head_views(head_dir)
    for key, path in views.items():
        if not path.is_file():
            raise ProjectError(f"no {key} view at {path}: run prepare_head on the base head first")
    warnings: list[str] = []

    with Image.open(base_png) as image:
        base_mode = image.mode
        base = np.asarray(image.convert("RGBA"), dtype=np.uint8).copy()
    tex_h, tex_w = base.shape[:2]
    if tex_h != tex_w:
        raise ProjectError(f"base texture must be square, got {tex_w}x{tex_h}")

    u, v, head = read_uv_pass(views["uv"])
    view_h, view_w = head.shape
    if view_h != view_w:
        raise ProjectError("the front views must be square")
    render_points = _points(views["landmarks"])
    with Image.open(views["front"]) as image:
        if image.size != (view_w, view_h):
            scale = view_w / float(image.size[0])
            render_points = render_points * scale
    photo_points = _points(photo_landmarks)

    # 1. The photo in the front view.
    dst = extend_landmarks(render_points)
    src = extend_landmarks(photo_points)
    warped = warp_face(photo, src, dst, out_size=view_w).astype(np.float64)
    photo_alpha = warped[..., 3] / 255.0

    # 2. The blend weight in the front view: the warped face, feathered inwards from its edge, eyes 0.
    face = ((photo_alpha > 0.5) & head).astype(np.uint8)
    face_width = float(np.linalg.norm(render_points[16] - render_points[0])) or 1.0
    feather = max(2.0, edge_feather * face_width)
    distance = cv2.distanceTransform(face, cv2.DIST_L2, 5)
    weight = np.clip(distance / feather, 0.0, 1.0)
    eyes_view = _eye_mask(render_points, head.shape)
    weight[eyes_view > 0] = 0.0
    open_ratio = mouth_open_ratio(photo_points)
    if open_ratio > MOUTH_OPEN_RATIO:
        lips_view = _lips_mask(render_points, head.shape).astype(np.float32)
        lips_soft = cv2.GaussianBlur(lips_view, (0, 0), max(1.0, 0.02 * face_width))
        weight *= 1.0 - np.clip(np.maximum(lips_view, lips_soft), 0.0, 1.0)
        warnings.append(f"the photo's mouth is open (ratio {open_ratio:.2f}); the base keeps its own lips")
    weight *= photo_alpha
    if not (weight > 0).any():
        raise ProjectError("the photo does not overlap the head in the front view")

    # 3. Back-project onto the texture.
    pick = head & ((weight > 0) | (eyes_view > 0))
    tx = np.clip((u[pick] * tex_w).astype(np.int64), 0, tex_w - 1)
    ty = np.clip(((1.0 - v[pick]) * tex_h).astype(np.int64), 0, tex_h - 1)
    colours = warped[..., :3][pick]
    w = weight[pick]
    num, den, hits = _splat(tx, ty, colours, w, tex_w)
    texel_ratio = view_w / float(tex_w)
    colour, uv_weight = _fill(num, den, hits, sigma=max(1.0, 2.0 / texel_ratio))

    # Eyes in texel space: every texel an eye pixel landed on, grown a little, is the base's own.
    eye_hits = np.zeros(tex_w * tex_h, dtype=np.float64)
    eye_pick = (eyes_view > 0)[pick]
    if eye_pick.any():
        eye_hits = np.bincount((ty * tex_w + tx)[eye_pick], minlength=tex_w * tex_h)
    eyes_uv = (eye_hits.reshape(tex_h, tex_w) > 0).astype(np.uint8)
    eyes_uv = cv2.morphologyEx(eyes_uv, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    eyes_uv = cv2.dilate(eyes_uv, np.ones((3, 3), np.uint8)) > 0
    if not eyes_uv.any():
        # The blink rule cannot be checked without them, so nothing is painted (as `compose.paint`).
        raise ProjectError("no eye texels were found through the front view; refusing to paint a face "
                           "whose eyes and lids cannot be protected")
    # Soften the weight once more in texel space, then pin the eyes.
    uv_weight = cv2.GaussianBlur(uv_weight, (0, 0), max(1.0, 0.004 * tex_w))
    uv_weight[eyes_uv] = 0.0
    region = uv_weight > 0.02
    if not region.any():
        raise ProjectError("the projection covers no texel")

    # 4. Tone match to the base's skin at the blend edge, then de-light.
    painted = colour
    # A boolean keeps its pre-M-2466 meaning: True is the UV painter's full Lab match (M-2564 F3).
    # Only real bools map (1 and 0 are not accepted as modes).
    if isinstance(tone_match, bool) or tone_match is None:
        mode = "full" if tone_match is True else "off"
    else:
        mode = tone_match
    if mode not in ("ring", "full", "off"):
        raise ProjectError(f"unknown tone_match {tone_match!r}: ring, full or off")
    ring = (uv_weight > 0.02) & (uv_weight < 0.6)
    if mode == "ring":
        if int(ring.sum()) >= 200:
            painted = _ring_shift(colour, base[..., :3].astype(np.float64), ring, region)
        else:
            warnings.append("too few base skin texels at the blend edge to tone-match against")
    elif mode == "full":
        reference = base[..., :3][ring]
        if reference.shape[0] >= 200:
            rgba = np.zeros((tex_h, tex_w, 4), dtype=np.uint8)
            rgba[..., :3] = np.clip(np.rint(colour), 0, 255).astype(np.uint8)
            rgba[..., 3] = np.where(region, 255, 0).astype(np.uint8)
            painted = hsv_or_lab_tone_match(rgba, reference)[..., :3].astype(np.float64)
        else:
            warnings.append("too few base skin texels at the blend edge to tone-match against")
    if delight_sigma > 0:
        painted = _delight(painted, base[..., :3].astype(np.float64), region, delight_sigma * tex_w)

    composite = base.astype(np.float64)
    composite[..., :3] = base[..., :3] * (1.0 - uv_weight[..., None]) + painted * uv_weight[..., None]
    composite = np.clip(np.rint(composite), 0, 255).astype(np.uint8)
    # A real check, not a copy-then-compare (M-2542 F3): the weight is 0 over every eye texel, so the
    # blend itself must give the base there byte for byte; any leak (a blur, a mask bug) fails here.
    check_eyes(composite, base, eyes_uv)

    out_png.parent.mkdir(parents=True, exist_ok=True)
    mode = "RGBA" if base_mode in ("RGBA", "LA") else "RGB"
    Image.fromarray(composite if mode == "RGBA" else composite[..., :3], mode).save(out_png, format="PNG")
    return {
        "ok": True,
        "out": str(out_png),
        "coverage": round(float((uv_weight > 0.5).mean()), 6),
        "eye_texels": int(eyes_uv.sum()),
        "mouth_open": round(open_ratio, 4),
        "warnings": warnings,
    }
