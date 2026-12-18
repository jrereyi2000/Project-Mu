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

    def transform(degrees: float, squeeze: float = 1.0):
        im = front
        if squeeze != 1.0:
            w, h = im.size
            new_w = max(1, int(round(w * squeeze)))
            scaled = im.resize((new_w, h), Image.BICUBIC)
            canvas = Image.new("RGB", (w, h), (128, 128, 128))
            canvas.paste(scaled, ((w - new_w) // 2, 0))
            im = canvas
        if degrees:
            im = im.rotate(degrees, resample=Image.BICUBIC,
                           fillcolor=(128, 128, 128))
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
                source_path: Path, source_note: str, app) -> dict:
    from forgecore import qa as forge_qa
    from forgecore.identity import validate_pack
    from swapforge import raster

    source_pil = _pil_rgb(source_path)
    source_det = _detect(app, source_pil)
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
        det = _detect(app, views[view])
        box = det["box"]
        face_boxes[view] = {
            "x": round(box["x"], 3),
            "y": round(box["y"], 3),
            "w": round(box["w"], 3),
            "h": round(box["h"], 3),
        }
        sharpness[view] = _sharpness(app, views[view], box)
        raw_rgb = np.asarray(views[view], dtype=np.uint8).tobytes()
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
    _json_write(pack_dir / "head_manifest.json", {
        "schema_version": 1,
        "identity_id": identity_id,
        "views": list(FIXTURE_VIEWS),
        "source": source_note,
    })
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


def raster_size(path: Path):
    from swapforge import raster
    return raster.png_header_size(path)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Build and run the W2 SwapForge fixture")
    parser.add_argument("--root", default=str(DEFAULT_FIXTURE_ROOT),
                        help="local git-ignored fixture root")
    parser.add_argument("--summary-out", default=str(DEFAULT_SUMMARY),
                        help="tracked JSON summary path (use '' to skip)")
    args = parser.parse_args(argv)
    summary_out = Path(args.summary_out) if args.summary_out else None
    summary = build_fixture(Path(args.root), summary_out)
    print(f"fixture {'PASSED' if summary['passed'] else 'FAILED'} — "
          f"written to {args.root}; summary {args.summary_out or '(skipped)'}")
    for label, run in summary["runs"].items():
        print(f"  {label}: identity={run['qa']['identity']['cosine']} "
              f"seam={run['qa']['seam']['score']} "
              f"colour_face={run['qa']['colour']['face_delta']} "
              f"passed={run['passed']}")
    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
