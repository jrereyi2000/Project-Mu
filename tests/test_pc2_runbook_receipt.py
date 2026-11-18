"""The PC-2 runbook's quit receipt and its acceptance shell block (audit-codex, `c7fae43d`).

Two MED findings from `data/audit_reports/audit-codex/docs-tooling-wire.md`:

- A fresh `quit` CLI has loaded no tile in its own process, so it reports
  `franchise_verified: false` (the auditor's `repro-pc2.py`: `quit: true`,
  `screen: FRANCHISE_LIST`, `franchise_verified: false`). The runbook required `true` as a pass
  mark, which no fresh acceptance run can satisfy; identity is the separate **boot receipt**.
- §7's `export MADDEN_SAVES_DIR=/mnt/c/.../Madden NFL 27/saves` is unquoted, so the fixed spaces
  split the value into several arguments, and the clone source is an inline placeholder rather
  than a named variable.

These tests pin the receipt fields (offline, a fake pilot, no PC) and the runbook text that
describes them, and render §7's own export lines through bash to prove the saves path survives.
"""

import os
import re
import subprocess

from tools.madden_pilot import jobs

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


def test_a_fresh_quit_reports_quit_true_and_no_tile_verification():
    result = jobs._quit_now(FreshQuitPilot(), franchise="TUNE-P2-ACC")
    assert result["quit"] is True
    assert result["screen"] == "FRANCHISE_LIST"
    # nothing was loaded in this process, so there is nothing to verify -- and no safety stop
    assert result["franchise_verified"] is False


def test_a_quit_in_a_process_that_loaded_the_tile_verifies_it():
    result = jobs._quit_now(LoadedQuitPilot(), franchise="TUNE-P2-ACC")
    assert result["quit"] is True
    assert result["franchise_verified"] is True


def test_the_quit_pass_mark_does_not_require_a_tile_the_fresh_cli_cannot_see():
    text = runbook()
    row = next(line for line in text.splitlines() if line.startswith("| `quit` |"))
    assert "(with `franchise_verified: true`)" not in row
    assert "boot receipt" in row
    assert "franchise_verified: false" in row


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
