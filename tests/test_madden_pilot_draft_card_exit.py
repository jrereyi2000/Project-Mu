"""The draft-class card's exit is the hold alone (JR, 2026-11-30).

`HUB_WEEKLY_DRAFT_CARD` is the Weekly Hub with the Week 1 draft-class card selected. The card has one
option and starts on it, so `highlight DRAFT` could only fail: the walk presses a nav key, the frame
re-classifies as `HUB_WEEKLY` as the selection settles, and `Pilot.highlight` stops with
`moving the highlight to DRAFT left HUB_WEEKLY_DRAFT_CARD for HUB_WEEKLY`. That stop ended two runs
(2026 week 6, the 2027 offseason) before the exit was cut to the hold.

These pin the catalog, because the route is data: a future edit that puts a highlight back in front of
the hold reintroduces the stop, and nothing else would notice.
"""
import json
from pathlib import Path

import pytest

CATALOG = json.loads((Path(__file__).parent.parent / "tools" / "madden_pilot" / "catalog.json")
                     .read_text(encoding="utf-8"))


def card():
    return CATALOG["screens"]["HUB_WEEKLY_DRAFT_CARD"]


def test_the_card_exits_by_holding_q_and_nothing_else():
    assert card()["exits"] == {"HUB_WEEKLY": [["hold", "q"]]}


def test_the_card_has_the_one_option_it_starts_on():
    """The reason the highlight is unnecessary: there is nothing to move to."""
    entry = card()
    assert entry["options"] == ["DRAFT"]
    assert entry["default"] == "DRAFT"


def test_the_card_is_never_confirmed_with_space():
    """Space is refused on this screen; only the hold delegates the class."""
    assert card()["confirm_ok"] == []
    assert card().get("never_select") is True


@pytest.mark.parametrize("step", [[["highlight", "DRAFT"]], [["walk", "DRAFT"]], [["press", "space"]]])
def test_a_nav_step_in_front_of_the_hold_is_refused_by_this_test(step):
    """Documents the shape that must not come back: a nav step ahead of the hold."""
    assert card()["exits"]["HUB_WEEKLY"] != step
