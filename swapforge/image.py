"""SwapForge image pipeline (W2): gate -> detect -> swap -> restore -> composite -> QA."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Callable, Mapping, Optional

from swapforge import body, composite, identity, qa, raster, restore, surface
from swapforge.crop import box_iou
from swapforge.detect import detect_best
from swapforge.errors import ImageDecodeError
from swapforge.swap import SwapBackend, resolve_backend

DEFAULT_SETTINGS = {
    "feather": composite.DEFAULT_FEATHER,
    "colour_strength": composite.DEFAULT_COLOUR_STRENGTH,
    "restore_strength": restore.DEFAULT_RESTORE_STRENGTH,
    "det_size": 640,
    "skin_strength": surface.DEFAULT_SKIN_STRENGTH,
    "keep_hat": False,
    "keep_jewellery": False,
    "keep_target_hair": False,
    "head_scale": body.DEFAULT_HEAD_SCALE,
}


def _sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _resolved_settings(settings: Optional[Mapping[str, Any]]) -> dict:
    merged = dict(DEFAULT_SETTINGS)
    if settings:
        merged.update(settings)
    merged["feather"] = float(merged["feather"])
    merged["colour_strength"] = float(merged["colour_strength"])
    merged["restore_strength"] = float(merged["restore_strength"])
    merged["det_size"] = int(merged["det_size"])
    merged["skin_strength"] = float(merged["skin_strength"])
    merged["keep_hat"] = bool(merged["keep_hat"])
    merged["keep_jewellery"] = bool(merged["keep_jewellery"])
    merged["keep_target_hair"] = bool(merged.get("keep_target_hair", False))
    merged["head_scale"] = body.head_scale_cap(merged["head_scale"])
    return merged


def _resolve(backend: Any,
             factory: Optional[Callable[..., SwapBackend]],
             settings: Mapping[str, Any]) -> SwapBackend:
    if isinstance(backend, SwapBackend):
        return backend
    if not isinstance(backend, str):
        # Duck-typed test backends are accepted too.
        if all(hasattr(backend, attr) for attr in ("info", "detect", "embed", "swap")):
            return backend  # type: ignore[return-value]
        raise TypeError(f"unsupported backend object: {backend!r}")
    maker = factory or resolve_backend
    if maker is resolve_backend:
        kwargs = {}
        if backend.strip().lower() == "local":
            kwargs["det_size"] = settings.get("det_size", 640)
        return maker(backend, **kwargs)
    return maker(backend)


def _run_id(identity_id: str, target_sha: str, backend_info: Mapping[str, Any],
            settings: Mapping[str, Any]) -> str:
    payload = json.dumps({
        "identity_id": identity_id,
        "target_sha256": target_sha,
        "backend": backend_info,
        "settings": settings,
    }, sort_keys=True, separators=(",", ":"))
    return "sr_" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _write_json(path: str | Path, data: Any) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n",
                   encoding="utf-8")
    tmp.replace(target)
    return target


def _output_box(backend: SwapBackend, image: raster.Image,
                target_box: Mapping[str, Any], head_fit: Mapping[str, Any]
                ) -> Optional[dict]:
    if not head_fit["body_framed"]:
        return None
    detections = backend.detect(image)
    best = max(detections, key=lambda face: box_iou(face.box, target_box), default=None)
    if best is not None and box_iou(best.box, target_box) > 0.0:
        return best.box
    return None


def swap_image(pack: str | Path, target: str | Path, out: str | Path, *,
               backend: Any = "mock",
               report_path: Optional[str | Path] = None,
               settings: Optional[Mapping[str, Any]] = None,
               backend_factory: Optional[Callable[..., SwapBackend]] = None
               ) -> dict:
    """Run one strict-gated image swap and return the SwapRun v1 report.

    Order matters: the IdentityPack gate runs first (``identity.load_pack``),
    before the backend factory is called, so a rejected pack never reaches a
    backend. The target is decoded next, then the backend is resolved.
    """
    resolved_settings = _resolved_settings(settings)
    pack_obj = identity.load_pack(pack)  # strict gate BEFORE any backend
    try:
        target_image, target_alpha = raster.read_png_rgba(target)
    except ImageDecodeError:
        raise
    except Exception as exc:
        raise ImageDecodeError(f"cannot decode target {target}: {exc}") from exc
    target_sha = _sha256_file(target)

    backend_obj = _resolve(backend, backend_factory, resolved_settings)
    backend_info = dict(backend_obj.info())

    target_face = detect_best(backend_obj, target_image, required=True)
    assert target_face is not None
    box = target_face.box

    source_image = pack_obj.front_image()
    source_box = pack_obj.face_box("front")
    source_alpha = pack_obj.front_alpha()
    target_landmarks = target_face.landmarks
    head_fit = body.fit_head(target_image, box, source_box, target_alpha,
                             resolved_settings["head_scale"])

    swapped = backend_obj.swap(source_image, source_box, target_image,
                               target_face, resolved_settings)
    restored = restore.restore_face(
        swapped, box, strength=resolved_settings["restore_strength"])
    final_image, composite_info = composite.composite_face_detail(
        target_image, restored, box,
        feather=resolved_settings["feather"],
        colour_strength=resolved_settings["colour_strength"],
        landmarks=target_landmarks)
    final_image, surface_info = surface.apply_surface(
        target_image, final_image, box,
        source_image=source_image, source_box=source_box,
        female=pack_obj.is_female, settings=resolved_settings,
        landmarks=target_landmarks, source_alpha=source_alpha,
        target_alpha=target_alpha, head_fit=head_fit)

    if target_alpha is not None:
        for i, opacity in enumerate(target_alpha):
            if opacity == 0:
                start = i * 3
                final_image.pixels[start:start + 3] = target_image.pixels[start:start + 3]

    out_path = Path(out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    save_alpha = (target_alpha if target_alpha is not None else
                  bytes([255]) * (final_image.width * final_image.height))
    raster.write_png(final_image, out_path, alpha=save_alpha)
    final_image, output_alpha = raster.read_png_rgba(out_path)
    out_sha = _sha256_file(out_path)

    reference_embedding = backend_obj.embed(source_image, source_box)
    output_box = _output_box(backend_obj, final_image, box, head_fit)
    output_embedding = backend_obj.embed(final_image, output_box)
    qa_block = qa.evaluate_qa(
        target_image, final_image, box,
        reference_embedding=reference_embedding,
        output_embedding=output_embedding,
        female_pack=pack_obj.is_female,
        settings=resolved_settings, landmarks=target_landmarks,
        source_image=source_image, source_box=source_box,
        source_alpha=source_alpha, target_alpha=target_alpha,
        output_alpha=output_alpha, head_fit=head_fit, output_box=output_box)

    report_path_obj = (Path(report_path) if report_path is not None
                       else out_path.with_suffix(".swaprun.json"))
    run = {
        "schema_version": 1,
        "run_id": _run_id(pack_obj.identity_id, target_sha, backend_info,
                          resolved_settings),
        "identity_id": pack_obj.identity_id,
        "provenance": pack_obj.provenance,
        "target": {
            "kind": "image",
            "path": str(target),
            "sha256": target_sha,
            "size": [target_image.width, target_image.height],
        },
        "backend": backend_info,
        "settings": resolved_settings,
        "outputs": {
            "image": {
                "path": str(out_path),
                "sha256": out_sha,
                "size": [final_image.width, final_image.height],
            },
            "report": str(report_path_obj),
        },
        "detection": {
            "target_box": target_face.to_dict(),
            "source_box": {
                "x": round(float(source_box["x"]), 3),
                "y": round(float(source_box["y"]), 3),
                "w": round(float(source_box["w"]), 3),
                "h": round(float(source_box["h"]), 3),
            },
        },
        "qa": qa_block,
        "identity": qa_block["identity"],
        "seam": qa_block["seam"],
        "colour": qa_block["colour"],
        "occlusion": qa_block["occlusion"],
        "skin": qa_block["skin"],
        "beard": qa_block["beard"],
        "hair": qa_block["hair"],
        "headwear": qa_block["headwear"],
        "jewellery": qa_block["jewellery"],
        "skin_de": qa_block["skin_de"],
        "neck_de_left": qa_block["neck_de_left"],
        "neck_de_right": qa_block["neck_de_right"],
        "chin_de": qa_block["chin_de"],
        "jaw_seam": qa_block["jaw_seam"],
        "beard_coverage": qa_block["beard_coverage"],
        "beard_removed": qa_block["beard_removed"],
        "hair_seam": qa_block["hair_seam"],
        "hair_transferred": qa_block["hair_transferred"],
        "hair_coverage": qa_block["hair_coverage"],
        "alpha_preserved": qa_block["alpha_preserved"],
        "head_scale": qa_block["head_scale"],
        "composite": composite_info,
        "surface": surface_info,
        "drift": {
            "applicable": False,
            "reason": "image swap; temporal drift is W3 video",
        },
        "passed": bool(qa_block["passed"]),
    }
    _write_json(report_path_obj, run)
    return run


def qa_image(pack: str | Path, target: str | Path, out: str | Path, *,
             backend: Any = "mock",
             settings: Optional[Mapping[str, Any]] = None,
             backend_factory: Optional[Callable[..., SwapBackend]] = None,
             report_path: Optional[str | Path] = None) -> dict:
    """Re-score an existing swapped image against a pack, target and backend."""
    resolved_settings = _resolved_settings(settings)
    pack_obj = identity.load_pack(pack)  # gate before backend
    target_image, target_alpha = raster.read_png_rgba(target)
    output_image, output_alpha = raster.read_png_rgba(out)
    if (target_image.width, target_image.height) != (output_image.width, output_image.height):
        raise ImageDecodeError("output resolution differs from target")
    target_sha = _sha256_file(target)
    out_sha = _sha256_file(out)
    backend_obj = _resolve(backend, backend_factory, resolved_settings)
    backend_info = dict(backend_obj.info())
    target_face = detect_best(backend_obj, target_image, required=True)
    assert target_face is not None
    source_image = pack_obj.front_image()
    source_box = pack_obj.face_box("front")
    source_alpha = pack_obj.front_alpha()
    reference_embedding = backend_obj.embed(source_image, source_box)
    head_fit = body.fit_head(target_image, target_face.box, source_box, target_alpha,
                             resolved_settings["head_scale"])
    output_box = _output_box(backend_obj, output_image, target_face.box, head_fit)
    output_embedding = backend_obj.embed(output_image, output_box)
    qa_block = qa.evaluate_qa(
        target_image, output_image, target_face.box,
        reference_embedding=reference_embedding,
        output_embedding=output_embedding,
        female_pack=pack_obj.is_female,
        settings=resolved_settings, landmarks=target_face.landmarks,
        source_image=source_image, source_box=source_box,
        source_alpha=source_alpha, target_alpha=target_alpha,
        output_alpha=output_alpha, head_fit=head_fit, output_box=output_box)
    result = {
        "schema_version": 1,
        "run_id": _run_id(pack_obj.identity_id + ":qa", target_sha,
                          backend_info, resolved_settings),
        "identity_id": pack_obj.identity_id,
        "provenance": pack_obj.provenance,
        "target": {
            "kind": "image",
            "path": str(target),
            "sha256": target_sha,
            "size": [target_image.width, target_image.height],
        },
        "output": {
            "path": str(out),
            "sha256": out_sha,
            "size": [output_image.width, output_image.height],
        },
        "backend": backend_info,
        "settings": resolved_settings,
        "detection": {"target_box": target_face.to_dict()},
        "qa": qa_block,
        "identity": qa_block["identity"],
        "seam": qa_block["seam"],
        "colour": qa_block["colour"],
        "occlusion": qa_block["occlusion"],
        "skin": qa_block["skin"],
        "beard": qa_block["beard"],
        "hair": qa_block["hair"],
        "headwear": qa_block["headwear"],
        "jewellery": qa_block["jewellery"],
        "skin_de": qa_block["skin_de"],
        "neck_de_left": qa_block["neck_de_left"],
        "neck_de_right": qa_block["neck_de_right"],
        "chin_de": qa_block["chin_de"],
        "jaw_seam": qa_block["jaw_seam"],
        "beard_coverage": qa_block["beard_coverage"],
        "beard_removed": qa_block["beard_removed"],
        "hair_seam": qa_block["hair_seam"],
        "hair_transferred": qa_block["hair_transferred"],
        "hair_coverage": qa_block["hair_coverage"],
        "alpha_preserved": qa_block["alpha_preserved"],
        "head_scale": qa_block["head_scale"],
        "drift": {
            "applicable": False,
            "reason": "image swap; temporal drift is W3 video",
        },
        "passed": bool(qa_block["passed"]),
    }
    if report_path is not None:
        _write_json(report_path, result)
        result["outputs"] = {"report": str(report_path)}
    return result


__all__ = ["DEFAULT_SETTINGS", "swap_image", "qa_image"]
