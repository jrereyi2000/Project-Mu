"""The Madden process probe: WSL PowerShell discovery and the launch's `-dataPath` provenance.

No PC is asked anything: every test injects the probe's runner (`run=`) or fakes the exe lookup,
so the real `tasklist.exe`/`powershell.exe` is never started (see `tests/conftest.py`'s
`no_live_madden_from_tests`). The parsing here is what `tools/madden_pilot/jobs.launch` turns into
`data_path_verified`, so a quoted or bare `-dataPath`, a missing one and an unreadable command line
each get their own case.
"""
import pytest

from pipeline.gpu_queue import process_check


class Run:
    """A stand-in for `subprocess.run`'s CompletedProcess: what a PowerShell call would print."""

    def __init__(self, stdout="", returncode=0):
        self.stdout = stdout
        self.returncode = returncode
        self.calls = []


def probe(stdout="", returncode=0, exe="/fake/powershell.exe"):
    """Run `madden_process_identity` against a scripted answer; returns (identity, argv)."""
    result = Run(stdout, returncode)
    seen = []

    def run(argv, **kwargs):
        seen.append((argv, kwargs))
        result.calls.append(argv)
        return result

    identity = process_check.madden_process_identity(run=run)
    return identity, seen, result


# ------------------------------------------------------------------ locating powershell.exe
def test_find_powershell_exe_prefers_the_one_on_the_path(monkeypatch):
    monkeypatch.setattr(process_check.shutil, "which", lambda name: "/usr/bin/powershell.exe")
    monkeypatch.setattr(process_check.os.path, "exists", lambda path: True)
    assert process_check._find_powershell_exe() == "/usr/bin/powershell.exe"


def test_find_powershell_exe_falls_back_to_the_wsl_windows_path(monkeypatch):
    """A WSL shell has no Windows PATH entry, so the mounted PowerShell is the one to use."""
    monkeypatch.setattr(process_check.shutil, "which", lambda name: None)
    monkeypatch.setattr(process_check.os.path, "exists",
                        lambda path: path == process_check.POWERSHELL_WSL_FALLBACK)
    assert process_check._find_powershell_exe() == process_check.POWERSHELL_WSL_FALLBACK
    assert process_check.POWERSHELL_WSL_FALLBACK == (
        "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe")


def test_find_powershell_exe_returns_none_when_the_machine_has_neither(monkeypatch):
    monkeypatch.setattr(process_check.shutil, "which", lambda name: None)
    monkeypatch.setattr(process_check.os.path, "exists", lambda path: False)
    assert process_check._find_powershell_exe() is None


def test_the_probe_runs_the_located_powershell_and_asks_for_the_command_line(monkeypatch):
    monkeypatch.setattr(process_check, "_find_powershell_exe", lambda: "/fake/ps.exe")
    identity, seen, _ = probe("4242|1700000000|Madden27.exe|Madden27.exe -dataPath "
                              '"ModData\\Mu Tune"')
    assert identity["pid"] == 4242
    argv, kwargs = seen[0]
    assert argv[0] == "/fake/ps.exe"
    assert argv[1] == "-NoProfile" and argv[2] == "-NonInteractive"
    script = argv[-1]
    assert "Get-CimInstance Win32_Process" in script      # the route that has a CommandLine
    assert "CommandLine" in script
    assert "Get-Process" in script                        # the fallback
    assert kwargs["timeout"] == 15.0 and kwargs["check"] is False


def test_a_machine_with_no_powershell_reads_unknown_not_not_running(monkeypatch):
    """The bare name is tried as a last resort and a missing exe raises inside the runner; that is
    None (unknown), never an answer about the game."""
    monkeypatch.setattr(process_check, "_find_powershell_exe", lambda: None)

    def run(argv, **kwargs):
        assert argv[0] == "powershell.exe"
        raise FileNotFoundError(2, "no such file", argv[0])

    assert process_check.madden_process_identity(run=run) is None


def test_a_failed_probe_is_unknown():
    assert probe("", returncode=3)[0] is None


# ------------------------------------------------------------------ the CIM row and -dataPath
@pytest.mark.parametrize("line, expected", [
    ('4242|1700000000|Madden27.exe|"C:\\Games\\Madden27.exe" -dataPath "ModData\\Mu Tune"',
     "ModData\\Mu Tune"),
    (r"4242|1700000000|Madden27.exe|Madden27.exe -dataPath 'ModData\Mu Tune'", "ModData\\Mu Tune"),
    ("4242|1700000000|Madden27.exe|Madden27.exe -dataPath ModData\\MuTune", "ModData\\MuTune"),
    ("4242|1700000000|Madden27.exe|Madden27.exe -DATAPATH=ModData/MuTune", "ModData/MuTune"),
    ("4242|1700000000|Madden27.exe|Madden27.exe -datapath:ModData\\MuTune", "ModData\\MuTune"),
    ("4242|1700000000|Madden27.exe|Madden27.exe -dataPath=\"ModData\\Mu Tune\"",
     "ModData\\Mu Tune"),
])
def test_the_datapath_is_read_quoted_or_bare_and_case_insensitively(line, expected):
    identity, _, _ = probe(line)
    assert identity["data_path"] == expected
    assert identity["command_line"] == line.split("|", 3)[3]
    # The identity a saved receipt compares is unchanged by the extra fields.
    assert (identity["pid"], identity["started"], identity["name"]) == (
        4242, 1_700_000_000.0, "Madden27.exe")


def test_a_command_line_without_a_datapath_is_read_but_names_none():
    identity, _, _ = probe("4242|1700000000|Madden27.exe|"
                           '"C:\\Games\\Madden27.exe"')
    assert identity["command_line"] == '"C:\\Games\\Madden27.exe"'
    assert identity["data_path"] is None


def test_the_datapath_may_name_another_pack_untouched():
    """The probe reports what the launcher wrote; the launch job decides whether it is the pack."""
    identity, _, _ = probe('4242|1700000000|Madden27.exe|Madden27.exe -dataPath "ModData\\Mu Test"')
    assert identity["data_path"] == "ModData\\Mu Test"


# ------------------------------------------- the Get-Process fallback and the old three fields
def test_the_get_process_fallback_leaves_the_command_line_unread():
    """CIM refused, so the answer carries pid/start only: an empty fourth field is None, not ''."""
    identity, _, _ = probe("4242|1700000000|Madden27|")
    assert identity == {"pid": 4242, "started": 1_700_000_000.0, "name": "Madden27",
                        "command_line": None, "data_path": None}


def test_an_old_three_field_answer_still_parses():
    """A receipt saved before this probe existed (and the mod check's own fixture) has no command
    line; the pid/start/name contract is unchanged."""
    identity, _, _ = probe("4242|1700000000|Madden27\n")
    assert (identity["pid"], identity["started"], identity["name"]) == (
        4242, 1_700_000_000.0, "Madden27")
    assert identity["command_line"] is None and identity["data_path"] is None


def test_blank_noise_and_a_zero_pid_are_skipped_before_the_real_row():
    identity, _, _ = probe("\nnot|a|row\n0|1|Madden27|Madden27.exe\n"
                           "4343|1700000100|Madden27.exe|"
                           "Madden27.exe -dataPath \"ModData\\Mu Tune\"\n")
    assert identity["pid"] == 4343 and identity["started"] == 1_700_000_100.0
    assert identity["data_path"] == "ModData\\Mu Tune"


def test_the_extended_answer_is_still_the_same_process_identity():
    older = {"pid": 4242, "started": 1_700_000_000.0, "name": "Madden27"}   # saved before
    newer, _, _ = probe("4242|1700000000|Madden27.exe|Madden27.exe -dataPath \"ModData\\Mu Tune\"")
    assert process_check.same_process_identity(older, newer)
    assert process_check.same_process_identity(
        newer, {"pid": 4242, "started": 1_700_000_001.5})
    assert not process_check.same_process_identity(newer, {"pid": 9999, "started": 1_700_000_000.0})
    assert not process_check.same_process_identity(None, newer)
