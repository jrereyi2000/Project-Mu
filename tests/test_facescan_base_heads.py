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
    "color_png", "width", "height", "has_normal", "foreign_resources", "mesh_fbx",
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
    # PLYR_GENERICHEAD drops the `gen_` prefix (the retired teleport appearance step; see headshots/facescan/base_heads.py).
    assert base_heads.parse_head_name("7_B_G_005") == {"tone": 7, "hair": "B", "facial_hair": "G"}
    # A real player's scanned head carries no codes: null, never invented.
    assert base_heads.parse_head_name("FolesNick_11214") == {"tone": None, "hair": None, "facial_hair": None}
    assert base_heads.parse_head_name("") == {"tone": None, "hair": None, "facial_hair": None}


def test_build_library_writes_one_row_per_head(tmp_path):
    harness = FakeHarness(["gen_2_BM_G_005", "FolesNick_11214"], normals={"FolesNick_11214"})
    result = base_heads.build_library(tmp_path / "lib", harness=harness, roster_path=tmp_path / "none.json")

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
    no_roster = tmp_path / "none.json"

    first = base_heads.build_library(out, harness=harness, roster_path=no_roster)
    assert first["exported"] == 2
    exports_after_first = len(harness.commands("export-texture"))

    second = base_heads.build_library(out, harness=harness, roster_path=no_roster)
    assert second["reused"] == 2 and second["exported"] == 0
    assert len(harness.commands("export-texture")) == exports_after_first

    refreshed = base_heads.build_library(out, harness=harness, refresh=True, roster_path=no_roster)
    assert refreshed["exported"] == 2 and refreshed["reused"] == 0
    assert len(harness.commands("export-texture")) == exports_after_first + 2


def test_build_library_limit_and_deterministic_order(tmp_path):
    harness = FakeHarness(["gen_5_N_N_004", "gen_2_B_G_003", "gen_9_N_N_001"])
    result = base_heads.build_library(tmp_path / "lib", limit=2, harness=harness, roster_path=tmp_path / "none.json")
    assert result["count"] == 2
    assert [row["asset"] for row in result["heads"]] == ["gen_2_B_G_003", "gen_5_N_N_004"]
    assert result["truncated"] is False


def test_build_library_without_a_harness_raises_facescan_harness_missing(tmp_path, monkeypatch):
    # A missing wrapper module is the no-PC case: ImportError inside the call, not at import time.
    monkeypatch.setitem(sys.modules, "tools.mod_builder.harness", None)
    with pytest.raises(base_heads.FacescanHarnessMissing):
        base_heads.build_library(tmp_path / "lib", roster_path=tmp_path / "none.json")


def test_a_missing_harness_exe_is_facescan_harness_missing(tmp_path, monkeypatch):
    # The real wrapper, with its exe pointed at a path that does not exist: no PC needed.
    monkeypatch.setenv("MU_MMC_HARNESS", str(tmp_path / "MmcHarness.exe"))
    with pytest.raises(base_heads.FacescanHarnessMissing):
        base_heads.build_library(tmp_path / "lib", roster_path=tmp_path / "none.json")


def test_build_library_skips_folders_without_a_mesh(tmp_path):
    class HalfHarness(FakeHarness):
        def __call__(self, cmd):
            result = super().__call__(cmd)
            if cmd[0] == "find":
                result["matches"] = [m for m in result["matches"] if not m["name"].endswith("_mesh")]
            return result

    result = base_heads.build_library(
        tmp_path / "lib", harness=HalfHarness(["gen_1_N_N_001"]), roster_path=tmp_path / "none.json",
    )
    assert result["count"] == 0
    assert result["exported"] == 0


def test_load_index_and_count_round_trip(tmp_path):
    harness = FakeHarness(["gen_3_H_N_007"])
    base_heads.build_library(tmp_path / "lib", harness=harness, roster_path=tmp_path / "none.json")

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

    result = base_heads.build_library(lib, harness=harness, roster_path=tmp_path / "none.json")
    rows = {row["asset"]: row for row in result["heads"]}
    assert rows["gen_2_BM_G_005"]["mesh_fbx"] == "gen_2_BM_G_005/mesh.fbx"
    assert rows["gen_3_N_N_001"]["mesh_fbx"] is None


# --- roster tones (F1) ------------------------------------------------------------------------------

def _write_snapshot(path: Path, entries: list[tuple[str, str]]) -> Path:
    payload = {
        "players": [
            {"appearance": {"asset_name": asset, "generic_head": gen}}
            for asset, gen in entries
        ]
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_apply_roster_tones_build_library_and_match_cohort_with_tiny_snapshot(tmp_path):
    from tools import facescan_build as build_cli

    snapshot = _write_snapshot(tmp_path / "snapshot.json", [
        ("FolesNick_11214", "gen_4_M_G_005"),
        ("gen_2_BM_G_005", "gen_7_B_B_001"),
    ])

    # 1. apply_roster_tones directly (dict and list, without mutating input rows)
    raw_rows = [
        {"asset": "FolesNick_11214", "tone": None, "hair": None, "facial_hair": None, "tone_source": None},
        {"asset": "gen_2_BM_G_005", "tone": 2, "hair": "BM", "facial_hair": "G", "tone_source": "asset_name"},
        {"asset": "AbsentGuy_99999", "tone": None, "hair": None, "facial_hair": None, "tone_source": None},
    ]
    warnings: list[str] = []
    updated, n_filled = base_heads.apply_roster_tones({"heads": raw_rows}, snapshot, warnings=warnings)
    assert n_filled == 1
    assert warnings == []
    assert raw_rows[0]["tone"] is None, "caller rows must not be mutated"

    by_asset = {row["asset"]: row for row in updated["heads"]}
    assert by_asset["FolesNick_11214"]["tone"] == 4
    assert by_asset["FolesNick_11214"]["tone_source"] == "roster"
    assert by_asset["FolesNick_11214"]["hair"] == "M"
    assert by_asset["FolesNick_11214"]["facial_hair"] == "G"
    assert by_asset["gen_2_BM_G_005"]["tone"] == 2
    assert by_asset["gen_2_BM_G_005"]["tone_source"] == "asset_name"
    assert by_asset["AbsentGuy_99999"]["tone"] is None
    assert by_asset["AbsentGuy_99999"]["tone_source"] is None

    updated_from_list, n_from_list = base_heads.apply_roster_tones(raw_rows, snapshot)
    assert n_from_list == 1
    assert updated_from_list["heads"][0]["tone"] == 4

    # 2. build_library(..., roster_path=...)
    lib_dir = tmp_path / "lib"
    harness = FakeHarness(["FolesNick_11214", "gen_2_BM_G_005", "AbsentGuy_99999"])
    built = base_heads.build_library(lib_dir, harness=harness, roster_path=snapshot)
    assert built["roster_tones"] == 1
    assert built["warnings"] == []
    built_rows = {row["asset"]: row for row in json.loads((lib_dir / "index.json").read_text())["heads"]}
    assert built_rows["FolesNick_11214"]["tone"] == 4
    assert built_rows["FolesNick_11214"]["tone_source"] == "roster"
    assert built_rows["FolesNick_11214"]["hair"] == "M"
    assert built_rows["FolesNick_11214"]["facial_hair"] == "G"
    assert built_rows["gen_2_BM_G_005"]["tone_source"] == "asset_name"
    assert built_rows["AbsentGuy_99999"]["tone"] is None
    assert built_rows["AbsentGuy_99999"]["tone_source"] is None

    # 3b. Re-applying apply_roster_tones when rows already carry tone_source=="roster"
    # must stay quiet despite remaining unmapped null-tone heads (M-1704 N1).
    reapplied_warnings: list[str] = []
    reapplied, n_reapplied = base_heads.apply_roster_tones(
        updated, snapshot, warnings=reapplied_warnings,
    )
    assert n_reapplied == 0
    assert reapplied_warnings == []
    assert [r["tone"] for r in reapplied["heads"]] == [4, 2, None]

    # 3. match_cohort(..., roster_path=...) on an un-annotated index (null tones)
    no_tone_lib = tmp_path / "no_tone_lib"
    base_heads.build_library(no_tone_lib, harness=FakeHarness(["FolesNick_11214", "AbsentGuy_99999"]),
                             roster_path=tmp_path / "none.json")
    hs = _png(tmp_path / "hs.png", 64, 64, rgb=(160, 120, 90))
    cohort = tmp_path / "cohort.json"
    cohort.write_text(json.dumps({
        "save": "CAREER-TUNE-TEST",
        "players": [{"player_id": 101, "name": "Test Player", "headshot": str(hs), "tone": 4}],
    }), encoding="utf-8")
    summary = build_cli.match_cohort(
        cohort, library=no_tone_lib, out=tmp_path / "matched.json", no_embed=True, roster_path=snapshot,
    )
    assert summary["roster_tones"] == 1
    assert summary["warnings"] == []
    assert summary["players"][0]["base_asset"] == "FolesNick_11214"


def test_roster_warnings_on_missing_invalid_or_non_matching_roster(tmp_path, capsys):
    from tools import facescan_build as build_cli

    # Missing roster in build_library
    missing = tmp_path / "missing_snapshot.json"
    lib_dir = tmp_path / "lib"
    harness = FakeHarness(["FolesNick_11214"], size=(64, 64), colour=(220, 190, 170))
    built = base_heads.build_library(lib_dir, harness=harness, roster_path=missing)
    err = capsys.readouterr().err
    assert built["roster_tones"] == 0
    assert len(built["warnings"]) == 1 and "WARNING:" in built["warnings"][0]
    assert "WARNING:" in err

    # Missing roster in match_cohort
    hs = _png(tmp_path / "hs.png", 64, 64, rgb=(220, 190, 170))
    cohort = tmp_path / "cohort.json"
    cohort.write_text(json.dumps({
        "save": "CAREER-TUNE-TEST",
        # No tone on the player: with no roster snapshot the only head stays `tone: null`, and
        # D33 Q1(a) forbids inventing one, so a toned player would have no candidate at all.
        "players": [{"player_id": 101, "name": "Test Player", "headshot": str(hs)}],
    }), encoding="utf-8")
    summary = build_cli.match_cohort(
        cohort, library=lib_dir, out=tmp_path / "matched.json", no_embed=True, roster_path=missing,
    )
    err_match = capsys.readouterr().err
    assert summary["roster_tones"] == 0
    assert any("WARNING:" in w for w in summary["warnings"])
    assert "WARNING:" in err_match

    # Non-matching (valid JSON with other players, 0 matched null-tone rows)
    other_snap = _write_snapshot(tmp_path / "other_snapshot.json", [("SomeoneElse_1", "gen_3_B_N_001")])
    built_nonmatch = base_heads.build_library(
        tmp_path / "lib2", harness=harness, roster_path=other_snap,
    )
    err_nonmatch = capsys.readouterr().err
    assert built_nonmatch["roster_tones"] == 0
    assert len(built_nonmatch["warnings"]) == 1 and "WARNING:" in built_nonmatch["warnings"][0]
    assert "WARNING:" in err_nonmatch

    summary_nonmatch = build_cli.match_cohort(
        cohort, library=tmp_path / "lib2", out=tmp_path / "matched2.json", no_embed=True, roster_path=other_snap,
    )
    err_match_nonmatch = capsys.readouterr().err
    assert summary_nonmatch["roster_tones"] == 0
    assert any("WARNING:" in w for w in summary_nonmatch["warnings"])
    assert "WARNING:" in err_match_nonmatch

    # Empty roster (0 valid mappings) and malformed shape
    empty_snap = tmp_path / "empty.json"
    empty_snap.write_text(json.dumps({"players": []}), encoding="utf-8")
    w_empty: list[str] = []
    base_heads.apply_roster_tones({"heads": [{"asset": "FolesNick_11214", "tone": None}]}, empty_snap, warnings=w_empty)
    assert len(w_empty) == 1 and "WARNING:" in w_empty[0]
    assert "WARNING:" in capsys.readouterr().err

    bad_shape = tmp_path / "bad_shape.json"
    bad_shape.write_text(json.dumps({"players": {}}), encoding="utf-8")
    w_bad: list[str] = []
    base_heads.apply_roster_tones({"heads": [{"asset": "FolesNick_11214", "tone": None}]}, bad_shape, warnings=w_bad)
    assert len(w_bad) == 1 and "WARNING:" in w_bad[0]
    assert "WARNING:" in capsys.readouterr().err


def test_real_library_apply_roster_tones_matches_all_named_heads():
    root = Path(__file__).resolve().parents[1]
    index_path = root / "data" / "facescan" / "base_heads" / "index.json"
    roster_path = root / "data" / "tuning" / "seasons" / "p2e" / "snapshot.json"
    if not (index_path.is_file() and roster_path.is_file()):
        pytest.skip("real base_heads library or p2e snapshot not present")

    index = base_heads.load_index(index_path)
    roster_tones = base_heads._load_roster_head_tones(roster_path)
    warnings: list[str] = []
    updated, n_filled = base_heads.apply_roster_tones(index, roster_path, warnings=warnings)

    heads = updated["heads"]
    # Invariants, not counts: the library grows (25 heads to 117 on 2026-11-24, M-2557).
    assert len(heads) == index["count"] and len(heads) >= 25
    assert n_filled >= 0
    assert warnings == []
    owned = sum(1 for row in heads if row["asset"].lower() in roster_tones)
    assert sum(1 for row in heads if row.get("tone_source") == "roster") == owned
    assert owned >= 23
    for row in heads:
        asset_l = row["asset"].lower()
        if asset_l in roster_tones:
            assert row["tone"] == roster_tones[asset_l]["tone"]
            assert row["tone_source"] == "roster"
        else:
            assert row["tone"] is None
            assert row.get("tone_source") is None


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


# --- the head-folder naming rule (M-1838: the accessory whose own name carries another number) ----

# Real names from the live run (data/facescan/cohorts/buf_12/live_run_report.md §3): the head the
# build refused, and the accessory resource that made it refuse.
LIVE_HEAD = "abanikandaIsrael_22741"
LIVE_FOLDER = "content/characters/player/players/a/abanikandaisrael_22741"
LIVE_RESOURCES = [
    "abanikandaIsrael_22741_color",
    "abanikandaIsrael_22741_mesh",
    "abanikandaIsrael_22741_normal",
    "abanikandaIsrael_22741_strand_hair",
    "abanikandaIsrael_22742_earrings_normal",
]


def test_the_accessory_with_its_own_number_belongs_to_the_head_folder():
    assert base_heads.is_head_own_resource("abanikandaIsrael_22742_earrings_normal", LIVE_HEAD)
    prefix, suffix = base_heads.head_leaf_parts("abanikandaIsrael_22742_earrings_normal", LIVE_HEAD)
    assert prefix == "abanikandaIsrael_22742"
    assert suffix == "_earrings_normal"
    for leaf in LIVE_RESOURCES:
        assert base_heads.is_head_own_resource(leaf, LIVE_HEAD), leaf
    # The suffix is taken against the SOURCE head, so the duplicate's accessory is named for the
    # duplicate: `Suffix` returns `_earrings_normal` and the harness writes `newBase + suffix`.
    prefix, suffix = base_heads.head_leaf_parts("abanikandaIsrael_22742_earrings_normal", LIVE_HEAD)
    assert "corbettaustin_13177" + suffix == "corbettaustin_13177_earrings_normal"


def test_a_resource_named_for_another_head_is_foreign():
    for leaf in ("folesnick_11214_color", "playerhead_brt", "abanikanda_22741_color", ""):
        assert not base_heads.is_head_own_resource(leaf, LIVE_HEAD), leaf
    assert base_heads.head_leaf_parts("abanikandaIsrael_22741x_color", LIVE_HEAD) is None


def test_collect_candidates_records_foreign_resources():
    matches = [
        {"name": f"{LIVE_FOLDER}/{leaf}", "type": "Texture" if leaf.endswith(("color", "normal")) else "MeshSet"}
        for leaf in LIVE_RESOURCES
    ]
    heads = base_heads._collect_candidates(matches)
    # The harness reports folders lowercased while a resource keeps its own casing.
    assert [head["asset"].lower() for head in heads] == [LIVE_HEAD.lower()]
    assert heads[0]["foreign_resources"] == []

    # A folder that also carries a res named for another head cannot be duplicated by the harness.
    stranger = f"{LIVE_FOLDER}/someoneelse_99999_color"
    heads = base_heads._collect_candidates(matches + [{"name": stranger, "type": "Texture"}])
    assert heads[0]["foreign_resources"] == ["someoneelse_99999_color"]


def test_build_library_records_a_foreign_resource_on_the_row(tmp_path):
    harness = FakeHarness(["abanikandaIsrael_22741"], size=(16, 16))
    built = base_heads.build_library(tmp_path / "lib", harness=harness, roster_path=tmp_path / "none.json")
    assert built["heads"][0]["foreign_resources"] == []


def test_unowned_tone_assets_lists_only_the_heads_no_roster_player_owns():
    index = {"heads": [
        {"asset": "BassTyler_21170", "tone": 1, "tone_source": "roster"},
        {"asset": "AbramJohnathan_20459", "tone": None},
        {"asset": "gen_3_B_N_001", "tone": 3, "tone_source": "asset_name"},
    ]}
    assert base_heads.unowned_tone_assets(index) == ["AbramJohnathan_20459"]


def test_real_library_unowned_heads_stay_null_and_are_named():
    root = Path(__file__).resolve().parents[1]
    index_path = root / "data" / "facescan" / "base_heads" / "index.json"
    roster_path = root / "data" / "tuning" / "seasons" / "p2e" / "snapshot.json"
    if not (index_path.is_file() and roster_path.is_file()):
        pytest.skip("real base_heads library or p2e snapshot not present")

    annotated, _ = base_heads.apply_roster_tones(base_heads.load_index(index_path), roster_path)

    unowned = base_heads.unowned_tone_assets(annotated)
    assert len(unowned) == 2, unowned     # Abram and Beathard are owned by no p2e roster player
    assert all(row["tone"] is None for row in annotated["heads"] if row["asset"] in unowned)


# --- spread sampling, mesh export, keep-existing (M-2466) -------------------------------------------

class MeshHarness(FakeHarness):
    def __call__(self, cmd):
        if cmd[0] == "export-mesh":
            self.calls.append(list(cmd))
            Path(cmd[2]).write_bytes(b"fbx")
            return {"ok": True, "out": str(cmd[2])}
        return super().__call__(cmd)


def test_spread_takes_roster_owned_heads_across_tones_and_letters(tmp_path):
    assets = ["AaronA_1", "AbelB_2", "AceC_3", "BakerD_4", "CruzE_5", "DoeF_6", "gen_2_B_N_001", "NoOwner_7"]
    snapshot = _write_snapshot(tmp_path / "snap.json", [
        ("AaronA_1", "gen_2_B_N_01"), ("AbelB_2", "gen_2_B_N_01"), ("AceC_3", "gen_2_B_N_01"),
        ("BakerD_4", "gen_2_B_N_01"), ("CruzE_5", "gen_6_B_N_01"), ("DoeF_6", "gen_6_B_N_01"),
    ])
    harness = MeshHarness(assets)
    result = base_heads.build_library(tmp_path / "lib", harness=harness, roster_path=snapshot,
                                      spread=True, per_tone=2)
    chosen = [row["asset"] for row in result["heads"]]
    # Tone 2: one A then the B (letters round-robin before a second A); tone 6: both. Never the
    # generic (not duplicable) or the head no roster player owns (no tone).
    assert sorted(chosen) == ["AaronA_1", "BakerD_4", "CruzE_5", "DoeF_6"]
    assert all(row["tone"] in (2, 6) and row["tone_source"] == "roster" for row in result["heads"])


def test_spread_skips_a_head_with_foreign_resources():
    candidates = [
        {"asset": "AaronA_1", "letter": "a", "foreign_resources": ["OtherX_9_hair"]},
        {"asset": "AbelB_2", "letter": "a", "foreign_resources": []},
    ]
    codes = {"aarona_1": {"tone": 3}, "abelb_2": {"tone": 3}}
    assert [c["asset"] for c in base_heads.spread_candidates(candidates, codes)] == ["AbelB_2"]


def test_meshes_exports_each_missing_mesh_once(tmp_path):
    harness = MeshHarness(["AaronA_1", "BakerD_4"])
    out = tmp_path / "lib"
    (out / "BakerD_4").mkdir(parents=True)
    (out / "BakerD_4" / "mesh.fbx").write_bytes(b"old")
    result = base_heads.build_library(out, harness=harness, roster_path=tmp_path / "none.json", meshes=True)
    assert [call[1] for call in harness.commands("export-mesh")] == [
        "content/characters/player/players/a/AaronA_1/AaronA_1_mesh"]
    assert result["meshes_exported"] == 1 and result["mesh_errors"] == []
    assert all(row["mesh_fbx"] for row in result["heads"])


def test_a_failed_mesh_export_is_a_row_not_a_failed_library(tmp_path):
    class Broken(MeshHarness):
        def __call__(self, cmd):
            if cmd[0] == "export-mesh":
                return {"ok": False, "error": "no ebx asset"}
            return super().__call__(cmd)

    result = base_heads.build_library(tmp_path / "lib", harness=Broken(["AaronA_1"]),
                                      roster_path=tmp_path / "none.json", meshes=True)
    assert result["count"] == 1 and result["mesh_errors"][0]["asset"] == "AaronA_1"


def test_a_sampled_rebuild_keeps_the_heads_already_exported(tmp_path):
    out = tmp_path / "lib"
    base_heads.build_library(out, harness=FakeHarness(["OldHead_1"]), roster_path=tmp_path / "none.json")
    result = base_heads.build_library(out, harness=FakeHarness(["NewHead_2"]), roster_path=tmp_path / "none.json")
    assert sorted(row["asset"] for row in result["heads"]) == ["NewHead_2", "OldHead_1"]
    dropped = base_heads.build_library(out, harness=FakeHarness(["NewHead_2"]), roster_path=tmp_path / "none.json",
                                       keep_existing=False)
    assert [row["asset"] for row in dropped["heads"]] == ["NewHead_2"]
