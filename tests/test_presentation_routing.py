"""U1R routing-repair golden-path tests (offline; M-6194 / M-6205 / M-6187 N1-N3).

Every domain is checked two ways:
- the committed P1b fixture (cut from the git-ignored build_receipt.json and
  ScoreHudWrapper readback) must report the P1b routing gap; and
- the current U1R manifest/build plan must close it.

The six routing domains are the plan's six test classes: (1) zero-pointer rewires,
(2) wrapper clone GUIDs, (3) vanilla fallback, (4) CBS banner offsets, (5) every clone
has a named consumer or gap row, (6) the routing table including unknown and holiday
cases. `TestU1RAllowListHarness` adds the M-6187 N1 allow-list refusal/acceptance checks.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from tools.mmc_harness import primetime_merge_check as pmc
from tools.presentation_builder import build as pb_build
from tools.presentation_builder import manifest as manifest_mod
from tools.presentation_builder.manifest import (
    NETWORK_CHANNEL_ASSET,
    NETWORK_CHANNEL_VALUES,
    U1R_CBS_BANNER_CLONES,
    U1R_CBS_BANNER_OFFSETS,
    U1R_CONSUMER_CLONES,
    U1R_EXACT_PATH_OVERWRITES,
    U1R_ROUTING_GAPS,
    U1R_SCOREBUG_CLONES,
    U1R_VANILLA_FALLBACK,
    U1R_WATERMARK_CLONES,
    allow_list_paths,
    exact_path_overwrites,
    generate_default_manifest,
    in_place_media_overwrites,
    original_identity_overwrites,
    route_network,
    routing_clone_inventory,
    routing_summary,
    routing_table_rows,
)
from tools.presentation_builder import stage as stage_mod
from tools.mod_builder import harness as mod_harness

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "dynamic_presentation" / "p1b_routing_fixture.json"
MMC_CS = ROOT / "tools" / "mmc_harness" / "MmcHarness.cs"
HARNESS_PY = ROOT / "tools" / "mod_builder" / "harness.py"


@pytest.fixture(scope="module")
def fixture() -> dict:
    import json

    return json.loads(FIXTURE.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def plan(tmp_path_factory: pytest.TempPathFactory) -> tuple[list, list[dict]]:
    specs = generate_default_manifest()
    steps = pb_build.plan_build(specs, tmp_path_factory.mktemp("u1r-plan"))
    return specs, steps


def _norm(path: str) -> str:
    return path.strip().lower()


def _route_body(src: str, name: str, next_name: str) -> str:
    """The C# source of one route method, from its signature to the next method."""
    start = src.index(f"static JObj {name}(")
    end = src.index(f"static JObj {next_name}(", start)
    return src[start:end]


def _calls(segment: str, callee: str) -> list[list[str]]:
    """Top-level argument lists of every ``callee(...)`` call in a C# segment."""
    out: list[list[str]] = []
    pattern = re.compile(r"(?<![A-Za-z0-9_])" + re.escape(callee) + r"\(")
    for match in pattern.finditer(segment):
        args: list[str] = []
        current: list[str] = []
        depth = 1
        quote: str | None = None
        index = match.end()
        while index < len(segment) and depth:
            char = segment[index]
            if quote:
                current.append(char)
                if char == quote and segment[index - 1] != "\\":
                    quote = None
            elif char in "\"'":
                quote = char
                current.append(char)
            elif char in "([{":
                depth += 1
                current.append(char)
            elif char in ")]}":
                depth -= 1
                if depth == 0:
                    args.append("".join(current).strip())
                    break
                current.append(char)
            elif char == "," and depth == 1:
                args.append("".join(current).strip())
                current = []
            else:
                current.append(char)
            index += 1
        else:
            continue
        if args:
            out.append([" ".join(arg.split()) for arg in args])
    return out


def _added_nodes(route: str) -> dict[str, str]:
    """Node variable -> template variable/expression for ``var X = addNode(T);``."""
    return {
        node: template.strip()
        for node, template in re.findall(r"var (\w+) = addNode\(([^;]+)\);", route)
    }


def _wrapper_graph() -> dict[str, object]:
    src = MMC_CS.read_text(encoding="utf-8")
    route = _route_body(src, "PresentationNetworkRoute", "BannerRoute")
    nodes = _added_nodes(route)
    properties = [
        call
        for call in _calls(route, "property")
        if len(call) == 4 and all(re.fullmatch(r"\w+", arg) for arg in (call[0], call[2]))
    ]
    events = [
        call
        for call in _calls(route, "connectEvent")
        if len(call) == 4 and all(re.fullmatch(r"\w+", arg) for arg in (call[0], call[1]))
    ]
    return {"source": src, "route": route, "nodes": nodes, "properties": properties, "events": events}


def _banner_graph() -> dict[str, object]:
    src = MMC_CS.read_text(encoding="utf-8")
    route = _route_body(src, "BannerRoute", "EbxClone")
    nodes = _added_nodes(route)
    binds = [
        call
        for call in _calls(route, "bind")
        if len(call) == 4 and all(re.fullmatch(r"\w+", arg) for arg in (call[0], call[2]))
    ]
    events = [
        call
        for call in _calls(route, "eventBind")
        if len(call) == 4 and all(re.fullmatch(r"\w+", arg) for arg in (call[0], call[2]))
    ]
    return {"source": src, "route": route, "nodes": nodes, "bind": binds, "events": events}


def _route_step(steps: list[dict]) -> dict:
    matches = [s for s in steps if s.get("verb") == "presentation-network-route"]
    assert len(matches) == 1, "expected exactly one presentation-network-route step"
    return matches[0]


def _banner_step(steps: list[dict]) -> dict:
    matches = [s for s in steps if s.get("verb") == "banner-route"]
    assert len(matches) == 1, "expected exactly one banner-route step"
    return matches[0]


class TestU1RRewires:
    """Plan test 1: every expected rewire replaces pointers > 0 (P1b has five zeros)."""

    def test_p1b_fixture_carries_the_five_zero_pointer_rewires(self, fixture):
        zeros = fixture["zero_pointer_rewires"]
        assert len(zeros) == 5
        assert len(fixture["rewires"]) == 18
        assert all(r["pointers_replaced"] == 0 for r in fixture["rewires"] if r["to"] in {z["to"] for z in zeros})
        zero_tuples = {(_norm(r["consumer"]), _norm(r["from"]), _norm(r["to"])) for r in zeros}
        assert {"/" not in t[2] for t in zero_tuples} == {False}

    def test_current_plan_has_only_expected_rewires_and_no_allow_none(self, plan, fixture):
        _, steps = plan
        rewires = [s for s in steps if s.get("verb") == "ebx-rewire"]
        assert len(rewires) == 20
        assert all("--allow-none" not in s["command"] for s in rewires)
        plan_tuples = {
            (_norm(s["command"][2]), _norm(s["command"][3]), _norm(s["command"][4]))
            for s in rewires
        }
        p1b_zero_tuples = {
            (_norm(r["consumer"]), _norm(r["from"]), _norm(r["to"]))
            for r in fixture["zero_pointer_rewires"]
        }
        assert plan_tuples.isdisjoint(p1b_zero_tuples)
        # The two unrouted QuarterAndClock clones are explicit gaps, not silent rewires.
        plan_targets = {_norm(s["command"][4]) for s in rewires}
        assert _norm("mu/presentation/tnf/scorebug/scorehud_quarterandclock_tn_primevideo") not in plan_targets
        assert _norm("mu/presentation/snf/scorebug/scorehud_quarterandclock_sn_nbc") not in plan_targets
        # The previously zero-pointer SNF/MNF child rewires are replaced by cloned consumers
        # and owned roots repointed to those cloned consumers.
        plan_consumers = {_norm(s["command"][2]) for s in rewires}
        assert _norm("mu/presentation/snf/consumers/scorehud_gameinfo_sn") in plan_consumers
        assert _norm("mu/presentation/snf/consumers/endofquarterbanner_sn") in plan_consumers
        assert _norm("mu/presentation/mnf/consumers/scorehud_mn_mnp") in plan_consumers
        assert _norm("mu/presentation/mnf/consumers/scorehud_mn_mnp_glow") in plan_consumers
        assert _norm("mu/presentation/snf/scorebug/scorehud_sn") in plan_consumers
        assert _norm("mu/presentation/mnf/scorebug/scorehud_mn") in plan_consumers
        plan_targets = {_norm(s["command"][4]) for s in rewires}
        assert _norm("mu/presentation/snf/consumers/scorehud_gameinfo_sn") in plan_targets
        assert _norm("mu/presentation/mnf/consumers/scorehud_mn_mnp") in plan_targets
        assert _norm("mu/presentation/mnf/consumers/scorehud_mn_mnp_glow") in plan_targets


class TestU1RWrapperRouting:
    """Plan test 2: wrapper holds the new GUIDs of 5 scorebug clones and 2 watermark clones."""

    def _expected_wrapper_clones(self) -> set[str]:
        return {
            _norm(path)
            for path in (
                *U1R_SCOREBUG_CLONES.values(),
                *U1R_WATERMARK_CLONES.values(),
            )
        }

    def test_p1b_fixture_wrapper_is_missing_six_of_seven_clone_refs(self, fixture):
        refs = {_norm(name) for name in fixture["wrapper"]["external_names"]}
        missing = self._expected_wrapper_clones() - refs
        assert len(self._expected_wrapper_clones()) == 7
        # Only the CBS scorebug clone is present in P1b; FOX/TNF/SNF/MNF + both watermarks are missing.
        assert len(missing) == 6

    def test_current_plan_routes_all_five_scorebugs_and_two_watermarks_in_one_step(self, plan):
        _, steps = plan
        step = _route_step(steps)
        assert step["asset_key"] == "shared.scorehud_wrapper"
        assert step["dest_asset"] == "UI/Screen/InGame/ScoreHud/ScoreHudWrapper"
        cmd = step["command"]
        assert cmd[2] == NETWORK_CHANNEL_ASSET
        routed = {_norm(p) for p in cmd[3:10]}
        expected = self._expected_wrapper_clones()
        # The default manifest's CBS clone is the exact owned path; all seven are on the command.
        assert expected.issubset(routed)
        extra = step
        assert extra["channel"] == NETWORK_CHANNEL_ASSET
        assert extra["channel_values"] == {"stock": 0, "cbs": 1, "fox": 2, "tnf": 3, "snf": 4, "mnf": 5}
        assert extra["night_channel_raw_values"] == {"tnf": 93, "snf": 185, "mnf": 277}
        assert extra["holiday_night_precedence"] == "night_channel_first_then_away_conference"
        assert _norm(extra["scorebug_clones"]["cbs"]) == _norm(U1R_SCOREBUG_CLONES["cbs"])
        assert _norm(extra["scorebug_clones"]["fox"]) == _norm(U1R_SCOREBUG_CLONES["fox"])
        assert _norm(extra["scorebug_clones"]["tnf"]) == _norm(U1R_SCOREBUG_CLONES["tnf"])
        assert _norm(extra["scorebug_clones"]["snf"]) == _norm(U1R_SCOREBUG_CLONES["snf"])
        assert _norm(extra["scorebug_clones"]["mnf"]) == _norm(U1R_SCOREBUG_CLONES["mnf"])
        assert _norm(extra["watermark_clones"]["cbs"]) == _norm(U1R_WATERMARK_CLONES["cbs"])
        assert _norm(extra["watermark_clones"]["fox"]) == _norm(U1R_WATERMARK_CLONES["fox"])
        # Watermarks are validated but explicitly recorded as unrouted gaps (no dead nodes).
        assert extra["watermark_routing"] == {
            "routed": False,
            "gap_ids": [
                "cbs_watermark_scorehudwrapper_unrouted",
                "fox_watermark_scorehudwrapper_unrouted",
            ],
        }
        assert extra["scorebug_ordinary_slots"] == [
            "ScoreHudThursdayNightFootball",
            "ScoreHudSundayNightFootball",
            "ScoreHudMondayNightFootball",
        ]
        # U2/U3 read the channel; only this one route step owns the wrapper.
        wrapper_edits = [
            s for s in steps
            if s.get("verb") in ("presentation-network-route", "hud-conference-route")
            or (s.get("dest_asset") == "UI/Screen/InGame/ScoreHud/ScoreHudWrapper" and s.get("phase") != "readback")
        ]
        assert [s.get("verb") for s in wrapper_edits] == ["presentation-network-route"]
        assert not any(s.get("verb") == "hud-conference-route" for s in steps)


class TestU1RGraphWiring:
    """Audit-helium 14a97bc H1-H5/M1/M3 graph-level source assertions.

    The C# route bodies are parsed into node/edge calls so dead nodes, conflicting
    drivers, missing trigger flags and omitted scorebug slots fail here instead of
    passing a substring token check.
    """

    def test_wrapper_channel_writer_publish_graph(self):
        graph = _wrapper_graph()
        route = graph["route"]
        nodes = graph["nodes"]
        assert nodes.get("channelWriter") == "writerTemplate"
        # Channel writer template comes from the native read/write channel assets and is
        # fail-closed; the writer InputProperties list is explicitly [0].
        assert "GlobalCameraTrackInteger_Write" in route
        assert "GlobalCameraTrackInteger_Read" in route
        assert 'list(channelWriter, "InputProperties").Add(0);' in route
        assert "writerInputProperties.Count != 1 || (int)writerInputProperties[0] != 0" in route
        # Incoming property edge carries the resolved network integer (0..5) from the Int32
        # networkValueSelect into the channel writer pin 225375086.
        writer_edges = [
            p for p in graph["properties"]
            if p[2] == "channelWriter" and p[3] == "225375086"
        ]
        assert writer_edges == [["networkValueSelect", 'Pin("Out")', "channelWriter", "225375086"]]
        # networkValueSelect selects constants 0..5 (Default from confNetworkSelect; 3/4/5
        # from the night-only IntEntityData nodes), and confNetworkSelect selects 0/1/2.
        for node, value in (
            ("intStock", 0),
            ("intCbs", 1),
            ("intFox", 2),
            ("intTnf", 3),
            ("intSnf", 4),
            ("intMnf", 5),
        ):
            assert nodes.get(node) == "intTemplate"
            assert f'SdkSet({node}, "DefaultValue", {value});' in route
        assert 'property(intStock, 225375086, confNetworkSelect, Pin("Default"))' in route
        assert 'property(intCbs, 225375086, confNetworkSelect, Pin("Cbs"))' in route
        assert 'property(intFox, 225375086, confNetworkSelect, Pin("Fox"))' in route
        assert 'property(confNetworkSelect, Pin("Out"), networkValueSelect, Pin("Default"))' in route
        assert 'property(intTnf, 225375086, networkValueSelect, Pin("Tnf"))' in route
        assert 'property(intSnf, 225375086, networkValueSelect, Pin("Snf"))' in route
        assert 'property(intMnf, 225375086, networkValueSelect, Pin("Mnf"))' in route
        assert 'list(confNetworkSelect, "Inputs")' in route
        assert 'list(networkValueSelect, "Inputs")' in route
        assert route.count('"Default", "Tnf", "Snf", "Mnf"') == 2
        assert route.count('"Default", "Cbs", "Fox"') == 2
        # No dead wrapper SchematicChannelEntityData node (writer only; no wrapper reader).
        assert "var channelReader =" not in route
        assert "channel_writer" in route and ".Set(\"input_properties\", new[] { 0 })" in route
        assert "channelAsset.FileGuid.ToString()" in route and "channelEntry.Name" in route

    def test_wrapper_watermark_routing_is_explicit_gap_not_dead_node(self):
        graph = _wrapper_graph()
        route = graph["route"]
        assert "watermarkSelect" not in graph["nodes"]
        assert "var watermarkSelect" not in route
        assert "watermarkSelect =" not in route
        assert 'property(iface, cbsWmPin' not in route
        assert 'property(iface, foxWmPin' not in route
        assert '"watermark_routing"' in route and ".Set(\"routed\", false)" in route
        assert "cbs_watermark_scorehudwrapper_unrouted" in route
        assert "fox_watermark_scorehudwrapper_unrouted" in route

    def test_wrapper_night_switch_has_single_driver_and_compact_cases(self):
        graph = _wrapper_graph()
        route = graph["route"]
        assert "nightSwitch" in graph["nodes"]
        drivers = [
            p for p in graph["properties"]
            if p[2] == "nightSwitch" and "0x62da2189" in p[3]
        ]
        assert len(drivers) == 1
        assert drivers[0][0] == "iface" and drivers[0][1] == "channelPin"
        assert not any(
            p[0] == "confSplitter" and p[2] == "nightSwitch" for p in graph["properties"]
        )
        assert any(p[0] == "confSplitter" and p[2] == "confSwitch" for p in graph["properties"])
        assert 'foreach (var c in new[] { 93, 185, 277 }) list(nightSwitch, "Cases").Add(c);' in route
        assert "i <= 277" not in route
        night_events = [
            e for e in graph["events"] if e[0] == "nightSwitch"
        ]
        assert {(e[2], e[3]) for e in night_events} == {
            ('Pin("Default")', '"Default"'),
            ('Pin("Case 93")', '"Tnf"'),
            ('Pin("Case 185")', '"Snf"'),
            ('Pin("Case 277")', '"Mnf"'),
        }
        # Both the widget select and the integer value select are driven by nightSwitch.
        assert {e[1] for e in night_events} == {"networkSelect", "networkValueSelect"}
        assert len(night_events) == 8

    def test_wrapper_rewires_ordinary_night_scorebug_slots(self):
        graph = _wrapper_graph()
        route = graph["route"]
        for slot, pin in (
            ("ScoreHudThursdayNightFootball", "tnfPin"),
            ("ScoreHudSundayNightFootball", "snfPin"),
            ("ScoreHudMondayNightFootball", "mnfPin"),
        ):
            assert f'Pin("{slot}")' in route
            assert f'"{slot}"' in route
        # Each mainSelect slot binding is retargeted to the owned clone interface field.
        retargets = re.findall(r"retargetSlot\((\w+), (\w+)\);", route)
        assert retargets == [
            ("tnfSlotBinding", "tnfPin"),
            ("snfSlotBinding", "snfPin"),
            ("mnfSlotBinding", "mnfPin"),
        ]
        assert 'SdkSet(binding, "Source", new FrostySdk.Ebx.PointerRef(networkSelect));' in route
        assert 'SdkSet(binding, "SourceFieldId", Pin("Out"));' in route
        # No dead cbsPin/foxPin edges on the night networkSelect.
        assert not any(
            p[0] == "iface" and p[2] == "networkSelect" and p[1] in ("cbsPin", "foxPin")
            for p in graph["properties"]
        )
        assert 'property(iface, tnfPin, networkSelect, Pin("Tnf"))' in route
        assert 'property(iface, snfPin, networkSelect, Pin("Snf"))' in route
        assert 'property(iface, mnfPin, networkSelect, Pin("Mnf"))' in route
        assert 'property(iface, cbsPin, conferenceSelect, Pin("Cbs"))' in route
        assert 'property(iface, foxPin, conferenceSelect, Pin("Fox"))' in route

    def test_wrapper_every_added_select_is_live(self):
        graph = _wrapper_graph()
        route = graph["route"]
        nodes = graph["nodes"]
        selects = {"conferenceSelect", "networkSelect", "confNetworkSelect", "networkValueSelect"}
        assert all(nodes[n] == "mainSelect" for n in selects)
        assert selects == {n for n, t in nodes.items() if t == "mainSelect"}
        for node in selects:
            # incoming selection events
            assert any(e[1] == node for e in graph["events"]), node
        # outgoing property edges (networkSelect's outgoing is the rewritten standard binding)
        for node in ("conferenceSelect", "confNetworkSelect", "networkValueSelect"):
            assert any(p[0] == node for p in graph["properties"]), node
        assert 'SdkSet(binding, "Source", new FrostySdk.Ebx.PointerRef(networkSelect));' in route
        # Every added node is either a source/target of an edge or a validated template node.
        dead = []
        for node in nodes:
            used_prop = any(node in (p[0], p[2]) for p in graph["properties"])
            used_event = any(node in (e[0], e[1]) for e in graph["events"])
            if node in ("networkSelect", "channelWriter", "intStock", "intCbs", "intFox",
                        "intTnf", "intSnf", "intMnf", "confSplitter", "confSwitch",
                        "nightSwitch", "conferenceSelect", "confNetworkSelect",
                        "networkValueSelect"):
                assert used_prop or used_event, f"dead node {node}"
            elif not (used_prop or used_event):
                dead.append(node)
        assert dead == []

    def test_wrapper_fails_closed_and_validates_clone_types_interfaces(self):
        route = _wrapper_graph()["route"]
        assert 've.Type != "RimeWidgetBlueprint"' in route
        assert "routed scorebug clone must be a RimeWidgetBlueprint" in route
        assert "watermark clone must be a RimeWidgetBlueprint" in route
        assert "!vaPins.SequenceEqual(srcPins)" in route
        assert "!vaPins.SequenceEqual(vanillaWmPins)" in route
        assert "missing GlobalCameraTrackInteger_Read" in route
        assert "missing channel field 225375086" in route
        assert "missing GlobalCameraTrackInteger_Write" in route
        assert "if (readerEntryCheck != null" not in route
        assert "MuMatchChannelStartup" in route and 'Pin("MuMatchChannelStartup")' in route

    def test_banner_router_chooser_pin_templates_triggers_and_live_nodes(self):
        graph = _banner_graph()
        route = graph["route"]
        nodes = graph["nodes"]
        # M3: chooser path pinned before boot/allow-list; native RimeWidgetChooser field
        # template; native 23-object baseline; reader template from GlobalCameraTrackInteger_Read.
        pin_check = route.index('string.Equals(chooserName, "Presentation/Banners/RimeBannerWidgetChooser", StringComparison.OrdinalIgnoreCase)')
        assert pin_check < route.index("RequireAllowedOriginalIdentity(chooserName")
        assert route.index("RequireAllowedOriginalIdentity(chooserName") < route.index("Boot.Start()")
        assert "bn.Count != 23" in route
        assert "GlobalCameraTrackInteger_Read" in route
        assert "bn[23]" not in route
        assert "711744953" not in route
        assert "(int)Boot.Member(f, \"Id\") == -2068193729" in route
        assert "global/RimeBannerWidgetChooser" not in route
        # H5: channelSwitch triggers on start and property change; handles 0..5.
        assert 'SdkSet(channelSwitch, "TriggerOnStart", true);' in route
        assert 'SdkSet(channelSwitch, "TriggerOnPropertyChange", true);' in route
        assert 'foreach (var c in new[] { 0, 1, 2, 3, 4, 5 }) list(channelSwitch, "Cases").Add(c);' in route
        assert 'for (int i = 0; i <= 5; i++)' in route
        assert 'i == 1 ? "Cbs" : "Default"' in route
        # Reader is wired into the channel switch on pin 0x62da2189; all added select nodes
        # have a Default/Native input, incoming selection events and outgoing property edges.
        assert nodes.get("reader") == "readerTemplate"
        assert ["reader", "225375086", "channelSwitch", "unchecked((int)0x62da2189)"] in graph["bind"]
        assert {"byType", "finalSelect"} == {
            n for n, t in nodes.items() if t == "selectTemplate"
        }
        assert any(e[0] == "channelSwitch" and e[2] == "finalSelect" for e in graph["events"])
        assert any(e[0] == "bannerSwitch" and e[2] == "byType" for e in graph["events"])
        assert ["byType", 'Pin("Out")', "finalSelect", 'Pin("Cbs")'] in graph["bind"]
        assert 'SdkSet(originalEdge, "Source", new FrostySdk.Ebx.PointerRef(finalSelect));' in route
        assert 'SdkSet(originalEdge, "SourceFieldId", Pin("Out"));' in route
        by_type_block = route[route.index("var byType = addNode"):route.index("var finalSelect = addNode")]
        final_block = route[route.index("var finalSelect = addNode"):route.index("var bannerSwitch = addNode")]
        assert '"Native"' in by_type_block
        assert '"Default"' in final_block
        # H5: compactSelect dead node is gone; compact clones are explicit gaps.
        assert "var compactSelect" not in route
        assert nodes == {
            "reader": "readerTemplate",
            "byType": "selectTemplate",
            "finalSelect": "selectTemplate",
            "bannerSwitch": "enumSwitchTemplate",
            "channelSwitch": "intSwitchTemplate",
        }
        assert '"compact_routing"' in route and ".Set(\"routed\", false)" in route
        assert "snf_compact_gamescoresmallbanner_chooser_unrouted" in route
        assert "tnf_compact_gamescoresmallbanner_chooser_unrouted" in route
        # No dead SchematicChannelEntityData node in the chooser: the only one is the reader
        # and it has an outgoing property connection to channelSwitch.
        channel_nodes = [n for n, t in nodes.items() if t == "readerTemplate"]
        assert channel_nodes == ["reader"]
        assert any(p[0] == "reader" for p in graph["bind"])


class TestU1RFallback:
    """Plan test 3: wrapper still holds vanilla ScoreHud_MH and the vanilla watermark."""

    def test_fixture_keeps_fallback_but_has_no_routed_clones(self, fixture):
        refs = {_norm(name) for name in fixture["wrapper"]["external_names"]}
        assert _norm(U1R_VANILLA_FALLBACK["scorebug"]) in refs
        assert _norm(U1R_VANILLA_FALLBACK["watermark"]) in refs
        routed = {_norm(p) for p in (*U1R_SCOREBUG_CLONES.values(), *U1R_WATERMARK_CLONES.values())}
        assert not routed.issubset(refs)

    def test_current_route_preserves_both_vanilla_fallbacks(self, plan):
        _, steps = plan
        extra = _route_step(steps)
        fallback = {_norm(p) for p in extra["vanilla_fallback"].values()}
        assert fallback == {
            _norm(U1R_VANILLA_FALLBACK["scorebug"]),
            _norm(U1R_VANILLA_FALLBACK["watermark"]),
        }
        clone_paths = {
            _norm(p)
            for p in (
                *U1R_SCOREBUG_CLONES.values(),
                *U1R_WATERMARK_CLONES.values(),
            )
        }
        assert fallback.isdisjoint(clone_paths)
        src = MMC_CS.read_text(encoding="utf-8")
        route = src[src.index("static JObj PresentationNetworkRoute"): src.index("static JObj BannerRoute")]
        assert "NetworkBugWatermarkBannerWidget_MH" in route
        assert "ScoreHud_MH" in route
        # Vanilla fallback GUIDs are neither replaced nor dropped: the route step never names
        # the vanilla paths as clone destinations.
        for path in extra["scorebug_clones"].values():
            assert _norm(path) != _norm(U1R_VANILLA_FALLBACK["scorebug"])
        for path in extra["watermark_clones"].values():
            assert _norm(path) != _norm(U1R_VANILLA_FALLBACK["watermark"])


class TestU1RCbsBannerOffsets:
    """Plan test 4: the four CBS banner widgets get the exact offsets (P1b has none)."""

    EXPECTED = {
        "mu/presentation/cbs/banners/genericnflnameplatewidget_mh": (220, -220),
        "mu/presentation/cbs/banners/mvpbannerwidget_mh": (220, -220),
        "mu/presentation/cbs/banners/playerbannerwidget_mh": (220, -220),
        "mu/presentation/cbs/banners/playerrecordbrokenbannerwidget_mh": (-225, 225),
    }

    def test_fixture_has_no_offsets(self, fixture):
        assert fixture["cbs_banner_offsets"] == {}
        assert U1R_CBS_BANNER_OFFSETS == self.EXPECTED

    def test_current_plan_applies_exact_offsets_per_widget(self, plan):
        _, steps = plan
        parse: dict[str, dict[str, str]] = {}
        for step in steps:
            if step.get("phase") != "banner_offset":
                continue
            assert step["verb"] == "ebx-set"
            cmd = step["command"]
            widget = _norm(cmd[2])
            field = cmd[3].rsplit(".", 1)[-1]
            assert cmd[3] == f"Object.Layers[0].Elements[0].VerticalLayout.{field}"
            parse.setdefault(widget, {})[field] = cmd[4]
        assert set(parse) == set(self.EXPECTED)
        for widget, (start, end) in self.EXPECTED.items():
            assert parse[widget] == {"OffsetStart": str(start), "OffsetEnd": str(end)}
        assert sum(1 for s in steps if s.get("phase") == "banner_offset") == 8

    def test_banner_route_step_covers_four_cbs_clones_six_cases_and_compacts(self, plan):
        _, steps = plan
        step = _banner_step(steps)
        cmd = step["command"]
        assert cmd[2] == NETWORK_CHANNEL_ASSET
        assert cmd[3] == "Presentation/Banners/RimeBannerWidgetChooser"
        assert {_norm(p) for p in cmd[4].split(",")} == {_norm(p) for p in U1R_CBS_BANNER_CLONES}
        pairs = dict(p.split("=", 1) for p in cmd[5].split(",") if "=" in p)
        assert len(pairs) == 4  # SNF/TNF 3 compact widgets + cloned SNF EndOfQuarterBanner
        assert step["banner_cases"] == {
            "GenericNFLNameplate": "Nameplate",
            "MVP": "Mvp",
            "PlayerCoachBanner": "Player",
            "Player Record Broken": "Record",
        }
        assert step["compact_routing"] == {
            "routed": False,
            "gap_ids": [
                "snf_compact_gamescoresmallbanner_chooser_unrouted",
                "snf_compact_playerbanner_chooser_unrouted",
                "tnf_compact_gamescoresmallbanner_chooser_unrouted",
            ],
        }
        src = MMC_CS.read_text(encoding="utf-8")
        route = src[src.index("static JObj BannerRoute"):]
        assert "typeMapping.Count != 6" in route
        assert "compactPairsCsv" in route


class TestU1RConsumerCoverage:
    """Plan test 5: every clone has a named consumer or a gap row (no silent pass)."""

    def test_fixture_has_no_consumer_or_gap_coverage(self, fixture):
        assert fixture["consumer_map"] == {}
        assert fixture["gap_rows"] == []
        target = _norm(U1R_SCOREBUG_CLONES["fox"])
        assert target not in fixture["consumer_map"]
        assert not any(g.get("asset") == target for g in fixture["gap_rows"])

    def test_current_plan_covers_every_routing_clone_and_names_required_gaps(self, plan):
        specs, steps = plan
        inv = routing_clone_inventory(specs, steps)
        consumer_map = inv["consumer_map"]
        gap_rows = inv["gap_rows"]
        assert inv["complete"] is True
        # Every routing clone in scope is named by a consumer or an explicit gap row.
        scope = [
            s for s in specs
            if s.kind in ("ebx_clone", "texture_clone", "texture_import")
            and s.asset_class != "font_style"
            and s.network in ("cbs", "fox", "tnf", "snf", "mnf")
        ]
        assert scope
        for spec in scope:
            dest = _norm(spec.dest_asset)
            assert dest in consumer_map or any(
                _norm(g.get("asset", "")) == dest or g.get("spec_key") == spec.key
                for g in gap_rows
            ), spec.key
        # Named consumers cover the wired U1R table (five scorebugs, four CBS banners,
        # consumer clones except the EndOfQuarterBanner whose chooser parent is a curated gap).
        for path in (
            *U1R_SCOREBUG_CLONES.values(),
            *U1R_CBS_BANNER_CLONES,
            *(
                p
                for key, p in U1R_CONSUMER_CLONES.items()
                if key != "snf_consumer_endofquarterbanner_sn"
            ),
        ):
            assert _norm(path) in consumer_map, path
        assert _norm(U1R_CONSUMER_CLONES["snf_consumer_endofquarterbanner_sn"]) in {
            _norm(g.get("asset", "")) for g in gap_rows
        }
        # Watermark widget clones are validated but explicit unrouted gaps, not dead nodes.
        for path in U1R_WATERMARK_CLONES.values():
            assert _norm(path) not in consumer_map, path
        watermarks_readback = _route_step(steps)
        assert watermarks_readback["watermark_routing"]["routed"] is False
        banner_step = _banner_step(steps)
        assert banner_step["compact_routing"]["routed"] is False
        # Required explicit gaps from the plan are present (no silent pass).
        gap_ids = {row["id"] for row in gap_rows}
        gap_specs = {row["spec_key"] for row in gap_rows if row.get("spec_key")}
        for spec_key in (
            "cbs.hud_selective.cloned.scorehud_playclock_mh_cbs",
            "cbs.hud_selective.cloned.scorehud_timeout_widget_mh_cbs",
            "tnf.scorebug.scorehud_quarterandclock_tn_primevideo",
            "snf.scorebug.scorehud_quarterandclock_sn_nbc",
            "cbs.omission.bottomlineticker_cbs",
            "snf.consumer.endofquarterbanner_sn",
            "shared.prg_sizzle_flow_p",
            "cbs.watermark.widget",
            "fox.watermark.widget",
            "snf.compact.gamescoresmallbannerwidget_sn",
            "snf.compact.playerbannerwidget_sn",
            "tnf.compact.gamescoresmallbannerwidget_tn",
        ):
            assert spec_key in gap_specs, spec_key
        assert {
            "holiday_night_channel_senders_not_in_merged_sizzle_flow",
            "ticker_wrapper_consumer_unproven",
            "cbs_fox_corners_and_remaining_branding",
            "cbs_watermark_scorehudwrapper_unrouted",
            "fox_watermark_scorehudwrapper_unrouted",
            "snf_compact_gamescoresmallbanner_chooser_unrouted",
            "snf_compact_playerbanner_chooser_unrouted",
            "tnf_compact_gamescoresmallbanner_chooser_unrouted",
        }.issubset(gap_ids)
        # Curated gaps are exactly the declared tuple plus generated per-clone rows.
        assert {row["id"] for row in U1R_ROUTING_GAPS}.issubset(gap_ids)

    def test_merged_sizzle_flow_has_no_v025_sender_branches(self):
        # The retained merged prg_sizzle_flow_p is PRG_Sizzle_Flow_p, not the v0.25 sender
        # prg_custom_intros_p; decode the IBX1 string table (not just a byte substring) and
        # assert the gap row states this instead of pretending holiday nights receive
        # channel values 93/185/277 from the approved flow.
        merged = ROOT / "tests/fixtures/dynamic_presentation/merged_primetime_candidate.bin"
        data = merged.read_bytes()
        assert data[:4] == b"IBX1"
        names, end = pmc.read_string_table(data)
        assert len(names) == 121
        assert end == 2343
        assert names[2] == "PRG_Sizzle_Flow_p"
        assert not any("prg_custom_intros_p" in name.lower() for name in names)
        tokens = pmc.scan_tokens(data, end)
        assert not any("prg_custom_intros_p" in token.lower() for token in tokens)
        gap = next(g for g in U1R_ROUTING_GAPS if g["id"] == "holiday_night_channel_senders_not_in_merged_sizzle_flow")
        assert "prg_custom_intros_p" in gap["reason"]
        assert "prg_sizzle_flow_p" in gap["reason"]


class TestU1RRoutingTable:
    """Plan test 6: routing table including unknown ID and holiday-night cases."""

    EXPECTED = {
        "halloween_tnf_car_gb": ("tnf", 93, 3),
        "thanksgiving_mnf_car_tb": ("mnf", 277, 5),
        "thanksgiving_snf_ne_lac": ("snf", 185, 4),
        "thanksgiving_afternoon_chi_det": ("fox", 1, 2),
        "ordinary_afc_away": ("cbs", 1, 1),
        "ordinary_nfc_away": ("fox", 1, 2),
        "unknown_id": ("stock", 1, 0),
        "missing_id": ("stock", None, 0),
    }

    def test_fixture_has_no_routing_table(self, fixture):
        assert fixture["routing_table"] is None

    def test_current_routing_table_and_holiday_precedence(self, plan):
        specs, _ = plan
        table = routing_table_rows()
        by_case = {row["case"]: row for row in table}
        assert set(by_case) == set(self.EXPECTED)
        for case, (network, raw, value) in self.EXPECTED.items():
            row = by_case[case]
            assert row["network"] == network
            assert row["match_channel"] == raw
            assert row["channel_value"] == value
            assert row["channel_value"] == NETWORK_CHANNEL_VALUES[network]
        # Routing function explicitly honors night precedence before away conference.
        assert route_network(93, 9) == "tnf"       # AFC-away TNF still TNF
        assert route_network(185, 9) == "snf"
        assert route_network(277, 9) == "mnf"
        assert route_network(1, 9) == "cbs"        # AFC away afternoon -> CBS
        assert route_network(1, 7) == "fox"        # NFC away afternoon -> FOX
        assert route_network(1, 0) == "stock"      # unknown ID -> stock
        assert route_network(1, 99) == "stock"
        assert route_network(1, None) == "stock"
        assert route_network(None, None) == "stock"
        summary = routing_summary(specs)
        assert summary["routing_table"] == table
        assert summary["channel"] == NETWORK_CHANNEL_ASSET
        assert summary["channel_values"] == NETWORK_CHANNEL_VALUES


class TestU1RAllowListHarness:
    """M-6187 N1 / M-6194 allow-list checks and harness wiring for the U1R verbs."""

    def test_m6194_used_paths_in_allow_list_qa_and_not_unused(self, plan, tmp_path):
        specs, steps = plan
        allow = allow_list_paths(specs)
        assert len(allow) == 45  # 17 D35 + 25 Build 1B media + 3 M-6194 used
        assert len(original_identity_overwrites(specs)) == 17
        assert len(in_place_media_overwrites(specs)) == 25
        exact = exact_path_overwrites(specs)
        assert {row["file"] for row in exact} == set(U1R_EXACT_PATH_OVERWRITES)
        assert len(exact) == 3
        for path in U1R_EXACT_PATH_OVERWRITES:
            assert _norm(path) in allow
        # BottomlineTickerWrapper is only approved if ticker is routed; it is an explicit gap.
        assert "content/ui/bottomlineticker/bottomlinetickerwrapper" not in allow
        # U2/U3 approved paths not used by this build stay off the emitted allow-list.
        assert _norm("Presentation/Banners/RimeBannerWidgetChooser") in allow
        for unused in (
            "content/FMV/high_movies_brt",
            "content/broadcastgraphics/mograph/L3_PreGame_Matchup_MH/L3_PreGame_MatchUp_MH_Widget",
        ):
            assert _norm(unused) not in allow
        path, rows = pb_build.write_original_identity_allow_list(specs, tmp_path / "b")
        assert len(rows) == 17
        written_paths = [
            line.strip() for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.startswith("#")
        ]
        assert written_paths == allow
        # Every write-capable routing step names the exact allow-list file.
        for step in steps:
            if step.get("verb") in (
                "presentation-network-route",
                "banner-route",
                "res-clone",
                "ebx-clone",
                "texture-clone",
                "import-res",
                "import-cas",
                "import-texture",
            ):
                assert "--allow-original-file" in step["command"], step
        route = _route_step(steps)
        assert route["exact_path_overwrites"] == ["UI/Screen/InGame/ScoreHud/ScoreHudWrapper"]
        banner = _banner_step(steps)
        assert banner["exact_path_overwrites"] == ["Presentation/Banners/RimeBannerWidgetChooser"]
        assert banner["asset_key"] == "shared.rimebannerwidgetchooser"

    def test_missing_u1r_clone_fails_closed_on_default_manifest(self, tmp_path):
        # L1: a missing FOX/TNF/SNF/MNF/watermark clone is refused instead of routing the
        # CBS scorebug in its place.
        specs = generate_default_manifest()
        missing_dest = _norm(U1R_SCOREBUG_CLONES["fox"])
        reduced = [s for s in specs if _norm(s.dest_asset) != missing_dest]
        assert len(reduced) == len(specs) - 1
        with pytest.raises(pb_build.BuildError, match="U1R routing clone missing from manifest"):
            pb_build.plan_build(reduced, tmp_path / "missing-clone")

    def test_write_qa_csv_marks_the_three_exact_path_rows(self, tmp_path):
        specs = generate_default_manifest()
        exact_rows = exact_path_overwrites(specs)
        steps = [
            {
                "verb": "presentation-network-route",
                "status": "ok",
                "dest_asset": "UI/Screen/InGame/ScoreHud/ScoreHudWrapper",
                "result": {
                    "original_identity_overwrite": True,
                    "exact_path_overwrites": ["UI/Screen/InGame/ScoreHud/ScoreHudWrapper"],
                },
            },
            {
                "verb": "banner-route",
                "status": "ok",
                "dest_asset": "Presentation/Banners/RimeBannerWidgetChooser",
                "result": {
                    "original_identity_overwrite": True,
                    "exact_path_overwrites": ["Presentation/Banners/RimeBannerWidgetChooser"],
                },
            },
            {
                "verb": "res-clone",
                "status": "ok",
                "dest_asset": "mu/presentation/cbs/fonts/x",
                "result": {
                    "original_identity_overwrite": False,
                    "exact_path_overwrites": ["global/rime/rimefontconfig"],
                },
            },
        ]
        qa = Path(pb_build.write_qa_csv(exact_rows, steps, tmp_path))
        lines = qa.read_text(encoding="utf-8").splitlines()
        assert len(lines) == 4  # header + 3 exact rows
        for line in lines[1:]:
            assert line.endswith(",written"), line
        # Without the exact_path_overwrites report every exact row stays deferred.
        qa2 = Path(pb_build.write_qa_csv(exact_rows, [], tmp_path / "deferred"))
        assert all(line.endswith(",deferred") for line in qa2.read_text(encoding="utf-8").splitlines()[1:])

    def test_csharp_allow_list_checks_before_boot_for_both_verbs(self):
        src = MMC_CS.read_text(encoding="utf-8")
        hud = src[src.index("static JObj HudConferenceRoute"): src.index("static JObj PresentationNetworkRoute")]
        assert 'RequireAllowedOriginalIdentity("UI/Screen/InGame/ScoreHud/ScoreHudWrapper", "hud-conference-route")' in hud
        assert hud.index("RequireAllowedOriginalIdentity") < hud.index("Boot.Start()")
        clone = src[src.index("static JObj CloneWithResource"): src.index("static Guid MapIdentity")]
        assert 'RequireAllowedOriginalIdentity("global/rime/rimefontconfig", "res-clone --register-font")' in clone
        assert clone.index("RequireAllowedOriginalIdentity") < clone.index("Boot.Start()")
        route = src[src.index("static JObj PresentationNetworkRoute"): src.index("static JObj BannerRoute")]
        assert 'RequireAllowedOriginalIdentity("UI/Screen/InGame/ScoreHud/ScoreHudWrapper", "presentation-network-route")' in route
        assert route.index("RequireAllowedOriginalIdentity") < route.index("Boot.Start()")
        banner = src[src.index("static JObj BannerRoute"):]
        assert 'RequireAllowedOriginalIdentity(chooserName, "banner-route")' in banner
        assert banner.index("RequireAllowedOriginalIdentity") < banner.index("Boot.Start()")
        assert 'RequireAllowedOriginalIdentity' in src[src.index("internal static void RequireAllowedOriginalIdentity"): src.index("internal static void RequireAllowedOriginalIdentity") + 500]
        # Usage and Dispatch expose the two U1R verbs.
        assert 'case "presentation-network-route":' in src
        assert 'case "banner-route":' in src
        assert "presentation-network-route <project.fbproject>" in src
        assert "banner-route <project.fbproject>" in src
        # harness.py converts the project path at positional slot 1 for both verbs.
        hsrc = HARNESS_PY.read_text(encoding="utf-8")
        assert '"presentation-network-route": (1,)' in hsrc
        assert '"banner-route": (1,)' in hsrc
        assert mod_harness.PATH_ARGS["presentation-network-route"] == (1,)
        assert mod_harness.PATH_ARGS["banner-route"] == (1,)
