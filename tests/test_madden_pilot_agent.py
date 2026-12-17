"""Offline fake-driver tests for the tool gateway and supervisor (plan U5 / §2.6 / §4)."""
from __future__ import annotations

import copy
import json
from collections import deque
from pathlib import Path

import pytest

from tools.madden_pilot import agent, jobs, navigate, recovery, screens, trace, vlm_schema
from tools.madden_pilot.agent import Supervisor, ToolGateway, agent_mode
from tools.madden_pilot.navigate import Forbidden, Stuck
from tools.madden_pilot.vlm_schema import VLMAdapter

CATALOG = {
    "screens": {
        "HUB_WEEKLY": {"all": ["HUB WEEKLY"], "highlight": "border",
                       "options": ["ADVANCE WEEK"]},
        "HUB_GAMEDAY": {"all": ["HUB GAMEDAY"]},
        "MAIN_MENU": {"all": ["MAIN MENU"], "forbidden_keys": ["up"]},
        "PROGRESSION_WARNING": {"all": ["PROGRESSION WARNING"], "confirm_ok": ["OK"]},
    },
    "unknowns": {"BLANK_FRAME": {"blank": True, "reason": "blank", "policy": "handback"}},
}


def FakeFrame(screen):
    from tools.madden_pilot.screens import Frame
    if screen and screen != "UNKNOWN":
        text = screen.replace("_", " ")
        words = [{"text": text, "box": [10, 10, 100, 20], "line": 0}]
        lines = [text]
    else:
        words = [{"text": "nothing", "box": [10, 10, 100, 20], "line": 0}]
        lines = ["nothing"]
    frame = Frame(None, words, lines, [1920, 1080])
    frame.png = None
    frame.size = [1920, 1080]
    frame.timing_ms = {"look": 1.0}
    frame.hash = "abcdef0123456789"
    return frame


class FakeDriver:
    def __init__(self, windows=None, click_ok=True):
        self.windows = windows or []
        self.click_ok = click_ok
        self.calls = []

    def call(self, cmd):
        self.calls.append(list(cmd))
        if cmd and cmd[0] == "windows":
            return {"ok": True, "windows": self.windows}
        if cmd and cmd[0] == "click":
            return {"ok": self.click_ok, "clicked": self.click_ok}
        return {"ok": False}


class FakePilot:
    def __init__(self, tmp_path, screens=None, *, covered=None, confirm_error=None,
                 windows=None):
        self.catalog = CATALOG
        self.run_dir = tmp_path / "run"
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.title = "Madden NFL 27"
        self.driver = FakeDriver(windows=windows)
        self.step = 0
        self.screen = None
        self.frame = None
        self.last_png = None
        self.last_digest = "abcdef0123456789"
        self.expected = ()
        self.calls = []
        self.screens = deque(screens or [])
        self.covered_result = covered
        self.confirm_error = confirm_error
        self.highlight_reader = None

    def spec(self, screen=None):
        return self.catalog.get("screens", {}).get(screen or self.screen, {})

    def covered(self):
        return self.covered_result

    def look(self, fresh=False):
        self.calls.append(("look", bool(fresh)))
        self.step += 1
        if self.screens:
            self.screen = self.screens.popleft()
        if self.screen is None:
            self.screen = "UNKNOWN"
        self.frame = FakeFrame(self.screen)
        return self.frame, self.screen

    def press(self, key, **kwargs):
        self.calls.append(("press", key, kwargs))
        return None

    def confirm_on(self, screen, label, **kwargs):
        self.calls.append(("confirm_on", screen, label, kwargs))
        if self.confirm_error is not None:
            raise self.confirm_error
        return True

    def dismiss(self, screen=None):
        self.calls.append(("dismiss", screen))
        return None

    def goto(self, target, **kwargs):
        self.calls.append(("goto", target, kwargs))
        self.screen = target
        self.frame = FakeFrame(target)
        return self.frame

    def highlighted(self, frame=None, screen=None, labels=None):
        return "ADVANCE WEEK"


def make_vlm(answer, *, tmp_path=None, trace_writer=None, **kwargs):
    calls = {"n": 0}

    def call_fn(q, png, crops, timeout):
        calls["n"] += 1
        if isinstance(answer, Exception):
            raise answer
        text = answer(q) if callable(answer) else json.dumps(answer)
        return text, 0.25, "ollama:test", {"input_tokens": 50, "output_tokens": 10}

    adapter = VLMAdapter(trace_writer, backend="ollama:test", call_fn=call_fn, env={}, **kwargs)
    adapter.test_calls = calls
    return adapter


PROPOSAL = {
    "screen": "HUB_WEEKLY", "novel": {"summary": "hub", "kind": "hub", "hazards": []},
    "confidence": 0.95, "options": [], "selected": None, "recovery": "settle_region",
    "reason": "header band visible", "evidence": ["ocr"],
}


def gateway_and_supervisor(tmp_path, pilot, *, answer=PROPOSAL, mode="shadow", state=None,
                           vlm_kwargs=None, **gateway_kwargs):
    writer = trace.TraceWriter(pilot.run_dir)
    vlm = make_vlm(answer, trace_writer=writer, **(vlm_kwargs or {}))
    gateway = ToolGateway(pilot, writer, vlm=vlm, mode=mode, **gateway_kwargs)
    supervisor = Supervisor(gateway, state=state or {}, trace=writer, mode=mode)
    return gateway, supervisor, writer, vlm


def trace_rows(writer):
    return [json.loads(line) for line in writer.path.read_text(encoding="utf-8").splitlines()]


# --------------------------------------------------------------------------- flags
def test_agent_mode_defaults_off_and_validates():
    assert agent_mode({}) == "off"
    assert agent_mode({"MU_PILOT_AGENT": "shadow"}) == "shadow"
    assert agent_mode({"MU_PILOT_AGENT": "fallback"}) == "fallback"
    assert agent_mode({"MU_PILOT_AGENT": "bogus"}) == "off"


# --------------------------------------------------------------------------- deterministic path
def test_deterministic_known_screen_path_makes_zero_model_calls(tmp_path):
    pilot = FakePilot(tmp_path, screens=["HUB_WEEKLY", "HUB_GAMEDAY"])
    state = {"next_action": {"tool": "confirm",
                             "args": {"screen": "HUB_WEEKLY", "label": "ADVANCE WEEK"},
                             "expected": ["HUB_GAMEDAY"]}}
    gateway, supervisor, writer, vlm = gateway_and_supervisor(
        tmp_path, pilot, mode="fallback", state=state)
    result = supervisor.step()
    assert vlm.test_calls["n"] == 0
    assert result.ok is True
    assert result.decision["kind"] == "tool" and result.decision["source"] == "deterministic"
    assert ("confirm_on", "HUB_WEEKLY", "ADVANCE WEEK") in [c[:3] for c in pilot.calls]
    assert result.observation is not None
    assert result.observation.screen == "HUB_GAMEDAY"
    kinds = [row["kind"] for row in trace_rows(writer)]
    assert "decision" in kinds and "action" in kinds and "expectation" in kinds
    assert "model_call" not in kinds
    action_row = next(row for row in trace_rows(writer) if row["kind"] == "action")
    assert action_row["data"]["decision"] == "deterministic"
    assert action_row["data"]["expected"] == ["HUB_GAMEDAY"]


def test_deterministic_policy_callable_runs_before_model(tmp_path):
    pilot = FakePilot(tmp_path, screens=["HUB_WEEKLY"])
    state = {"deterministic_policy": lambda obs, st: {"tool": "observe", "args": {}}}
    gateway, supervisor, writer, vlm = gateway_and_supervisor(
        tmp_path, pilot, mode="shadow", state=state)
    result = supervisor.step()
    assert result.ok and result.decision["tool"] == "observe"
    assert vlm.test_calls["n"] == 0


# --------------------------------------------------------------------------- model paths
def test_unknown_calls_vlm_once_and_shadow_never_acts(tmp_path):
    pilot = FakePilot(tmp_path, screens=["UNKNOWN"])
    gateway, supervisor, writer, vlm = gateway_and_supervisor(
        tmp_path, pilot, mode="shadow", state={"fresh_observe": True})
    result = supervisor.step()
    assert vlm.test_calls["n"] == 1
    assert result.decision["kind"] == "shadow_proposal"
    assert result.decision["acted"] is False
    assert result.proposal is not None and result.proposal.screen == "HUB_WEEKLY"
    # Shadow logs the proposal and never presses or confirms.
    assert not any(call[0] in ("press", "confirm_on", "dismiss", "goto") for call in pilot.calls)
    assert gateway.last_observation.model is not None
    rows = trace_rows(writer)
    assert any(row["kind"] == "model_call" for row in rows)
    # proposal recorded on the observation event
    obs_rows = [row for row in rows if row["kind"] == "observation" and row["data"].get("model")]
    assert obs_rows and obs_rows[-1]["data"]["model"]["screen"] == "HUB_WEEKLY"


def test_fallback_settle_region_is_bounded_and_spends_budget(tmp_path):
    pilot = FakePilot(tmp_path, screens=["UNKNOWN"])
    gateway, supervisor, writer, vlm = gateway_and_supervisor(
        tmp_path, pilot, mode="fallback", state={"fresh_observe": True})
    result = supervisor.step()
    assert vlm.test_calls["n"] == 1
    assert result.decision["kind"] == "recovery"
    assert result.decision["policy_id"] == "settle_region"
    assert result.action is not None and result.action.ok
    assert not any(call[0] in ("press", "confirm_on", "dismiss", "goto") for call in pilot.calls)
    snap = gateway.recovery_budget.snapshot()
    assert snap["used"]["settle_region"] == 1
    assert any(row["kind"] == "recovery" and row["data"]["policy_id"] == "settle_region"
               for row in trace_rows(writer))


def test_fallback_occlusion_audit_reads_windows_no_press(tmp_path):
    pilot = FakePilot(tmp_path, screens=["UNKNOWN"])
    windows = [
        {"title": "MmcHarness.exe", "exe": "MmcHarness.exe", "pid": 300,
         "rect": [300, 100, 250, 600], "style": "0x0", "exstyle": "0x0", "minimized": False},
        {"title": "Madden NFL 27", "exe": "Madden27.exe", "pid": 100,
         "rect": [0, 0, 1920, 1080], "style": "0x0", "exstyle": "0x0", "minimized": False},
    ]
    pilot.driver = FakeDriver(windows=windows)
    answer = dict(PROPOSAL, recovery="occlusion_audit")
    gateway, supervisor, writer, vlm = gateway_and_supervisor(
        tmp_path, pilot, answer=answer, mode="fallback", state={"fresh_observe": True})
    result = supervisor.step()
    assert result.decision["policy_id"] == "occlusion_audit"
    assert result.action is not None and result.action.ok
    assert result.action.data["windows"] == windows
    assert not any(call[0] in ("press", "confirm_on", "dismiss", "goto") for call in pilot.calls)


def test_fallback_handback_writes_evidence_and_blocks_later_actions(tmp_path):
    pilot = FakePilot(tmp_path, screens=["UNKNOWN"])
    answer = dict(PROPOSAL, recovery="handback_evidence", screen=None)
    gateway, supervisor, writer, vlm = gateway_and_supervisor(
        tmp_path, pilot, answer=answer, mode="fallback", state={"fresh_observe": True})
    result = supervisor.step()
    assert result.done is True
    assert result.decision["policy_id"] == "handback_evidence"
    payload = json.loads((pilot.run_dir / "handback.json").read_text())
    assert payload["reason"] and payload["next"]
    assert gateway.finished is True
    # No action after handback, including confirm.
    later = gateway.confirm("HUB_WEEKLY", "ADVANCE WEEK")
    assert later.ok is False and "run_finished" in later.error
    assert not any(call[0] == "confirm_on" for call in pilot.calls)
    assert any(row["kind"] == "handback" for row in trace_rows(writer))


def test_fallback_model_screen_candidate_accepted_only_high_confidence(tmp_path):
    pilot = FakePilot(tmp_path, screens=["UNKNOWN"])
    answer = dict(PROPOSAL, recovery=None, confidence=0.95)
    gateway, supervisor, writer, vlm = gateway_and_supervisor(
        tmp_path, pilot, answer=answer, mode="fallback", state={"fresh_observe": True})
    result = supervisor.step()
    assert result.decision["kind"] == "model_screen_candidate"
    assert result.decision["accepted"] is True
    assert supervisor.state["accepted_screen"] == "HUB_WEEKLY"
    assert not any(call[0] in ("press", "confirm_on") for call in pilot.calls)

    pilot2 = FakePilot(tmp_path / "b", screens=["UNKNOWN"])
    low = dict(PROPOSAL, recovery=None, confidence=0.4)
    gateway2, supervisor2, writer2, vlm2 = gateway_and_supervisor(
        tmp_path / "b", pilot2, answer=low, mode="fallback", state={"fresh_observe": True})
    result2 = supervisor2.step()
    assert result2.decision["kind"] == "handback"
    assert not any(call[0] in ("press", "confirm_on") for call in pilot2.calls)


def test_fallback_model_screen_candidate_can_navigate_only_through_goto(tmp_path):
    pilot = FakePilot(tmp_path, screens=["UNKNOWN"])
    answer = dict(PROPOSAL, recovery=None, confidence=0.95)
    gateway, supervisor, writer, vlm = gateway_and_supervisor(
        tmp_path, pilot, answer=answer, mode="fallback",
        state={"fresh_observe": True, "navigate_to_candidate": True})
    result = supervisor.step()
    assert result.decision["kind"] == "model_screen_candidate"
    assert ("goto", "HUB_WEEKLY", {}) in pilot.calls
    assert not any(call[0] == "press" for call in pilot.calls)


def test_model_allowed_subset_blocks_modal_on_unknown_and_catalogued_non_back_modal(tmp_path):
    # UNKNOWN + modal_interrupt proposal is not allowed (not catalogued modal) -> handback.
    pilot = FakePilot(tmp_path, screens=["UNKNOWN"])
    answer = dict(PROPOSAL, screen=None, recovery="modal_interrupt", confidence=0.9)
    gateway, supervisor, writer, vlm = gateway_and_supervisor(
        tmp_path, pilot, answer=answer, mode="fallback", state={"fresh_observe": True})
    result = supervisor.step()
    assert result.decision["kind"] == "handback"
    assert not any(call[0] == "press" for call in pilot.calls)

    # Real catalog PROGRESSION_WARNING has no Back recovery exit: every proposal spelling
    # (null, a wrong screen, or the matching modal) gets zero presses.
    real_catalog = screens.load_catalog()
    for idx, proposal_screen in enumerate((None, "MAIN_MENU", "PROGRESSION_WARNING")):
        base = tmp_path / f"p{idx}"
        pilot2 = FakePilot(base, screens=["PROGRESSION_WARNING"])
        pilot2.catalog = real_catalog
        answer2 = dict(PROPOSAL, screen=proposal_screen, recovery="modal_interrupt",
                       confidence=0.91)
        gateway2, supervisor2, writer2, vlm2 = gateway_and_supervisor(
            base, pilot2, answer=answer2, mode="fallback",
            state={"fresh_observe": True, "expected": ["HUB_WEEKLY"]})
        result2 = supervisor2.step()
        assert result2.decision["kind"] in ("handback", "model_screen_candidate")
        assert not any(call[0] in ("press", "dismiss", "confirm_on", "goto")
                       for call in pilot2.calls), proposal_screen
        assert gateway2.recovery_budget.snapshot()["used"].get("modal_interrupt", 0) == 0


def _real_pilot(tmp_path, screen, *, catalog=None):
    """A real navigate.Pilot with a scripted look/recording press seam (real guards kept)."""
    cat = catalog or screens.load_catalog()
    pilot = navigate.Pilot(cat, tmp_path / "realrun", driver=FakeDriver(),
                           sleep=lambda s: None, clock=lambda: 0.0)
    pilot.screen = screen
    pilot.frame = FakeFrame(screen)
    pilot.presses = []

    def press(key, **kwargs):
        pilot.presses.append((key, kwargs))
        if kwargs.get("_confirm"):
            pilot._back_cleared = True
            pilot._back_cleared_on = pilot.screen

    def look(fresh=False):
        pilot.step += 1
        return pilot.frame, pilot.screen

    pilot.press = press
    pilot.look = look
    return pilot


def test_valid_catalogued_back_goes_through_pilot_back_recover_and_updates_both_ledgers(
        tmp_path):
    cat = copy.deepcopy(screens.load_catalog())
    cat["screens"]["ADVANCE_MENU"]["back_to"] = "HUB_WEEKLY"
    pilot = _real_pilot(tmp_path, "ADVANCE_MENU", catalog=cat)
    answer = dict(PROPOSAL, screen="ADVANCE_MENU", recovery="modal_interrupt", confidence=0.95)
    gateway, supervisor, writer, vlm = gateway_and_supervisor(
        tmp_path, pilot, answer=answer, mode="fallback",
        state={"fresh_observe": True, "expected": ["HUB_WEEKLY"]})
    result = supervisor.step()
    assert result.decision["kind"] == "recovery"
    assert result.decision["policy_id"] == "modal_interrupt"
    assert pilot.presses == [("back", {})]
    assert pilot.back_recoveries and pilot.back_recoveries[0]["from"] == "ADVANCE_MENU"
    assert pilot._back_recovered == {"ADVANCE_MENU"}
    assert pilot._back_to_pending == "HUB_WEEKLY"
    assert gateway.recovery_budget.snapshot()["used"]["modal_interrupt"] == 1
    # A second spend is refused by both ledgers with no second key.
    again = gateway.back(from_screen="ADVANCE_MENU")
    assert again.ok is False
    assert pilot.presses == [("back", {})]
    assert gateway.recovery_budget.snapshot()["used"]["modal_interrupt"] == 1

    # Even with a fresh gateway ledger, the pilot's own exhausted ledger refuses Back.
    pilot2 = _real_pilot(tmp_path / "b", "ADVANCE_MENU", catalog=cat)
    pilot2._back_recovered = {"ADVANCE_MENU"}
    pilot2.back_recoveries = [{"from": "ADVANCE_MENU", "why": "prior", "at": 0.0}]
    g2, s2, w2, v2 = gateway_and_supervisor(tmp_path / "b", pilot2, mode="off")
    assert g2.observe().ok
    refused = g2.back(from_screen=None)
    assert refused.ok is False and refused.guard["guard"] == "back_recovery_refused"
    assert pilot2.presses == []
    assert g2.recovery_budget.snapshot()["used"].get("modal_interrupt", 0) == 0


def test_back_refused_before_pilot_on_mismatch_no_back_recovery_covered_and_stale(tmp_path):
    cat = copy.deepcopy(screens.load_catalog())
    for label, setup in (
            ("no_back_recovery", lambda p: p.catalog["screens"]["ADVANCE_MENU"].__setitem__(
                "no_back_recovery", True)),
    ):
        pilot = _real_pilot(tmp_path / label, "ADVANCE_MENU", catalog=copy.deepcopy(cat))
        setup(pilot)
        g, s, w, v = gateway_and_supervisor(tmp_path / label, pilot, mode="off")
        assert g.observe().ok
        refused = g.back(from_screen="ADVANCE_MENU")
        assert refused.ok is False
        assert refused.guard["guard"] == "no_back_recovery"
        assert pilot.presses == []
        assert g.recovery_budget.snapshot()["used"].get("modal_interrupt", 0) == 0

    # Mismatched/absent proposal screen never reaches Back in fallback.
    pilot = _real_pilot(tmp_path / "mismatch", "ADVANCE_MENU", catalog=cat)
    answer = dict(PROPOSAL, screen=None, recovery="modal_interrupt", confidence=0.95)
    g, s, w, v = gateway_and_supervisor(tmp_path / "mismatch", pilot, answer=answer,
                                        mode="fallback",
                                        state={"fresh_observe": True,
                                               "expected": ["HUB_WEEKLY"]})
    res = s.step()
    assert res.decision["kind"] == "handback"
    assert pilot.presses == []

    # Covered frame and stale observation refuse Back with zero presses.
    pilot_c = _real_pilot(tmp_path / "cover", "ADVANCE_MENU", catalog=cat)
    pilot_c.covered = lambda: {"title": "Terminal", "exe": "WindowsTerminal.exe",
                               "fraction": 1.0, "rect": [0, 0, 1920, 1080],
                               "game_rect": [0, 0, 1920, 1080]}
    g_c, s_c, w_c, v_c = gateway_and_supervisor(tmp_path / "cover", pilot_c, mode="off")
    assert g_c.observe().ok
    covered = g_c.back(from_screen="ADVANCE_MENU")
    assert covered.ok is False and covered.guard["guard"] == "covered_frame"
    assert pilot_c.presses == []

    pilot_s = _real_pilot(tmp_path / "stale", "ADVANCE_MENU", catalog=cat)
    g_s, s_s, w_s, v_s = gateway_and_supervisor(tmp_path / "stale", pilot_s, mode="off")
    assert g_s.observe().ok
    pilot_s.screen = "HUB_WEEKLY"
    stale = g_s.back(from_screen="ADVANCE_MENU")
    assert stale.ok is False and "stale_observation" in stale.error
    assert pilot_s.presses == []


def test_budget_exhaustion_behaves_as_off_no_press(tmp_path):
    pilot = FakePilot(tmp_path, screens=["UNKNOWN"])
    gateway, supervisor, writer, vlm = gateway_and_supervisor(
        tmp_path, pilot, mode="fallback", state={"fresh_observe": True},
        vlm_kwargs={"budget_usd": 0.0})
    result = supervisor.step()
    assert vlm.test_calls["n"] == 0
    assert result.decision["kind"] == "handback"
    assert not any(call[0] in ("press", "confirm_on") for call in pilot.calls)
    rows = trace_rows(writer)
    skip = [row for row in rows if row["kind"] == "model_call"]
    assert skip and "budget_exhausted" in skip[-1]["data"].get("error", "")


def test_off_mode_never_calls_model(tmp_path):
    pilot = FakePilot(tmp_path, screens=["UNKNOWN"])
    gateway, supervisor, writer, vlm = gateway_and_supervisor(
        tmp_path, pilot, mode="off", state={"fresh_observe": True})
    result = supervisor.step()
    assert vlm.test_calls["n"] == 0
    assert result.decision["kind"] == "no_action"
    assert not any(row["kind"] == "model_call" for row in trace_rows(writer))


# --------------------------------------------------------------------------- guard delegation
def test_confirm_delegates_to_pilot_confirm_on_and_refuses_disallowed(tmp_path):
    pilot = FakePilot(tmp_path, screens=["HUB_WEEKLY"],
                      confirm_error=Forbidden("label isn't an allowed confirm"))
    gateway, supervisor, writer, vlm = gateway_and_supervisor(tmp_path, pilot, mode="off")
    obs = gateway.observe()
    assert obs.ok
    result = gateway.confirm("HUB_WEEKLY", "DELETE SAVE")
    assert result.ok is False
    assert "allowed confirm" in result.error
    assert result.guard["stop"] == "Forbidden"
    assert any(call[0] == "confirm_on" and call[2] == "DELETE SAVE" for call in pilot.calls)
    # highlight guard failure is also a typed refusal, never a press
    pilot.confirm_error = Stuck("highlight on HUB_WEEKLY is None, not 'ADVANCE WEEK'")
    result2 = gateway.confirm("HUB_WEEKLY", "ADVANCE WEEK")
    assert result2.ok is False and "highlight" in result2.error
    assert not any(call[0] == "press" for call in pilot.calls)


def test_confirm_refuses_stale_observation(tmp_path):
    pilot = FakePilot(tmp_path, screens=["HUB_WEEKLY"])
    gateway, supervisor, writer, vlm = gateway_and_supervisor(tmp_path, pilot, mode="off")
    assert gateway.observe().ok
    pilot.screen = "MAIN_MENU"                # the screen changed since the observation
    result = gateway.confirm("HUB_WEEKLY", "ADVANCE WEEK")
    assert result.ok is False
    assert "stale_observation" in result.error
    assert not any(call[0] == "confirm_on" for call in pilot.calls)


def test_supervisor_refuses_raw_key_and_coordinate_tools(tmp_path):
    for action in (
        {"tool": "key", "args": {"name": "space"}},
        {"tool": "press", "args": {"key": "select"}},
        {"tool": "click", "args": {"x": 100, "y": 200}},
        {"tool": "move", "args": {"direction": "space"}},
        {"tool": "confirm", "args": {"screen": "HUB_WEEKLY", "label": "ADVANCE WEEK", "x": 1}},
    ):
        pilot = FakePilot(tmp_path / str(abs(hash(json.dumps(action))) % 10000),
                          screens=["HUB_WEEKLY"])
        gateway, supervisor, writer, vlm = gateway_and_supervisor(
            tmp_path / str(abs(hash(json.dumps(action))) % 10000), pilot, mode="off",
            state={"fresh_observe": True, "next_action": action})
        result = supervisor.step()
        assert result.ok is False, action
        assert result.action.guard["guard"] in ("raw_input_refused", "bad_direction")
        assert "press" not in [call[0] for call in pilot.calls]
        assert "confirm_on" not in [call[0] for call in pilot.calls]


def test_forbidden_and_cover_stops_never_call_model(tmp_path):
    pilot = FakePilot(tmp_path, screens=["UNKNOWN"])
    gateway, supervisor, writer, vlm = gateway_and_supervisor(
        tmp_path, pilot, mode="fallback", state={"fresh_observe": True, "forbidden": True})
    result = supervisor.step()
    assert vlm.test_calls["n"] == 0
    assert result.decision["kind"] == "handback"
    assert result.action.data["handback"]["evidence"]["suppressed"] == "forbidden_or_safety_refusal"

    pilot2 = FakePilot(tmp_path / "cover", screens=["UNKNOWN"],
                       covered={"title": "Terminal", "exe": "WindowsTerminal.exe", "pid": 9,
                                "fraction": 1.0, "rect": [0, 0, 1920, 1080],
                                "game_rect": [0, 0, 1920, 1080]})
    gateway2, supervisor2, writer2, vlm2 = gateway_and_supervisor(
        tmp_path / "cover", pilot2, mode="fallback", state={"fresh_observe": True})
    result2 = supervisor2.step()
    assert vlm2.test_calls["n"] == 0
    assert result2.decision["kind"] == "handback"
    assert result2.action.data["handback"]["evidence"]["suppressed"] == "covered_frame"


def test_move_and_dismiss_use_guard_paths(tmp_path):
    pilot = FakePilot(tmp_path, screens=["MAIN_MENU"])
    gateway, supervisor, writer, vlm = gateway_and_supervisor(tmp_path, pilot, mode="off")
    assert gateway.observe().ok
    refused = gateway.move("up")             # MAIN_MENU forbids up
    assert refused.ok is False and refused.guard["guard"] == "forbidden_key"
    ok = gateway.move("down")
    assert ok.ok and ("press", "down", {"times": 1}) in pilot.calls
    bad = gateway.move("space")
    assert bad.ok is False and bad.guard["guard"] == "bad_direction"


def test_gateway_read_save_refuses_disallowed_and_click_ea_splash_off_by_default(tmp_path, monkeypatch):
    monkeypatch.delenv("MU_PILOT_OFFLINE_CONTINUE", raising=False)
    monkeypatch.delenv("MU_BOX", raising=False)
    pilot = FakePilot(tmp_path, screens=["MAIN_MENU"])
    gateway, supervisor, writer, vlm = gateway_and_supervisor(tmp_path, pilot, mode="off")
    refused = gateway.read_save("CAREER-MUBASE")
    assert refused.ok is False and "CAREER-MUBASE" in refused.error
    refused2 = gateway.read_save("OTHER-SAVE")
    assert refused2.ok is False and refused2.guard["guard"] == "save_name_refusal"
    click = gateway.click_ea_splash("Continue with local data", ["Continue"])
    assert click.ok is False and click.guard["guard"] == "offline_continue_disabled"
    assert not any(call[0] == "click" for call in pilot.driver.calls)


# --------------------------------------------------------------------------- run_until
def test_run_until_steps_until_predicate_and_state_is_json_serialisable(tmp_path):
    pilot = FakePilot(tmp_path, screens=["HUB_WEEKLY", "HUB_GAMEDAY"])
    state = {"plan": [
        {"tool": "move", "args": {"direction": "down"}},
        {"tool": "confirm", "args": {"screen": "HUB_GAMEDAY", "label": "ADVANCE WEEK"}},
    ]}
    gateway, supervisor, writer, vlm = gateway_and_supervisor(
        tmp_path, pilot, mode="off", state=state)
    result = supervisor.run_until(lambda obs: obs is not None and obs.screen == "HUB_GAMEDAY",
                                  max_steps=5)
    assert result.predicate_met is True
    assert result.observation.screen == "HUB_GAMEDAY"
    json.dumps(supervisor.state)
    assert pilot.step >= 1
    assert any(call[0] == "press" and call[1] == "down" for call in pilot.calls)


def test_wait_until_timeout_and_screen_in(tmp_path):
    pilot = FakePilot(tmp_path, screens=["HUB_WEEKLY", "HUB_GAMEDAY"])
    gateway, supervisor, writer, vlm = gateway_and_supervisor(tmp_path, pilot, mode="off")
    ok = gateway.wait_until(timeout_s=1.0, screens=["HUB_GAMEDAY"])
    assert ok.ok and ok.observation.screen == "HUB_GAMEDAY"
    timeout = gateway.wait_until(timeout_s=0.0, screens=["MAIN_MENU"])
    assert timeout.ok is False and "timeout" in timeout.error


# --------------------------------------------------------------------------- dismissal guards
def test_dismiss_refuses_unknown_save_default_covered_forbidden_and_stale(tmp_path):
    # UNKNOWN: zero keys.
    pilot_u = _real_pilot(tmp_path / "u", "UNKNOWN")
    g_u, s_u, w_u, v_u = gateway_and_supervisor(tmp_path / "u", pilot_u, mode="off")
    assert g_u.observe().ok
    assert g_u.dismiss().ok is False
    assert pilot_u.presses == []

    # PLAYER_EDIT_EXIT's default is SAVE CHANGES (not a dismiss exit): zero keys.
    pilot_p = _real_pilot(tmp_path / "p", "PLAYER_EDIT_EXIT")
    g_p, s_p, w_p, v_p = gateway_and_supervisor(tmp_path / "p", pilot_p, mode="off")
    assert g_p.observe().ok
    refused = g_p.dismiss()
    assert refused.ok is False and refused.guard["guard"] == "dismiss_refused"
    assert pilot_p.presses == []

    # Covered frame: zero keys.
    pilot_c = _real_pilot(tmp_path / "c", "ACCOUNT_ERROR")
    pilot_c.covered = lambda: {"title": "Terminal", "exe": "WindowsTerminal.exe",
                               "fraction": 1.0, "rect": [0, 0, 1920, 1080],
                               "game_rect": [0, 0, 1920, 1080]}
    g_c, s_c, w_c, v_c = gateway_and_supervisor(tmp_path / "c", pilot_c, mode="off")
    assert g_c.observe().ok
    assert g_c.dismiss().ok is False
    assert pilot_c.presses == []

    # Forbidden/safety refusal in planned input: zero keys.
    pilot_f = _real_pilot(tmp_path / "f", "ACCOUNT_ERROR")
    for flag in ("forbidden", "safety_refusal"):
        g_f, s_f, w_f, v_f = gateway_and_supervisor(
            tmp_path / "f", pilot_f, mode="off",
            state={"fresh_observe": True, "next_action": {"tool": "dismiss"}, flag: True})
        res = s_f.step()
        assert res.ok is False and res.decision["kind"] == "action_refused"
        assert pilot_f.presses == []

    # Stale observation: pilot changed screen after the read: zero keys.
    pilot_s = _real_pilot(tmp_path / "s", "ACCOUNT_ERROR")
    g_s, s_s, w_s, v_s = gateway_and_supervisor(tmp_path / "s", pilot_s, mode="off")
    assert g_s.observe().ok
    pilot_s.screen = "MAIN_MENU"
    stale = g_s.dismiss()
    assert stale.ok is False and "stale_observation" in stale.error
    assert pilot_s.presses == []

    # No current observation: zero keys.
    pilot_n = _real_pilot(tmp_path / "n", "ACCOUNT_ERROR")
    g_n, s_n, w_n, v_n = gateway_and_supervisor(tmp_path / "n", pilot_n, mode="off")
    assert g_n.dismiss().ok is False
    assert pilot_n.presses == []


def test_one_permitted_dismiss_uses_real_pilot_dismiss_on_account_error(tmp_path):
    pilot = _real_pilot(tmp_path, "ACCOUNT_ERROR")
    gateway, supervisor, writer, vlm = gateway_and_supervisor(tmp_path, pilot, mode="off")
    assert gateway.observe().ok
    result = gateway.dismiss()
    assert result.ok is True
    assert len(pilot.presses) == 1
    key, kwargs = pilot.presses[0]
    assert key == pilot.key_name("select")
    assert kwargs.get("_confirm") is True


def test_failed_post_look_is_a_failed_guard_and_sends_no_further_input(tmp_path):
    pilot = FakePilot(tmp_path, screens=["MAIN_MENU"])
    gateway, supervisor, writer, vlm = gateway_and_supervisor(
        tmp_path, pilot, mode="off",
        state={"plan": [{"tool": "move", "args": {"direction": "right"}}] * 2})
    assert gateway.observe().ok

    def fail(**kwargs):
        raise Forbidden("postlook failed")

    pilot.look = fail
    result = supervisor.run_until(None, max_steps=2)
    assert result.ok is False
    assert result.action is not None and result.action.ok is False
    assert result.action.guard["guard"] == "post_action_observation_failed"
    assert gateway.last_observation is None
    right_presses = [c for c in pilot.calls if c[0] == "press" and c[1] == "right"]
    assert len(right_presses) == 1


# --------------------------------------------------------------------------- model dispatch guards
def _model_action_source(kind):
    if kind == "next_action":
        return {"next_action": {"tool": "vlm_describe"}}
    if kind == "plan":
        return {"plan": [{"tool": "vlm_describe"}]}
    return {"deterministic_policy": lambda obs, st: {"tool": "vlm_describe"}}


def _model_bypass_case(tmp_path, kind, scenario):
    base = tmp_path / f"{kind}-{scenario}"
    if scenario == "off":
        pilot = FakePilot(base, screens=["UNKNOWN"])
        kwargs = dict(mode="off", state={"fresh_observe": True, **_model_action_source(kind)})
    elif scenario in ("forbidden", "safety_refusal"):
        pilot = FakePilot(base, screens=["UNKNOWN"])
        kwargs = dict(mode="shadow",
                      state={"fresh_observe": True, scenario: True,
                             **_model_action_source(kind)})
    elif scenario == "cover":
        pilot = FakePilot(base, screens=["UNKNOWN"],
                          covered={"title": "cover", "exe": "x", "pid": 1, "fraction": 1.0,
                                   "rect": [0, 0, 1, 1], "game_rect": [0, 0, 1, 1]})
        kwargs = dict(mode="fallback",
                      state={"fresh_observe": True, **_model_action_source(kind)})
    elif scenario == "game":
        pilot = FakePilot(base, screens=["GAME_PLAY_CALL"])
        kwargs = dict(mode="fallback",
                      state={"fresh_observe": True, **_model_action_source(kind)})
    elif scenario == "known":
        pilot = FakePilot(base, screens=["HUB_WEEKLY"])
        kwargs = dict(mode="fallback",
                      state={"fresh_observe": True, **_model_action_source(kind)})
    elif scenario == "terminal":
        pilot = FakePilot(base, screens=["UNKNOWN"])
        kwargs = dict(mode="shadow",
                      state={"fresh_observe": True, **_model_action_source(kind)})
    else:
        raise AssertionError(scenario)
    gateway, supervisor, writer, vlm = gateway_and_supervisor(base, pilot, **kwargs)
    if scenario == "terminal":
        assert gateway.finish().ok
    return pilot, gateway, supervisor, vlm


@pytest.mark.parametrize("kind", ("deterministic_policy", "next_action", "plan"))
@pytest.mark.parametrize("scenario", ("off", "forbidden", "safety_refusal", "cover", "game",
                                      "known", "terminal"))
def test_explicit_model_action_sources_never_bypass_mode_or_suppression(tmp_path, kind, scenario):
    pilot, gateway, supervisor, vlm = _model_bypass_case(tmp_path, kind, scenario)
    if scenario == "terminal":
        result = gateway.vlm_describe()
    else:
        result = supervisor.step()
    assert vlm.test_calls["n"] == 0
    assert result.ok is False


@pytest.mark.parametrize("scenario", ("off", "forbidden", "safety_refusal", "cover", "game",
                                      "known", "terminal"))
def test_direct_gateway_vlm_describe_honors_all_suppression_gates(tmp_path, scenario):
    if scenario == "off":
        pilot = FakePilot(tmp_path, screens=["UNKNOWN"])
        gateway, supervisor, writer, vlm = gateway_and_supervisor(tmp_path, pilot, mode="off")
    elif scenario in ("forbidden", "safety_refusal"):
        pilot = FakePilot(tmp_path, screens=["UNKNOWN"])
        gateway, supervisor, writer, vlm = gateway_and_supervisor(
            tmp_path, pilot, mode="shadow", state={scenario: True})
    elif scenario == "cover":
        pilot = FakePilot(tmp_path, screens=["UNKNOWN"],
                          covered={"title": "cover", "exe": "x", "pid": 1, "fraction": 1.0,
                                   "rect": [0, 0, 1, 1], "game_rect": [0, 0, 1, 1]})
        gateway, supervisor, writer, vlm = gateway_and_supervisor(tmp_path, pilot, mode="fallback")
    elif scenario == "game":
        pilot = FakePilot(tmp_path, screens=["GAME_PLAY_CALL"])
        gateway, supervisor, writer, vlm = gateway_and_supervisor(tmp_path, pilot, mode="fallback")
    elif scenario == "known":
        pilot = FakePilot(tmp_path, screens=["HUB_WEEKLY"])
        gateway, supervisor, writer, vlm = gateway_and_supervisor(tmp_path, pilot, mode="fallback")
    else:
        pilot = FakePilot(tmp_path, screens=["UNKNOWN"])
        gateway, supervisor, writer, vlm = gateway_and_supervisor(tmp_path, pilot, mode="shadow")
    assert gateway.observe().ok
    if scenario == "terminal":
        assert gateway.finish().ok
    result = gateway.vlm_describe()
    assert result.ok is False
    assert vlm.test_calls["n"] == 0


def test_serialized_state_mode_cannot_elevate_off_gateway(tmp_path):
    pilot = FakePilot(tmp_path, screens=["UNKNOWN"])
    gateway, supervisor, writer, vlm = gateway_and_supervisor(
        tmp_path, pilot, mode="off", state={"fresh_observe": True, "mode": "fallback"})
    result = supervisor.step()
    assert supervisor.mode == "off"
    assert result.ok is True
    assert vlm.test_calls["n"] == 0


def test_permitted_uncertain_shadow_call_still_makes_one_call_and_no_action(tmp_path):
    pilot = FakePilot(tmp_path, screens=["UNKNOWN"])
    gateway, supervisor, writer, vlm = gateway_and_supervisor(
        tmp_path, pilot, mode="shadow", state={"fresh_observe": True})
    result = supervisor.step()
    assert result.decision["kind"] == "shadow_proposal"
    assert vlm.test_calls["n"] == 1
    assert not any(call[0] in ("press", "confirm_on", "dismiss", "goto") for call in pilot.calls)
