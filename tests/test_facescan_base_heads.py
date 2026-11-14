"""Unit tests for the base-head library (CYBERFACE_TIER_T_PLAN.md §2.1-2.2, §4).

Everything here is synthetic and offline: a fake harness answers `find` from a list of asset names
and writes a tiny PNG for `export-texture`, and the landmark detector is a stub. No PC, no Madden
install, no network, no database.
"""
import json
import struct
import sys
import zlib
from pathlib import Path

import numpy as np
import pytest

from headshots.facescan import base_heads

ROW_KEYS = {
    "tone_source",
    "asset", "folder", "letter", "tone", "hair", "facial_hair",
    "color_png", "width", "height", "has_normal", "mesh_fbx",
}


def _png(path: Path, width: int = 16, height: int = 16, rgb=(180, 140, 120)) -> Path:
    """A real, uniform PNG written with zlib only — no imaging library in the tests."""
    raw = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )
    return path


class FakeHarness:
    """`find` from a list of assets, `export-texture` writes a PNG, everything recorded."""

    def __init__(self, assets, size=(16, 16), normals=(), colour=(90, 120, 160)):
        self.assets = list(assets)
        self.size = size
        self.normals = set(normals)
        self.colour = colour
        self.calls = []

    def __call__(self, cmd):
        self.calls.append(list(cmd))
        if cmd[0] == "find":
            matches = []
            for asset in self.assets:
                folder = f"content/characters/player/players/{asset[0].lower()}/{asset}"
                matches.append({"name": f"{folder}/{asset}_color", "kind": "res", "type": "Texture"})
                matches.append({"name": f"{folder}/{asset}_mesh", "kind": "res", "type": "MeshSet"})
                if asset in self.normals:
                    matches.append({"name": f"{folder}/{asset}_normal", "kind": "res", "type": "Texture"})
            return {"ok": True, "pattern": cmd[1], "count": len(matches), "truncated": False, "matches": matches}
        if cmd[0] == "export-texture":
            out = Path(cmd[2])
            _png(out, *self.size, rgb=self.colour)
            return {"ok": True, "out": str(out), "bytes": out.stat().st_size,
                    "texture": {"width": self.size[0], "height": self.size[1], "format": "RGBA8"}}
        raise AssertionError(f"unexpected harness command: {cmd}")

    def commands(self, name):
        return [call for call in self.calls if call[0] == name]


def test_parse_head_name_with_and_without_codes():
    assert base_heads.parse_head_name("gen_3_BM_G_005") == {"tone": 3, "hair": "BM", "facial_hair": "G"}
    # PLYR_GENERICHEAD drops the `gen_` prefix (teleport_appearance.py:33).
    assert base_heads.parse_head_name("7_B_G_005") == {"tone": 7, "hair": "B", "facial_hair": "G"}
    # A real player's scanned head carries no codes: null, never invented.
    assert base_heads.parse_head_name("FolesNick_11214") == {"tone": None, "hair": None, "facial_hair": None}
    assert base_heads.parse_head_name("") == {"tone": None, "hair": None, "facial_hair": None}


def test_build_library_writes_one_row_per_head(tmp_path):
    harness = FakeHarness(["gen_2_BM_G_005", "FolesNick_11214"], normals={"FolesNick_11214"})
    result = base_heads.build_library(tmp_path / "lib", harness=harness)

    assert result["count"] == 2
    assert result["exported"] == 2 and result["reused"] == 0
    index = json.loads((tmp_path / "lib" / "index.json").read_text())
    assert index["count"] == 2 and index["root"] == str((tmp_path / "lib").resolve())
    rows = {row["asset"]: row for row in index["heads"]}
    assert set(rows) == {"gen_2_BM_G_005", "FolesNick_11214"}
    for row in rows.values():
        assert set(row) == ROW_KEYS
        assert row["color_png"] == f"{row['asset']}/color.png"
        assert (tmp_path / "lib" / row["color_png"]).is_file()
        assert (row["width"], row["height"]) == (16, 16)
        assert row["mesh_fbx"] is None

    generic = rows["gen_2_BM_G_005"]
    assert generic["tone"] == 2 and generic["hair"] == "BM" and generic["facial_hair"] == "G"
    assert generic["folder"] == "content/characters/player/players/g/gen_2_BM_G_005"
    assert generic["letter"] == "g"
    assert generic["has_normal"] is False

    real = rows["FolesNick_11214"]
    assert real["tone"] is None and real["hair"] is None and real["facial_hair"] is None
    assert real["letter"] == "f"
    assert real["has_normal"] is True

    export = harness.commands("export-texture")[0]
    assert export[1].endswith("_color")


def test_build_library_is_idempotent_and_refresh_reexports(tmp_path):
    harness = FakeHarness(["gen_1_N_N_001", "gen_4_H_N_002"])
    out = tmp_path / "lib"

    first = base_heads.build_library(out, harness=harness)
    assert first["exported"] == 2
    exports_after_first = len(harness.commands("export-texture"))

    second = base_heads.build_library(out, harness=harness)
    assert second["reused"] == 2 and second["exported"] == 0
    assert len(harness.commands("export-texture")) == exports_after_first

    refreshed = base_heads.build_library(out, harness=harness, refresh=True)
    assert refreshed["exported"] == 2 and refreshed["reused"] == 0
    assert len(harness.commands("export-texture")) == exports_after_first + 2


def test_build_library_limit_and_deterministic_order(tmp_path):
    harness = FakeHarness(["gen_5_N_N_004", "gen_2_B_G_003", "gen_9_N_N_001"])
    result = base_heads.build_library(tmp_path / "lib", limit=2, harness=harness)
    assert result["count"] == 2
    assert [row["asset"] for row in result["heads"]] == ["gen_2_B_G_003", "gen_5_N_N_004"]
    assert result["truncated"] is False


def test_build_library_without_a_harness_raises_facescan_harness_missing(tmp_path, monkeypatch):
    # A missing wrapper module is the no-PC case: ImportError inside the call, not at import time.
    monkeypatch.setitem(sys.modules, "tools.mod_builder.harness", None)
    with pytest.raises(base_heads.FacescanHarnessMissing):
        base_heads.build_library(tmp_path / "lib")


def test_a_missing_harness_exe_is_facescan_harness_missing(tmp_path, monkeypatch):
    # The real wrapper, with its exe pointed at a path that does not exist: no PC needed.
    monkeypatch.setenv("MU_MMC_HARNESS", str(tmp_path / "MmcHarness.exe"))
    with pytest.raises(base_heads.FacescanHarnessMissing):
        base_heads.build_library(tmp_path / "lib")


def test_build_library_skips_folders_without_a_mesh(tmp_path):
    class HalfHarness(FakeHarness):
        def __call__(self, cmd):
            result = super().__call__(cmd)
            if cmd[0] == "find":
                result["matches"] = [m for m in result["matches"] if not m["name"].endswith("_mesh")]
            return result

    result = base_heads.build_library(tmp_path / "lib", harness=HalfHarness(["gen_1_N_N_001"]))
    assert result["count"] == 0
    assert result["exported"] == 0


def test_load_index_and_count_round_trip(tmp_path):
    harness = FakeHarness(["gen_3_H_N_007"])
    base_heads.build_library(tmp_path / "lib", harness=harness)

    index = base_heads.load_index(tmp_path / "lib")
    assert base_heads.count(index) == 1
    assert base_heads.color_path(index, index["heads"][0]).is_file()


def test_find_limit_covers_live_player_res_count():
    assert base_heads.FIND_LIMIT >= 30460


def test_collect_candidates_ignores_accessory_colors_and_prefers_exact_names():
    folder = "content/characters/player/players/a/abanikandaisrael_22742"
    matches = [
        {"name": f"{folder}/abanikandaisrael_22742_color", "type": "Texture"},
        {"name": f"{folder}/abanikandaisrael_22742_earrings_color", "type": "Texture"},
        {"name": f"{folder}/abanikandaisrael_22742_hair_color", "type": "Texture"},
        {"name": f"{folder}/abanikandaisrael_22742_eyelashes_color", "type": "Texture"},
        {"name": f"{folder}/abanikandaisrael_22742_alt_color", "type": "Texture"},
        {"name": f"{folder}/abanikandaisrael_22742_mesh", "type": "MeshSet"},
        {"name": f"{folder}/abanikandaisrael_22742_hair_mesh", "type": "MeshSet"},
        {"name": f"{folder}/abanikandaisrael_22742_hair_normal", "type": "Texture"},
        {"name": f"{folder}/abanikandaisrael_22742_normal", "type": "Texture"},
    ]
    candidates = base_heads._collect_candidates(matches)
    assert len(candidates) == 1
    assert candidates[0]["color_res"] == f"{folder}/abanikandaisrael_22742_color"
    assert candidates[0]["mesh_res"] == f"{folder}/abanikandaisrael_22742_mesh"
    assert candidates[0]["has_normal"] is True


def test_collect_candidates_drops_folder_with_only_accessory_colors():
    folder = "content/characters/player/players/p/playertest_1"
    matches = [
        {"name": f"{folder}/playertest_1_hair_color", "type": "Texture"},
        {"name": f"{folder}/playertest_1_earrings_color", "type": "Texture"},
        {"name": f"{folder}/playertest_1_mesh", "type": "MeshSet"},
    ]
    assert base_heads._collect_candidates(matches) == []


def test_build_library_detects_existing_mesh_fbx(tmp_path):
    lib = tmp_path / "lib"
    (lib / "gen_2_BM_G_005").mkdir(parents=True)
    (lib / "gen_2_BM_G_005" / "mesh.fbx").write_bytes(b"fbx")
    harness = FakeHarness(["gen_2_BM_G_005", "gen_3_N_N_001"])

    result = base_heads.build_library(lib, harness=harness)
    rows = {row["asset"]: row for row in result["heads"]}
    assert rows["gen_2_BM_G_005"]["mesh_fbx"] == "gen_2_BM_G_005/mesh.fbx"
    assert rows["gen_3_N_N_001"]["mesh_fbx"] is None


# --- landmarks --------------------------------------------------------------------------------------

def _points(n=68, offset=0.0, scale=1.0):
    base = np.array([[2.0 + i * 0.1, 4.0 + i * 0.05] for i in range(n)], dtype=float)
    return (base + offset) * scale


def test_canonical_landmarks_shared_layout(tmp_path):
    out = tmp_path / "lib"
    assets = ["gen_1_N_N_001", "gen_2_N_N_002", "gen_5_N_N_003"]
    for asset in assets:
        _png(out / asset / "color.png", 16, 16)

    def detector(path):
        return _points()  # the same layout on every texture

    result = base_heads.canonical_landmarks(out, assets, detector=detector)

    assert result["layout"] == "shared"
    assert result["count"] == 68
    assert len(result["points"]) == 68
    assert result["unresolved"] == []
    # Detector pixels are in the 16-px texture's space; the set is reported at 2048 px.
    assert result["points"][0][0] == pytest.approx(2.0 * 128, abs=0.01)
    for asset in assets:
        payload = json.loads((out / asset / "landmarks.json").read_text())
        assert payload["layout"] == "shared"
        assert payload["points"] == result["points"]
        assert payload["size"] == [2048, 2048]
        assert payload["count"] == 68


def test_canonical_landmarks_per_head_when_layouts_disagree(tmp_path):
    out = tmp_path / "lib"
    assets = ["gen_1_N_N_001", "gen_2_N_N_002", "gen_5_N_N_003"]
    for asset in assets:
        _png(out / asset / "color.png", 16, 16)

    def detector(path):
        offset = 0.0 if path.parent.name != "gen_5_N_N_003" else 3.0
        return _points(offset=offset)

    result = base_heads.canonical_landmarks(out, assets, detector=detector)

    assert result["layout"] == "per-head"
    assert result["points"] is None
    assert result["max_spread_px"] > result["tolerance_px"]
    written = [json.loads((out / asset / "landmarks.json").read_text())["points"] for asset in assets]
    assert written[0] == written[1]
    assert written[2] != written[0]


def test_canonical_landmarks_without_a_detector_is_explicit(tmp_path):
    out = tmp_path / "lib"
    _png(out / "gen_1_N_N_001" / "color.png")
    with pytest.raises(base_heads.FacescanLandmarkError):
        base_heads.canonical_landmarks(out, ["gen_1_N_N_001"])


def test_canonical_landmarks_reports_unresolved_asset(tmp_path):
    out = tmp_path / "lib"
    _png(out / "gen_1_N_N_001" / "color.png")

    def detector(path):
        return None

    result = base_heads.canonical_landmarks(out, ["gen_1_N_N_001"], detector=detector)
    assert result["layout"] == "unresolved"
    assert result["unresolved"] == ["gen_1_N_N_001"]
    assert not (out / "gen_1_N_N_001" / "landmarks.json").exists()
