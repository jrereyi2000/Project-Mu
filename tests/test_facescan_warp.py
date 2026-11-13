"""Offline tests for the Tier T face painter (``CYBERFACE_TIER_T_PLAN.md`` U3 / §2.4).

Covered:
- the warp puts a photo's nose landmark exactly on the canonical destination point;
- missing or mismatched landmarks are a clear ``ValueError``, never a crash;
- Lab tone matching narrows the skin difference to the base's own skin;
- the keep-mask covers the base's eyes/lids, lips, mouth corners, ears and neck band,
  and its feather never eats into the eye/lid core;
- ``paint`` writes a 2048x2048 PNG and leaves every masked region byte-identical to
  the base (the eyelid/blink rule of ``CYBERFACE_TUTORIAL_REVIEW.md`` §3.1 row 8);
- ``paint`` refuses a photo with no landmarks and a keep-mask that covers nothing;
- ``preview_side_by_side`` writes the base | painted pair for JR's eye review.

No network, no database, no GPU, no model download. The fixtures are synthetic
images: coloured squares stand in for the features the mask must protect.
"""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image

from headshots.facescan import compose, warp

BASE_SIZE = 2048
PHOTO_SIZE = 768

#: The synthetic texture's own skin, and the photo's (deliberately a different tone).
BASE_SKIN = (150, 108, 86)
PHOTO_SKIN = (212, 168, 140)


def _ibiug68(cx: float, cy: float, width: float, height: float) -> np.ndarray:
    """A plausible 68-point iBUG layout: jaw, brows, nose, eyes, outer/inner lips.

    Index 30 is the nose tip (``(cx, cy + 0.10 * height)``), 36-41/42-47 are the
    eyes, 48-59 the outer lips (48 and 54 the corners) and 60-67 the inner lips.
    """
    points = np.zeros((68, 2), dtype=np.float64)

    # 0-16: jawline from image-left ear level, through the chin, to image-right.
    for i in range(17):
        t = (i - 8) / 8.0
        points[i] = (cx + 0.5 * width * t, cy - 0.15 * height + 0.60 * height * (1.0 - t * t))

    # 17-21 / 22-26: brows.
    for i in range(5):
        u = i / 4.0
        points[17 + i] = (cx - (0.34 - 0.20 * u) * width, cy - (0.30 + 0.05 * np.sin(np.pi * u)) * height)
        points[22 + i] = (cx + (0.14 + 0.20 * u) * width, cy - (0.35 - 0.05 * np.sin(np.pi * u)) * height)

    # 27-30: nose bridge, ending at the tip; 31-35: nostril line.
    for i in range(4):
        u = i / 3.0
        points[27 + i] = (cx, cy - (0.22 - 0.32 * u) * height)
    points[31] = (cx - 0.10 * width, cy + 0.12 * height)
    points[32] = (cx - 0.05 * width, cy + 0.14 * height)
    points[33] = (cx, cy + 0.15 * height)
    points[34] = (cx + 0.05 * width, cy + 0.14 * height)
    points[35] = (cx + 0.10 * width, cy + 0.12 * height)

    # 36-41 / 42-47: eye apertures.
    shape = np.array(
        [[-1.0, 0.0], [-0.5, -1.0], [0.5, -1.0], [1.0, 0.0], [0.5, 1.0], [-0.5, 1.0]]
    )
    for side, centre_x in ((-1.0, cx - 0.22 * width), (1.0, cx + 0.22 * width)):
        for i, (dx, dy) in enumerate(shape):
            index = 36 + i if side < 0 else 42 + i
            points[index] = (centre_x + dx * 0.08 * width, cy - 0.06 * height + dy * 0.04 * height)

    # 48-59: outer lips, starting at the image-left corner; 60-67: inner lips.
    for i in range(12):
        angle = np.pi + 2.0 * np.pi * i / 12.0
        points[48 + i] = (
            cx + np.cos(angle) * 0.16 * width,
            cy + 0.30 * height + np.sin(angle) * 0.09 * height,
        )
    for i in range(8):
        angle = np.pi + 2.0 * np.pi * i / 8.0
        points[60 + i] = (
            cx + np.cos(angle) * 0.10 * width,
            cy + 0.30 * height + np.sin(angle) * 0.05 * height,
        )
    return points


#: Feature probes: (name, (row slice), (column slice)). Each is well inside a region
#: the keep-mask owns, and each stands on a distinctive coloured square in the base.
PROBES = {
    "left_eye": (slice(650, 690), slice(774, 834)),
    "right_eye": (slice(650, 690), slice(1214, 1274)),
    "lips": (slice(1185, 1235), slice(974, 1074)),
    "mouth_corner_left": (slice(1200, 1220), slice(854, 874)),
    "mouth_corner_right": (slice(1200, 1220), slice(1174, 1194)),
    "left_ear": (slice(770, 830), slice(445, 495)),
    "right_ear": (slice(770, 830), slice(1548, 1588)),
    "neck_band": (slice(1750, 1820), slice(900, 1148)),
}


def _noise(rng: np.random.Generator, rows: int, cols: int, base: tuple[int, int, int], sigma: float) -> np.ndarray:
    """A skin patch with a little texture, so mean/std matching has something to fit."""
    patch = np.empty((rows, cols, 3), dtype=np.float64)
    for channel, value in enumerate(base):
        patch[..., channel] = value + rng.normal(0.0, sigma, size=(rows, cols))
    return np.clip(np.rint(patch), 0, 255).astype(np.uint8)


def _build_base_texture() -> np.ndarray:
    """A synthetic 2048² 'base head' texture: skin plus the features the mask keeps."""
    rng = np.random.default_rng(20261113)
    base = _noise(rng, BASE_SIZE, BASE_SIZE, BASE_SKIN, sigma=6.0)
    image = np.empty((BASE_SIZE, BASE_SIZE, 4), dtype=np.uint8)
    image[..., :3] = base
    image[..., 3] = 255

    image[PROBES["left_eye"]] = (0, 255, 0, 255)
    image[PROBES["right_eye"]] = (0, 200, 0, 255)
    image[PROBES["lips"]] = (255, 0, 0, 255)
    image[PROBES["mouth_corner_left"]] = (255, 0, 255, 255)
    image[PROBES["mouth_corner_right"]] = (255, 0, 255, 255)
    image[PROBES["left_ear"]] = (0, 0, 255, 255)
    image[PROBES["right_ear"]] = (0, 0, 255, 255)
    image[PROBES["neck_band"]] = (40, 200, 220, 255)
    return image


def _build_photo() -> np.ndarray:
    """A synthetic headshot cut-out: different layout, different skin, a nose marker."""
    rng = np.random.default_rng(7)
    image = np.zeros((PHOTO_SIZE, PHOTO_SIZE, 4), dtype=np.uint8)
    skin = _noise(rng, PHOTO_SIZE, PHOTO_SIZE, PHOTO_SKIN, sigma=8.0)
    image[..., :3] = skin

    # An opaque head-and-neck cut-out on a transparent background, like the
    # background-removed headshots headshots/process_headshots.py writes.
    grid_y, grid_x = np.mgrid[0:PHOTO_SIZE, 0:PHOTO_SIZE]
    inside = ((grid_x - 384.0) / 231.0) ** 2 + ((grid_y - 360.0) / 322.0) ** 2 <= 1.0
    image[..., 3] = np.where(inside, 255, 0)

    points = _ibiug68(384.0, 360.0, 420.0, 520.0)
    nose_x, nose_y = np.rint(points[30]).astype(int)
    marker = (grid_x - nose_x) ** 2 + (grid_y - nose_y) ** 2 <= 12 * 12
    image[marker & inside, :3] = (255, 255, 0)
    return image


@pytest.fixture(scope="module")
def fixtures(tmp_path_factory):
    directory = tmp_path_factory.mktemp("facescan_warp")
    base_image = _build_base_texture()
    photo_image = _build_photo()

    base_path = directory / "base.png"
    photo_path = directory / "photo.png"
    Image.fromarray(base_image, "RGBA").save(base_path, format="PNG")
    Image.fromarray(photo_image, "RGBA").save(photo_path, format="PNG")

    base_points = _ibiug68(1024.0, 760.0, 1000.0, 1500.0)
    base_landmarks = {
        "size": BASE_SIZE,
        "points": base_points,
        "regions": {
            # Ears are not in the 68-point set: the canonical layout authors them.
            "left_ear": [[420.0, 700.0], [540.0, 700.0], [540.0, 980.0], [420.0, 980.0]],
            "right_ear": [[1508.0, 700.0], [1628.0, 700.0], [1628.0, 980.0], [1508.0, 980.0]],
        },
        "neck_band": [0.82, 1.0],
    }
    photo_points = _ibiug68(384.0, 360.0, 420.0, 520.0)

    return {
        "dir": directory,
        "base_path": base_path,
        "photo_path": photo_path,
        "base_image": base_image,
        "photo_image": photo_image,
        "base_points": base_points,
        "base_landmarks": base_landmarks,
        "photo_points": photo_points,
    }


def test_warp_puts_nose_on_canonical_point(fixtures):
    """A landmark vertex maps exactly: the photo's nose marker lands on the base's nose."""
    base_points = fixtures["base_points"]
    photo_points = fixtures["photo_points"]

    warped = warp.warp_face(
        fixtures["photo_path"], photo_points, base_points, out_size=BASE_SIZE
    )
    assert warped.shape == (BASE_SIZE, BASE_SIZE, 4)
    assert warped.dtype == np.uint8

    nose_x, nose_y = np.rint(base_points[30]).astype(int)
    pixel = warped[nose_y, nose_x]
    assert pixel[3] == 255, "the nose is inside the warped face and must be opaque"
    assert np.abs(pixel[:3].astype(int) - np.array([255, 255, 0])).max() <= 6, (
        f"the nose marker should land on {nose_x},{nose_y}, got {tuple(pixel[:3])}"
    )

    # Outside the destination convex hull there is no photo, so the base shows.
    assert warped[10, 10, 3] == 0
    assert warped[BASE_SIZE - 10, BASE_SIZE - 10, 3] == 0


def test_warp_rejects_missing_or_mismatched_landmarks(fixtures):
    with pytest.raises(ValueError, match="source landmarks are required"):
        warp.warp_face(fixtures["photo_path"], None, fixtures["base_points"])
    with pytest.raises(ValueError, match="destination landmarks are required"):
        warp.warp_face(fixtures["photo_path"], fixtures["photo_points"], None)
    with pytest.raises(ValueError, match="same count"):
        warp.warp_face(fixtures["photo_path"], fixtures["photo_points"][:30], fixtures["base_points"])
    with pytest.raises(ValueError, match="at least 3 points"):
        warp.warp_face(fixtures["photo_path"], [[10.0, 10.0], [20.0, 20.0]], fixtures["base_points"][:2])


def test_tone_match_narrows_the_skin_difference(fixtures):
    photo = fixtures["photo_image"]
    base = fixtures["base_image"]

    # A plain skin patch from the photo and one from the base.
    photo_patch = photo[300:400, 300:400, :3]
    base_patch = base[1500:1600, 200:300, :3]

    before = np.abs(
        photo_patch.reshape(-1, 3).astype(float).mean(axis=0)
        - base_patch.reshape(-1, 3).astype(float).mean(axis=0)
    ).mean()

    matched = warp.hsv_or_lab_tone_match(photo_patch, base_patch)
    after = np.abs(
        matched.reshape(-1, 3).astype(float).mean(axis=0)
        - base_patch.reshape(-1, 3).astype(float).mean(axis=0)
    ).mean()

    assert after < before * 0.6, f"tone match should narrow the gap: {before:.1f} -> {after:.1f}"
    assert matched.shape == photo_patch.shape
    assert matched.dtype == np.uint8


def test_keep_mask_covers_the_regions_and_never_the_eyes(fixtures):
    mask = compose.keep_mask(fixtures["base_landmarks"], BASE_SIZE)

    assert mask.shape == (BASE_SIZE, BASE_SIZE)
    assert mask.dtype == np.float32
    assert float(mask.min()) >= 0.0 and float(mask.max()) <= 1.0

    for name, probe in PROBES.items():
        assert float(mask[probe].min()) == 1.0, f"{name} must be kept from the base at exactly 1.0"

    # A cheek is the photo's to paint.
    assert float(mask[1000:1050, 700:750].max()) == 0.0

    # The eyelid rule: the feathered edge only grows outwards, so the eye/lid region
    # stays at exactly 1.0 even at its border.
    eyes = compose.eye_mask(fixtures["base_landmarks"], BASE_SIZE)
    assert float(eyes.max()) == 1.0
    assert float(mask[eyes > 0].min()) == 1.0


def test_paint_preserves_masked_regions_and_writes_2048_png(fixtures):
    out_path = fixtures["dir"] / "painted.png"
    result = compose.paint(
        fixtures["base_path"],
        fixtures["photo_path"],
        fixtures["base_landmarks"],
        out_path,
        fixtures["photo_points"],
    )

    assert result["ok"] is True
    assert result["out"] == str(out_path)
    assert isinstance(result["warnings"], list)
    assert 0.0 < result["mask_coverage"] < 1.0
    assert out_path.exists()

    with Image.open(out_path) as written:
        assert written.format == "PNG"
        assert written.size == (BASE_SIZE, BASE_SIZE)

    painted = np.asarray(Image.open(out_path).convert("RGBA"), dtype=np.uint8)
    base = fixtures["base_image"]

    # Every masked region is byte-identical to the base, feature square and all.
    for name, probe in PROBES.items():
        assert np.array_equal(painted[probe], base[probe]), f"{name} was painted over by the photo"

    eyes = compose.eye_mask(fixtures["base_landmarks"], BASE_SIZE) > 0
    assert np.array_equal(painted[eyes], base[eyes]), "the eye/lid region came from the photo"

    # The eyes/lips are inside the warped face, so this is the mask doing the work:
    # the raw warp really does put photo pixels there.
    warped = warp.warp_face(
        fixtures["photo_path"], fixtures["photo_points"], fixtures["base_points"], BASE_SIZE
    )
    eye_probe = PROBES["left_eye"]
    assert not np.array_equal(warped[eye_probe], base[eye_probe])

    # And outside the mask the photo did paint: the cheek is no longer the base's texture.
    cheek = (slice(850, 900), slice(750, 800))
    assert not np.array_equal(painted[cheek], base[cheek])
    assert painted[cheek + (3,)].min() == 255


def test_paint_without_photo_landmarks_is_an_error(fixtures):
    out_path = fixtures["dir"] / "no_landmarks.png"
    with pytest.raises(compose.PaintError, match="photo landmarks are required"):
        compose.paint(
            fixtures["base_path"], fixtures["photo_path"], fixtures["base_landmarks"], out_path
        )
    assert not out_path.exists()


def test_paint_refuses_an_empty_keep_mask(fixtures):
    empty_regions = {
        "left_eye": [[-100.0, -100.0], [-90.0, -100.0], [-90.0, -90.0]],
        "right_eye": [[-100.0, -100.0], [-90.0, -100.0], [-90.0, -90.0]],
        "lips": [[-100.0, -100.0], [-90.0, -100.0], [-90.0, -90.0]],
        "mouth_corners": [[-100.0, -100.0], [-90.0, -100.0], [-90.0, -90.0]],
        "left_ear": [[-100.0, -100.0], [-90.0, -100.0], [-90.0, -90.0]],
        "right_ear": [[-100.0, -100.0], [-90.0, -100.0], [-90.0, -90.0]],
    }
    empty_landmarks = {"size": BASE_SIZE, "regions": empty_regions, "neck_band": [0.0, 0.0]}

    out_path = fixtures["dir"] / "empty_mask.png"
    with pytest.raises(compose.PaintError, match="covers nothing"):
        compose.paint(
            fixtures["base_path"],
            fixtures["photo_path"],
            empty_landmarks,
            out_path,
            fixtures["photo_points"],
        )
    assert not out_path.exists()


def test_preview_side_by_side_writes_the_pair(fixtures):
    painted_path = fixtures["dir"] / "painted_preview_src.png"
    compose.paint(
        fixtures["base_path"],
        fixtures["photo_path"],
        fixtures["base_landmarks"],
        painted_path,
        fixtures["photo_points"],
    )

    preview_path = fixtures["dir"] / "preview.png"
    returned = compose.preview_side_by_side(fixtures["base_path"], painted_path, preview_path, height=256)

    assert returned == preview_path
    with Image.open(preview_path) as preview:
        assert preview.format == "PNG"
        assert preview.size[1] == 256
        assert preview.size[0] == 2 * 256 + max(4, 256 // 128)
