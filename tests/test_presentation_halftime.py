"""Offline tests for the M-6136 halftime routing diagnosis and candidate patches.

Pure fixtures under tests/fixtures/dynamic_presentation/halftime/ (no PC, no verify_output,
no game cache, no database). The fixtures are readbacks of the retained research graphs:

- v041_widget.json: the v0.41 Bumper_HalftimeReport_Widget (64 components, 129 events, 76 props)
- native_widget_008.json: the stock Bumper_HalftimeReport_Widget (56 components)
- v042_logoid_marker_widget.json: the v0.42 LogoID_MH_Widget overlay readback (5 components)
- candidate_afternoon_media.json: the 18 afternoon movie aliases, their registry lookup
  keys and the deterministic candidate-patch receipts.

See docs/in_progress/DYNAMIC_PRESENTATION_HALFTIME_PLAN.md for the full diagnosis and the
P2 test plan; tools/mmc_harness/halftime_candidate.py holds the offline patch/verifier.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from tools.mmc_harness import halftime_candidate as hc

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "dynamic_presentation" / "halftime"
LEDGER = json.loads((FIXTURES / "candidate_afternoon_media.json").read_text(encoding="utf-8"))
CONF_MAP = json.loads(
    (Path(__file__).resolve().parent.parent / "tools" / "mmc_harness" / "research"
     / "dynamic_presentation_conference_map.json").read_text(encoding="utf-8")
)


def _load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _signed(value: int) -> int:
    value &= 0xFFFFFFFF
    return value - 0x100000000 if value >= 0x80000000 else value


# ---------------------------------------------------------------------------
# Fixture integrity / native baseline
# ---------------------------------------------------------------------------


def test_fixture_hashes_match_the_ledger():
    ev = LEDGER["source_evidence"]
    assert hashlib.sha256((FIXTURES / "v041_widget.json").read_bytes()).hexdigest() == ev["v0_41_widget_readback"]["sha256"]
    assert hashlib.sha256((FIXTURES / "v042_logoid_marker_widget.json").read_bytes()).hexdigest() == ev["v0_42_logoid_marker_readback"]["sha256"]
    assert hashlib.sha256((FIXTURES / "native_widget_008.json").read_bytes()).hexdigest() == ev["native_widget_readback"]["sha256"]


def test_native_widget_baseline_uses_the_native_theme_selector_for_movies():
    native = _load("native_widget_008.json")["root"]
    comps = native["Object"]["Components"]
    events = native["EventConnections"]
    props = native["PropertyConnections"]
    assert len(comps) == 56
    assert len(events) == 88
    assert len(props) == 67
    # Native has no network/away-team selector: components 56..63 do not exist.
    assert len(comps) <= 56
    # Builders 30/31/32 take the movie theme slot from the single native selector 20.
    for builder in (30, 31, 32):
        sources = [
            hc._ref_index(p.get("Source"))
            for p in props
            if hc._ref_index(p.get("Target")) == builder
            and (_signed(p["TargetFieldId"]) & 0xFFFFFFFF) == hc.FIELD_BUILDER_NETWORK_SLOT
        ]
        assert sources == [20], (builder, sources)
    # Native selector 20's MH input comes from the interface field (0x4995e268 -> MH).
    mh = [
        p for p in props
        if hc._ref_index(p.get("Target")) == 20
        and (_signed(p["TargetFieldId"]) & 0xFFFFFFFF) == hc.FIELD_NETWORK_MH_INPUT
    ]
    assert len(mh) == 1
    assert hc._ref_index(mh[0].get("Source")) is None  # interface field source
    assert int(mh[0]["SourceFieldId"]) == 0x4995E268  # interface field Name 0x4995e268 (MH)


# ---------------------------------------------------------------------------
# v0.41 diagnosis
# ---------------------------------------------------------------------------


def test_pin_and_fnv_helpers_match_retained_values():
    assert hc.pin("Out") == 193453899
    assert hc.pin("OnSelected") == 84048973
    assert hc.pin("In") == 5862146
    assert hc.pin("Native") == -1465340060
    assert hc.pin("Cbs") == 193448759
    assert hc.pin("Fox") == 193443796
    assert hc.pin("Case 0") == -1578394975
    assert hc.pin("Case 1") == -1578394976
    # Frosty FNV1-64 lookup keys observed in the stock high_movies_brt table.
    assert hc.fnv1_64("content/fmv/ig/high/logoid_mh_high") == "986fbac443d319a2"
    assert hc.fnv1_64("logoid_mh_high") == "48f81232e116dde0"


def test_v041_conference_routes_match_the_16_afc_16_nfc_map():
    analysis = hc.analyze_v041_widget(_load("v041_widget.json")["root"])
    afc = {t["hud_team_id"] for t in CONF_MAP["teams"] if t["conference"] == "AFC"}
    nfc = {t["hud_team_id"] for t in CONF_MAP["teams"] if t["conference"] == "NFC"}
    assert len(afc) == 16 and len(nfc) == 16
    assert set(analysis["cbs_cases"]) == afc
    assert set(analysis["fox_cases"]) == nfc
    assert analysis["case_counts"] == {"Native": 1, "Cbs": 16, "Fox": 16}
    routes = analysis["switch_routes"]
    assert routes["Case 0"] == "Native"
    # The copied native matchup default is branded Fox, contradicting the stated
    # "zero and unknown IDs select the stock MH token" contract. The candidate patch
    # replaces this with Native.
    assert routes[analysis["unmatched_default_key"]] == "Fox"
    # The two P2 fixtures: Texans at Browns (away HOU 32, AFC -> Cbs) and
    # Panthers at Saints (away CAR 21, NFC -> Fox).
    assert routes["Case 32"] == "Cbs"
    assert routes["Case 21"] == "Fox"


def test_v041_one_token_per_widget_instance_and_one_explicit_outro():
    root = _load("v041_widget.json")["root"]
    analysis = hc.analyze_v041_widget(root)
    assert analysis["builder_network_sources"] == {30: [62], 31: [62], 32: [62]}
    assert analysis["selector62_mh_source"] == [59]
    assert analysis["switch_auto_triggers"] == {"TriggerOnStart": False, "TriggerOnPropertyChange": False}
    assert analysis["intro_load"]["source_event"] == "OnSelected"
    # Switch 58 has exactly one incoming event (gate 63); gate 63 has one input (ready 22).
    assert analysis["components"] == 64
    assert analysis["event_connections"] == 129
    assert analysis["property_connections"] == 76
    events = root["EventConnections"]
    assert sum(1 for e in events if hc._ref_index(e.get("Target")) == 58) == 1
    assert sum(1 for e in events if hc._ref_index(e.get("Source")) == 63) == 1
    assert sum(1 for e in events if hc._ref_index(e.get("Target")) == 63) == 1
    # The only intro-load edge comes from selector 59 OnSelected, not from ready 22.
    load_edges = [
        e for e in events
        if hc._ref_index(e.get("Target")) == 12
        and int((e.get("TargetEvent") or {}).get("Id", 0)) == -567682269
    ]
    assert len(load_edges) == 1
    assert hc._ref_index(load_edges[0].get("Source")) == 59
    # One explicit outro prefab 24 -> selector 40 -> layer element [0].Elements[2]; builder 30.
    assert root["Object"]["Components"][30]["$type"] == "StringBuilderEntityData"
    assert root["Object"]["Components"][16]["DefaultString"] == "03"
    assert root["Object"]["Components"][18]["DefaultString"] == "Outro"


def test_v041_diff_from_native_is_the_network_selector_layer_only():
    native = _load("native_widget_008.json")["root"]
    v41 = _load("v041_widget.json")["root"]
    # First 56 components carry the same native node set/types (order + serialization IDs
    # differ between dumps); the seven added nodes plus the one-shot gate are 56..63.
    nat_types = sorted(c["$type"] for c in native["Object"]["Components"])
    v41_first56_types = sorted(c["$type"] for c in v41["Object"]["Components"][:56])
    assert nat_types == v41_first56_types
    assert [c["$type"] for c in v41["Object"]["Components"][56:]] == [
        "LogicPrefabReferenceObjectData",
        "ObjectSplitterEntityData",
        "IntegerSwitchCaseEntityData",
        "SelectObjectEntityData",
        "StringEntityData",
        "StringEntityData",
        "SelectObjectEntityData",
        "EventGateEntityData",
    ]
    assert v41["Object"]["Components"][60]["DefaultString"] == "MuCBS"
    assert v41["Object"]["Components"][61]["DefaultString"] == "MuFOX"
    assert v41["Object"]["Components"][57]["DataType"]["$TypeRef"].endswith("'FootballTeamData'")
    assert v41["Object"]["Components"][58]["Cases"] == list(range(33))


# ---------------------------------------------------------------------------
# Candidate graph patches
# ---------------------------------------------------------------------------


def test_halftime_patch_legacy_matches_ledger_and_removes_team_latch_path():
    v41 = _load("v041_widget.json")
    patched, summary = hc.patch_halftime_widget(v41)
    expected = LEDGER["candidate_patch_receipts"]["halftime_patch_legacy"]
    assert summary == expected
    assert summary["patched_sha256"] == "394e8fd72b4d077861ba91df21b35bd86f7d22210647a88298233a229b9c87d8"
    assert summary["channel_mapping"] == "legacy"
    assert summary["cases"] == [0, 1]
    assert summary["route_table"] == {"Case 0": "Fox", "Case 1": "Cbs", "Default": "Native"}
    assert summary["components"] == 66
    assert summary["event_connections"] == 96
    assert summary["property_connections"] == 77
    assert summary["removed_event_count"] == 37
    assert summary["intro_load_source"] == 22
    # The channel reader targets the same legacy channel the v0.37 replay widgets used.
    assert summary["channel_ref"]["$external"] == "mu/research/cbs-banner-network-channel"
    # The patched graph has no remaining active edge from the old team switch/gate.
    root = patched["root"]
    events = root["EventConnections"]
    assert not any(hc._ref_index(e.get("Source")) == 58 for e in events)
    assert not any(hc._ref_index(e.get("Target")) == 58 for e in events)
    assert not any(hc._ref_index(e.get("Source")) == 63 or hc._ref_index(e.get("Target")) == 63 for e in events)
    # Selector 62 still feeds all three builders, so the shared channel token is coherent
    # across intro, loop and outro.
    for builder in (30, 31, 32):
        assert [
            hc._ref_index(p.get("Source"))
            for p in root["PropertyConnections"]
            if hc._ref_index(p.get("Target")) == builder
            and (_signed(p["TargetFieldId"]) & 0xFFFFFFFF) == hc.FIELD_BUILDER_NETWORK_SLOT
        ] == [62]
    # Pickled fixture untouched.
    assert v41["root"]["Object"]["Components"][58]["TriggerOnStart"] is False


def test_halftime_patch_owned_mapping_is_fail_safe_to_native():
    patched, summary = hc.patch_halftime_widget(_load("v041_widget.json"), channel_mapping="owned")
    assert summary["cases"] == [1, 2]
    assert summary["route_table"] == {"Case 1": "Cbs", "Case 2": "Fox", "Default": "Native"}
    assert summary["patched_sha256"] == LEDGER["candidate_patch_receipts"]["halftime_patch_owned_mapping"]["patched_sha256"]
    # Neither 0 nor an out-of-range channel value can select a branded token.
    assert "Fox" not in {v for k, v in summary["route_table"].items() if k.lower() in ("default", "case 0")}
    routes = hc.conference_routes(patched["root"], summary["switch_component"], 59)
    assert routes == summary["route_table"]


def test_logoid_marker_and_candidate_patch_routes_skip_tokens():
    doc = _load("v042_logoid_marker_widget.json")
    analysis = hc.analyze_logoid_widget(doc["root"])
    assert analysis["movie_token_default"] == "WipeReplay_SN_In"
    assert analysis["movie_name_source_component"] == 3
    patched, summary = hc.patch_logoid_widget(doc)
    assert summary == LEDGER["candidate_patch_receipts"]["logoid_patch_legacy"]
    assert summary["patched_sha256"] == "a66b80ba4329fba5032854371d23fb7ac1e945ec5e5525149b421cb35ac878de"
    assert summary["tokens"] == {"Native": "LogoID_MH", "Cbs": "Logoid_MuCBS", "Fox": "Logoid_MuFOX"}
    assert summary["route_table"] == {"Case 0": "Fox", "Case 1": "Cbs", "Default": "Native"}
    assert summary["components"] == 10 and summary["events"] == 8 and summary["props"] == 7
    # The v0.42 diagnostic marker is removed; the baseline constant is restored for Native.
    comps = patched["root"]["Object"]["Components"]
    assert comps[3]["DefaultString"] == "LogoID_MH"
    assert all(c.get("DefaultString") != "WipeReplay_SN_In" for c in comps)
    # MovieQuality_Prefab's MovieName input is rewired from the constant to the selector.
    movie_props = [
        p for p in patched["root"]["PropertyConnections"]
        if hc._ref_index(p.get("Target")) == 2
        and (_signed(p["TargetFieldId"]) & 0xFFFFFFFF) == hc.FIELD_MOVIE_NAME
    ]
    assert len(movie_props) == 1
    assert hc._ref_index(movie_props[0]["Source"]) == summary["selector_component"]
    # Switching the channel mapping to the owned 0=Native/1=Cbs/2=Fox contract is supported.
    _patched_owned, owned = hc.patch_logoid_widget(doc, channel_mapping="owned")
    assert owned["route_table"] == {"Case 1": "Cbs", "Case 2": "Fox", "Default": "Native"}
    assert owned["patched_sha256"] == LEDGER["candidate_patch_receipts"]["logoid_patch_owned_mapping"]["patched_sha256"]


def test_candidate_patch_changes_are_scoped():
    v41 = _load("v041_widget.json")
    patched, summary = hc.patch_halftime_widget(v41)
    # Components 0..63 are untouched; only two nodes are appended.
    assert patched["root"]["Object"]["Components"][:64] == v41["root"]["Object"]["Components"]
    assert summary["added_component_indices"] == [64, 65]
    # Original 76 property connections are preserved verbatim; one is added.
    assert patched["root"]["PropertyConnections"][:76] == v41["root"]["PropertyConnections"]
    # The 37 removed events are exactly the old selector-control path; all other 92 remain.
    assert len(patched["root"]["EventConnections"]) == 96
    # No component in the candidate patch changes the intro/loop/outro constants.
    comps = patched["root"]["Object"]["Components"]
    for idx, expected in ((13, "01"), (14, "Intro"), (15, "02"), (17, "Loop"), (16, "03"), (18, "Outro")):
        assert comps[idx]["DefaultString"] == expected


# ---------------------------------------------------------------------------
# Candidate media / registry ledger
# ---------------------------------------------------------------------------


def test_candidate_media_aliases_cover_halftime_replay_and_skip():
    aliases = LEDGER["movie_aliases"]
    assert len(aliases) == 18
    groups = {g: [a for a in aliases if a["group"] == g] for g in ("halftime", "replay", "skip_logoid")}
    assert {g: len(v) for g, v in groups.items()} == {"halftime": 12, "replay": 4, "skip_logoid": 2}
    for alias in aliases:
        assert alias["alias"].lower() + "_high" == alias["dest_asset"].rsplit("/", 1)[-1]
        assert alias["dest_asset"].startswith("content/fmv/ig/high/")
        assert alias["dest_asset"] != alias["stock_asset"]
        assert alias["source_capture"]["capture"] == f"capture_{alias['network']}"
        assert len(alias["source_capture"]["chunk_sha1"]) == 40
        assert alias["source_capture"]["payload_bytes"] > 0
        ident = alias["clone_identity"]
        assert ident["new_asset_name"] == alias["dest_asset"]
        assert ident["new_chunk_guid"] != ident["old_chunk_guid"]
        # Every clone replaces the stock chunk GUID with a fresh GUID.
        assert alias["source_capture"]["chunk_guid"] == ident["old_chunk_guid"]
    # The skip fix needs one per-network Logoid token beyond the v0.41 stack (not in stock).
    skip = {a["alias"]: a for a in groups["skip_logoid"]}
    assert set(skip) == {"Logoid_MuCBS", "Logoid_MuFOX"}
    assert skip["Logoid_MuCBS"]["stock_asset"] == "content/fmv/ig/high/logoid_mh_high"
    assert skip["Logoid_MuCBS"]["network"] == "cbs"
    assert skip["Logoid_MuFOX"]["network"] == "fox"
    # Halftime tuple: 6 clips per network, Day+Dusk x Intro/Loop/Outro.
    hl_names = {a["alias"] for a in groups["halftime"]}
    for net in ("MuCBS", "MuFOX"):
        for variant in ("Day01_Intro", "Day02_Loop", "Day03_Outro", "Dusk01_Intro", "Dusk02_Loop", "Dusk03_Outro"):
            assert f"Bumper_HalftimeReport_{net}_{variant}" in hl_names
    assert {a["alias"] for a in groups["replay"]} == {
        "WipeReplay_MuCBS_In", "WipeReplay_MuCBS_Out", "WipeReplay_MuFOX_In", "WipeReplay_MuFOX_Out"
    }


def test_candidate_media_identities_and_registry_keys_are_unique_and_formula_exact():
    aliases = LEDGER["movie_aliases"]
    for key in ("alias",):
        assert len({a[key] for a in aliases}) == 18
    assert len({a["dest_asset"] for a in aliases}) == 18
    assert len({a["clone_identity"]["new_chunk_guid"] for a in aliases}) == 18
    assert len({a["clone_identity"]["new_file_guid"] for a in aliases}) == 18
    assert len({a["clone_identity"]["new_root_guid"] for a in aliases}) == 18
    # No candidate GUID reuses a retained source EBX/chunk GUID.
    assert all(
        a["clone_identity"][k] != a["clone_identity"]["old_chunk_guid"]
        for a in aliases for k in ("new_chunk_guid", "new_file_guid", "new_root_guid")
    )
    all_keys = [k for a in aliases for k in a["registry_lookup_keys"]]
    assert len(all_keys) == 36 and len(set(all_keys)) == 36
    for alias in aliases:
        assert alias["registry_lookup_keys"] == [
            hc.fnv1_64(alias["dest_asset"]),
            hc.fnv1_64(alias["alias"].lower() + "_high"),
        ]
        assert alias["registry_keys_in_stock"] is False
    reg = LEDGER["registry"]
    assert reg["alias_count"] == 18
    assert reg["lookup_key_count"] == 36
    assert reg["res_rid"] == "5c7e0e7b8cf26f2d"
    assert reg["rule"] == "existing_bundle_alias_only"
    assert reg["no_new_bundle"] is True


def test_candidate_media_staged_payload_pins():
    aliases = LEDGER["movie_aliases"]
    pinned = [a for a in aliases if a["group"] in ("halftime", "replay")]
    assert len(pinned) == 16
    for alias in pinned:
        p = alias["staged_payload"]
        assert len(p["sha256"]) == 64
        assert p["bytes"] == alias["source_capture"]["payload_bytes"]
        assert p["windows_path"].lower().endswith(".mkv")
    for alias in [a for a in aliases if a["group"] == "skip_logoid"]:
        p = alias["staged_payload"]
        assert p["sha256"] is None and p["bytes"] is None
        assert p["windows_path"].lower().endswith(".casrecord")
        assert "decode at staging" in p["note"]


def test_candidate_contract_and_recorded_pitfalls():
    contracts = LEDGER["channel_contracts"]
    legacy = contracts["legacy_research_channel"]
    owned = contracts["owned_build1_channel"]
    assert legacy["asset"] == "mu/research/cbs-banner-network-channel"
    assert legacy["values"] == {"0": "Fox", "1": "Cbs"}
    assert legacy["used_by_v0_37_replay_widgets"] is True
    assert legacy["used_by_v0_41_halftime_widget"] is False
    assert legacy["used_by_owned_build1_mod"] is False
    assert owned["owned_asset"].startswith("mu/presentation/")
    assert owned["values"] == {"Native_or_default": 0, "Cbs": 1, "Fox": 2}
    assert "Native" in owned["unknown_policy"]
    targets = LEDGER["widget_targets"]
    assert targets["halftime_widget"]["builders"] == {"intro": 32, "loop": 31, "outro": 30}
    assert targets["halftime_widget"]["shared_movie_selector"] == 62
    assert targets["logoid_widget"]["base_constant"] == "LogoID_MH"
    assert set(targets["logoid_widget"]["candidate_tokens"]) == {"Native", "Cbs", "Fox"}
    pitfalls = " ".join(LEDGER["pitfalls_recorded"])
    for needle in ("default/unmatched", "per widget instance", "LogoID_MH", "TNF halftime_p/halftimeshow_p", "high_movies_brt"):
        assert needle.lower() in pitfalls.lower()
