"""U2: the pilot's draft-class import (`jobs.select_draft_class`, CLI `draft-class`).

The route is the one measured from JR's `load_draft.mov` and written up in
`docs/reference/DRAFT_CLASS_IMPORT_FLOW.md`; the screens it needs are the catalog entries
`DRAFT_CLASS_PROGRESS`, `DRAFT_CLASS_FILES`, `DRAFT_CLASS_MENU`, `DRAFT_BOARD` and
`SCOUTING_BOARD`. Every frame below is built from the measured strings — no OCR, no PC, no
window, no database, no network. The fake pilot presses nothing real: it records each key and
refuses a Space it was not allowed to make, so the guards are tested rather than assumed.
"""
import hashlib
import json

import pytest

from tools.madden_pilot import __main__ as cli
from tools.madden_pilot import jobs
from tools.madden_pilot.navigate import Stuck
from tools.madden_pilot.screens import Frame, classify, load_catalog

CAT = load_catalog()

# --------------------------------------------------------------- the measured frames
HUB_BEFORE = [
    "2026. WEEK 1",
    "WEEKLY HUB",
    "GAMEDAY",
    "MANAGE ROSTER",
    "COACH CENTRAL",
    "LEAGUE",
    "OPTIONS",
    "WHICH ROOKIES WILL WE SEE IN APRIL'S DRAFT?",
    "CHOOSE THE TYPE OF DRAFT CLASS YOU WANT TO USE FOR THIS SEASON.",
    "BEARS WEEK",
    "UPGRADES AVAILABLE FOR PANTHERS PLAYERS",
    "BUILD THE BOARD",
]
HUB_AFTER = [
    "2026. WEEK 1",
    "WEEKLY HUB",
    "GAMEDAY",
    "MANAGE ROSTER",
    "BEARS WEEK",
    "UPGRADES AVAILABLE FOR PANTHERS PLAYERS",
    "BUILD THE BOARD",
    "IS A STAFF SHAKE UP COMING?",
]
MENU = [
    "DRAFT CLASS",
    "KEEP AUTO GENERATED ROOKIES",
    "SELECT FROM THE DOWNLOAD CENTER",
    "IMPORT LOCAL FILE",
    "A SELECT",
    "B BACK",
]
FILES = [
    "DRAFT CLASS",
    "FILE NAME",
    "DATE",
    "TYPE",
    "DRAFTCLASS",
    "12/11/2026",
    "Draft Class",
    "X LOAD FILE",
    "Y DELETE FILE",
    "B BACK",
]
FILES_EMPTY = [
    "DRAFT CLASS",
    "FILE NAME",
    "DATE",
    "TYPE",
    "NO FILES",
    "B BACK",
]
FILES_TWO_ROWS = [
    "DRAFT CLASS",
    "FILE NAME",
    "DATE",
    "TYPE",
    "DRAFTCLASS",
    "12/11/2026",
    "Draft Class",
    "CFB2027",
    "12/10/2026",
    "Draft Class",
    "X LOAD FILE",
    "Y DELETE FILE",
    "B BACK",
]
FILES_OTHER_NAME = [
    "DRAFT CLASS",
    "FILE NAME",
    "DATE",
    "TYPE",
    "CFB2027",
    "12/11/2026",
    "Draft Class",
    "X LOAD FILE",
    "Y DELETE FILE",
    "B BACK",
]
PROGRESS = [
    "DRAFT CLASS IMPORT",
    "26%",
    "IMPORTING 450 PLAYERS. PLEASE WAIT...",
    "CANCEL",
]
BOARD = [
    "FAV",
    "RANK",
    "+/-",
    "NAME",
    "POS",
    "AGE",
    "PROJ",
    "TALENT",
    "SCOUTED %",
    "ARCHETYPE",
    "AWR",
    "CAR",
    "JEREMIAH SMITH",
    "WR",
    "223 LBS",
    "6'3\"",
    "OHIO STATE",
]
BOARD_TUTORIAL = BOARD + [
    "Reveal Through Scouting",
    "Information like a player's Archetype and talent range will be revealed once the player "
    "has a high enough scouted %.",
]
SCOUTING = [
    "TOP 10 PROSPECTS",
    "HIRE SCOUTS",
    "REGIONAL SCOUTING",
    "NATIONAL SCOUTING",
    "SUPER-FOCUS SCOUTING",
    "PRIVATE WORKOUTS",
    "TEAM NEEDS",
]

MENU_ROWS = ["KEEP AUTO GENERATED ROOKIES", "SELECT FROM THE DOWNLOAD CENTER", "IMPORT LOCAL FILE"]


def frame_of(lines):
    """A `screens.Frame` from OCR lines, the same reads (`has`, `text`) a captured frame makes."""
    return Frame(None, lines=list(lines))


# ------------------------------------------------------------------------- the fake pilot
class FakePilot:
    """A scripted pilot: named frames, one scripted transition per press, every key recorded.

    It refuses what the live pilot refuses, so a job that pressed wrongly would fail here:
    a Space outside `confirm_on` (the job's one direct Space must be on the hub card), a Space
    on a label the frame does not carry, a `confirm_on` whose highlight is elsewhere, and a Back
    on the hub (Back there opens the quit dialog).
    """

    def __init__(self, frames, start, *, on_key=None, on_confirm=None, on_wait=None,
                 defaults=None, options=None, run_dir):
        self.frames = frames
        self.on_key = dict(on_key or {})
        self.on_confirm = dict(on_confirm or {})
        self.on_wait = dict(on_wait or {})
        self.defaults = dict(defaults or {})
        self.options = dict(options or {})
        self.run_dir = run_dir
        self.dry_run = True
        self.machine = "test"
        self.policy = {}
        self.keys = []          # (screen, what, label-or-key)
        self.looks = 0
        self.gotos = []
        self.screen = None
        self.frame = None
        self.highlight = None
        self._go(start)

    def _go(self, screen, frame_key=None):
        self.screen = screen
        self.frame = self.frames[frame_key or screen]
        self.highlight = self.defaults.get(screen)
        opts = self.options.get(screen) or []
        self.idx = opts.index(self.highlight) if self.highlight in opts else 0

    # ---------------------------------------------------------------- reads
    def look(self, fresh=False):
        self.looks += 1
        return self.frame, self.screen

    def wait_for(self, screens, timeout=30, poll=1.0):
        screens = [screens] if isinstance(screens, str) else list(screens)
        if self.screen in screens:
            return self.frame, self.screen
        hop = self.on_wait.get(self.screen)
        if hop is None:
            raise Stuck(f"waited for {screens}, still on {self.screen}")
        self._go(*hop)
        if self.screen not in screens:
            raise Stuck(f"waited for {screens}, landed on {self.screen}")
        return self.frame, self.screen

    # ---------------------------------------------------------------- presses
    def press(self, key, hold=None, wait=0.6, times=1, _confirm=False):
        name = {"select": "space", "back": "backspace"}.get(key, key)
        self.keys.append((self.screen, name, None))
        if name == "space" and not _confirm:
            raise AssertionError(f"Space on {self.screen} outside confirm_on")
        if name == "backspace" and self.screen in ("HUB_WEEKLY", "HUB_WEEKLY_DRAFT_CARD"):
            raise AssertionError("a Back on the hub opens the quit dialog")
        if name == "space" and self.screen in ("HUB_WEEKLY", "HUB_WEEKLY_DRAFT_CARD"):
            assert (self.frame.has(jobs.DRAFT_CLASS_CARD_BODY)
                    or self.frame.has(jobs.DRAFT_CLASS_CARD_HEADLINE)), \
                "Space on the hub without the draft-class card's own body line on the frame"
        if name == "down":
            opts = self.options.get(self.screen) or []
            if opts:
                self.idx = min(len(opts) - 1, self.idx + 1)
                self.highlight = opts[self.idx]
            return
        hop = self.on_key.get((self.screen, name))
        if hop:
            self._go(*hop)

    def confirm_on(self, screen, label, wait=1.0):
        self.keys.append((self.screen, "space", label))
        if self.screen != screen:
            raise Stuck(f"confirm_on expected {screen}, on {self.screen}")
        if not self.frame.has(label):
            raise Stuck(f"confirm_on {label!r}: the label is not on the frame")
        if self.highlight is not None and self.highlight != label:
            raise Stuck(f"confirm_on {label!r}: the highlight reads {self.highlight!r}")
        hop = self.on_confirm.get((screen, label))
        if hop:
            self._go(*hop)
            return
        raise Stuck(f"confirm_on {label!r} has no scripted transition")

    def dismiss(self, screen=None):
        self.keys.append((self.screen, "space", "dismiss"))
        if screen is not None and self.screen != screen:
            raise Stuck(f"dismiss expected {screen}, on {self.screen}")
        if any(self.frame.has(word) for word in jobs.DRAFT_CLASS_TUTORIAL):
            self.frame = self.frames["DRAFT_BOARD_CLEAN"]

    def goto(self, target, **kwargs):
        self.gotos.append(target)
        self._go(target)

    def stop(self, reason, kind=Stuck, **kwargs):
        raise kind(reason)

    def sleep(self, seconds):
        return None


def fake_pilot(tmp_path, *, hub=HUB_BEFORE, hub_screen="HUB_WEEKLY", files=FILES,
               board=BOARD, first_back_lands="SCOUTING_BOARD"):
    """The pilot scripted along the measured route; `first_back_lands` moves the first Back."""
    frames = {
        "HUB_WEEKLY": frame_of(HUB_BEFORE),
        "HUB_WEEKLY_DRAFT_CARD": frame_of(HUB_BEFORE),
        "HUB_WEEKLY_AFTER": frame_of(HUB_AFTER),
        "DRAFT_CLASS_MENU": frame_of(MENU),
        "DRAFT_CLASS_FILES": frame_of(files),
        "DRAFT_CLASS_PROGRESS": frame_of(PROGRESS),
        "DRAFT_BOARD": frame_of(board),
        "DRAFT_BOARD_CLEAN": frame_of(BOARD),
        "SCOUTING_BOARD": frame_of(SCOUTING),
    }
    if hub is HUB_AFTER:
        frames["HUB_WEEKLY"] = frame_of(HUB_AFTER)
    on_key = {
        ("HUB_WEEKLY", "space"): ("DRAFT_CLASS_MENU", None),
        ("HUB_WEEKLY_DRAFT_CARD", "space"): ("DRAFT_CLASS_MENU", None),
        ("DRAFT_BOARD", "backspace"): (first_back_lands,
                                       "HUB_WEEKLY_AFTER" if first_back_lands == "HUB_WEEKLY" else None),
        ("SCOUTING_BOARD", "backspace"): ("HUB_WEEKLY", "HUB_WEEKLY_AFTER"),
    }
    on_confirm = {
        ("DRAFT_CLASS_MENU", "IMPORT LOCAL FILE"): ("DRAFT_CLASS_FILES", None),
        ("DRAFT_CLASS_FILES", "DRAFTCLASS"): ("DRAFT_CLASS_PROGRESS", None),
    }
    on_wait = {"DRAFT_CLASS_PROGRESS": ("DRAFT_BOARD", None)}
    defaults = {"DRAFT_CLASS_MENU": "KEEP AUTO GENERATED ROOKIES", "DRAFT_CLASS_FILES": "DRAFTCLASS"}
    options = {"DRAFT_CLASS_MENU": MENU_ROWS, "DRAFT_CLASS_FILES": ["DRAFTCLASS"]}
    return FakePilot(frames, hub_screen, on_key=on_key, on_confirm=on_confirm, on_wait=on_wait,
                     defaults=defaults, options=options, run_dir=tmp_path)


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    """No ntfy notice and no capture from a test (the job writes result.json into tmp_path)."""
    monkeypatch.setattr(jobs, "_send", lambda *args, **kwargs: None)
    return None


def staged_fn(calls):
    """A `draft_class_store.stage` stand-in that only records its arguments."""
    def stage(season, saves_dir, **kwargs):
        calls.append({"season": season, "saves": str(saves_dir), **kwargs})
        return {"source": f"class-{season}", "target": f"{saves_dir}/CAREERDRAFT-DRAFTCLASS",
                "sha256": "0" * 64, "bytes": 10, "dry_run": bool(kwargs.get("dry_run"))}
    return stage


# --------------------------------------------------------------------- the route, in order
def test_the_job_walks_the_measured_route_in_order(tmp_path):
    pilot = fake_pilot(tmp_path)
    calls = []
    result = jobs.select_draft_class(pilot, 2029, save_dir=tmp_path / "saves",
                                     stage_fn=staged_fn(calls))

    assert result["status"] == "ok", result
    assert result["season"] == 2029
    assert result["entries"] == 1
    assert result["selected"] == "DRAFTCLASS"
    assert result["players"] == 450
    assert result["route"] == list(jobs.DRAFT_CLASS_ROUTE)
    assert result["card_after"] is False
    assert result["staged"]["target"].endswith("CAREERDRAFT-DRAFTCLASS")
    assert calls == [{"season": 2029, "saves": str(tmp_path / "saves"), "dry_run": False}]
    assert pilot.gotos == []            # the hub is where it starts, so no tab was walked

    # One Space on the hub card, two Downs, Space on IMPORT LOCAL FILE, Space on the row, and two
    # Backs — nothing else, and no key at all while the import banner was up.
    assert pilot.keys == [
        ("HUB_WEEKLY", "space", None),
        ("DRAFT_CLASS_MENU", "down", None),
        ("DRAFT_CLASS_MENU", "down", None),
        ("DRAFT_CLASS_MENU", "space", jobs.DRAFT_CLASS_MENU_ROW),
        ("DRAFT_CLASS_FILES", "space", jobs.DRAFT_CLASS_STAGED_ROW),
        ("DRAFT_BOARD", "backspace", None),
        ("SCOUTING_BOARD", "backspace", None),
    ], pilot.keys
    assert all(screen != "DRAFT_CLASS_PROGRESS" for screen, _, _ in pilot.keys)


def test_the_hub_card_screen_the_catalog_already_names_is_the_same_start(tmp_path):
    """A focused draft-class card reads `HUB_WEEKLY_DRAFT_CARD`; the job must not walk off it."""
    pilot = fake_pilot(tmp_path, hub_screen="HUB_WEEKLY_DRAFT_CARD")
    result = jobs.select_draft_class(pilot, 2029, save_dir=tmp_path / "saves",
                                     stage_fn=staged_fn([]))
    assert result["status"] == "ok", result
    assert result["route"][0] == "HUB_WEEKLY_DRAFT_CARD"
    assert pilot.gotos == []


def test_the_tutorial_callout_is_dismissed_before_the_first_back(tmp_path):
    pilot = fake_pilot(tmp_path, board=BOARD_TUTORIAL)
    result = jobs.select_draft_class(pilot, 2029, save_dir=tmp_path / "saves",
                                     stage_fn=staged_fn([]))
    assert result["status"] == "ok", result
    assert ("DRAFT_BOARD", "space", "dismiss") in pilot.keys
    backs = [k for k in pilot.keys if k[1] == "backspace"]
    assert len(backs) == 2


# ---------------------------------------------------------------------------- the guards
def test_a_hub_without_the_card_is_already_imported_and_presses_nothing(tmp_path):
    pilot = fake_pilot(tmp_path, hub=HUB_AFTER)
    result = jobs.select_draft_class(pilot, 2029, save_dir=tmp_path / "saves",
                                     stage_fn=staged_fn([]))
    assert result["status"] == "already_imported", result
    assert pilot.keys == []
    assert pilot.gotos == [] and pilot.looks == 1


def test_an_empty_file_list_stops_with_no_files(tmp_path):
    pilot = fake_pilot(tmp_path, files=FILES_EMPTY)
    result = jobs.select_draft_class(pilot, 2029, save_dir=tmp_path / "saves",
                                     stage_fn=staged_fn([]))
    assert result["status"] == "stopped", result
    assert "NO FILES" in result["reason"]
    assert all(screen != "DRAFT_CLASS_FILES" for screen, _, _ in pilot.keys)


def test_two_rows_stop_before_any_space_on_the_list(tmp_path):
    pilot = fake_pilot(tmp_path, files=FILES_TWO_ROWS)
    result = jobs.select_draft_class(pilot, 2029, save_dir=tmp_path / "saves",
                                     stage_fn=staged_fn([]))
    assert result["status"] == "stopped", result
    assert "2 file row" in result["reason"]
    assert all(screen != "DRAFT_CLASS_FILES" for screen, _, _ in pilot.keys)
    # the menu's own Space is the last key: nothing was pressed through the stop
    assert pilot.keys[-1] == ("DRAFT_CLASS_MENU", "space", jobs.DRAFT_CLASS_MENU_ROW)


def test_one_row_with_another_name_is_not_confirmed(tmp_path):
    pilot = fake_pilot(tmp_path, files=FILES_OTHER_NAME)
    result = jobs.select_draft_class(pilot, 2029, save_dir=tmp_path / "saves",
                                     stage_fn=staged_fn([]))
    assert result["status"] == "stopped", result
    assert "DRAFTCLASS" in result["reason"]
    assert all(screen != "DRAFT_CLASS_FILES" for screen, _, _ in pilot.keys)


def test_a_first_back_that_reaches_the_hub_takes_no_second_back(tmp_path):
    """If the scouting board is skipped the job stops rather than spending a Back on the hub."""
    pilot = fake_pilot(tmp_path, first_back_lands="HUB_WEEKLY")
    result = jobs.select_draft_class(pilot, 2029, save_dir=tmp_path / "saves",
                                     stage_fn=staged_fn([]))
    assert result["status"] == "stopped", result
    backs = [key for key in pilot.keys if key[1] == "backspace"]
    assert backs == [("DRAFT_BOARD", "backspace", None)], pilot.keys


def test_a_missing_class_is_refused_before_anything_is_pressed(tmp_path):
    def stage(season, saves_dir, **kwargs):
        raise SystemExit("no class file for season 2031")
    pilot = fake_pilot(tmp_path)
    result = jobs.select_draft_class(pilot, 2031, save_dir=tmp_path / "saves", stage_fn=stage)
    assert result["status"] == "refused", result
    assert "no class file" in result["why"]
    assert pilot.keys == [] and pilot.looks == 0


# ------------------------------------------------------------------------------ --dry-run
def make_class(tmp_path, monkeypatch, season=2029):
    """A small class file and manifest in a temporary class folder (`MU_DRAFT_CLASS_DIR`)."""
    folder = tmp_path / "classes"
    folder.mkdir()
    body = b"FBCHUNKS" + b"\0" * 64
    path = folder / f"CAREERDRAFT-CFB{season}"
    path.write_bytes(body)
    (folder / f"CAREERDRAFT-CFB{season}.manifest.json").write_text(json.dumps(
        {"draft_season": season, "file": path.name,
         "sha256": hashlib.sha256(body).hexdigest(), "bytes": len(body), "prospects": 450}))
    monkeypatch.setenv("MU_DRAFT_CLASS_DIR", str(folder))
    return path


def test_dry_run_prints_the_route_and_does_nothing(tmp_path, monkeypatch, capsys):
    make_class(tmp_path, monkeypatch)
    saves = tmp_path / "saves"
    saves.mkdir()
    pilot = fake_pilot(tmp_path)
    result = jobs.select_draft_class(pilot, 2029, save_dir=saves, dry_run=True)
    assert result["status"] == "ok", result
    assert result["route"] == list(jobs.DRAFT_CLASS_ROUTE)
    assert result["selected"] is None and result["players"] is None
    assert pilot.keys == [] and pilot.looks == 0
    assert list(saves.iterdir()) == []          # nothing was staged
    printed = capsys.readouterr().out
    assert "DRAFT_CLASS_MENU" in printed and "DRAFT_BOARD" in printed


def test_the_cli_lists_the_job_and_its_dry_run_exits_zero(tmp_path, monkeypatch, capsys):
    make_class(tmp_path, monkeypatch)
    saves = tmp_path / "saves"
    saves.mkdir()
    run_dir = tmp_path / "run"
    code = cli.main(["draft-class", "--season", "2029", "--saves", str(saves), "--dry-run",
                     "--run-dir", str(run_dir)], out=lambda line: None)
    assert code == 0
    assert list(saves.iterdir()) == []
    result = json.loads((run_dir / "result.json").read_text())
    assert result["status"] == "ok" and result["job"] == "draft-class"
    assert result["route"] == list(jobs.DRAFT_CLASS_ROUTE)


def test_the_job_is_registered():
    assert jobs.JOBS["draft-class"] is jobs.select_draft_class


# ------------------------------------------------------------------- catalog correctness
def test_the_new_screens_classify_from_their_measured_words():
    assert classify(frame_of(MENU), CAT) == "DRAFT_CLASS_MENU"
    assert classify(frame_of(FILES), CAT) == "DRAFT_CLASS_FILES"
    assert classify(frame_of(FILES_EMPTY), CAT) == "DRAFT_CLASS_FILES"
    assert classify(frame_of(FILES_TWO_ROWS), CAT) == "DRAFT_CLASS_FILES"
    assert classify(frame_of(PROGRESS), CAT) == "DRAFT_CLASS_PROGRESS"
    assert classify(frame_of(BOARD), CAT) == "DRAFT_BOARD"
    assert classify(frame_of(BOARD_TUTORIAL), CAT) == "DRAFT_BOARD"
    assert classify(frame_of(SCOUTING), CAT) == "SCOUTING_BOARD"


def test_the_file_list_is_told_from_the_save_as_list_it_shares_its_headers_with():
    """`SAVEPOINT_DIALOG` has the same three column headers, so order and words must separate them."""
    save_as = frame_of(["SAVE AS", "FILE NAME", "DATE", "TYPE", "NEW...", "CAREER-TUNE-X",
                        "12/11/2026", "Franchise"])
    assert classify(save_as, CAT) == "SAVEPOINT_DIALOG"
    assert classify(frame_of(FILES), CAT) == "DRAFT_CLASS_FILES"
    assert classify(frame_of(HUB_BEFORE), CAT) == "HUB_WEEKLY_DRAFT_CARD"
    assert classify(frame_of(HUB_AFTER), CAT) == "HUB_WEEKLY"


def test_space_is_allowed_on_exactly_one_label_per_screen():
    menu = CAT["screens"]["DRAFT_CLASS_MENU"]
    files = CAT["screens"]["DRAFT_CLASS_FILES"]
    assert menu["confirm_ok"] == ["IMPORT LOCAL FILE"]
    assert menu["default"] == "KEEP AUTO GENERATED ROOKIES"
    assert "KEEP AUTO GENERATED ROOKIES" not in menu["confirm_ok"]
    assert files["confirm_ok"] == ["DRAFTCLASS"]
    assert not any("DELETE" in label for label in files["confirm_ok"])
    assert not any("KEEP" in label for label in menu["confirm_ok"])
    # a screen the route only passes through never takes Space
    for name in ("DRAFT_CLASS_PROGRESS", "DRAFT_BOARD", "SCOUTING_BOARD"):
        assert CAT["screens"][name]["confirm_ok"] == [], name


def test_the_route_needs_no_key_outside_space_and_back():
    """Every step is a Space (confirm), a Back, or the menu's highlight move — no letter key."""
    for screen in ("DRAFT_CLASS_MENU", "DRAFT_CLASS_FILES", "DRAFT_BOARD", "SCOUTING_BOARD"):
        for target, steps in CAT["screens"][screen].get("exits", {}).items():
            assert target in CAT["screens"], (screen, target)
            for step in steps:
                assert step[0] in ("confirm", "highlight", "back"), (screen, step)
    assert CAT["screens"]["SCOUTING_BOARD"]["exits"] == {"HUB_WEEKLY": [["back", 1]]}
