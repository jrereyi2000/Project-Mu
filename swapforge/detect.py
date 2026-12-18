"""Face detection helpers shared by SwapForge backends and pipeline."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from swapforge.errors import DetectionError
from swapforge.raster import Image


@dataclass
class FaceDetection:
    """One detected face in image coordinates (x, y, w, h).

    ``landmarks`` is an optional list of ``[x, y]`` points (InsightFace
    2d106 when present) used by the W2.6 contour compositor; it stays ``None``
    for the deterministic mock backend.
    """

    box: dict
    score: float = 1.0
    raw: Any = None
    landmarks: Optional[list[list[float]]] = None

    def to_dict(self) -> dict:
        return {
            "box": {
                "x": round(float(self.box["x"]), 3),
                "y": round(float(self.box["y"]), 3),
                "w": round(float(self.box["w"]), 3),
                "h": round(float(self.box["h"]), 3),
            },
            "score": round(float(self.score), 4),
            "landmarks": len(self.landmarks) if self.landmarks else 0,
        }


def detect_all(backend: Any, image: Image) -> list[FaceDetection]:
    detections = backend.detect(image)
    if not detections:
        return []
    return sorted(detections,
                  key=lambda d: (float(d.score), float(d.box["w"]) * float(d.box["h"])),
                  reverse=True)


def detect_best(backend: Any, image: Image,
                required: bool = True) -> Optional[FaceDetection]:
    """Return the highest-scoring detected face, or raise named error."""
    detections = detect_all(backend, image)
    if not detections:
        if required:
            raise DetectionError("no face detected in image")
        return None
    return detections[0]


__all__ = ["FaceDetection", "detect_all", "detect_best"]
