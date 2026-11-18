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
ROOT = Path(__file__).resolve().parents[1]
VERIFY = ROOT / "verify_output"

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

L3_SYMBOLS = ("L3_PreGame_MatchUp_TN", "L3_PreGame_MatchUp_SN", "L3_PreGame_MatchUp_MN")


def packed_uint(value: int) -> bytes:
    """One IBX1 packed big-endian uint, as the real assets write counts and string lengths."""
    if value < 0x40:
        return bytes([value])
    if value < 0x4000:
        return bytes([0x40 | (value >> 8), value & 0xFF])
    assert value < 0x400000
    return bytes([0x80 | (value >> 16), (value >> 8) & 0xFF, value & 0xFF])


def make_ibx(names: list[str]) -> bytes:
    """The measured IBX1 layout: magic, a packed-uint count, then NUL-terminated entries."""
    out = bytearray(b"IBX1" + packed_uint(len(names)))
    for name in names:
        raw = name.encode("latin-1")
        out += packed_uint(len(raw)) + raw + b"\x00"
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
    """Packed count 119 (`0x40 0x77`), entries NUL-terminated, table ends at byte 2297."""
    raw = SNF.read_bytes()
    assert raw[4:6] == b"\x40\x77"
    names, end = pmc.read_string_table(raw)
    assert len(names) == 119
    assert end == 2297
    assert names[:5] == ["ProcessGraph.ProcessGraph", "name", "PRG_Sizzle_Flow_p", "DisplayCategory", "pregame"]
    assert names.count("") == 1  # the one genuinely empty entry, not 59 interleaved ones
    assert "PresentationTheme" in names
    # The network symbol is a string-table entry, and it is not truncated away.
    assert names[116] == "L3_PreGame_MatchUp_SN"
    assert names[118] == "ID_Team_SN"
    assert names[60] == "M27_SDEdit_Runout_Texans_01"
    # A file that is not IBX1 is refused, not guessed at.
    with pytest.raises(ValueError, match="IBX1"):
        pmc.read_names(b"FROSTY\x00\x01" + raw[5:])


def test_merged_names_are_the_snf_table_plus_the_two_network_symbols():
    """121 entries: SNF's 119 followed by the TN and MN matchup symbols."""
    snf = pmc.read_names(SNF.read_bytes())
    merged, end = pmc.read_string_table(MERGED.read_bytes())
    assert len(merged) == 121
    assert end == 2343
    assert merged.count("") == 1
    assert merged[:119] == snf
    assert merged[119:] == ["L3_PreGame_MatchUp_TN", "L3_PreGame_MatchUp_MN"]


def test_the_three_network_symbols_are_string_table_entries():
    """All three networks' symbols are in the tables — SN in SNF's, MN in MNF's, TN in TNF's, and
    all three in the merged candidate. Nothing is inline, so a table-only scan is the whole set."""
    per_file = ((SNF, "L3_PreGame_MatchUp_SN"), (MNF, "L3_PreGame_MatchUp_MN"), (TNF, "L3_PreGame_MatchUp_TN"))
    for path, symbol in per_file:
        names, _end = pmc.read_string_table(path.read_bytes())
        assert symbol in names, path.name
        assert sum(1 for s in L3_SYMBOLS if s in names) == 1, path.name
    merged = pmc.read_names(MERGED.read_bytes())
    assert all(symbol in merged for symbol in L3_SYMBOLS)


def test_no_asset_token_lives_past_the_string_table():
    """The body after the table carries no printable asset token, so the name set is the table."""
    for path in (MERGED, SNF, MNF, TNF):
        raw = path.read_bytes()
        names, end = pmc.read_string_table(raw)
        assert pmc.scan_tokens(raw, end) == [], path.name
        assert set(pmc.scan_tokens(raw, end)) <= set(names)


# ---------------------------------------------------------------- the packed-uint encoding

def test_packed_uint_covers_all_three_widths():
    assert pmc._read_packed_uint(b"\x00", 0) == (0, 1)
    assert pmc._read_packed_uint(b"\x2d\x00", 0) == (45, 1)  # context_param_mapping.bin's count
    assert pmc._read_packed_uint(b"\x40\x77", 0) == (119, 2)  # snf.bin's count
    assert pmc._read_packed_uint(b"\x40\x79", 0) == (121, 2)  # merged's count
    assert pmc._read_packed_uint(b"\x40\x65", 0) == (101, 2)  # a 101-byte string length
    assert pmc._read_packed_uint(b"\x80\x01\x39", 0) == (313, 3)  # f51935bc….bin's count
    assert pmc._read_packed_uint(b"zz\x40\x77", 2) == (119, 4)
    with pytest.raises(ValueError, match="packed uint"):
        pmc._read_packed_uint(b"\x40", 0)
    with pytest.raises(ValueError, match="packed uint"):
        pmc._read_packed_uint(b"\xc0\x01\x02\x03", 0)


@pytest.mark.parametrize("count", [0, 1, 5, 63, 64, 70, 119, 121])
def test_a_synthetic_table_round_trips_any_count(count):
    names = [f"Presentation/Name_{i:03d}" for i in range(count)]
    assert pmc.read_string_table(make_ibx(names)) == (names, len(make_ibx(names)))


def test_a_string_longer_than_63_bytes_uses_a_two_byte_length():
    long_name = "Content/" + "x" * 94  # 102 bytes
    raw = make_ibx(["short", long_name])
    assert packed_uint(102) == b"\x40\x66"
    assert b"\x40\x66" + long_name.encode("latin-1") in raw
    names, end = pmc.read_string_table(raw)
    assert names == ["short", long_name]
    assert end == len(raw)


def test_a_table_entry_without_its_nul_terminator_is_refused():
    raw = b"IBX1" + packed_uint(1) + packed_uint(5) + b"abcde"  # no \x00, and short
    with pytest.raises(ValueError, match="truncated|NUL"):
        pmc.read_string_table(raw)
    unterminated = b"IBX1" + packed_uint(2) + packed_uint(1) + b"a" + b"\x00" + packed_uint(1) + b"b" + b"X"
    with pytest.raises(ValueError, match="NUL-terminated"):
        pmc.read_string_table(unterminated)


def test_a_truncated_ibx1_header_is_refused():
    with pytest.raises(ValueError, match="truncated"):
        pmc.read_string_table(b"IBX1")


@pytest.mark.skipif(not VERIFY.is_dir(), reason="verify_output/ is a git-ignored capture tree")
def test_every_retained_ibx1_asset_parses_non_empty():
    """All 74 real IBX1 assets under verify_output/ — 32 of which the old u8-count reader returned
    `[]` for — parse to at least one name and a table inside the file."""
    ibx = sorted(p for p in VERIFY.rglob("*.bin") if p.read_bytes()[:4] == b"IBX1")
    assert len(ibx) == 74
    empty, bad = [], []
    for path in ibx:
        try:
            names, end = pmc.read_string_table(path.read_bytes())
        except ValueError as exc:  # pragma: no cover - the assertion below names the file
            bad.append((path, str(exc)))
            continue
        if not names or end > path.stat().st_size:
            empty.append(path)
    assert not bad, bad
    assert not empty, empty


@pytest.mark.skipif(not VERIFY.is_dir(), reason="verify_output/ is a git-ignored capture tree")
def test_two_retained_assets_pin_the_packed_count_and_length():
    """A table below 64 (`context_param_mapping.bin`, 45) and one with a 101-byte entry
    (`prg_custom_intros_s.vanilla.bin`, 65 names)."""
    base = VERIFY / "dynamic_presentation" / "2026-11-01"
    names, _end = pmc.read_string_table((base / "context_param_mapping.bin").read_bytes())
    assert len(names) == 45
    intros, _end = pmc.read_string_table(
        (base / "r5" / "holiday_routing" / "prg_custom_intros_s.vanilla.bin").read_bytes())
    assert len(intros) == 65
    assert len(intros[60]) == 101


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
    assert {s["verdict"] for s in report["shared_slots"]} == {"header_identical"}
    assert report["summary"]["header_identical_names"] == 1


def test_a_header_identical_texture_is_never_called_safe_to_layer():
    """A texture's `res` header can match while its DDS pixels are a separate anonymous chunk, so
    the report says `header_identical` (and says why in `limits`), never "identical"/"safe"."""
    indexes = {
        "SNF": index({"res": {"content/ui/logos/logo_bw": "same"}}),
        "MNF": index({"res": {"content/ui/logos/logo_bw": "same"}}),
    }
    report = pmc.check(make_ibx(["logo_bw"]), indexes)
    assert report["shared_slots"][0]["verdict"] == "header_identical"
    assert "identical_names" not in report["summary"]
    assert "safe to layer" in " ".join(report["limits"])
    assert "descriptor record only" in " ".join(report["limits"])


def test_the_report_counts_the_merged_string_table():
    indexes = {
        "SNF": index({"ebx": {"content/broadcastgraphics/videobg/high/l3_pregame_matchup_sn_bg_high": "sn"}}),
        "TNF": index({"ebx": {"muse/broadcastpresentation/assets/packages/pregame/prg_sizzle_flow_p": "tnf"}}),
    }
    report = pmc.check(MERGED.read_bytes(), indexes)
    assert report["merged"]["string_table_names"] == 121
    assert report["merged"]["string_table_end"] == 2343
    assert report["merged"]["inline_tokens"] == 0
    names = {ref["name"] for ref in report["direct_references"]}
    assert "L3_PreGame_MatchUp_SN" in names
    assert "PRG_Sizzle_Flow_p" in names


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
