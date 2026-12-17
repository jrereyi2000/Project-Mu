"""Offline tests for the recovery policy registry and budgets (plan U3 / §2.4)."""
from __future__ import annotations

import json

import pytest

from tools.madden_pilot import recovery
from tools.madden_pilot.observe import HeaderRead, Observation


def _obs(**overrides):
    fields = dict(step=1, frame_id="r:1:abc", screen="HUB_WEEKLY",
                  header=HeaderRead(2026, 3, "WEEK", "proved", 255, False, "ocr"))
    fields.update(overrides)
    return Observation(**fields)


def _ids(policies):
    return [p.id for p in policies]


def test_registry_is_closed_and_well_formed():
    assert recovery.IDS == (
        "settle_region", "wait_expected", "known_unknown_wait", "refocus",
        "occlusion_audit", "modal_interrupt", "launch_recover", "game_restart",
        "handback_evidence", "catalog_propose")
    assert set(recovery.POLICIES) == set(recovery.IDS)
    for policy_id in recovery.IDS:
        policy = recovery.by_id(policy_id)
        assert policy.id == policy_id
        assert policy.effect in recovery.EFFECTS
        assert isinstance(policy.max_per_run, int) and isinstance(policy.max_per_screen, int)
        assert policy.cooldown_s >= 0
        assert isinstance(policy.tool, str) and policy.tool
        json.dumps(policy.as_dict())
    with pytest.raises(KeyError):
        recovery.by_id("press_any_key")


def test_default_budgets_and_model_allowed_subset():
    assert recovery.FALLBACK_MODEL_POLICIES == (
        "settle_region", "wait_expected", "occlusion_audit", "handback_evidence")
    assert recovery.by_id("game_restart").max_per_run == 0
    assert recovery.by_id("handback_evidence").effect == "stop"
    assert recovery.by_id("occlusion_audit").effect == "read"
    assert recovery.by_id("modal_interrupt").effect == "key"
    assert recovery.by_id("modal_interrupt").params["keep"] == recovery.BACK_RECOVERY_KEEP == 2
    for policy_id in recovery.FALLBACK_MODEL_POLICIES:
        assert recovery.model_allowed(policy_id) is True
    assert recovery.model_allowed("modal_interrupt") is False
    assert recovery.model_allowed("modal_interrupt", catalogued_modal=True) is True
    for policy_id in ("launch_recover", "game_restart", "catalog_propose", "refocus",
                      "known_unknown_wait"):
        assert recovery.model_allowed(policy_id) is False
    assert recovery.policy_for_model_choice("settle_region").id == "settle_region"
    assert recovery.policy_for_model_choice("modal_interrupt") is None
    assert recovery.policy_for_model_choice("modal_interrupt", catalogued_modal=True).id == \
        "modal_interrupt"


def test_budget_run_screen_cooldown_and_snapshot():
    budget = recovery.RecoveryBudget()
    ok, why = budget.allowed("settle_region", "UNKNOWN", now=10.0)
    assert ok is True and why == "ok"
    budget.spend("settle_region", "UNKNOWN", now=10.0)
    # cooldown 1.0 s
    assert budget.allowed("settle_region", "UNKNOWN", now=10.5) == (False, "cooldown")
    assert budget.allowed("settle_region", "UNKNOWN", now=11.0)[0] is True
    # per-screen budget (max 4)
    for i in range(3):
        budget.spend("settle_region", "UNKNOWN", now=20.0 + i)
    assert budget.allowed("settle_region", "UNKNOWN", now=30.0) == (False, "run_budget_exhausted")
    # another screen still has its own screen budget for a policy with room per run
    b2 = recovery.RecoveryBudget()
    b2.spend("refocus", "MAIN_MENU", now=1.0)
    assert b2.allowed("refocus", "MAIN_MENU", now=1.0) == (False, "screen_budget_exhausted")
    assert b2.allowed("refocus", "HUB_WEEKLY", now=1.0)[0] is True
    assert b2.allowed("game_restart", "UNKNOWN", now=1.0) == (False, "disabled")
    assert b2.allowed("nope", None, now=1.0)[0] is False
    snap = b2.snapshot()
    json.dumps(snap)
    assert snap["used"]["refocus"] == 1
    assert snap["limits"]["game_restart"]["max_per_run"] == 0
    with pytest.raises(KeyError):
        b2.spend("nope", None, now=1.0)


def test_applicable_dim_unproven_header_offers_settle():
    obs = _obs(screen="UNKNOWN",
               header=HeaderRead(2028, None, "WEEK", "unproven", 123, True, "ocr"))
    ids = _ids(recovery.applicable(obs, {}))
    assert ids[0] == "settle_region"
    assert ids[-1] == "handback_evidence"
    # handback_evidence is always last, even with no trigger.
    assert _ids(recovery.applicable(_obs(), {})) == ["handback_evidence"]


def test_applicable_unknown_and_known_unknown_wait():
    obs = _obs(screen="UNKNOWN", known_unknown="MADDEN_LOAD_ART",
               header=HeaderRead(None, None, None, "none", None, False, "none"))
    assert "settle_region" not in _ids(recovery.applicable(obs, {}))
    ids = _ids(recovery.applicable(obs, {"unknown_policy": "wait"}))
    assert "known_unknown_wait" in ids
    assert "handback_evidence" in ids
    ids_entry = _ids(recovery.applicable(obs, {"unknown_entry": {"policy": "wait"}}))
    assert "known_unknown_wait" in ids_entry
    assert "known_unknown_wait" not in _ids(recovery.applicable(obs, {"unknown_policy": "handback"}))


def test_applicable_expectation_mismatch_and_cover_and_focus():
    obs = _obs(screen="UNKNOWN", expected=("HUB_WEEKLY", "HUB_GAMEDAY"))
    assert "wait_expected" in _ids(recovery.applicable(obs, {}))
    assert "wait_expected" not in _ids(recovery.applicable(_obs(screen="HUB_WEEKLY",
                                                               expected=("HUB_WEEKLY",)), {}))
    cover_obs = _obs(cover={"title": "Terminal", "fraction": 1.0},
                     partial_covers=({"title": "Console", "overlap_fraction": 0.1},))
    ids = _ids(recovery.applicable(cover_obs, {}))
    assert "occlusion_audit" in ids
    assert "settle_region" not in ids          # never settle over a covered frame
    focus_obs = _obs()
    assert "refocus" in _ids(recovery.applicable(focus_obs, {"foreground_owner": "WindowsTerminal.exe"}))
    assert "refocus" not in _ids(recovery.applicable(focus_obs, {"foreground_owner": "Madden NFL 27"}))
    assert "refocus" in _ids(recovery.applicable(focus_obs, {"minimized": True}))


def test_applicable_modals_launch_game_restart_catalog_propose():
    for screen in ("PROGRESSION_WARNING", "FRANCHISE_PATCHING_SUCCESS", "ADVANCE_MENU"):
        ids = _ids(recovery.applicable(_obs(screen=screen), {}))
        assert "modal_interrupt" in ids
    # A covered frame never offers a modal key press.
    assert "modal_interrupt" not in _ids(recovery.applicable(
        _obs(screen="ACCOUNT_ERROR", cover={"fraction": 1.0}), {}))
    for state in ({"launch_state": "MANAGER_EXITED"}, {"launch_blocked": True}):
        assert "launch_recover" in _ids(recovery.applicable(_obs(), state))
    assert "game_restart" in _ids(recovery.applicable(_obs(), {"game_crashed": True}))
    novel = _obs(screen="UNKNOWN", header=HeaderRead(None, None, None, "none", None, False, "none"))
    assert "catalog_propose" in _ids(recovery.applicable(novel, {"offline": True}))
    assert "catalog_propose" not in _ids(recovery.applicable(novel, {}))


def test_applicable_accepts_dict_observation():
    obs = {"screen": "HUB_WEEKLY", "header": {"proof": "unproven", "dim": True},
           "known_unknown": None, "cover": None, "partial_covers": ()}
    ids = _ids(recovery.applicable(obs, {}))
    assert "settle_region" in ids and ids[-1] == "handback_evidence"


def test_exhausted_budget_falls_back_to_handback():
    budget = recovery.RecoveryBudget()
    obs = _obs(screen="UNKNOWN", header=HeaderRead(2028, None, "WEEK", "unproven", 123, True, "ocr"))
    assert budget.allowed("settle_region", obs.screen, now=1.0)[0]
    for index in range(4):
        budget.spend("settle_region", obs.screen, now=10.0 * index)
    ok, why = budget.allowed("settle_region", obs.screen, now=100.0)
    assert ok is False and why == "run_budget_exhausted"
    # The terminal policy is what the supervisor falls back to and it is still available.
    assert budget.allowed("handback_evidence", obs.screen, now=100.0)[0] is True
    assert "handback_evidence" in _ids(recovery.applicable(obs, {}))
