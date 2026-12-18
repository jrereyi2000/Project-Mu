"""W2 SwapForge core tests: gate, mock swap, QA thresholds, CLI, imports."""

from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from forgecore.errors import BackendUnavailableError, IdentityPackError
from swapforge import cli, identity, image, qa, raster, swap, track, video
from swapforge.raster import Image

ROOT = Path(__file__).resolve().parent.parent


def _pattern_image(width: int = 64, height: int = 64, seed: int = 1) -> Image:
    pixels = bytearray(width * height * 3)
    idx = 0
    for y in range(height):
        for x in range(width):
            r = 60 + ((x * 5 + seed * 29) % 150)
            g = 70 + ((y * 3 + seed * 17) % 130)
            b = 80 + (((x + y) * 2 + seed * 11) % 120)
            # Brighter central ellipse so the face box is never mostly dark.
            dx = (x - width / 2.0) / (width / 2.0)
            dy = (y - height / 2.0) / (height / 2.0)
            if dx * dx + dy * dy <= 0.65:
                r = min(255, r + 35)
                g = min(255, g + 35)
                b = min(255, b + 35)
            pixels[idx] = r
            pixels[idx + 1] = g
            pixels[idx + 2] = b
            idx += 3
    return Image(width, height, pixels)


def _write_png(path: Path, width: int = 64, height: int = 64,
               seed: int = 1) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    raster.write_png(_pattern_image(width, height, seed), path)
    return path


GOOD_QA = {
    "version": 1,
    "face_boxes": {
        "front": {"x": 4, "y": 4, "w": 560, "h": 620},
        "three_quarter": {"x": 4, "y": 4, "w": 540, "h": 600},
        "left": {"x": 4, "y": 4, "w": 520, "h": 580},
        "right": {"x": 4, "y": 4, "w": 520, "h": 580},
    },
    "sharpness": {"front": 180.0, "three_quarter": 150.0, "left": 140.0,
                  "right": 140.0},
    "occlusion": {"front": False, "three_quarter": False, "left": False,
                  "right": False},
    "self_cosine": 0.84,
    "passed": True,
}


def _clean(path: Path) -> Path:
    if path.exists():
        for item in sorted(path.rglob("*"), reverse=True):
            if item.is_file() or item.is_symlink():
                item.unlink()
            elif item.is_dir():
                item.rmdir()
        path.rmdir()
    return path


def _make_pack(directory: Path, *, provenance: str = "generated",
               faces=("front", "three_quarter", "left"),
               expressions: bool = False,
               manifest_extra: dict | None = None,
               qa_data: dict | None = None,
               omit_files: tuple[str, ...] = (),
               omit_views: tuple[str, ...] = ()) -> Path:
    _clean(directory)
    directory.mkdir(parents=True)
    manifest = {
        "identity_id": "test-pack-01",
        "schema_version": 1,
        "provenance": provenance,
        "renderer": "test",
        "model": "test-model",
        "seed": "seed-01",
        "created_at": "2026-12-18T00:00:00Z",
    }
    manifest.update(manifest_extra or {})
    (directory / "identity.json").write_text(json.dumps(manifest),
                                             encoding="utf-8")
    (directory / "faces").mkdir()
    for seed, view in enumerate(faces, start=1):
        if view in omit_views:
            continue
        _write_png(directory / "faces" / f"{view}.png", 64, 64, seed)
    if expressions:
        (directory / "expressions").mkdir()
        for name in identity.FACE_VIEWS[:3]:
            _write_png(directory / "expressions" / f"{name}.png", 16, 16, 4)
    for name, default in (
            ("skin.json", {"tone": "medium"}),
            ("hair.json", {"texture": "curly"}),
            ("head_manifest.json", {"schema_version": 1}),
            ("qa.json", GOOD_QA)):
        if name in omit_files:
            continue
        data = qa_data if name == "qa.json" and qa_data is not None else default
        (directory / name).write_text(json.dumps(data), encoding="utf-8")
    return directory


class _SpyFactory:
    def __init__(self):
        self.calls = []

    def __call__(self, name, **kwargs):
        self.calls.append(name)
        raise AssertionError("backend factory must not be called for a bad pack")


def test_pack_check_good_generated_and_captured(tmp_path):
    generated = _make_pack(tmp_path / "generated", provenance="generated")
    captured = _make_pack(tmp_path / "captured", provenance="captured",
                          faces=("front", "three_quarter", "right"))
    for pack, provenance in ((generated, "generated"), (captured, "captured")):
        result = identity.pack_check(pack)
        assert result["valid"] is True, result
        assert result["reasons"] == []
        assert result["identity_id"] == "test-pack-01"
        pack_obj = identity.load_pack(pack)
        assert pack_obj.provenance == provenance
        assert pack_obj.front_image().width == 64


def test_bad_pack_names_every_gate_failure_and_never_reaches_backend(tmp_path):
    bad = _make_pack(
        tmp_path / "bad",
        faces=(),
        omit_files=("skin.json", "hair.json"),
        manifest_extra={"schema_version": 2, "provenance": "bogus",
                        "renderer": "", "model": None, "seed": "",
                        "created_at": "bad-date"},
        qa_data={
            "face_boxes": {"front": {"w": 400, "h": 500}},
            "sharpness": {"front": 10.0, "three_quarter": 10.0, "left": 10.0},
            "occlusion": {"front": True, "three_quarter": ["hand"],
                          "left": False},
            "self_cosine": 0.21,
            "passed": False,
        })
    result = identity.pack_check(bad)
    assert result["valid"] is False
    joined = "\n".join(result["reasons"])
    for expected in ("schema_version", "provenance", "renderer", "model",
                     "seed", "created_at", "missing front.png", "3/4",
                     "profile", "skin.json", "hair.json", "face box",
                     "sharpness", "occluded", "self-cosine", "passed=false"):
        assert expected in joined, f"missing {expected!r} in {result['reasons']}"

    target = _write_png(tmp_path / "target.png", 64, 64, 9)
    out = tmp_path / "out.png"
    spy = _SpyFactory()
    with pytest.raises(IdentityPackError) as excinfo:
        image.swap_image(bad, target, out, backend="mock",
                         backend_factory=spy)
    assert excinfo.value.reasons == result["reasons"]
    assert spy.calls == []
    assert not out.exists()

    # CLI swap-image also stops before resolving the backend (the spy would fail).
    code = cli.main(["swap-image", "--pack", str(bad), "--target", str(target),
                     "--out", str(out), "--backend", "mock"],
                    backend_factory=spy)
    assert code == 1
    assert spy.calls == []
    assert not out.exists()

    # pack-check CLI names every reason and exits 1.
    result_cli = subprocess.run(
        [sys.executable, "-m", "swapforge.cli", "pack-check", str(bad)],
        capture_output=True, text=True, cwd=ROOT)
    assert result_cli.returncode == 1
    assert "INVALID IdentityPack" in result_cli.stdout
    assert "3/4" in result_cli.stdout and "self-cosine" in result_cli.stdout
    good_cli = subprocess.run(
        [sys.executable, "-m", "swapforge.cli", "pack-check",
         str(_make_pack(tmp_path / "ok", provenance="captured"))],
        capture_output=True, text=True, cwd=ROOT)
    assert good_cli.returncode == 0
    assert "VALID IdentityPack" in good_cli.stdout


def test_mock_swap_is_deterministic_and_passes_qa(tmp_path):
    pack = _make_pack(tmp_path / "pack", provenance="captured",
                      faces=("front", "three_quarter", "left"))
    target = _write_png(tmp_path / "target.png", 64, 64, 7)
    out_one = tmp_path / "out1.png"
    out_two = tmp_path / "out2.png"
    run_one = image.swap_image(pack, target, out_one, backend="mock",
                               report_path=tmp_path / "run1.json")
    run_two = image.swap_image(pack, target, out_two, backend="mock",
                               report_path=tmp_path / "run2.json")
    assert out_one.read_bytes() == out_two.read_bytes()
    assert run_one["run_id"] == run_two["run_id"]
    assert run_one["qa"] == run_two["qa"]
    assert run_one["passed"] is True, run_one["qa"]["reasons"]
    assert run_one["backend"]["name"] == "mock"
    assert run_one["backend"]["deterministic"] is True
    for key in ("identity", "seam", "colour", "occlusion",
                "thresholds", "reasons", "passed"):
        assert key in run_one["qa"]
    assert "drift" in run_one
    assert run_one["qa"]["identity"]["cosine"] >= qa.THRESHOLDS["identity_min_cosine"]
    assert run_one["qa"]["seam"]["score"] <= qa.THRESHOLDS["seam_max"]
    assert run_one["qa"]["colour"]["face_delta"] <= qa.THRESHOLDS["colour_max"]
    assert run_one["qa"]["colour"]["boundary_delta"] <= qa.THRESHOLDS["colour_boundary_max"]
    assert run_one["qa"]["occlusion"]["occluded"] is False
    assert run_one["drift"]["applicable"] is False
    assert run_one["provenance"] == "captured"
    report = json.loads((tmp_path / "run1.json").read_text())
    assert report["passed"] is True and report["outputs"]["image"]["sha256"]

    # The CLI qa command re-scores the output with the same backend.
    qa_code = cli.main(["qa", "--pack", str(pack), "--target", str(target),
                        "--out", str(out_one), "--backend", "mock"])
    assert qa_code == 0


def test_qa_threshold_logic_names_failures():
    good = {
        "identity": {"cosine": 0.86},
        "seam": {"score": 0.01},
        "colour": {"face_delta": 0.02, "boundary_delta": 0.02},
        "occlusion": {"occluded": False, "dark_fraction": 0.0, "contrast": 20.0},
    }
    assert qa.evaluate_scores(good)["passed"] is True
    cases = [
        ({"identity": {"cosine": 0.59}}, "identity cosine"),
        ({"seam": {"score": 0.2}}, "seam"),
        ({"colour": {"face_delta": 0.2, "boundary_delta": 0.0}}, "colour face delta"),
        ({"colour": {"face_delta": 0.0, "boundary_delta": 0.2}}, "colour boundary delta"),
        ({"occlusion": {"occluded": True, "dark_fraction": 0.5,
                        "contrast": 1.0}}, "occlusion detected"),
    ]
    for patch, expected in cases:
        scores = json.loads(json.dumps(good))
        scores.update(patch)
        verdict = qa.evaluate_scores(scores)
        assert verdict["passed"] is False
        assert any(expected in reason for reason in verdict["reasons"]), verdict

    # Boundary metrics detect a hard seam and an occluded dark face.
    target = _pattern_image(64, 64, 1)
    box = {"x": 8, "y": 8, "w": 48, "h": 48}
    hard = target.copy()
    for y in range(8, 56):
        for x in range(8, 56):
            hard.set_pixel(x, y, 250, 250, 250)
    seam = qa.seam_score(target, hard, box)
    assert seam["score"] > qa.THRESHOLDS["seam_max"]
    dark = Image(64, 64)
    ell = qa.occlusion_score(dark, box)
    assert ell["occluded"] is True
    assert ell["dark_fraction"] > 0.9

    # QA CLI exits 1 on a blank failed output.
    pack = _make_pack(ROOT / "tests" / "_tmp_swapforge_pack_blank", provenance="generated")
    try:
        target_path = _write_png(ROOT / "tests" / "_tmp_swapforge_target_blank.png", 64, 64, 2)
        blank_path = ROOT / "tests" / "_tmp_swapforge_blank.png"
        raster.write_png(Image(64, 64), blank_path)
        code = cli.main(["qa", "--pack", str(pack), "--target", str(target_path),
                         "--out", str(blank_path), "--backend", "mock"])
        assert code == 1
    finally:
        _clean(pack)
        for stale in (ROOT / "tests" / "_tmp_swapforge_target_blank.png",
                      ROOT / "tests" / "_tmp_swapforge_blank.png"):
            if stale.exists():
                stale.unlink()


def test_backend_contract_and_stubs(tmp_path):
    with pytest.raises(BackendUnavailableError):
        swap.resolve_backend("bogus")
    with pytest.raises(BackendUnavailableError) as excinfo:
        swap.LocalInsightFaceBackend(model_root=tmp_path)
    assert "missing cached model" in str(excinfo.value)
    with pytest.raises(NotImplementedError):
        track.track_faces([])
    with pytest.raises(BackendUnavailableError):
        video.swap_video()


def test_no_forbidden_imports_and_core_is_stdlib_only():
    forbidden = re.compile(
        r"^\s*(?:from|import)\s+(faceforge|tools|headshots|newsroom|pipeline|"
        r"engines|server|db|MuPhone)\b", re.MULTILINE)
    allowed_top = {
        "__future__", "abc", "argparse", "dataclasses", "datetime", "hashlib",
        "json", "math", "os", "pathlib", "shutil", "struct", "sys", "types",
        "typing", "zlib", "forgecore", "swapforge",
    }
    stdlib_names = set(sys.stdlib_module_names)
    for path in sorted((ROOT / "swapforge").glob("*.py")):
        text = path.read_text(encoding="utf-8")
        match = forbidden.search(text)
        assert not match, f"{path.relative_to(ROOT)}: {match.group(0).strip()}"
        tree = ast.parse(text)
        for node in tree.body:
            if isinstance(node, ast.Import):
                names = [alias.name.split(".")[0] for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    continue
                names = [(node.module or "").split(".")[0]]
            else:
                continue
            for name in names:
                assert name in allowed_top or name in stdlib_names, (
                    f"{path.relative_to(ROOT)} has top-level import {name!r}")


def test_fixture_summary_is_recorded_and_passes():
    summary_path = ROOT / "docs" / "reference" / "SWAPFORGE_FIXTURE_SUMMARY.json"
    assert summary_path.is_file()
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    assert summary["wave"] == "W2 swapforge-core"
    assert summary["passed"] is True
    captured = summary["captured_pack"]
    assert captured["provenance"] == "captured"
    assert captured["gate_passed"] is True
    assert captured["self_cosine"] >= 0.6
    assert captured["min_short_side_px"] >= 512
    assert len(captured["faces"]) == 5
    assert summary["runs"]["captured"]["backend"]["kind"] == "local-insightface"
    run_qa = summary["runs"]["captured"]["qa"]
    thresholds = run_qa["thresholds"]
    assert run_qa["passed"] is True, run_qa["reasons"]
    assert run_qa["identity"]["cosine"] >= thresholds["identity_min_cosine"]
    assert run_qa["seam"]["score"] <= thresholds["seam_max"]
    assert run_qa["colour"]["face_delta"] <= thresholds["colour_max"]
    assert run_qa["colour"]["boundary_delta"] <= thresholds["colour_boundary_max"]
    assert run_qa["occlusion"]["occluded"] is False
    if "generated" in summary["runs"]:
        assert summary["generated_pack"]["provenance"] == "generated"
        assert summary["runs"]["generated"]["qa"]["passed"] is True
