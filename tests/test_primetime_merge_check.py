"""The merged primetime pregame IBX's external dependency check (offline, no game or PC).

`tools/mmc_harness/primetime_merge_check.py` joins the *names* a merged IBX references with the
payload SHA-1 each of the three night mods declares in its header, and calls a shared name that
carries two different payloads a packaging conflict. The checks are the point of the batch:
a synthetic pair with different payloads must fail, and the same pair with identical payloads
must pass.

The IBX fixtures are the real decoded assets from `r5/primetime_pregame/` (copied byte-for-byte,
SHA-256 pinned in the tests); the branch indexes are synthetic so the suite never reads the Mod
Manager library.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from tools.mmc_harness import primetime_merge_check as pmc

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "dynamic_presentation"

MERGED = FIXTURES / "merged_primetime_candidate.bin"
SNF = FIXTURES / "snf.bin"
MNF = FIXTURES / "mnf.bin"
TNF = FIXTURES / "tnf.bin"

SHA256 = {
    MERGED.name: "161d7c03b1bed52b9409428452e0b235fea6d183d8420834f58bd94a71905e8d",
    SNF.name: "e939369b2ee6531ce3e0caf52d0368e2c79222a52475c7cb7e6c731a95fb5ab0",
    MNF.name: "d5ec7cc706af13c73ae189d2c1ab90a2f7ec3e4a04a0c6f3389315213f09ee91",
    TNF.name: "96e82df30908b00c62ec6ce0440fd86b478c1ac95e45f85af4af0c54597ef532",
}


def make_ibx(names: list[str]) -> bytes:
    """The measured IBX1 layout: magic, flags, a u8 string count, then u8-length strings."""
    out = bytearray(b"IBX1" + bytes([0x40, len(names)]))
    for name in names:
        raw = name.encode("latin-1")
        assert len(raw) < 256
        out += bytes([len(raw)]) + raw
    return bytes(out)


def index(entries: dict[str, dict[str, str]]) -> dict[tuple[str, str], tuple[str, ...]]:
    """Build one branch's key -> payload SHA-1 map: {type: {name: sha1}}."""
    return {(rtype, name.casefold()): (sha1,) for rtype, table in entries.items() for name, sha1 in table.items()}


# ---------------------------------------------------------------- the fixtures are the real assets

@pytest.mark.parametrize("path", [MERGED, SNF, MNF, TNF], ids=lambda p: p.name)
def test_fixture_is_the_retained_asset(path):
    assert sha256(path) == SHA256[path.name]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_string_table_reads_the_measured_layout():
    raw = SNF.read_bytes()
    names = pmc.read_names(raw)
    assert len(names) == 119
    assert names[:5] == ["ProcessGraph.ProcessGraph", "", "name", "", "PRG_Sizzle_Flow_p"]
    assert "PresentationTheme" in names
    # The network symbol is inline in the body, not a string-table entry (measured below).
    assert "L3_PreGame_MatchUp_SN" not in names
    assert "L3_PreGame_MatchUp_SN" in pmc.scan_tokens(raw)
    # A file that is not IBX1 is refused, not guessed at.
    with pytest.raises(ValueError, match="IBX1"):
        pmc.read_names(b"FROSTY\x00\x01" + raw[7:])


def test_merged_names_are_the_snf_table_plus_the_tnf_clip():
    snf = pmc.read_names(SNF.read_bytes())
    merged = pmc.read_names(MERGED.read_bytes())
    assert len(merged) == 121
    assert set(merged) - set(snf) == {"M27_SDEdit_Runout_Texans_01"}
    assert set(snf) - set(merged) == set()


def test_the_three_network_symbols_live_inline_in_the_merged_body():
    """The merged candidate keeps SNF's string table and writes the TN/MN symbols inline, so a
    string-table-only scan would miss two of the three branches (the reason the tool also scans
    the body)."""
    tokens = pmc.scan_tokens(MERGED.read_bytes())
    for symbol in ("L3_PreGame_MatchUp_TN", "L3_PreGame_MatchUp_SN", "L3_PreGame_MatchUp_MN"):
        assert symbol in tokens, symbol
    # And each source names only its own matchup symbol.
    for path, symbol in ((SNF, "L3_PreGame_MatchUp_SN"), (MNF, "L3_PreGame_MatchUp_MN"), (TNF, "L3_PreGame_MatchUp_TN")):
        tokens = pmc.scan_tokens(path.read_bytes())
        assert symbol in tokens
        assert sum(1 for s in ("L3_PreGame_MatchUp_TN", "L3_PreGame_MatchUp_SN", "L3_PreGame_MatchUp_MN") if s in tokens) == 1


# ---------------------------------------------------------------- the conflict rule

SHARED_KEY = ("ebx", "content/broadcastgraphics/textures/logos/gametype/logo_generic")


def test_a_shared_name_with_different_payloads_is_a_conflict():
    indexes = {
        "TNF": index({"ebx": {SHARED_KEY[1]: "aaa"}}),
        "SNF": index({"ebx": {SHARED_KEY[1]: "bbb"}}),
        "MNF": index({"ebx": {SHARED_KEY[1]: "ccc"}}),
    }
    report = pmc.check(make_ibx(["logo_generic"]), indexes)
    assert report["verdict"] == "CONFLICT"
    slots = {tuple(s["key"]): s for s in report["shared_slots"]}
    assert slots[SHARED_KEY]["verdict"] == "CONFLICT"
    assert report["summary"]["conflict_names"] == 1
    assert [c["key"] for c in report["summary"]["conflicts"]] == [list(SHARED_KEY)]


def test_a_shared_name_with_identical_payloads_passes():
    indexes = {
        "TNF": index({"ebx": {SHARED_KEY[1]: "same"}}),
        "SNF": index({"ebx": {SHARED_KEY[1]: "same"}}),
        "MNF": index({"ebx": {SHARED_KEY[1]: "same"}}),
    }
    report = pmc.check(make_ibx(["logo_generic"]), indexes)
    assert report["verdict"] == "PASS"
    assert report["summary"]["conflict_names"] == 0
    assert {s["verdict"] for s in report["shared_slots"]} == {"identical"}


def test_a_name_only_one_branch_provides_is_not_a_conflict():
    indexes = {
        "TNF": index({"ebx": {"content/broadcastgraphics/videobg/high/l3_pregame_matchup_tn_bg_high": "tn"}}),
        "SNF": index({"ebx": {"content/broadcastgraphics/videobg/high/l3_pregame_matchup_sn_bg_high": "sn"}}),
    }
    report = pmc.check(make_ibx(["L3_PreGame_MatchUp_TN"]), indexes)
    assert report["verdict"] == "PASS"
    assert report["shared_slots"] == []
    # The graph's own reference is still listed, with a single provider.
    names = {r["name"]: r for r in report["direct_references"]}
    assert names["L3_PreGame_MatchUp_TN"]["matches"][0]["verdict"] == "single-provider"


def test_the_graph_direct_reference_conflicts_too():
    indexes = {
        "TNF": index({"ebx": {"content/broadcastgraphics/videobg/high/l3_pregame_matchup_tn_bg_high": "one"}}),
        "SNF": index({"ebx": {"content/broadcastgraphics/videobg/high/l3_pregame_matchup_tn_bg_high": "two"}}),
    }
    report = pmc.check(make_ibx(["L3_PreGame_MatchUp_TN"]), indexes)
    assert report["verdict"] == "CONFLICT"
    assert report["summary"]["direct_conflicts"] == 1


def test_case_folding_matches_the_headers():
    """Asset names are case-insensitive in the headers (`l3_pregame_matchup_tn` vs the symbol's
    `L3_PreGame_MatchUp_TN`), and the join must not depend on the exporter's spelling."""
    indexes = {"TNF": index({"ebx": {"CONTENT/BroadcastGraphics/VideoBG/High/L3_PreGame_MatchUp_TN_BG_High": "x"}})}
    report = pmc.check(make_ibx(["l3_pregame_matchup_tn"]), indexes)
    assert len(report["direct_references"][0]["matches"]) == 1


def test_duplicate_records_within_one_branch_are_reported_not_collapsed():
    keeper = {"ebx": {SHARED_KEY[1]: "a"}}
    first = index(keeper)
    first[SHARED_KEY] = ("a", "b")
    indexes = {"TNF": first, "SNF": index(keeper)}
    report = pmc.check(make_ibx(["logo_generic"]), indexes)
    slot = report["shared_slots"][0]
    assert slot["payloads"]["TNF"] == ["a", "b"]
    assert slot["verdict"] == "CONFLICT"
