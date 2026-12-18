"""W2 fixture builder: captured five-photo pack + target image and local swap.

Run with the optional image environment (for example ``.venv/bin/python``)
because the fixture builder needs Pillow/numpy/insightface to derive the pack
and run the local InsightFace backend. The SwapForge core modules stay
stdlib-only; these imports are local to the fixture builders below.

The fixture images, outputs and full SwapRun reports stay under the
git-ignored ``data/swapforge/fixture/`` folder. Only the small JSON summary is
written to ``docs/reference/SWAPFORGE_FIXTURE_SUMMARY.json`` (tracked).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_FIXTURE_ROOT = ROOT / "data" / "swapforge" / "fixture"
DEFAULT_SUMMARY = ROOT / "docs" / "reference" / "SWAPFORGE_FIXTURE_SUMMARY.json"
REAL_SOURCE = ROOT / "data" / "facescan" / "calibration" / "real" / "colebishop.png"
REAL_TARGET = ROOT / "data" / "facescan" / "calibration" / "real" / "davanteadams.png"
GENERATED_SOURCE = ROOT / "data" / "headshots" / "college_women" / "baddie5_01.png"
FIXTURE_VIEWS = ("front", "three_quarter", "left", "right", "up")
FIXTURE_SIZE = 1408
CREATED_AT = "2026-12-18T00:00:00Z"

# W2.5 quality fixture (repeat the existing pair, a hatless woman target and a
# dark-skin/light-skin pair to prove skin transfer).
DEFAULT_QUALITY_ROOT = ROOT / "data" / "swapforge" / "quality"
DEFAULT_QUALITY_SUMMARY = (ROOT / "docs" / "reference" /
                           "SWAPFORGE_QUALITY_SUMMARY.json")
DEFAULT_COMPOSITE_ROOT = ROOT / "data" / "swapforge" / "composite"
DEFAULT_COMPOSITE_SUMMARY = (ROOT / "docs" / "reference" /
                             "SWAPFORGE_COMPOSITE_SUMMARY.json")
DEFAULT_BODY_ROOT = ROOT / "data" / "swapforge" / "body_scale"
DEFAULT_BODY_SUMMARY = ROOT / "docs" / "reference" / "SWAPFORGE_BODY_SCALE_SUMMARY.json"
BODY_TARGET_ROOT = ROOT / "data" / "headshots" / "body_refs" / "prompt_test" / "pngs"
BODY_TARGETS = {
    "natural": "01_natural_avg.png",
    "anime_max": "07_anime_max.png",
    "short-heavy": "03_short_heavy.png",
}
HATLESS_WOMAN_TARGET = (ROOT / "data" / "facescan" / "calibration" /
                        "real" / "alexanzalone.png")
DARK_SOURCE = (ROOT / "data" / "facescan" / "calibration" / "real" /
               "devonachane.png")
LIGHT_TARGET = (ROOT / "data" / "facescan" / "calibration" / "real" /
                "colebishop.png")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _json_write(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n",
                    encoding="utf-8")


def _load_app():
    from insightface.app import FaceAnalysis
    root = Path.home() / ".insightface"
    app = FaceAnalysis(name="buffalo_l", root=str(root),
                       providers=["CPUExecutionProvider"])
    app.prepare(ctx_id=-1, det_size=(640, 640))
    return app


def _pil_rgb(path: Path):
    from PIL import Image
    im = Image.open(path).convert("RGB")
    return im


def _pil_source(path: Path):
    """Open a pack source preserving an alpha matte when the PNG has one."""
    from PIL import Image
    im = Image.open(path)
    if im.mode in ("RGBA", "LA"):
        return im.convert("RGBA")
    return im.convert("RGB")


def _detect(app, pil_rgb):
    import numpy as np
    arr = np.asarray(pil_rgb, dtype=np.uint8)
    bgr = arr[:, :, ::-1].copy()
    faces = app.get(bgr)
    if not faces:
        raise RuntimeError("no face detected while building the fixture pack")
    face = max(faces, key=lambda f: float(f.det_score))
    x1, y1, x2, y2 = [float(v) for v in face.bbox]
    return {
        "box": {"x": x1, "y": y1, "w": x2 - x1, "h": y2 - y1},
        "score": float(face.det_score),
        "embedding": [float(v) for v in face.normed_embedding],
    }


def _fit_crop(pil_rgb, box: dict, out_size: int = FIXTURE_SIZE):
    from PIL import Image
    x, y, w, h = box["x"], box["y"], box["w"], box["h"]
    cx, cy = x + w / 2.0, y + h / 2.0
    side = max(w, h) * 1.45
    left = int(round(cx - side / 2.0))
    top = int(round(cy - side / 2.0))
    right = int(round(cx + side / 2.0))
    bottom = int(round(cy + side / 2.0))
    return pil_rgb.crop((left, top, right, bottom)).resize(
        (out_size, out_size), Image.LANCZOS)


def _derive_views(front):
    from PIL import Image
    has_alpha = front.mode == "RGBA"
    fill = (0, 0, 0, 0) if has_alpha else (128, 128, 128)

    def transform(degrees: float, squeeze: float = 1.0):
        im = front
        if squeeze != 1.0:
            w, h = im.size
            new_w = max(1, int(round(w * squeeze)))
            scaled = im.resize((new_w, h), Image.BICUBIC)
            canvas = Image.new(front.mode, (w, h), fill)
            canvas.paste(scaled, ((w - new_w) // 2, 0))
            im = canvas
        if degrees:
            im = im.rotate(degrees, resample=Image.BICUBIC, fillcolor=fill)
        return im

    return {
        "front": front,
        "three_quarter": transform(10.0, 0.95),
        "left": transform(19.0, 0.90),
        "right": transform(-19.0, 0.90),
        "up": transform(-7.0, 1.0),
    }


def _sharpness(app, pil_rgb, box: dict) -> float:
    import numpy as np
    from PIL import Image
    from forgecore.qa import laplacian_variance
    x, y, w, h = box["x"], box["y"], box["w"], box["h"]
    crop = pil_rgb.crop((int(x), int(y), int(x + w), int(y + h)))
    gray = crop.convert("L").resize((256, 256), Image.BILINEAR)
    rows = np.asarray(gray, dtype=np.float64).tolist()
    return round(float(laplacian_variance(rows)), 3)


def _write_pack(pack_dir: Path, *, identity_id: str, provenance: str,
                source_path: Path, source_note: str, app,
                sex: Optional[str] = None) -> dict:
    from forgecore import qa as forge_qa
    from forgecore.identity import validate_pack
    from swapforge import raster

    source_pil = _pil_source(source_path)
    source_det = _detect(app, source_pil.convert("RGB"))
    front = _fit_crop(source_pil, source_det["box"])
    views = _derive_views(front)

    if pack_dir.exists():
        shutil.rmtree(pack_dir)
    (pack_dir / "faces").mkdir(parents=True)
    face_boxes: dict[str, dict] = {}
    sharpness: dict[str, float] = {}
    occlusion: dict[str, bool] = {}
    embeddings: dict[str, list[float]] = {}

    import numpy as np
    for view in FIXTURE_VIEWS:
        view_path = pack_dir / "faces" / f"{view}.png"
        views[view].save(view_path, format="PNG")
        view_rgb = views[view].convert("RGB")
        det = _detect(app, view_rgb)
        box = det["box"]
        face_boxes[view] = {
            "x": round(box["x"], 3),
            "y": round(box["y"], 3),
            "w": round(box["w"], 3),
            "h": round(box["h"], 3),
        }
        sharpness[view] = _sharpness(app, view_rgb, box)
        raw_rgb = np.asarray(view_rgb, dtype=np.uint8).tobytes()
        core_img = raster.Image(FIXTURE_SIZE, FIXTURE_SIZE, raw_rgb)
        occ = swapforge_qa_occlusion(core_img, box)
        occlusion[view] = bool(occ["occluded"])
        embeddings[view] = det["embedding"]

    self_cos = forge_qa.self_cosine(embeddings)
    self_cos_round = round(float(self_cos), 6)
    all_clear = not any(occlusion.values())
    short_sides = {
        view: round(min(face_boxes[view]["w"], face_boxes[view]["h"]), 3)
        for view in ("front", "three_quarter", "left")
    }
    passed = bool(all_clear and self_cos_round >= forge_qa.MIN_SELF_COSINE and
                  min(sharpness[v] for v in ("front", "three_quarter", "left"))
                  >= forge_qa.SHARPNESS_FLOOR and
                  min(min(face_boxes[v]["w"], face_boxes[v]["h"])
                      for v in ("front", "three_quarter", "left"))
                  >= forge_qa.MIN_FACE_PX)

    manifest = {
        "identity_id": identity_id,
        "schema_version": 1,
        "provenance": provenance,
        "renderer": "swapforge-fixture",
        "model": "insightface/buffalo_l+w600k_r50",
        "seed": source_path.name,
        "created_at": CREATED_AT,
        "source": {
            "path": str(source_path),
            "sha256": _sha256_file(source_path),
            "note": source_note,
        },
    }
    _json_write(pack_dir / "identity.json", manifest)
    _json_write(pack_dir / "skin.json", {
        "tone": "captured" if provenance == "captured" else "generated",
        "source": source_note,
    })
    _json_write(pack_dir / "hair.json", {
        "texture": "captured" if provenance == "captured" else "generated",
        "source": source_note,
    })
    head_manifest = {
        "schema_version": 1,
        "identity_id": identity_id,
        "views": list(FIXTURE_VIEWS),
        "source": source_note,
    }
    if sex:
        head_manifest["sex"] = sex
    _json_write(pack_dir / "head_manifest.json", head_manifest)
    qa_json = {
        "version": 1,
        "face_boxes": face_boxes,
        "sharpness": sharpness,
        "occlusion": occlusion,
        "self_cosine": self_cos_round,
        "passed": passed,
    }
    _json_write(pack_dir / "qa.json", qa_json)

    reasons = validate_pack(pack_dir)
    if reasons:
        raise RuntimeError(f"fixture pack failed forgecore gate: {reasons}")
    return {
        "identity_id": identity_id,
        "provenance": provenance,
        "directory": str(pack_dir),
        "faces": list(FIXTURE_VIEWS),
        "gate_passed": True,
        "self_cosine": self_cos_round,
        "face_boxes": face_boxes,
        "min_short_side_px": round(min(short_sides.values()), 3),
        "sharpness": sharpness,
        "occlusion": occlusion,
        "source_note": source_note,
        "sex": sex,
    }


def swapforge_qa_occlusion(image, box: dict) -> dict:
    from swapforge import qa as swap_qa
    return swap_qa.occlusion_score(image, box)


def _sanitize_backend(info: dict) -> dict:
    out = dict(info)
    home = str(Path.home())
    for key in ("model_root", "swapper_path"):
        if key in out and isinstance(out[key], str):
            out[key] = out[key].replace(home, "~")
    return out


def _sanitize_pack_info(info: dict) -> dict:
    out = dict(info)
    directory = Path(out.get("directory", ""))
    try:
        out["directory"] = str(directory.relative_to(ROOT))
    except ValueError:
        pass
    return out


def build_fixture(fixture_root: Path = DEFAULT_FIXTURE_ROOT,
                  summary_out: Optional[Path] = DEFAULT_SUMMARY) -> dict:
    from swapforge import image as swap_image_module

    fixture_root = Path(fixture_root)
    if fixture_root.exists():
        shutil.rmtree(fixture_root)
    fixture_root.mkdir(parents=True)
    app = _load_app()

    target_path = fixture_root / "target.png"
    shutil.copy2(REAL_TARGET, target_path)
    target_info = {
        "path_local": str(target_path.relative_to(ROOT)),
        "source": "real ESPN public NFL headshot (local calibration set)",
        "sha256": _sha256_file(target_path),
        "size": list(raster_size(target_path)),
    }

    captured = _write_pack(
        fixture_root / "captured_pack",
        identity_id="fixture-captured-01",
        provenance="captured",
        source_path=REAL_SOURCE,
        source_note=("real ESPN public NFL headshot; front from the captured "
                     "photo, three_quarter/left/right/up derived by yaw/pitch "
                     "remap of the same captured photo for this single-subject "
                     "fixture"),
        app=app,
        sex="man",
    )
    generated = None
    if GENERATED_SOURCE.is_file():
        generated = _write_pack(
            fixture_root / "generated_pack",
            identity_id="fixture-generated-01",
            provenance="generated",
            source_path=GENERATED_SOURCE,
            source_note=("existing generated college-women headshot from the "
                         "local headshot library; views derived by yaw/pitch "
                         "remap for this fixture"),
            app=app,
            sex="woman",
        )

    runs = {}
    for label, pack_info in (("captured", captured), ("generated", generated)):
        if pack_info is None:
            continue
        out_path = fixture_root / f"{label}_output.png"
        report_path = fixture_root / f"{label}_swap_run.json"
        run = swap_image_module.swap_image(
            pack_info["directory"], target_path, out_path,
            backend="local", report_path=report_path)
        backend_info = _sanitize_backend(run["backend"])
        runs[label] = {
            "identity_id": pack_info["identity_id"],
            "provenance": pack_info["provenance"],
            "backend": backend_info,
            "run_id": run["run_id"],
            "local_output": str(out_path.relative_to(ROOT)),
            "local_report": str(report_path.relative_to(ROOT)),
            "output_sha256": run["outputs"]["image"]["sha256"],
            "passed": run["passed"],
            "qa": {
                "identity": run["qa"]["identity"],
                "seam": run["qa"]["seam"],
                "colour": run["qa"]["colour"],
                "occlusion": run["qa"]["occlusion"],
                "thresholds": run["qa"]["thresholds"],
                "passed": run["qa"]["passed"],
                "reasons": run["qa"]["reasons"],
            },
        }

    summary = {
        "schema_version": 1,
        "wave": "W2 swapforge-core",
        "created_at": CREATED_AT,
        "note": ("Fixture images, outputs and full SwapRun reports stay local "
                 "under the git-ignored data/swapforge/ tree and are not "
                 "committed; this tracked JSON is the small summary."),
        "target": target_info,
        "captured_pack": _sanitize_pack_info(captured),
        "generated_pack": _sanitize_pack_info(generated) if generated else None,
        "runs": runs,
        "passed": all(run["passed"] for run in runs.values()),
    }
    _json_write(fixture_root / "fixture_summary.json", summary)
    if summary_out is not None:
        _json_write(Path(summary_out), summary)
    return summary


def _quality_qa_excerpt(qa: dict) -> dict:
    return {
        "identity": qa["identity"],
        "seam": qa["seam"],
        "colour": qa["colour"],
        "occlusion": qa["occlusion"],
        "skin": qa["skin"],
        "skin_de": qa["skin_de"],
        "beard": qa["beard"],
        "beard_coverage": qa["beard_coverage"],
        "beard_removed": qa["beard_removed"],
        "hair": qa["hair"],
        "hair_seam": qa["hair_seam"],
        "headwear": qa["headwear"],
        "jewellery": qa["jewellery"],
        "thresholds": qa["thresholds"],
        "passed": qa["passed"],
        "reasons": qa["reasons"],
    }


def _quality_target_info(target_path: Path, fixture_root: Path,
                         source: str) -> dict:
    return {
        "path_local": _rel(target_path),
        "source": source,
        "sha256": _sha256_file(target_path),
        "size": list(raster_size(target_path)),
    }


def build_quality_fixture(fixture_root: Path = DEFAULT_QUALITY_ROOT,
                          summary_out: Optional[Path] = DEFAULT_QUALITY_SUMMARY
                          ) -> dict:
    """Build and run the W2.5 quality fixture pairs under data/swapforge/quality."""
    from swapforge import image as swap_image_module

    fixture_root = Path(fixture_root)
    if fixture_root.exists():
        shutil.rmtree(fixture_root)
    fixture_root.mkdir(parents=True)
    app = _load_app()

    target_path = fixture_root / "target_existing.png"
    shutil.copy2(REAL_TARGET, target_path)
    woman_target = fixture_root / "target_hatless_woman.png"
    shutil.copy2(HATLESS_WOMAN_TARGET, woman_target)
    light_target = fixture_root / "target_light.png"
    shutil.copy2(LIGHT_TARGET, light_target)

    captured = _write_pack(
        fixture_root / "captured_man_pack",
        identity_id="fixture-quality-captured-man",
        provenance="captured",
        source_path=REAL_SOURCE,
        source_note="existing W2 captured pack source (Cole Bishop)",
        app=app,
        sex="man",
    )
    generated = _write_pack(
        fixture_root / "generated_woman_pack",
        identity_id="fixture-quality-generated-woman",
        provenance="generated",
        source_path=GENERATED_SOURCE,
        source_note=("existing generated college-women headshot "
                     "(baddie5_01), marked female"),
        app=app,
        sex="woman",
    )
    dark = _write_pack(
        fixture_root / "dark_man_pack",
        identity_id="fixture-quality-dark-man",
        provenance="captured",
        source_path=DARK_SOURCE,
        source_note="dark-skin captured pack source (Devon Achane)",
        app=app,
        sex="man",
    )

    runs_spec = [
        ("existing_captured", captured, target_path, "man", {}),
        ("existing_generated", generated, target_path, "woman", {}),
        ("existing_generated_keep_hat", generated, target_path, "woman",
         {"keep_hat": True}),
        ("hatless_woman_target", generated, woman_target, "woman", {}),
        ("dark_pack_light_target", dark, light_target, "man", {}),
    ]
    runs: dict[str, dict] = {}
    for label, pack_info, target_img, sex, settings in runs_spec:
        out_path = fixture_root / f"{label}_output.png"
        report_path = fixture_root / f"{label}_swap_run.json"
        run = swap_image_module.swap_image(
            pack_info["directory"], target_img, out_path,
            backend="local", report_path=report_path, settings=settings)
        runs[label] = {
            "identity_id": pack_info["identity_id"],
            "provenance": pack_info["provenance"],
            "pack_sex": pack_info.get("sex") or sex,
            "target": str(target_img.relative_to(ROOT)),
            "settings": run["settings"],
            "backend": _sanitize_backend(run["backend"]),
            "run_id": run["run_id"],
            "local_output": str(out_path.relative_to(ROOT)),
            "local_report": str(report_path.relative_to(ROOT)),
            "output_sha256": run["outputs"]["image"]["sha256"],
            "passed": run["passed"],
            "qa": _quality_qa_excerpt(run["qa"]),
        }

    thresholds = runs["existing_captured"]["qa"]["thresholds"]
    skin_de_max = max(r["qa"]["skin_de"] for r in runs.values())
    female_runs = {k: v for k, v in runs.items() if v["pack_sex"] == "woman"}
    female_beard_max = max(r["qa"]["beard_coverage"]
                           for r in female_runs.values())
    hair_seam_max = max(r["qa"]["hair_seam"] for r in runs.values())
    hatless = runs["hatless_woman_target"]["qa"]["headwear"]
    keep_hat = runs["existing_generated_keep_hat"]["qa"]["headwear"]
    acceptance = {
        "skin_de_max": round(skin_de_max, 4),
        "skin_de_limit": thresholds["skin_de_max"],
        "skin_de_ok": skin_de_max <= thresholds["skin_de_max"],
        "female_beard_coverage_max": round(female_beard_max, 4),
        "female_beard_limit": thresholds["beard_coverage_max_female"],
        "female_beard_ok": female_beard_max <= thresholds[
            "beard_coverage_max_female"],
        "hair_seam_max": round(hair_seam_max, 4),
        "hair_seam_limit": thresholds["hair_seam_max"],
        "hair_seam_ok": hair_seam_max <= thresholds["hair_seam_max"],
        "hatless_target_has_no_hat": not hatless["output_detected"],
        "keep_hat_works": bool(keep_hat["kept"] and
                               not keep_hat["removed"] and
                               keep_hat["output_detected"]),
    }
    all_runs_passed = all(r["passed"] for r in runs.values())
    accepted = bool(
        all_runs_passed and acceptance["skin_de_ok"] and
        acceptance["female_beard_ok"] and acceptance["hair_seam_ok"] and
        acceptance["hatless_target_has_no_hat"] and
        acceptance["keep_hat_works"])
    summary = {
        "schema_version": 1,
        "wave": "W2.5 swapforge-quality",
        "created_at": CREATED_AT,
        "note": ("Quality fixture images, outputs and full SwapRun reports "
                 "stay local under the git-ignored data/swapforge/quality/ "
                 "tree; this tracked JSON is the small summary."),
        "targets": {
            "existing": _quality_target_info(
                target_path, fixture_root,
                "existing W2 target (real ESPN public NFL headshot)"),
            "hatless_woman": _quality_target_info(
                woman_target, fixture_root,
                "hatless woman target (local calibration headshot)"),
            "light_skin": _quality_target_info(
                light_target, fixture_root,
                "light-skin target for the dark-skin/light-skin pair"),
        },
        "packs": {
            "captured_man": _sanitize_pack_info(captured),
            "generated_woman": _sanitize_pack_info(generated),
            "dark_man": _sanitize_pack_info(dark),
        },
        "runs": runs,
        "acceptance": acceptance,
        "passed": accepted,
    }
    _json_write(fixture_root / "quality_summary.json", summary)
    if summary_out is not None:
        _json_write(Path(summary_out), summary)
    return summary


def _composite_qa_excerpt(qa: dict) -> dict:
    return {
        "identity": qa["identity"],
        "seam": qa["seam"],
        "colour": qa["colour"],
        "occlusion": qa["occlusion"],
        "skin": qa["skin"],
        "skin_de": qa["skin_de"],
        "neck_de_left": qa["neck_de_left"],
        "neck_de_right": qa["neck_de_right"],
        "chin_de": qa["chin_de"],
        "jaw_seam": qa["jaw_seam"],
        "jaw_seam_detail": qa.get("jaw_seam_detail"),
        "beard": qa["beard"],
        "beard_coverage": qa["beard_coverage"],
        "beard_removed": qa["beard_removed"],
        "hair": qa["hair"],
        "hair_seam": qa["hair_seam"],
        "hair_transferred": qa["hair_transferred"],
        "headwear": qa["headwear"],
        "jewellery": qa["jewellery"],
        "thresholds": qa["thresholds"],
        "passed": qa["passed"],
        "reasons": qa["reasons"],
    }


def _rel(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def _write_close_crop(output_path: Path, qa_box: dict, crop_path: Path) -> dict:
    from swapforge import raster
    image, alpha = raster.read_png_rgba(output_path)
    x, y, w, h = (float(qa_box["x"]), float(qa_box["y"]),
                  float(qa_box["w"]), float(qa_box["h"]))
    x0 = max(0, int(round(x - 0.06 * w)))
    x1 = min(image.width, int(round(x + 1.06 * w)))
    y0 = max(0, int(round(y + 0.52 * h)))
    y1 = min(image.height, int(round(y + 1.22 * h)))
    cw, ch = max(1, x1 - x0), max(1, y1 - y0)
    crop_img = image.crop(x0, y0, cw, ch)
    crop_alpha = None if alpha is None else b"".join(
        alpha[y * image.width + x0:y * image.width + x0 + cw]
        for y in range(y0, y0 + ch))
    raster.write_png(crop_img, crop_path, alpha=crop_alpha)
    return {
        "local_path": _rel(crop_path),
        "size": [cw, ch],
        "region": [x0, y0, x0 + cw, y0 + ch],
    }


def build_composite_fixture(fixture_root: Path = DEFAULT_COMPOSITE_ROOT,
                            summary_out: Optional[Path] = DEFAULT_COMPOSITE_SUMMARY
                            ) -> dict:
    """Build and run the W2.6 composite fixture under data/swapforge/composite."""
    from swapforge import image as swap_image_module

    fixture_root = Path(fixture_root)
    if fixture_root.exists():
        shutil.rmtree(fixture_root)
    fixture_root.mkdir(parents=True)
    app = _load_app()

    target_path = fixture_root / "target_existing.png"
    shutil.copy2(REAL_TARGET, target_path)
    woman_target = fixture_root / "target_hatless_woman.png"
    shutil.copy2(HATLESS_WOMAN_TARGET, woman_target)
    light_target = fixture_root / "target_light.png"
    shutil.copy2(LIGHT_TARGET, light_target)

    captured = _write_pack(
        fixture_root / "captured_man_pack",
        identity_id="fixture-composite-captured-man",
        provenance="captured",
        source_path=REAL_SOURCE,
        source_note="existing W2 captured pack source (Cole Bishop)",
        app=app,
        sex="man",
    )
    generated = _write_pack(
        fixture_root / "generated_woman_pack",
        identity_id="fixture-composite-generated-woman",
        provenance="generated",
        source_path=GENERATED_SOURCE,
        source_note=("existing generated college-women headshot "
                     "(baddie5_01), marked female"),
        app=app,
        sex="woman",
    )
    dark = _write_pack(
        fixture_root / "dark_man_pack",
        identity_id="fixture-composite-dark-man",
        provenance="captured",
        source_path=DARK_SOURCE,
        source_note="dark-skin captured pack source (Devon Achane)",
        app=app,
        sex="man",
    )

    runs_spec = [
        ("existing_captured", captured, target_path, "man", {}),
        ("existing_generated", generated, target_path, "woman", {}),
        ("existing_generated_keep_hat", generated, target_path, "woman",
         {"keep_hat": True}),
        ("existing_generated_keep_target_hair", generated, target_path, "woman",
         {"keep_target_hair": True}),
        ("hatless_woman_target", generated, woman_target, "woman", {}),
        ("dark_pack_light_target", dark, light_target, "man", {}),
    ]
    runs: dict[str, dict] = {}
    for label, pack_info, target_img, sex, settings in runs_spec:
        out_path = fixture_root / f"{label}_output.png"
        report_path = fixture_root / f"{label}_swap_run.json"
        run = swap_image_module.swap_image(
            pack_info["directory"], target_img, out_path,
            backend="local", report_path=report_path, settings=settings)
        crop_path = fixture_root / f"{label}_close_crop.png"
        close_crop = _write_close_crop(out_path, run["qa"]["box"], crop_path)
        runs[label] = {
            "identity_id": pack_info["identity_id"],
            "provenance": pack_info["provenance"],
            "pack_sex": pack_info.get("sex") or sex,
            "target": _rel(target_img),
            "settings": run["settings"],
            "backend": _sanitize_backend(run["backend"]),
            "run_id": run["run_id"],
            "local_output": _rel(out_path),
            "local_report": _rel(report_path),
            "local_close_crop": close_crop,
            "output_sha256": run["outputs"]["image"]["sha256"],
            "composite": run.get("composite"),
            "passed": run["passed"],
            "qa": _composite_qa_excerpt(run["qa"]),
        }

    thresholds = runs["existing_captured"]["qa"]["thresholds"]
    neck_max = max(max(r["qa"]["neck_de_left"], r["qa"]["neck_de_right"])
                   for r in runs.values())
    chin_max = max(r["qa"]["chin_de"] for r in runs.values())
    jaw_max = max(r["qa"]["jaw_seam"] for r in runs.values())
    skin_max = max(r["qa"]["skin_de"] for r in runs.values())
    female_runs = {k: v for k, v in runs.items() if v["pack_sex"] == "woman"}
    female_beard_max = max(r["qa"]["beard_coverage"]
                           for r in female_runs.values())
    hair_seam_max = max(r["qa"]["hair_seam"] for r in runs.values())
    identity_min = min(r["qa"]["identity"]["cosine"] for r in runs.values())
    hatless = runs["hatless_woman_target"]["qa"]["headwear"]
    keep_hat = runs["existing_generated_keep_hat"]["qa"]["headwear"]
    keep_hair_run = runs["existing_generated_keep_target_hair"]
    keep_hair = keep_hair_run["qa"]["headwear"]
    mask_rectangular = any(
        bool((r.get("composite") or {}).get("mask", {}).get("rectangular"))
        for r in runs.values())
    default_labels = ("existing_captured", "existing_generated",
                      "hatless_woman_target", "dark_pack_light_target")
    hair_transferred_ok = all(
        runs[label]["qa"]["hair_transferred"] for label in default_labels)
    hair_stayed_ok = all(
        not runs[label]["qa"]["hair_transferred"]
        for label in ("existing_generated_keep_hat",
                      "existing_generated_keep_target_hair"))
    acceptance = {
        "identity_min_cosine": round(identity_min, 6),
        "identity_limit": thresholds["identity_min_cosine"],
        "identity_ok": identity_min >= thresholds["identity_min_cosine"],
        "skin_de_max": round(skin_max, 4),
        "skin_de_limit": thresholds["skin_de_max"],
        "skin_de_ok": skin_max <= thresholds["skin_de_max"],
        "neck_de_max": round(neck_max, 4),
        "neck_de_limit": thresholds["neck_de_max"],
        "neck_de_ok": neck_max <= thresholds["neck_de_max"],
        "chin_de_max": round(chin_max, 4),
        "chin_de_limit": thresholds["chin_de_max"],
        "chin_de_ok": chin_max <= thresholds["chin_de_max"],
        "jaw_seam_max_measured": round(jaw_max, 6),
        "jaw_seam_limit": thresholds["jaw_seam_max"],
        "jaw_seam_ok": jaw_max <= thresholds["jaw_seam_max"],
        "female_beard_coverage_max": round(female_beard_max, 4),
        "female_beard_limit": thresholds["beard_coverage_max_female"],
        "female_beard_ok": female_beard_max <= thresholds[
            "beard_coverage_max_female"],
        "hair_seam_max": round(hair_seam_max, 4),
        "hair_seam_limit": thresholds["hair_seam_max"],
        "hair_seam_ok": hair_seam_max <= thresholds["hair_seam_max"],
        "hair_transferred_ok": bool(hair_transferred_ok),
        "hair_kept_with_flags_ok": bool(hair_stayed_ok),
        "hatless_target_has_no_hat": not hatless["output_detected"],
        "keep_hat_works": bool(keep_hat["kept"] and
                               not keep_hat["removed"] and
                               keep_hat["output_detected"]),
        "keep_target_hair_works": bool(
            keep_hair.get("kept_target_hair") and
            not keep_hair_run["qa"]["hair_transferred"] and
            not keep_hair_run["qa"]["hair"]["expected"]),
        "no_facebox_edge_mask": not mask_rectangular,
    }
    all_runs_passed = all(r["passed"] for r in runs.values())
    accepted = bool(
        all_runs_passed and acceptance["identity_ok"] and
        acceptance["skin_de_ok"] and acceptance["neck_de_ok"] and
        acceptance["chin_de_ok"] and acceptance["jaw_seam_ok"] and
        acceptance["female_beard_ok"] and acceptance["hair_seam_ok"] and
        acceptance["hair_transferred_ok"] and
        acceptance["hair_kept_with_flags_ok"] and
        acceptance["hatless_target_has_no_hat"] and
        acceptance["keep_hat_works"] and
        acceptance["keep_target_hair_works"] and
        acceptance["no_facebox_edge_mask"])
    summary = {
        "schema_version": 1,
        "wave": "W2.6 swapforge-composite",
        "created_at": CREATED_AT,
        "note": ("Composite fixture images, close crops, outputs and full "
                 "SwapRun reports stay local under the git-ignored "
                 "data/swapforge/composite/ tree; this tracked JSON is the "
                 "small summary."),
        "targets": {
            "existing": _quality_target_info(
                target_path, fixture_root,
                "existing W2 target (real ESPN public NFL headshot)"),
            "hatless_woman": _quality_target_info(
                woman_target, fixture_root,
                "hatless woman target (local calibration headshot)"),
            "light_skin": _quality_target_info(
                light_target, fixture_root,
                "light-skin target for the dark-head/light-body pair"),
        },
        "packs": {
            "captured_man": _sanitize_pack_info(captured),
            "generated_woman": _sanitize_pack_info(generated),
            "dark_man": _sanitize_pack_info(dark),
        },
        "runs": runs,
        "acceptance": acceptance,
        "passed": accepted,
    }
    _json_write(fixture_root / "composite_summary.json", summary)
    if summary_out is not None:
        _json_write(Path(summary_out), summary)
    return summary


def _copy_body_target(label: str, filename: str, target: Path) -> dict:
    source = BODY_TARGET_ROOT / filename
    if label != "short-heavy" or source.is_file():
        shutil.copyfile(source, target)
        return {"file": filename}

    # The local prompt set has the short-heavy profile but no head-to-toe
    # render. Derive a repeatable short-heavy stress target from a full-body
    # heavy render. Leave the head, shoulder span, and fixture canvas intact.
    from PIL import Image
    filename = "ceilings/18_mass_very_heavy.png"
    with Image.open(BODY_TARGET_ROOT / filename) as source_image:
        full = source_image.convert("RGBA")
    w, h = full.size
    split = round(0.24 * h)
    scale = 0.90
    lower = full.crop((0, split, w, h))
    size = (w, round((h - split) * scale))
    # Resize the straight colour and alpha planes separately so the fixture
    # keeps the original backdrop colour beneath its transparent pixels.
    rgb = lower.convert("RGB").resize(size, Image.Resampling.LANCZOS)
    rgb.putalpha(lower.getchannel("A").resize(size, Image.Resampling.LANCZOS))
    full.paste(rgb, (0, split))
    bottom = split + size[1]
    padding = rgb.crop((0, size[1] - 1, w, size[1])).resize((w, h - bottom))
    padding.putalpha(0)
    full.paste(padding, (0, bottom))
    full.save(target)
    return {"file": filename, "below_shoulder_y": split,
            "vertical_scale_below_shoulders": scale}


def build_body_fixture(fixture_root: Path = DEFAULT_BODY_ROOT,
                       summary_out: Optional[Path] = DEFAULT_BODY_SUMMARY) -> dict:
    """Run local InsightFace and save full-frame reports and jaw detail crops."""
    from swapforge.image import qa_image, swap_image
    from swapforge.swap import LocalInsightFaceBackend

    fixture_root.mkdir(parents=True, exist_ok=True)
    backend = LocalInsightFaceBackend()
    runs = {}
    for i, (label, filename) in enumerate(BODY_TARGETS.items(), start=1):
        target = fixture_root / f"{label}_target.png"
        source = GENERATED_SOURCE.with_name(f"baddie5_{i:02d}.png")
        pack = fixture_root / f"{label}_generated_pack"
        output = fixture_root / f"{label}_output.png"
        target_source = _copy_body_target(label, filename, target)
        _write_pack(pack, identity_id=f"fixture-body-{label}", provenance="generated",
                    source_path=source, source_note="Generated female portrait with derived views",
                    app=backend._app, sex="female")
        run = swap_image(pack, target, output, backend=backend,
                         report_path=fixture_root / f"{label}_swap_run.json")
        rescored = qa_image(pack, target, output, backend=backend,
                            report_path=fixture_root / f"{label}_body_qa.json")
        scores = run["qa"]
        runs[label] = {
            "target_source": target_source,
            "target_sha256": run["target"]["sha256"],
            "pack_source": source.name,
            "output_sha256": run["outputs"]["image"]["sha256"],
            "close_crop": _write_close_crop(
                output, scores["box"], fixture_root / f"{label}_close_crop.png"),
            "qa": {**_composite_qa_excerpt(scores),
                   **{key: scores[key] for key in (
                       "alpha", "alpha_preserved", "head_scale", "hair_coverage",
                       "resolution")}},
            "body_qa_matches": rescored["qa"] == scores,
            "passed": (run["passed"] and rescored["qa"] == scores and
                       scores["head_scale"]["body_framed"] and
                       scores["head_scale"]["shoulder_width"] is not None),
        }
    summary = {
        "backend": _sanitize_backend(backend.info()),
        "runs": runs,
        "passed": all(run["passed"] for run in runs.values()),
    }
    _json_write(fixture_root / "body_scale_summary.json", summary)
    if summary_out is not None:
        _json_write(summary_out, summary)
    return summary


def raster_size(path: Path):
    from swapforge import raster
    return raster.png_header_size(path)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Build and run the SwapForge fixture")
    parser.add_argument("--root", default=None,
                        help="local git-ignored fixture root")
    parser.add_argument("--summary-out", default=None,
                        help="tracked JSON summary path (use '' to skip)")
    parser.add_argument("--quality", action="store_true",
                        help="build the W2.5 quality fixture under "
                             "data/swapforge/quality/")
    parser.add_argument("--composite", action="store_true",
                        help="build the W2.6 composite fixture under "
                             "data/swapforge/composite/")
    parser.add_argument("--body-scale", action="store_true",
                        help="build the W2.7 full-body fixture")
    args = parser.parse_args(argv)
    if args.body_scale:
        root = Path(args.root) if args.root else DEFAULT_BODY_ROOT
        summary_out = (DEFAULT_BODY_SUMMARY if args.summary_out is None else
                       Path(args.summary_out) if args.summary_out else None)
        summary = build_body_fixture(root, summary_out)
        for label, run in summary["runs"].items():
            print(f"  {label}: {'PASSED' if run['passed'] else 'FAILED'} "
                  f"{run['qa']['reasons']}")
        return 0 if summary["passed"] else 1
    if args.composite:
        root = Path(args.root) if args.root else DEFAULT_COMPOSITE_ROOT
        summary_out = (Path(args.summary_out) if args.summary_out
                       else DEFAULT_COMPOSITE_SUMMARY)
        summary = build_composite_fixture(root, summary_out)
        print(f"composite fixture {'PASSED' if summary['passed'] else 'FAILED'} — "
              f"written to {root}; summary {summary_out}")
        for label, run in summary["runs"].items():
            qa_block = run["qa"]
            print(f"  {label}: identity={qa_block['identity']['cosine']} "
                  f"skin_de={qa_block['skin_de']} "
                  f"neck={qa_block['neck_de_left']}/{qa_block['neck_de_right']} "
                  f"chin={qa_block['chin_de']} "
                  f"jaw_seam={qa_block['jaw_seam']} "
                  f"beard={qa_block['beard_coverage']} "
                  f"hair_seam={qa_block['hair_seam']} "
                  f"hair_transferred={qa_block['hair_transferred']} "
                  f"passed={run['passed']}")
        return 0 if summary["passed"] else 1
    if args.quality:
        root = Path(args.root) if args.root else DEFAULT_QUALITY_ROOT
        summary_out = (Path(args.summary_out) if args.summary_out
                       else DEFAULT_QUALITY_SUMMARY)
        summary = build_quality_fixture(root, summary_out)
        print(f"quality fixture {'PASSED' if summary['passed'] else 'FAILED'} — "
              f"written to {root}; summary {summary_out}")
        for label, run in summary["runs"].items():
            qa = run["qa"]
            print(f"  {label}: identity={qa['identity']['cosine']} "
                  f"skin_de={qa['skin_de']} "
                  f"beard={qa['beard_coverage']} "
                  f"hair_seam={qa['hair_seam']} "
                  f"passed={run['passed']}")
        return 0 if summary["passed"] else 1
    root = Path(args.root) if args.root else DEFAULT_FIXTURE_ROOT
    summary_out = (Path(args.summary_out) if args.summary_out
                   else DEFAULT_SUMMARY)
    if args.summary_out == "":
        summary_out = None
    summary = build_fixture(root, summary_out)
    print(f"fixture {'PASSED' if summary['passed'] else 'FAILED'} — "
          f"written to {root}; summary {summary_out or '(skipped)'}")
    for label, run in summary["runs"].items():
        print(f"  {label}: identity={run['qa']['identity']['cosine']} "
              f"seam={run['qa']['seam']['score']} "
              f"colour_face={run['qa']['colour']['face_delta']} "
              f"passed={run['passed']}")
    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
