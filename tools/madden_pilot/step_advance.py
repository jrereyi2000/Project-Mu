"""Stepped advance engine for the Madden pilot (PILOT_STEP_ADVANCE_PLAN §2.1-§2.5).

Every CLI call is one bounded step against a run directory that outlives the process:

    result = start_step_session("watch-game", "CAREER-TUNE-V043", run_dir)
    result = execute_step(run_dir, "key", key="escape")
    result = execute_step(run_dir, "wait", seconds=5, until_change=True)
    result = execute_step(run_dir, "confirm", target="CHANGE OF POSSESSION")
    result = execute_step(run_dir, "finish")

`run_dir` holds `step_state.json` (reloaded and atomically overwritten on every call),
`handback.json` (written whenever a step completes or pauses for an agent decision),
`steps/NNNN_<screen>.png|.json` (numbered on across calls through `Pilot(initial_step=...)`),
`result.json` (only when `finish` completes cleanly), `stop.json` (only on a hard safety block)
and `ready.json` (`write-ready`, the mod-check driver's recording marker).

Safety is re-validated on **every** call, not just at start (plan §2.5):

* the save-name policy: `CAREER-MUBASE` is always refused; `watch-game`/`advance` accept
  `CAREER-TUNE-*` only; `sim-season` accepts `CAREER-TUNE-*`, or a `CAREER-MU*` managed save
  only with `--managed` (the rule `jobs.save_name_refusal` already holds);
* a running `pipeline.watch_save` refuses the call (the `watcher` hook, `jobs.watcher_running`
  by default);
* the catalog's `never_select` and `forbidden_keys`, `EXIT TO DESKTOP`/`NO` on a quit modal, and
  `PLAY SEASON GAME` outside watch-game mode are refused before any key is sent;
* `confirm --allow-space` presses Space only on the measured screens whose control has no OCR
  label (`ALLOW_SPACE_SCREENS`: `GAME_PREGAME_PIVOT` and the `GAME_KICKOFF` hold), never on
  `UNKNOWN`, a screen with a named label, a quit guard or a franchise load (Q1 is open, so
  `GAME_PLAY_CALL` is refused);
* a `stopped` session refuses every action that sends a key, and allows only the no-key
  observations `look`/`wait`/`step-status` (Q2: there is no leave path yet, so `finish` and
  `write-ready` are refused and `stop.json` stays);
* a `done` session stays `done` through a `look`, and a refused input on it is an Argument
  refusal that writes nothing (it never turns a finished session into a safety stop);
* a non-safety `PilotStop(Stuck|Unknown)` (an unreadable selection, a blank transient frame) is
  *not* a crash: `stop.json` is removed and `handback.json` written, so the agent keeps control.

The PC is injectable exactly as it is for `Pilot`/`jobs`: pass a `driver` (any object with
`call(cmd) -> dict` speaking win_agent's commands) and, for the dry run/tests, a
`highlight_reader`, `sleep` and `clock`. With no driver the real Windows driver is used, so the
module imports and is tested with no CLI and no Windows.
"""
from __future__ import annotations

import datetime
import json
import os
import re
import shutil
import time
from pathlib import Path

from tools.madden_pilot import screens, sim
from tools.madden_pilot.navigate import Forbidden, Pilot, PilotStop, Stuck, Unknown
from tools.madden_pilot.screens import UNKNOWN, label_match, load_catalog, norm

STATE_FILE = "step_state.json"
HANDBACK_FILE = "handback.json"
RESULT_FILE = "result.json"
STOP_FILE = "stop.json"
READY_FILE = "ready.json"
STEPS_DIRNAME = "steps"
STATE_VERSION = 1

MODES = ("watch-game", "sim-season", "advance")
BOUNDARIES = ("action", "clock", "play")
ACTIONS = ("look", "wait", "key", "confirm", "goto", "sim-chunk", "write-ready", "finish")
# Actions that send input (a stopped or finished session refuses these).
INPUT_ACTIONS = ("key", "confirm", "goto", "sim-chunk")
# Actions still allowed on a stopped session. Only the ones that press nothing: Q2 (may a stopped
# session write the recording marker or leave?) is open, so `write-ready` and `finish` are out.
SAFE_WHEN_STOPPED = ("look", "wait", "step-status")
# The only screens where a word-guarded Space may be pressed without a named label: both are
# measured screens whose own control does not OCR as a label (plan §2.2). Q1 (the half's last
# snap on GAME_PLAY_CALL) is open, so that screen is not here.
ALLOW_SPACE_SCREENS = ("GAME_PREGAME_PIVOT", "GAME_KICKOFF")

KEY_NAMES = frozenset({"up", "down", "left", "right", "z", "c", "escape", "esc",
                       "backspace", "pgup", "pgdn"})
WAIT_MAX_SECONDS = 30
GOTO_MAX_STEPS = 8
HOLD_MIN, HOLD_MAX = 0.1, 2.0
MAX_ALLOW_SPACE = 20              # allow_space presses in one session (the spike's own cap style)
MAX_HISTORY = 200
MAX_WAIT_LOOKS = WAIT_MAX_SECONDS + 1

SIM_KINDS = ("week", "supersim-quarter", "supersim-cop", "supersim-play", "autosave-copy")
PLAY_SEASON_GAME = "PLAY SEASON GAME"
WATCH_TARGETS = ("kickoff", "halftime", "supersim")
SIM_TARGETS = ("regular-season-end", "playoffs-end")

INITIAL_PHASE = {"watch-game": "OPEN_GAME", "sim-season": "LOAD", "advance": "LOAD"}
PHASES = {
    "watch-game": ("OPEN_GAME", "PREGAME", "KICKOFF", "IN_GAME", "TARGET_REACHED", "READY_HOLD",
                   "QUIT", "DONE"),
    "sim-season": ("LOAD", "ADVANCE_WEEK", "AUTOSAVE", "QUIT", "DONE"),
    "advance": ("LOAD", "SINGLE_STOP", "AUTOSAVE", "QUIT", "DONE"),
}
HUB_SCREENS = ("HUB_WEEKLY", "HUB_GAMEDAY", "HUB_OTHER", "HUB_WEEKLY_DRAFT_CARD", "HUB_BYE",
               "LIVE_EVENT_FRENZY", "LIVE_EVENT_FRENZY_MODAL", "FREE_AGENCY_ENDED", "DRAFT_HUB",
               "DRAFT_LAUNCH", "HUB_WEEKLY_DRAFT_CARD")
MENU_LANDINGS = ("FRANCHISE_LIST", "MAIN_MENU", "MAIN_MENU_RAIL", "FRANCHISE_LANDING")

_SAVE_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_\-]*")
_QUARTER_WORDS = {1: "1ST", 2: "2ND", 3: "3RD", 4: "4TH", "OT": "OT"}


# ------------------------------------------------------------------------------- helpers
def _jobs():
    """`tools.madden_pilot.jobs`, imported lazily so jobs can import this module in turn."""
    from tools.madden_pilot import jobs
    return jobs


def _now():
    return datetime.datetime.now().isoformat(timespec="seconds")


def _atomic_write(path, payload):
    """Write JSON through a sibling temp file and `os.replace` (plan §2.1: atomic state)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, indent=1, default=str), encoding="utf-8")
    os.replace(tmp, path)
    return path


def _read_json(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _remove(path):
    try:
        Path(path).unlink()
    except FileNotFoundError:
        pass
    except OSError:
        pass


def _tile(save):
    text = str(save or "")
    return text[len("CAREER-"):] if text.upper().startswith("CAREER-") else text


def _franchise_refusal(save, franchise):
    """`jobs.sim_season`'s in-place franchise rule (`jobs.py:1563-1574`), shared by `step-start`
    and every later call through `StepGuard.save_refusal`.

    Only a tile of the save's own class may be driven in place, and a `MU` save only its own
    tile: another `MU-*` is a franchise this run was not told to drive (P7-00e F1 / M-0814), and
    `CAREER-MUBASE` must never be accepted. A `TUNE` save keeps jobs' rule: any `TUNE-*` tile.
    """
    if not franchise:
        return None
    tile = norm(_tile(franchise))
    wanted = "MU" if str(save or "").upper().startswith("CAREER-MU") else "TUNE"
    if not tile.startswith(wanted):
        return f"only a {wanted}-* franchise may be driven in place, not {franchise!r}"
    if wanted == "MU" and tile != norm(_tile(save)):
        return (f"a managed run may sim in place only the save's own MU-* tile "
                f"({_tile(save)}), not {franchise!r}")
    return None


def _key_name(key):
    """A step key as the Windows driver names it (`escape` is the plan's alias for `esc`)."""
    name = str(key or "").strip().lower()
    return "esc" if name == "escape" else name


def _normalize_clock(data):
    """A clock dict in the step_state/handback shape, from U2's extract_clock or jobs' reader."""
    if not isinstance(data, dict):
        return None
    quarter = data.get("quarter")
    seconds = data.get("seconds")
    try:
        seconds = int(seconds) if seconds is not None else None
    except (TypeError, ValueError):
        seconds = None
    quarter_num = data.get("quarter_num")
    if quarter_num is None:
        quarter_num = int(quarter) if isinstance(quarter, int) else None
    text = data.get("clock")
    if not text and seconds is not None:
        text = f"{seconds // 60}:{seconds % 60:02d}"
    label = data.get("quarter")
    if isinstance(label, int):
        label = _QUARTER_WORDS.get(label, str(label))
    return {"quarter": label, "clock": text, "quarter_num": quarter_num, "seconds": seconds,
            "source": data.get("source") or "ocr"}


def _clock(frame):
    """This frame's game clock (U2's `screens.extract_clock` when present, else jobs' reader)."""
    if frame is None:
        return None
    data = None
    extract = getattr(screens, "extract_clock", None)
    if callable(extract):
        try:
            data = extract(frame)
        except Exception:                     # a bad extractor must not hide the step
            data = None
    if data is None:
        try:
            data = _jobs().read_game_clock(frame)
        except Exception:
            data = None
    return _normalize_clock(data)


def _time_words(frame):
    """Raw non-ticker time/quarter tokens (U2's `screens.extract_time_words`), else []."""
    if frame is None:
        return []
    extract = getattr(screens, "extract_time_words", None)
    if not callable(extract):
        return []
    try:
        words = extract(frame)
    except Exception:
        return []
    out = []
    for word in words or []:
        if isinstance(word, dict):
            out.append({k: word.get(k) for k in ("text", "row", "cx") if word.get(k) is not None})
        else:
            out.append({"text": str(word)})
    return out[:12]


def _week(frame):
    """The franchise header as the step's `week` context (`jobs.read_header`), or None."""
    if frame is None:
        return None
    try:
        head = _jobs().read_header(frame)
    except Exception:
        head = None
    if not head:
        return None
    phase = head.get("phase")
    week = head.get("week")
    if phase == "WEEK":
        return {"year": head.get("year"), "week_index": week, "week_type": "REGULAR",
                "label": f"WEEK {week}" if week else None}
    return {"year": head.get("year"), "week_index": week, "week_type": phase, "label": phase}


def _observation(pilot):
    """What the handback/state records about the frame the step left behind."""
    frame = pilot.frame
    highlight = None
    if pilot.screen is not None:
        try:
            highlight = pilot.highlighted()
        except Exception:                     # a bad image never hides the step
            highlight = None
    return {
        "screen": pilot.screen,
        "last_known": pilot.last_known,
        "screenshot": str(pilot.last_png) if pilot.last_png else None,
        "step": pilot.step,
        "loaded_franchise": pilot.loaded_franchise,
        "clock": _clock(frame),
        "time_words": _time_words(frame),
        "week": _week(frame),
        "ocr": {"lines": list(frame.lines) if frame is not None else [], "highlight": highlight},
    }


def _safe_observation(pilot, state):
    """`_observation` for a handback/refusal path, never raising.

    A broken frame read must not hide the step: the audit's M3 catch-all still has to hand back.
    """
    try:
        return _observation(pilot)
    except Exception:
        return {"screen": getattr(pilot, "screen", None),
                "last_known": getattr(pilot, "last_known", None),
                "screenshot": str(getattr(pilot, "last_png", None) or "") or None,
                "step": getattr(pilot, "step", None),
                "loaded_franchise": getattr(pilot, "loaded_franchise", None),
                "clock": state.get("last_clock"), "time_words": [],
                "week": state.get("last_week"), "ocr": {"lines": [], "highlight": None}}


def _change_key(observation):
    """What `wait --until-change` compares: screen, clock and non-ticker time words."""
    clock = observation.get("clock") or {}
    return (observation.get("screen"),
            clock.get("quarter"), clock.get("seconds"),
            tuple(str(w.get("text")) for w in (observation.get("time_words") or [])))


# ------------------------------------------------------------------------------- state
class StepState:
    """`run_dir/step_state.json`: one stepped session's state, reloaded by every CLI call."""

    def __init__(self, data, run_dir):
        self.run_dir = Path(run_dir)
        self.data = dict(data or {})

    # ---------------------------------------------------------------- constructors
    @classmethod
    def path(cls, run_dir):
        return Path(run_dir) / STATE_FILE

    @classmethod
    def new(cls, run_dir, mode, save, **fields):
        started = _now()
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        data = {
            "version": STATE_VERSION,
            "session_id": fields.pop("session_id", None) or f"{stamp}-{mode}",
            "mode": mode,
            "phase": INITIAL_PHASE[mode],
            "save": save,
            "target": fields.pop("target", None),
            "pack": fields.pop("pack", None),
            "managed": bool(fields.pop("managed", False)),
            "allow_play_season_game": bool(fields.pop("allow_play_season_game", False)),
            "step_count": 0,
            "boundary": fields.pop("boundary", "action"),
            "status": "active",
            "loaded_franchise": fields.pop("loaded_franchise", None),
            "last_known": None,
            "last_screen": None,
            "last_clock": None,
            "last_week": None,
            "last_action": None,
            "time_words": [],
            "ocr": None,
            "stopped": None,
            "hold_seconds": fields.pop("hold_seconds", None),
            "ready_token": fields.pop("ready_token", None),
            "history": [],
            "started": started,
            "updated_at": started,
            "dry_run": bool(fields.pop("dry_run", False)),
        }
        data.update({k: v for k, v in fields.items() if k not in data})
        return cls(data, run_dir)

    @classmethod
    def load(cls, run_dir):
        data = _read_json(cls.path(run_dir))
        return cls(data, run_dir) if data is not None else None

    # --------------------------------------------------------------------- access
    def get(self, key, default=None):
        return self.data.get(key, default)

    def __getitem__(self, key):
        return self.data[key]

    def set(self, **fields):
        self.data.update(fields)
        self.data["updated_at"] = _now()
        return self

    def record(self, entry):
        history = list(self.data.get("history") or [])
        history.append(entry)
        self.data["history"] = history[-MAX_HISTORY:]
        self.data["last_action"] = entry
        self.data["updated_at"] = _now()
        return self

    @property
    def status(self):
        return self.data.get("status")

    @property
    def stopped(self):
        return self.data.get("stopped")

    @property
    def step_count(self):
        return int(self.data.get("step_count") or 0)

    # ----------------------------------------------------------------------- save
    def save(self):
        """Atomically replace `step_state.json` (tmp file + `os.replace`)."""
        self.data["updated_at"] = _now()
        return _atomic_write(self.path(self.run_dir), self.data)


# ------------------------------------------------------------------------------- guard
class StepRefused(Exception):
    """A guard refusal that is a hard safety block: stop.json and a stopped session."""

    kind = "Forbidden"

    def __init__(self, reason, kind=None):
        super().__init__(reason)
        self.reason = reason
        if kind:
            self.kind = kind


class StepArgument(ValueError):
    """A caller error (a bad argument): refused, but the session is not stopped."""


class StepGuard:
    """The step engine's code guard (plan §2.5), re-checked on every `step-start`/`step-do`.

    `watcher` is the `jobs.watcher_running` hook; a dry run and the tests inject a lambda. A
    watcher check that cannot run fails closed (the call is refused with its error).
    """

    def __init__(self, state, catalog, watcher=None):
        self.state = state
        self.catalog = catalog
        self.screens = catalog.get("screens", {})
        self._watcher = watcher

    # ------------------------------------------------------------ save-name policy
    def save_refusal(self):
        save = self.state.get("save")
        mode = self.state.get("mode")
        upper = str(save or "").upper()
        if not save or not _SAVE_NAME_RE.fullmatch(str(save)):
            return f"a step session needs a valid save name, not {save!r}"
        if upper == "CAREER-MUBASE":
            return ("CAREER-MUBASE is the hash-pinned baseline and is never driven by the step "
                    "engine, not even with --managed (P7-00a)")
        # The loaded franchise is re-checked on every call, not just at start: a tampered
        # step_state.json must not drive a tile this session was never told to load (M-0814).
        loaded = self.state.get("loaded_franchise")
        why = _franchise_refusal(save, loaded)
        if why:
            return why
        if mode in ("watch-game", "advance"):
            if not upper.startswith("CAREER-TUNE-"):
                return f"{mode} drives CAREER-TUNE-* saves only, not {save!r}"
            return None
        try:
            why = _jobs().save_name_refusal(save, managed=bool(self.state.get("managed")),
                                            verb="simmed")
        except Exception as exc:                        # the rule must never silently pass
            return f"can't check the save class of {save!r} ({exc}); not starting"
        return why

    # ------------------------------------------------------------------- watcher
    def watcher_refusal(self):
        # Never skipped because of a value stored in step_state.json: the store can be edited,
        # and a session with `dry_run` set but no scripted driver would send real keys (M5).
        watcher = self._watcher
        if watcher is None:
            watcher = _jobs().watcher_running
        try:
            running = bool(watcher())
        except Exception as exc:
            return (f"can't check whether pipeline.watch_save is running ({exc}); not starting "
                    f"a PC action blind")
        if running:
            return ("pipeline.watch_save is running: stop it first (a clone keeps the real "
                    "franchise's LeagueID, so the watcher would ingest it)")
        return None

    # --------------------------------------------------------------------- lock
    def session_refusal(self, action):
        if action == "step-status":
            return None
        stopped = self.state.get("stopped")
        if stopped and action not in SAFE_WHEN_STOPPED:
            return (f"the step session is stopped ({stopped}); only {', '.join(SAFE_WHEN_STOPPED)} "
                    f"are allowed")
        if self.state.get("status") == "done" and action not in SAFE_WHEN_STOPPED:
            # The same shape as the stopped lock (M-1349 N1): `finish` sends keys and
            # `write-ready` writes a fresh marker, so neither may run on a finished session.
            return "the step session finished (result.json); start a new step-start"
        return None

    def is_done_refusal(self, action):
        """True when the refusal above is the finished-session lock: an Argument, not a stop."""
        return self.state.get("status") == "done" and action not in SAFE_WHEN_STOPPED

    def precheck(self, action):
        """Everything checkable without a frame: the lock, the save policy and the watcher."""
        for why in (self.session_refusal(action), self.save_refusal(), self.watcher_refusal()):
            if why:
                return why
        return None

    # ------------------------------------------------------------- frame checks
    def key_refusal(self, pilot, name):
        screen = pilot.screen
        spec = pilot.spec(screen) if screen else {}
        name = _key_name(name)
        if spec.get("forbidden"):
            return f"{screen} is a forbidden screen; no key is pressed on it"
        if name in ("space", "enter"):
            return (f"{name} is never pressed by step-do --action key: Space selects a label "
                    f"through --action confirm (--allow-space with --on-words in a game)")
        if name not in KEY_NAMES:
            return f"{name!r} is not a step key ({', '.join(sorted(KEY_NAMES))})"
        banned = {str(k).lower() for k in (spec.get("forbidden_keys") or [])}
        banned |= {_key_name(k) for k in (spec.get("forbidden_keys") or [])}
        if name in banned:
            return f"{name!r} is forbidden on {screen}"
        return None

    def confirm_refusal(self, pilot, target, allow_space=False, on_words=None):
        screen = pilot.screen
        if screen is None:
            return "no screen has been read yet; look before confirming"
        spec = pilot.spec(screen)
        if spec.get("forbidden"):
            return f"{screen} is a forbidden screen; nothing is confirmed on it"
        if allow_space:
            return self._allow_space_refusal(pilot, spec, target, on_words)
        if not target:
            return "confirm needs --target LABEL, or --allow-space with --on-words W..."
        label = norm(target)
        if "DESKTOP" in label.replace("-", " ").split():
            return f"{target!r} is never confirmed: EXIT TO DESKTOP closes Madden"
        if spec.get("quit_guard") and label in ("NO", "CANCEL"):
            return f"{target!r} cancels the quit modal; the step engine never chooses it"
        if spec.get("never_select"):
            return f"{screen} is never_select: no label is confirmed on it"
        if screen == "FRANCHISE_LIST":
            save = self.state.get("save")
            tile = _tile(save)
            if not (label_match(target, tile) or label_match(target, save)):
                return (f"this session drives {save}; confirming {target!r} on FRANCHISE_LIST "
                        f"would load another save")
        if label == norm(PLAY_SEASON_GAME) and not (
                self.state.get("mode") == "watch-game"
                and self.state.get("allow_play_season_game")):
            return (f"PLAY SEASON GAME is allowed only in watch-game mode, not "
                    f"{self.state.get('mode')} (it would start a game)")
        allowed = list(pilot.confirm_ok(screen))
        if not any(label_match(target, ok) for ok in allowed):
            return (f"{target!r} isn't an allowed confirm on {screen} "
                    f"(allowed: {', '.join(allowed) if allowed else 'none'})")
        return None

    def _allow_space_refusal(self, pilot, spec, target, on_words):
        if target:
            return "confirm takes --target LABEL or --allow-space with --on-words, not both"
        if self.state.get("mode") != "watch-game":
            return (f"--allow-space is the watch-game in-game control only, not "
                    f"{self.state.get('mode')}")
        # The allow-list decides, not the words on the frame: a blank or foreign screen can hold
        # any word (its own title), and a word list alone would still press on FRANCHISE_LIST or
        # a quit modal. Only a measured screen whose control has no OCR label may take Space.
        screen = pilot.screen
        if screen not in ALLOW_SPACE_SCREENS:
            return (f"--allow-space presses Space only on {', '.join(ALLOW_SPACE_SCREENS)}, not "
                    f"{screen}; confirm a named label with --target")
        if spec.get("quit_guard") or spec.get("loads_franchise"):
            return f"{screen} guards a quit or a franchise load; --allow-space never presses on it"
        if spec.get("forbidden") or spec.get("never_select"):
            return f"{screen} is a forbidden/never_select screen: Space is not pressed on it"
        if spec.get("confirm_ok"):
            return (f"{screen} has a named label ({', '.join(spec['confirm_ok'])}): confirm it "
                    f"with --target, not --allow-space")
        words = [norm(word) for word in (on_words or []) if norm(word)]
        if not words:
            return "allow-space needs --on-words naming the frame it may press on"
        if int(self.state.get("space_presses") or 0) >= MAX_ALLOW_SPACE:
            return (f"this session already pressed Space {MAX_ALLOW_SPACE} times through "
                    f"--allow-space; not pressing again")
        frame = pilot.frame
        if frame is None:
            return "no frame has been read yet"
        missing = [word for word in words if not frame.has(word)]
        if missing:
            return f"the frame doesn't hold {missing}; not pressing Space"
        return None

    def goto_refusal(self, target):
        if not target:
            return "goto needs --target SCREEN"
        if target not in self.screens:
            return f"{target!r} is not a catalogued screen"
        if self.screens[target].get("no_route"):
            return f"{target} is no_route: nothing walks to it"
        if self.screens[target].get("forbidden"):
            return f"{target} is a forbidden screen"
        return None


# ------------------------------------------------------------------------------- pilot
def _pilot(state, catalog, driver=None, highlight_reader=None, sleep=None, clock=None):
    """A Pilot hydrated from `step_state.json`, so steps number on across CLI calls."""
    kwargs = {"initial_step": state.step_count,
              "initial_last_known": state.get("last_known"),
              "initial_loaded_franchise": state.get("loaded_franchise")}
    if highlight_reader is not None:
        kwargs["highlight_reader"] = highlight_reader
    if sleep is not None:
        kwargs["sleep"] = sleep
    if clock is not None:
        kwargs["clock"] = clock
    pilot = Pilot(catalog, state.run_dir, driver=driver, **kwargs)
    if state.get("mode") == "watch-game" and state.get("allow_play_season_game"):
        # PLAY SEASON GAME is a per-run policy allowance, exactly as watch-game does it: the
        # catalog's HUB_GAMEDAY confirm_ok never widens (spike S-1). The mode is checked here
        # too, so a tampered allow_play_season_game flag on another mode widens nothing.
        pilot.policy.setdefault("HUB_GAMEDAY", [])
        if PLAY_SEASON_GAME not in pilot.policy["HUB_GAMEDAY"]:
            pilot.policy["HUB_GAMEDAY"].append(PLAY_SEASON_GAME)
    if state.get("managed") and str(state.get("save") or "").upper().startswith("CAREER-MU"):
        # A managed sim-season run allows exactly its own save's tile on CURRENT FRANCHISES.
        pilot.policy.setdefault("FRANCHISE_LIST", [])
        tile = _tile(state.get("save"))
        if tile not in pilot.policy["FRANCHISE_LIST"]:
            pilot.policy["FRANCHISE_LIST"].append(tile)
    return pilot


# ------------------------------------------------------------------------------- files
def _handback_payload(state, observation, *, reason, kind="StepHandback", last_action=None):
    """`handback.json`: a backward-compatible superset of `jobs._boot_handback` (plan §2.1).

    Every boot-game key stays (`status`, `kind`, `reason`, `screen`, `last_known`,
    `screenshot`, `step`, `next`, `time`) and the step engine's own context is added.
    """
    return {
        "status": "handback",
        "kind": kind,
        "reason": reason,
        "screen": observation.get("screen"),
        "last_known": observation.get("last_known"),
        "screenshot": observation.get("screenshot"),
        "step": observation.get("step"),
        "next": _next_commands(state, observation),
        "time": _now(),
        "session_dir": str(state.run_dir),
        "mode": state.get("mode"),
        "phase": state.get("phase"),
        "target": state.get("target"),
        "last_action": last_action or state.get("last_action"),
        "clock": observation.get("clock"),
        "time_words": observation.get("time_words") or [],
        "week": observation.get("week"),
        "ocr": observation.get("ocr") or {"lines": [], "highlight": None},
        "stopped": bool(state.get("stopped")),
    }


def _next_commands(state, observation):
    """Legal next `step-do` commands for the screen the step left behind (plan §2.1's `next`)."""
    run = str(state.run_dir)
    base = f"step-do --run-dir {run} --action"
    screen = (observation or {}).get("screen")
    if state.get("stopped"):
        return [f"step-status --run-dir {run}", f"{base} look"]
    if state.get("status") == "done":
        # A finished session allows only the no-key observations (M-1349 N1): offering
        # `finish` again would tell the agent to send the leave walk on a done run.
        return [f"step-status --run-dir {run}", f"{base} look"]
    out = []
    if screen == UNKNOWN or screen is None:
        out = [f"{base} wait --seconds 5 --until-change", f"{base} look"]
    elif screen == "GAME_PREGAME_PIVOT":
        out = [f'{base} confirm --allow-space --on-words "OVR" "BACK"']
    elif screen == "GAME_PREGAME_READY":
        out = [f'{base} confirm --target "READY"']
    elif screen == "GAME_KICKOFF":
        out = [f'{base} confirm --allow-space --on-words "KICKOFF" --hold 1.5']
    elif screen == "GAME_KICKOFF_RECEIVE":
        out = [f"{base} wait --seconds 20 --until-change"]
    elif screen == "PROGRESSION_WARNING":
        # MED-3: the dialog behind a tile load; Proceed is the only label the step engine names.
        out = [f'{base} confirm --target "PROCEED WITHOUT PROGRESSION"']
    elif screen == "GAME_PLAY_CALL":
        out = [f"{base} key --key escape"]
    elif screen == "PAUSE_MENU":
        out = [f'{base} confirm --target "SUPER SIM"']
    elif screen == "SUPERSIM_JUMP_FORWARD":
        out = [f'{base} confirm --target "NEXT QUARTER"',
               f'{base} confirm --target "CHANGE OF POSSESSION"']
    elif screen == "SUPERSIM_MENU":
        out = [f"{base} sim-chunk --kind supersim-play",
               f"{base} sim-chunk --kind supersim-quarter"]
    elif screen == "ADVANCE_MENU":
        out = [f'{base} confirm --target "FORCE ADVANCE"', f"{base} sim-chunk --kind week"]
    elif screen == "HUB_GAMEDAY":
        if state.get("allow_play_season_game"):
            out = [f'{base} confirm --target "PLAY SEASON GAME"',
                   f'{base} confirm --target "ADVANCE WEEK"']
        else:
            out = [f'{base} confirm --target "ADVANCE WEEK"', f"{base} sim-chunk --kind week"]
    elif screen == "HUB_WEEKLY":
        out = [f"{base} key --key c", f"{base} key --key z"]
    elif screen == "FRANCHISE_LIST":
        # MED-3: the way off the list is the save's own tile, through the guarded confirm (a
        # bare look never leaves it). `key` moves the border when the tile is not the one the
        # list highlights; the confirm refuses any tile but this session's save.
        tile = _tile(state.get("save"))
        out = []
        if tile:
            out = [f'{base} confirm --target "{tile}"', f"{base} key --key right"]
    if f"{base} look" not in out:
        out.append(f"{base} look")
    if f"{base} finish" not in out:
        out.append(f"{base} finish")
    return out


def _write_handback(state, observation, *, reason, kind="StepHandback", last_action=None,
                    extra=None):
    payload = _handback_payload(state, observation, reason=reason, kind=kind,
                                last_action=last_action)
    if extra:
        payload.update(extra)
    _atomic_write(Path(state.run_dir) / HANDBACK_FILE, payload)
    if not state.get("stopped"):
        # stop.json is the hard-block record: a look/wait taken to inspect a stop keeps it (M1).
        _remove(Path(state.run_dir) / STOP_FILE)
    if not state.get("stopped") and state.get("status") != "done":
        # A finished session stays done: one look must not reopen it for input (M2).
        state.set(status="handback")
    state.save()
    return payload


def _write_stop(state, *, reason, kind="Forbidden", observation=None, persist_state=True):
    """`stop.json`: only a hard safety block (plan §2.1). One stop reason is kept, not replaced."""
    observation = observation or {}
    if state.get("stopped"):
        existing = _read_json(Path(state.run_dir) / STOP_FILE)
        if existing is not None:
            # A second refusal on an already-stopped session keeps the first record intact.
            if persist_state:
                state.save()
            return existing
    if not state.get("stopped"):
        state.set(stopped=f"{kind}: {reason}", status="stopped")
    payload = {
        "status": "stopped",
        "kind": kind,
        "reason": reason,
        "screen": observation.get("screen"),
        "last_known": observation.get("last_known") or state.get("last_known"),
        "screenshot": observation.get("screenshot"),
        "step": observation.get("step") or state.step_count,
        "session_dir": str(state.run_dir),
        "mode": state.get("mode"),
        "time": _now(),
    }
    _atomic_write(Path(state.run_dir) / STOP_FILE, payload)
    if persist_state:
        state.save()          # a refused *start* writes stop.json but no step_state.json
    return payload


def _write_result(state, observation, *, reason, quit=True, extra=None):
    payload = {
        "status": "ok",
        "job": state.get("mode"),
        "mode": state.get("mode"),
        "session_id": state.get("session_id"),
        "save": state.get("save"),
        "target": state.get("target"),
        "screen": observation.get("screen"),
        "last_known": observation.get("last_known"),
        "screenshot": observation.get("screenshot"),
        "step": observation.get("step"),
        "clock": observation.get("clock"),
        "week": observation.get("week"),
        "quit": bool(quit),
        "reason": reason,
        "run_dir": str(state.run_dir),
        "session_dir": str(state.run_dir),
        "time": _now(),
    }
    if extra:
        payload.update(extra)
    _atomic_write(Path(state.run_dir) / RESULT_FILE, payload)
    _remove(Path(state.run_dir) / HANDBACK_FILE)    # a clean finish supersedes the last handback
    state.set(phase="DONE")
    if not state.get("stopped"):
        # A result must never clear a safety stop (H2): `finish` is refused while stopped, and if
        # it is ever reached directly the stop record still wins.
        state.set(status="done")
    state.save()
    return payload


def _write_ready(state, pilot, observation):
    """`ready.json` before a recording hold: the caller's only readiness signal.

    It mirrors `jobs._write_ready` (the mod-check driver checks the token and this process's
    pid), and takes no look of its own — a look would refocus Madden mid-recording.
    """
    hold = state.get("hold_seconds")
    payload = {
        "job": state.get("mode"),
        "save": state.get("save"),
        "route": state.get("target"),
        "anchor": None,
        "screen": pilot.screen,
        "clock": observation.get("clock"),
        "hold_seconds": int(hold) if hold else None,
        "ready_token": state.get("ready_token"),
        "pid": os.getpid(),
        "started": state.get("started"),
        "ready_at": _now(),
    }
    try:
        jobs = _jobs()
        anchors = getattr(jobs, "WATCH_ANCHORS", {}) or {}
        if state.get("mode") == "watch-game" and state.get("target") in anchors:
            jobs._write_ready(pilot, state.get("save"), state.get("target"),
                              hold or 0, observation.get("clock"),
                              ready_token=state.get("ready_token"),
                              started=state.get("started"))
            return _read_json(Path(state.run_dir) / READY_FILE) or payload
    except Exception:                        # fall back to the compatible payload below
        pass
    _atomic_write(Path(state.run_dir) / READY_FILE, payload)
    return payload


def _copy_autosave(save, folder=None):
    """Copy Madden's `<save>-AUTOSAVE` over the named save when it is the newer file (as advance).

    Never writes the reverse direction and never touches anything else in the folder.
    """
    if not save:
        return {"save": False, "why": "no save named on this session"}
    folder = Path(folder) if folder else _jobs().saves_dir()
    save_path, auto_path = folder / str(save), folder / f"{save}-AUTOSAVE"
    if save.upper().endswith("-AUTOSAVE"):
        return {"save": False, "why": "the session drives the autosave itself"}
    if not auto_path.is_file():
        return {"save": False, "why": f"no {auto_path.name} in {folder}"}
    try:
        auto_mtime = auto_path.stat().st_mtime
        save_mtime = save_path.stat().st_mtime if save_path.is_file() else None
    except OSError as exc:
        return {"save": False, "why": f"can't read {folder}: {exc}"}
    if save_mtime is not None and auto_mtime <= save_mtime:
        return {"save": False, "why": f"{auto_path.name} is not newer than {save_path.name}"}
    try:
        shutil.copy2(auto_path, save_path)
    except OSError as exc:
        return {"save": False, "why": f"copy failed: {exc}"}
    return {"save": True, "from": str(auto_path), "to": str(save_path)}


# ------------------------------------------------------------------------------- actions
def _do_look(pilot, state, guard, opts):
    pilot.look()
    return {"reason": f"step complete on {pilot.screen}"}


def _do_wait(pilot, state, guard, opts):
    """`--until-change` polls at ~1 Hz until the screen/clock/time words move (or `--seconds`);
    a plain wait sleeps out `--seconds` and looks once, so one wait is one observation."""
    seconds = opts["seconds"]
    if not opts["until_change"]:
        pilot.sleep(seconds)
        pilot.look()
        return {"reason": f"step complete: waited {seconds}s and looked on {pilot.screen}",
                "changed": False}
    before = _change_key({"screen": state.get("last_screen"),
                          "clock": state.get("last_clock"),
                          "time_words": state.get("time_words") or []})
    deadline = pilot.clock() + seconds
    looks = 0
    while True:
        pilot.look()
        looks += 1
        changed = _change_key(_observation(pilot)) != before
        if changed:
            return {"reason": f"step complete: the screen/clock changed to {pilot.screen}",
                    "changed": True}
        if pilot.clock() >= deadline or looks >= MAX_WAIT_LOOKS:
            return {"reason": f"step complete: waited {seconds}s on {pilot.screen} at the "
                              f"last clock", "changed": False}
        pilot.sleep(1.0)


def _do_key(pilot, state, guard, opts):
    pilot.look()                                  # the frame this one key is judged on
    why = guard.key_refusal(pilot, opts["key"])
    if why:
        raise StepRefused(why)
    pilot.press(_key_name(opts["key"]), hold=opts["hold"] or 0.08)
    pilot.look()                                  # settle and re-capture the landing frame
    return {"reason": f"step complete: pressed {_key_name(opts['key'])} on {pilot.screen}",
            "arg": _key_name(opts["key"])}


def _do_confirm(pilot, state, guard, opts):
    pilot.look()                                  # read the screen and the selection border
    why = guard.confirm_refusal(pilot, opts.get("target"), allow_space=opts.get("allow_space"),
                                on_words=opts.get("on_words"))
    if why:
        raise StepRefused(why)
    if opts.get("allow_space"):
        pilot.press("select", hold=opts.get("hold") or 0.08, _confirm=True)
        state.set(space_presses=int(state.get("space_presses") or 0) + 1)
    else:
        if pilot.screen == "FRANCHISE_LIST":
            # M-1349 MED-3 (JR 2026-11-13): a load is "put the border on the save's own tile,
            # then Space", the same route every measured TUNE load walks (`jobs._walk_to_tile`
            # does it with a sweep; the tile is on this page, so `highlight` steps onto it in a
            # few arrows). The guard above already refused every other tile, and `confirm_on`
            # re-reads the border before pressing, so this cannot load another save.
            tile = _tile(state.get("save"))
            if tile:
                pilot.highlight(tile, limit=8)
        pilot.confirm_on(pilot.screen, opts["target"], wait=1.0)
    arg = opts.get("target") or f"space on {' '.join(opts.get('on_words') or [])}"
    pilot.look()
    return {"reason": f"step complete: confirmed {arg!r} on {pilot.screen}", "arg": arg}


def _do_goto(pilot, state, guard, opts):
    """A bounded Pilot.goto burst: at most `max_steps` catalog hops, stopping on any UNKNOWN."""
    target, max_steps = opts["target"], opts["max_steps"]
    if target not in guard.screens:
        raise StepArgument(f"{target!r} is not a catalogued screen")
    why = guard.goto_refusal(target)
    if why:
        raise StepRefused(why)
    frame, screen = pilot.look()
    hops = 0
    while screen != target and hops < max_steps:
        path = pilot.plan(screen, target)
        if path is None:
            raise Stuck(f"no route from {screen} to {target}")
        _, nxt, steps = path[0]
        if pilot.spec(screen).get("forbidden"):
            raise StepRefused(f"{screen} is a forbidden screen")
        pilot._run_steps(screen, steps)           # the same primitives Pilot.goto uses
        frame, screen = pilot._settle(screen, 30, 1.0)
        hops += 1
        if screen == UNKNOWN:
            raise Stuck(f"goto {target}: the frame went UNKNOWN after leaving toward {nxt}")
    if screen != target:
        raise Stuck(f"goto {target} took {hops} of {max_steps} allowed hops and is on {screen}")
    return {"reason": f"step complete: arrived on {target}", "arg": target, "hops": hops}


def _do_sim_chunk(pilot, state, guard, opts):
    """One logical advance unit, then hand back unconditionally (plan §2.2)."""
    jobs = _jobs()
    kind = opts["kind"]
    out = {}
    try:
        if kind == "week":
            frame, screen = pilot.look()
            jobs._sim_one_week(pilot)
        elif kind in ("supersim-quarter", "supersim-cop"):
            label = "NEXT QUARTER" if kind == "supersim-quarter" else "CHANGE OF POSSESSION"
            jobs._supersim_jump(pilot, label)
        elif kind == "supersim-play":
            jobs._supersim_press(pilot, "JUMP TO NEXT PLAY")
        else:                                      # autosave-copy
            out["copy"] = _copy_autosave(state.get("save"), opts.get("folder"))
    except AttributeError as exc:                  # jobs' private helpers missing: hand back
        raise Stuck(f"sim-chunk {kind} is unavailable in this pilot build: {exc}")
    pilot.look()
    return {"reason": f"step complete: one {kind} chunk, on {pilot.screen}", "arg": kind,
            "extra": {"chunk": {"kind": kind, **out}}}


def _do_write_ready(pilot, state, guard, opts):
    """`ready.json` immediately before an agent's recording hold.

    The step engine's process has no frame of its own, so it takes the one look the marker needs
    (the mod-check driver's token, screen and clock); `jobs._write_ready` itself never looks.
    """
    pilot.look()
    observation = _observation(pilot)
    _write_ready(state, pilot, observation)
    return {"reason": f"step complete: ready.json written on {pilot.screen}"}


def _do_finish(pilot, state, guard, opts):
    """Leave cleanly, copy the autosave for the season modes, and write `result.json`."""
    pilot.look()
    out = {"quit": False}
    if opts["quit"] and pilot.screen not in MENU_LANDINGS:
        out = _jobs()._leave_franchise(pilot, state.get("save"))
        pilot.look()
    if state.get("mode") in ("sim-season", "advance") and not state.get("dry_run"):
        out["copy"] = _copy_autosave(state.get("save"), opts.get("folder"))
    return {"reason": f"step complete: finished on {pilot.screen}", "finish": out}


HANDLERS = {"look": _do_look, "wait": _do_wait, "key": _do_key, "confirm": _do_confirm,
            "goto": _do_goto, "sim-chunk": _do_sim_chunk, "write-ready": _do_write_ready,
            "finish": _do_finish}


def _look_stalled(state):
    """True when the last step was a look that changed nothing (M-1349 MED-3).

    Two identical consecutive looks leave the session exactly where it was: on CURRENT FRANCHISES
    that was the `--resume` loop the D3=A flow fell into. The runner reports it as a stall
    instead of looking a third time."""
    last = state.get("last_action") or {}
    return (last.get("action") == "look" and last.get("ok", True)
            and last.get("screen_before") == last.get("screen_after") == state.get("last_screen"))


def _stall_handback(state):
    """The stall report: a handback that presses nothing and names the way on (MED-3)."""
    screen = state.get("last_screen")
    observation = {**{k: state.get(k) for k in ("last_screen", "last_known", "last_clock",
                                                "last_week")},
                   "screen": screen, "ocr": state.get("ocr"),
                   "step": state.step_count}
    return _write_handback(
        state, observation,
        reason=(f"stall: two identical looks on {screen} changed nothing; the step engine "
                f"pressed nothing more (the next commands are on this hand-back)"),
        kind="Stall", extra={"stall": True})


def _validated(action, opts):
    """Validate a step's arguments before any PC contact; raises StepArgument."""
    if action not in ACTIONS:
        raise StepArgument(f"{action!r} is not a step action ({', '.join(ACTIONS)})")
    out = dict(opts)
    if action == "wait":
        try:
            seconds = int(out.get("seconds") if out.get("seconds") is not None else 1)
        except (TypeError, ValueError):
            raise StepArgument(f"--seconds must be a whole number, not {out.get('seconds')!r}")
        if not 1 <= seconds <= WAIT_MAX_SECONDS:
            raise StepArgument(f"--seconds {seconds} is outside 1-{WAIT_MAX_SECONDS}")
        out["seconds"] = seconds
        out["until_change"] = bool(out.get("until_change"))
    elif action == "key":
        if not out.get("key"):
            raise StepArgument("key needs --key NAME")
        name = _key_name(out["key"])
        if name in ("space", "enter"):
            # Carried through to the guard, which refuses it as a Forbidden safety stop:
            # Space selects a label only through `confirm`.
            out["key"] = name
        elif name not in KEY_NAMES:
            raise StepArgument(f"{out['key']!r} is not a step key "
                               f"({', '.join(sorted(KEY_NAMES))})")
        else:
            out["key"] = name
        hold = out.get("hold")
        if hold is not None:
            try:
                hold = float(hold)
            except (TypeError, ValueError):
                raise StepArgument(f"--hold must be a number, not {hold!r}")
            if not HOLD_MIN <= hold <= HOLD_MAX:
                raise StepArgument(f"--hold {hold} is outside {HOLD_MIN}-{HOLD_MAX}")
            out["hold"] = hold
    elif action == "confirm":
        if out.get("allow_space"):
            if not [w for w in (out.get("on_words") or []) if str(w).strip()]:
                raise StepArgument("--allow-space needs --on-words W... (the frame it may press on)")
        elif not out.get("target"):
            raise StepArgument("confirm needs --target LABEL, or --allow-space with --on-words")
        hold = out.get("hold")
        if hold is not None:
            try:
                hold = float(hold)
            except (TypeError, ValueError):
                raise StepArgument(f"--hold must be a number, not {hold!r}")
            if not HOLD_MIN <= hold <= HOLD_MAX:
                raise StepArgument(f"--hold {hold} is outside {HOLD_MIN}-{HOLD_MAX}")
            out["hold"] = hold
    elif action == "goto":
        if not out.get("target"):
            raise StepArgument("goto needs --target SCREEN")
        try:
            max_steps = int(out.get("max_steps") if out.get("max_steps") is not None else 4)
        except (TypeError, ValueError):
            raise StepArgument(f"--max-steps must be a whole number, not {out.get('max_steps')!r}")
        if not 1 <= max_steps <= GOTO_MAX_STEPS:
            raise StepArgument(f"--max-steps {max_steps} is outside 1-{GOTO_MAX_STEPS}")
        out["max_steps"] = max_steps
    elif action == "sim-chunk":
        kind = out.get("kind")
        if kind not in SIM_KINDS:
            raise StepArgument(f"--kind must be one of {', '.join(SIM_KINDS)}, not {kind!r}")
    return out


# ------------------------------------------------------------------------------- session
def _run_dir(run_dir):
    return Path(run_dir)


def _start_refusal(run_dir, reason, kind="Argument"):
    """A `step-start` refusal that writes nothing (no stop.json, no step_state.json)."""
    return {"status": "refused", "kind": kind, "why": reason, "reason": reason,
            "session_dir": str(run_dir), "time": _now()}


def _occupied_reason(run_dir):
    """Why `run_dir` already holds a step session.

    Plan §2.1 numbers steps on across calls and Plan §2.5 keeps the stopped lock across reloads;
    re-initialising a used dir would clear the lock and overwrite the evidence frames (H4). A
    directory holding only a `stop.json` from an earlier *refused* start is still free: that
    start wrote no state, so a corrected retry may reuse it.
    """
    if (Path(run_dir) / STATE_FILE).exists():
        return (f"{run_dir} already holds a step session ({STATE_FILE}); start a fresh --run-dir "
                f"instead of re-initialising it")
    steps = Path(run_dir) / STEPS_DIRNAME
    if steps.is_dir() and any(path.is_file() for path in steps.iterdir()):
        return (f"{run_dir}/{STEPS_DIRNAME} already holds step files; start a fresh --run-dir "
                f"instead of overwriting them")
    return None


def occupied_reason(run_dir):
    """The public spelling of `_occupied_reason`: `step-start` and `--auto` share one rule
    (M-1349 MED-5: neither may overwrite a run dir that already holds a session or its steps)."""
    return _occupied_reason(run_dir)


def _refusal(state, reason, kind="Argument"):
    """A refusal that writes nothing: a caller error, not a safety stop."""
    return {"status": "refused", "kind": kind, "why": reason, "reason": reason,
            "session_dir": str(state.run_dir) if state is not None else None,
            "screen": state.get("last_screen") if state is not None else None,
            "step": state.step_count if state is not None else 0,
            "stopped": bool(state.get("stopped")) if state is not None else False,
            "time": _now()}


def _block(state, reason, kind="Forbidden", observation=None, persist_state=True):
    """A hard safety block: stop.json, a stopped session, and nothing pressed."""
    stop = _write_stop(state, reason=reason, kind=kind, observation=observation,
                       persist_state=persist_state)
    return {"status": "refused", "kind": kind, "why": reason, "reason": reason,
            "screen": stop.get("screen"), "last_known": stop.get("last_known"),
            "screenshot": stop.get("screenshot"), "step": stop.get("step"),
            "session_dir": str(state.run_dir), "stop": str(Path(state.run_dir) / STOP_FILE),
            "stopped": True, "time": stop.get("time")}


def _check_start(mode, save, boundary, target, managed, allow_play_season_game, catalog, run_dir,
                 watcher):
    """The startup checks, in the plan's order: shape, save class, watcher. Raises StepArgument
    only for shape errors; a safety refusal comes back as a reason string."""
    if mode not in MODES:
        raise StepArgument(f"--mode must be one of {', '.join(MODES)}, not {mode!r}")
    if boundary not in BOUNDARIES:
        raise StepArgument(f"--boundary must be one of {', '.join(BOUNDARIES)}, not {boundary!r}")
    if not save:
        raise StepArgument("step-start needs --save CAREER-TUNE-...")
    state = StepState.new(run_dir, mode, save, target=target, managed=managed,
                          boundary=boundary, allow_play_season_game=allow_play_season_game)
    guard = StepGuard(state, catalog, watcher=watcher)
    return state, guard


def start_step_session(mode, save, run_dir, *, target=None, pack=None, managed=False,
                       boundary="action", hold_seconds=None, ready_token=None, franchise=None,
                       driver=None, catalog=None, watcher=None, highlight_reader=None,
                       sleep=None, clock=None, session_id=None, dry_run=False,
                       allow_play_season_game=None, folder=None):
    """`step-start`: initialize `run_dir`, run the safety checks, take one baseline look.

    Returns the handback payload (status "handback"), or a refusal (status "refused": a save
    policy or watcher refusal writes stop.json; a bad argument writes nothing). The baseline look
    is step 1 in `steps/`, numbered on from `step_state.json` by later calls.
    """
    run_dir = _run_dir(run_dir)
    catalog = catalog or load_catalog()
    occupied = _occupied_reason(run_dir)
    if occupied:
        return _start_refusal(run_dir, occupied)
    if allow_play_season_game is None:
        allow_play_season_game = mode == "watch-game"
    elif allow_play_season_game and mode != "watch-game":
        # PLAY SEASON GAME starts a game: it is watch-game's own allowance, never another mode's.
        return _start_refusal(run_dir, f"--allow-play-season-game is a watch-game allowance, not "
                                       f"{mode}'s (it would start a game)")
    if dry_run and driver is None:
        # A dry run is only safe behind the scripted driver; with no driver the Pilot would send
        # real keys to the Windows driver (M5).
        return _start_refusal(run_dir, "a dry-run session needs the scripted driver")
    try:
        state, guard = _check_start(mode, save, boundary, target, managed,
                                    allow_play_season_game, catalog, run_dir, watcher)
    except StepArgument as exc:
        return _start_refusal(run_dir, str(exc))
    state.set(session_id=session_id or state.get("session_id"), pack=pack,
              hold_seconds=hold_seconds, ready_token=ready_token, dry_run=bool(dry_run),
              folder=str(folder) if folder else None,
              allow_play_season_game=bool(allow_play_season_game))
    # Targets: watch-game's own three, sim-season's parse_target, nothing for advance.
    if target is not None:
        if mode == "watch-game" and target not in WATCH_TARGETS:
            return _refusal(state, f"--to must be {' or '.join(WATCH_TARGETS)}, not {target!r}")
        if mode == "sim-season":
            try:
                _jobs().parse_target(target)
            except (ValueError, TypeError) as exc:
                return _refusal(state, str(exc))
    elif mode == "watch-game":
        state.set(target="kickoff")
    elif mode == "sim-season":
        state.set(target="regular-season-end")
    if mode == "watch-game":
        try:
            hold = int(hold_seconds) if hold_seconds is not None else 60
        except (TypeError, ValueError):
            return _refusal(state, f"--hold-seconds must be a whole number, not {hold_seconds!r}")
        if int(hold) != float(hold_seconds if hold_seconds is not None else 60):
            return _refusal(state, f"--hold-seconds must be whole seconds, not {hold_seconds!r}")
        if not 1 <= hold <= 600:
            return _refusal(state, f"--hold-seconds {hold} is outside 1-600")
        state.set(hold_seconds=hold)
    if franchise:
        why = _franchise_refusal(save, franchise)
        if why:
            return _refusal(state, why)
        state.set(loaded_franchise=norm(_tile(franchise)))
    # The safety checks themselves (the plan's order: save class, then the watcher).
    for why, kind in ((guard.save_refusal(), "Forbidden"),
                      (guard.watcher_refusal(), "Forbidden")):
        if why:
            return _block(state, why, kind=kind, persist_state=False)
    Path(run_dir).mkdir(parents=True, exist_ok=True)
    (Path(run_dir) / STEPS_DIRNAME).mkdir(parents=True, exist_ok=True)
    state.save()
    pilot = _pilot(state, catalog, driver=driver, highlight_reader=highlight_reader,
                   sleep=sleep, clock=clock)
    try:
        pilot.look()                                # the baseline look: step 1
    except Forbidden as exc:
        observation = _observation(pilot) if pilot.frame is not None else {}
        _sync_counters(state, pilot, observation)   # the block's own frame must not be reused
        return _block(state, exc.reason, kind=getattr(exc, "kind", "Forbidden"),
                      observation=observation)
    except PilotStop as exc:
        # A non-safety stop at startup is still a handback: the agent decides what next.
        observation = _observation(pilot) if pilot.frame is not None else {}
        _sync_state(state, pilot, observation)
        return _write_handback(state, observation, reason=exc.reason,
                               kind=getattr(exc, "kind", "Stuck"))
    try:
        observation = _observation(pilot)
        _sync_state(state, pilot, observation)
        return _write_handback(state, observation,
                               reason=f"step session started on {pilot.screen}")
    except Exception as exc:
        # The same tail hazard as `execute_step` (M-1349 M3): an `_observation` read or the
        # handback write must hand back with the error, never escape `step-start`.
        observation = _safe_observation(pilot, state)
        _sync_counters(state, pilot, observation or None)
        return _write_handback(state, observation,
                               reason=f"unexpected error in step start: {exc!r}", kind="Error")


def _sync_state(state, pilot, observation, *, action=None, arg=None, elapsed=0.0,
                before_screen=None, phase=None, ok=True):
    """Copy the pilot's own progress into the persistent state (one place, one shape)."""
    state.set(
        step_count=pilot.step,
        last_known=pilot.last_known,
        last_screen=observation.get("screen"),
        last_clock=observation.get("clock"),
        last_week=observation.get("week"),
        time_words=observation.get("time_words") or [],
        ocr=observation.get("ocr"),
        loaded_franchise=pilot.loaded_franchise,
    )
    if phase:
        state.set(phase=phase)
    elif state.get("phase") not in (None, "DONE"):
        state.set(phase=_phase_for(state.get("mode"), observation.get("screen"),
                                   state.get("phase")))
    if action:
        state.record({"step": pilot.step, "action": action, "arg": arg,
                      "screen_before": before_screen, "screen_after": observation.get("screen"),
                      "ok": bool(ok), "elapsed_s": round(float(elapsed), 2)})
    return state


def _sync_counters(state, pilot, observation=None):
    """Keep `step_count`/`last_*` level with the pilot on an exit path (audit M3).

    A refused or failed step has already written its `steps/NNNN_*` frame; a stale `step_count`
    would make the next call overwrite exactly that evidence, so every refusal/error branch syncs
    before it writes stop.json or the handback, and `execute_step` repeats it in a `finally`.
    """
    observation = observation if observation is not None else _safe_observation(pilot, state)
    try:
        _sync_state(state, pilot, observation)
        state.save()
    except Exception:            # a broken frame read must not hide the step
        pass


def _phase_for(mode, screen, current=None):
    """The session phase after landing on `screen` (plan §2.3's named transitions)."""
    if screen is None:
        return current
    if mode == "watch-game":
        if screen in ("GAME_PREGAME_PIVOT", "GAME_PREGAME_READY"):
            return "PREGAME"
        if screen in ("GAME_KICKOFF", "GAME_KICKOFF_RECEIVE"):
            return "KICKOFF"
        if screen in ("GAME_PLAY_CALL", "PAUSE_MENU", "SUPERSIM_MENU", "SUPERSIM_JUMP_FORWARD",
                      "GAME_PLAY"):
            return "IN_GAME"
        if screen in MENU_LANDINGS:
            return "QUIT"
        if screen in HUB_SCREENS or screen == "HUB_GAMEDAY":
            return "OPEN_GAME"
        return current or "IN_GAME"
    if mode == "sim-season":
        if screen in MENU_LANDINGS:
            return "QUIT" if current in ("ADVANCE_WEEK", "AUTOSAVE") else "LOAD"
        if screen in HUB_SCREENS:
            return "ADVANCE_WEEK"
        return current or "LOAD"
    if mode == "advance":
        if screen in MENU_LANDINGS:
            return "QUIT" if current in ("SINGLE_STOP", "AUTOSAVE") else "LOAD"
        if screen in HUB_SCREENS or screen == "ADVANCE_MENU":
            return "SINGLE_STOP"
        return current or "LOAD"
    return current


def execute_step(run_dir, action, *, target=None, key=None, hold=None, seconds=None,
                 until_change=False, allow_space=False, on_words=None, max_steps=None,
                 kind=None, driver=None, catalog=None, watcher=None, highlight_reader=None,
                 sleep=None, clock=None, folder=None, quit=True):
    """`step-do`: one guarded action against an existing `run_dir`, then a handback.

    Writes `handback.json` (status "handback"), `result.json` on a clean `finish` (status "ok"),
    `stop.json` only on a hard safety block (status "refused" + a stopped session). Arguments the
    caller got wrong are refused without stopping the session.
    """
    run_dir = _run_dir(run_dir)
    state = StepState.load(run_dir)
    if state is None:
        return {"status": "refused", "kind": "NoSession",
                "why": f"no {STATE_FILE} in {run_dir}: run step-start first",
                "reason": f"no {STATE_FILE} in {run_dir}: run step-start first",
                "session_dir": str(run_dir), "time": _now()}
    catalog = catalog or load_catalog()
    action = str(action or "").strip().lower()
    guard = StepGuard(state, catalog, watcher=watcher)
    pilot = None
    before_screen = state.get("last_screen")
    t0 = (clock or time.monotonic)()
    opts = {"target": target, "key": key, "hold": hold, "seconds": seconds,
            "until_change": until_change, "allow_space": allow_space, "on_words": on_words,
            "max_steps": max_steps, "kind": kind, "folder": folder, "quit": quit}
    try:
        opts = _validated(action, opts)            # caller shape first: it touches nothing
        why = guard.precheck(action)
        if why:
            if guard.is_done_refusal(action):
                # A finished session's lock is a caller error, not a safety stop: no stop.json.
                raise StepArgument(why)
            raise StepRefused(why)
        if state.get("dry_run") and driver is None:
            raise StepArgument("a dry-run session needs the scripted driver")
        if state.get("folder") and opts.get("folder") is None:
            opts["folder"] = state.get("folder")
        pilot = _pilot(state, catalog, driver=driver, highlight_reader=highlight_reader,
                       sleep=sleep, clock=clock)
        outcome = HANDLERS[action](pilot, state, guard, opts)
    except StepArgument as exc:
        return _refusal(state, str(exc))
    except StepRefused as exc:
        observation = (_safe_observation(pilot, state)
                       if pilot is not None and pilot.frame is not None else {})
        if pilot is not None:
            _sync_counters(state, pilot, observation or None)
        return _block(state, exc.reason, kind=exc.kind, observation=observation)
    except Forbidden as exc:
        observation = (_safe_observation(pilot, state)
                       if pilot is not None and pilot.frame is not None else {})
        if pilot is not None:
            _sync_counters(state, pilot, observation or None)
        return _block(state, exc.reason, kind=getattr(exc, "kind", "Forbidden"),
                      observation=observation)
    except PilotStop as exc:
        # Not a safety stop: keep the agent in control (plan §2.1's handback rule).
        observation = (_safe_observation(pilot, state)
                       if pilot is not None and pilot.frame is not None else {})
        if pilot is not None:
            _sync_state(state, pilot, observation, action=action, arg=exc.reason,
                        elapsed=(clock or time.monotonic)() - t0, before_screen=before_screen,
                        ok=False)
        return _write_handback(state, observation, reason=exc.reason,
                               kind=getattr(exc, "kind", "Stuck"))
    except Exception as exc:
        # Anything the pilot/jobs code did not raise as a PilotStop still hands back (M3): the
        # caller must not be left with an escaped exception and an unsynced step count.
        observation = (_safe_observation(pilot, state)
                       if pilot is not None and pilot.frame is not None else {})
        if pilot is not None:
            _sync_counters(state, pilot, observation or None)
        return _write_handback(state, observation,
                               reason=f"unexpected error in step {action}: {exc!r}",
                               kind="Error")
    finally:
        if pilot is not None and getattr(pilot, "frame", None) is not None:
            _sync_counters(state, pilot)
    # The success tail runs outside the handler above, so a frame read or an atomic write that
    # fails here would escape the CLI as a traceback with a handback naming the *previous* step
    # (M-1349 M3). It gets the same catch-all: an error hands back, it never escapes.
    try:
        observation = _observation(pilot)
        elapsed = (clock or time.monotonic)() - t0
        if action == "finish":
            _sync_state(state, pilot, observation, action=action, arg="finish", elapsed=elapsed,
                        before_screen=before_screen, phase="DONE")
            return _write_result(state, observation, reason=outcome["reason"],
                                 quit=bool((outcome.get("finish") or {}).get("quit", quit)),
                                 extra={"leave": (outcome.get("finish") or {})})
        _sync_state(state, pilot, observation, action=action,
                    arg=outcome.get("arg"), elapsed=elapsed, before_screen=before_screen)
        return _write_handback(state, observation, reason=outcome["reason"],
                               extra=outcome.get("extra"))
    except Exception as exc:
        observation = _safe_observation(pilot, state)
        _sync_counters(state, pilot, observation or None)
        return _write_handback(state, observation,
                               reason=f"unexpected error in step {action}: {exc!r}",
                               kind="Error")


# ------------------------------------------------------------------------------- status
def session_status(run_dir):
    """`step-status`: the last handback/state, read from disk. Never touches the PC."""
    run_dir = _run_dir(run_dir)
    state = StepState.load(run_dir)
    out = {
        "run_dir": str(run_dir),
        "session_dir": str(run_dir),
        "status": "missing",
        "mode": None,
        "phase": None,
        "step": 0,
        "screen": None,
        "last_known": None,
        "stopped": None,
        "handback": _read_json(run_dir / HANDBACK_FILE),
        "result": _read_json(run_dir / RESULT_FILE),
        "stop": _read_json(run_dir / STOP_FILE),
        "time": _now(),
    }
    if state is None:
        out["why"] = f"no {STATE_FILE} in {run_dir}: run step-start first"
        return out
    out.update({
        "status": state.status or "active",
        "mode": state.get("mode"),
        "phase": state.get("phase"),
        "step": state.step_count,
        "step_count": state.step_count,
        "screen": state.get("last_screen"),
        "last_known": state.get("last_known"),
        "loaded_franchise": state.get("loaded_franchise"),
        "save": state.get("save"),
        "target": state.get("target"),
        "session_id": state.get("session_id"),
        "clock": state.get("last_clock"),
        "week": state.get("last_week"),
        "stopped": state.get("stopped"),
        "last_action": state.get("last_action"),
        "updated_at": state.get("updated_at"),
    })
    return out


# ------------------------------------------------------------------- next-step helpers
NEXT_BY_SCREEN = {
    "GAME_PREGAME_PIVOT": {"action": "confirm", "allow_space": True,
                           "on_words": ["OVR", "BACK"]},
    "GAME_PREGAME_READY": {"action": "confirm", "target": "READY"},
    # MED-3: the dialog a tile load opens next. Proceed is what every measured load confirms
    # (`jobs._load_franchise`); the suggestion never offers CANCEL.
    "PROGRESSION_WARNING": {"action": "confirm", "target": "PROCEED WITHOUT PROGRESSION"},
    "GAME_KICKOFF": {"action": "confirm", "allow_space": True,
                     "on_words": ["KICKOFF", "DEEP KICK"], "hold": 1.5},
    "GAME_KICKOFF_RECEIVE": {"action": "wait", "seconds": 20, "until_change": True},
    "GAME_PLAY_CALL": {"action": "sim-chunk", "kind": "supersim-play"},
    "PAUSE_MENU": {"action": "sim-chunk", "kind": "supersim-play"},
    "SUPERSIM_JUMP_FORWARD": {"action": "confirm", "target": "CHANGE OF POSSESSION"},
    "SUPERSIM_MENU": {"action": "sim-chunk", "kind": "supersim-play"},
    "ADVANCE_MENU": {"action": "sim-chunk", "kind": "week"},
    "HUB_WEEKLY": {"action": "key", "key": "c"},
    "FRANCHISE_LIST": {"action": "look"},
    UNKNOWN: {"action": "wait", "seconds": 5, "until_change": True},
}


def suggest_next_step(state, observation=None):
    """The next primitive toward `state.target` (plan §2.3's pure next-step helper).

    It is guidance for the `--auto` loop and for an agent deciding what to do: every suggestion
    still goes through the same `execute_step` guards. In-game suggestions are supersim controls
    (`sim-chunk`), never a football key, so a loop can never call a play.
    """
    observation = observation or {}
    screen = observation.get("screen") or state.get("last_screen")
    if state.get("stopped") or state.get("status") == "done":
        return {"action": "step-status"}
    if screen == UNKNOWN or screen is None:
        # A blank/loading/transition frame is waited out, never pressed through.
        return {"action": "wait", "seconds": 5, "until_change": True}
    # The halftime sim decision reads only the clock **this observation** carries: the state's
    # `last_clock` is history, and deciding a sim on it is the blind sim M7 is about.
    frame_clock = observation.get("clock") or {}
    quarter, seconds = frame_clock.get("quarter_num"), frame_clock.get("seconds")
    in_game = screen in ("GAME_PLAY_CALL", "PAUSE_MENU", "SUPERSIM_MENU",
                         "SUPERSIM_JUMP_FORWARD", "GAME_KICKOFF", "GAME_KICKOFF_RECEIVE") \
        and state.get("mode") == "watch-game"
    if in_game and state.get("target") == "halftime" and screen not in ("GAME_KICKOFF",
                                                                       "GAME_KICKOFF_RECEIVE"):
        if screen == "SUPERSIM_JUMP_FORWARD":
            return {"action": "confirm", "target": "CHANGE OF POSSESSION"}
        # M-1281 M7: the sim decision is `sim.sim_step_for`'s, not a second clock rule. It refuses
        # an unreadable clock, refuses a quarter past the target (never sims past halftime), asks
        # for one play per press inside the last 90 s and stops at 30 s. A "stop" presses nothing:
        # on the super-sim menu a readable clock inside the ready window writes the recording
        # marker, and anywhere else the run hands over (Q1 — the half's last snap — is JR's).
        # Only this frame's clock counts: a stale `last_clock` is exactly the blind sim M7 is
        # about, so an observation without a readable clock is a stop, not a licence to press.
        step = sim.sim_step_for({"quarter": quarter, "seconds": seconds}, 2)
        if step == "stop":
            if screen == "SUPERSIM_MENU" and isinstance(seconds, int) and 0 < seconds <= 30:
                return {"action": "write-ready"}
            return {"action": "step-status"}
        if step == "coarse":
            return {"action": "sim-chunk", "kind": "supersim-quarter"}
        return {"action": "sim-chunk", "kind": "supersim-play"}
    if state.get("mode") != "watch-game":
        if screen in HUB_SCREENS or screen == "ADVANCE_MENU":
            return {"action": "sim-chunk", "kind": "week"}
        if screen == "FRANCHISE_LIST":
            # M-1349 MED-3 (JR 2026-11-13): a resumed sim-season/advance on CURRENT FRANCHISES
            # loads the save's OWN tile through the guarded confirm — `StepGuard.confirm_refusal`
            # only lets this session's tile through, and `_do_confirm` puts the border on it with
            # the list's own arrows before Space. A bare `look` here never left the screen.
            tile = _tile(state.get("save"))
            if tile:
                return {"action": "confirm", "target": tile}
    if screen == "HUB_GAMEDAY" and not state.get("allow_play_season_game"):
        return {"action": "sim-chunk", "kind": "week"}
    return dict(NEXT_BY_SCREEN.get(screen) or {"action": "look"})


class StepRunner:
    """One stepped session on disk; each method is one CLI call's worth of work (plan §2.3).

    `step_once` runs the suggested primitive (or `action_override`), and `advance_to` is the
    bounded `--auto` loop: it stops on `done`, on a refusal/handback it cannot improve, or at its
    step cap — never on a fixed script that outlives the screen it was written for.
    """

    def __init__(self, run_dir, *, driver=None, catalog=None, watcher=None,
                 highlight_reader=None, sleep=None, clock=None, folder=None):
        self.run_dir = _run_dir(run_dir)
        self.catalog = catalog or load_catalog()
        self.driver = driver
        self.watcher = watcher
        self.highlight_reader = highlight_reader
        self.sleep = sleep
        self.clock = clock
        self.folder = folder
        self.state = StepState.load(self.run_dir)

    def _kwargs(self):
        return {"driver": self.driver, "catalog": self.catalog, "watcher": self.watcher,
                "highlight_reader": self.highlight_reader, "sleep": self.sleep,
                "clock": self.clock, "folder": self.folder}

    def observation(self):
        if self.state is None:
            return {}
        return {"screen": self.state.get("last_screen"),
                "last_known": self.state.get("last_known"),
                "clock": self.state.get("last_clock"),
                "week": self.state.get("last_week"),
                "ocr": self.state.get("ocr")}

    def step_once(self, action_override=None, **kwargs):
        if self.state is None:
            return {"status": "refused", "kind": "NoSession",
                    "why": f"no {STATE_FILE} in {self.run_dir}: run step-start first"}
        suggested = suggest_next_step(self.state, self.observation())
        action = suggested.pop("action")
        if action_override:
            action, suggested = action_override, {}     # an override carries its own arguments
        suggested.update(kwargs)
        if action == "step-status":
            return session_status(self.run_dir)
        if action_override is None and action == "look" and _look_stalled(self.state):
            # M-1349 MED-3 (JR 2026-11-13): two identical looks in a row are a stall, not a
            # loop. Report it (handback, exit 2) with the next legal commands; press nothing.
            return _stall_handback(self.state)
        result = execute_step(self.run_dir, action, **{**self._kwargs(), **suggested})
        self.state = StepState.load(self.run_dir)
        return result

    def advance_to(self, max_steps=50, action_override=None):
        """Bounded `--auto`: step until the session leaves handback, refused, or the cap."""
        results, performed = [], 0
        last_key = None
        for _ in range(int(max_steps)):
            if self.state is None:
                break
            if self.state.get("status") == "done" or self.state.get("stopped"):
                break
            result = self.step_once(action_override=action_override)
            results.append(result)
            performed += 1
            if result.get("status") != "handback":
                break
            key = _change_key(self.observation())
            if action_override is None and key == last_key:
                break                                # two identical steps: a look/wait would spin
            last_key = key
        last = results[-1] if results else {"status": "handback"}
        return {**last, "steps_performed": performed, "results": len(results)}
