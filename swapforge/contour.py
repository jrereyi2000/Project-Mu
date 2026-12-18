"""Landmark contour mask, distance-transform feather and Poisson blend (W2.6).

The W2 rectangular box mask is replaced here by a contour mask built from the
target's own face landmarks (jaw, chin, ears, hairline and neck sides).  A
distance transform drives the feather so the mask edge is a smooth contour
rather than a straight face-box edge.  :func:`poisson_blend` uses OpenCV's
``seamlessClone`` when the optional image environment is available and falls
back to a deterministic stdlib Poisson solver otherwise.  A deterministic
grain field matches the target's high-frequency noise.

Core modules import only the standard library at module import time; optional
``cv2``/``numpy`` imports happen lazily inside the functions that need them.
"""

from __future__ import annotations

import array
import math
from typing import Any, Mapping, Optional, Sequence

from swapforge import crop
from swapforge.raster import Image

#: Mask extends below the chin to the upper neck (fraction of face box height).
NECK_EXTENSION = 0.12
#: Upper neck half-width as a fraction of the face box width.
NECK_HALF_WIDTH = 0.27
#: Hairline dome height above the face-box top as a fraction of height.
DOME_RISE = 0.26
#: Contour expansion around the face centre so the landmark silhouette keeps
#: the whole swapped hairline/ear/jaw region (still a curved contour).
CONTOUR_EXPAND = 1.06
#: Landmark indices (InsightFace 2d106) forming the face silhouette, ordered
#: from the left temple down the left jaw, across the chin, up the right jaw
#: and back to the right temple.
_LEFT_SIDE = (9, 10, 11, 12, 13, 14, 15, 16)
_LEFT_JAW = (2, 3, 4, 5, 6)
_RIGHT_JAW = (23, 22, 21, 20, 19, 18)
_RIGHT_SIDE = (32, 31, 30, 29, 28, 27, 26, 25)


def normalise_landmarks(landmarks: Any) -> Optional[list[tuple[float, float]]]:
    """Return a list of ``(x, y)`` landmark points, or ``None`` if unusable."""
    if not landmarks:
        return None
    pts: list[tuple[float, float]] = []
    try:
        for item in landmarks:
            if isinstance(item, Mapping):
                x, y = item.get("x"), item.get("y")
            else:
                if len(item) < 2:
                    return None
                x, y = item[0], item[1]
            pts.append((float(x), float(y)))
    except (TypeError, ValueError):
        return None
    return pts if len(pts) >= 33 else None


def _dome_points(cx: float, top_y: float, half_w: float,
                 rise: float, steps: int = 12
                 ) -> list[tuple[float, float]]:
    """Return points arcing right -> top -> left over the forehead/hairline."""
    centre_y = top_y + rise
    points: list[tuple[float, float]] = []
    for i in range(steps + 1):
        angle = math.pi * i / steps  # 0 (right) -> pi (left)
        x = cx + half_w * math.cos(angle)
        y = centre_y - rise * math.sin(angle)
        points.append((x, y))
    return points


def face_mask_polygon(box: Mapping[str, Any],
                      landmarks: Optional[Sequence[Sequence[float]]] = None
                      ) -> list[tuple[float, float]]:
    """Return the contour paste polygon: hairline -> ears/jaw -> upper neck.

    Uses the target's own 106-point face landmarks when available (jaw, chin,
    ears and cheek silhouette); otherwise falls back to a deterministic
    oval/jaw contour derived from the face box.  The returned polygon is never
    a rectangle: top corners are rounded by the hairline dome and the bottom
    tapers into the upper neck, never the chest.
    """
    b = crop.normalise_box(box)
    x, y, w, h = b["x"], b["y"], b["w"], b["h"]
    cx, cy, rx, ry = crop.box_ellipse(b)
    neck_y = y + (1.0 + NECK_EXTENSION) * h
    nw = NECK_HALF_WIDTH * w
    bottom = [
        (cx - nw * 0.82, neck_y),
        (cx - nw * 0.45, neck_y + 0.015 * h),
        (cx + nw * 0.45, neck_y + 0.015 * h),
        (cx + nw * 0.82, neck_y),
    ]
    pts = normalise_landmarks(landmarks)
    if pts is not None and len(pts) >= 106:
        left_top = pts[1]
        right_top = pts[17]
        left_side = [pts[i] for i in _LEFT_SIDE]
        left_jaw = [pts[i] for i in _LEFT_JAW]
        right_jaw = [pts[i] for i in _RIGHT_JAW]
        right_side = [pts[i] for i in _RIGHT_SIDE]
        dome = _dome_points(cx, y - 0.01 * h, 0.45 * w,
                            DOME_RISE * h + 0.01 * h)
        polygon = [left_top]
        polygon += left_side
        polygon += left_jaw
        polygon.append((cx - nw, y + 1.02 * h))
        polygon += bottom
        polygon.append((cx + nw, y + 1.02 * h))
        polygon += right_jaw
        polygon += right_side
        polygon.append(right_top)
        polygon += dome
        return _expand_contour(polygon, cx, cy, y + 0.98 * h)

    # Deterministic box-derived contour fallback (mock backend / no landmarks).
    left_top = (cx - 0.48 * w, y + 0.24 * h)
    right_top = (cx + 0.48 * w, y + 0.24 * h)
    left_side = [
        (cx - 0.46 * w, y + 0.42 * h),
        (cx - 0.44 * w, y + 0.62 * h),
        (cx - 0.40 * w, y + 0.78 * h),
        (cx - 0.30 * w, y + 0.90 * h),
    ]
    right_side = [(2 * cx - px, py) for px, py in reversed(left_side)]
    left_base = (cx - nw, y + 1.02 * h)
    right_base = (cx + nw, y + 1.02 * h)
    dome = _dome_points(cx, y - 0.01 * h, 0.45 * w,
                        DOME_RISE * h + 0.01 * h)
    polygon = [left_top]
    polygon += left_side
    polygon.append(left_base)
    polygon += bottom
    polygon.append(right_base)
    polygon += right_side
    polygon.append(right_top)
    polygon += dome
    return _expand_contour(polygon, cx, cy, y + 0.98 * h)


def _expand_contour(polygon: list[tuple[float, float]], cx: float, cy: float,
                    face_bottom: float) -> list[tuple[float, float]]:
    """Scale face-region contour points slightly outward from its centre."""
    factor = CONTOUR_EXPAND
    if factor == 1.0:
        return polygon
    out: list[tuple[float, float]] = []
    for px, py in polygon:
        if py <= face_bottom:
            out.append((cx + (px - cx) * factor, cy + (py - cy) * factor))
        else:
            out.append((px, py))
    return out


def jaw_polygon(box: Mapping[str, Any],
                landmarks: Optional[Sequence[Sequence[float]]] = None
                ) -> list[tuple[float, float]]:
    """Return only the lower jawline/chin contour points for seam QA."""
    b = crop.normalise_box(box)
    x, y, w, h = b["x"], b["y"], b["w"], b["h"]
    cx, cy, rx, ry = crop.box_ellipse(b)
    pts = normalise_landmarks(landmarks)
    if pts is not None and len(pts) >= 106:
        return ([pts[i] for i in _LEFT_JAW] + [pts[0]] +
                [pts[i] for i in _RIGHT_JAW])
    # Fallback: lower half of the face contour oval.
    jaw: list[tuple[float, float]] = []
    for i in range(9):
        angle = math.pi * (1.0 - i / 8.0)  # left -> bottom -> right
        px = cx + 0.44 * w * math.cos(angle)
        py = y + 0.48 * h + 0.46 * h * math.sin(angle)
        jaw.append((px, py))
    return jaw


def rasterize_polygon(polygon: Sequence[Sequence[float]], width: int,
                      height: int) -> tuple[bytearray, tuple[int, int, int, int]]:
    """Rasterise ``polygon`` with the even-odd rule into a 0/1 byte mask.

    Returns ``(mask, (x0, y0, x1, y1))`` with the integer bounding box of the
    polygon clipped to the image.
    """
    n = width * height
    mask = bytearray(n)
    if not polygon:
        return mask, (0, 0, 0, 0)
    xs = [float(p[0]) for p in polygon]
    ys = [float(p[1]) for p in polygon]
    x0 = max(0, int(math.floor(min(xs))))
    x1 = min(width, int(math.ceil(max(xs))) + 1)
    y0 = max(0, int(math.floor(min(ys))))
    y1 = min(height, int(math.ceil(max(ys))) + 1)
    if x1 <= x0 or y1 <= y0:
        return mask, (0, 0, 0, 0)
    edges: list[tuple[float, float, float, float]] = []
    m = len(polygon)
    for i in range(m):
        ax, ay = float(polygon[i][0]), float(polygon[i][1])
        bx, by = float(polygon[(i + 1) % m][0]), float(polygon[(i + 1) % m][1])
        if ay == by:
            continue
        if ay > by:
            ax, ay, bx, by = bx, by, ax, ay
        edges.append((ax, ay, bx, by))
    for yy in range(y0, y1):
        sy = yy + 0.5
        crossings: list[float] = []
        for ax, ay, bx, by in edges:
            if ay <= sy < by:
                t = (sy - ay) / (by - ay)
                crossings.append(ax + t * (bx - ax))
        if len(crossings) < 2:
            continue
        crossings.sort()
        row = yy * width
        for i in range(0, len(crossings) - 1, 2):
            xa = max(x0, int(math.ceil(crossings[i] - 0.5)))
            xb = min(x1, int(math.ceil(crossings[i + 1] - 0.5)))
            if xb > xa:
                mask[row + xa:row + xb] = b"\x01" * (xb - xa)
    return mask, (x0, y0, x1, y1)


def face_mask(box: Mapping[str, Any], width: int, height: int,
              landmarks: Optional[Sequence[Sequence[float]]] = None
              ) -> tuple[bytearray, tuple[int, int, int, int]]:
    """Build the contour face mask for an image of ``width`` x ``height``."""
    return rasterize_polygon(face_mask_polygon(box, landmarks), width, height)


def _smoothstep(t: float) -> float:
    if t <= 0.0:
        return 0.0
    if t >= 1.0:
        return 1.0
    return t * t * (3.0 - 2.0 * t)


def _feather_weights_stdlib(mask: bytearray, width: int, height: int,
                            feather_px: float) -> array.array:
    """Two-pass chamfer distance transform + smoothstep feather (stdlib)."""
    inf = 1.0e9
    n = width * height
    dist = [inf if mask[i] else 0.0 for i in range(n)]
    diag = math.sqrt(2.0)
    # Forward pass.
    for y in range(height):
        row = y * width
        for x in range(width):
            i = row + x
            if not mask[i]:
                continue
            best = dist[i]
            if x > 0 and dist[i - 1] + 1.0 < best:
                best = dist[i - 1] + 1.0
            if y > 0:
                up = i - width
                if dist[up] + 1.0 < best:
                    best = dist[up] + 1.0
                if x > 0 and dist[up - 1] + diag < best:
                    best = dist[up - 1] + diag
                if x + 1 < width and dist[up + 1] + diag < best:
                    best = dist[up + 1] + diag
            dist[i] = best
    # Backward pass.
    for y in range(height - 1, -1, -1):
        row = y * width
        for x in range(width - 1, -1, -1):
            i = row + x
            if not mask[i]:
                continue
            best = dist[i]
            if x + 1 < width and dist[i + 1] + 1.0 < best:
                best = dist[i + 1] + 1.0
            if y + 1 < height:
                down = i + width
                if dist[down] + 1.0 < best:
                    best = dist[down] + 1.0
                if x > 0 and dist[down - 1] + diag < best:
                    best = dist[down - 1] + diag
                if x + 1 < width and dist[down + 1] + diag < best:
                    best = dist[down + 1] + diag
            dist[i] = best
    feather = max(1.0e-6, float(feather_px))
    out = array.array("f", [0.0]) * n
    for i in range(n):
        if mask[i]:
            out[i] = _smoothstep(dist[i] / feather)
    return out


def distance_feather(mask: bytearray, width: int, height: int,
                     feather_px: float) -> array.array:
    """Return per-pixel feather weights in ``[0, 1]`` from a distance transform.

    Interior mask pixels ramp from 0 at the contour boundary to 1 at
    ``feather_px`` inside; pixels outside the mask are 0.
    """
    feather = max(1.0e-6, float(feather_px))
    if not any(mask):
        return array.array("f", [0.0]) * (width * height)
    try:
        import cv2  # type: ignore
        import numpy as np  # type: ignore
    except Exception:
        return _feather_weights_stdlib(mask, width, height, feather)
    binary = np.frombuffer(bytes(mask), dtype=np.uint8).reshape(
        (height, width)).copy()
    dist = cv2.distanceTransform(binary, cv2.DIST_L2, 5)
    t = np.clip(dist / feather, 0.0, 1.0)
    weights = (t * t * (3.0 - 2.0 * t)).astype(np.float32)
    return array.array("f", weights.ravel())


def _grain_value(x: int, y: int, seed: int) -> float:
    """Deterministic pseudo-noise in ``[-1, 1]`` for pixel (x, y)."""
    h = (x * 374761393 + y * 668265263 + seed * 362437) & 0xFFFFFFFF
    h = ((h ^ (h >> 13)) * 1274126177) & 0xFFFFFFFF
    h = (h ^ (h >> 16)) & 0xFFFFFFFF
    return ((h & 0xFFFF) / 65535.0) * 2.0 - 1.0


def grain_amplitude(image: Image, box: Mapping[str, Any]) -> float:
    """Estimate target skin/face grain amplitude from the face interior."""
    b = crop.normalise_box(box)
    x0, y0, bw, bh = crop.clamp_box(b, image.width, image.height)
    x1, y1 = x0 + bw, y0 + bh
    step = max(1, min(bw, bh) // 80)
    px = image.pixels
    w = image.width
    total = 0.0
    total_sq = 0.0
    n = 0
    for y in range(max(1, y0 + 2), min(image.height - 1, y0 + int(0.75 * bh))):
        row = y * w
        for x in range(max(1, x0 + 2), min(image.width - 1, x0 + int(0.75 * bw))):
            if (x - x0) % step or (y - y0) % step:
                continue
            centre = (row + x) * 3
            luma = (0.299 * px[centre] + 0.587 * px[centre + 1] +
                    0.114 * px[centre + 2])
            neigh = (row + x - 1) * 3
            left = (0.299 * px[neigh] + 0.587 * px[neigh + 1] +
                    0.114 * px[neigh + 2])
            neigh = (row + x + 1) * 3
            right = (0.299 * px[neigh] + 0.587 * px[neigh + 1] +
                     0.114 * px[neigh + 2])
            neigh = (row + x - w) * 3
            up = (0.299 * px[neigh] + 0.587 * px[neigh + 1] +
                  0.114 * px[neigh + 2])
            neigh = (row + x + w) * 3
            down = (0.299 * px[neigh] + 0.587 * px[neigh + 1] +
                    0.114 * px[neigh + 2])
            hp = luma - 0.25 * (left + right + up + down)
            total += hp
            total_sq += hp * hp
            n += 1
    if n < 4:
        return 1.0
    mean = total / n
    var = max(0.0, total_sq / n - mean * mean)
    return max(0.6, min(4.0, 0.55 * math.sqrt(var)))


def _poisson_stdlib(target: Image, source: Image, mask: bytearray,
                    weights: array.array, bbox: tuple[int, int, int, int],
                    grain: float, seed: int) -> Image:
    """Deterministic stdlib gradient-domain Poisson blend over the mask ROI."""
    width, height = target.width, target.height
    x0, y0, x1, y1 = bbox
    if x1 <= x0 or y1 <= y0:
        return target.copy()
    rw, rh = x1 - x0, y1 - y0
    tpx, spx = target.pixels, source.pixels
    # Working arrays per channel for the ROI plus a 1px border from target.
    u_channels: list[list[float]] = []
    for c in range(3):
        u = [0.0] * (rw * rh)
        for ly in range(rh):
            gy = y0 + ly
            trow = (gy * width + x0) * 3
            srow = (gy * width + x0) * 3
            out_row = ly * rw
            for lx in range(rw):
                gx = x0 + lx
                gi = (gy * width + gx) * 3
                if mask[gy * width + gx]:
                    u[out_row + lx] = spx[gi + c]
                else:
                    u[out_row + lx] = tpx[gi + c]
        u_channels.append(u)
    # Gauss-Seidel iterations solving Dirichlet Poisson inside the mask.
    iterations = 64
    for _ in range(iterations):
        max_change = 0.0
        for c in range(3):
            u = u_channels[c]
            for ly in range(rh):
                gy = y0 + ly
                for lx in range(rw):
                    gx = x0 + lx
                    gidx = gy * width + gx
                    if not mask[gidx]:
                        continue
                    # Source Laplacian contribution at this pixel (the source
                    # is clamped at the image border).
                    si = gidx * 3 + c
                    s_lap = 4.0 * spx[si]
                    u_sum = 0.0
                    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                        nx, ny = gx + dx, gy + dy
                        if not (0 <= nx < width and 0 <= ny < height):
                            continue
                        si_n = (ny * width + nx) * 3 + c
                        s_lap -= spx[si_n]
                        if x0 <= nx < x1 and y0 <= ny < y1:
                            u_sum += u[(ny - y0) * rw + (nx - x0)]
                        else:
                            u_sum += tpx[si_n]
                    row_i = ly * rw + lx
                    value = (u_sum + s_lap) / 4.0
                    change = abs(value - u[row_i])
                    if change > max_change:
                        max_change = change
                    u[row_i] = value
        if max_change < 0.01:
            break
    out = target.copy()
    opx = out.pixels
    for ly in range(rh):
        gy = y0 + ly
        for lx in range(rw):
            gx = x0 + lx
            gi = gy * width + gx
            if not mask[gi]:
                continue
            wgt = weights[gi]
            idx = gi * 3
            g = 0.0
            if grain > 0.0:
                g = grain * _grain_value(gx, gy, seed) * wgt
            for c in range(3):
                poisson_val = u_channels[c][ly * rw + lx]
                # Boundary band follows the Poisson solution; interior
                # retains the colour-matched source to protect identity.
                blended = (spx[idx + c] + (1.0 - wgt) *
                           (poisson_val - spx[idx + c]) + g)
                v = int(blended + 0.5)
                opx[idx + c] = 0 if v < 0 else (255 if v > 255 else v)
    return out


def poisson_blend(target: Image, source: Image, mask: bytearray,
                  *, weights: Optional[array.array] = None,
                  bbox: Optional[tuple[int, int, int, int]] = None,
                  feather_px: float = 6.0, grain: float = 0.0,
                  seed: int = 1) -> Image:
    """Blend ``source`` into ``target`` through ``mask`` in gradient domain.

    Uses ``cv2.seamlessClone`` (NORMAL_CLONE) when OpenCV + numpy are
    available and an iterative Dirichlet Poisson solver otherwise.  The blend
    is then ramped with the distance-transform feather and matched with
    deterministic grain so the contour edge has no hard discontinuity.
    """
    width, height = target.width, target.height
    if source.width != width or source.height != height:
        source = source.resize(width, height)
    if weights is None:
        weights = distance_feather(mask, width, height, feather_px)
    if bbox is None:
        xs: list[int] = []
        ys: list[int] = []
        for y in range(height):
            row = y * width
            for x in range(width):
                if mask[row + x]:
                    xs.append(x)
                    ys.append(y)
        if not xs:
            return target.copy()
        bbox = (min(xs), min(ys), max(xs) + 1, max(ys) + 1)
    x0, y0, x1, y1 = bbox
    if x1 <= x0 or y1 <= y0:
        return target.copy()
    try:
        import cv2  # type: ignore
        import numpy as np  # type: ignore
    except Exception:
        return _poisson_stdlib(target, source, mask, weights, bbox,
                               grain, seed)
    t_arr = np.frombuffer(bytes(target.pixels), dtype=np.uint8).reshape(
        (height, width, 3))
    s_arr = np.frombuffer(bytes(source.pixels), dtype=np.uint8).reshape(
        (height, width, 3))
    m_arr = np.frombuffer(bytes(mask), dtype=np.uint8).reshape(
        (height, width)) * 255
    dst_bgr = t_arr[:, :, ::-1].copy()
    src_bgr = s_arr[:, :, ::-1].copy()
    centre = (int(round((x0 + x1 - 1) / 2.0)),
              int(round((y0 + y1 - 1) / 2.0)))
    try:
        blended_bgr = cv2.seamlessClone(
            src_bgr, dst_bgr, m_arr, centre, cv2.NORMAL_CLONE)
        poisson = blended_bgr[:, :, ::-1].astype(np.float32)
        w_arr = np.frombuffer(weights, dtype=np.float32).reshape(
            (height, width))
        t_f = t_arr.astype(np.float32)
        s_f = s_arr.astype(np.float32)
        mask_bool = np.frombuffer(bytes(mask), dtype=np.uint8).reshape(
            (height, width)) > 0
        # Boundary band follows the Poisson solution; interior retains the
        # colour-matched source so face identity/texture is preserved.
        interior = s_f + (1.0 - w_arr[:, :, None]) * (poisson - s_f)
        out = np.where(mask_bool[:, :, None], interior, t_f)
        if grain > 0.0:
            ys_grid, xs_grid = np.mgrid[0:height, 0:width]
            h = (xs_grid.astype(np.uint64) * np.uint64(374761393) +
                 ys_grid.astype(np.uint64) * np.uint64(668265263) +
                 np.uint64(seed) * np.uint64(362437)) & np.uint64(0xFFFFFFFF)
            h = ((h ^ (h >> np.uint64(13))) * np.uint64(1274126177)) & np.uint64(0xFFFFFFFF)
            h = (h ^ (h >> np.uint64(16))) & np.uint64(0xFFFFFFFF)
            noise = ((h & np.uint64(0xFFFF)).astype(np.float32) /
                     65535.0) * 2.0 - 1.0
            grain_field = (grain * noise * w_arr *
                           mask_bool.astype(np.float32))
            out += grain_field[:, :, None]
        out = np.clip(out + 0.5, 0.0, 255.0).astype(np.uint8)
        return Image(width, height, out.tobytes())
    except Exception:
        return _poisson_stdlib(target, source, mask, weights, bbox,
                               grain, seed)


def mask_is_rectangular(mask: bytearray, width: int, height: int,
                        box: Mapping[str, Any]) -> bool:
    """True if ``mask`` fills the expanded face box almost like a rectangle."""
    b = crop.normalise_box(box)
    ex = crop.expand_box(b)
    x0, y0, bw, bh = crop.clamp_box(ex, width, height)
    total = bw * bh
    if total <= 0:
        return False
    filled = 0
    for y in range(y0, y0 + bh):
        row = y * width
        for x in range(x0, x0 + bw):
            filled += mask[row + x]
    corners = []
    for cx, cy in ((x0 + 2, y0 + 2), (x0 + bw - 3, y0 + 2),
                   (x0 + 2, y0 + bh - 3), (x0 + bw - 3, y0 + bh - 3)):
        if 0 <= cx < width and 0 <= cy < height:
            corners.append(mask[cy * width + cx])
    return filled / total > 0.90 and all(corners)


__all__ = [
    "NECK_EXTENSION",
    "NECK_HALF_WIDTH",
    "DOME_RISE",
    "normalise_landmarks",
    "face_mask_polygon",
    "jaw_polygon",
    "rasterize_polygon",
    "face_mask",
    "distance_feather",
    "grain_amplitude",
    "poisson_blend",
    "mask_is_rectangular",
]
