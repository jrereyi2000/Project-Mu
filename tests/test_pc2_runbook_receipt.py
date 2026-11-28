"""The PC-2 runbook's quit receipt and its acceptance shell block (audit-codex, `c7fae43d`).

Two MED findings from `data/audit_reports/audit-codex/docs-tooling-wire.md`, one of them corrected
later by audit-c1 (`data/audit_reports/audit-c1/w8-tooling-wire-b68-91fed23e/report.md` N1,
M-2058):

- The runbook required `franchise_verified: true` as a *pass mark* and then swung to expecting
  `false` from a fresh `quit`, on a repro that used a fake pilot. **Measured: a real fresh `quit`
  reports `true`**, because a real `Pilot` reads the persisted `.loaded_franchise.json` record the
  `boot-game` process wrote for the same running Madden (`navigate.py:440-444`, `:950-954`); it is
  `false` only when the record names nothing. `franchise_verified` is evidence either way, and
  identity is the separate boot receipt — `boot-game`'s `screen_checks` `franchise` entry with
  `verified: true` (there is no `franchise_verified` field on a `boot-game` result).
- §7's `export MADDEN_SAVES_DIR=/mnt/c/.../Madden NFL 27/saves` is unquoted, so the fixed spaces
  split the value into several arguments, and the clone source is an inline placeholder rather
  than a named variable.

These tests pin the receipt fields (offline, no PC; a fake pilot for the shape and a real `Pilot`
for the measured value) and the runbook text that describes them, and render §7's own export lines
through bash to prove the saves path survives.
"""

import os
import re
import subprocess

from tools.madden_pilot import jobs, navigate
from tools.madden_pilot.navigate import Pilot
from tools.madden_pilot.screens import load_catalog

RUNBOOK = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "docs", "reference", "PC2_RUNBOOK.md")


def runbook():
    with open(RUNBOOK, encoding="utf-8") as handle:
        return handle.read()


class FreshQuitPilot:
    """A pilot in the state a fresh `quit` process is in: no tile it loaded itself."""

    loaded_franchise = None

    def __init__(self, screen="GAME_PREGAME_READY"):
        self.screen = screen
        self.goto_calls = []

    def look(self):
        return None, self.screen

    def goto(self, goal, **kwargs):
        assert goal == "FRANCHISE_LIST", goal
        self.goto_calls.append(kwargs)


class LoadedQuitPilot(FreshQuitPilot):
    """The same process did load the tile (a `--resume`, or a job that just loaded it)."""

    def __init__(self, loaded="TUNE-P2-ACC", screen="GAME_PREGAME_READY"):
        super().__init__(screen=screen)
        self.loaded_franchise = loaded


def test_a_quit_with_no_tile_record_reports_false_and_no_safety_stop():
    result = jobs._quit_now(FreshQuitPilot(), franchise="TUNE-P2-ACC")
    assert result["quit"] is True
    assert result["screen"] == "FRANCHISE_LIST"
    # the record names nothing, so there is nothing to verify -- and no safety stop
    assert result["franchise_verified"] is False


def test_a_real_fresh_quit_reports_the_tile_the_boot_process_recorded(tmp_path):
    """audit-c1 M-2058 N1's measurement, on a real `Pilot`: `franchise_verified` is **true**.

    Process 1 (`boot-game`) confirmed the tile and persisted it for the running Madden; process 2
    (a fresh `quit` CLI) reads that record, so it knows the tile — the earlier `false` expectation
    came from a repro that used a fake pilot with no record at all.
    """
    record = tmp_path / ".loaded_franchise.json"
    madden = {"pid": 4242, "started": 1700000000.0, "name": "Madden27.exe"}
    navigate.write_loaded_franchise(record, "TUNE-P2-ACC", process_identity=lambda: madden)
    pilot = Pilot(load_catalog(), tmp_path / "run", driver=object(), loaded_state_path=record,
                  process_identity=lambda: madden)
    pilot.look = lambda: (None, "GAME_PREGAME_READY")
    pilot.goto = lambda goal, **kwargs: None
    result = jobs._quit_now(pilot, franchise="TUNE-P2-ACC")
    assert result["quit"] is True and result["screen"] == "FRANCHISE_LIST"
    assert result["franchise_verified"] is True, result


def test_a_fresh_quit_after_madden_restarted_reports_false(tmp_path):
    """The other measured side: the record is pinned to the Madden process that made it, so a
    restart (new pid) leaves the fresh `quit` with no read of its own — `false`, not a stop."""
    record = tmp_path / ".loaded_franchise.json"
    madden = {"pid": 4242, "started": 1700000000.0, "name": "Madden27.exe"}
    navigate.write_loaded_franchise(record, "TUNE-P2-ACC", process_identity=lambda: madden)
    restarted = {"pid": 9999, "started": 1700000500.0, "name": "Madden27.exe"}
    pilot = Pilot(load_catalog(), tmp_path / "run", driver=object(), loaded_state_path=record,
                  process_identity=lambda: restarted)
    pilot.look = lambda: (None, "GAME_PREGAME_READY")
    pilot.goto = lambda goal, **kwargs: None
    result = jobs._quit_now(pilot, franchise="TUNE-P2-ACC")
    assert result["quit"] is True and result["franchise_verified"] is False, result


def test_a_quit_in_a_process_that_loaded_the_tile_verifies_it():
    result = jobs._quit_now(LoadedQuitPilot(), franchise="TUNE-P2-ACC")
    assert result["quit"] is True
    assert result["franchise_verified"] is True


def test_the_quit_row_states_the_measured_value_and_the_real_boot_field():
    """M-2058 N1: the row must not expect `franchise_verified: false` from a fresh `quit`, and identity must come
    from the boot receipt, not from that field.

    The row was rewritten by `3341ccc0` after JR's D2 closed the readiness-card route (M-1801/`D100`), so the literal
    `franchise_verified: true` spelling is gone while its substance — the measured value is `true` — is still there.
    This asserts the substance, which is what M-2058 pinned.
    """
    text = runbook()
    row = next(line for line in text.splitlines() if line.startswith("| `quit` |"))
    assert "reports `franchise_verified: false`" not in row
    assert re.search(r"franchise_verified`.*\*\*`true`\*\*", row), row
    assert "boot receipt" in row and "screen_checks" in row
    # The row records the closure that retired the old card route, and cites it.
    assert "D2" in row and "D100" in row and "M-1801" in row


def test_the_runbook_does_not_claim_a_route_off_the_pregame_card():
    """Row 7's route is JR's call (M-2063/M-2076); the runbook may not describe a retired one."""
    text = runbook()
    assert "takes the catalogued way out of the card" not in text
    assert "no route" in text


def test_step_four_compares_the_boot_stop_with_the_post_quit_stop():
    text = runbook()
    caveat = text.split("One caveat on step 3", 1)[1]
    assert "Same week" in caveat or "same week" in caveat
    assert "boot" in caveat.lower() and "post-quit stop" in caveat.lower()


def saves_export_lines():
    text = runbook()
    return [line for line in text.splitlines()
            if line.startswith("export MADDEN_SAVES_DIR=") or line.startswith("export MMC_CONFIG=")]


def test_the_saves_path_is_quoted_and_renders_whole():
    lines = saves_export_lines()
    assert lines, "the runbook must still export MADDEN_SAVES_DIR"
    saves_line = next(line for line in lines if line.startswith("export MADDEN_SAVES_DIR="))
    assert re.search(r'export MADDEN_SAVES_DIR="[^"]+"$', saves_line), saves_line
    script = "\n".join(line.replace("<pc2 user>", "pc2user") for line in lines)
    rendered = subprocess.run(
        ["bash", "-c", script + '\nprintf "%s\\n" "$MADDEN_SAVES_DIR"'],
        capture_output=True, text=True, check=True,
    )
    assert rendered.stdout.strip() == "/mnt/c/Users/pc2user/Documents/Madden NFL 27/saves"
    assert rendered.stderr == ""


def test_the_clone_source_is_a_named_variable():
    text = runbook()
    assert re.search(r'^SRC_SAVE="CAREER-TUNE-P2-', text, re.MULTILINE)
    assert 'clone-save --from "$SRC_SAVE"' in text
    assert "--from CAREER-TUNE-P2-<src>" not in text


def test_the_layout_checker_is_described_as_host_local():
    section = runbook().split("## 8.", 1)[1]
    assert "host-local" in section
    assert "absent from a fresh checkout" in section or "not in a fresh checkout" in section
