"""Face landmarks for the Tier T painter (plan §2.2/§2.3).

`compose.paint` needs 68 landmarks on the player's headshot and a canonical 68-point set
in the base head's colour texture, and it deliberately ships no detector. This module is
the detector: InsightFace's `landmark_3d_68` model (already cached under
`~/.insightface/models/buffalo_l`), its 2D projection, plus the region masks `compose`
expects (eyes/lids, lips, mouth corners, ears, neck band).

Two facts checked on this machine 2026-11-13:

* A headshot gets one 68-point face every time (`static/players/1.webp`: bbox 241-458 x,
  60-369 y in a 700x508 image).
* A base head's colour texture is a UV sheet, and the detector still finds the face in it —
  bounding boxes within ~15 px of each other across five shipped heads (245-260 x,
  108-127 y to 640-765 on a 1024x1024 sheet). That is the shared-layout assumption the
  single canonical keep-mask rests on, measured rather than assumed.

The detector is injectable (`detector(image_bgr) -> [Face]`) so the tests never load a model.

CLI:
    python3 -m headshots.facescan.landmarks headshots static/players/1.webp --out /tmp/lm
    python3 -m headshots.facescan.landmarks canonical data/facescan/base_heads \
        --out data/facescan/base_heads/canonical.json
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

import numpy as np

#: iBUG-68 layout: the indices this module reads.
LEFT_EYE = tuple(range(36, 42))
RIGHT_EYE = tuple(range(42, 48))
LIPS = tuple(range(48, 60))
MOUTH_CORNER_LEFT = 48
MOUTH_CORNER_RIGHT = 54
CHIN = 8
JAW_LEFT = (2, 3, 4, 5)
JAW_RIGHT = (12, 13, 14, 15)

#: A canonical set is only trusted when the heads agree to within this share of the face width.
MAX_AGREEMENT_SHARE = 0.05
#: Detector confidence below which a face is ignored.
MIN_SCORE = 0.5


class LandmarkError(RuntimeError):
    """No usable face, or a point set the painter cannot use."""


# --- detector -------------------------------------------------------------------------------------

_DETECTOR: Callable[[np.ndarray], Any] | None = None


def load_face_analysis(allowed_modules: Sequence[str]) -> Callable[[np.ndarray], Any]:
    """Build one InsightFace `buffalo_l` `FaceAnalysis` callable on CPU for `allowed_modules`."""
    from insightface.app import FaceAnalysis  # noqa: PLC0415 - heavy optional stack

    app = FaceAnalysis(
        name="buffalo_l",
        allowed_modules=list(allowed_modules),
        providers=["CPUExecutionProvider"],
    )
    app.prepare(ctx_id=-1, det_size=(640, 640))
    return app.get


def insightface_detector() -> Callable[[np.ndarray], Any]:
    """The default detector: one lazy `FaceAnalysis` with detection + landmark_3d_68, on CPU.

    Loading the models takes a few seconds and ~150 MB of RAM, so it happens once per process
    and only when a real detection runs. It needs no network: the model pack is cached.
    """
    global _DETECTOR
    if _DETECTOR is None:
        _DETECTOR = load_face_analysis(["detection", "landmark_3d_68"])
    return _DETECTOR


def largest_face(faces: Iterable[Any] | None, *, min_score: float = MIN_SCORE) -> Any | None:
    """Return the largest-area face with `det_score >= min_score`, or None."""
    best, best_area = None, -1.0
    for face in faces or []:
        score = float(getattr(face, "det_score", 1.0) or 0.0)
        if score < min_score:
            continue
        box = np.asarray(getattr(face, "bbox", [0, 0, 0, 0]), dtype=np.float64)
        area = float((box[2] - box[0]) * (box[3] - box[1])) if box.size == 4 else 0.0
        if area >= best_area:
            best, best_area = face, area
    return best


def _read_bgr(path: Path) -> np.ndarray:
    import cv2

    image = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
    if image is None:
        raise LandmarkError(f"could not read an image at {path}")
    if image.ndim == 3 and image.shape[2] == 4:      # a cut-out headshot: composite on grey
        alpha = image[:, :, 3:4].astype(np.float32) / 255.0
        bgr = image[:, :, :3].astype(np.float32)
        image = (bgr * alpha + 128.0 * (1.0 - alpha)).astype(np.uint8)
    elif image.ndim == 2:
        image = np.repeat(image[:, :, None], 3, axis=2)
    return image


def _face_points(face: Any) -> np.ndarray | None:
    for attribute in ("landmark_2d_68", "landmark_3d_68", "landmark_2d_106"):
        points = getattr(face, attribute, None)
        if points is None:
            continue
        points = np.asarray(points, dtype=np.float64)
        if points.ndim == 2 and points.shape[0] == 68:
            return points[:, :2]
    return None


# --- regions --------------------------------------------------------------------------------------

def regions_from_68(points: np.ndarray) -> dict:
    """The mask regions `compose.keep_mask` wants, from the iBUG-68 layout.

    Ears are not in the 68-point set, so each is estimated from its jaw points pushed outwards
    and down: an over-large ear mask is harmless (the base wins there), an under-large one
    shows the painted side of the head.
    """
    points = np.asarray(points, dtype=np.float64)
    if points.shape != (68, 2):
        raise LandmarkError(f"expected 68 (x, y) points, got shape {points.shape}")

    width = float(points[16, 0] - points[0, 0]) or float(points[:, 0].max() - points[:, 0].min())
    ear_w = max(0.10 * width, 4.0)
    ear_h = max(0.28 * (points[8, 1] - points[27, 1]), 8.0)

    def ear(indices: Sequence[int], outwards: float) -> list[list[float]]:
        jaw = points[list(indices)]
        top = jaw[0].copy()
        bottom = jaw[-1].copy()
        box = np.array([
            [top[0], top[1] - 0.15 * ear_h],
            [top[0] + outwards * ear_w, top[1] - 0.15 * ear_h],
            [bottom[0] + outwards * ear_w, bottom[1] + 0.15 * ear_h],
            [bottom[0], bottom[1] + 0.15 * ear_h],
        ])
        return box.round(2).tolist()

    return {
        "left_eye": points[list(LEFT_EYE)].round(2).tolist(),
        "right_eye": points[list(RIGHT_EYE)].round(2).tolist(),
        "lips": points[list(LIPS)].round(2).tolist(),
        # `compose` takes a region as a polygon (>= 3 points) or a bbox; two corner points are
        # neither, so the corners become one thin box spanning them.
        "mouth_corners": _corner_box(points[MOUTH_CORNER_LEFT], points[MOUTH_CORNER_RIGHT]),
        "left_ear": ear(JAW_LEFT, -1.0),
        "right_ear": ear(JAW_RIGHT, +1.0),
    }


def _corner_box(left: np.ndarray, right: np.ndarray) -> list[float]:
    """A thin `[x0, y0, x1, y1]` box over the two mouth corners, padded vertically."""
    x0, x1 = sorted((float(left[0]), float(right[0])))
    y0, y1 = sorted((float(left[1]), float(right[1])))
    pad = max(0.02 * (x1 - x0), 2.0)
    return [round(x0 - 0.1 * (x1 - x0), 2), round(y0 - pad, 2),
            round(x1 + 0.1 * (x1 - x0), 2), round(y1 + pad, 2)]


def neck_band_from_68(points: np.ndarray, image_size: tuple[int, int]) -> list[list[float]]:
    """The band below the chin: from just under the jaw to the bottom of the image."""
    width, height = image_size
    points = np.asarray(points, dtype=np.float64)
    chin_y = float(points[CHIN, 1])
    left = float(min(points[0, 0], points[16, 0]))
    right = float(max(points[0, 0], points[16, 0]))
    span = max(right - left, 1.0)
    return [
        [left - 0.15 * span, chin_y - 0.02 * (height - chin_y)],
        [right + 0.15 * span, chin_y - 0.02 * (height - chin_y)],
        [right + 0.15 * span, float(height)],
        [left - 0.15 * span, float(height)],
    ]


# --- detection ------------------------------------------------------------------------------------

def detect(path: Path | str, *, detector: Callable[[np.ndarray], Any] | None = None,
           min_score: float = MIN_SCORE) -> dict:
    """Landmarks for one image, as the JSON `compose.paint` accepts.

    Returns `{"size", "image_size", "points", "regions", "neck_band", "source"}`. `points` are
    in the image's own pixels (so a 700x508 headshot needs no square assumption); `size` is the
    larger side, used only if a caller normalises.
    """
    path = Path(path)
    image = _read_bgr(path)
    height, width = image.shape[:2]
    faces = (detector or insightface_detector())(image)
    best = largest_face(faces, min_score=min_score)
    if best is None:
        raise LandmarkError(f"no face found in {path} (score >= {min_score})")

    points = _face_points(best)
    if points is None:
        raise LandmarkError(f"{path}: the detector returned no 68-point set")
    if points[:, 0].max() <= 1.5 and points[:, 1].max() <= 1.5:   # normalised model output
        points = points * np.array([width, height], dtype=np.float64)

    return {
        "version": 1,
        "source": str(path),
        "size": int(max(width, height)),
        "image_size": [int(width), int(height)],
        "points": points.round(2).tolist(),
        "regions": regions_from_68(points),
        "neck_band": neck_band_from_68(points, (width, height)),
    }


def canonical(paths: Iterable[Path | str], *, detector: Callable[[np.ndarray], Any] | None = None,
              max_share: float = MAX_AGREEMENT_SHARE) -> dict:
    """One canonical 68-point set for a set of base-head colour textures.

    Each texture is detected, the sets are compared against their median, and the result carries
    `agreement_share` (the worst point's offset as a share of face width) and a warning when it
    exceeds `max_share` — the cases where one keep-mask does not serve every head.
    """
    paths = [Path(p) for p in paths]
    detected: list[dict] = []
    warnings: list[str] = []
    for path in paths:
        try:
            detected.append(detect(path, detector=detector))
        except LandmarkError as exc:
            warnings.append(f"skipped {path.name}: {exc}")
    if not detected:
        raise LandmarkError("no base texture yielded a face; cannot build canonical landmarks")

    stacks = np.stack([np.asarray(item["points"], dtype=np.float64) for item in detected])
    median = np.median(stacks, axis=0)
    deviations = np.linalg.norm(stacks - median[None, :, :], axis=2)
    face_width = float(np.median([item["regions"]["right_ear"][0][0] - item["regions"]["left_ear"][0][0]
                                  for item in detected])) or 1.0
    worst = float(deviations.max())
    share = worst / face_width
    if share > max_share:
        warnings.append(
            f"the heads disagree by {share:.3f} of face width (worst {worst:.1f} px): one canonical "
            "keep-mask may not suit every head"
        )

    return {
        "version": 1,
        "points": median.round(2).tolist(),
        "size": int(detected[0]["size"]),
        "image_size": detected[0]["image_size"],
        "regions": regions_from_68(median),
        "neck_band": neck_band_from_68(median, tuple(detected[0]["image_size"])),
        "agreement_share": round(share, 4),
        "worst_offset_px": round(worst, 2),
        "sources": [str(item["source"]) for item in detected],
        "warnings": warnings,
    }


# --- CLI ------------------------------------------------------------------------------------------

def _main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 2
    command = argv[0]
    out_dir: Path | None = None
    rest: list[str] = []
    index = 1
    while index < len(argv):
        if argv[index] == "--out" and index + 1 < len(argv):
            out_dir = Path(argv[index + 1])
            index += 2
            continue
        rest.append(argv[index])
        index += 1

    if command == "headshots":
        if not rest:
            print("headshots needs at least one image", file=sys.stderr)
            return 2
        failures = 0
        for name in rest:
            path = Path(name)
            try:
                payload = detect(path)
            except LandmarkError as exc:
                print(json.dumps({"ok": False, "image": str(path), "error": str(exc)}))
                failures += 1
                continue
            target = (out_dir / path.name).with_name(path.stem + ".landmarks.json") if out_dir else \
                path.with_name(path.stem + ".landmarks.json")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
            print(json.dumps({"ok": True, "image": str(path), "out": str(target),
                              "points": len(payload["points"])}))
        return 1 if failures else 0

    if command == "canonical":
        if not rest:
            print("canonical needs a directory of base-head folders", file=sys.stderr)
            return 2
        root = Path(rest[0])
        textures = sorted(root.glob("*/color.png"))
        if not textures:
            print(f"no */color.png under {root}", file=sys.stderr)
            return 2
        payload = canonical(textures)
        target = (out_dir or root) / "canonical.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        # One keep-mask serves every head when the layouts agree, so each head's folder gets the
        # canonical set as its own landmarks.json -- the file `compose.paint` reads.
        written = 0
        for texture in textures:
            payload_for_head = {**payload, "size": int(payload["size"]),
                                "head": texture.parent.name}
            (texture.parent / "landmarks.json").write_text(
                json.dumps(payload_for_head, indent=2) + "\n", encoding="utf-8")
            written += 1
        print(json.dumps({"ok": True, "out": str(target), "heads": len(payload["sources"]),
                          "head_landmarks_written": written,
                          "agreement_share": payload["agreement_share"],
                          "warnings": payload["warnings"]}))
        return 0

    print(f"unknown command {command!r}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
