"""Typed tool gateway and supervisor loop for the agentic Madden pilot (PILOT_AGENTIC_PLAN §2.6).

The model never touches the Windows driver, raw keys or coordinates. :class:`ToolGateway` is
the only object that calls ``Pilot.press`` / ``confirm_on`` / ``dismiss`` / ``goto`` and the
``jobs`` launch/save-read helpers; every method returns a typed :class:`ToolResult` carrying the
observation, error, guard block, timing and cost. :class:`Supervisor` decides one bounded step
at a time from an :class:`observe.Observation`: deterministic skill/policy actions run first
with no model call; a configured VLM is asked only on UNKNOWN / low-confidence / mismatch
frames in ``shadow`` or ``fallback`` mode, within its budget, and never on a forbidden or
covered frame. ``shadow`` logs the proposal and never acts on it; ``fallback`` may apply only
the model-allowed recovery subset or record a high-confidence known screen candidate for
navigation (the executor still runs every guard before any key).

``MU_PILOT_AGENT`` defaults to ``off``: nothing here changes the live deterministic pilot
until a later integration wave opts in.
"""
from __future__ import annotations

import dataclasses
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from tools.madden_pilot import observe as observe_mod
from tools.madden_pilot import recovery, trace as trace_mod, vision
from tools.madden_pilot.observe import Observation
from tools.madden_pilot.recovery import RecoveryBudget
from tools.madden_pilot.vlm_schema import (
    FrameQuery, FrameProposal, TASKS as VLM_TASKS, VLMAdapter, VLMResult,
    _proposal_trace as proposal_trace,
)

ENV_AGENT = "MU_PILOT_AGENT"
MODES = ("off", "shadow", "fallback")
ALLOWED_DIRECTIONS = ("up", "down", "left", "right")
GATEWAY_TOOLS = (
    "observe", "wait_change", "wait_until", "zoom_ocr", "vlm_describe", "move", "confirm",
    "dismiss", "back", "goto", "launch", "click_ea_splash", "read_save", "read_windows",
    "record", "handback", "finish",
)
#: Raw input tools the model must never be able to name.
FORBIDDEN_TOOL_NAMES = frozenset({
    "press", "key", "keys", "click", "type", "send_input", "win_agent", "driver",
    "raw_key", "coords", "click_at",
})
#: Tools that can send a key/click to the game; safety refusal is checked before dispatch.
PRESS_TOOLS = frozenset({
    "move", "confirm", "dismiss", "back", "goto", "launch", "click_ea_splash",
})
GAME_STATE_SCREENS = frozenset({
    "GAME_PREGAME_PIVOT", "GAME_PREGAME_PRIMETIME", "GAME_PREGAME_READY", "GAME_KICKOFF",
    "GAME_KICKOFF_RECEIVE", "GAME_PLAY_CALL", "PAUSE_MENU", "SUPERSIM_MENU",
    "SUPERSIM_JUMP_FORWARD", "SIM_LIVE", "PENALTY", "GAME_PLAY_MODES",
})


def _uncertain_observation(obs: Observation) -> tuple[bool, str]:
    if obs.screen == observe_mod.UNKNOWN:
        return True, "unknown_screen"
    if obs.expected and obs.screen not in obs.expected:
        return True, "expectation_mismatch"
    if obs.header.proof == "unproven" or obs.header.dim:
        return True, "unproven_header"
    if obs.candidates:
        best = obs.candidates[0]
        if best.source != "unknown_signature" and best.score < 0.85:
            return True, "low_confidence"
    return False, ""


def _game_screen(screen: str | None) -> bool:
    try:
        from tools.madden_pilot.navigate import GAME_STATE_SCREENS as nav_game
        screens = set(GAME_STATE_SCREENS) | set(nav_game)
    except Exception:                         # noqa: BLE001
        screens = set(GAME_STATE_SCREENS)
    return str(screen or "") in screens


def agent_mode(env: Any = None) -> str:
    """``MU_PILOT_AGENT`` normalised to ``off`` / ``shadow`` / ``fallback`` (default ``off``)."""
    source = os.environ if env is None else env
    raw = str(source.get(ENV_AGENT, "") if hasattr(source, "get") else "").strip().lower()
    return raw if raw in MODES else "off"


class _NullTrace:
    """A no-op trace writer when a gateway is constructed without one (tests)."""

    def event(self, kind: str, **data: Any) -> dict:
        return {"kind": kind, "data": data}

    def set_step(self, step: int | None) -> None:
        return None

    def __getattr__(self, name: str):
        def _call(*args: Any, **kwargs: Any) -> dict:
            return {"kind": name, "data": {"args": list(args), **kwargs}}
        return _call


@dataclass
class ToolResult:
    ok: bool
    observation: Observation | None = None
    error: str | None = None
    guard: dict | None = None
    timing_ms: dict = field(default_factory=dict)
    cost: dict | None = None
    data: dict | None = None

    def as_dict(self) -> dict:
        return {
            "ok": self.ok,
            "observation": self.observation.as_dict() if self.observation is not None else None,
            "error": self.error, "guard": self.guard,
            "timing_ms": dict(self.timing_ms), "cost": self.cost,
            "data": self._jsonable(self.data),
        }

    @staticmethod
    def _jsonable(value: Any) -> Any:
        if isinstance(value, FrameProposal):
            return value.as_dict()
        if isinstance(value, VLMResult):
            return {"proposal": value.proposal.as_dict() if value.proposal else None,
                    "model": value.model, "seconds": value.seconds,
                    "input_tokens": value.input_tokens, "output_tokens": value.output_tokens,
                    "cost_usd": value.cost_usd, "error": value.error}
        if isinstance(value, Observation):
            return value.as_dict()
        if isinstance(value, dict):
            return {str(k): ToolResult._jsonable(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [ToolResult._jsonable(v) for v in value]
        if isinstance(value, Path):
            return str(value)
        if value is None or isinstance(value, (str, int, float, bool)):
            return value
        return str(value)


@dataclass
class SupervisorResult:
    ok: bool = True
    decision: dict = field(default_factory=dict)
    action: ToolResult | None = None
    observation: Observation | None = None
    proposal: FrameProposal | None = None
    done: bool = False
    predicate_met: bool = False

    @property
    def tool_result(self) -> ToolResult | None:
        return self.action

    def as_dict(self) -> dict:
        return {
            "ok": self.ok, "decision": self.decision,
            "action": self.action.as_dict() if self.action is not None else None,
            "observation": self.observation.as_dict() if self.observation is not None else None,
            "proposal": self.proposal.as_dict() if self.proposal is not None else None,
            "done": self.done, "predicate_met": self.predicate_met,
        }


def _err_text(exc: BaseException) -> str:
    reason = getattr(exc, "reason", None)
    return str(reason if reason is not None else exc)


def _guard_from_exc(exc: BaseException) -> dict:
    return {
        "stop": type(exc).__name__,
        "reason": _err_text(exc),
        "info": getattr(exc, "info", None) or {},
    }


class ToolGateway:
    """The supervisor's entire action surface over the public ``Pilot`` / ``jobs`` API."""

    def __init__(self, pilot, trace: Any = None, *, recovery_budget: RecoveryBudget | None = None,
                 vlm: VLMAdapter | Any = None, budget: dict | None = None,
                 mode: str | None = None, env: Any = None, state: dict | None = None):
        self.pilot = pilot
        self.trace = trace if trace is not None else _NullTrace()
        self.recovery_budget = recovery_budget if recovery_budget is not None else RecoveryBudget()
        self.mode = (mode if mode in MODES else agent_mode(env))
        self.budget = dict(budget or {})
        self.vlm = vlm if vlm is not None else VLMAdapter(trace=self.trace, env=env)
        self.last_observation: Observation | None = None
        self.last_frame: Any = None
        self.expected: tuple[str, ...] = ()
        self.finished = False
        self._last_action: dict | None = None
        self._zoom_seq = 0
        self._agent_state: dict = state if isinstance(state, dict) else {}

    # ------------------------------------------------------------------ state/safety
    def _state_flags(self) -> dict:
        return self._agent_state or {}

    def _state_safety(self) -> ToolResult | None:
        state = self._state_flags()
        if state.get("forbidden") or state.get("safety_refusal"):
            return ToolResult(
                ok=False, error="action refused: forbidden_or_safety_refusal",
                guard={"guard": "forbidden_or_safety_refusal"},
                observation=self.last_observation)
        return None

    def _current_guard(self, screen: str | None = None, *,
                       require_known: bool = True,
                       require_uncovered: bool = True) -> tuple[Observation | None, ToolResult | None]:
        safety = self._state_safety()
        if safety:
            return None, safety
        obs = self.last_observation
        if obs is None:
            return None, ToolResult(
                ok=False, error="stale_observation: no current observation",
                guard={"guard": "stale_observation"}, observation=None)
        stale = self._stale(screen)
        if stale:
            return None, stale
        if getattr(self.pilot, "screen", None) is None:
            return None, ToolResult(
                ok=False, error="stale_observation: pilot has no current screen",
                guard={"guard": "stale_observation"}, observation=obs)
        current = obs.screen
        if require_known and (current is None or current == observe_mod.UNKNOWN):
            return None, ToolResult(
                ok=False, error=f"{'screen'} is UNKNOWN: no key is justified",
                guard={"guard": "unknown_screen"}, observation=obs)
        if require_uncovered and obs.cover:
            return None, ToolResult(
                ok=False, error="covered_frame: a foreign window covers the game",
                guard={"guard": "covered_frame", "cover": obs.cover},
                observation=obs)
        spec = {}
        if current and self.pilot is not None:
            spec_fn = getattr(self.pilot, "spec", None)
            if callable(spec_fn):
                try:
                    spec = spec_fn(current) or {}
                except Exception:             # noqa: BLE001
                    spec = {}
        if isinstance(spec, dict) and spec.get("forbidden"):
            return None, ToolResult(
                ok=False, error=f"forbidden screen {current}",
                guard={"guard": "forbidden_screen", "screen": current},
                observation=obs)
        return obs, None

    # ------------------------------------------------------------------ helpers
    def clock(self) -> float:
        return time.monotonic()

    def _elapsed(self, start: float) -> dict:
        return {"total": round((time.monotonic() - start) * 1000.0, 1)}

    def _refuse_finished(self) -> ToolResult | None:
        if self.finished:
            return ToolResult(ok=False, error="run_finished: no actions after handback/finish",
                              guard={"finished": True}, observation=self.last_observation)
        return None

    def _set_expected(self, expected: Any) -> tuple[str, ...]:
        if expected is None:
            return self.expected
        if isinstance(expected, str):
            expected = (expected,)
        self.expected = tuple(str(item) for item in expected)
        return self.expected

    def _stale(self, screen: str | None) -> ToolResult | None:
        obs = self.last_observation
        if obs is None:
            return ToolResult(ok=False, error="stale_observation: no current observation",
                              guard={"guard": "stale_observation"}, observation=None)
        current = getattr(self.pilot, "screen", None)
        if screen is not None and obs.screen != screen:
            return ToolResult(ok=False,
                              error=f"stale_observation: observed {obs.screen}, asked {screen}",
                              guard={"guard": "stale_observation"},
                              observation=obs)
        if current is not None and str(current) != str(obs.screen):
            return ToolResult(ok=False,
                              error=f"stale_observation: pilot screen changed to {current}",
                              guard={"guard": "stale_observation"}, observation=obs)
        return None

    def _call_pilot(self, what: str, fn: Callable[..., Any], *args: Any, **kwargs: Any):
        start = time.monotonic()
        try:
            value = fn(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001 - every Stop/Forbidden becomes a typed refusal
            guard = _guard_from_exc(exc)
            self.trace.guard(tool=what, **guard)
            return None, ToolResult(ok=False, error=_err_text(exc), guard=guard,
                                    timing_ms=self._elapsed(start),
                                    observation=self.last_observation)
        return value, ToolResult(ok=True, timing_ms=self._elapsed(start))

    # ------------------------------------------------------------------ observe
    def observe(self, fresh: bool = False, save_png: bool = True) -> ToolResult:
        refused = self._refuse_finished()
        if refused:
            return refused
        start = time.monotonic()
        self.trace.look(fresh=bool(fresh), save_png=bool(save_png))
        try:
            value = self.pilot.look(fresh=fresh)
            if isinstance(value, tuple) and len(value) >= 2:
                frame, screen = value[0], value[1]
            else:
                frame, screen = getattr(self.pilot, "frame", None), getattr(self.pilot, "screen", None)
        except Exception as exc:  # noqa: BLE001
            guard = _guard_from_exc(exc)
            self.trace.guard(tool="observe", **guard)
            self.last_observation = None
            self.last_frame = None
            return ToolResult(ok=False, error=_err_text(exc), guard=guard,
                              timing_ms=self._elapsed(start), observation=None)
        obs = observe_mod.build(self.pilot, frame, screen, expected=self.expected)
        self.last_frame = frame
        self.last_observation = obs
        timing = self._elapsed(start)
        self.trace.observation(step=obs.step, frame_id=obs.frame_id, screen=obs.screen,
                               known_unknown=obs.known_unknown, header=obs.header.as_dict(),
                               timing_ms=timing)
        return ToolResult(ok=True, observation=obs, timing_ms=timing)

    def wait_change(self, timeout_s: float = 5.0, poll_s: float = 0.5) -> ToolResult:
        refused = self._refuse_finished()
        if refused:
            return refused
        start = time.monotonic()
        first = self.last_observation
        first_screen = first.screen if first is not None else None
        deadline = start + max(0.0, float(timeout_s))
        last = ToolResult(ok=False, error="timeout", observation=first)
        while True:
            look = self.observe(fresh=True)
            if not look.ok:
                return look
            last = look
            current = look.observation.screen if look.observation else None
            if first_screen is not None and current != first_screen:
                return ToolResult(ok=True, observation=look.observation,
                                  timing_ms=self._elapsed(start), guard={"changed": True})
            if time.monotonic() >= deadline:
                return ToolResult(ok=False,
                                  error=f"timeout: no screen change within {timeout_s:g}s",
                                  observation=look.observation,
                                  timing_ms=self._elapsed(start),
                                  guard={"changed": False})
            sleep = getattr(self.pilot, "sleep", None)
            if callable(sleep):
                sleep(poll_s)
            else:
                time.sleep(min(poll_s, max(0.0, deadline - time.monotonic())))

    def wait_until(self, timeout_s: float = 10.0, *, until: str | Callable | None = None,
                   predicate: Callable | None = None, screens: Any = None,
                   poll_s: float = 0.5, start_screen: str | None = None) -> ToolResult:
        refused = self._refuse_finished()
        if refused:
            return refused
        start = time.monotonic()
        deadline = start + max(0.0, float(timeout_s))
        wanted = None
        if screens is not None:
            wanted = (screens,) if isinstance(screens, str) else tuple(str(s) for s in screens)
        first_screen = start_screen
        if first_screen is None and self.last_observation is not None:
            first_screen = self.last_observation.screen
        check = predicate if callable(predicate) else None

        def hit(obs: Observation) -> bool:
            if check is not None:
                try:
                    return bool(check(obs))
                except Exception:             # noqa: BLE001
                    return False
            key = str(until or "").lower()
            if key == "screen_in" or (wanted is not None and key in ("", "screen_in")):
                return wanted is not None and obs.screen in wanted
            if key == "header_proved":
                return obs.header.proof == "proved"
            if key == "screen_change":
                return first_screen is not None and obs.screen != first_screen
            if key == "known_screen":
                return obs.screen != observe_mod.UNKNOWN and bool(obs.screen)
            if key in ("bright", "bright_or_change"):
                return not obs.header.dim and (obs.header.proof != "unproven")
            return wanted is not None and obs.screen in wanted

        last = ToolResult(ok=False, error="timeout", observation=self.last_observation)
        while True:
            look = self.observe(fresh=True)
            if not look.ok:
                return look
            last = look
            obs = look.observation
            if obs is not None and hit(obs):
                return ToolResult(ok=True, observation=obs, timing_ms=self._elapsed(start),
                                  guard={"predicate": True})
            if time.monotonic() >= deadline:
                return ToolResult(ok=False,
                                  error=f"timeout: predicate not met within {timeout_s:g}s",
                                  observation=last.observation,
                                  timing_ms=self._elapsed(start),
                                  guard={"predicate": False})
            sleep = getattr(self.pilot, "sleep", None)
            if callable(sleep):
                sleep(poll_s)
            else:
                time.sleep(min(poll_s, max(0.0, deadline - time.monotonic())))

    def zoom_ocr(self, region: Any, scale: float = 2.5) -> ToolResult:
        """Pure crop + OCR at ``scale``; no key, no driver input."""
        refused = self._refuse_finished()
        if refused:
            return refused
        start = time.monotonic()
        png = None
        if self.last_observation is not None:
            png = self.last_observation.png
        if not png and self.pilot is not None:
            png = getattr(self.pilot, "last_png", None)
        if not png:
            return ToolResult(ok=False, error="zoom_ocr: no frame image",
                              guard={"guard": "no_png"}, timing_ms=self._elapsed(start))
        try:
            from PIL import Image
            with Image.open(png) as opened:
                img = opened.convert("RGB")
            width, height = img.size
            if isinstance(region, str):
                key = region.lower()
                if key == "header":
                    box = (0, 0, width, max(1, int(height * 0.25)))
                elif key == "rail":
                    box = (0, 0, max(1, int(width * 0.35)), height)
                elif key == "footer":
                    box = (0, max(0, int(height * 0.85)), width, height)
                else:
                    box = (0, 0, width, height)
                region_label = key
            elif isinstance(region, dict):
                values = region.get("region") or region.get("box") or region.get("rect")
                x0, y0, w, h = (int(round(float(v))) for v in values[:4])
                box = (max(0, x0), max(0, y0), min(width, x0 + max(1, w)), min(height, y0 + max(1, h)))
                region_label = region.get("name")
            else:
                x0, y0, w, h = (int(round(float(v))) for v in list(region)[:4])
                box = (max(0, x0), max(0, y0), min(width, x0 + max(1, w)), min(height, y0 + max(1, h)))
                region_label = None
            if box[2] <= box[0] or box[3] <= box[1]:
                return ToolResult(ok=False, error="zoom_ocr: empty region",
                                  guard={"guard": "bad_region"}, timing_ms=self._elapsed(start))
            crop = img.crop(box)
            factor = max(1.0, float(scale or 1.0))
            if factor != 1.0:
                resample = getattr(getattr(Image, "Resampling", Image), "BICUBIC")
                crop = crop.resize((max(1, int(round(crop.width * factor))),
                                    max(1, int(round(crop.height * factor)))), resample)
            self._zoom_seq += 1
            out_dir = Path(getattr(self.pilot, "run_dir", ".")) / "zoom"
            out_dir.mkdir(parents=True, exist_ok=True)
            out = out_dir / f"zoom_{self._zoom_seq:03d}.png"
            crop.save(out)
        except Exception as exc:  # noqa: BLE001
            return ToolResult(ok=False, error=f"zoom_ocr: {type(exc).__name__}: {exc}",
                              guard={"guard": "crop_failed"}, timing_ms=self._elapsed(start))
        try:
            from tools.madden_pilot import cpu_ocr
            lines, words = cpu_ocr.ocr_path(out)
        except Exception as exc:  # noqa: BLE001
            return ToolResult(ok=False, error=f"zoom_ocr ocr unavailable: {type(exc).__name__}: {exc}",
                              guard={"guard": "ocr_unavailable"}, timing_ms=self._elapsed(start))
        x0, y0 = box[0], box[1]
        restored = []
        for word in words or []:
            box_w = word.get("box") if isinstance(word, dict) else None
            if box_w:
                restored.append({
                    **word,
                    "box": [int(round(x0 + box_w[0] / factor)), int(round(y0 + box_w[1] / factor)),
                            int(round(box_w[2] / factor)), int(round(box_w[3] / factor))],
                })
            else:
                restored.append(dict(word) if isinstance(word, dict) else {"text": str(word)})
        return ToolResult(ok=True, timing_ms=self._elapsed(start),
                          data={"lines": list(lines or []), "words": restored,
                                "region": region_label or list(box), "scale": factor,
                                "png": str(out)})

    # ------------------------------------------------------------------ VLM
    def vlm_describe(self, question_id: str = "classify_frame", region: Any = None, *,
                     task: str | None = None, screen_candidates: Any = None,
                     context: dict | None = None, crops: Any = None,
                     crop_pngs: Any = None) -> ToolResult:
        refused = self._refuse_finished()
        if refused:
            return refused
        start = time.monotonic()
        obs = self.last_observation
        if obs is None:
            return ToolResult(ok=False, error="vlm_describe: no observation yet",
                              guard={"guard": "no_observation"}, timing_ms=self._elapsed(start))
        if self.mode not in ("shadow", "fallback"):
            return ToolResult(ok=False,
                              error=f"vlm_describe refused: MU_PILOT_AGENT mode is {self.mode!r}",
                              guard={"guard": "agent_off", "mode": self.mode},
                              timing_ms=self._elapsed(start), observation=obs)
        state = self._state_flags()
        if state.get("forbidden") or state.get("safety_refusal"):
            return ToolResult(ok=False, error="vlm_describe refused: forbidden_or_safety_refusal",
                              guard={"guard": "forbidden_or_safety_refusal"},
                              timing_ms=self._elapsed(start), observation=obs)
        if state.get("no_model") or state.get("in_game"):
            return ToolResult(ok=False, error="vlm_describe refused: model_suppressed",
                              guard={"guard": "model_suppressed"},
                              timing_ms=self._elapsed(start), observation=obs)
        if obs.cover:
            return ToolResult(ok=False, error="vlm_describe refused: covered_frame",
                              guard={"guard": "covered_frame", "cover": obs.cover},
                              timing_ms=self._elapsed(start), observation=obs)
        if _game_screen(obs.screen):
            return ToolResult(ok=False,
                              error=f"vlm_describe refused: game_state_screen {obs.screen}",
                              guard={"guard": "game_state_screen", "screen": obs.screen},
                              timing_ms=self._elapsed(start), observation=obs)
        stale = self._stale(None)
        if stale:
            return stale
        if getattr(self.pilot, "screen", None) is None:
            return ToolResult(
                ok=False, error="vlm_describe refused: pilot has no current screen",
                guard={"guard": "stale_observation"},
                timing_ms=self._elapsed(start), observation=obs)
        uncertain, why = _uncertain_observation(obs)
        if not uncertain:
            return ToolResult(ok=False,
                              error=f"vlm_describe refused: screen {obs.screen!r} is known and certain",
                              guard={"guard": "not_uncertain_screen", "screen": obs.screen},
                              timing_ms=self._elapsed(start), observation=obs)
        allowed_tasks = set(VLM_TASKS)
        chosen = task or question_id
        if chosen not in allowed_tasks:
            if chosen in ("novel", "describe", "screen"):
                chosen = "classify_frame"
            else:
                return ToolResult(ok=False, error=f"vlm_describe: task {chosen!r} is not allowed",
                                  guard={"guard": "task_not_allowed"}, timing_ms=self._elapsed(start))
        cat = getattr(self.pilot, "catalog", None) or {}
        known = tuple((cat.get("screens") or {}).keys())
        if not known and obs.candidates:
            known = tuple(c.screen for c in obs.candidates)
        if screen_candidates:
            known = tuple(str(s) for s in screen_candidates)
        ocr_lines = []
        frame = self.last_frame
        if frame is not None:
            ocr_lines = [str(line) for line in (getattr(frame, "lines", ()) or ())][:40]
        ctx = {
            "mode": self.mode, "last_action": self._last_action,
            "budget_left": self.vlm.budget_left() if hasattr(self.vlm, "budget_left") else None,
            "screen_candidates": [c.as_dict() for c in (obs.candidates[:5] if obs.candidates else ())],
            "frame_id": obs.frame_id, "screen": obs.screen,
            "header": obs.header.as_dict(), "known_unknown": obs.known_unknown,
        }
        ctx.update(context or {})
        crop_specs = list(crops or ())
        if region is not None:
            if isinstance(region, str):
                crop_specs.insert(0, {"name": region, "region": _semantic_region(region), "scale": 2})
            elif isinstance(region, dict):
                crop_specs.insert(0, dict(region))
            else:
                crop_specs.insert(0, {"name": "region", "region": list(region), "scale": 2})
        query = FrameQuery(task=chosen, known_screens=known, expected_next=obs.expected or self.expected,
                           ocr_lines=tuple(ocr_lines), context=ctx, crops=tuple(crop_specs[:2]))
        describe = getattr(self.vlm, "describe", None)
        if not callable(describe):
            return ToolResult(ok=False, error="vlm_describe: backend has no describe()",
                              guard={"guard": "vlm_unavailable"}, timing_ms=self._elapsed(start),
                              observation=obs)
        result = describe(query, obs.png, crop_pngs)
        if not isinstance(result, VLMResult):
            result = VLMResult(proposal=None, model=getattr(self.vlm, "backend", "unknown"),
                               seconds=0.0, error="vlm backend returned no VLMResult")
        cost = {"usd": result.cost_usd, "input_tokens": result.input_tokens,
                "output_tokens": result.output_tokens, "seconds": result.seconds}
        if getattr(self.vlm, "trace", None) is None:
            self.trace.model_call(provider=str(result.model).split(":", 1)[0], model=result.model,
                                  seconds=result.seconds, input_tokens=result.input_tokens,
                                  output_tokens=result.output_tokens, cost_usd=result.cost_usd,
                                  frame_id=obs.frame_id, task=chosen,
                                  proposal=proposal_trace(result.proposal), error=result.error)
        model_block = None
        if result.proposal is not None:
            model_block = {
                "screen": result.proposal.screen, "confidence": result.proposal.confidence,
                "recovery": result.proposal.recovery, "reason": result.proposal.reason,
                "model": result.model, "error": result.error,
                "proposal": proposal_trace(result.proposal),
            }
            obs = dataclasses.replace(obs, model=model_block)
            self.last_observation = obs
            self.trace.observation(step=obs.step, frame_id=obs.frame_id, screen=obs.screen,
                                   model=model_block)
        if result.error:
            self.trace.decision(kind="model_error", error=result.error, task=chosen)
            return ToolResult(ok=False, error=result.error,
                              guard={"guard": "vlm_error"}, observation=obs,
                              timing_ms=self._elapsed(start), cost=cost,
                              data={"proposal": result.proposal, "vlm": result,
                                    "model": result.model})
        return ToolResult(ok=True, observation=obs, timing_ms=self._elapsed(start), cost=cost,
                          data={"proposal": result.proposal, "vlm": result,
                                "model": result.model})

    # ------------------------------------------------------------------ actions
    def _after_action(self, *, tool: str, decision: str, expected: Any,
                      result: ToolResult, observe_after: bool = True) -> ToolResult:
        exp = self._set_expected(expected) if expected is not None else self.expected
        guard = dict(result.guard or {})
        guard.setdefault("tool", tool)
        guard.setdefault("decision", decision)
        self.trace.action(tool=tool, decision=decision, expected=list(exp), ok=result.ok,
                          error=result.error)
        self.trace.expectation(tool=tool, expected=list(exp))
        self._last_action = {"tool": tool, "decision": decision, "expected": list(exp),
                             "ok": result.ok, "error": result.error}
        result.guard = guard
        if not result.ok:
            return result
        if observe_after and not self.finished and tool not in ("observe", "handback", "finish"):
            post = self.observe()
            if post.ok and post.observation is not None:
                result.observation = post.observation
            else:
                data = dict(result.data or {})
                data["after_error"] = post.error
                result.data = data
                if post.guard:
                    result.guard["after_guard"] = post.guard
                if result.timing_ms and post.timing_ms:
                    base = dict(result.timing_ms)
                    base["after_look"] = post.timing_ms.get("total")
                    result.timing_ms = base
                # A lost post-action read is a failed guard, not a success: the action already
                # happened, so the result is not ok and no authorization survives the lost frame.
                result.ok = False
                result.error = post.error or "post_action_observation_failed"
                result.guard = {**(result.guard or {}),
                                "guard": "post_action_observation_failed",
                                "after_error": post.error}
                result.observation = None
                self.last_observation = None
                self.last_frame = None
        return result

    def move(self, direction: Any, count: int = 1, *, decision: str = "deterministic",
             expected: Any = None) -> ToolResult:
        refused = self._refuse_finished()
        if refused:
            return refused
        start = time.monotonic()
        direction = str(direction or "").strip().lower()
        if direction not in ALLOWED_DIRECTIONS:
            return ToolResult(ok=False, error=f"move: direction {direction!r} is not an arrow key",
                              guard={"guard": "bad_direction"}, timing_ms=self._elapsed(start),
                              observation=self.last_observation)
        try:
            count = int(count)
        except (TypeError, ValueError):
            count = 1
        if count < 1 or count > 20:
            return ToolResult(ok=False, error=f"move: count {count!r} out of range 1..20",
                              guard={"guard": "bad_count"}, timing_ms=self._elapsed(start),
                              observation=self.last_observation)
        obs, refused = self._current_guard()
        if refused:
            return refused
        screen = obs.screen
        spec = (getattr(self.pilot, "spec", None) or (lambda *_a, **_k: {}))(screen) or {}
        forbidden = {str(k).lower() for k in spec.get("forbidden_keys", [])}
        if direction in forbidden:
            return ToolResult(ok=False, error=f"move: {direction} is forbidden on {screen}",
                              guard={"guard": "forbidden_key", "screen": screen},
                              timing_ms=self._elapsed(start), observation=obs)
        value, result = self._call_pilot("move", self.pilot.press, direction, times=count)
        if result.guard is None:
            result.guard = {"guard": "pilot_press"}
        return self._after_action(tool="move", decision=decision, expected=expected,
                                  result=result)

    def confirm(self, screen: str, label: str, *, decision: str = "deterministic",
                expected: Any = None, wait: float = 1.0, continue_for: Any = None) -> ToolResult:
        refused = self._refuse_finished()
        if refused:
            return refused
        obs, refused = self._current_guard(screen)
        if refused:
            return refused
        kwargs: dict[str, Any] = {"wait": wait}
        if continue_for is not None:
            kwargs["continue_for"] = continue_for
        _value, result = self._call_pilot("confirm", self.pilot.confirm_on, screen, label, **kwargs)
        if result.guard is None:
            result.guard = {"guard": "pilot_confirm_on", "screen": screen, "label": label}
        else:
            result.guard = {"tool": "confirm", "guard": "pilot_confirm_on", **result.guard}
        return self._after_action(tool="confirm", decision=decision, expected=expected,
                                  result=result)

    def _dismiss_refusal(self, obs: Observation) -> str | None:
        screen = obs.screen
        if screen is None or screen == observe_mod.UNKNOWN:
            return "no known screen to dismiss"
        spec = {}
        spec_fn = getattr(self.pilot, "spec", None)
        if callable(spec_fn):
            try:
                spec = spec_fn(screen) or {}
            except Exception:                 # noqa: BLE001
                spec = {}
        if spec.get("forbidden"):
            return f"{screen} is a forbidden screen; nothing is dismissed on it"
        if spec.get("never_select"):
            return f"{screen} is never_select: nothing is dismissed on it"
        if spec.get("quit_guard") or spec.get("loads_franchise"):
            return f"{screen} guards a quit or a franchise load; Space is not pressed on it"
        exits = spec.get("exits") or {}
        dismiss_exit = any(
            step and str(step[0]) == "dismiss"
            for steps in exits.values() for step in (steps or []))
        if not dismiss_exit:
            return (f"{screen} is not a screen whose exit is `dismiss`: Space is pressed only on "
                    "a catalogued dialog whose focused default is its one way on")
        forbidden = spec.get("forbidden_keys") or []
        keys = getattr(self.pilot, "key_name", None)
        select_key = keys("select") if callable(keys) else "select"
        banned = {str(k).lower() for k in forbidden}
        if callable(keys):
            banned |= {str(keys(k)).lower() for k in forbidden}
        if str(select_key).lower() in banned or "select" in banned or "space" in banned:
            return f"Space is a forbidden key on {screen}: nothing is dismissed there"
        return None

    def dismiss(self, screen: str | None = None, *, decision: str = "deterministic",
                expected: Any = None) -> ToolResult:
        refused = self._refuse_finished()
        if refused:
            return refused
        obs, refusal = self._current_guard(screen)
        if refusal:
            return refusal
        why = self._dismiss_refusal(obs)
        if why:
            return ToolResult(ok=False, error=why,
                              guard={"guard": "dismiss_refused", "screen": obs.screen},
                              observation=obs)
        _value, result = self._call_pilot("dismiss", self.pilot.dismiss, screen)
        if result.guard is None:
            result.guard = {"guard": "pilot_dismiss"}
        return self._after_action(tool="dismiss", decision=decision, expected=expected,
                                  result=result)

    def back(self, from_screen: str | None = None, *, policy_id: str = "modal_interrupt",
             decision: str = "deterministic", expected: Any = None) -> ToolResult:
        refused = self._refuse_finished()
        if refused:
            return refused
        start = time.monotonic()
        obs, refusal = self._current_guard(from_screen)
        if refusal:
            return refusal
        screen = obs.screen
        try:
            policy = recovery.by_id(policy_id)
        except KeyError:
            return ToolResult(ok=False, error=f"back: unknown recovery policy {policy_id!r}",
                              guard={"guard": "unknown_policy"}, observation=obs)
        if policy.tool != "back" or policy.id != "modal_interrupt":
            return ToolResult(ok=False, error=f"back: policy {policy_id!r} is not a Back policy",
                              guard={"guard": "policy_not_back"}, observation=obs)
        if screen not in recovery.MODAL_INTERRUPT_SCREENS:
            return ToolResult(ok=False,
                              error=f"back: {screen!r} is not a catalogued modal interrupt screen",
                              guard={"guard": "not_catalogued_modal"}, observation=obs)
        spec = {}
        spec_fn = getattr(self.pilot, "spec", None)
        if callable(spec_fn):
            try:
                spec = spec_fn(screen) or {}
            except Exception:                 # noqa: BLE001
                spec = {}
        if spec.get("no_back_recovery"):
            return ToolResult(ok=False, error=f"back: {screen} opts out with no_back_recovery",
                              guard={"guard": "no_back_recovery", "screen": screen},
                              observation=obs)
        try:
            from tools.madden_pilot.navigate import BACK_RECOVERY_SCREENS
            back_screens = tuple(BACK_RECOVERY_SCREENS)
        except Exception:                     # noqa: BLE001
            back_screens = ("ADVANCE_MENU",)
        if screen not in back_screens and not spec.get("back_on_timeout"):
            return ToolResult(ok=False,
                              error=f"back: {screen} has no catalogued Back recovery exit",
                              guard={"guard": "not_back_recovery_screen", "screen": screen},
                              observation=obs)
        if screen not in back_screens and getattr(self.pilot, "_back_cleared", False):
            return ToolResult(ok=False,
                              error=f"back: {screen} is blocked after a confirming Space",
                              guard={"guard": "back_confirm_block", "screen": screen},
                              observation=obs)
        ok, why = self.recovery_budget.allowed(policy_id, screen, now=self.clock())
        if not ok:
            self.recovery_budget.note_refusal(policy_id)
            return ToolResult(ok=False, error=f"back: recovery budget {why}",
                              guard={"guard": "recovery_budget", "reason": why},
                              observation=obs)
        back_recover = getattr(self.pilot, "back_recover", None)
        if not callable(back_recover):
            return ToolResult(ok=False,
                              error="back: pilot exposes no guarded back_recover path",
                              guard={"guard": "back_recover_unavailable", "screen": screen},
                              observation=obs)
        try:
            pressed = back_recover(screen, "agent modal_interrupt")
        except Exception as exc:  # noqa: BLE001
            guard = _guard_from_exc(exc)
            self.trace.guard(tool="back", **guard)
            return ToolResult(ok=False, error=_err_text(exc), guard=guard,
                              timing_ms=self._elapsed(start), observation=obs)
        if not pressed:
            return ToolResult(ok=False,
                              error=f"back: pilot refused Back on {screen}",
                              guard={"guard": "back_recovery_refused", "screen": screen},
                              timing_ms=self._elapsed(start), observation=obs)
        self.recovery_budget.spend(policy_id, screen, now=self.clock())
        self.trace.recovery(policy_id=policy_id, screen=screen, action="back",
                            tool="back", effect="key", source=decision)
        result = ToolResult(ok=True, timing_ms=self._elapsed(start),
                            guard={"guard": "pilot_back_recover", "screen": screen,
                                   "policy_id": policy_id})
        result.observation = obs
        return self._after_action(tool="back", decision=decision, expected=expected,
                                  result=result)

    def goto(self, target: str, *, decision: str = "deterministic", expected: Any = None,
             **kwargs: Any) -> ToolResult:
        refused = self._refuse_finished()
        if refused:
            return refused
        start = time.monotonic()
        safety = self._state_safety()
        if safety:
            return safety
        if self.last_observation is not None and self.last_observation.cover:
            return ToolResult(ok=False, error="goto refused: covered_frame",
                              guard={"guard": "covered_frame"},
                              timing_ms=self._elapsed(start), observation=self.last_observation)
        allowed_kwargs = {k: v for k, v in kwargs.items()
                          if k in ("timeout", "allow_quit", "hop_timeout", "poll",
                                   "max_hops", "landing_guard")}
        value, result = self._call_pilot("goto", self.pilot.goto, target, **allowed_kwargs)
        if result.guard is None:
            result.guard = {"guard": "pilot_goto", "target": target}
        exp = self._set_expected(expected if expected is not None else (target,))
        if result.ok:
            frame = getattr(self.pilot, "frame", None) or value
            screen = getattr(self.pilot, "screen", None) or target
            obs = observe_mod.build(self.pilot, frame, screen, expected=exp)
            self.last_frame = frame
            self.last_observation = obs
            result.observation = obs
        result.timing_ms = {**(result.timing_ms or {}), **self._elapsed(start)}
        self.trace.action(tool="goto", decision=decision, expected=list(exp), ok=result.ok,
                          error=result.error)
        self.trace.expectation(tool="goto", expected=list(exp))
        self._last_action = {"tool": "goto", "decision": decision, "target": target,
                             "expected": list(exp), "ok": result.ok}
        return result

    def launch(self, pack: str | None = None, *, decision: str = "deterministic",
               expected: Any = None, **kwargs: Any) -> ToolResult:
        refused = self._refuse_finished()
        if refused:
            return refused
        start = time.monotonic()
        safety = self._state_safety()
        if safety:
            return safety
        try:
            from tools.madden_pilot import jobs
            call_kwargs = dict(kwargs)
            if pack is not None:
                call_kwargs["pack"] = pack
            value, result = self._call_pilot("launch", jobs.launch, self.pilot, **call_kwargs)
        except Exception as exc:  # noqa: BLE001
            return ToolResult(ok=False, error=f"launch: {type(exc).__name__}: {exc}",
                              guard={"guard": "launch_error"}, timing_ms=self._elapsed(start))
        if result.ok:
            data = dict(result.data or {})
            data["result"] = value if isinstance(value, (dict, str, int, float, bool)) or value is None else str(value)
            result.data = data
        result.guard = result.guard or {"guard": "jobs_launch"}
        return self._after_action(tool="launch", decision=decision, expected=expected,
                                  result=result, observe_after=False)

    def click_ea_splash(self, phrase: str = "", anchors: Any = None, *,
                        decision: str = "deterministic") -> ToolResult:
        refused = self._refuse_finished()
        if refused:
            return refused
        start = time.monotonic()
        try:
            from tools.madden_pilot import jobs
            enabled = (str(jobs.env("MU_PILOT_OFFLINE_CONTINUE", "") or "").strip()
                       in ("1", "true", "yes", "on")
                       and str(jobs.env("MU_BOX", "") or "").strip().lower() == "pc2")
        except Exception:                     # noqa: BLE001
            enabled = False
        if not enabled:
            return ToolResult(ok=False,
                              error="click_ea_splash disabled: requires MU_PILOT_OFFLINE_CONTINUE=1 and MU_BOX=pc2",
                              guard={"guard": "offline_continue_disabled"},
                              timing_ms=self._elapsed(start))
        anchor_list = list(anchors or [])
        if not phrase or not anchor_list:
            return ToolResult(ok=False, error="click_ea_splash requires a phrase and anchors",
                              guard={"guard": "offline_continue_missing_anchors"},
                              timing_ms=self._elapsed(start))
        argv = ["click", "--screen", "--phrase", str(phrase)]
        for anchor in anchor_list:
            argv.extend(["--anchor", str(anchor)])
        value, result = self._call_pilot("click_ea_splash", self.pilot.driver.call, argv)
        if result.guard is None:
            result.guard = {"guard": "driver_click_ea_splash"}
        return self._after_action(tool="click_ea_splash", decision=decision, expected=None,
                                  result=result, observe_after=False)

    def read_save(self, save: str, *, managed: bool = False) -> ToolResult:
        refused = self._refuse_finished()
        if refused:
            return refused
        start = time.monotonic()
        try:
            from tools.madden_pilot import jobs
        except Exception as exc:  # noqa: BLE001
            return ToolResult(ok=False, error=f"read_save: jobs unavailable: {exc}",
                              guard={"guard": "jobs_unavailable"}, timing_ms=self._elapsed(start))
        refusal = jobs.save_name_refusal(save, managed=managed, verb="read")
        if refusal:
            return ToolResult(ok=False, error=refusal,
                              guard={"guard": "save_name_refusal", "save": save},
                              timing_ms=self._elapsed(start))
        try:
            folder = jobs.saves_dir()
            path = Path(folder) / str(save)
            header = jobs._save_header(path)
        except Exception as exc:  # noqa: BLE001
            return ToolResult(ok=False, error=f"read_save: {type(exc).__name__}: {exc}",
                              guard={"guard": "save_read_failed"}, timing_ms=self._elapsed(start))
        self.trace.decision(kind="read_save", save=save, header=header)
        return ToolResult(ok=True, timing_ms=self._elapsed(start),
                          guard={"guard": "read_only", "save": save},
                          data={"save": save, "header": header})

    def read_windows(self) -> ToolResult:
        refused = self._refuse_finished()
        if refused:
            return refused
        start = time.monotonic()
        driver = getattr(self.pilot, "driver", None)
        call = getattr(driver, "call", None)
        if call is None:
            return ToolResult(ok=False, error="read_windows: no driver",
                              guard={"guard": "no_driver"}, timing_ms=self._elapsed(start))
        value, result = self._call_pilot("read_windows", call, ["windows"])
        if not result.ok:
            return result
        out = value if isinstance(value, dict) else {}
        windows = [w for w in (out.get("windows") or []) if isinstance(w, dict)]
        foreground = next((w.get("title") for w in windows if w.get("foreground")), None)
        game = next((w for w in windows if str(w.get("exe") or "").lower() == "madden27.exe"), None)
        partial = []
        game_rect = (game or {}).get("rect")
        words = getattr(self.last_frame, "words", None) if self.last_frame is not None else None
        if windows and game_rect:
            try:
                from tools.madden_pilot import occlusion
                partial = occlusion.partial_covers(windows, game_rect, words)
            except Exception:                 # noqa: BLE001
                partial = []
        result.timing_ms = {**(result.timing_ms or {}), **self._elapsed(start)}
        result.guard = {"guard": "read_only", "windows": len(windows)}
        result.data = {"windows": windows, "foreground_owner": foreground,
                       "game_rect": game_rect, "partial_covers": partial}
        return result

    def record(self, seconds: float = 5.0, fps: int = 5, directory: Any = None) -> ToolResult:
        refused = self._refuse_finished()
        if refused:
            return refused
        start = time.monotonic()
        try:
            from tools.madden_pilot import capture
            target = Path(directory) if directory else Path(getattr(self.pilot, "run_dir", ".")) / "clips"
            value = capture.capture(target, float(seconds), fps=int(fps))
        except Exception as exc:  # noqa: BLE001
            return ToolResult(ok=False, error=f"record: {type(exc).__name__}: {exc}",
                              guard={"guard": "capture_failed"}, timing_ms=self._elapsed(start))
        data = value if isinstance(value, dict) else {"result": str(value)}
        return ToolResult(ok=True, timing_ms=self._elapsed(start),
                          guard={"guard": "record_no_key"}, data=data)

    def handback(self, reason: str = "", evidence: Any = None, next_actions: Any = None,
                 expected_vs_observed: dict | None = None) -> ToolResult:
        start = time.monotonic()
        obs = self.last_observation
        next_list = list(next_actions or [])
        if not next_list:
            next_list = ["inspect the latest frame and hand back to a human with the evidence"]
        payload = {
            "reason": str(reason or "handback"),
            "next": next_list,
            "evidence": evidence,
            "expected_vs_observed": expected_vs_observed or {
                "expected": list(obs.expected) if obs else [],
                "observed": obs.screen if obs else None,
            },
            "observation": obs.as_dict() if obs is not None else None,
            "model": obs.model if obs is not None else None,
            "time": time.time(),
        }
        path = None
        try:
            run_dir = Path(getattr(self.pilot, "run_dir", ".") or ".")
            run_dir.mkdir(parents=True, exist_ok=True)
            path = run_dir / "handback.json"
            path.write_text(json.dumps(payload, indent=1, default=str), encoding="utf-8")
        except OSError:
            path = None
        self.finished = True
        self.trace.handback(reason=payload["reason"], next=next_list,
                            expected_vs_observed=payload["expected_vs_observed"],
                            path=None if path is None else str(path))
        return ToolResult(ok=True, observation=obs, timing_ms=self._elapsed(start),
                          guard={"guard": "terminal_handback", "no_key": True},
                          data={"handback": payload, "path": None if path is None else str(path)})

    def finish(self, reason: str = "done", evidence: Any = None, next_actions: Any = None) -> ToolResult:
        start = time.monotonic()
        self.finished = True
        payload = {"reason": str(reason or "done"), "evidence": evidence,
                   "next": list(next_actions or [])}
        self.trace.finish(**payload)
        return ToolResult(ok=True, observation=self.last_observation,
                          timing_ms=self._elapsed(start),
                          guard={"guard": "terminal_finish", "no_key": True},
                          data=payload)


def _semantic_region(name: str) -> list[float]:
    if name == "header":
        return [0, 0, 1.0, 0.25]
    if name == "rail":
        return [0, 0, 0.35, 1.0]
    if name == "footer":
        return [0, 0.85, 1.0, 0.15]
    return [0, 0, 1.0, 1.0]


class Supervisor:
    """Deterministic-first supervisor over a :class:`ToolGateway`.

    ``state`` is a plain JSON-serialisable dict (mode/mission/phase/expected/plan/next_action
    /deadline_s/...). The supervisor keeps no hidden globals: given a fake gateway/VLM and the
    same state it makes the same decisions.
    """

    def __init__(self, gateway: ToolGateway, *, state: dict | None = None,
                 trace: Any = None, mode: str | None = None):
        self.gateway = gateway
        self.state = dict(state or {})
        self.trace = trace if trace is not None else gateway.trace
        # Serialized state never elevates the mode: the gateway's configured mode is authoritative
        # unless the caller explicitly constructs this Supervisor with a mode.
        chosen = mode if mode in MODES else gateway.mode
        self.mode = chosen if chosen in MODES else "off"
        self.state["mode"] = self.mode
        try:
            self.gateway._agent_state = self.state
        except Exception:                     # noqa: BLE001
            pass
        self.state.setdefault("step_count", 0)
        self.state.setdefault("history", [])
        if "expected" in self.state:
            exp = self.state.get("expected") or ()
            if isinstance(exp, str):
                exp = (exp,)
            self.gateway.expected = tuple(str(e) for e in exp)

    # ------------------------------------------------------------------ helpers
    def _record_history(self, decision: dict) -> None:
        history = list(self.state.get("history") or [])
        history.append({"step": self.state.get("step_count"), "kind": decision.get("kind"),
                        "tool": decision.get("tool"), "source": decision.get("source")})
        self.state["history"] = history[-50:]

    def _decision(self, kind: str, **fields: Any) -> dict:
        decision = {"kind": kind, **fields}
        self.trace.decision(**decision)
        self._record_history(decision)
        return decision

    def _deterministic_action(self, obs: Observation) -> dict | None:
        policy = self.state.get("deterministic_policy")
        if callable(policy):
            try:
                action = policy(obs, self.state)
            except Exception:                 # noqa: BLE001
                action = None
            if isinstance(action, dict):
                return action
        action = self.state.get("next_action")
        if isinstance(action, dict):
            return action
        plan = self.state.get("plan")
        if isinstance(plan, list) and plan:
            head = plan[0]
            if isinstance(head, dict):
                return head
        return None

    def _uncertain(self, obs: Observation) -> tuple[bool, str]:
        return _uncertain_observation(obs)

    def _model_suppressed(self, obs: Observation) -> str | None:
        if self.state.get("forbidden") or self.state.get("safety_refusal"):
            return "forbidden_or_safety_refusal"
        if obs.cover:
            return "covered_frame"
        if self.state.get("no_model") or self.state.get("in_game"):
            return "model_suppressed"
        try:
            from tools.madden_pilot.navigate import GAME_STATE_SCREENS
            game_screens = set(GAME_STATE_SCREENS)
        except Exception:                     # noqa: BLE001
            game_screens = {"GAME_PREGAME_READY", "GAME_KICKOFF", "GAME_PLAY_CALL",
                            "PAUSE_MENU", "SUPERSIM_MENU"}
        if obs.screen in game_screens or obs.screen in ("SIM_LIVE", "GAME_PLAY_MODES"):
            return "game_state_screen"
        return None

    def _invoke(self, tool: str, args: dict | None) -> ToolResult:
        name = str(tool or "").strip()
        if name in FORBIDDEN_TOOL_NAMES:
            return ToolResult(ok=False, error=f"tool {name!r} is not available to the supervisor",
                              guard={"guard": "raw_input_refused", "tool": name},
                              observation=self.gateway.last_observation)
        if name == "vlm_describe":
            return ToolResult(
                ok=False,
                error="vlm_describe is not a deterministic action; the supervisor's checked "
                      "model branch is the only dispatch path",
                guard={"guard": "model_dispatch_refused", "tool": "vlm_describe"},
                observation=self.gateway.last_observation)
        if name not in GATEWAY_TOOLS or not hasattr(self.gateway, name):
            return ToolResult(ok=False, error=f"unknown tool {name!r}",
                              guard={"guard": "unknown_tool"}, observation=self.gateway.last_observation)
        args = dict(args or {})
        bad = {"key", "keys", "x", "y", "click", "coords", "screen_x", "screen_y"} & set(args)
        if bad:
            return ToolResult(ok=False, error=f"raw input args refused: {sorted(bad)}",
                              guard={"guard": "raw_input_refused"},
                              observation=self.gateway.last_observation)
        try:
            return getattr(self.gateway, name)(**args)
        except TypeError as exc:
            return ToolResult(ok=False, error=f"bad arguments for {name}: {exc}",
                              guard={"guard": "bad_arguments"},
                              observation=self.gateway.last_observation)

    def _execute_deterministic(self, action: dict, obs: Observation) -> SupervisorResult:
        tool = str(action.get("tool") or "")
        args = action.get("args") if isinstance(action.get("args"), dict) else {
            k: v for k, v in action.items() if k not in ("tool", "args", "source", "expected")}
        expected = action.get("expected")
        if tool in PRESS_TOOLS:
            refusal = None
            if self.state.get("forbidden") or self.state.get("safety_refusal"):
                refusal = ("forbidden_or_safety_refusal",
                           "action refused before dispatch: forbidden_or_safety_refusal")
            elif obs.cover:
                refusal = ("covered_frame",
                           "action refused before dispatch: a foreign window covers the game")
            if refusal:
                guard_name, message = refusal
                decision = self._decision("action_refused", tool=tool, args=args,
                                          source="deterministic", screen=obs.screen,
                                          reason=guard_name)
                result = ToolResult(ok=False, error=message,
                                    guard={"guard": guard_name, "tool": tool},
                                    observation=obs)
                self.state["last_screen"] = obs.screen
                return SupervisorResult(ok=False, decision=decision, action=result,
                                        observation=obs)
        decision = self._decision("tool", tool=tool, args=args, source="deterministic",
                                  screen=obs.screen)
        if expected is not None:
            self.gateway.expected = tuple(expected) if not isinstance(expected, str) else (expected,)
        if tool in ("handback", "finish"):
            pass
        result = self._invoke(tool, args)
        if tool == "handback":
            result = result or ToolResult(ok=True)
        self.state["last_screen"] = result.observation.screen if result.observation else obs.screen
        done = tool in ("handback", "finish") or (result.ok and self.gateway.finished)
        return SupervisorResult(ok=result.ok, decision=decision, action=result,
                                observation=result.observation or self.gateway.last_observation,
                                done=done)

    def _handback_unresolved(self, obs: Observation, why: str, proposal: FrameProposal | None = None,
                             evidence: Any = None) -> SupervisorResult:
        next_actions = ([f"close or dismiss the blocking window named in partial_covers"]
                        if (obs.cover or obs.partial_covers) else
                        ["inspect the latest frame and hand back to a human with the evidence"])
        result = self.gateway.handback(reason=f"unresolved screen {obs.screen}: {why}",
                                       evidence=evidence if evidence is not None else {
                                           "screen": obs.screen, "known_unknown": obs.known_unknown,
                                           "candidates": [c.as_dict() for c in obs.candidates[:3]],
                                           "proposal": proposal.as_dict() if proposal else None,
                                       },
                                       next_actions=next_actions)
        decision = self._decision("handback", reason=why, screen=obs.screen,
                                  source="deterministic")
        return SupervisorResult(ok=result.ok, decision=decision, action=result,
                                observation=obs or self.gateway.last_observation,
                                proposal=proposal, done=True)

    def _execute_recovery(self, policy: recovery.RecoveryPolicy, obs: Observation,
                          proposal: FrameProposal | None, *, name: str | None = None) -> SupervisorResult:
        if policy.id == "modal_interrupt":
            # ToolGateway.back owns the recovery budget and routes through Pilot.back_recover;
            # its own ledger and the pilot's guard/back_to state are the only authorities.
            action = self.gateway.back(from_screen=obs.screen, policy_id="modal_interrupt",
                                       decision=name or "deterministic",
                                       expected=obs.expected or self.state.get("expected"))
            if not action.ok:
                return self._handback_unresolved(
                    obs, f"recovery modal_interrupt refused: {action.error}", proposal)
            decision = self._decision("recovery", policy_id=policy.id,
                                      source=name or "deterministic", screen=obs.screen,
                                      trigger=policy.trigger)
            return SupervisorResult(ok=True, decision=decision, action=action,
                                    observation=(action.observation or self.gateway.last_observation),
                                    proposal=proposal)
        ok, why = self.gateway.recovery_budget.allowed(policy.id, obs.screen, now=self.gateway.clock())
        if not ok:
            self.gateway.recovery_budget.note_refusal(policy.id)
            self._decision("recovery_refused", policy_id=policy.id, reason=why, screen=obs.screen)
            return self._handback_unresolved(obs, f"recovery {policy.id} refused: {why}", proposal)
        self.gateway.recovery_budget.spend(policy.id, obs.screen, now=self.gateway.clock())
        self.trace.recovery(policy_id=policy.id, screen=obs.screen, effect=policy.effect,
                            tool=policy.tool, source=name or "deterministic")
        decision = self._decision("recovery", policy_id=policy.id, source=name or "deterministic",
                                  screen=obs.screen, trigger=policy.trigger)
        action: ToolResult | None = None
        if policy.id == "settle_region":
            action = self.gateway.observe(fresh=True)
        elif policy.id == "wait_expected":
            expected = obs.expected or self.gateway.expected or self.state.get("expected") or ()
            timeout = float(self.state.get("deadline_s") or 5.0)
            action = self.gateway.wait_until(timeout_s=timeout, screens=list(expected),
                                             poll_s=float(self.state.get("poll_s", 0.5)))
        elif policy.id == "known_unknown_wait":
            timeout = float(self.state.get("unknown_max_s") or 5.0)
            action = self.gateway.wait_until(timeout_s=timeout, until="screen_change",
                                             poll_s=float(self.state.get("poll_s", 0.5)))
        elif policy.id == "occlusion_audit":
            action = self.gateway.read_windows()
        elif policy.id == "handback_evidence":
            action = self.gateway.handback(
                reason=f"model proposed handback: {proposal.reason if proposal else 'no reason'}",
                evidence={"screen": obs.screen,
                          "proposal": proposal.as_dict() if proposal else None,
                          "partial_covers": list(obs.partial_covers)},
                next_actions=["inspect the latest frame and hand back to a human with the evidence"])
        elif policy.id == "launch_recover":
            action = self.gateway.launch()
        else:
            # game_restart/catalog_propose/refocus are not executed by a model proposal.
            return self._handback_unresolved(obs, f"policy {policy.id} is not executable here",
                                             proposal)
        done = policy.id in ("handback_evidence", "game_restart") or (
            action is not None and self.gateway.finished)
        return SupervisorResult(ok=True if action is None or action.ok else action.ok,
                                decision=decision, action=action,
                                observation=(action.observation if action and action.observation
                                             else self.gateway.last_observation),
                                proposal=proposal, done=done)

    def _model_step(self, obs: Observation, why: str) -> SupervisorResult:
        decision = self._decision("model_call", task="classify_frame", reason=why,
                                  screen=obs.screen, source="supervisor")
        result = self.gateway.vlm_describe("classify_frame")
        proposal = None
        if isinstance(result.data, dict):
            candidate = result.data.get("proposal")
            if isinstance(candidate, FrameProposal):
                proposal = candidate
            elif isinstance(candidate, dict):
                proposal = None
        if not result.ok or proposal is None:
            skipped = self._decision("model_skipped", reason=result.error or "no_proposal",
                                     screen=obs.screen)
            if self.mode == "fallback":
                return self._handback_unresolved(obs, f"model unavailable: {result.error}", proposal)
            return SupervisorResult(ok=False, decision=skipped, action=result,
                                    observation=self.gateway.last_observation or obs,
                                    proposal=proposal)
        if self.mode == "shadow":
            shadow_decision = self._decision("shadow_proposal", proposal=proposal.as_dict(),
                                             screen=obs.screen, acted=False)
            return SupervisorResult(ok=True, decision=shadow_decision, action=result,
                                    observation=self.gateway.last_observation or obs,
                                    proposal=proposal)
        # fallback: only the model-allowed recovery subset or a high-confidence known screen.
        # modal_interrupt requires the proposal to name the exact catalogued modal observed now;
        # an absent or mismatched screen never authorizes a Back.
        catalogued_modal = bool(
            obs.screen in recovery.MODAL_INTERRUPT_SCREENS
            and obs.screen != observe_mod.UNKNOWN
            and proposal.screen == obs.screen
            and not obs.cover)
        if proposal.recovery and recovery.model_allowed(proposal.recovery,
                                                        catalogued_modal=catalogued_modal):
            policy = recovery.by_id(proposal.recovery)
            return self._execute_recovery(policy, obs, proposal, name="vlm")
        if (proposal.screen and proposal.confidence >= 0.9 and
                proposal.screen not in ("UNKNOWN",)):
            decision = self._decision("model_screen_candidate", screen=proposal.screen,
                                      confidence=proposal.confidence, source="vlm",
                                      accepted=True, reason=proposal.reason)
            self.state["accepted_screen"] = proposal.screen
            self.state["accepted_confidence"] = proposal.confidence
            action = None
            if self.state.get("navigate_to_candidate"):
                action = self.gateway.goto(proposal.screen, decision="vlm",
                                           expected=(proposal.screen,))
            return SupervisorResult(ok=True, decision=decision, action=action,
                                    observation=self.gateway.last_observation or obs,
                                    proposal=proposal)
        self._decision("model_proposal_rejected", proposal=proposal.as_dict(),
                       screen=obs.screen, reason="low confidence, disallowed recovery or unknown screen")
        return self._handback_unresolved(
            obs, f"model proposal not actionable: {proposal.reason or 'no recovery'}",
            proposal)

    # ------------------------------------------------------------------ step
    def step(self) -> SupervisorResult:
        """Collect one decision and at most one tool action."""
        self.state["step_count"] = int(self.state.get("step_count", 0)) + 1
        obs = self.gateway.last_observation
        if obs is None or self.state.get("fresh_observe"):
            look = self.gateway.observe(fresh=bool(self.state.get("fresh_observe")))
            self.state["fresh_observe"] = False
            if not look.ok or look.observation is None:
                decision = self._decision("observe_failed", error=look.error,
                                          source="deterministic")
                return SupervisorResult(ok=False, decision=decision, action=look, done=True)
            obs = look.observation
        self.state["last_screen"] = obs.screen
        self.state["last_frame_id"] = obs.frame_id

        det = self._deterministic_action(obs)
        if det is not None:
            result = self._execute_deterministic(det, obs)
            if isinstance(self.state.get("plan"), list) and self.state["plan"]:
                if not self.state.get("keep_plan_head"):
                    self.state["plan"] = list(self.state["plan"][1:])
            if isinstance(self.state.get("next_action"), dict) and not self.state.get("keep_next_action"):
                self.state["next_action"] = None
            return result

        uncertain, why = self._uncertain(obs)
        if not uncertain:
            decision = self._decision("no_action", screen=obs.screen,
                                      reason="known screen, no deterministic action")
            return SupervisorResult(ok=True, decision=decision, observation=obs)

        suppressed = self._model_suppressed(obs)
        if suppressed:
            if suppressed in ("forbidden_or_safety_refusal", "covered_frame"):
                return self._handback_unresolved(
                    obs, f"model suppressed ({suppressed})",
                    evidence={"suppressed": suppressed, "screen": obs.screen,
                              "cover": obs.cover, "partial_covers": list(obs.partial_covers)})
            decision = self._decision("model_suppressed", reason=suppressed, screen=obs.screen)
            return SupervisorResult(ok=True, decision=decision, observation=obs)

        if self.mode in ("shadow", "fallback"):
            return self._model_step(obs, why)

        # off mode: no model; deterministic settle/handback only.
        if obs.header.dim or obs.header.proof == "unproven":
            result = self._execute_recovery(recovery.by_id("settle_region"), obs, None)
            return result
        if obs.cover or obs.partial_covers:
            result = self._execute_recovery(recovery.by_id("occlusion_audit"), obs, None)
            return result
        decision = self._decision("no_action", screen=obs.screen, reason=why,
                                  source="deterministic")
        return SupervisorResult(ok=True, decision=decision, observation=obs)

    # ------------------------------------------------------------------ run
    def run_until(self, predicate: Any, max_steps: int = 50) -> SupervisorResult:
        """Step until ``predicate`` matches, the run ends, or ``max_steps`` is reached."""
        last = SupervisorResult(ok=True, decision={"kind": "no_steps"}, done=False)
        steps = max(0, int(max_steps))
        for _ in range(steps):
            last = self.step()
            if self._predicate(predicate, last):
                last.predicate_met = True
                return last
            if last.done or not last.ok:
                return last
        return last

    @staticmethod
    def _predicate(predicate: Any, result: SupervisorResult) -> bool:
        if predicate is None:
            return False
        if isinstance(predicate, str):
            key = predicate.strip().lower()
            if key == "done":
                return bool(result.done)
            if key == "handback":
                return result.decision.get("kind") == "handback"
            if key.startswith("screen:"):
                want = predicate.split(":", 1)[1].strip()
                return bool(result.observation and result.observation.screen == want)
            if key == "known":
                return bool(result.observation and result.observation.screen != observe_mod.UNKNOWN)
            return False
        if callable(predicate):
            obs = result.observation
            try:
                return bool(predicate(obs))
            except (AttributeError, TypeError):
                try:
                    return bool(predicate(result))
                except Exception:             # noqa: BLE001
                    return False
            except Exception:                 # noqa: BLE001
                return False
        return False
