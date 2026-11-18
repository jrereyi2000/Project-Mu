"""The box identity (`MU_PILOT_MACHINE`, `win.machine_name`): every artefact names its box.

A second PC is coming (JR, 2026-11-17), and two boxes driving the pilot must never be confused:
`result.json`, `stop.json` and `handback.json` all carry a top-level `machine`, the preflight
reports it, `tools/madden_failures` groups by it, and a board claim can name the box. The
identity is resolved once, never asked for per run, and a box that names nothing still has a
stable name of its own (the host's), so an unconfigured second box is distinguishable anyway.

These are unit tests only: no PC, no driver call, no real host read unless the test supplies one.
"""

import json
import re

import pytest

import pipeline.notify
from tools.madden_pilot import jobs, step_advance, win
from tools.madden_pilot.navigate import Pilot, Stuck
from tools.madden_pilot.screens import load_catalog

CAT = load_catalog()
NAME_SHAPE = re.compile(r"^[a-z0-9][a-z0-9-]*$")


class NoDriver:
    """A pilot that must never ask the machine for anything."""

    def call(self, cmd):  # pragma: no cover - a call is the failure
        raise AssertionError(f"the fake driver was asked for {cmd!r}")


@pytest.fixture(autouse=True)
def notices(monkeypatch):
    """A stop sends an ntfy line; capture it instead of the real pipeline."""
    sent = []
    monkeypatch.setattr(pipeline.notify, "notify", lambda msg, **kw: sent.append((msg, kw)) or True)
    return sent


def make_pilot(tmp_path, **kw):
    return Pilot(CAT, tmp_path, driver=NoDriver(), **kw)


# ---------------------------------------------------------------- the name itself
def test_the_default_is_the_host_mapped_to_a_short_stable_name():
    assert win.machine_name({}, host="Jean-Rafael") == "pc1"
    assert win.machine_name({}, host="jean-rafael") == "pc1"       # case never makes two boxes
    # The same host answers the same name every time: it is derived, not generated.
    assert win.machine_name({}, host="Jean-Rafael") == win.machine_name({}, host="Jean-Rafael")
    assert NAME_SHAPE.match(win.machine_name({}, host="Jean-Rafael"))


def test_an_unconfigured_second_box_names_itself_from_its_own_host():
    assert win.machine_name({}, host="DESKTOP-PC2") == "desktop-pc2"
    assert win.machine_name({}, host="DESKTOP-PC2") != win.machine_name({}, host="Jean-Rafael")
    # Punctuation collapses, and a long FQDN is cut to a short name, not carried whole.
    assert win.machine_name({}, host="jr pc.2.local") == "jr-pc-2-local"
    long = win.machine_name({}, host="a" * 90)
    assert len(long) == win.MACHINE_NAME_MAX and NAME_SHAPE.match(long)
    # A host that cannot name itself is `unknown`, never an empty string.
    assert win.machine_name({}, host="") == "unknown"
    assert win.machine_name({}, host="   ") == "unknown"


def test_the_override_wins_and_is_normalised():
    assert win.machine_name({"MU_PILOT_MACHINE": "pc2"}, host="Jean-Rafael") == "pc2"
    assert win.machine_name({"MU_PILOT_MACHINE": "  PC2  "}, host="Jean-Rafael") == "pc2"
    assert win.machine_name({"MU_PILOT_MACHINE": "Box Two!"}, host="Jean-Rafael") == "box-two"
    # A blank or punctuation-only override proves nothing: the host still decides.
    assert win.machine_name({"MU_PILOT_MACHINE": "   "}, host="DESKTOP-PC2") == "desktop-pc2"
    assert win.machine_name({"MU_PILOT_MACHINE": "--"}, host="DESKTOP-PC2") == "desktop-pc2"


def test_the_env_constant_is_the_documented_one():
    assert win.MACHINE_ENV == "MU_PILOT_MACHINE"


def test_a_pilot_resolves_its_box_once(tmp_path, monkeypatch):
    monkeypatch.setenv("MU_PILOT_MACHINE", "pc2")
    pilot = make_pilot(tmp_path)
    assert pilot.machine == "pc2"
    # Resolved once: a later environment change does not rename a run that is already going.
    monkeypatch.setenv("MU_PILOT_MACHINE", "pc3")
    assert pilot.machine == "pc2"
    # A pilot handed no machine still reports this process's own box (`pilot_machine`), never None.
    pilot.machine = None
    assert jobs.pilot_machine(pilot) == "pc3"


# ---------------------------------------------------------------- the artefacts
def test_result_json_names_the_box(tmp_path, monkeypatch):
    monkeypatch.setenv("MU_PILOT_MACHINE", "pc2")

    @jobs.job("probe")
    def probe(pilot, progress=None):
        return {"status": "ok"}

    pilot = make_pilot(tmp_path)
    result = probe(pilot)
    assert result["machine"] == "pc2"
    assert json.loads((tmp_path / "result.json").read_text())["machine"] == "pc2"


def test_stop_json_names_the_box(tmp_path, monkeypatch):
    monkeypatch.setenv("MU_PILOT_MACHINE", "pc2")
    pilot = make_pilot(tmp_path)
    with pytest.raises(Stuck):
        pilot.stop("a test stop", Stuck)
    stop = json.loads((tmp_path / "stop.json").read_text())
    assert stop["machine"] == "pc2" and stop["reason"] == "a test stop"


def test_boot_handback_json_names_the_box(tmp_path, monkeypatch):
    monkeypatch.setenv("MU_PILOT_MACHINE", "pc2")
    pilot = make_pilot(tmp_path)
    error = Stuck("an unrecognised screen for 21 looks", {"screen": "UNKNOWN", "last_known": "HUB_WEEKLY"})
    payload = jobs._boot_handback(pilot, error, job="boot-game", mode="boot-game")
    assert payload["machine"] == "pc2"
    handback = json.loads((tmp_path / "handback.json").read_text())
    assert handback["machine"] == "pc2" and handback["kind"] == "Stuck"
    assert not (tmp_path / "stop.json").exists()


def test_a_stepped_handback_and_result_name_the_box(tmp_path, monkeypatch):
    """The default for `sim-season`/`advance`/`watch-game` is one step and a handback: that file
    is written by the step engine, so it carries the box too (the handback path the job wrapper
    never sees)."""

    class State(dict):
        run_dir = tmp_path
        step_count = 0

        def set(self, **fields):
            self.update(fields)

        def save(self):
            pass

    monkeypatch.setenv("MU_PILOT_MACHINE", "pc2")
    payload = step_advance._handback_payload(State(mode="advance", save="CAREER-TUNE-X"),
                                             {"screen": None}, reason="a test step")
    assert payload["machine"] == "pc2"
    stop = step_advance._write_stop(State(mode="advance", save="CAREER-TUNE-X"),
                                    reason="a safety block", kind="Forbidden")
    assert stop["machine"] == "pc2"
    assert json.loads((tmp_path / "stop.json").read_text())["machine"] == "pc2"
    result = step_advance._write_result(State(mode="advance", save="CAREER-TUNE-X"),
                                        {"screen": "HUB_WEEKLY"}, reason="finished")
    assert result["machine"] == "pc2"
    assert json.loads((tmp_path / "result.json").read_text())["machine"] == "pc2"


def test_the_preflight_reports_the_box(tmp_path, monkeypatch):
    monkeypatch.setenv("MU_PILOT_MACHINE", "pc2")
    pilot = make_pilot(tmp_path)
    for summary in (jobs.machine_preflight(pilot, enabled=False),
                    jobs.machine_preflight(pilot, enabled=True)):
        assert summary["machine"] == "pc2"
    # The ntfy summary names the box as well, so an alert is never ambiguous either.
    assert "machine pc2" in jobs._summary("probe", {"status": "ok", "machine": "pc2"})
