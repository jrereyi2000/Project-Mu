"""Warp a player's headshot onto a base head's colour-texture layout (Tier T, U3).

The painter (``compose.py``) needs the photo's face sitting exactly where the base
head's UV texture puts its own features, so that the keep-mask can hand back the
base's eyes/lids, ears, lips and neck band without a visible jump. This module does
that 2D step and the skin-tone correction that hides the neck seam. Nothing here
touches 3D, the PC, the network or a model download.

Two public functions:

* :func:`warp_face` -- piecewise-affine warp of the photo's face region onto the
  destination (canonical) landmarks, returned as an RGBA image at ``out_size``.
* :func:`hsv_or_lab_tone_match` -- mean/standard-deviation transfer in CIELAB, so
  the warped photo's skin matches the base's own skin.

Landmark contract
-----------------
Both landmark arrays are ``(N, 2)`` in pixels, one point per face feature, in the
same order (the 68-point iBUG order used by the rest of the facescan package; a
478-point set works too because the warp only needs matching pairs). Coordinates
are in the *photo's* pixel space for ``src_landmarks`` and in the *output's* pixel
space for ``dst_landmarks``. A landmark array whose values all fall in ``0..1`` is
read as normalised and scaled to the image, which keeps a JSON landmark file
portable between texture sizes.

Implementation notes
--------------------
* A Delaunay triangulation of the source points gives the piecewise-affine map:
  within each triangle the mapping is affine, and every landmark vertex therefore
  lands exactly on its destination point (no smoothing, unlike a TPS fit).
* Sampling is bilinear in premultiplied alpha, so a background-removed headshot
  (``headshots/process_headshots.py`` writes transparent WebP cut-outs) does not
  grow a dark halo at the cut edge. Outside the destination convex hull alpha is
  0, which lets the base texture show through untouched.
* The warp is numpy + scipy (``scipy.spatial.Delaunay``) and PIL only. OpenCV is
  already a project dependency but is not needed here, so this module has no
  version-sensitive drawing calls.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image
from scipy.spatial import Delaunay, QhullError

__all__ = ["warp_face", "hsv_or_lab_tone_match"]

#: Landmarks are read as normalised when every value fits in this box.
_NORMALISED_MAX = 1.5

#: Minimum number of opaque pixels for a stable mean/std fit.
_MIN_TONE_PIXELS = 16

#: sRGB (D65) constants for the CIELAB conversion.
_D65 = np.array([0.95047, 1.0, 1.08883], dtype=np.float64)
_RGB2XYZ = np.array(
    [
        [0.4124564, 0.3575761, 0.1804375],
        [0.2126729, 0.7151522, 0.0721750],
        [0.0193339, 0.1191920, 0.9503041],
    ],
    dtype=np.float64,
)
_XYZ2RGB = np.linalg.inv(_RGB2XYZ)
_LAB_EPS = 216.0 / 24389.0
_LAB_KAPPA = 24389.0 / 27.0


def _load_rgba(path: Path) -> np.ndarray:
    """Open an image as an ``(H, W, 4)`` uint8 array."""
    if not path.exists():
        raise FileNotFoundError(f"image not found: {path}")
    with Image.open(path) as im:
        return np.asarray(im.convert("RGBA"), dtype=np.uint8).copy()


def _coerce_points(points, name: str, width: float, height: float) -> np.ndarray:
    """Validate a landmark array and put it in pixel coordinates.

    ``None``/empty input raises ``ValueError`` with a message the caller can act on
    (the "no landmarks is an error, not a crash" rule); so does a wrong shape, a
    NaN and a set with fewer than the three points a warp needs.
    """
    if points is None:
        raise ValueError(
            f"{name} are required: detect the 68/478-point face landmarks first "
            "(the facescan painter does not run a detector itself)"
        )
    try:
        arr = np.asarray(points, dtype=np.float64)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be an (N, 2) array of pixel coordinates") from exc
    if arr.ndim != 2 or arr.shape[1] != 2:
        raise ValueError(
            f"{name} must be an (N, 2) array of pixel coordinates, got shape {arr.shape}"
        )
    if arr.shape[0] < 3:
        raise ValueError(f"{name} need at least 3 points to build a warp, got {arr.shape[0]}")
    if not np.isfinite(arr).all():
        raise ValueError(f"{name} contain NaN or infinite values")
    if arr.max() <= _NORMALISED_MAX and arr.min() >= -_NORMALISED_MAX:
        # A normalised landmark file (0..1) is scaled to the image it belongs to.
        arr = arr * np.array([float(width), float(height)], dtype=np.float64)
    return arr


def _bilinear(premul: np.ndarray, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
    """Bilinear sample of an ``(H, W, 4)`` float array at float pixel coordinates."""
    height, width = premul.shape[:2]
    x0 = np.floor(xs).astype(np.int64)
    y0 = np.floor(ys).astype(np.int64)
    fx = (xs - x0)[..., None]
    fy = (ys - y0)[..., None]
    x0c = np.clip(x0, 0, width - 1)
    x1c = np.clip(x0 + 1, 0, width - 1)
    y0c = np.clip(y0, 0, height - 1)
    y1c = np.clip(y0 + 1, 0, height - 1)
    v00 = premul[y0c, x0c]
    v10 = premul[y0c, x1c]
    v01 = premul[y1c, x0c]
    v11 = premul[y1c, x1c]
    return (
        v00 * (1.0 - fx) * (1.0 - fy)
        + v10 * fx * (1.0 - fy)
        + v01 * (1.0 - fx) * fy
        + v11 * fx * fy
    )


def warp_face(
    photo: Path,
    src_landmarks: np.ndarray,
    dst_landmarks: np.ndarray,
    out_size: int = 2048,
) -> np.ndarray:
    """Warp ``photo``'s face onto the canonical landmarks and return an RGBA image.

    Parameters
    ----------
    photo:
        Path to the player's headshot. Alpha is respected (a transparent cut-out
        stays transparent), so the base texture shows through outside the face.
    src_landmarks:
        ``(N, 2)`` landmarks detected on ``photo``, in photo pixels (or 0..1).
    dst_landmarks:
        ``(N, 2)`` canonical landmarks of the base head's colour texture, in
        ``out_size`` pixels (or 0..1). Must be the same points in the same order.
    out_size:
        Square output size; 2048 is the tier's working resolution.

    Returns
    -------
    ``(out_size, out_size, 4)`` uint8 RGBA. Alpha is 0 outside the destination
    convex hull and wherever the photo itself was transparent.

    Raises
    ------
    ValueError
        Missing/mismatched/degenerate landmarks (never an AttributeError from deep
        inside numpy).
    FileNotFoundError
        The photo does not exist.
    """
    out_size = int(out_size)
    if out_size <= 0:
        raise ValueError(f"out_size must be a positive integer, got {out_size}")

    photo = Path(photo)
    image = _load_rgba(photo)
    height, width = image.shape[:2]

    src = _coerce_points(src_landmarks, "source landmarks", width, height)
    dst = _coerce_points(dst_landmarks, "destination landmarks", out_size, out_size)
    if src.shape[0] != dst.shape[0]:
        raise ValueError(
            f"source and destination landmarks must have the same count, got "
            f"{src.shape[0]} and {dst.shape[0]}"
        )

    try:
        triangulation = Delaunay(src)
    except QhullError as exc:  # duplicate or collinear points
        raise ValueError(f"source landmarks are degenerate and cannot be triangulated: {exc}") from exc

    # Premultiply once: interpolating straight RGB next to a transparent cut edge
    # darkens it, and the photo pipeline's headshots are cut-outs.
    rgba = image.astype(np.float32)
    alpha = rgba[..., 3:4] / 255.0
    premul = rgba.copy()
    premul[..., :3] = rgba[..., :3] * alpha

    canvas = np.zeros((out_size, out_size, 4), dtype=np.float32)
    written = np.zeros((out_size, out_size), dtype=bool)

    for simplex in triangulation.simplices:
        tri_src = src[simplex]  # (3, 2)
        tri_dst = dst[simplex]  # (3, 2)
        # Destination triangle area: a zero-area triangle (collapsed landmark)
        # cannot cover a pixel.
        edge1 = tri_dst[1] - tri_dst[0]
        edge2 = tri_dst[2] - tri_dst[0]
        if abs(edge1[0] * edge2[1] - edge1[1] * edge2[0]) < 0.5:
            continue

        x0 = max(0, int(np.floor(tri_dst[:, 0].min())))
        x1 = min(out_size, int(np.ceil(tri_dst[:, 0].max())) + 1)
        y0 = max(0, int(np.floor(tri_dst[:, 1].min())))
        y1 = min(out_size, int(np.ceil(tri_dst[:, 1].max())) + 1)
        if x0 >= x1 or y0 >= y1:
            continue

        grid_y, grid_x = np.mgrid[y0:y1, x0:x1]
        px = grid_x.astype(np.float64)
        py = grid_y.astype(np.float64)

        # Inverse affine: destination pixel -> triangle weights -> source pixel.
        basis = np.column_stack((tri_dst[1] - tri_dst[0], tri_dst[2] - tri_dst[0]))
        try:
            inv_basis = np.linalg.inv(basis)
        except np.linalg.LinAlgError:  # pragma: no cover - area check already caught it
            continue
        rel_x = px - tri_dst[0, 0]
        rel_y = py - tri_dst[0, 1]
        weight1 = inv_basis[0, 0] * rel_x + inv_basis[0, 1] * rel_y
        weight2 = inv_basis[1, 0] * rel_x + inv_basis[1, 1] * rel_y
        eps = 1e-6
        inside = (weight1 >= -eps) & (weight2 >= -eps) & (weight1 + weight2 <= 1.0 + eps)
        if not inside.any():
            continue

        src_x = tri_src[0, 0] + weight1 * (tri_src[1, 0] - tri_src[0, 0]) + weight2 * (
            tri_src[2, 0] - tri_src[0, 0]
        )
        src_y = tri_src[0, 1] + weight1 * (tri_src[1, 1] - tri_src[0, 1]) + weight2 * (
            tri_src[2, 1] - tri_src[0, 1]
        )
        inside &= (src_x >= 0.0) & (src_x <= width - 1) & (src_y >= 0.0) & (src_y <= height - 1)
        if not inside.any():
            continue

        sub_canvas = canvas[y0:y1, x0:x1]
        sub_written = written[y0:y1, x0:x1]
        write = inside & ~sub_written
        if not write.any():
            continue

        samples = _bilinear(premul, src_x, src_y)
        sub_canvas[write] = samples[write]
        sub_written[write] = True

    out_alpha = canvas[..., 3]
    out_rgb = np.zeros_like(canvas[..., :3])
    # canvas alpha is 0..255 while the premultiplied RGB it divides is already in
    # 0..255, hence the *255.
    np.divide(
        canvas[..., :3] * 255.0,
        np.maximum(out_alpha, 1e-6)[..., None],
        out=out_rgb,
        where=out_alpha[..., None] > 0.0,
    )

    result = np.empty((out_size, out_size, 4), dtype=np.uint8)
    result[..., :3] = np.clip(np.rint(out_rgb), 0, 255).astype(np.uint8)
    result[..., 3] = np.clip(np.rint(out_alpha), 0, 255).astype(np.uint8)
    return result


def _srgb_to_linear(channel: np.ndarray) -> np.ndarray:
    return np.where(channel <= 0.04045, channel / 12.92, ((channel + 0.055) / 1.055) ** 2.4)


def _linear_to_srgb(channel: np.ndarray) -> np.ndarray:
    channel = np.clip(channel, 0.0, None)
    return np.where(channel <= 0.0031308, channel * 12.92, 1.055 * channel ** (1.0 / 2.4) - 0.055)


def _rgb_to_lab(rgb: np.ndarray) -> np.ndarray:
    """sRGB in 0..1 ``(N, 3)`` to CIELAB (D65)."""
    linear = _srgb_to_linear(np.clip(rgb, 0.0, 1.0))
    xyz = (linear @ _RGB2XYZ.T) / _D65
    f = np.where(xyz > _LAB_EPS, np.cbrt(xyz), (_LAB_KAPPA * xyz + 16.0) / 116.0)
    lightness = 116.0 * f[:, 1] - 16.0
    a = 500.0 * (f[:, 0] - f[:, 1])
    b = 200.0 * (f[:, 1] - f[:, 2])
    return np.column_stack((lightness, a, b))


def _lab_to_rgb(lab: np.ndarray) -> np.ndarray:
    """CIELAB (D65) to sRGB in 0..1 ``(N, 3)``."""
    lightness = lab[:, 0]
    fy = (lightness + 16.0) / 116.0
    fx = fy + lab[:, 1] / 500.0
    fz = fy - lab[:, 2] / 200.0
    x = np.where(fx**3 > _LAB_EPS, fx**3, (116.0 * fx - 16.0) / _LAB_KAPPA)
    y = np.where(lightness > 8.0, fy**3, lightness / _LAB_KAPPA)
    z = np.where(fz**3 > _LAB_EPS, fz**3, (116.0 * fz - 16.0) / _LAB_KAPPA)
    xyz = np.column_stack((x, y, z)) * _D65
    linear = xyz @ _XYZ2RGB.T
    return np.clip(_linear_to_srgb(linear), 0.0, 1.0)


def _as_unit_rgb(pixels, name: str) -> np.ndarray:
    """Coerce an image/patch (uint8 or float, with or without alpha) to ``(N, 3)`` 0..1."""
    arr = np.asarray(pixels)
    was_uint8 = arr.dtype == np.uint8
    if arr.ndim == 1:
        if arr.size not in (3, 4):
            raise ValueError(f"{name} must have 3 or 4 channels, got {arr.size}")
        arr = arr.reshape(1, -1)
    if arr.ndim == 2:
        if arr.shape[1] not in (3, 4):
            raise ValueError(f"{name} must have 3 or 4 channels, got shape {arr.shape}")
        arr = arr[:, :3]
    elif arr.ndim == 3:
        if arr.shape[2] not in (3, 4):
            raise ValueError(f"{name} must have 3 or 4 channels, got shape {arr.shape}")
        arr = arr[..., :3]
    else:
        raise ValueError(f"{name} must be an image or a list of RGB pixels, got shape {arr.shape}")
    if arr.size == 0:
        raise ValueError(f"{name} is empty")
    values = arr.astype(np.float64)
    if was_uint8:
        values /= 255.0
    elif values.max() > 1.0 + 1e-6:
        values /= 255.0
    return values.reshape(-1, 3)


def hsv_or_lab_tone_match(img: np.ndarray, reference_patch: np.ndarray) -> np.ndarray:
    """Match ``img``'s skin to ``reference_patch``'s in CIELAB (mean and std).

    The seam that gives a 2D cyberface away is the neck: the warped photo's skin
    meets the base's own skin where the keep-mask ends. Transferring the reference
    skin's Lab mean (and, when both sides carry real texture, its standard
    deviation) makes the two meet on the same tone without inventing detail.

    ``img`` may be RGBA; fully transparent pixels are excluded from the fit and
    their alpha is returned unchanged. ``reference_patch`` may be any image, list
    of pixels or flat array of RGB values (3 or 4 channels, uint8 or float).

    The standard deviation is matched only when both sides have usable texture
    (Lab std above 1.0); matching the std to a flat reference would flatten the
    photo's pores and blemishes, which is worse than leaving them alone. The ratio
    is clamped to 0.33..3.0 so a noisy patch cannot blow the image out.

    Returns an array shaped and typed like ``img``.
    """
    arr = np.asarray(img)
    if arr.ndim != 3 or arr.shape[2] not in (3, 4):
        raise ValueError(f"img must be an (H, W, 3|4) image, got shape {arr.shape}")
    if arr.size == 0:
        raise ValueError("img is empty")

    reference = _as_unit_rgb(reference_patch, "reference_patch")
    if reference.shape[0] == 0:
        raise ValueError("reference_patch is empty")

    has_alpha = arr.shape[2] == 4
    scale = 1.0 / 255.0 if arr.dtype == np.uint8 else (1.0 if float(arr.max()) <= 1.0 + 1e-6 else 1.0 / 255.0)
    rgb_unit = arr[..., :3].astype(np.float64) * scale
    flat = rgb_unit.reshape(-1, 3)

    if has_alpha:
        opaque = arr[..., 3].reshape(-1) > 8
        visible = arr[..., 3].reshape(-1) > 0
    else:
        opaque = np.ones(flat.shape[0], dtype=bool)
        visible = opaque
    if int(opaque.sum()) < _MIN_TONE_PIXELS:
        # Nothing visible to fit (a fully transparent warp): leave it untouched.
        return arr.copy()

    lab_image = _rgb_to_lab(flat[opaque])
    lab_reference = _rgb_to_lab(reference)
    mean_image = lab_image.mean(axis=0)
    mean_reference = lab_reference.mean(axis=0)
    std_image = lab_image.std(axis=0)
    std_reference = lab_reference.std(axis=0)

    ratio = np.ones(3, dtype=np.float64)
    if std_image.min() > 1.0 and std_reference.min() > 1.0:
        ratio = np.clip(std_reference / std_image, 0.33, 3.0)

    # A 2048x2048 texture is 4.2M pixels; convert in chunks so the intermediate
    # XYZ/f arrays of a CIELAB round trip do not multiply the peak memory, and only
    # where the photo is visible at all (transparent pixels are never composited).
    source = flat[visible]
    lab_out = np.empty_like(source)
    chunk = 1_000_000
    for start in range(0, source.shape[0], chunk):
        stop = min(start + chunk, source.shape[0])
        lab_out[start:stop] = (_rgb_to_lab(source[start:stop]) - mean_image) * ratio + mean_reference

    matched = np.empty_like(source)
    for start in range(0, source.shape[0], chunk):
        stop = min(start + chunk, source.shape[0])
        matched[start:stop] = _lab_to_rgb(lab_out[start:stop])

    rgb_out = flat.copy()
    rgb_out[visible] = matched
    rgb_out = rgb_out.reshape(arr.shape[:2] + (3,))

    out = np.empty(arr.shape, dtype=np.dtype(arr.dtype))
    if arr.dtype == np.uint8:
        out[..., :3] = np.clip(np.rint(rgb_out * 255.0), 0, 255).astype(np.uint8)
    else:
        out[..., :3] = (rgb_out / scale).astype(arr.dtype)
    if has_alpha:
        out[..., 3] = arr[..., 3]
    return out
