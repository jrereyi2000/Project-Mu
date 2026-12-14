"""One canonical source crop for every portrait (DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN.md §2.6).

`normalize_source_photo(img)` turns an ESPN media-day photo, a media-day cutout or a generated image into
the same 896x1152 RGBA frame, which is what makes a real photo and a generated face interchangeable for
every pass downstream (aging, swap, review, install).

Two framings, in order:

* **A face was detected** (`headshots.facescan.landmarks`): the jaw and eye line give the head's width and
  height, the eye line sits at `EYE_FRACTION` of the frame, the head is centred horizontally, and the rest
  of the frame below the chin is neck and shoulders — the converter's head-and-shoulders look with the head
  measured rather than guessed.
* **No face**: the portrait converter's alpha-bbox rule (`frame_headshot`) — the subject is fitted inside a
  5% top headroom and 3% side margins on a transparent canvas. An opaque photo therefore keeps its whole
  frame; a cutout is fitted around its own head.

The background is left exactly as the source has it: no background removal happens here. Detecting twice is
safe (the crop is canonical, so the second pass finds the frame it already produced), which is what makes
the function idempotent.
"""
from __future__ import annotations

import numpy as np
from PIL import Image

from headshots.facescan import landmarks
from headshots.portrait_converter.converter import frame_headshot

#: Every portrait in the tree is this size (plan §2.6): a 0.7778 portrait, bigger than install's 512.
TARGET_SIZE = (896, 1152)
#: The eye line, as a fraction of the frame height. A head-and-shoulders portrait puts the eyes a little
#: above the upper third; the value leaves ~40% of the frame below the chin for neck and shoulders.
EYE_FRACTION = 0.36
#: Eye line to chin is a little under half the head's height (a face, not a skull), so head height is this
#: times that distance; the head then takes 1 / HEAD_FRAME_SHARE of the frame's height (~39%).
EYE_TO_CHIN_TO_HEAD = 2.05
HEAD_FRAME_SHARE = 2.55
#: A head narrower than this share of the frame would look absurd; the jaw's own margin wins instead.
MIN_HEAD_FRAME_SHARE = 0.62
#: The converter's own cutout margins, reused by the alpha fallback.
HEADROOM_RATIO = 0.05
SIDE_MARGIN_RATIO = 0.03
#: A detection this small is not a usable head, whatever it found.
MIN_FACE_PIXELS = 8


def normalize_source_photo(img: Image.Image, *, size: tuple[int, int] = TARGET_SIZE,
                           detector=None) -> Image.Image:
    """Crop and frame one source image on the canonical portrait box, as RGBA at `size` (896x1152).

    `detector` is the facescan-style callable (`detector(bgr) -> [face]`); the default is InsightFace's
    `landmark_3d_68`, loaded lazily, and any failure to load or run it falls back to the alpha box.
    """
    width, height = int(size[0]), int(size[1])
    if width <= 0 or height <= 0:
        raise ValueError(f"normalize_source_photo: bad size {size!r}")
    image = img if img.mode == "RGBA" else img.convert("RGBA")
    box = _face_crop_box(image, detector)
    if box is None:
        return frame_headshot(image, width=width, height=height,
                              headroom_ratio=HEADROOM_RATIO, side_margin_ratio=SIDE_MARGIN_RATIO)
    crop = image.crop(box)
    if crop.size != (width, height):
        crop = crop.resize((width, height), Image.Resampling.LANCZOS)
    return crop


# --- the face box ---------------------------------------------------------------------------------
def _face_crop_box(image: Image.Image, detector=None) -> tuple[int, int, int, int] | None:
    """The canonical crop box around the largest detected face, or None when there is no usable face."""
    try:
        detect = detector if detector is not None else landmarks.insightface_detector()
    except Exception:
        return None
    bgr = np.asarray(image.convert("RGB"), dtype=np.uint8)[:, :, ::-1]
    try:
        faces = detect(bgr)
    except Exception:
        return None
    face = landmarks.largest_face(faces)
    if face is None:
        return None
    points = _points_68(face)
    if points is None:
        return None
    width, height = image.size
    if points[:, 0].max() <= 1.5 and points[:, 1].max() <= 1.5:      # normalised model output
        points = points * np.array([float(width), float(height)])
    return _box_from_points(points, (width, height))


def _points_68(face) -> np.ndarray | None:
    """The face's 68 (x, y) points, from whichever 68-point set the detector returned."""
    for attribute in ("landmark_2d_68", "landmark_3d_68"):
        points = getattr(face, attribute, None)
        if points is None:
            continue
        points = np.asarray(points, dtype=np.float64)
        if points.ndim == 2 and points.shape[0] == 68:
            return points[:, :2]
    return None


def _box_from_points(points: np.ndarray, image_size: tuple[int, int]) -> tuple[int, int, int, int] | None:
    """The head-and-shoulders crop implied by a 68-point set, fitted inside the image."""
    width, height = float(image_size[0]), float(image_size[1])
    eye_y = float(points[list(range(36, 48)), 1].mean())
    chin_y = float(points[landmarks.CHIN, 1])
    jaw_left = float(points[0, 0])
    jaw_right = float(points[16, 0])
    jaw_width = abs(jaw_right - jaw_left)
    eye_to_chin = chin_y - eye_y
    if jaw_width < MIN_FACE_PIXELS or eye_to_chin < MIN_FACE_PIXELS:
        return None

    head_height = eye_to_chin * EYE_TO_CHIN_TO_HEAD
    frame_height = head_height * HEAD_FRAME_SHARE
    frame_width = frame_height * (TARGET_SIZE[0] / TARGET_SIZE[1])
    narrowest = jaw_width / MIN_HEAD_FRAME_SHARE
    if frame_width < narrowest:                    # a wide face and a narrow frame: keep the jaw margins
        frame_width = narrowest
        frame_height = frame_width * (TARGET_SIZE[1] / TARGET_SIZE[0])

    centre_x = (jaw_left + jaw_right) / 2.0
    left = centre_x - frame_width / 2.0
    top = eye_y - EYE_FRACTION * frame_height
    return _fit_box((left, top, left + frame_width, top + frame_height), width, height)


def _fit_box(box: tuple[float, float, float, float], width: float, height: float) -> tuple[int, int, int, int]:
    """Slide a crop box inside the image; shrink it only when it is larger than the image itself."""
    left, top, right, bottom = box
    box_w, box_h = right - left, bottom - top
    if box_w > width or box_h > height:
        scale = min(width / box_w, height / box_h)
        centre_x, centre_y = (left + right) / 2.0, (top + bottom) / 2.0
        box_w, box_h = box_w * scale, box_h * scale
        left, top = centre_x - box_w / 2.0, centre_y - box_h / 2.0
        right, bottom = left + box_w, top + box_h
    if left < 0:
        right, left = right - left, 0.0
    elif right > width:
        left, right = left - (right - width), width
    if top < 0:
        bottom, top = bottom - top, 0.0
    elif bottom > height:
        top, bottom = top - (bottom - height), height
    return (int(round(left)), int(round(top)), int(round(max(right, left + 1))),
            int(round(max(bottom, top + 1))))


__all__ = [
    "TARGET_SIZE",
    "EYE_FRACTION",
    "normalize_source_photo",
]
