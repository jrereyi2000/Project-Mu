"""tools/madden_failures.py: the failure index groups, masks and classifies the pilot's run dirs.

The fixture tree below is the whole point of the tool in miniature: an ok run, a stop whose
reason carries volatile parts (a window title and a duration), a handback, a run with no record,
a second run with the same signature, and one signature nothing in the guide knows.
"""

import json
from pathlib import Path

import pytest

from tools import madden_failures as mf

NO_WINDOW = "no 'Madden NFL 27' window after {seconds}s"
VSOCK = (
    "driver failed on look: win_agent look printed no JSON (exit 1):  "
    "<3>WSL (1867054 - ) ERROR: UtilAcceptVsock:281: accept4 failed 110"
)


def write_run(root: Path, name: str, record=None, record_name="result.json", steps=()):
    """One run dir: a record file plus optional steps/ frames."""
    run = root / name
    run.mkdir(parents=True)
    if record is not None:
        (run / record_name).write_text(json.dumps(record), encoding="utf-8")
    if steps:
        frame_dir = run / "steps"
        frame_dir.mkdir()
        for frame in steps:
            (frame_dir / frame).write_bytes(b"png")
    return run


def failure(name, reason, kind="Stuck", status="stopped", minutes=1.0, job="boot-game"):
    return {
        "job": job,
        "status": status,
        "kind": kind,
        "reason": reason,
        "minutes": minutes,
        "started": "2026-11-16T00:00:00",
        "run_dir": name,
    }


def guide_file(tmp: Path, *rows, header=True):
    """A guide with the tool's own table shape (Key | Symptom | Cause | Fix | Evidence | Status)."""
    lines = ["# a fixture guide", ""]
    if header:
        lines += ["| Key | Symptom | Cause | Fix | Evidence | Status |", "|---|---|---|---|---|---|"]
        lines += [f"| `{key}` | symptom | cause | fix | evidence | {status} |" for key, status in rows]
    path = tmp / "GUIDE.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


@pytest.fixture
def tree(tmp_path):
    root = tmp_path / "pilot_runs"
    root.mkdir()
    write_run(root, "2026-11-10_010000_launch", {"job": "launch", "status": "ok", "minutes": 2.0})
    write_run(root, "2026-11-10_020000_boot-game", failure("a", NO_WINDOW.format(seconds=600), minutes=10.0, status="handback"), record_name="handback.json", steps=["0001_UNKNOWN.png"])
    write_run(root, "2026-11-12_030000_launch", failure("b", NO_WINDOW.format(seconds=300), job="launch", minutes=5.0))
    write_run(root, "2026-11-13_040000_sim-season", failure("c", VSOCK.replace("\n", ""), minutes=2.5))
    write_run(root, "2026-11-14_050000_sim-season", None, steps=["0001_LOOK.png", "0002_LOOK.png"])
    write_run(root, "2026-11-15_060000_quit", failure("d", "something nobody has seen before", minutes=1.0), record_name="stop.json")
    return root


@pytest.fixture
def clean_tree(tmp_path):
    """The same tree without the unclassifiable run, so a complete guide can clear `--check`."""
    root = tmp_path / "clean_runs"
    root.mkdir()
    write_run(root, "2026-11-10_010000_launch", {"job": "launch", "status": "ok", "minutes": 2.0})
    write_run(
        root,
        "2026-11-10_020000_boot-game",
        failure("a", NO_WINDOW.format(seconds=600), minutes=10.0, status="handback"),
        record_name="handback.json",
        steps=["0001_UNKNOWN.png"],
    )
    write_run(root, "2026-11-13_040000_sim-season", failure("c", VSOCK.replace("\n", ""), minutes=2.5))
    write_run(root, "2026-11-14_050000_sim-season", None, steps=["0001_LOOK.png"])
    return root


def test_mask_normalises_the_volatile_parts():
    assert mf.mask(NO_WINDOW.format(seconds=600)) == mf.mask(NO_WINDOW.format(seconds=300))
    assert mf.mask(NO_WINDOW.format(seconds=600)) == "no <window> window after <seconds>"
    # A doubles duration, a WSL pid, a save/tile name and a Windows path all become slots.
    assert mf.mask("after refocusing for 76.85998995400041s") == "after refocusing for <seconds>"
    assert mf.mask("<3>WSL (3688517 - ) ERROR: x") == "WSL ERROR: x"
    assert mf.mask("couldn't find the TUNE-NF1 tile") == "couldn't find the <save> tile"
    assert mf.mask("Windows Python not found at /mnt/c/Mu/Scripts/python.exe") == (
        "Windows Python not found at <path>"
    )
    # The driver's op name is masked so one class covers look/key/windows.
    assert mf.mask("driver failed on windows: x") == "driver failed: x"
    # A reason keeps its meaning: two different screens stay different.
    assert mf.mask("goto HUB_WEEKLY timed out on HUB_OTHER") != mf.mask(
        "goto HUB_WEEKLY timed out on HUB_BYE"
    )


def test_volatile_parts_do_not_split_one_signature(tree):
    scan = mf.scan(str(tree))
    groups = mf.group(scan.failures)
    no_window = [g for g in groups if g.key == "launch-no-window"]
    assert len(no_window) == 1
    assert no_window[0].count == 2
    assert no_window[0].minutes == pytest.approx(15.0)
    assert no_window[0].signature == "Stuck · no <window> window after <seconds>"


def test_first_last_and_the_newest_example_win(tree):
    groups = mf.group(mf.scan(str(tree)).failures)
    no_window = next(g for g in groups if g.key == "launch-no-window")
    assert no_window.first == "2026-11-10_020000_boot-game"
    assert no_window.last == "2026-11-12_030000_launch"
    assert no_window.latest.run_name == "2026-11-12_030000_launch"
    # The handback's own screenshot is absent, so the frame is the last step written.
    assert no_window.failures[0].frame.endswith("2026-11-10_020000_boot-game/steps/0001_UNKNOWN.png")


def test_a_screenshot_field_wins_over_the_step_walk(tmp_path):
    root = tmp_path / "pilot_runs"
    root.mkdir()
    record = failure("a", NO_WINDOW.format(seconds=600))
    record["screenshot"] = "/x/shown.png"
    write_run(root, "2026-11-10_020000_boot-game", record, steps=["0001_UNKNOWN.png"])
    (run,) = mf.scan(str(root)).failures
    assert run.frame == "/x/shown.png"


def test_ok_runs_and_step_handbacks_are_not_failures(tmp_path):
    root = tmp_path / "pilot_runs"
    root.mkdir()
    write_run(root, "2026-11-10_010000_launch", {"job": "launch", "status": "ok", "minutes": 2.0})
    write_run(
        root,
        "2026-11-10_020000_sim-season",
        {"status": "handback", "kind": "StepHandback", "reason": "step session started on FRANCHISE_LIST"},
        record_name="handback.json",
    )
    scan = mf.scan(str(root))
    assert scan.ok == 1
    assert scan.step_handback == 1
    assert scan.failures == []
    assert scan.ok_minutes == pytest.approx(2.0)


def test_a_capture_folder_is_not_a_killed_run(tmp_path):
    """`data/pilot_runs` also holds hand-made capture folders; they are not failures."""
    root = tmp_path / "pilot_runs"
    root.mkdir()
    capture = root / "2026-11-13_halftime-v043"
    capture.mkdir()
    (capture / "RUN_NOTES.md").write_text("notes", encoding="utf-8")
    (capture / "boot").mkdir()
    # A hand-made probe folder IS a run: it writes steps/, even without a job-style name.
    write_run(root, "2026-11-10_draftlook", None, steps=["0001_FRANCHISE_LIST.png"])
    scan = mf.scan(str(root))
    assert scan.not_a_run == 1
    assert scan.no_record == 1
    assert [f.run_name for f in scan.failures] == ["2026-11-10_draftlook"]


def test_a_run_with_no_record_is_its_own_signature_with_its_last_frame(tree):
    groups = {g.key: g for g in mf.group(mf.scan(str(tree)).failures)}
    incomplete = groups["incomplete-run"]
    assert incomplete.count == 1
    assert incomplete.signature == "incomplete · no result/stop/handback record (the run was killed)"
    assert incomplete.latest.frame.endswith("2026-11-14_050000_sim-season/steps/0002_LOOK.png")
    assert incomplete.minutes == 0.0


def test_a_stop_json_only_run_is_read(tmp_path):
    root = tmp_path / "pilot_runs"
    root.mkdir()
    write_run(
        root,
        "2026-11-10_draftsim",
        {"kind": "Stuck", "reason": VSOCK.replace("\n", ""), "step": 3},
        record_name="stop.json",
    )
    (run,) = mf.scan(str(root)).failures
    assert run.key == "driver-vsock"
    assert run.record == "stop.json"
    assert run.status == "stopped"


def test_a_refusal_reads_why_and_keeps_its_minutes(tmp_path):
    root = tmp_path / "pilot_runs"
    root.mkdir()
    write_run(
        root,
        "2026-11-16_082646_boot-game",
        {
            "job": "boot-game",
            "status": "refused",
            "why": "MMCModManager.exe is already open: close it and launch again",
            "minutes": 0.03,
        },
    )
    (run,) = mf.scan(str(root)).failures
    assert run.key == "refused-mmc-open"
    assert run.signature == "refused · MMCModManager.exe is already open"
    assert run.minutes == pytest.approx(0.03)


def test_an_unknown_reason_is_unclassified_and_prints_for_investigation(tree, tmp_path, capsys):
    guide = guide_file(tmp_path)
    groups = mf.group(mf.scan(str(tree)).failures)
    unknown = [g for g in groups if not g.key]
    assert len(unknown) == 1
    assert unknown[0].signature == "Stuck · something nobody has seen before"

    mf.main(["--root", str(tree), "--guide", str(guide)])
    out = capsys.readouterr().out
    assert "unclassified — investigate" in out
    assert "4 unclassified signature(s)" in out  # the fixture guide cures none of the four
    assert "something nobody has seen before" in out


def test_check_exits_one_only_for_an_unclassified_signature(tree, clean_tree, tmp_path):
    unknown = guide_file(tmp_path)
    assert mf.main(["--root", str(tree), "--guide", str(unknown), "--check"]) == 1

    complete = guide_file(
        tmp_path,
        ("launch-no-window", "OPEN"),
        ("driver-vsock", "OPEN"),
        ("incomplete-run", "OPEN"),
    )
    assert mf.main(["--root", str(clean_tree), "--guide", str(complete), "--check"]) == 0
    # …and the same guide fails again as soon as one run cannot be classified.
    assert mf.main(["--root", str(tree), "--guide", str(complete), "--check"]) == 1


def test_a_guide_row_with_no_status_is_still_unclassified(tree, tmp_path):
    """An empty status cell is an unfinished row, not a classification."""
    guide = guide_file(tmp_path, ("launch-no-window", ""))
    scan = mf.scan(str(tree))
    row = next(r for r in mf.rows(mf.group(scan.failures), mf.parse_guide(str(guide))) if r["key"] == "launch-no-window")
    assert row["classified"] is False


def test_a_class_without_a_guide_row_is_unclassified_too(tree, tmp_path):
    """The row is the classification: a key with no row is still an investigation."""
    guide = guide_file(tmp_path, ("launch-no-window", "OPEN"))
    scan = mf.scan(str(tree))
    table = {row["key"]: row for row in mf.rows(mf.group(scan.failures), mf.parse_guide(str(guide)))}
    assert table["launch-no-window"]["classified"] is True
    assert table["driver-vsock"]["classified"] is False
    assert table["driver-vsock"]["status"] == ""


def test_rows_are_machine_readable_with_the_curated_columns(tree, tmp_path):
    guide = guide_file(tmp_path, ("launch-no-window", "FIXED (abc1234)"))
    scan = mf.scan(str(tree))
    table = mf.rows(mf.group(scan.failures), mf.parse_guide(str(guide)))
    row = next(r for r in table if r["key"] == "launch-no-window")
    assert row["count"] == 2
    assert row["first_seen"] == "2026-11-10_020000_boot-game"
    assert row["last_seen"] == "2026-11-12_030000_launch"
    assert row["latest_run"] == "2026-11-12_030000_launch"
    assert row["runs"] == ["2026-11-10_020000_boot-game", "2026-11-12_030000_launch"]
    assert row["status"] == "FIXED (abc1234)"
    assert row["minutes"] == pytest.approx(15.0)
    assert set(row) >= {"key", "kind", "signature", "count", "minutes", "classified", "cause"}


def test_json_output_carries_the_summary_and_the_rows(tree, tmp_path, capsys):
    guide = guide_file(tmp_path, ("launch-no-window", "OPEN"))
    assert mf.main(["--root", str(tree), "--guide", str(guide), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["runs"]["ok"] == 1
    assert payload["runs"]["not_ok"] == 5
    assert payload["runs"]["ok_minutes"] == pytest.approx(2.0)
    assert payload["unclassified"] == 3
    assert any(row["key"] == "launch-no-window" for row in payload["rows"])


def test_the_summary_separates_the_run_populations(tree, tmp_path, capsys):
    """The board's headline numbers are per `result.json` run; the rest is named, not folded in."""
    assert mf.main(["--root", str(tree), "--guide", str(guide_file(tmp_path))]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert "6 dirs" in lines[0]
    assert "3 result.json (1 ok in 2.0 min, 2 not-ok in 7.5 min)" in lines[0]
    assert "2 stop/handback only" in lines[0]
    assert "1 with no record" in lines[0]
    assert lines[1].startswith("failures: 5 in")


def test_since_takes_a_date_and_a_run_dir(tree):
    for since, expected in (
        ("2026-11-12", 4),  # the 12th at 03:00 onward
        ("2026-11-13_040000_sim-season", 3),
        (str(tree / "2026-11-15_060000_quit"), 1),
        ("2026-11-09", 5),
        ("2026-11-20", 0),
    ):
        scan = mf.scan(str(tree), since)
        assert len(scan.failures) == expected, since


def test_group_order_is_biggest_first(tree):
    groups = mf.group(mf.scan(str(tree)).failures)
    counts = [g.count for g in groups]
    assert counts == sorted(counts, reverse=True)


def test_a_missing_root_is_an_error_not_a_traceback(capsys):
    assert mf.main(["--root", "/nonexistent/mu/pilot_runs"]) == 2
    assert "no run dir" in capsys.readouterr().err


def test_a_reason_that_does_not_read_still_groups_by_its_kind(tmp_path):
    root = tmp_path / "pilot_runs"
    root.mkdir()
    write_run(root, "2026-11-10_010000_quit", {"status": "stopped", "kind": "Unknown"})
    (run,) = mf.scan(str(root)).failures
    assert run.signature == "Unknown · (no reason recorded)"
    assert run.masked == ""


# --- the 2026-11-17 follow-up rows (builder-40): the failures the corpus cannot yet show ------
MODDATA_STALL = (
    "MMC Mod Manager is alive but has made no progress for {seconds}s (it has written nothing "
    "under ModData for {seconds}s and its window still reads '{window}'): it is waiting on its own "
    "prompt — most often the elevated symlink step"
)
RESUME_HANDBACK = "no route from RESUME_GAME_PROMPT to FRANCHISE_LIST"


@pytest.fixture
def followup_tree(tmp_path):
    """One run dir per new signature: the ModData stall twice, the resume prompt, the counters."""
    root = tmp_path / "followup_runs"
    root.mkdir()
    write_run(
        root,
        "2026-11-17_060000_boot-game",
        failure("a", MODDATA_STALL.format(seconds=240, window="Frosty Mod Manager"), minutes=4.0),
        record_name="handback.json",
    )
    write_run(
        root,
        "2026-11-17_060100_boot-game",
        failure("b", MODDATA_STALL.format(seconds=90, window="Frosty Mod Manager (Madden NFL 27™)"),
                minutes=1.5),
        record_name="handback.json",
    )
    write_run(root, "2026-11-17_060200_boot-game", failure("c", RESUME_HANDBACK, minutes=2.0),
              record_name="handback.json")
    write_run(root, "2026-11-17_060300_sim-season",
              failure("d", "still on HUB_GAMEDAY after 4 tries toward FRANCHISE_LIST", minutes=1.0),
              record_name="stop.json")
    write_run(root, "2026-11-17_060400_sim-season",
              failure("e", "still on HUB_GAMEDAY after 12 tries toward FRANCHISE_LIST", minutes=2.0),
              record_name="stop.json")
    write_run(
        root,
        "2026-11-17_060500_advance",
        failure("f", "stall: two identical looks on FRANCHISE_LIST changed nothing; the step engine "
                     "pressed nothing more", kind="Stall", status="handback", minutes=0.5),
        record_name="handback.json",
    )
    write_run(root, "2026-11-17_060600_launch",
              failure("g", "waited 300s for a menu, still on BOOT_SPLASH", minutes=5.0),
              record_name="stop.json")
    return root


def test_a_leftover_moddata_stall_is_one_signature_whatever_its_seconds_and_dialog(tmp_path):
    """Two stalls with different durations and manager dialogs are one signature (M-1838, M-1859)."""
    root = tmp_path / "pilot_runs"
    root.mkdir()
    write_run(root, "2026-11-17_060000_boot-game",
              failure("a", MODDATA_STALL.format(seconds=240, window="Frosty Mod Manager")),
              record_name="handback.json")
    write_run(root, "2026-11-17_060100_boot-game",
              failure("b", MODDATA_STALL.format(seconds=90, window="Frosty Mod Manager (Madden NFL 27™)")),
              record_name="handback.json")
    (group,) = mf.group(mf.scan(str(root)).failures)
    assert group.key == "mmc-moddata-leftover"
    assert group.count == 2
    # The dialog's own title is a slot, like every other window title.
    assert "its window still reads <window>" in group.failures[0].masked
    assert mf.mask(MODDATA_STALL.format(seconds=240, window="a")) == mf.mask(
        MODDATA_STALL.format(seconds=90, window="b")
    )


def test_the_resume_prompt_is_its_own_class_and_a_real_route_gap_stays_no_route(tmp_path):
    """It is a catalogued screen, not a missing hop (M-1859, `2026-11-17_045353_boot-game`)."""
    root = tmp_path / "pilot_runs"
    root.mkdir()
    write_run(root, "2026-11-17_060000_boot-game", failure("a", RESUME_HANDBACK),
              record_name="handback.json")
    write_run(root, "2026-11-17_060100_quit",
              failure("b", "no route from GAME_PLAY_CALL to FRANCHISE_LIST"), record_name="stop.json")
    keys = {f.run_name: f.key for f in mf.scan(str(root)).failures}
    assert keys["2026-11-17_060000_boot-game"] == "resume-game-prompt"
    assert keys["2026-11-17_060100_quit"] == "no-route"
    # …and the `waited` form of the same dialog belongs to the same class.
    write_run(root, "2026-11-17_060200_boot-game",
              failure("c", "waited 180s for a hub, still on RESUME_GAME_PROMPT"),
              record_name="handback.json")
    keys = {f.run_name: f.key for f in mf.scan(str(root)).failures}
    assert keys["2026-11-17_060200_boot-game"] == "resume-game-prompt"


def test_the_no_progress_counters_group_by_count_not_by_the_number(followup_tree):
    """`still on … after N tries` counts, a two-identical-look stall and a `waited` are one class."""
    failures = mf.scan(str(followup_tree)).failures
    by_name = {f.run_name: f for f in failures}
    for name in ("2026-11-17_060300_sim-season", "2026-11-17_060400_sim-season",
                 "2026-11-17_060500_advance", "2026-11-17_060600_launch"):
        assert by_name[name].key == "idle-timeout", name
    # 4 tries and 12 tries are one signature; the stall and the waited are their own rows.
    same = {f.signature for f in failures if f.run_name.endswith(("_sim-season",))}
    assert same == {"Stuck · still on <screen> after <count> tries toward <target>"}
    assert by_name["2026-11-17_060400_sim-season"].masked == (
        "still on HUB_GAMEDAY after <count> tries toward FRANCHISE_LIST"
    )
    assert by_name["2026-11-17_060600_launch"].masked == "waited <seconds> for a menu, still on BOOT_SPLASH"


def test_the_shipped_guide_classifies_every_new_signature(followup_tree):
    """The real guide, not a fixture one: a class the guide lacks would make `--check` exit 1."""
    assert mf.main(["--root", str(followup_tree), "--check"]) == 0
    groups = mf.group(mf.scan(str(followup_tree)).failures)
    assert {g.key for g in groups} == {"mmc-moddata-leftover", "resume-game-prompt", "idle-timeout"}
    assert len(groups) == 5  # two ModData stalls are one; three kinds of counter signature


def test_an_unattributed_signature_still_prints_unclassified(followup_tree, capsys):
    """A new class must not make the tool swallow a failure nobody has explained."""
    write_run(followup_tree, "2026-11-17_060700_verify-mods",
              failure("h", "the mod check read a colour nobody has seen before", minutes=0.2),
              record_name="stop.json")
    assert mf.main(["--root", str(followup_tree), "--check"]) == 1
    out = capsys.readouterr().out
    assert "unclassified — investigate" in out
    assert "a colour nobody has seen before" in out
    # Exactly the one nobody attributed: every other run in the tree has a row.
    assert "1 unclassified signature(s)" in out


def test_the_new_guide_rows_are_complete_and_the_pointer_rows_are_not_signatures():
    rows = mf.parse_guide(str(GUIDE))
    for key in ("mmc-moddata-leftover", "resume-game-prompt", "idle-timeout"):
        assert key in {cls.key for cls in mf.CLASSES}, f"{key} has no class"
    for key in ("autosave-name-truncated", "manage-rosier-hub", "profile-unavailable-title"):
        assert key in rows, f"{key} has no guide row"
        # These three cannot be signatures: no stop or hand-back carries them, so there is
        # nothing for `--check` to flag and no class may claim them.
        assert key not in {cls.key for cls in mf.CLASSES}, f"{key} is a pointer row, not a class"
        assert "builder-39" in rows[key].get("fix", "") or "naming rule" in rows[key].get("status", ""), key


# --- the 2026-11-17 late rows (builder-48): the launch/load and step-engine signatures --------
LOAD_STALL = (
    "the pre-menu frame has not changed for {seconds}s (UNKNOWN [MADDEN_LOAD_ART]): the load is "
    "not progressing, so the launch was given up early instead of spending the rest of "
    "--launch-timeout [MADDEN_LOAD_ART: the MADDEN/EA SPORTS load art with no prompt; it is a "
    "load, not a menu — if it stays on screen the load hung]"
)
COVER = (
    "a foreign window covers the game: EA Splash Screen (EALaunchHelper.exe) covers 100% of "
    "Madden's client area, so this frame is that window's picture, not Madden's; the pilot "
    "pressed nothing more"
)
EA_OFFLINE = (
    "EA Desktop is running with no main window and its own log says criticalOffline "
    "(/mnt/c/Users/jrere/AppData/Local/Electronic Arts/EA Desktop/Logs/EADesktop.log): it cannot "
    "launch a game — restart EA Desktop and sign in, then launch again"
)
NEW_CLASSES = ("load-stall", "covered-window", "refused-ea-critical-offline",
               "forbidden-space-other-screen", "highlight-unreadable",
               "forbidden-not-allowed-confirm", "highlight-wrong-row")
# Batch A1's own live captures (audit M-1953 MED-3): the row that refused a hub label, and the
# player-card walk that stopped on the wrong row. Both were unclassified at `84756965`.
REFUSED_CONFIRM = "'CONTRACTS' isn't an allowed confirm on HUB_ROSTER"
WRONG_ROW = ("highlight on PLAYER_CARD is 'GOALS', not 'EDIT PLAYER'; not confirming")


@pytest.fixture
def late_tree(tmp_path):
    """One run dir per signature this batch attributed, plus the refusal that stays specific."""
    root = tmp_path / "late_runs"
    root.mkdir()
    write_run(root, "tier-t-unblock-launch",
              failure("a", LOAD_STALL.format(seconds=120), job="launch", minutes=2.97),
              record_name="stop.json")
    write_run(root, "tier-t-unblock-launch3",
              failure("b", LOAD_STALL.format(seconds=182), job="launch", minutes=4.01),
              record_name="stop.json")
    write_run(root, "2026-11-17_222958_launch",
              failure("c", COVER, job="launch", minutes=0.85), record_name="stop.json")
    write_run(root, "2026-11-17_222854_launch",
              {"job": "launch", "status": "refused", "why": EA_OFFLINE, "minutes": 0.05})
    write_run(root, "tier-t-unblock-dismiss",
              failure("d", "Space on ACCOUNT_ERROR outside confirm_on", kind="Forbidden"),
              record_name="stop.json")
    write_run(root, "2026-11-10_013418_sim-season",
              failure("e", "Space on TITLE_SCREEN outside confirm_on", kind="Forbidden"),
              record_name="stop.json")
    write_run(root, "2026-11-17_2235_buf27_verdict",
              failure("f", "highlight on FRANCHISE_LIST is unreadable and 'TUNE-BUF28' has no "
                           "on-screen box; not pressing"),
              record_name="stop.json")
    write_run(root, "2026-11-17_playeredit_list",
              failure("g", REFUSED_CONFIRM, kind="Forbidden"), record_name="stop.json")
    write_run(root, "2026-11-17_2235_tier_t_verdict",
              failure("h", WRONG_ROW), record_name="stop.json")
    return root


def test_the_late_signatures_are_classified_and_the_seconds_do_not_split_them(late_tree):
    """A stall at 120 s and 182 s is one signature; the covering window is its own class."""
    failures = {f.run_name: f for f in mf.scan(str(late_tree)).failures}
    assert failures["tier-t-unblock-launch"].key == "load-stall"
    assert failures["tier-t-unblock-launch3"].key == "load-stall"
    assert failures["tier-t-unblock-launch"].signature == failures["tier-t-unblock-launch3"].signature
    assert failures["2026-11-17_222958_launch"].key == "covered-window"
    assert failures["2026-11-17_222854_launch"].key == "refused-ea-critical-offline"
    assert failures["tier-t-unblock-dismiss"].key == "forbidden-space-other-screen"
    assert failures["2026-11-17_2235_buf27_verdict"].key == "highlight-unreadable"
    assert failures["2026-11-17_playeredit_list"].key == "forbidden-not-allowed-confirm"
    assert failures["2026-11-17_2235_tier_t_verdict"].key == "highlight-wrong-row"
    # TITLE_SCREEN keeps its own, older class: the generic row is listed after it.
    assert failures["2026-11-10_013418_sim-season"].key == "forbidden-space-title-screen"


def test_the_late_rows_ship_with_their_classes_and_a_clean_check(late_tree):
    """The real guide, not a fixture: the pair is what makes `--check` exit 0."""
    assert mf.main(["--root", str(late_tree), "--check"]) == 0
    rows = mf.parse_guide(str(GUIDE))
    keys = {cls.key for cls in mf.CLASSES}
    cited = {"load-stall": "561e503e", "covered-window": "561e503e",
             "refused-ea-critical-offline": "1f0fcb33",
             "forbidden-space-other-screen": "561e503e",
             "highlight-unreadable": "tile-not-found",
             "forbidden-not-allowed-confirm": "ROSTER_LIST",
             "highlight-wrong-row": "the guard is right"}
    for key in NEW_CLASSES:
        assert key in keys, f"{key} has no class"
        assert key in rows, f"{key} has no guide row"
        assert cited[key] in rows[key]["fix"], key


# --- the shipped pair: the tool and the real guide cannot drift apart -------------------
REPO = Path(__file__).resolve().parents[1]
GUIDE = REPO / "docs" / "reference" / "MADDEN_FAILURES.md"


def test_every_class_the_tool_can_print_has_a_row_in_the_guide():
    assert GUIDE.is_file(), f"the guide is missing at {GUIDE}"
    rows = mf.parse_guide(str(GUIDE))
    missing = sorted({cls.key for cls in mf.CLASSES} - set(rows))
    assert not missing, f"no guide row for {missing}"


def test_every_guide_row_is_a_complete_index_entry():
    rows = mf.parse_guide(str(GUIDE))
    assert rows, "the guide's index table did not parse"
    for key, row in rows.items():
        for column in ("symptom", "cause", "fix", "evidence", "status"):
            assert row.get(column), f"{key} has no {column}"
        assert any(word in row["status"] for word in ("OPEN", "FIXED", "BY DESIGN", "ENV")), (
            f"{key}'s status is not one of OPEN/FIXED/BY DESIGN/ENV: {row['status']!r}"
        )


def test_the_guides_table_rows_are_not_shifted_by_a_stray_pipe():
    """A `|` inside a cell silently shifts every later column; catch it here."""
    lines = GUIDE.read_text(encoding="utf-8").splitlines()
    header = None
    width = 0
    for line in lines:
        stripped = line.strip()
        if not stripped.startswith("|"):
            header = None
            continue
        cells = stripped.strip("|").split("|")
        if header is None:
            if "Key" in cells and "Symptom" in cells:
                header, width = cells, len(cells)
            continue
        if set("".join(cells)) <= set("-: "):
            continue
        assert len(cells) == width, f"a row has {len(cells)} cells, the header {width}: {line[:90]}"


def test_the_tools_defaults_are_the_repository_paths():
    assert Path(mf.DEFAULT_GUIDE) == Path("docs/reference/MADDEN_FAILURES.md")
    assert Path(mf.DEFAULT_ROOT) == Path("data/pilot_runs")

# ---------------------------------------------------------------- the box a run happened on
# A second PC runs the pilot too (JR, 2026-11-17), so every record may name its box and the table
# shows it per signature: one column, `-` when no record in the group names one. `--check`'s
# verdict is unchanged — the guide decides classification, never the box.
def _machine_failure(reason, machine=None, **kw):
    record = failure("m", reason, **kw)
    if machine is not None:
        record["machine"] = machine
    return record


def test_the_machine_is_read_and_a_signature_groups_both_boxes(tmp_path):
    root = tmp_path / "pilot_runs"
    root.mkdir()
    write_run(root, "2026-11-10_020000_boot-game", _machine_failure(NO_WINDOW.format(seconds=600), "pc1"))
    write_run(root, "2026-11-12_030000_boot-game", _machine_failure(NO_WINDOW.format(seconds=300), "pc2"))
    write_run(root, "2026-11-13_040000_boot-game", _machine_failure(NO_WINDOW.format(seconds=120)))
    scan = mf.scan(str(root))
    (group,) = mf.group(scan.failures)          # the box is not part of the signature
    assert group.key == "launch-no-window"
    assert group.machines == ["pc1", "pc2"]
    assert group.machine_column == "pc1,pc2"
    assert [(f.run_name, f.machine) for f in group.failures] == [
        ("2026-11-10_020000_boot-game", "pc1"),
        ("2026-11-12_030000_boot-game", "pc2"),
        ("2026-11-13_040000_boot-game", ""),   # an older record simply has no field
    ]
    (row,) = mf.rows([group], {})
    assert row["machine"] == "pc1,pc2" and row["machines"] == ["pc1", "pc2"]


def test_a_group_with_no_machine_prints_a_dash(tmp_path):
    root = tmp_path / "pilot_runs"
    root.mkdir()
    write_run(root, "2026-11-10_020000_boot-game", _machine_failure("something nobody has seen before"))
    (group,) = mf.group(mf.scan(str(root)).failures)
    assert group.machines == [] and group.machine_column == "-"
    assert mf.rows([group], {})[0]["machine"] == "-"


def test_the_table_has_one_machine_column(tree, tmp_path, capsys):
    assert mf.main(["--root", str(tree), "--guide", str(guide_file(tmp_path))]) == 0
    lines = capsys.readouterr().out.splitlines()
    header = next(line for line in lines if line.startswith("count"))
    assert "machine" in header and header.index("machine") > header.index("count")
    # The fixture tree's records carry no field: every row's cell is the dash, never blank.
    no_window = next(line for line in lines if "no <window> window after" in line)
    assert " - " in f" {no_window} "


def test_the_machine_never_changes_the_check_verdict(tree, tmp_path):
    """`--check` still exits on an unclassified signature, never on a box."""
    guide = guide_file(
        tmp_path,
        ("launch-no-window", "OPEN"),
        ("driver-vsock", "OPEN"),
        ("incomplete-run", "OPEN"),
    )
    assert mf.main(["--root", str(tree), "--guide", str(guide), "--check"]) == 1


def test_the_dead_session_row_and_its_class_name_the_fsm_rule_not_has_auth():
    """`155ecbb7` (builder-74) deleted `has-auth` as the EA signal after audit-c1 F1 (M-2051/M-2064).

    The guide's `refused-ea-session` row and the tool's one-line title must say what the preflight
    reads — the last `DesktopFSM[...]: state changed: X -> Y` plus a later `"code":100105` — and
    must not present `has-auth:[false]` as evidence again (builder-77, M-2101 item 1). Red on the
    parent `155ecbb7`: both named `has-auth:[false]` as the marker."""
    row = mf.parse_guide(str(GUIDE))["refused-ea-session"]
    assert "has-auth" not in row["symptom"].lower(), row["symptom"]
    assert "awaitingAuthentication" in row["symptom"], row["symptom"]
    assert "100105" in row["symptom"], row["symptom"]
    # The cause keeps one clause saying why the line is not evidence, so nobody re-derives the bug.
    assert "has-auth" in row["cause"].lower(), row["cause"]
    signature = next(cls.signature for cls in mf.CLASSES if cls.key == "refused-ea-session")
    assert "has-auth" not in signature.lower(), signature
    assert "100105" in signature, signature
