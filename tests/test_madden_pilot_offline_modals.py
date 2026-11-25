"""builder-98 (2026-11-20): the one-time offline dialogs a franchise load raises.

Offline only. The patching modal's fixture is a saved look copied from `data/pilot_runs/` (see the
README beside it); no PC, no database, no save.

**The gap.** A clone made before game build **3487906** raises `FRANCHISE PATCHING SUCCESS / Your
offline Franchise has been patched to the latest version.` on load, after the offline
`PROGRESSION_WARNING` or on its own. The modal has **one unlabelled `SELECT` hint and no button
label**, so on the parent catalog the frame was `UNKNOWN`: `jobs._load_franchise` waited 60/120 s
for a hub and handed back with the dialog still up. Measured on PC-1 in
`data/pilot_runs/2026-11-20_083743_sim-season` (steps 0012-0046, 35 looks) and on PC-2 in M-2376;
JR's ruling relayed in M-2382 is that Space dismisses it. The post-patch baseline (D40) was
hand-patched once, so only the older clones raise it — which is exactly the saves the tuning runs
clone (`CAREER-TUNE-PTUNE`, M-2376).

The tests pin: the modal is a catalog screen on its own measured frame; it changes no other frame's
class; its only exit is the measured one-Space dismiss; a load that meets both dialogs presses the
two Spaces and reaches the hub (the route PC-2 had to walk by hand); and the stepped session is
offered `dismiss` on it rather than a look that changes nothing.
"""
import copy
import glob
import json
from pathlib import Path

import pipeline.notify
import pytest

from tools.madden_pilot import jobs, step_advance
from tools.madden_pilot.__main__ import LOADING, ScriptedMadden
from tools.madden_pilot.navigate import Forbidden, Pilot, Stuck
from tools.madden_pilot.screens import Frame, classify, load_catalog

CAT = load_catalog()
FIXTURES = Path(__file__).with_name("fixtures") / "pilot_offline_modals"
CORPUS = Path(__file__).resolve().parents[1] / "data" / "pilot_runs"


def fixture_frame(name):
    """A saved look as `screens.Frame`: its own words and lines, no PNG needed to classify."""
    doc = json.loads((FIXTURES / f"{name}.json").read_text())
    return Frame(doc.get("png"), doc.get("words") or [], doc.get("lines") or [], doc.get("size"))


@pytest.fixture(autouse=True)
def no_real_notice(monkeypatch):
    sent = []
    monkeypatch.setattr(pipeline.notify, "notify", lambda msg, **kw: sent.append((msg, kw)) or True)
    return sent


@pytest.fixture(autouse=True)
def no_real_watcher(monkeypatch):
    monkeypatch.setattr(jobs, "watcher_running", lambda: False)


def make_pilot(tmp_path, fake, catalog=CAT):
    return Pilot(catalog, tmp_path, driver=fake, sleep=fake.sleep, clock=fake.clock,
                 highlight_reader=lambda frame, labels, spec: fake.highlight)


def words_frame(lines):
    words = []
    for i, line in enumerate(lines):
        for j, word in enumerate(str(line).split()):
            words.append({"text": word, "box": [100 + 120 * j, 40 * i, 100, 30], "line": i})
    return Frame(None, words, list(lines))


class PatchedCloneMadden(ScriptedMadden):
    """A scripted Madden whose clone predates the game build.

    `CAREER-TUNE-PTUNE` and its kind: confirming the tile raises `PROGRESSION_WARNING`, Proceed
    raises `FRANCHISE PATCHING SUCCESS`, and one Space on that modal loads the Weekly Hub. Those two
    transitions are the measured ones (PC-1's 2026-11-20 run, PC-2's M-2376); the rest of the fake
    is the shared script in `__main__`.
    """

    def on_key(self, name):
        select = self.keymap.get("select", "space")
        if name == select and self.screen == "PROGRESSION_WARNING":
            self.pending = [LOADING] * 3
            self.go("FRANCHISE_PATCHING_SUCCESS")
            return
        if name == select and self.screen == "FRANCHISE_PATCHING_SUCCESS":
            self.pending = [LOADING] * 3
            self.go("HUB_WEEKLY")
            return
        super().on_key(name)


# ------------------------------------------------------------ the screen on its measured frame
def test_the_patching_modal_is_the_screen_its_frame_now_classifies_as():
    """The modal's own saved look, UNKNOWN on the parent: three lines, no button label."""
    frame = fixture_frame("franchise_patched_0015")
    assert frame.has("FRANCHISE PATCHING SUCCESS")
    assert frame.has("PATCHED TO THE LATEST VERSION")
    assert frame.has("SELECT") and not frame.has("CONTINUE") and not frame.has("OK")
    assert classify(frame, CAT) == "FRANCHISE_PATCHING_SUCCESS"


def test_the_offline_warning_that_comes_first_is_unchanged():
    """The dialog before it (same run, step 0011) still classifies as PROGRESSION_WARNING."""
    assert classify(fixture_frame("progression_warning_0011"), CAT) == "PROGRESSION_WARNING"


NEW_SCREENS = [
    ("FRANCHISE_PATCHING_SUCCESS", "FRANCHISE PATCHING SUCCESS"),
    ("PLAY_SEASON_GAME_FLYOUT", "PLAY THE MOMENT"),
]


@pytest.mark.parametrize("name,anchor", NEW_SCREENS)
def test_each_new_entry_changes_only_its_own_frames_in_the_corpus(name, anchor):
    """Every frame a new entry moves is one that carries its own measured anchor.

    Classify the whole saved-look corpus twice, once with the entry and once without it: a screen
    may only change the frames it is about (MADDEN_PILOT.md §3.1 "Proving a signature or an
    entry"). The parent had 49 patching-modal looks over five runs; the flyout was never captured
    on this box, so its entry must move nothing here.
    """
    if not CORPUS.is_dir():
        pytest.skip("data/pilot_runs is git-ignored and absent")
    without = copy.deepcopy(CAT)
    without["screens"].pop(name)
    changed = 0
    for path in sorted(glob.glob(str(CORPUS / "*" / "steps" / "*.json"))):
        doc = json.loads(Path(path).read_text())
        frame = Frame(doc.get("png"), doc.get("words") or [], doc.get("lines") or [],
                      doc.get("size"))
        if classify(frame, without) == classify(frame, CAT):
            continue
        changed += 1
        assert frame.has(anchor), path
        assert classify(frame, CAT) == name, path
    if name == "FRANCHISE_PATCHING_SUCCESS":
        assert changed, "no frame in the corpus carries the patching modal"


# ---------------------------------------------------------------- the entry and its route
def test_the_modal_has_no_labelled_button_and_one_measured_dismiss():
    """No `options` and no `confirm_ok` (there is no label to confirm by name); every exit is the
    single `dismiss` the frame's `SELECT` takes, and nothing may be pressed by name on it."""
    spec = CAT["screens"]["FRANCHISE_PATCHING_SUCCESS"]
    assert spec["options"] == [] and spec["confirm_ok"] == []
    assert spec["all"] == ["FRANCHISE PATCHING SUCCESS"]
    assert spec.get("todo") is not True                # seen, measured, fully mapped
    assert spec["exits"], "a screen with no exit is the gap this batch closed"
    for target, steps in spec["exits"].items():
        assert steps == [["dismiss", 1]], (target, steps)


def test_the_modal_reaches_the_hubs_a_load_can_land_on(tmp_path):
    """`plan` from the modal: one dismiss onto the hub the load continues into."""
    pilot = Pilot(CAT, tmp_path)                         # no PC: plan() reads the catalog only
    for hub in ("HUB_WEEKLY", "HUB_GAMEDAY", "HUB_BYE", "DRAFT_HUB"):
        assert pilot.plan("FRANCHISE_PATCHING_SUCCESS", hub) == [
            ("FRANCHISE_PATCHING_SUCCESS", hub, [["dismiss", 1]])], hub


def test_nothing_plans_into_the_modal():
    """It is a dialog a load raises, never a way through: no screen's exit names it, so it can
    only ever be the start of a walk (the same shape ACCOUNT_ERROR has)."""
    for name, spec in CAT["screens"].items():
        assert "FRANCHISE_PATCHING_SUCCESS" not in (spec.get("exits") or {}), name


def test_the_warning_before_it_keeps_its_measured_exits():
    """PROGRESSION_WARNING's route is unchanged: Proceed loads, CANCEL backs out to the list."""
    spec = CAT["screens"]["PROGRESSION_WARNING"]
    assert spec["exits"]["HUB_WEEKLY"] == [["highlight", "PROCEED WITHOUT PROGRESSION"],
                                           ["confirm", "PROCEED WITHOUT PROGRESSION"]]
    assert spec["exits"]["FRANCHISE_LIST"] == [["highlight", "CANCEL"], ["confirm", "CANCEL"]]


# ------------------------------------------------------ the route a load actually walks (jobs)
def test_a_pre_patch_clone_load_dismisses_both_dialogs_and_reaches_the_hub(tmp_path):
    """The whole measured chain: tile -> Proceed -> the patching modal -> Space -> hub.

    Red on the parent: the modal classified UNKNOWN, so `_load_franchise` waited for a hub that
    never came and stopped `Stuck` with the dialog still up (PC-1's 2026-11-20 run, PC-2's M-2376).
    """
    fake = PatchedCloneMadden(CAT, tiles=["TUNE-X"], out=lambda s: None)
    pilot = make_pilot(tmp_path / "run", fake)
    jobs._load_franchise(pilot, "TUNE-X", save="CAREER-TUNE-X", folder=tmp_path / "none")
    assert fake.screen == "HUB_WEEKLY" and pilot.screen == "HUB_WEEKLY"
    assert [entry["screen"] for entry in fake.key_log if entry["name"] == "space"][-2:] == [
        "PROGRESSION_WARNING", "FRANCHISE_PATCHING_SUCCESS"]
    assert not (tmp_path / "run" / "stop.json").exists()


def test_a_load_that_never_raises_the_modal_presses_one_fewer_space(tmp_path):
    """The unchanged half: a post-patch clone (D40) only meets the progression warning."""
    log = []
    fake = ScriptedMadden(CAT, tiles=["TUNE-X"], out=log.append)
    pilot = make_pilot(tmp_path / "run", fake)
    jobs._load_franchise(pilot, "TUNE-X", save="CAREER-TUNE-X", folder=tmp_path / "none")
    assert fake.screen == "HUB_WEEKLY" and pilot.screen == "HUB_WEEKLY"
    text = "\n".join(log)
    assert "PROGRESSION_WARNING on PROCEED WITHOUT PROGRESSION -> HUB_WEEKLY" in text
    assert "FRANCHISE_PATCHING_SUCCESS" not in text


def test_a_load_that_meets_the_modal_without_the_warning_still_dismisses_it(tmp_path):
    """The modal can come on its own; the load path accepts it at either wait, not only after
    the warning."""
    class ModalOnlyMadden(PatchedCloneMadden):
        def on_key(self, name):
            select = self.keymap.get("select", "space")
            if self.screen == "FRANCHISE_LIST" and name == select:
                self.pending = [LOADING] * 3
                self.go("FRANCHISE_PATCHING_SUCCESS")
                return
            super().on_key(name)

    fake = ModalOnlyMadden(CAT, tiles=["TUNE-X"], out=lambda s: None)
    pilot = make_pilot(tmp_path / "run", fake)
    jobs._load_franchise(pilot, "TUNE-X", save="CAREER-TUNE-X", folder=tmp_path / "none")
    assert fake.screen == "HUB_WEEKLY" and pilot.screen == "HUB_WEEKLY"
    assert not (tmp_path / "run" / "stop.json").exists()


# --------------------------------------------------------------- the stepped session's offer
def test_a_stepped_session_is_offered_the_dismiss():
    """`step-do --action dismiss` exists exactly for a dialog whose every exit is one dismiss, and
    the step engine reads that off the catalog, not a screen name (ACCOUNT_ERROR's precedent)."""
    assert step_advance._single_dismiss_exit("FRANCHISE_PATCHING_SUCCESS") is True


def test_the_experience_flyout_is_recognised_but_takes_no_key():
    """The `PLAY SEASON GAME` flyout: one measured label, no exit, nothing pressable (todo).

    Its frame has not been read on this box, so the entry is deliberately a `todo` with the one
    label PC-2 quoted: it names the screen a stop lands on, and it can neither press nor be walked
    through. The direct-exe route reached the pregame without it (M-2376/M-2380), so no rule may
    assume it is on every route until its own frame is measured.
    """
    spec = CAT["screens"]["PLAY_SEASON_GAME_FLYOUT"]
    assert spec["all"] == ["PLAY THE MOMENT"]
    assert spec["todo"] is True and spec["no_route"] is True
    assert spec["confirm_ok"] == [] and spec["never_select"] is True and spec["exits"] == {}
    flyout = words_frame(["20-MINUTE EXPERIENCE", "PLAY THE MOMENT", "PLAY FULL GAME", "SELECT"])
    assert classify(flyout, CAT) == "PLAY_SEASON_GAME_FLYOUT"
    hub = words_frame(["GAMEDAY", "MANAGE ROSTER", "ADVANCE WEEK", "PLAY SEASON GAME"])
    assert classify(hub, CAT) == "HUB_GAMEDAY", "the hub behind the flyout is still the hub"


def test_the_league_success_dialog_is_its_own_screen_and_takes_no_pad_key(tmp_path):
    """Measured 2026-11-21 on PC-2 (`_route_pc2/steps/0131_UNKNOWN.png`, `0026_UNKNOWN.png`).

    The league's `SUCCESS … signed … to the practice squad` panel draws over a player card: the
    card keeps OCRing underneath while the rail goes dim, and **Space and Enter both left it up**.
    So the entry is `no_route` with the pad forbidden — a Space here is the one key that could land
    on the dimmed card — and its measured exit is a left click on the OK at (960,887), which the
    pilot has no command for; a driver that owns a click takes it.
    """
    dialog = words_frame(["SUCCESS",
                          "The Bills have signed FS C.Bishop to the practice squad.",
                          "SELECT"])
    assert classify(dialog, CAT) == "LEAGUE_SUCCESS_DIALOG"
    spec = CAT["screens"]["LEAGUE_SUCCESS_DIALOG"]
    assert spec["all"] == ["SUCCESS"]
    assert spec["any"] == ["practice squad", "signed"]
    assert spec["no_route"] is True and spec["confirm_ok"] == [] and spec["exits"] == {}
    assert {"space", "enter", "back"} <= set(spec["forbidden_keys"])

    pilot = Pilot(CAT, tmp_path)                     # plan() reads the catalog only
    assert pilot.plan("LEAGUE_SUCCESS_DIALOG", "HUB_WEEKLY") is None, "no way through it"
    assert pilot.plan("PLAYER_CARD", "LEAGUE_SUCCESS_DIALOG") is None, "nothing plans into it"
    pilot.screen, pilot.frame = "LEAGUE_SUCCESS_DIALOG", dialog
    with pytest.raises(Forbidden):
        pilot.press("space")
    with pytest.raises(Forbidden):
        pilot.press("enter")

    # A hub that merely says SUCCESS is not the dialog (the sentence is what anchors it).
    hub = words_frame(["SUCCESS", "GAMEDAY", "MANAGE ROSTER", "ADVANCE WEEK",
                       "PLAY SEASON GAME"])
    assert classify(hub, CAT) == "HUB_GAMEDAY", "the hub behind the dialog is still the hub"


def test_the_flyout_presses_nothing_and_no_walk_plans_through_it(tmp_path):
    pilot = Pilot(CAT, tmp_path)
    assert pilot.plan("HUB_GAMEDAY", "PLAY_SEASON_GAME_FLYOUT") is None
    for start in ("HUB_GAMEDAY", "HUB_WEEKLY", "FRANCHISE_PATCHING_SUCCESS"):
        assert "PLAY_SEASON_GAME_FLYOUT" not in {
            target for target, _ in (CAT["screens"][start].get("exits") or {}).items()}, start


def test_a_screen_whose_dialog_is_unknown_is_not_pressed():
    """The safety half: nothing on this dialog is a named confirm, so `confirm` cannot be reached
    with an allow-listed label invented for it."""
    spec = CAT["screens"]["FRANCHISE_PATCHING_SUCCESS"]
    assert spec["confirm_ok"] == []
    frame = fixture_frame("franchise_patched_0015")
    assert not frame.has("YES") and not frame.has("CONTINUE")
