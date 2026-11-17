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
