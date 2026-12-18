"""Swap backend interface, deterministic mock backend and local InsightFace backend.

Core SwapForge imports only the standard library at module import time. The
local backend imports numpy/insightface lazily on construction and fails with
``BackendUnavailableError`` when those optional dependencies or the cached
models under ``~/.insightface/models`` are missing (override the cache root
with ``SWAPFORGE_INSIGHTFACE_ROOT`` or ``INSIGHTFACE_ROOT``).
"""

from __future__ import annotations

import os
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Mapping, Optional

from forgecore.errors import BackendUnavailableError
from swapforge import crop
from swapforge.detect import FaceDetection
from swapforge.errors import DetectionError
from swapforge.raster import Image

DEFAULT_MODEL_ROOT = Path.home() / ".insightface"
INSWAPPER_FILE = "inswapper_128.onnx"
BUFFALO_DIR = "buffalo_l"
BUFFALO_REQUIRED = ("det_10g.onnx", "w600k_r50.onnx")


class SwapBackend(ABC):
    """Interface every image-swap backend implements."""

    name = "abstract"

    @abstractmethod
    def info(self) -> dict:
        """Serializable backend/model metadata for the SwapRun."""

    @abstractmethod
    def detect(self, image: Image) -> list[FaceDetection]:
        """Detect faces in an RGB image."""

    @abstractmethod
    def embed(self, image: Image,
              box: Optional[Mapping[str, Any]] = None) -> Optional[list[float]]:
        """Return the face embedding (identity vector) or None if no face."""

    @abstractmethod
    def swap(self, source_image: Image, source_box: Optional[Mapping[str, Any]],
             target_image: Image, target_face: FaceDetection,
             settings: Mapping[str, Any]) -> Image:
        """Return a target image with the source face swapped onto it."""


class MockBackend(SwapBackend):
    """Deterministic dependency-free backend for tests and offline QA.

    Detection uses a fixed central face box. Detection boxes are recorded in
    the swap report. The pasted face is the pack front crop resized into the
    target box; ``composite`` feathers and colour-matches the edges. Embeddings
    are deterministic zero-mean 16x16 RGB crops so identity QA works offline
    and the same inputs always produce byte-identical PNGs and reports.
    """

    name = "mock"
    EMBED_SIZE = 16

    def info(self) -> dict:
        return {
            "name": self.name,
            "kind": "deterministic-mock",
            "detector": "mock-central-box",
            "swapper": "mock-paste-resize",
            "embedding": f"{self.EMBED_SIZE}x{self.EMBED_SIZE}-zero-mean-rgb",
            "deterministic": True,
        }

    def detect(self, image: Image) -> list[FaceDetection]:
        box = crop.central_box(image.width, image.height)
        return [FaceDetection(box=box, score=1.0)]

    def embed(self, image: Image,
              box: Optional[Mapping[str, Any]] = None) -> Optional[list[float]]:
        if box is None:
            detections = self.detect(image)
            box = detections[0].box
        # Embed the inner 70% of the clamped face box so feathered corners of
        # a pasted rectangle do not dilute the mock identity vector.
        cx, cy, cw, ch = crop.clamp_box(box, image.width, image.height)
        inner = {
            "x": cx + cw * 0.15,
            "y": cy + ch * 0.15,
            "w": cw * 0.70,
            "h": ch * 0.70,
        }
        face = crop.crop_face(image, inner)
        small = face.resize(self.EMBED_SIZE, self.EMBED_SIZE)
        values = [float(v) for v in small.pixels]
        if not values:
            return []
        mean = sum(values) / len(values)
        return [v - mean for v in values]

    def swap(self, source_image: Image, source_box: Optional[Mapping[str, Any]],
             target_image: Image, target_face: FaceDetection,
             settings: Mapping[str, Any]) -> Image:
        if source_box is None:
            source_box = self.detect(source_image)[0].box
        source_face = crop.crop_face(source_image, source_box)
        tx, ty, tw, th = crop.clamp_box(target_face.box, target_image.width,
                                        target_image.height)
        resized = source_face.resize(tw, th)
        out = target_image.copy()
        out_px = out.pixels
        rpx = resized.pixels
        w = out.width
        for row in range(th):
            src_row = row * tw * 3
            dst_row = ((ty + row) * w + tx) * 3
            out_px[dst_row:dst_row + tw * 3] = rpx[src_row:src_row + tw * 3]
        return out


class LocalInsightFaceBackend(SwapBackend):
    """Local InsightFace detection + ``inswapper_128`` swap backend."""

    name = "local"

    def __init__(self, *, model_root: Optional[str | Path] = None,
                 det_size: int = 640, providers: Optional[list[str]] = None):
        root_value = (model_root or os.environ.get("SWAPFORGE_INSIGHTFACE_ROOT")
                      or os.environ.get("INSIGHTFACE_ROOT")
                      or DEFAULT_MODEL_ROOT)
        self.root = Path(root_value).expanduser()
        self.models_dir = self.root / "models"
        self.swapper_path = self.models_dir / INSWAPPER_FILE
        self.buffalo_dir = self.models_dir / BUFFALO_DIR
        self.det_size = int(det_size)
        required = [self.swapper_path] + [
            self.buffalo_dir / name for name in BUFFALO_REQUIRED]
        missing = [str(path) for path in required if not path.is_file()]
        if missing:
            raise BackendUnavailableError(
                "local InsightFace backend is missing cached model file(s): "
                + ", ".join(missing))
        try:
            import insightface  # noqa: F401
            import numpy  # noqa: F401
        except Exception as exc:
            raise BackendUnavailableError(
                "local InsightFace backend needs the optional numpy and "
                f"insightface packages: {exc}") from exc
        self._np = __import__("numpy")
        self._insightface = __import__("insightface")
        from insightface.app import FaceAnalysis
        provider_list = list(providers or ["CPUExecutionProvider"])
        self.providers = provider_list
        self._app = FaceAnalysis(name=BUFFALO_DIR, root=str(self.root),
                                 providers=provider_list)
        self._app.prepare(ctx_id=-1, det_size=(self.det_size, self.det_size))
        self._swapper = self._insightface.model_zoo.get_model(
            str(self.swapper_path), providers=provider_list)
        if self._swapper is None:
            raise BackendUnavailableError(
                f"InsightFace could not load {self.swapper_path}")

    def info(self) -> dict:
        version = getattr(self._insightface, "__version__", "unknown")
        return {
            "name": self.name,
            "kind": "local-insightface",
            "detector": f"insightface/{BUFFALO_DIR}",
            "swapper": f"insightface/{INSWAPPER_FILE}",
            "embedding": "insightface/w600k_r50 normalized embedding",
            "model_root": str(self.root),
            "swapper_path": str(self.swapper_path),
            "insightface_version": version,
            "det_size": self.det_size,
            "providers": list(self.providers),
            "deterministic": True,
        }

    def _to_bgr(self, image: Image):
        np = self._np
        arr = np.frombuffer(image.pixels, dtype=np.uint8).reshape(
            image.height, image.width, 3)
        # RGB -> BGR copy
        return arr[:, :, ::-1].copy()

    def _from_bgr(self, arr) -> Image:
        rgb = arr[:, :, ::-1]
        h, w = int(rgb.shape[0]), int(rgb.shape[1])
        if rgb.shape[2] == 3:
            pixels = rgb.tobytes()
        else:
            pixels = rgb[:, :, :3].tobytes()
        return Image(w, h, pixels)

    def _face_to_detection(self, face: Any) -> FaceDetection:
        x1, y1, x2, y2 = [float(v) for v in face.bbox]
        box = {"x": x1, "y": y1, "w": max(0.001, x2 - x1),
               "h": max(0.001, y2 - y1)}
        landmarks = None
        raw_lm = getattr(face, "landmark_2d_106", None)
        if raw_lm is None:
            raw_lm = getattr(face, "kps", None)
        if raw_lm is not None:
            try:
                landmarks = [[float(point[0]), float(point[1])]
                             for point in raw_lm]
            except (TypeError, ValueError, IndexError):
                landmarks = None
        return FaceDetection(box=box, score=float(face.det_score), raw=face,
                             landmarks=landmarks)

    def detect(self, image: Image) -> list[FaceDetection]:
        bgr = self._to_bgr(image)
        faces = self._app.get(bgr)
        return [self._face_to_detection(face) for face in (faces or [])]

    def _pick_face(self, faces: list[Any],
                   box: Optional[Mapping[str, Any]] = None):
        if not faces:
            return None
        if box is None:
            return max(faces, key=lambda f: float(f.det_score))
        target = crop.normalise_box(box)
        best = None
        best_iou = -1.0
        for face in faces:
            det = self._face_to_detection(face)
            iou = crop.box_iou(det.box, target)
            if iou > best_iou:
                best_iou = iou
                best = face
        if best is None or best_iou <= 0.0:
            return max(faces, key=lambda f: float(f.det_score))
        return best

    def embed(self, image: Image,
              box: Optional[Mapping[str, Any]] = None) -> Optional[list[float]]:
        bgr = self._to_bgr(image)
        faces = self._app.get(bgr)
        face = self._pick_face(faces or [], box)
        if face is None:
            return None
        emb = face.normed_embedding
        return [float(v) for v in emb]

    def swap(self, source_image: Image, source_box: Optional[Mapping[str, Any]],
             target_image: Image, target_face: FaceDetection,
             settings: Mapping[str, Any]) -> Image:
        source_bgr = self._to_bgr(source_image)
        source_faces = self._app.get(source_bgr)
        source_face = self._pick_face(source_faces or [], source_box)
        if source_face is None:
            raise DetectionError("no face detected in the IdentityPack front image")
        target_bgr = self._to_bgr(target_image)
        target_faces = self._app.get(target_bgr)
        target_raw = self._pick_face(target_faces or [], target_face.box)
        if target_raw is None:
            raise DetectionError("no face detected in the target image")
        swapped = self._swapper.get(target_bgr, target_raw, source_face,
                                    paste_back=True)
        if swapped is None:
            raise DetectionError("inswapper returned no image")
        return self._from_bgr(swapped)


def resolve_backend(name: str, **kwargs: Any) -> SwapBackend:
    """Build a backend by CLI name: ``local`` or ``mock``."""
    key = str(name).strip().lower()
    if key == "mock":
        return MockBackend()
    if key == "local":
        return LocalInsightFaceBackend(**kwargs)
    raise BackendUnavailableError(
        f"unknown SwapForge backend {name!r}; expected 'local' or 'mock'")


def available_backends() -> list[str]:
    names = ["mock"]
    try:
        import insightface  # noqa: F401
        import numpy  # noqa: F401
    except Exception:
        return names
    root = Path(os.environ.get("SWAPFORGE_INSIGHTFACE_ROOT")
                or os.environ.get("INSIGHTFACE_ROOT")
                or DEFAULT_MODEL_ROOT).expanduser()
    swapper = root / "models" / INSWAPPER_FILE
    buffalo = root / "models" / BUFFALO_DIR
    if swapper.is_file() and all((buffalo / n).is_file() for n in BUFFALO_REQUIRED):
        names.append("local")
    return names


__all__ = [
    "DEFAULT_MODEL_ROOT",
    "INSWAPPER_FILE",
    "BUFFALO_DIR",
    "SwapBackend",
    "MockBackend",
    "LocalInsightFaceBackend",
    "resolve_backend",
    "available_backends",
]
