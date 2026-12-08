"""Tests for pipeline.snapshot_players (F2 shared live-first pgid resolution)."""
import pathlib
import re

import pytest

from pipeline import snapshot_players as sp

ROOT = pathlib.Path(__file__).resolve().parent.parent


def test_players_by_pgid_live_supersedes_retired_in_both_orders():
    live = {"pgid": 2548, "row": 2050, "first_name": "Julian", "last_name": "Felix", "status": "Draft"}
    ret1 = {"pgid": 2548, "row": 2119, "first_name": "Jordan", "last_name": "Phillips", "status": "Retired"}
    ret2 = {"pgid": 2548, "row": 2200, "first_name": "Old", "last_name": "Retiree", "status": "Retired"}
    deleted = {"pgid": 2548, "row": 10, "first_name": "Del", "last_name": "Row", "status": "Deleted"}
    solo_ret = {"pgid": 9001, "row": 3000, "first_name": "Solo", "last_name": "Retiree", "status": "Retired"}

    for order in (
        [deleted, live, ret1, ret2, solo_ret],
        [ret1, deleted, ret2, live, solo_ret],
        [ret2, solo_ret, live, ret1],
    ):
        by = sp.players_by_pgid({"players": order})
        assert by[2548] is live
        assert by[9001] is solo_ret
        sup = sp.superseded_retired_rows({"players": order})
        assert [(g, r["row"], l["row"]) for g, r, l in sup] == [
            (2548, r["row"], 2050) for r in order if r in (ret1, ret2)
        ]


def test_players_by_pgid_refuses_or_skips_ambiguous():
    live1 = {"pgid": 7, "row": 1, "status": "Signed"}
    live2 = {"pgid": 7, "row": 2, "status": "FreeAgent"}
    ret = {"pgid": 7, "row": 3, "status": "Retired"}
    with pytest.raises(ValueError, match="pgid 7: 2 live players"):
        sp.players_by_pgid([live1, live2, ret])
    conflicts = []
    out = sp.players_by_pgid([live1, live2, ret], on_ambiguous="skip", conflicts=conflicts)
    assert 7 not in out
    assert conflicts == [(7, "live", 2, "pgid 7: 2 live players")]

    r1 = {"pgid": 8, "row": 4, "status": "Retired"}
    r2 = {"pgid": 8, "row": 5, "status": "Retired"}
    with pytest.raises(ValueError, match="pgid 8: 2 retired players"):
        sp.players_by_pgid([r1, r2])
    assert 8 not in sp.players_by_pgid([r1, r2], on_ambiguous="skip")


def test_players_by_pgid_positive_only():
    rows = [{"pgid": 0, "status": "Signed"}, {"pgid": -1, "status": "Signed"}, {"pgid": 42, "status": "Signed"}]
    assert list(sp.players_by_pgid(rows, positive_only=True)) == [42]


def test_no_unfiltered_last_row_wins_pgid_dicts_in_code():
    """Every snapshot pgid map in pipeline/, engines/, tools/ must use players_by_pgid (or explicit status filter)."""
    pattern = re.compile(r'\{\s*(?:int\()?\s*p(?:\.get\(["\']pgid["\']\)|\[["\']pgid["\']\])\s*\)?\s*:\s*p\b')
    offenders = []
    for folder in ("pipeline", "engines", "tools"):
        for path in (ROOT / folder).rglob("*.py"):
            if "save_reader" in path.parts or "__pycache__" in path.parts:
                continue
            for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if pattern.search(line) and 'status' not in line:
                    offenders.append(f"{path.relative_to(ROOT)}:{lineno}: {line.strip()}")
    assert offenders == [], f"Found unfiltered last-row-wins pgid dicts: {offenders}"
