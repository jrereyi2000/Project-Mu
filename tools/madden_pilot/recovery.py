"""Bounded recovery policy registry for the agentic Madden pilot (PILOT_AGENTIC_PLAN §2.4).

Recovery is a registered policy with a closed id set, an effect class, a tool name from the
agent's gateway vocabulary and explicit budgets — not a new branch per failure. This module is
pure data plus budget accounting: it never presses a key, never calls a driver, and never
authorizes an action. The tool gateway is the only caller that can execute a policy, and
``effect="key"``/``"dismiss"`` policies still pass the existing catalog/pilot guard paths.

``applicable(observation, state)`` accepts either the ``observe.Observation`` dataclass or a
plain dict, so it can be tested before the observation layer exists (plan U3 note).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

#: Closed registry ids, in display/precedence order.
IDS = ("settle_region", "wait_expected", "known_unknown_wait", "refocus",
       "occlusion_audit", "modal_interrupt", "launch_recover", "game_restart",
       "handback_evidence", "catalog_propose")

EFFECTS = ("none", "wait", "read", "key", "dismiss", "launch", "stop")

#: The only policies a model proposal may pick under ``MU_PILOT_AGENT=fallback``. A catalogued
#: modal interrupt is allowed only when the model names the catalogued modal and the gateway
#: re-validates it (see ``model_allowed``).
FALLBACK_MODEL_POLICIES = ("settle_region", "wait_expected", "occlusion_audit",
                           "handback_evidence")

#: Screens whose modal can be interrupted by the catalogued dismiss/Back path (the catalog and
#: Pilot guards still decide whether any key is actually allowed on them).
MODAL_INTERRUPT_SCREENS = ("PROGRESSION_WARNING", "FRANCHISE_PATCHING_SUCCESS",
                           "COACH_PROGRESS", "ACCOUNT_ERROR", "ADVANCE_MENU")

BACK_RECOVERY_KEEP = 2


@dataclass(frozen=True)
class RecoveryPolicy:
    id: str
    trigger: str
    effect: str
    max_per_run: int
    max_per_screen: int
    cooldown_s: float
    tool: str
    params: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.id not in IDS:
            raise ValueError(f"unknown recovery policy id {self.id!r}")
        if self.effect not in EFFECTS:
            raise ValueError(f"unknown recovery effect {self.effect!r} for {self.id}")
        object.__setattr__(self, "params", dict(self.params or {}))

    def as_dict(self) -> dict:
        return {
            "id": self.id, "trigger": self.trigger, "effect": self.effect,
            "max_per_run": self.max_per_run, "max_per_screen": self.max_per_screen,
            "cooldown_s": self.cooldown_s, "tool": self.tool, "params": dict(self.params),
        }


POLICIES: dict[str, RecoveryPolicy] = {
    p.id: p for p in (
        RecoveryPolicy(
            id="settle_region", trigger="dim_or_unproven_transition", effect="wait",
            max_per_run=4, max_per_screen=4, cooldown_s=1.0, tool="wait_change",
            params={"max_looks": 4, "poll_s": 1.0, "no_key": True},
        ),
        RecoveryPolicy(
            id="wait_expected", trigger="expected_next_missing", effect="wait",
            max_per_run=20, max_per_screen=6, cooldown_s=0.0, tool="wait_until",
            params={"per_action": 1, "deadline_from_action": True},
        ),
        RecoveryPolicy(
            id="known_unknown_wait", trigger="known_unknown_wait_policy", effect="wait",
            max_per_run=10, max_per_screen=2, cooldown_s=0.0, tool="wait_until",
            params={"max_s_from_catalog": True},
        ),
        RecoveryPolicy(
            id="refocus", trigger="foreground_not_game", effect="none",
            max_per_run=5, max_per_screen=1, cooldown_s=0.0, tool="observe",
            params={"refocus": True},
        ),
        RecoveryPolicy(
            id="occlusion_audit", trigger="cover_or_partial_overlap", effect="read",
            max_per_run=2, max_per_screen=2, cooldown_s=0.5, tool="read_windows",
            params={"min_px": 400, "no_key": True},
        ),
        RecoveryPolicy(
            id="modal_interrupt", trigger="catalogued_modal_on_expected_path", effect="key",
            max_per_run=BACK_RECOVERY_KEEP, max_per_screen=1, cooldown_s=0.0, tool="back",
            params={"keep": BACK_RECOVERY_KEEP, "catalog_allow_lists_only": True},
        ),
        RecoveryPolicy(
            id="launch_recover", trigger="launch_stalled_or_manager_exited", effect="launch",
            max_per_run=1, max_per_screen=1, cooldown_s=0.0, tool="launch",
            params={"retry_once": True, "requires_refusals_pass": True},
        ),
        RecoveryPolicy(
            id="game_restart", trigger="game_window_gone_after_crash", effect="stop",
            max_per_run=0, max_per_screen=0, cooldown_s=0.0, tool="handback",
            params={"requires": "explicit_opt_in", "default": "handback"},
        ),
        RecoveryPolicy(
            id="handback_evidence", trigger="budget_exhausted_or_novel_hazard", effect="stop",
            max_per_run=1, max_per_screen=1, cooldown_s=0.0, tool="handback",
            params={"terminal": True, "no_key": True},
        ),
        RecoveryPolicy(
            id="catalog_propose", trigger="novel_screen_offline", effect="read",
            max_per_run=1, max_per_screen=1, cooldown_s=0.0, tool="record",
            params={"offline_only": True, "auto_write_catalog": False},
        ),
    )
}


def by_id(policy_id: str) -> RecoveryPolicy:
    """The registered policy for ``policy_id``; raises KeyError for an unknown id."""
    return POLICIES[policy_id]


def model_allowed(policy_id: str, *, catalogued_modal: bool = False) -> bool:
    """Whether a model proposal may pick ``policy_id`` under ``fallback`` mode.

    Only the read-only/stop subset is model-selectable; ``modal_interrupt`` is allowed only when
    the model names the catalogued modal and the gateway re-validates it. Key/dismiss/launch
    policies never qualify.
    """
    if policy_id in FALLBACK_MODEL_POLICIES:
        return True
    if policy_id == "modal_interrupt" and catalogued_modal:
        return True
    return False


class RecoveryBudget:
    """Per-run / per-screen / cooldown accounting for recovery policies."""

    def __init__(self, policies: dict[str, RecoveryPolicy] | None = None):
        self._policies = dict(POLICIES if policies is None else policies)
        self._run: dict[str, int] = {}
        self._screen: dict[str, dict[str, int]] = {}
        self._last: dict[str, float] = {}
        self._refusals: dict[str, int] = {}

    def allowed(self, policy_id: str, screen: str | None, *, now: float) -> tuple[bool, str]:
        """``(allowed, reason)`` for spending ``policy_id`` now on ``screen``."""
        policy = self._policies.get(policy_id)
        if policy is None:
            return False, f"unknown_policy:{policy_id}"
        if policy.max_per_run <= 0:
            return False, "disabled"
        used_run = self._run.get(policy_id, 0)
        if used_run >= policy.max_per_run:
            return False, "run_budget_exhausted"
        key = screen or "(none)"
        used_screen = self._screen.get(policy_id, {}).get(key, 0)
        if policy.max_per_screen > 0 and used_screen >= policy.max_per_screen:
            return False, "screen_budget_exhausted"
        if policy.cooldown_s > 0 and policy_id in self._last:
            elapsed = float(now) - self._last[policy_id]
            if elapsed < policy.cooldown_s:
                return False, "cooldown"
        return True, "ok"

    def spend(self, policy_id: str, screen: str | None, *, now: float) -> None:
        """Record one use of ``policy_id`` (call ``allowed`` first)."""
        if policy_id not in self._policies:
            raise KeyError(policy_id)
        self._run[policy_id] = self._run.get(policy_id, 0) + 1
        key = screen or "(none)"
        screens = self._screen.setdefault(policy_id, {})
        screens[key] = screens.get(key, 0) + 1
        self._last[policy_id] = float(now)

    def note_refusal(self, policy_id: str) -> None:
        """Record a budget refusal for the snapshot (diagnostics only)."""
        self._refusals[policy_id] = self._refusals.get(policy_id, 0) + 1

    def exhausted(self, policy_id: str, screen: str | None, *, now: float) -> bool:
        return not self.allowed(policy_id, screen, now=now)[0]

    def snapshot(self) -> dict:
        """JSON-serialisable copy of every counter and limit."""
        limits = {
            pid: {"max_per_run": p.max_per_run, "max_per_screen": p.max_per_screen,
                  "cooldown_s": p.cooldown_s, "effect": p.effect, "tool": p.tool}
            for pid, p in self._policies.items()
        }
        return {
            "used": dict(self._run),
            "by_screen": {pid: dict(screens) for pid, screens in self._screen.items()},
            "last": dict(self._last),
            "refusals": dict(self._refusals),
            "limits": limits,
        }


def _get(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _as_dict(value: Any) -> dict:
    if isinstance(value, dict):
        return value
    if hasattr(value, "as_dict"):
        try:
            out = value.as_dict()
            if isinstance(out, dict):
                return out
        except Exception:                     # noqa: BLE001 - duck typing is best effort
            return {}
    if hasattr(value, "__dict__"):
        return dict(vars(value))
    return {}


def applicable(observation: Any, state: dict | None = None) -> list[RecoveryPolicy]:
    """Policies whose trigger matches this observation/state, in precedence order.

    ``observation`` may be an ``Observation`` instance or a dict carrying ``screen``,
    ``known_unknown``, ``header``, ``cover``, ``partial_covers``. ``state`` carries mission or
    expectation context: ``expected``, ``unknown_policy``, ``foreground_owner``, ``dim``,
    ``modal_*``, ``launch_state``, ``game_crashed``, ``offline`` and similar keys. The terminal
    ``handback_evidence`` is always the last entry.
    """
    state = dict(state or {})
    screen = _get(observation, "screen")
    known_unknown = _get(observation, "known_unknown")
    header = _as_dict(_get(observation, "header"))
    cover = _get(observation, "cover")
    partial = list(_get(observation, "partial_covers", ()) or ())

    out: list[RecoveryPolicy] = []

    # 1. dim / unproven / transition region: bounded settle, no key.
    dim = bool(state.get("dim")) or bool(header.get("dim"))
    unproven = header.get("proof") == "unproven"
    transitioning = bool(state.get("transitioning")) or bool(state.get("transition"))
    if (dim or unproven or transitioning) and not cover:
        out.append(by_id("settle_region"))

    # 2. after an action an expected screen is missing.
    expected = state.get("expected") or _get(observation, "expected") or ()
    if isinstance(expected, str):
        expected = (expected,)
    expected = tuple(str(item) for item in expected if item)
    if expected and (screen is None or screen not in expected):
        out.append(by_id("wait_expected"))

    # 3. a known-unknown with catalog policy wait.
    unknown_entry = state.get("unknown_entry")
    unknown_policy = state.get("unknown_policy")
    if isinstance(unknown_entry, dict):
        unknown_policy = unknown_policy or unknown_entry.get("policy")
    if known_unknown and (unknown_policy == "wait" or state.get("known_unknown_wait")):
        out.append(by_id("known_unknown_wait"))

    # 4. foreground owner is not Madden / game minimised.
    owner = state.get("foreground_owner")
    if ((owner and "madden" not in str(owner).lower()) or state.get("minimized")
            or state.get("focus_lost") or state.get("foreground_ok") is False):
        out.append(by_id("refocus"))

    # 5. full cover or any partial foreign overlap.
    if cover or partial or state.get("occluded") or state.get("partial_covers"):
        out.append(by_id("occlusion_audit"))

    # 6. catalogued modal on the expected path.
    modals = set(state.get("modal_screens") or MODAL_INTERRUPT_SCREENS)
    modal_hit = screen in modals or (screen and state.get("modal_interrupt") == screen)
    if modal_hit and not cover:
        out.append(by_id("modal_interrupt"))

    # 7. launch stall / manager exited / stale helper.
    launch_state = str(state.get("launch_state") or "")
    if (launch_state in ("MANAGER_EXITED", "QUEUED", "FAILED", "SPLASH_REMAINS", "NO_WINDOW")
            or state.get("launch_blocked") or state.get("launch_recover")):
        out.append(by_id("launch_recover"))

    # 8. game window gone after a crash (disabled by default; handback unless opted in).
    if state.get("game_crashed") or state.get("game_restart"):
        out.append(by_id("game_restart"))

    # 9. offline catalog proposal for a novel frame.
    if state.get("offline") and screen in (None, "UNKNOWN"):
        out.append(by_id("catalog_propose"))

    # 10. terminal hand-back with evidence (always available as the last option).
    out.append(by_id("handback_evidence"))
    return out


def policy_for_model_choice(policy_id: str, *, catalogued_modal: bool = False) -> RecoveryPolicy | None:
    """The policy for a model-proposed recovery, or None when the model may not pick it."""
    if not model_allowed(policy_id, catalogued_modal=catalogued_modal):
        return None
    return POLICIES.get(policy_id)
