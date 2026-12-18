"""Tests for the ForgeCore IdentityPack contract and QA gate primitives (W1)."""

from __future__ import annotations

import json
import struct
import subprocess
import sys
import zlib
from pathlib import Path

import pytest

from forgecore import errors, identity, qa

ROOT = Path(__file__).resolve().parent.parent


def _png(width: int = 8, height: int = 8) -> bytes:
    """A small valid RGBA PNG built with stdlib only."""
    raw = b"".join(b"\x00" + b"\x00\x00\x00\xff" * width for _ in range(height))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + kind + data +
                struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff))

    return (b"\x89PNG\r\n\x1a\n" +
            chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(raw)) +
            chunk(b"IEND", b""))


GOOD_QA = {
    "version": 1,
    "face_boxes": {
        "front": {"x": 10, "y": 10, "w": 640, "h": 720},
        "three_quarter": {"x": 10, "y": 10, "w": 620, "h": 700},
        "left": {"x": 10, "y": 10, "w": 600, "h": 680},
    },
    "sharpness": {"front": 180.0, "three_quarter": 150.0, "left": 140.0},
    "occlusion": {"front": False, "three_quarter": False, "left": False},
    "self_cosine": 0.84,
    "passed": True,
}


def _make_pack(directory: Path, *, provenance: str = "generated",
               faces=("front", "three_quarter", "left"),
               expressions: bool = True, manifest_extra: dict | None = None,
               qa_data: dict | None = None, omit_files: tuple[str, ...] = ()) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    manifest = {
        "identity_id": "pack-01",
        "schema_version": 1,
        "provenance": provenance,
        "renderer": "faceforge",
        "model": "test-model",
        "seed": "slug-01",
        "created_at": "2026-12-18T00:00:00Z",
    }
    manifest.update(manifest_extra or {})
    (directory / "identity.json").write_text(json.dumps(manifest), encoding="utf-8")
    (directory / "faces").mkdir(exist_ok=True)
    for view in faces:
        (directory / "faces" / f"{view}.png").write_bytes(_png())
    if expressions:
        (directory / "expressions").mkdir(exist_ok=True)
        for name in identity.EXPRESSIONS:
            (directory / "expressions" / f"{name}.png").write_bytes(_png())
    for name, default in (
            ("skin.json", {"tone": "medium tan"}),
            ("hair.json", {"texture": "curly"}),
            ("head_manifest.json", {"schema_version": 1}),
            ("qa.json", GOOD_QA)):
        if name in omit_files:
            continue
        data = qa_data if name == "qa.json" and qa_data is not None else default
        (directory / name).write_text(json.dumps(data), encoding="utf-8")
    return directory


def test_good_generated_pack_validates():
    pack = _make_pack(_tmp_pack("good-generated"))
    assert identity.validate_pack(pack) == []
    assert identity.is_valid_pack(pack)
    manifest = identity.validate_or_raise(pack)
    assert manifest["identity_id"] == "pack-01"


def test_captured_five_photo_pack_passes_the_same_gate_without_expressions():
    captured_qa = json.loads(json.dumps(GOOD_QA))
    captured_qa["face_boxes"]["right"] = {"x": 10, "y": 10, "w": 610, "h": 690}
    captured_qa["sharpness"]["right"] = 145.0
    captured_qa["occlusion"]["right"] = False
    pack = _make_pack(_tmp_pack("good-captured"), provenance="captured",
                      faces=("front", "three_quarter", "right"),
                      expressions=False, qa_data=captured_qa)
    assert identity.validate_pack(pack) == []


def test_pack_with_manifest_path_also_validates():
    pack = _make_pack(_tmp_pack("manifest-path"))
    assert identity.validate_pack(pack / "identity.json") == []


def test_bad_pack_names_every_failure():
    pack = _make_pack(
        _tmp_pack("bad"),
        faces=(),
        expressions=False,
        omit_files=("skin.json", "hair.json"),
        manifest_extra={
            "schema_version": 2,
            "provenance": "bogus",
            "renderer": "",
            "model": None,
            "seed": "",
            "created_at": "not-a-date",
        },
        qa_data={
            "face_boxes": {"front": {"w": 400, "h": 500}},
            "sharpness": {"front": 10.0, "three_quarter": 10.0, "left": 10.0},
            "occlusion": {"front": True, "three_quarter": ["hand"], "left": False},
            "self_cosine": 0.42,
            "passed": False,
        },
    )
    reasons = identity.validate_pack(pack)
    joined = "\n".join(reasons)
    for expected in (
            "schema_version", "provenance", "renderer", "model", "seed",
            "created_at", "missing front.png", "3/4", "profile",
            "skin.json", "hair.json", "face box", "sharpness", "occluded",
            "self-cosine", "passed=false"):
        assert expected in joined or any(expected in r for r in reasons), (
            f"missing failure {expected!r} in {reasons!r}")
    assert len(reasons) >= 12
    with pytest.raises(errors.IdentityPackError) as excinfo:
        identity.validate_or_raise(pack)
    assert excinfo.value.reasons == reasons


def test_missing_qa_names_every_missing_qa_field():
    pack = _make_pack(_tmp_pack("qa-missing"), qa_data={})
    reasons = identity.validate_pack(pack)
    joined = "\n".join(reasons)
    for expected in ("face_boxes", "sharpness", "occlusion", "self_cosine",
                     "passed"):
        assert expected in joined


def test_non_png_face_is_named():
    pack = _make_pack(_tmp_pack("bad-png"))
    (pack / "faces" / "front.png").write_bytes(b"not a png")
    assert any("not a PNG" in r for r in identity.validate_pack(pack))


def test_qa_primitives():
    assert qa.cosine_similarity([1, 0], [1, 0]) == pytest.approx(1.0)
    assert qa.cosine_similarity([1, 0], [0, 1]) == pytest.approx(0.0)
    assert qa.cosine_similarity([0, 0], [1, 1]) == 0.0
    result = qa.self_consistency({"front": [1, 0], "left": [1, 0],
                                  "right": [1, 1]})
    assert result["reference"] == "front"
    assert result["min"] == pytest.approx(0.707107, abs=1e-5)
    assert qa.self_cosine({"front": [1, 0], "left": [0, 1]}) == 0.0
    assert qa.self_cosine_reasons(0.59) and not qa.self_cosine_reasons(0.6)
    assert qa.face_box_size({"x": 0, "y": 0, "w": 512, "h": 600}) == (512.0, 600.0)
    assert qa.face_box_size([0, 0, 511, 600]) == (511.0, 600.0)
    assert qa.face_box_reasons("front", {"w": 512, "h": 512}) == []
    assert qa.face_box_reasons("front", {"w": 511, "h": 600})
    assert qa.occlusion_clear(False) and qa.occlusion_clear([])
    assert not qa.occlusion_clear(True) and not qa.occlusion_clear(["hand"])
    # Flat image has zero Laplacian variance; a sharp step has a positive one.
    flat = [[128] * 8 for _ in range(8)]
    sharp = [[0 if (x + y) % 2 else 255 for x in range(8)] for y in range(8)]
    assert qa.laplacian_variance(flat) == 0.0
    assert qa.laplacian_variance(sharp) > qa.SHARPNESS_FLOOR
    assert qa.sharpness_reasons("front", 49.9)
    assert not qa.sharpness_reasons("front", 50.0)


def test_identity_cli_validates_good_and_names_bad_reasons():
    good = _make_pack(_tmp_pack("cli-good"))
    result = subprocess.run(
        [sys.executable, "-m", "forgecore.identity", str(good)],
        capture_output=True, text=True, cwd=ROOT)
    assert result.returncode == 0, result.stderr
    assert "VALID IdentityPack" in result.stdout

    bad = _make_pack(_tmp_pack("cli-bad"), faces=("front",),
                     qa_data={"face_boxes": {}, "sharpness": {},
                              "occlusion": {}, "self_cosine": 0.1,
                              "passed": False})
    result = subprocess.run(
        [sys.executable, "-m", "forgecore.identity", "validate", str(bad)],
        capture_output=True, text=True, cwd=ROOT)
    assert result.returncode == 1
    assert "INVALID IdentityPack" in result.stdout
    for text in ("3/4", "profile", "self-cosine", "passed=false"):
        assert text in result.stdout
    result_json = subprocess.run(
        [sys.executable, "-m", "forgecore.identity", str(bad), "--json"],
        capture_output=True, text=True, cwd=ROOT)
    assert result_json.returncode == 1
    payload = json.loads(result_json.stdout)
    assert payload["valid"] is False
    assert payload["identity_id"] == "pack-01"
    assert any("3/4" in reason for reason in payload["reasons"])


# Small helper so each test has its own tmp dir without pytest fixture boilerplate.
def _tmp_pack(name: str) -> Path:
    base = Path(__file__).with_name("_tmp_faceforge_packs")
    path = base / name
    if path.exists():
        for item in sorted(path.rglob("*"), reverse=True):
            if item.is_file() or item.is_symlink():
                item.unlink()
            elif item.is_dir():
                item.rmdir()
        path.rmdir()
    return path


@pytest.fixture(autouse=True, scope="module")
def _cleanup_packs():
    yield
    base = Path(__file__).with_name("_tmp_faceforge_packs")
    if base.exists():
        for item in sorted(base.rglob("*"), reverse=True):
            if item.is_file() or item.is_symlink():
                item.unlink()
            elif item.is_dir():
                item.rmdir()
        base.rmdir()
