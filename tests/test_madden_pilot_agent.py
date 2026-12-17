"""Offline fake-driver tests for the tool gateway and supervisor (plan U5 / §2.6 / §4)."""
from __future__ import annotations

import json
from collections import deque
from pathlib import Path

import pytest

from tools.madden_pilot import agent, jobs, recovery, trace, vlm_schema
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


def test_model_allowed_subset_blocks_modal_on_unknown_and_allows_on_catalogued(tmp_path):
    # UNKNOWN + modal_interrupt proposal is not allowed (not catalogued modal) -> handback.
    pilot = FakePilot(tmp_path, screens=["UNKNOWN"])
    answer = dict(PROPOSAL, screen=None, recovery="modal_interrupt", confidence=0.9)
    gateway, supervisor, writer, vlm = gateway_and_supervisor(
        tmp_path, pilot, answer=answer, mode="fallback", state={"fresh_observe": True})
    result = supervisor.step()
    assert result.decision["kind"] == "handback"
    assert not any(call[0] == "press" for call in pilot.calls)

    # Catalogued modal + expected mismatch -> model may propose modal_interrupt; gateway re-validates.
    pilot2 = FakePilot(tmp_path / "b", screens=["PROGRESSION_WARNING"])
    answer2 = dict(PROPOSAL, screen="PROGRESSION_WARNING", recovery="modal_interrupt",
                   confidence=0.9)
    gateway2, supervisor2, writer2, vlm2 = gateway_and_supervisor(
        tmp_path / "b", pilot2, answer=answer2, mode="fallback",
        state={"fresh_observe": True, "expected": ["HUB_WEEKLY"]})
    result2 = supervisor2.step()
    assert result2.decision["kind"] == "recovery"
    assert result2.decision["policy_id"] == "modal_interrupt"
    assert ("press", "back", {}) in pilot2.calls
    assert gateway2.recovery_budget.snapshot()["used"]["modal_interrupt"] == 1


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
