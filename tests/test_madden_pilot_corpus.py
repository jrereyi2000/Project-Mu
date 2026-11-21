"""U5 (PILOT_SPEED_AND_UNKNOWNS_PLAN §2.7): the offline corpus miner.

Every test builds a synthetic `pilot_runs` tree in `tmp_path`: no PC, no key, no database and no
real saved frames. The plan's four checks are here — greedy Jaccard grouping with the
signature-covered groups listed last, hop durations from mtimes **and** from the step JSON `t`,
the per-run look-gap medians and the UNKNOWN share, and that `tools.madden_pilot.corpus` never
imports `tools.madden_pilot.win` (so it can never reach the live game).

The `t`/`timing_ms`/`transport` fields belong to plan wave 2 (U4). A pre-U4 corpus has none of
them, so every test that does not write them also proves the miner still answers from mtimes
alone.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tools.madden_pilot import corpus

ROOT = Path(__file__).resolve().parents[1]
approx = pytest.approx


def write_step(run_dir, name, screen, mtime, lines=None, words=None, **extra):
    """One saved look: `steps/<name>` JSON plus its sibling PNG, with a pinned mtime."""
    steps = Path(run_dir) / "steps"
    steps.mkdir(parents=True, exist_ok=True)
    path = steps / name
    data = {
        "step": int(name.split("_")[0]),
        "screen": screen,
        "png": str(path.with_suffix(".png")),
        "lines": lines or [],
        "words": words or [],
    }
    data.update(extra)
    path.write_text(json.dumps(data), encoding="utf-8")
    path.with_suffix(".png").write_bytes(b"\x89PNG\r\n\x1a\n")
    os.utime(path, (mtime, mtime))
    return path


# ------------------------------------------------------------------ tokens and Jaccard grouping
def test_token_set_normalises_and_drops_short_and_numeric_tokens():
    """`screens.norm` first, then 3+ characters, and a digits-only token is never evidence."""
    assert corpus.token_set(["BIG 12 MEN, 27", "a fs", "WEEK-4"]) == {"BIG", "MEN", "WEEK-4"}
    assert corpus.token_set(["PREPARING, GAME."]) == {"PREPARING", "GAME"}
    assert corpus.token_set([]) == set()
    assert corpus.token_set(None) == set()


def test_jaccard_counts_two_blank_frames_as_identical():
    """Blank captures are one group (there is nothing to tell them apart), not one group each."""
    assert corpus.jaccard(set(), set()) == 1.0
    assert corpus.jaccard({"A", "B"}, {"A", "B"}) == 1.0
    assert corpus.jaccard({"A", "B"}, {"A", "B", "C", "D"}) == 0.5
    assert corpus.jaccard({"A"}, {"Z"}) == 0.0


def test_unknowns_group_by_jaccard_and_put_signature_covered_groups_last(tmp_path):
    """Two frames sharing 4 of 6 tokens are one candidate; a blank group is named, so it is last."""
    root = tmp_path / "runs"
    for index in range(3):
        write_step(root / f"2026-11-01_00000{index}_blank", "0001_UNKNOWN.json", "UNKNOWN", 1000.0)
    write_step(
        root / "2026-11-02_000000_alpha", "0001_UNKNOWN.json", "UNKNOWN", 1000.0,
        lines=["ALPHA BRAVO CHARLIE DELTA ECHO"],
    )
    write_step(
        root / "2026-11-02_000000_alpha", "0002_UNKNOWN.json", "UNKNOWN", 1002.0,
        lines=["ALPHA BRAVO CHARLIE DELTA FOXTROT"],
    )
    write_step(
        root / "2026-11-03_000000_zulu", "0001_UNKNOWN.json", "UNKNOWN", 1000.0,
        lines=["ZULU YANKEE XRAY WHISKEY VICTOR"],
    )

    payload = corpus.mine_unknowns(str(root))
    groups = payload["groups"]

    assert payload["unknown_frames"] == 6
    assert payload["runs_with_unknowns"] == 5
    # 4/6 tokens is above 0.6, so the two alpha frames are one group of 2; zulu is its own of 1;
    # the three blank frames are covered by BLANK_FRAME and sorted after both.
    assert [group["count"] for group in groups] == [2, 1, 3]
    assert [group["covered"] for group in groups] == [False, False, True]
    assert groups[0]["run_count"] == 1
    assert groups[1]["tokens"][0]["token"] == "VICTOR"
    assert groups[2]["signature"] == "BLANK_FRAME"
    assert groups[2]["signature_frames"] == 3
    assert groups[2]["run_count"] == 3
    # Two example PNGs per group, and every group carries a nearest-screen entry (diagnosis only).
    assert len(groups[0]["examples"]) == 2
    assert all(str(example).endswith(".png") for example in groups[0]["examples"])
    assert groups[0]["nearest"]["screen"]
    assert [group["rank"] for group in groups] == [1, 2, 3]
    # An uncovered group has no signature, so the markdown says so and names the group last.
    assert groups[0]["signature"] is None


# ------------------------------------------------------------------------------ edges
def test_edges_report_hop_durations_from_mtimes_and_t(tmp_path):
    """A hop is two different screens in a row; its time comes from mtimes, and from `t` when present."""
    root = tmp_path / "runs"
    run_one = root / "2026-11-01_000000_run"
    write_step(run_one, "0001_HUB_A.json", "HUB_A", 1000.0, t=100.0)
    write_step(run_one, "0002_HUB_B.json", "HUB_B", 1002.0, t=101.5)
    write_step(run_one, "0003_HUB_A.json", "HUB_A", 1005.0, t=104.0)
    write_step(run_one, "0004_HUB_A.json", "HUB_A", 1006.0, t=105.0)  # same screen: no hop
    run_two = root / "2026-11-02_000000_run"
    write_step(run_two, "0001_HUB_A.json", "HUB_A", 2000.0, t=200.0)
    write_step(run_two, "0002_HUB_B.json", "HUB_B", 2004.0, t=202.0)
    run_three = root / "2026-11-03_000000_run"
    write_step(run_three, "0001_HUB_C.json", "HUB_C", 3000.0)  # a pre-`t` run
    write_step(run_three, "0002_HUB_A.json", "HUB_A", 3003.0)

    payload = corpus.mine_edges(str(root))
    rows = {(row["from"], row["to"]): row for row in payload["edges"]}

    assert ("HUB_A", "HUB_A") not in rows
    assert set(rows) == {("HUB_A", "HUB_B"), ("HUB_B", "HUB_A"), ("HUB_C", "HUB_A")}

    a_to_b = rows[("HUB_A", "HUB_B")]
    assert a_to_b["n"] == 2
    assert a_to_b["p50"] == approx(3.0)   # mtime gaps 2.0 and 4.0
    assert a_to_b["p90"] == approx(3.8)
    assert a_to_b["t"]["n"] == 2
    assert a_to_b["t"]["p50"] == approx(1.75)  # `t` gaps 1.5 and 2.0
    assert a_to_b["t"]["p90"] == approx(1.95)

    b_to_a = rows[("HUB_B", "HUB_A")]
    assert b_to_a["n"] == 1
    assert b_to_a["p50"] == approx(3.0)
    assert b_to_a["t"]["p50"] == approx(2.5)

    # A run written before wave 2 has no `t`, and the edge is still reported from its mtimes.
    pre_t = rows[("HUB_C", "HUB_A")]
    assert pre_t["n"] == 1
    assert pre_t["p50"] == approx(3.0)
    assert pre_t["t"] == {"n": 0, "p50": None, "p90": None, "p99": None}

    assert payload["transitions"] == 4
    assert payload["overall"]["mtime"]["n"] == 4
    assert payload["overall"]["t"]["n"] == 3
    assert payload["gaps_skipped"] == 0


def test_edges_count_a_sitting_apart_but_not_as_a_hop(tmp_path):
    """A gap of `MAX_GAP_S` or more is the run sitting idle, so it is counted apart, not reported."""
    root = tmp_path / "runs"
    run = root / "2026-11-01_000000_run"
    write_step(run, "0001_HUB_A.json", "HUB_A", 1000.0)
    write_step(run, "0002_HUB_B.json", "HUB_B", 1000.0 + corpus.MAX_GAP_S)

    payload = corpus.mine_edges(str(root))
    assert payload["edges"] == []
    assert payload["gaps_skipped"] == 1


# ------------------------------------------------------------------------------ timing
def test_timing_reports_run_medians_and_the_unknown_share(tmp_path):
    """The S2 table: each run's median and p90 look gap, and what share of its looks were UNKNOWN."""
    root = tmp_path / "runs"
    run = root / "2026-11-01_000000_run"
    for index, (screen, mtime) in enumerate(
        [
            ("HUB_A", 1000.0),
            ("UNKNOWN", 1001.0),
            ("HUB_A", 1003.0),
            ("UNKNOWN", 1004.0),
            ("HUB_A", 1007.0),
        ],
        start=1,
    ):
        write_step(run, f"{index:04d}_{screen}.json", screen, mtime)

    payload = corpus.mine_timing(str(root))
    row = payload["runs"][0]

    assert row["looks"] == 5
    assert row["gaps"] == 4
    assert row["median_gap_s"] == approx(1.5)  # gaps 1, 2, 1, 3
    assert row["p90_gap_s"] == approx(2.7)
    assert row["unknown_looks"] == 2
    assert row["unknown_share"] == approx(0.4)

    overall = payload["overall"]
    assert overall["looks"] == 5
    assert overall["unknown_looks"] == 2
    assert overall["unknown_share"] == approx(0.4)
    # The S2 headline is the median of every look gap; the per-run distribution rides beside it.
    assert overall["median_gap_s"] == approx(1.5)
    assert overall["p90_gap_s"] == approx(2.7)
    assert overall["run_medians"]["median"] == approx(1.5)


def test_timing_reports_timing_ms_breakdowns_when_present(tmp_path):
    """A wave-2 run's `timing_ms` is summarised per key; a pre-U4 run reports it as absent."""
    root = tmp_path / "runs"
    run = root / "2026-11-01_000000_run"
    write_step(
        run, "0001_HUB_A.json", "HUB_A", 1000.0,
        timing_ms={"capture": 100, "ocr": 400, "save": 10},
    )
    write_step(
        run, "0002_HUB_A.json", "HUB_A", 1001.0,
        timing_ms={"capture": 300, "ocr": 600, "save": 30},
    )

    payload = corpus.mine_timing(str(root))
    assert payload["fields"]["steps_with_timing_ms"] == 2
    assert payload["timing_ms"]["capture"] == {
        "n": 2, "p50": 200.0, "p90": 280.0, "mean": 200.0
    }
    assert payload["timing_ms"]["ocr"]["p50"] == approx(500.0)

    empty = corpus.mine_timing(str(tmp_path / "nothing_here"))
    assert empty["timing_ms"] == {}
    assert empty["fields"]["steps_with_timing_ms"] == 0


# ------------------------------------------------------------------------------ CLI and guard
def test_each_subcommand_writes_its_json_and_markdown(tmp_path):
    """`unknowns`/`edges`/`timing` each write `<out>/<command>.json` and `.md`."""
    root = tmp_path / "runs"
    run = root / "2026-11-01_000000_run"
    write_step(run, "0001_UNKNOWN.json", "UNKNOWN", 1000.0, lines=["LOAD MADDEN SCREEN"])
    write_step(run, "0002_HUB_A.json", "HUB_A", 1002.0)

    out = tmp_path / "out"
    for command in ("unknowns", "edges", "timing"):
        assert corpus.main([command, "--runs", str(root), "--out", str(out)]) == 0
        payload = json.loads((out / f"{command}.json").read_text(encoding="utf-8"))
        report = (out / f"{command}.md").read_text(encoding="utf-8")
        assert payload["runs_root"] == str(root)
        assert report.startswith("# ") and len(report.splitlines()) > 3

    assert json.loads((out / "timing.json").read_text())["overall"]["looks"] == 2
    assert corpus.main(["timing", "--runs", str(tmp_path / "missing"), "--out", str(out)]) == 2


def test_dry_run_sessions_are_skipped_unless_asked_for(tmp_path):
    """A dry run's steps are one burst: they are not look gaps or real UNKNOWN frames."""
    root = tmp_path / "runs"
    live = root / "2026-11-01_000000_sim-season"
    write_step(live, "0001_UNKNOWN.json", "UNKNOWN", 1000.0, lines=["LIVE SCREEN"])
    write_step(live, "0002_HUB_A.json", "HUB_A", 1002.0)
    dry = root / "2026-11-02_000000_sim-season_dry-run"
    write_step(dry, "0001_UNKNOWN.json", "UNKNOWN", 1000.0, lines=["SYNTHETIC DRY SCREEN"])
    write_step(dry, "0002_HUB_A.json", "HUB_A", 1000.0001)

    payload = corpus.mine_unknowns(str(root))
    assert payload["dry_runs"] == 1
    assert payload["runs"] == 1
    assert payload["unknown_frames"] == 1

    timing = corpus.mine_timing(str(root))
    assert timing["dry_runs"] == 1
    assert timing["overall"]["runs"] == 1
    assert timing["overall"]["looks"] == 2

    included = corpus.mine_timing(str(root), include_dry=True)
    assert included["dry_runs"] == 0
    assert included["overall"]["runs"] == 2
    assert included["overall"]["median_gap_s"] is not None


def test_since_keeps_only_the_runs_at_or_after_it(tmp_path):
    """`--since` compares run dir names, so a day's runs can be seen on their own."""
    root = tmp_path / "runs"
    write_step(root / "2026-11-01_000000_old", "0001_UNKNOWN.json", "UNKNOWN", 1000.0,
               lines=["OLD SCREEN"])
    write_step(root / "2026-11-05_000000_new", "0001_UNKNOWN.json", "UNKNOWN", 1000.0,
               lines=["NEW SCREEN"])

    payload = corpus.mine_unknowns(str(root), since="2026-11-05")
    assert payload["runs"] == 1
    assert payload["unknown_frames"] == 1
    assert payload["groups"][0]["runs"] == ["2026-11-05_000000_new"]


def test_the_tool_never_imports_the_windows_driver(tmp_path):
    """A subprocess imports the miner, runs it, and `tools.madden_pilot.win` is not in `sys.modules`.

    `tests/conftest.py` imports `win` to install the no-PC guard, so the check has to be its own
    process: inside pytest every module already holds it, and the claim is about the tool.
    """
    root = tmp_path / "runs"
    write_step(root / "2026-11-01_000000_run", "0001_UNKNOWN.json", "UNKNOWN", 1000.0,
               lines=["ALPHA BRAVO CHARLIE"])
    script = (
        "import sys\n"
        "from tools.madden_pilot import corpus\n"
        f"code = corpus.main(['unknowns', '--runs', {str(root)!r}, '--out', "
        f"{str(tmp_path / 'out')!r}])\n"
        "assert code == 0, code\n"
        "assert 'tools.madden_pilot.win' not in sys.modules, 'the corpus miner imported the driver'\n"
        "assert not any(m.startswith('tools.madden_pilot.win') for m in sys.modules)\n"
        "print('ok')\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().endswith("ok")
    assert (tmp_path / "out" / "unknowns.json").exists()
