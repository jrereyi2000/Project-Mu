"""Offline tests for the scored observation layer (plan U4 / §2.2 / §4)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools.madden_pilot import observe, screens
from tools.madden_pilot.observe import Candidate, HeaderRead, Observation

FIXTURES = Path(__file__).with_name("fixtures") / "pilot_lv"
CATALOG = screens.load_catalog()


def fixture_frame(name):
    doc = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    png = str(FIXTURES / doc["png"]) if doc.get("png") else None
    return screens.Frame(png, doc["words"], doc["lines"], doc.get("size") or [1920, 1080])


# --------------------------------------------------------------------------- match_report
def test_match_report_scores_fixture_and_keeps_classify():
    frame = fixture_frame("hub_settled_2028_week_16_0031")
    before = screens.classify(frame, CATALOG)
    report = screens.match_report(frame, CATALOG)
    after = screens.classify(frame, CATALOG)
    assert before == after == "HUB_WEEKLY"
    assert report[0].screen == "HUB_WEEKLY"
    assert report[0].score == pytest.approx(1.0)
    assert report[0].source == "primary"
    assert isinstance(report[0], Candidate)
    assert report[0].matched and not report[0].missing
    # Scores are sorted best first and JSON-serialisable.
    assert all(report[i].score >= report[i + 1].score for i in range(len(report) - 1))
    json.dumps([c.as_dict() for c in report])


def test_match_report_does_not_change_any_fixture_classification():
    docs = sorted(FIXTURES.glob("*.json"))
    assert docs
    for path in docs:
        doc = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(doc, dict) or "words" not in doc:
            continue
        frame = screens.Frame(str(FIXTURES / doc["png"]) if doc.get("png") else None,
                              doc.get("words") or [], doc.get("lines"), doc.get("size"))
        baseline = screens.classify(frame, CATALOG)
        screens.match_report(frame, CATALOG)
        assert screens.classify(frame, CATALOG) == baseline, path.name


def test_match_report_also_reading_and_unknown_signature():
    catalog = {
        "screens": {
            "PRIMARY": {"all": ["ALPHA", "BETA"], "none": ["BAD"]},
            "OTHER": {"all": ["GAMMA"], "also": [{"all": ["DELTA", "EPSILON"]}]},
        },
        "unknowns": {
            "BLANK": {"blank": True, "reason": "blank capture"},
            "LOADER": {"all": ["LOADING", "PLEASE WAIT"], "policy": "wait", "reason": "load"},
        },
    }
    frame = screens.Frame(None, [{"text": "DELTA", "box": [0, 0, 10, 10], "line": 0},
                                 {"text": "EPSILON", "box": [12, 0, 10, 10], "line": 1}],
                          ["DELTA", "EPSILON"])
    report = screens.match_report(frame, catalog)
    by_name = {c.screen: c for c in report}
    assert by_name["OTHER"].score == pytest.approx(1.0)
    assert by_name["OTHER"].source == "also"
    assert by_name["PRIMARY"].score == 0.0
    blank = screens.Frame(None, [], [])
    blank_report = screens.match_report(blank, catalog)
    assert blank_report[0].screen == "BLANK"
    assert blank_report[0].source == "unknown_signature"
    loader = screens.Frame(None, [{"text": "LOADING", "box": [0, 0, 10, 10], "line": 0},
                                  {"text": "PLEASE WAIT", "box": [0, 12, 40, 10], "line": 1}],
                           ["LOADING", "PLEASE WAIT"])
    assert any(c.screen == "LOADER" and c.source == "unknown_signature"
               for c in screens.match_report(loader, catalog))


def test_match_report_none_word_zeroes_score():
    catalog = {"screens": {"A": {"all": ["ALPHA"], "none": ["BAD"]}}, "unknowns": {}}
    frame = screens.Frame(None, [{"text": "ALPHA", "box": [0, 0, 10, 10], "line": 0},
                                 {"text": "BAD", "box": [0, 12, 10, 10], "line": 1}],
                          ["ALPHA", "BAD"])
    report = screens.match_report(frame, catalog)
    assert report[0].screen == "A" and report[0].score == 0.0


# --------------------------------------------------------------------------- header_report
def test_header_report_settled_and_dim_fixtures():
    settled = observe.header_report(fixture_frame("hub_settled_2028_week_16_0031"))
    assert settled == HeaderRead(year=2028, week=16, phase="WEEK", proof="proved",
                                 ink=255, dim=False, source="ocr")
    fade = observe.header_report(fixture_frame("hub_fade_2028_week_16_0016"))
    assert fade.dim is True and fade.ink is not None and fade.ink < 150
    assert fade.proof == "unproven"
    assert fade.week is None
    assert fade.phase == "WEEK"


def test_header_report_glued_carried_and_band_sources():
    glued = observe.header_report(fixture_frame("hub_week_glued_2digit_0017"))
    assert glued.source == "glued" and glued.proof == "proved"
    assert (glued.year, glued.week) == (2027, 17)
    carried = observe.header_report(fixture_frame("hub_week_carried_f1b_0011"))
    assert carried.source == "carried" and carried.proof == "proved"
    assert (carried.year, carried.week) == (2027, 11)
    wek = observe.header_report(fixture_frame("hub_week_12_0190"))
    assert wek.source == "band" and wek.proof == "proved"
    assert (wek.year, wek.week) == (2026, 12)


def test_header_report_unproven_disagreement_and_no_header():
    disagree = observe.header_report(fixture_frame("hub_week_band_disagree_0016"))
    assert disagree.proof == "unproven" and disagree.week is None and disagree.phase == "WEEK"
    yearless = observe.header_report(fixture_frame("hub_week_yearless_0043_week3"))
    assert yearless.proof == "unproven"
    phase_only = observe.header_report(fixture_frame("hub_stage_header_0033"))
    assert phase_only.phase == "SUPER BOWL" and phase_only.proof == "proved"
    none = observe.header_report(screens.Frame(None, [{"text": "HELLO", "box": [0, 0, 10, 10],
                                                        "line": 0}], ["HELLO"]))
    assert none == HeaderRead(None, None, None, "none", None, False, "none")
    assert observe.header_report(None).proof == "none"


# --------------------------------------------------------------------------- candidate_for_unknown
def test_candidate_for_unknown_floor_and_allowed_screens():
    catalog = {
        "screens": {
            "FULL": {"all": ["ALPHA"]},
            "HALF": {"all": ["ALPHA", "MISSING"], "none": ["BAD"]},
            "BLOCKED": {"all": ["ALPHA"], "none": ["BAD"]},
        },
        "unknowns": {},
    }
    frame = screens.Frame(None, [{"text": "ALPHA", "box": [0, 0, 10, 10], "line": 0}],
                          ["ALPHA"])
    rows = observe.candidate_for_unknown(frame, catalog, {"FULL", "HALF", "BLOCKED"})
    assert [c.screen for c in rows] == ["FULL", "BLOCKED"]
    # A low min_score cannot drop below the 0.85 floor.
    assert observe.candidate_for_unknown(frame, catalog, {"HALF"}, min_score=0.1) == []
    assert observe.candidate_for_unknown(frame, catalog, None, min_score=0.5)[0].screen == "FULL"
    blocked = screens.Frame(None, [{"text": "ALPHA", "box": [0, 0, 10, 10], "line": 0},
                                   {"text": "BAD", "box": [0, 12, 10, 10], "line": 1}],
                            ["ALPHA", "BAD"])
    assert observe.candidate_for_unknown(blocked, catalog, {"BLOCKED"}) == []


# --------------------------------------------------------------------------- build
class FakeDriver:
    def __init__(self, windows):
        self.windows = windows
        self.calls = []

    def call(self, cmd):
        self.calls.append(list(cmd))
        if cmd and cmd[0] == "windows":
            return {"ok": True, "windows": self.windows}
        return {"ok": False}


class FakePilot:
    def __init__(self, tmp_path, windows):
        self.catalog = CATALOG
        self.step = 12
        self.run_dir = tmp_path / "run"
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.title = "Madden NFL 27"
        self.driver = FakeDriver(windows)
        self.last_digest = "abcdef0123456789"
        self.last_png = None
        self.expected = ("HUB_WEEKLY",)
        self.highlight = "ADVANCE WEEK"

    def highlighted(self, frame=None, screen=None, labels=None):
        return self.highlight

    def covered(self):
        return None


def test_build_observation_reads_state_and_partial_covers(tmp_path):
    frame = fixture_frame("rail_clip_0007")
    box = next(w["box"] for w in frame.words if w.get("box"))
    x, y, w, h = box
    windows = [
        {"title": "MmcHarness.exe", "exe": "MmcHarness.exe", "pid": 300,
         "rect": [max(0, x - 10), max(0, y - 20), w + 80, h + 120], "style": "0x0",
         "exstyle": "0x0", "minimized": False},
        {"title": "Madden NFL 27", "exe": "Madden27.exe", "pid": 100,
         "rect": [0, 0, 1920, 1080], "style": "0x0", "exstyle": "0x0", "minimized": False,
         "foreground": True},
    ]
    pilot = FakePilot(tmp_path, windows)
    screen = screens.classify(frame, CATALOG)
    obs = observe.build(pilot, frame, screen)
    assert isinstance(obs, Observation)
    assert obs.step == 12 and obs.screen == screen
    assert obs.frame_id.endswith("abcdef01")
    assert ":12:" in obs.frame_id
    assert obs.expected == ("HUB_WEEKLY",)
    assert obs.highlight is None
    assert obs.header is not None
    assert obs.partial_covers and obs.partial_covers[0]["title"] == "MmcHarness.exe"
    assert "ocr" in obs.partial_covers[0]["hits"]
    assert obs.candidates and obs.candidates[0].score == 1.0
    data = obs.as_dict()
    assert json.loads(json.dumps(data)) == data


def test_build_observation_unknown_signature_and_cover(tmp_path):
    frame = screens.Frame(None, [], [])
    windows = [
        {"title": "Terminal", "exe": "WindowsTerminal.exe", "pid": 200,
         "rect": [0, 0, 1920, 1080], "style": "0x0", "exstyle": "0x0", "minimized": False},
        {"title": "Madden NFL 27", "exe": "Madden27.exe", "pid": 100,
         "rect": [0, 0, 1920, 1080], "style": "0x0", "exstyle": "0x0", "minimized": False},
    ]
    pilot = FakePilot(tmp_path, windows)
    pilot.covered = lambda: {"title": "Terminal", "exe": "WindowsTerminal.exe", "pid": 200,
                             "fraction": 1.0, "rect": [0, 0, 1920, 1080],
                             "game_rect": [0, 0, 1920, 1080]}
    obs = observe.build(pilot, frame, screens.UNKNOWN)
    assert obs.screen == "UNKNOWN"
    assert obs.known_unknown == "BLANK_FRAME"
    assert obs.cover and obs.cover["title"] == "Terminal"
    assert obs.partial_covers and obs.partial_covers[0]["full"] is True
    assert obs.highlight is None
