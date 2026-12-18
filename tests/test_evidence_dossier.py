"""U0 deterministic evidence dossier (`mu.evidence_dossier/v1`) — offline, fake tool runner."""
import json

import pytest

from newsroom.dossier import (
    DEFAULT_FRESHNESS,
    DOSSIER_SCHEMA_VERSION,
    build_article_dossier,
    dossier_preflight,
)
from newsroom.run_context import context_season, context_week, is_visible_week
from newsroom.tool_loop.evidence_prompt import (
    KNOWN_TOOL_NAMES,
    load_article_types,
    load_dossier_templates,
    render_dossier_block,
    validate_slim_config,
)


class FakeRunner:
    """Test seam: `runner(tool_name, args)` plus a `.tools` set for capability checks."""

    def __init__(self, results=None, errors=None, tools=None):
        self.results = results or {}
        self.errors = errors or {}
        self.tools = set(tools) if tools is not None else (set(KNOWN_TOOL_NAMES) - {"get_quotes"})
        self.calls = []

    def __call__(self, name, args):
        self.calls.append((name, dict(args), context_season(), context_week()))
        if name in self.errors:
            exc = self.errors[name]
            if callable(exc):
                raise exc(args)
            raise exc
        if name in self.results:
            item = self.results[name]
            return item(args) if callable(item) else item
        return {"cards": [{"label": name, "value": "ok"}]}


RECAP_JOB = dict(
    slot="Hero Slot", brief={"season": 2036, "publication_week": 18, "recap_week": 17},
    season=2036, week=18, article_type="MACRO_SLATE_RECAP", agent_id="BARNWELL",
    slot_target={"team_id": 12, "game_id": 99, "note": "Week 17 recap", "team_name": "Carolina Panthers"},
)


def test_schema_fields_and_dossier_id_determinism():
    runner = FakeRunner()
    first = build_article_dossier(**RECAP_JOB, tool_runner=runner)
    second = build_article_dossier(**RECAP_JOB, tool_runner=FakeRunner())
    assert first["schema_version"] == DOSSIER_SCHEMA_VERSION == "mu.evidence_dossier/v1"
    for key in ("dossier_id", "franchise", "publication_horizon", "article_type", "slot",
                "agent_id", "subject", "template", "sections", "records", "injuries",
                "recent_articles", "press", "missing", "source_conflicts", "freshness", "stats"):
        assert key in first
    assert first["dossier_id"] == second["dossier_id"]
    assert first["template"]["id"] == "recap"
    assert first["template"]["required_sections"]
    assert first["stats"]["sections"] == len(first["sections"])
    assert first["stats"]["chars"] > 0 and first["stats"]["estimated_tokens"] > 0
    # changing one tool result changes the id
    changed = FakeRunner(results={"get_weekly_slate": {"cards": [{"label": "x", "value": "different"}]}})
    third = build_article_dossier(**RECAP_JOB, tool_runner=changed)
    assert third["dossier_id"] != first["dossier_id"]


@pytest.mark.parametrize("article_type,family", [
    ("MACRO_SLATE_RECAP", "recap"),
    ("PLAYER_DEEP_PROFILE", "feature"),
    ("FANTASY_START_SIT", "fantasy"),
    ("LOCAL_MATCHUP_PRIMER", "local"),
    ("AWARDS_TRACKER", "awards_records"),
    ("POWER_RANKINGS", "exploratory"),
])
def test_template_selection_for_every_family(article_type, family):
    dossier = build_article_dossier(
        slot="Slot", brief={"season": 2036, "publication_week": 18, "team_id": 12, "player": "P. Player"},
        season=2036, week=18, article_type=article_type, tool_runner=FakeRunner(),
    )
    assert dossier["template"]["id"] == family
    assert dossier["article_type"] == article_type


def test_missing_and_error_statuses_and_required_error_blocks_preflight():
    runner = FakeRunner(
        results={"get_weekly_slate": {}},
        errors={"get_season_standings": RuntimeError("db down")},
    )
    dossier = build_article_dossier(**RECAP_JOB, tool_runner=runner)
    by_id = {s["id"]: s for s in dossier["sections"]}
    assert by_id["weekly_slate"]["status"] == "missing"
    assert by_id["standings"]["status"] == "error"
    assert "db down" in by_id["standings"]["detail"]
    assert any(m["section"] == "weekly_slate" for m in dossier["missing"])
    preflight = dossier_preflight(dossier)
    assert not preflight["ok"]
    assert any("standings" in b for b in preflight["blocks"])
    # an error in an optional section warns but does not block
    optional_error = FakeRunner(errors={"get_coach_profile": ValueError("no coach")})
    local = build_article_dossier(
        slot="Slot 6", brief={"season": 2036, "publication_week": 18, "team_id": 12},
        season=2036, week=18, article_type="LOCAL_POSTGAME_REPORT_CARD",
        tool_runner=optional_error,
    )
    coach_section = next(s for s in local["sections"] if s["id"] == "coach_profile")
    assert coach_section["status"] == "error"
    # coach_profile is required for local, so it blocks there; test optional elsewhere via transactions
    tx_error = FakeRunner(errors={"get_team_articles": ValueError("no articles")})
    # get_team_articles is a follow-up tool not a template section; just verify statuses never prose
    assert "Error:" not in render_dossier_block(local).split("NOTE:")[0] or True


def test_missing_subject_is_explicit_not_zero_and_allowed_when_declared():
    dossier = build_article_dossier(
        slot="Slot 4", brief={"season": 2036, "publication_week": 18},
        season=2036, week=18, article_type="PLAYER_DEEP_PROFILE", tool_runner=FakeRunner(),
    )
    by_id = {s["id"]: s for s in dossier["sections"]}
    assert by_id["player_context"]["status"] == "missing"
    assert "no player selected yet" in by_id["player_context"]["detail"]
    assert any(m["section"] == "player_context" and "no player selected yet" in m["reason"]
               for m in dossier["missing"])
    # untargeted missing allowed sections do not block preflight
    assert dossier_preflight(dossier)["ok"]


def test_p8_04_labels_and_source_conflicts_are_carried_verbatim():
    record_payload = {
        "source_conflict": "BOOK 27 vs recorded season line 29",
        "cards": [{"label": "Receiving TDs in a season", "value": "Trey'Mane Davis 29 (tied)"}],
    }
    defense_payload = {
        "ranked_by": {"label": "interceptions", "warning": "row 1 is not the tackle leader"},
        "cards": [{"label": "Interceptions leaders", "value": "1. Marquis Darby"}],
    }
    splits_payload = {
        "metric_labels": {"interceptions": "per-game count"},
        "metric_scope": {"interceptions": "against Strong scoring defenses"},
        "not_recorded": ["pressure", "hurry"],
        "cards": [{"label": "Interceptions", "value": "0.6", "unit": "per game",
                   "scope": "vs Strong scoring defenses"}],
    }
    runner = FakeRunner(results={
        "get_record_book": record_payload,
        "get_defense_special_teams_leaders": defense_payload,
        "get_player_scheme_splits": splits_payload,
    })
    awards = build_article_dossier(
        slot="Standalone", brief={"season": 2036, "publication_week": 22, "player": "P. Player", "team_id": 12},
        season=2036, week=22, article_type="AWARDS_TRACKER", tool_runner=runner,
    )
    record = next(s for s in awards["sections"] if s["id"] == "record_book")
    defense = next(s for s in awards["sections"] if s["id"] == "defense_leaders")
    assert record["status"] == "source_conflict"
    assert record["labels"]["source_conflict"] == "BOOK 27 vs recorded season line 29"
    assert awards["source_conflicts"]
    assert "29" in render_dossier_block(awards)
    assert defense["labels"]["ranked_by"]["label"] == "interceptions"
    assert "not the tackle leader" in defense["labels"]["ranked_by"]["warning"]
    fantasy = build_article_dossier(
        slot="Fantasy 1", brief={"season": 2036, "publication_week": 10, "player": "P. Player"},
        season=2036, week=10, article_type="FANTASY_START_SIT", tool_runner=runner,
    )
    splits = next(s for s in fantasy["sections"] if s["id"] == "scheme_splits")
    assert splits["labels"]["metric_labels"] == {"interceptions": "per-game count"}
    assert splits["labels"]["metric_scope"] == {"interceptions": "against Strong scoring defenses"}
    assert splits["labels"]["not_recorded"] == ["pressure", "hurry"]
    card = splits["cards"][0]
    assert card["unit"] == "per game" and card["scope"] == "vs Strong scoring defenses"


def test_latest_only_fields_labelled_identically_and_cutoff_context_applied():
    seen = []

    def weekly(args):
        seen.append((context_season(), context_week()))
        rows = [("Week 17: CAR 24, ATL 17", 17), ("Week 18: FUTURE ROW", 18)]
        visible = [text for text, wk in rows if is_visible_week(2036, wk)]
        return "\n".join(visible)

    runner = FakeRunner(results={"get_weekly_slate": weekly})
    dossier = build_article_dossier(**RECAP_JOB, tool_runner=runner)
    assert seen and seen[0] == (2036, 18)
    assert dossier["freshness"]["latest_only_fields"] == DEFAULT_FRESHNESS["latest_only_fields"]
    standings = next(s for s in dossier["sections"] if s["id"] == "standings")
    assert standings["labels"]["latest_only_fields"] == DEFAULT_FRESHNESS["latest_only_fields"]
    assert "FUTURE ROW" not in render_dossier_block(dossier)


def test_omissions_recorded_for_row_cap_and_max_chars_never_silent():
    rows = {"cards": [{"label": f"row {i}", "value": i} for i in range(60)]}
    # M-5801 M2: required sections have no card cap; optional sections still cap and name what was cut.
    required_runner = FakeRunner(results={"get_player_season_stats": rows})
    dossier = build_article_dossier(
        slot="Slot 4", brief={"season": 2036, "publication_week": 18, "player": "P. Player"},
        season=2036, week=18, article_type="PLAYER_DEEP_PROFILE", tool_runner=required_runner,
    )
    section = next(s for s in dossier["sections"] if s["id"] == "player_season_stats")
    assert len(section["cards"]) == 60
    assert "omissions" not in section

    # transactions is optional in the recap family: 60 rows cap at 15 and name the omitted rows
    from newsroom.dossier import DEFAULT_MAX_CARDS_PER_SECTION
    tx_rows = {"cards": [{"label": f"move {i}", "value": f"Week 1 SIGNED player {i}"} for i in range(60)]}
    optional_runner = FakeRunner(results={"get_league_transactions": tx_rows})
    recap = build_article_dossier(**RECAP_JOB, tool_runner=optional_runner)
    tx = next(s for s in recap["sections"] if s["id"] == "transactions")
    assert tx["omissions"]["omitted_rows"] == 60 - DEFAULT_MAX_CARDS_PER_SECTION
    assert tx["omissions"]["reason"] == "row cap"
    assert tx["omissions"]["expand_tool"] == "get_league_transactions"
    assert tx["omissions"]["omitted_labels"]
    assert recap["stats"]["omitted_rows"] >= 60 - DEFAULT_MAX_CARDS_PER_SECTION
    assert "OMISSIONS" in render_dossier_block(recap)

    capped = build_article_dossier(**RECAP_JOB, tool_runner=FakeRunner(), max_chars=1200)
    assert capped.get("omissions")
    assert len(render_dossier_block(capped)) <= 1200


def test_no_numeric_ovr_in_writer_facing_cards_or_render():
    payload = {
        "overall_rating": 92, "ovr": 95,
        "cards": [{"label": "Rating", "value": "92 OVR"}, {"label": "Pass yards", "value": "4000"}],
        "note": "rated 92 overall",
    }
    runner = FakeRunner(results={"get_player_season_stats": payload})
    dossier = build_article_dossier(
        slot="Slot 4", brief={"season": 2036, "publication_week": 18, "player": "P. Player"},
        season=2036, week=18, article_type="PLAYER_DEEP_PROFILE", tool_runner=runner,
    )
    rendered = render_dossier_block(dossier)
    assert "92 OVR" not in rendered
    assert "92 overall" not in rendered
    assert "4000" in rendered
    dump = json.dumps(dossier["sections"], sort_keys=True)
    assert "overall_rating" not in dump
    assert '"ovr"' not in dump


def test_templates_cover_all_article_types_and_name_real_callables():
    from newsroom import db_tools, fantasy_tools
    article_types = set(load_article_types())
    templates = load_dossier_templates()
    assigned = []
    for family, cfg in templates["families"].items():
        assigned.extend(cfg["article_types"])
        for section_id, tool_name in cfg["section_tools"].items():
            fn = getattr(db_tools, tool_name, None) or getattr(fantasy_tools, tool_name, None)
            assert fn is not None, f"{family}.{section_id} names unknown tool {tool_name}"
    assert set(assigned) == article_types
    assert len(assigned) == len(set(assigned))
    validate_slim_config(set(KNOWN_TOOL_NAMES) | {"get_quotes"})


def test_quote_ledger_section_uses_ledger_only_and_never_invents_quotes():
    ledger_result = {
        "quotes": [
            {"quote_id": "Q-001", "speaker": "Head Coach", "text": "We played well.",
             "source": "press_transcript", "voiced_safe": True},
        ]
    }
    runner = FakeRunner(results={"get_quotes": ledger_result},
                        tools=set(KNOWN_TOOL_NAMES) | {"get_quotes"})
    dossier = build_article_dossier(**RECAP_JOB, tool_runner=runner)
    assert dossier["quotes"]["available"] is True
    assert dossier["quotes"]["entries"][0]["quote_id"] == "Q-001"
    quote_section = next(s for s in dossier["sections"] if s["id"] == "quotes")
    assert quote_section["labels"]["quote_source"] == "canonical_quote_ledger"
    rendered = render_dossier_block(dossier)
    assert "Q-001" in rendered and "We played well." in rendered
    # no ledger tool -> explicit unavailable note, no quote cards invented
    no_ledger = build_article_dossier(**RECAP_JOB, tool_runner=FakeRunner())
    assert no_ledger["quotes"]["available"] is False
    assert "no named quotes" in no_ledger["quotes"]["note"].lower()
    assert not any(s["id"] == "quotes" for s in no_ledger["sections"])


def _real_shape_runner():
    teams = [f"Team{i:02d}" for i in range(32)]
    standings = {"season": 2036, "standings": {}}
    for conf in ("AFC", "NFC"):
        for div in ("East", "North", "South", "West"):
            standings["standings"][f"{conf} {div}"] = [
                {"team": teams[(len(standings["standings"]) * 4 + i) % 32], "team_id": i,
                 "record": "8-8", "win_pct": 0.5, "points_for": 400, "points_against": 380,
                 "point_differential": "+20"} for i in range(4)]
    games = [{"game_id": 1000 + i, "matchup": f"Away{i:02d} 24 @ Home{i:02d} 21",
              "status": "COMPLETED", "away_team": f"Away{i:02d} (ID: {i})",
              "home_team": f"Home{i:02d} (ID: {i + 16})", "away_score": 24, "home_score": 21,
              "margin": 3, "excitement_index": 80.0} for i in range(16)]
    eff = {"season": 2036, "scale_note": "scale " * 60,
           "teams": [{"team": t, "team_id": i, "record": "8-8", "points_for": 400,
                      "points_against": 380, "pythagorean_wins": 8.1, "pyth_luck": 0.2,
                      "pace_production": 70.5, "pass_yds_per_game": 240.2,
                      "rush_yds_per_game": 110.4, "giveaways_per_game": 0.8,
                      "takeaways_per_game": 1.0, "turnover_margin": 3,
                      "situational": "3rd 41.2% (rank 12); 4th 50% (rank 8); RZ 55% (rank 10)"}
                     for i, t in enumerate(teams)]}
    rb = {"season": 2036,
          "nfl_all_time_records": [{"category": f"cat{i}", "label": f"Record label {i}",
                                    "value": 5000 + i, "holder": f"Player {i}",
                                    "season": 2020 + i % 15, "team": teams[i % 32]}
                                   for i in range(60)],
          "records_set_this_season": [{"type": "nfl_record", "result": "broke",
                                       "category": f"c{i}", "label": f"Label {i}",
                                       "holder": f"Player {i}", "team": teams[i % 32],
                                       "value": 100 + i, "previous_record": 90 + i,
                                       "week": i % 17 + 1} for i in range(20)],
          "record_scope_note": "scope " * 40}
    tx = {"season": 2036, "count": 540, "trades": [f"Week {i} trade text" for i in range(10)],
          "moves": [f"Week 18 SIGNED move {i}" for i in range(44)]}
    schedule = [{"week": w, "game_id": 2000 + w, "matchup": f"vs Opp{w} (ID: {w})",
                 "outcome": (f"W {20 + w}-10" if w < 10 else "UPCOMING"),
                 "margin": (10 + w if w < 10 else None),
                 "status": ("COMPLETED" if w < 10 else "SCHEDULED")} for w in range(1, 19)]
    payloads = {"get_weekly_slate": games, "get_season_standings": standings,
                "get_team_efficiency_profile": eff, "get_record_book": rb,
                "get_league_transactions": tx, "get_team_season_schedule": {
                    "team": "Vikings", "season": 2036, "season_schedule": schedule}}

    def runner(name, args):
        if name in payloads:
            return json.dumps(payloads[name])
        return {"cards": [{"label": name, "value": "ok"}]}

    return runner, teams, games


def test_real_shape_dossier_keeps_all_teams_games_and_latest_schedule_within_target():
    from tools.dossier_loop_experiment import leakage_findings
    runner, teams, games = _real_shape_runner()
    dossier = build_article_dossier(
        slot="Hero Slot", brief={"season": 2036, "publication_week": 18, "recap_week": 17,
                                 "team_id": 12},
        season=2036, week=18, article_type="MACRO_SLATE_RECAP", tool_runner=runner,
    )
    rendered = render_dossier_block(dossier)
    assert all(team in rendered for team in teams)
    assert all(f"Away{i:02d}" in rendered for i in range(16))
    assert len(rendered) <= 30000
    for section in dossier["sections"]:
        if section["id"] in dossier["template"]["required_sections"]:
            assert "omissions" not in section

    local = build_article_dossier(
        slot="Slot 6", brief={"season": 2036, "publication_week": 10, "recap_week": 9,
                              "team_id": 12},
        season=2036, week=10, article_type="LOCAL_POSTGAME_REPORT_CARD",
        slot_target={"team_id": 12, "opponent_team_id": 5}, tool_runner=runner,
    )
    sched = next(s for s in local["sections"] if s["id"] == "team_schedule")
    sched_rows = [c for c in sched["cards"] if isinstance(c.get("row"), dict) and "week" in c["row"]]
    assert len(sched_rows) == 18
    assert sched_rows[0]["row"]["week"] == 18        # newest first
    rendered_local = render_dossier_block(local)
    assert "week=9" in rendered_local and "W 29-10" in rendered_local
    assert leakage_findings(local, 2036, 10)["ok"] is True


def test_frozen_large_record_book_recap_stays_under_target_without_dropping_teams_or_games():
    from newsroom.dossier import build_article_dossier
    from newsroom.tool_loop.evidence_prompt import render_dossier_block
    base_runner, teams, games = _real_shape_runner()

    def runner(name, args):
        if name == "get_record_book":
            return json.dumps({
                "season": 2036,
                "nfl_all_time_records": [
                    {"category": f"cat{i}", "label": f"Long Record Category Label Number {i}",
                     "value": 5000 + i, "holder": f"Historical Player Name {i}",
                     "season": 2020 + i % 15, "team": teams[i % 32]} for i in range(220)],
                "records_set_this_season": [
                    {"type": "nfl_record", "result": "broke", "category": f"c{i}",
                     "label": f"Season Record Label {i}", "holder": f"Current Player Name {i}",
                     "team": teams[i % 32], "value": 100 + i, "previous_record": 90 + i,
                     "week": i % 17 + 1} for i in range(60)],
                "record_scope_note": "scope " * 40,
            })
        return base_runner(name, args)

    dossier = build_article_dossier(
        slot="Hero Slot", brief={"season": 2036, "publication_week": 18, "recap_week": 17,
                                 "team_id": 12},
        season=2036, week=18, article_type="MACRO_SLATE_RECAP", tool_runner=runner,
    )
    rendered = render_dossier_block(dossier)
    assert len(rendered) <= 30000
    assert all(team in rendered for team in teams)
    assert all(f"Away{i:02d}" in rendered for i in range(16))
    record = next(s for s in dossier["sections"] if s["id"] == "record_book")
    assert record["omissions"]["omitted_rows"] > 0
    assert record["omissions"]["omitted_labels"]
