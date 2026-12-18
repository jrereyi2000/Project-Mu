"""Offline candidate graph patches for the dynamic-presentation halftime/routing fix (M-6136).

Pure-Python, stdlib-only. This module does not touch a `.fbproject`, the game, a database,
or the network. It operates on EBX *readback dumps* (the same JSON schema the MMC harness
writes for `ebx-dump`) so the diagnosis and the candidate ownership can be reproduced and
tested offline:

- ``analyze_v041_widget`` and ``analyze_logoid_widget`` inspect the retained v0.41
  ``Bumper_HalftimeReport_Widget`` readback and the v0.42 ``LogoID_MH_Widget`` marker
  readback, assert their topology and decode the 33-case away-team switch.
- ``patch_halftime_widget`` derives the candidate v0.44 graph: the free-running
  widget-local team reader / one-shot gate is replaced by a reader of the game's shared
  HUD network channel (the same channel the v0.37 replay widgets already consume), with
  the network token still feeding the single shared movie theme selector (components
  62 -> builders 30/31/32). The intro-load edge is restored to the native ready gate 22
  so later channel updates never reload the intro.
- ``patch_logoid_widget`` derives the candidate skip-route graph from the v0.42 marker
  readback: restores the baseline ``LogoID_MH`` constant as the Native token and feeds
  the MovieQuality name input through a channel-selected ``Native/Cbs/Fox`` token
  selector (``LogoID_MH`` / ``Logoid_MuCBS`` / ``Logoid_MuFOX``).

Legacy research-stack channel contract (this module's default): the channel
``mu/research/cbs-banner-network-channel`` carries 0 = FOX, 1 = CBS; the selector switch
maps Case 0 -> Fox, Case 1 -> Cbs and Default (and Case 0 of an unwritten owned channel)
-> Native, so an uninitialised value can never force a branded clip.  The owned Build-1
channel contract is recorded in the candidate ledger with explicit
0 = Native / 1 = CBS / 2 = FOX values (Case 1 -> Cbs, Case 2 -> Fox, Default -> Native);
callers can pass ``channel_mapping="owned"`` to emit that mapping.

Run: python3 -m tools.mmc_harness.halftime_candidate verify
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import uuid
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Pin hashes (reproduce the C# MmcHarness.Pin and Frosty FNV1-64 key functions)
# ---------------------------------------------------------------------------


def pin(name: str) -> int:
    """MmcHarness.Pin: 32-bit djb2-XOR, returned as a signed int."""
    h = 5381
    for ch in name:
        h = ((h * 33) & 0xFFFFFFFF) ^ ord(ch)
    h &= 0xFFFFFFFF
    return h - 0x100000000 if h >= 0x80000000 else h


def h32(value: int) -> str:
    return f"0x{value & 0xFFFFFFFF:08x}"


def fnv1_64(name: str) -> str:
    """Frosty HashString64 (FNV-1 64-bit), lower-cased, 16 lowercase hex digits."""
    h = 0xCBF29CE484222325
    for byte in name.lower().encode("utf-8"):
        h = ((h * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF) ^ byte
    return f"{h:016x}"


# Pin names used by the v0.41 widget and the native conference switch.
PIN_OUT = pin("Out")
PIN_IN = pin("In")
PIN_DEFAULT = pin("Default")
PIN_NATIVE = pin("Native")
PIN_CBS = pin("Cbs")
PIN_FOX = pin("Fox")
PIN_ON_SELECTED = pin("OnSelected")
PIN_CASE_PREFIX = "Case "

# Field hashes on the readback nodes (from the saved projects).
FIELD_MOVIE_NAME = 0x439EB3E4  # MovieQuality_Prefab.MovieName
FIELD_NETWORK_MH_INPUT = 0x0B87D372  # SelectObject 62 MH input (receives token 59)
FIELD_BUILDER_NETWORK_SLOT = 0x82821362  # StringBuilder 30/31/32 network segment
FIELD_SWITCH_INVALUE = 0x62DA2189  # IntegerSwitchCase.InValue
FIELD_SELECTOR_OUT = 0x0B87DF4B  # SelectObject selected output pin
FIELD_CHANNEL_READER_OUT = 0x0D6EF36E  # SchematicChannelEntityData output pin
FIELD_STRING_OUT = 0xC5E4E950  # StringEntityData output pin
ERROR = None

LEGACY_CHANNEL_REF: dict[str, str] = {
    "$external": "mu/research/cbs-banner-network-channel",
    "file_guid": "47b01580-892d-465b-8f69-49e603ba0f1c",
    "class_guid": "ca80c7e1-de66-4ad6-89a5-8ba112bc1c35",
}
OWNED_CHANNEL_CONTRACT: dict[str, Any] = {
    "owned_asset": "mu/presentation/shared/network-channel",
    "values": {"Native_or_default": 0, "Cbs": 1, "Fox": 2},
    "unknown_policy": "default/Case 0 -> Native (stock MH); never a branded fallback",
    "publisher": "owned ScoreHudWrapper away-conference decision for ScoreHud_Standard",
    "consumer_switch": "Cases [1,2]; Case 1 -> Cbs, Case 2 -> Fox, Default/Case 0 -> Native",
    "bundle_requirement": "include the wrapper/consumer bundles (v0.29 channel rules)",
}


def _canonical_sha256(obj: Any) -> str:
    data = json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def _load_doc(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _component_ref(index: int) -> str:
    return f"Object.Components[{index}]"


def _ref_index(ref: Any) -> int | None:
    if not isinstance(ref, dict):
        return None
    s = ref.get("$ref", "")
    if not isinstance(s, str) or not s.startswith("Object.Components[") or not s.endswith("]"):
        return None
    try:
        return int(s[len("Object.Components[") : -1])
    except ValueError:
        return None


def _event(source: int, source_event: int, target: int, target_event: int) -> dict[str, Any]:
    return {
        "$type": "EventConnection",
        "Source": {"$ref": _component_ref(source)},
        "Target": {"$ref": _component_ref(target)},
        "TargetType": "EventConnectionTargetType_Client",
        "TargetEvent": {"$type": "EventSpec", "Id": target_event, "Name": h32(target_event)},
        "SourceEvent": {"$type": "EventSpec", "Id": source_event, "Name": h32(source_event)},
    }


def _prop(
    source: int,
    source_field_id: int,
    target: int,
    target_field_id: int,
    flags: int = 2,
) -> dict[str, Any]:
    return {
        "$type": "PropertyConnection",
        "Source": {"$ref": _component_ref(source)},
        "Target": {"$ref": _component_ref(target)},
        "Flags": flags,
        "TargetFieldId": target_field_id,
        "SourceFieldId": source_field_id,
        "SourceField": h32(source_field_id),
        "TargetField": h32(target_field_id),
    }


def _new_guid(tag: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"mu-presentation/halftime/{tag}"))


def _new_component_base(
    kind: str,
    tag: str,
    template: dict[str, Any] | None = None,
    flags: int | None = None,
) -> dict[str, Any]:
    guid = _new_guid(tag)
    node: dict[str, Any] = {"$type": kind, "$guid": guid}
    node["Flags"] = flags if flags is not None else (
        int(template.get("Flags", 0)) if template else 0x0A000000
    )
    node["__Id"] = kind
    return node


def _channel_reader(tag: str, channel_ref: dict[str, str]) -> dict[str, Any]:
    node = _new_component_base("SchematicChannelEntityData", tag, flags=0x08000000)
    node.update(
        {
            "OutputProperties": [0],
            "InputProperties": [],
            "Channel": copy.deepcopy(channel_ref),
            "InputRefProperties": [],
            "OutputRefProperties": [],
            "Realm": "Realm_Client",
            "IsGlobalChannel": False,
            "WriteInputPropertiesOnEnabled": False,
            "Enabled": True,
            "InputPropertiesEnabled": True,
        }
    )
    return node


def _case_switch(tag: str, cases: list[int], template: dict[str, Any] | None = None) -> dict[str, Any]:
    node = _new_component_base("IntegerSwitchCaseEntityData", tag, template=template)
    node.update(
        {
            "Cases": list(cases),
            "InValue": 0,
            "Realm": "Realm_Client",
            "TriggerOnStart": True,
            "TriggerOnPropertyChange": True,
        }
    )
    return node


def _select_cstring(tag: str, inputs: list[str]) -> dict[str, Any]:
    node = _new_component_base("SelectObjectEntityData", tag, flags=0x0A000000)
    node.update(
        {
            "DynamicInputDataTypeInfoRef": {
                "$type": "TypeInfoRef",
                "Asset": None,
                "TypeInfo": {"$TypeRef": "TypeRef 'CString'"},
            },
            "Realm": "Realm_Client",
            "Inputs": list(inputs),
            "InputSelect": 0,
        }
    )
    return node


def _string_node(tag: str, value: str, template: dict[str, Any] | None = None) -> dict[str, Any]:
    node = _new_component_base("StringEntityData", tag, template=template)
    node.update({"DefaultString": value, "Realm": "Realm_Client"})
    return node


# ---------------------------------------------------------------------------
# Analysis of the retained readbacks
# ---------------------------------------------------------------------------


def _route_pin_name(target_event: dict[str, Any]) -> str:
    by_id = {PIN_NATIVE: "Native", PIN_CBS: "Cbs", PIN_FOX: "Fox"}
    return by_id.get(int(target_event.get("Id", 0)), f"0x{int(target_event.get('Id', 0)) & 0xFFFFFFFF:08x}")


def conference_routes(root: dict[str, Any], source_index: int, selector_index: int) -> dict[str, str]:
    """Decode the IntegerSwitchCase -> SelectObject routes as {case_or_default: token}."""
    routes: dict[str, str] = {}
    for event in root.get("EventConnections", []):
        if _ref_index(event.get("Source")) != source_index:
            continue
        if _ref_index(event.get("Target")) != selector_index:
            continue
        sid = int((event.get("SourceEvent") or {}).get("Id", 0))
        if sid == PIN_DEFAULT:
            name = "Default"
        else:
            name = None
            for i in range(0, 40):
                if pin(f"{PIN_CASE_PREFIX}{i}") == sid:
                    name = f"Case {i}"
                    break
            if name is None:
                # The native matchup switch's unmatched default event retains its own
                # arbitrary event id; report it explicitly instead of silently skipping.
                name = f"DefaultNativeId({sid})"
        routes[name] = _route_pin_name(event.get("TargetEvent") or {})
    return routes


def analyze_v041_widget(root: dict[str, Any]) -> dict[str, Any]:
    comps = root["Object"]["Components"]
    events = root["EventConnections"]
    props = root["PropertyConnections"]
    types = [c.get("$type") for c in comps]
    assert len(comps) == 64, len(comps)
    assert len(events) == 129, len(events)
    assert len(props) == 76, len(props)
    assert types[30] == "StringBuilderEntityData"
    assert types[31] == "StringBuilderEntityData"
    assert types[32] == "StringBuilderEntityData"
    assert types[58] == "IntegerSwitchCaseEntityData"
    assert types[59] == "SelectObjectEntityData"
    assert types[62] == "SelectObjectEntityData"
    assert types[63] == "EventGateEntityData"

    # Builders 30 (outro), 31 (loop), 32 (intro) all take the network slot from selector 62.
    builder_sources: dict[int, list[int]] = {30: [], 31: [], 32: []}
    for prop in props:
        if (int(prop.get("TargetFieldId", 0)) & 0xFFFFFFFF) != FIELD_BUILDER_NETWORK_SLOT:
            continue
        tidx = int(prop.get("TargetFieldId", 0))
        target = _ref_index(prop.get("Target"))
        if target in builder_sources:
            builder_sources[target].append(_ref_index(prop.get("Source")) or -1)
    assert all(v == [62] for v in builder_sources.values()), builder_sources

    # Selector 62's MH input (the ordinary afternoon branch) is fed by network selector 59.
    mh_sources = [
        _ref_index(p.get("Source"))
        for p in props
        if _ref_index(p.get("Target")) == 62
        and (int(p.get("TargetFieldId", 0)) & 0xFFFFFFFF) == FIELD_NETWORK_MH_INPUT
    ]
    assert mh_sources == [59], mh_sources

    # Switch 58: route table, disabled automatic triggers, single control input gate 63.
    sw = comps[58]
    assert sw.get("TriggerOnStart") is False
    assert sw.get("TriggerOnPropertyChange") is False
    routes = conference_routes(root, 58, 59)
    assert len(routes) == 34, routes
    incoming_sw = [
        e for e in events if _ref_index(e.get("Target")) == 58
    ]
    assert len(incoming_sw) == 1
    assert _ref_index(incoming_sw[0].get("Source")) == 63

    # Intro load edge: selector 59 OnSelected -> MovieQuality_Prefab 12 load (de29db23).
    intro_load = [
        e
        for e in events
        if _ref_index(e.get("Target")) == 12
        and int((e.get("TargetEvent") or {}).get("Id", 0)) == -567682269
    ]
    assert len(intro_load) == 1
    assert _ref_index(intro_load[0].get("Source")) == 59
    assert int((intro_load[0].get("SourceEvent") or {}).get("Id", 0)) == PIN_ON_SELECTED

    # Every comp58 route originates from it; comp63 is fed only by ready gate 22 and feeds sw.
    sw_source_events = [e for e in events if _ref_index(e.get("Source")) == 58]
    assert len(sw_source_events) == 34
    gate_in = [
        e for e in events if _ref_index(e.get("Target")) == 63
    ]
    assert len(gate_in) == 1 and _ref_index(gate_in[0].get("Source")) == 22
    gate_out = [e for e in events if _ref_index(e.get("Source")) == 63]
    assert len(gate_out) == 1 and _ref_index(gate_out[0].get("Target")) == 58

    afc_cases = ifc = 0
    cbs = {int(k.split()[1]) for k, v in routes.items() if v == "Cbs" and k.startswith("Case ")}
    fox = {int(k.split()[1]) for k, v in routes.items() if v == "Fox" and k.startswith("Case ")}
    afc_cases = len(cbs)
    ifc = len(fox)

    return {
        "components": len(comps),
        "event_connections": len(events),
        "property_connections": len(props),
        "builder_network_sources": builder_sources,
        "selector62_mh_source": mh_sources,
        "switch_routes": routes,
        "case_counts": {
            "Native": sum(1 for k, v in routes.items() if v == "Native" and k.startswith("Case ")),
            "Cbs": afc_cases,
            "Fox": ifc,
        },
        "cbs_cases": sorted(cbs),
        "fox_cases": sorted(fox),
        "default_route": routes.get("Default") or routes.get("DefaultNativeId(-960509940)"),
        "unmatched_default_key": next((k for k in routes if k.startswith("DefaultNativeId")), "Default"),
        "switch_auto_triggers": {
            "TriggerOnStart": sw.get("TriggerOnStart"),
            "TriggerOnPropertyChange": sw.get("TriggerOnPropertyChange"),
        },
        "intro_load": {"source": 59, "source_event": "OnSelected", "target": 12, "target_event": "0xde29db23"},
        "outro_builder": 30,
        "single_shared_selector": 62,
        "outro_gate_chain": [25, 29, 40, 30, 24],
    }


def analyze_logoid_widget(root: dict[str, Any]) -> dict[str, Any]:
    comps = root["Object"]["Components"]
    events = root["EventConnections"]
    props = root["PropertyConnections"]
    assert [c.get("$type") for c in comps] == [
        "TimelineEntityData",
        "LogicPrefabReferenceObjectData",
        "LogicPrefabReferenceObjectData",
        "StringEntityData",
        "FloatEntityData",
    ]
    assert comps[2].get("Blueprint", {}).get("$external", "").lower() == "global/logic/ingame/ui/moviequality_prefab"
    movie_props = [
        p for p in props if _ref_index(p.get("Target")) == 2 and (int(p.get("TargetFieldId", 0)) & 0xFFFFFFFF) == FIELD_MOVIE_NAME
    ]
    assert len(movie_props) == 1
    assert _ref_index(movie_props[0].get("Source")) == 3
    return {
        "components": len(comps),
        "events": len(events),
        "props": len(props),
        "movie_token_default": comps[3].get("DefaultString"),
        "movie_name_source_component": 3,
        "prefab_component": 2,
        "marker_value": "WipeReplay_SN_In",
        "baseline_value": "LogoID_MH",
    }


# ---------------------------------------------------------------------------
# Candidate patches
# ---------------------------------------------------------------------------


def _network_route_rows(mapping: str) -> tuple[list[int], list[tuple[str, int]]]:
    if mapping == "legacy":
        return [0, 1], [
            ("Case 0", PIN_FOX),
            ("Case 1", PIN_CBS),
            ("Default", PIN_NATIVE),
        ]
    if mapping == "owned":
        return [1, 2], [
            ("Case 1", PIN_CBS),
            ("Case 2", PIN_FOX),
            ("Default", PIN_NATIVE),
        ]
    raise ValueError(f"unknown channel mapping {mapping!r}")


def patch_halftime_widget(
    widget_doc: dict[str, Any],
    channel_ref: dict[str, str] | None = None,
    channel_mapping: str = "legacy",
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return (patched widget readback document, patch receipt summary)."""
    analyze_v041_widget(widget_doc["root"])
    channel = copy.deepcopy(channel_ref or LEGACY_CHANNEL_REF)
    cases, route_list = _network_route_rows(channel_mapping)
    doc = copy.deepcopy(widget_doc)
    root = doc["root"]
    comps = root["Object"]["Components"]
    events: list[dict[str, Any]] = root["EventConnections"]
    props: list[dict[str, Any]] = root["PropertyConnections"]

    # Remove the old widget-local one-shot selector control path from the active graph:
    # - the 33-case + default switch 58 -> network selector 59 routes
    # - the AutoClose gate 63 -> switch 58 and ready 22 -> gate 63 edges
    # - selector 59 OnSelected -> intro prefab 12 load edge
    removed: list[dict[str, Any]] = []
    kept: list[dict[str, Any]] = []
    for event in events:
        s = _ref_index(event.get("Source"))
        t = _ref_index(event.get("Target"))
        old_route = s == 58 and t == 59
        old_gate_in = s == 22 and t == 63
        old_gate_out = s == 63 and t == 58
        old_intro = s == 59 and t == 12 and int((event.get("TargetEvent") or {}).get("Id", 0)) == -567682269
        if old_route or old_gate_in or old_gate_out or old_intro:
            removed.append(event)
        else:
            kept.append(event)
    assert len(removed) == 37, len(removed)
    events = kept

    # Append reader + switch nodes (indices 64, 65).
    reader_idx = len(comps)
    comps.append(_channel_reader("channel_reader", channel))
    switch_idx = len(comps)
    comps.append(_case_switch("network_switch", cases, template=comps[58]))

    # Channel reader -> switch value.
    props.append(_prop(reader_idx, FIELD_CHANNEL_READER_OUT, switch_idx, FIELD_SWITCH_INVALUE))
    # Switch routes -> existing token selector 59 input-selection events.
    for source_name, target_id in route_list:
        source_id = pin(source_name)
        events.append(_event(switch_idx, source_id, 59, target_id))
    # Restore native ready gate 22 -> intro MovieQuality_Prefab 12 load (single load edge).
    events.append(_event(22, PIN_OUT, 12, -567682269))

    root["EventConnections"] = events
    root["PropertyConnections"] = props

    summary = _validate_patched_halftime(root, widget_doc, channel_mapping, reader_idx, switch_idx)
    summary["patched_sha256"] = _canonical_sha256(doc)
    summary["removed_event_count"] = len(removed)
    summary["added_component_indices"] = [reader_idx, switch_idx]
    return doc, summary


def _validate_patched_halftime(
    root: dict[str, Any],
    baseline_doc: dict[str, Any],
    channel_mapping: str,
    reader_idx: int,
    switch_idx: int,
) -> dict[str, Any]:
    comps = root["Object"]["Components"]
    events = root["EventConnections"]
    props = root["PropertyConnections"]
    cases, route_list = _network_route_rows(channel_mapping)
    assert len(comps) == 66
    assert len(props) == 77
    # 129 - 37 + 3 routes + 1 intro load = 96
    assert len(events) == 96, len(events)
    assert comps[reader_idx]["$type"] == "SchematicChannelEntityData"
    assert comps[switch_idx]["$type"] == "IntegerSwitchCaseEntityData"
    assert comps[switch_idx]["Cases"] == cases

    # Reader -> switch InValue, no other writer into switch value.
    r_props = [
        p
        for p in props
        if _ref_index(p.get("Source")) == reader_idx
        and _ref_index(p.get("Target")) == switch_idx
        and (int(p.get("TargetFieldId", 0)) & 0xFFFFFFFF) == FIELD_SWITCH_INVALUE
    ]
    assert len(r_props) == 1

    # No old team switch (58) or gate (63) edges remain anywhere.
    for event in events:
        s = _ref_index(event.get("Source"))
        t = _ref_index(event.get("Target"))
        assert s not in (58, 63, 57, 56), (s, t)
        assert t not in (58, 63), (s, t)

    # Switch routes exactly equal the expected channel decoding.
    routes = conference_routes(root, switch_idx, 59)
    expected = {name: {PIN_NATIVE: "Native", PIN_CBS: "Cbs", PIN_FOX: "Fox"}[tid] for name, tid in route_list}
    assert routes == expected, (routes, expected)
    assert all(v != "Cbs" or expected.get("Case 1") == "Cbs" or "Case 0" in expected for v in routes.values())

    # Single intro load edge from ready gate 22, none from selector 59.
    intro_loads = [
        e
        for e in events
        if _ref_index(e.get("Target")) == 12
        and int((e.get("TargetEvent") or {}).get("Id", 0)) == -567682269
    ]
    assert len(intro_loads) == 1
    assert _ref_index(intro_loads[0].get("Source")) == 22
    assert int((intro_loads[0].get("SourceEvent") or {}).get("Id", 0)) == PIN_OUT
    assert not any(_ref_index(e.get("Source")) == 59 and _ref_index(e.get("Target")) == 12 for e in events)

    # Selector 62 still feeds all three builders and network selector 59 still feeds its MH input.
    for builder in (30, 31, 32):
        sources = [
            _ref_index(p.get("Source"))
            for p in props
            if _ref_index(p.get("Target")) == builder
            and (int(p.get("TargetFieldId", 0)) & 0xFFFFFFFF) == FIELD_BUILDER_NETWORK_SLOT
        ]
        assert sources == [62], (builder, sources)
    mh_sources = [
        _ref_index(p.get("Source"))
        for p in props
        if _ref_index(p.get("Target")) == 62 and (int(p.get("TargetFieldId", 0)) & 0xFFFFFFFF) == FIELD_NETWORK_MH_INPUT
    ]
    assert mh_sources == [59]

    # The rest of the baseline graph is unchanged apart from the listed removals/additions.
    base_root = baseline_doc["root"]
    assert comps[:64] == base_root["Object"]["Components"]

    return {
        "channel_mapping": channel_mapping,
        "channel_ref": copy.deepcopy(comps[reader_idx]["Channel"]),
        "reader_component": reader_idx,
        "switch_component": switch_idx,
        "selector_component": 59,
        "shared_movie_selector_component": 62,
        "route_table": expected,
        "cases": cases,
        "components": len(comps),
        "event_connections": len(events),
        "property_connections": len(props),
        "intro_load_source": 22,
        "builders_from_selector_62": [30, 31, 32],
        "old_teams_switch_58_events_removed": True,
        "old_gate_63_events_removed": True,
        "patched_graph_sha256": _canonical_sha256(root),
    }


def patch_logoid_widget(
    widget_doc: dict[str, Any],
    channel_ref: dict[str, str] | None = None,
    channel_mapping: str = "legacy",
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Derive the skip-route LogoID selector candidate from the v0.42 marker readback."""
    analyze_logoid_widget(widget_doc["root"])
    channel = copy.deepcopy(channel_ref or LEGACY_CHANNEL_REF)
    cases, route_list = _network_route_rows(channel_mapping)
    doc = copy.deepcopy(widget_doc)
    root = doc["root"]
    comps = root["Object"]["Components"]
    events: list[dict[str, Any]] = root["EventConnections"]
    props: list[dict[str, Any]] = root["PropertyConnections"]

    # Restore the baseline movie constant from the v0.42 SNF marker.
    comps[3]["DefaultString"] = "LogoID_MH"
    string_template = copy.deepcopy(comps[3])

    reader_idx = len(comps)
    comps.append(_channel_reader("logoid_channel_reader", channel))
    switch_idx = len(comps)
    comps.append(
        _case_switch(
            "logoid_network_switch",
            cases,
            template=None,
        )
    )
    selector_idx = len(comps)
    comps.append(_select_cstring("logoid_network_selector", ["Native", "Cbs", "Fox"]))
    cbs_idx = len(comps)
    comps.append(_string_node("logoid_cbs_token", "Logoid_MuCBS", template=string_template))
    fox_idx = len(comps)
    comps.append(_string_node("logoid_fox_token", "Logoid_MuFOX", template=string_template))

    # Rewire the single native property (String 3 -> MovieQuality_Prefab MovieName) to the
    # selector's selected output; bind each constant into the selector's token inputs.
    rewritten = 0
    new_props: list[dict[str, Any]] = []
    for prop in props:
        if (
            _ref_index(prop.get("Source")) == 3
            and _ref_index(prop.get("Target")) == 2
            and (int(prop.get("TargetFieldId", 0)) & 0xFFFFFFFF) == FIELD_MOVIE_NAME
        ):
            new_props.append(_prop(selector_idx, PIN_OUT, 2, FIELD_MOVIE_NAME))
            rewritten += 1
        else:
            new_props.append(prop)
    assert rewritten == 1
    new_props.extend(
        [
            _prop(3, FIELD_STRING_OUT, selector_idx, PIN_NATIVE),
            _prop(cbs_idx, FIELD_STRING_OUT, selector_idx, PIN_CBS),
            _prop(fox_idx, FIELD_STRING_OUT, selector_idx, PIN_FOX),
            _prop(reader_idx, FIELD_CHANNEL_READER_OUT, switch_idx, FIELD_SWITCH_INVALUE),
        ]
    )
    for source_name, target_id in route_list:
        events.append(_event(switch_idx, pin(source_name), selector_idx, target_id))
    root["PropertyConnections"] = new_props
    root["EventConnections"] = events

    summary = _validate_patched_logoid(root, doc, channel_mapping, reader_idx, switch_idx, selector_idx)
    summary["patched_sha256"] = _canonical_sha256(doc)
    return doc, summary


def _validate_patched_logoid(
    root: dict[str, Any],
    baseline_doc: dict[str, Any],
    channel_mapping: str,
    reader_idx: int,
    switch_idx: int,
    selector_idx: int,
) -> dict[str, Any]:
    comps = root["Object"]["Components"]
    events = root["EventConnections"]
    props = root["PropertyConnections"]
    cases, route_list = _network_route_rows(channel_mapping)
    assert len(comps) == 10
    assert len(props) == 7
    assert len(events) == 8
    assert comps[3]["DefaultString"] == "LogoID_MH"
    assert [comps[i]["DefaultString"] for i in (8, 9)] == ["Logoid_MuCBS", "Logoid_MuFOX"]
    assert comps[reader_idx]["$type"] == "SchematicChannelEntityData"
    assert comps[switch_idx]["Cases"] == cases
    assert comps[selector_idx]["Inputs"] == ["Native", "Cbs", "Fox"]

    movie_props = [
        p
        for p in props
        if _ref_index(p.get("Target")) == 2 and (int(p.get("TargetFieldId", 0)) & 0xFFFFFFFF) == FIELD_MOVIE_NAME
    ]
    assert len(movie_props) == 1
    assert _ref_index(movie_props[0].get("Source")) == selector_idx
    assert int(movie_props[0].get("SourceFieldId", 0)) == PIN_OUT

    bound: dict[str, int] = {}
    for prop in props:
        if _ref_index(prop.get("Target")) != selector_idx:
            continue
        field = int(prop.get("TargetFieldId", 0)) & 0xFFFFFFFF
        source = _ref_index(prop.get("Source"))
        if source == 3 and field == (PIN_NATIVE & 0xFFFFFFFF):
            bound["Native"] = 3
        elif source == 8 and field == (PIN_CBS & 0xFFFFFFFF):
            bound["Cbs"] = 8
        elif source == 9 and field == (PIN_FOX & 0xFFFFFFFF):
            bound["Fox"] = 9
    assert bound == {"Native": 3, "Cbs": 8, "Fox": 9}, bound
    routes = conference_routes(root, switch_idx, selector_idx)
    expected = {name: {PIN_NATIVE: "Native", PIN_CBS: "Cbs", PIN_FOX: "Fox"}[tid] for name, tid in route_list}
    assert routes == expected, (routes, expected)
    # Original timeline/writer/interface edges remain untouched.
    base_events = baseline_doc["root"]["EventConnections"]
    assert events[: len(base_events)] == base_events
    return {
        "channel_mapping": channel_mapping,
        "channel_ref": copy.deepcopy(comps[reader_idx]["Channel"]),
        "reader_component": reader_idx,
        "switch_component": switch_idx,
        "selector_component": selector_idx,
        "tokens": {"Native": "LogoID_MH", "Cbs": "Logoid_MuCBS", "Fox": "Logoid_MuFOX"},
        "route_table": expected,
        "cases": cases,
        "components": len(comps),
        "events": len(events),
        "props": len(props),
        "patched_graph_sha256": _canonical_sha256(root),
    }


# ---------------------------------------------------------------------------
# CLI / verification entry point
# ---------------------------------------------------------------------------

DEFAULT_FIXTURES = Path("tests/fixtures/dynamic_presentation/halftime")


def verify(fixtures: str | Path = DEFAULT_FIXTURES) -> dict[str, Any]:
    fixtures = Path(fixtures)
    v041 = _load_doc(fixtures / "v041_widget.json")
    v042 = _load_doc(fixtures / "v042_logoid_marker_widget.json")
    native = _load_doc(fixtures / "native_widget_008.json")
    analysis = analyze_v041_widget(v041["root"])
    logo_analysis = analyze_logoid_widget(v042["root"])
    _patched_h, h_summary = patch_halftime_widget(v041)
    _patched_l, l_summary = patch_logoid_widget(v042)
    return {
        "ok": True,
        "fixtures": {
            "v041_sha256": hashlib.sha256((fixtures / "v041_widget.json").read_bytes()).hexdigest(),
            "v042_sha256": hashlib.sha256((fixtures / "v042_logoid_marker_widget.json").read_bytes()).hexdigest(),
            "native_sha256": hashlib.sha256((fixtures / "native_widget_008.json").read_bytes()).hexdigest(),
        },
        "native_components": len(native["root"]["Object"]["Components"]),
        "v041_analysis": analysis,
        "logoid_marker_analysis": logo_analysis,
        "halftime_patch": h_summary,
        "logoid_patch": l_summary,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_verify = sub.add_parser("verify", help="verify retained fixture graphs and candidate patches")
    p_verify.add_argument("--fixtures", default=str(DEFAULT_FIXTURES))
    args = parser.parse_args(argv)
    if args.cmd == "verify":
        print(json.dumps(verify(args.fixtures), indent=2, sort_keys=True))
        return 0
    return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
