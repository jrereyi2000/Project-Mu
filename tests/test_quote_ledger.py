"""Offline tests for the canonical quote ledger (JR D54; newsroom/quote_desk.py + quote_ledger.py).

No database, no model call: mocked LLM callables, synthetic packets and fake cursors; the opt-in scratch-PG
round-trip runs only when MU_QUOTE_LEDGER_TEST_DSN names a mu_scratch_* database.

Run: .venv/bin/python -m pytest -q -m "not integration" tests/test_quote_ledger.py
"""
import json
import os
import pathlib
from unittest import mock

import pytest

from newsroom import fact_gate, groundedness, quote_desk as qd, quote_ledger as ql, social_writer
from newsroom import opinion_desk as od

ROOT = pathlib.Path(__file__).resolve().parents[1]
DSN = os.environ.get("MU_QUOTE_LEDGER_TEST_DSN", "")
MIGRATION = ROOT / "db/migrations/2027_03_12_quote_ledger.sql"


def _packet(week=9, team_id=1):
    """A compact frozen as-of-week facts packet with 6 players on team 1 and a press transcript."""
    teams = []
    for tid in range(1, 5):
        teams.append({
            "fact_id": f"team:{tid}", "team_id": tid, "team": f"City{tid} Team{tid}",
            "full_name": f"City{tid} Team{tid}", "city": f"City{tid}", "nickname": f"Team{tid}",
            "abbr": f"T{tid:02d}", "conference": "AFC", "division": "AFC East", "record": "4-2",
            **({"head_coach": "Dave Canales"} if tid == 1 else {}),
        })
    players = []
    lines = []
    positions = ("QB", "HB", "WR", "TE", "LB", "CB")
    for n, pos in enumerate(positions):
        pid = 10 + n
        players.append({"fact_id": f"player:{pid}", "player_id": pid, "name": f"Player {team_id}{pos}",
                        "position": pos, "team_id": team_id, "team": f"City{team_id} Team{team_id}"})
        lines.append({"fact_id": f"line:113:{pid}", "game_id": 113, "team_id": team_id, "player_id": pid,
                      "name": f"Player {team_id}{pos}", "position": pos,
                      "line": ("250 pass yds, 2 TD" if pos == "QB" else "6 rec, 70 yds" if pos == "WR" else "4 tkl")})
    manual = {
        "packet_version": 1, "season": 2035, "week": week, "recap_week": week - 1,
        "teams": teams, "coaches": [{"fact_id": "coach:501", "coach_id": 501, "name": "Dave Canales", "team_id": 1}],
        "players": players,
        "recap_games": [{"fact_id": "game:113", "game_id": 113, "week": week - 1,
                         "away_team_id": 2, "home_team_id": 1, "away": "City2 Team2", "home": "City1 Team1",
                         "away_score": 17, "home_score": 24, "result": "W 24-17"}],
        "preview_games": [{"fact_id": "game:120", "game_id": 120, "week": week,
                           "away_team_id": 1, "home_team_id": 3, "away": "City1 Team1", "home": "City3 Team3"}],
        "standings": ["City1 Team1 4-2"],
        "player_lines": lines, "defense_lines": [],
        "injuries": [{"fact_id": f"injury:{team_id}:Player {team_id}HB", "team_id": team_id,
                      "player_name": f"Player {team_id}HB", "position": "HB", "injury_type": "Ankle",
                      "duration": "WEEK TO WEEK", "weeks_remaining": 1, "is_ir": False, "is_starter": True}],
        "moves": [], "trades": [],
        "rumors": [{"fact_id": "rumor:1", "rumor_id": 1, "week": week - 1, "teams": [1, 2],
                    "line": "City1 Team1 and City2 Team2 have talked about a trade involving a pick.",
                    "outcome": "open", "status": "rumor"}],
        "player_statements": [],
        "press": [{"fact_id": "press:1", "conference_id": 1, "team_id": 1, "week": week - 1,
                   "subject_type": "coach", "subject": "Dave Canales",
                   "opening": "We have to play better.",
                   "exchanges": [{"question": "Coach?", "answer": "We own it. We have to play better."}]}],
        "topics": [{"fact_id": "topic:1", "topic_id": 1, "label": "Team1 offense", "subjects": [{"type": "team", "id": 1}]}],
        "draft_movers": {},
    }
    manual["fact_ids"] = sorted(od._collect_fact_ids(manual))
    return manual


def _cfg(**overrides):
    base = {"enabled": True, "strict_quoting": True, "model": "glm-5.3-flash", "max_workers": 1,
            "cards_per_team_min": 4, "cards_per_team_max": 6, "max_attempts": 2, "max_quote_chars": 240,
            "min_quote_chars": 12, "require_source_fact_ids": True, "llm_verifier": False,
            "source_kind": "quote_card", "event": "weekly_availability",
            "candidate_speaker_types": ["player", "coordinator", "gm"], "cliche_phrases": []}
    base.update(overrides)
    return base


class _FakeCursor:
    def __init__(self, responses=None):
        self.sql = []
        self._responses = list(responses or [])
        self._rows = []

    def execute(self, sql, params=None):
        self.sql.append(" ".join(str(sql).split()))
        if self._responses:
            resp = self._responses.pop(0)
            if callable(resp):
                resp = resp(self.sql[-1], params)
            if resp is None or resp is False:
                self._rows = []
            elif isinstance(resp, (list, tuple)):
                self._rows = list(resp)
            else:
                self._rows = [(resp,)]
        else:
            self._rows = []

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)


# ------------------------------------------------------------------------------------------- feature flag ---

def test_feature_flag_default_off_and_env_override(monkeypatch):
    monkeypatch.delenv("MU_QUOTE_LEDGER_ENABLED", raising=False)
    assert qd.load_config()["enabled"] is False
    assert qd.enabled() is False
    assert qd.enabled(env="1") is True
    assert qd.enabled({"enabled": True}, env="0") is False
    assert qd.enabled({"enabled": False}, env="true") is True
    # single flag: strict quoting is only on together with generation
    assert qd.strict_enabled({"enabled": False, "strict_quoting": True}, env="") is False
    assert qd.strict_enabled({"enabled": True, "strict_quoting": True}, env="") is True


def test_disabled_week_touches_no_database_or_model(monkeypatch):
    monkeypatch.delenv("MU_QUOTE_LEDGER_ENABLED", raising=False)
    with mock.patch("psycopg.connect", side_effect=AssertionError("no connect when disabled")):
        res = qd.run_quote_ledger_week("dsn", 2035, 5, config={"enabled": False})
    assert res == {"status": "disabled", "season": 2035, "week": 5}


def test_prompt_rule_is_empty_while_flag_off_and_present_when_on(monkeypatch):
    monkeypatch.delenv("MU_QUOTE_LEDGER_ENABLED", raising=False)
    assert qd.prompt_rule() == ""
    account = {"agent_id": "beat_1", "archetype": "LOCAL_BEAT_REPORTER", "handle": "@beat1",
               "display_name": "Beat One", "persistent_memory": ""}
    assignment = {"kind": "BEAT", "week": 9, "facts": {"week": 9}}
    system_off, _ = social_writer.build_post_prompt(assignment, account, "Persona voice.", "City1 Team1")
    assert "CANONICAL QUOTE LEDGER RULE" not in system_off
    monkeypatch.setenv("MU_QUOTE_LEDGER_ENABLED", "1")
    assert "CANONICAL QUOTE LEDGER RULE" in qd.prompt_rule()
    system_on, _ = social_writer.build_post_prompt(assignment, account, "Persona voice.", "City1 Team1")
    assert "CANONICAL QUOTE LEDGER RULE" in system_on
    assert "get_quotes" in system_on


def test_writer_tool_list_is_unchanged_off_and_gains_get_quotes_when_on(monkeypatch):
    from newsroom import swarm_dispatcher
    monkeypatch.delenv("MU_QUOTE_LEDGER_ENABLED", raising=False)
    dispatcher = swarm_dispatcher.SwarmDispatcher(debug_mode=False)
    names_off = [t.name for t in dispatcher.tools_for("LOCAL_POSTGAME_REPORT_CARD")]
    assert "get_quotes" not in names_off
    monkeypatch.setenv("MU_QUOTE_LEDGER_ENABLED", "1")
    names_on = [t.name for t in dispatcher.tools_for("LOCAL_POSTGAME_REPORT_CARD")]
    assert names_on == names_off + ["get_quotes"]


# --------------------------------------------------------------------------------------------- packet ---

def test_team_slice_is_frozen_as_of_week_and_has_no_ratings_or_other_teams_players():
    pkt = _packet()
    sl = qd.team_slice(pkt, 1)
    text = json.dumps(sl, default=str).lower()
    for bad in ("overall_rating", "popularity", "ovr", "madden", "excitement_index", "team_ovr"):
        assert bad not in text
    assert all(g["week"] < 9 for g in sl["recap_games"])
    assert all(p["team_id"] == 1 for p in sl["players"])
    assert sl["team"]["abbr"] == "T01"
    assert sl["fact_ids"]


def test_select_speakers_is_bounded_deterministic_and_includes_staff_not_head_coach():
    pkt = _packet()
    sl = qd.team_slice(pkt, 1)
    speakers = qd.select_speakers(sl, _cfg())
    assert 4 <= len(speakers) <= 6
    assert all(s["speaker_type"] != "head_coach" for s in speakers)
    assert all(s["speaker_name"] != "Dave Canales" for s in speakers)
    assert [s["person_key"] for s in speakers] == [s["person_key"] for s in qd.select_speakers(sl, _cfg())]

    sl2 = dict(sl)
    sl2["staff"] = [
        {"id": 77, "name": "Coach Off", "speaker_type": "coordinator", "title": "Offensive coordinator"},
        {"id": 88, "name": "GM Person", "speaker_type": "gm", "title": "General manager"},
        {"id": 99, "name": "Dave Canales", "speaker_type": "head_coach"},
    ]
    speakers2 = qd.select_speakers(sl2, _cfg(cards_per_team_min=5, cards_per_team_max=6))
    types = [s["speaker_type"] for s in speakers2]
    assert "coordinator" in types and "gm" in types
    assert all(s["speaker_name"] != "Dave Canales" for s in speakers2)
    assert 5 <= len(speakers2) <= 6


def test_prompt_carries_frozen_packet_rules_and_optional_persona_relationship_memory():
    sl = qd.team_slice(_packet(), 1)
    speaker = qd.select_speakers(sl, _cfg())[0]
    system, prompt = qd.build_quote_prompt(speaker, sl, persona_block="Voice persona.", relationship_block="R",
                                           memory_block="M", config=_cfg())
    assert "canonical quote ledger" in system.lower()
    assert "Never mention Madden" in system
    assert speaker["speaker_name"] in prompt
    assert "Voice persona." in prompt and "RELATIONSHIPS:" in prompt and "MEMORY" in prompt
    assert "TEAM FACTS PACKET" in prompt and "City1 Team1" in prompt


# -------------------------------------------------------------------------------------------- validation ---

def test_valid_quote_card_passes_and_only_validated_text_is_returned():
    sl = qd.team_slice(_packet(), 1)
    speaker = qd.select_speakers(sl, _cfg())[0]
    raw = json.dumps({"quote_text": "We have to play better on offense, and the work starts this week.",
                      "topic": "offense", "source_fact_ids": ["team:1", "game:113"]})
    res = qd.validate_quote_card(raw, speaker, sl, _cfg())
    assert res["validation_status"] == "validated", res["issues"]
    assert res["voiced_safe"] is True and res["issues"] == []
    assert res["quote_text"].startswith("We have to play better")
    assert res["source_fact_ids"] == ["team:1", "game:113"]


@pytest.mark.parametrize("raw, kind", [
    (json.dumps({"quote_text": "We scored 99 points and nobody could stop us at all.",
                 "topic": "offense", "source_fact_ids": ["team:1"]}), "unsupported_number"),
    (json.dumps({"quote_text": "Our Madden rating says we are the best team in football.",
                 "topic": "team", "source_fact_ids": ["team:1"]}), "forbidden_content"),
    (json.dumps({"quote_text": "We have to play better on offense, and the work starts this week.",
                 "topic": "offense", "source_fact_ids": ["not:a:fact"]}), "unsupported_fact_id"),
    (json.dumps({"quote_text": "We have to play better on offense, and the work starts this week.",
                 "topic": "offense", "source_fact_ids": []}), "missing_source_fact_ids"),
    (json.dumps({"quote_text": "We signed Mystery Player to a huge contract this week.",
                 "topic": "moves", "source_fact_ids": ["team:1"]}), "unsupported_name"),
    (json.dumps({"quote_text": "x" * 300, "topic": "long", "source_fact_ids": ["team:1"]}), "too_long"),
    ("not json at all", "invalid_json"),
    (json.dumps({"quote_text": "", "topic": "empty", "source_fact_ids": ["team:1"]}), "missing_quote"),
])
def test_invalid_quote_cards_are_rejected_with_no_text(raw, kind):
    sl = qd.team_slice(_packet(), 1)
    speaker = qd.select_speakers(sl, _cfg())[0]
    res = qd.validate_quote_card(raw, speaker, sl, _cfg())
    assert res["validation_status"] != "validated"
    assert res["quote_text"] == ""
    assert any(i["kind"] == kind for i in res["issues"]), (kind, res["issues"])


def test_head_coach_cards_are_rejected_by_design():
    sl = qd.team_slice(_packet(), 1)
    speaker = {"speaker_type": "head_coach", "person_key": "coach:501", "speaker_name": "Dave Canales",
               "team_id": 1, "team_abbr": "T01"}
    res = qd.validate_quote_card(json.dumps({"quote_text": "We have to play better on offense this week.",
                                             "topic": "offense", "source_fact_ids": ["team:1"]}),
                                 speaker, sl, _cfg())
    assert res["validation_status"] == "rejected"
    assert any(i["kind"] == "head_coach_not_desk" for i in res["issues"])


def test_nested_invented_named_quote_inside_card_is_rejected():
    sl = qd.team_slice(_packet(), 1)
    speaker = qd.select_speakers(sl, _cfg())[0]
    raw = json.dumps({"quote_text": 'I heard Dave Canales said, "We will score fifty points tonight."',
                      "topic": "quote", "source_fact_ids": ["team:1"]})
    res = qd.validate_quote_card(raw, speaker, sl, _cfg())
    assert res["validation_status"] == "rejected"
    assert any(i["kind"] in ("nested_quote", "nested_quote") for i in res["issues"]), res["issues"]


def test_rejected_json_is_never_returned_as_text_and_planner_regenerates_once():
    sl = qd.team_slice(_packet(), 1)
    speaker = qd.select_speakers(sl, _cfg())[0]
    good = json.dumps({"quote_text": "We have to play better on offense, and the work starts this week.",
                       "topic": "offense", "source_fact_ids": ["team:1"]})
    bad = json.dumps({"quote_text": "We scored 99 points tonight and nobody stopped us.",
                      "topic": "offense", "source_fact_ids": ["team:1"]})
    calls = []

    def llm(prompt, label):
        calls.append(label)
        return bad if len(calls) == 1 else good

    job = {"card_key": "T01:player:player:10", "speaker": speaker, "team": sl["team"], "packet": sl,
           "packet_hash": qd.packet_hash(sl), "system": "SYS", "prompt": "PROMPT"}
    out = qd.run_cards([job], llm, season=2035, week=9, model="fake", config=_cfg(max_attempts=2))
    assert len(calls) == 2
    assert out["stats"]["calls"] == 2 and out["errors"] == []
    rec = out["records"][0]
    assert rec["validation_status"] == "validated" and rec["quote_text"] == json.loads(good)["quote_text"]

    # max_attempts=1: rejected card keeps provenance only and stores no quote text
    calls.clear()
    out2 = qd.run_cards([job], lambda p, l: (calls.append(l), bad)[1], season=2035, week=9,
                        model="fake", config=_cfg(max_attempts=1))
    rec2 = out2["records"][0]
    assert rec2["validation_status"] == "rejected"
    assert rec2["quote_text"] == "" and rec2["voiced_safe"] is False


# --------------------------------------------------------------------------------------------- storage ---

def test_store_card_writes_only_validated_quote_and_is_idempotent():
    cur = _FakeCursor([True, True, (11,), (22,)])
    sl = qd.team_slice(_packet(), 1)
    speaker = qd.select_speakers(sl, _cfg())[0]
    record = {"team_id": 1, "team_abbr": "T01", "season": 2035, "week": 9, "speaker": speaker,
              "topic": "offense", "model": "fake", "prompt_version": qd.PROMPT_VERSION,
              "facts_packet_hash": "a" * 64, "validation_status": "validated", "voiced_safe": True,
              "validation": {"issues": []}, "quote_text": "We have to play better on offense this week.",
              "source_fact_ids": ["team:1"], "source_kind": "quote_card", "event": "weekly_availability"}
    stored = ql.store_card(cur, record)
    assert stored == {"card_id": 11, "quote_id": 22, "quotes": 1}
    assert any("INSERT INTO quote_ledger_cards" in s for s in cur.sql)
    assert any("INSERT INTO quote_ledger_quotes" in s for s in cur.sql)
    # replay of the same card is a no-op
    cur2 = _FakeCursor([True, True, None])
    assert ql.store_card(cur2, record) == {"card_id": None, "quote_id": None, "quotes": 0}
    assert not any("INSERT INTO quote_ledger_quotes" in s for s in cur2.sql)
    # rejected card stores provenance but never a quote row
    cur3 = _FakeCursor([True, True, (33,)])
    bad = {**record, "validation_status": "rejected", "quote_text": "unvalidated model text"}
    assert ql.store_card(cur3, bad) == {"card_id": 33, "quote_id": None, "quotes": 0}
    assert not any("INSERT INTO quote_ledger_quotes" in s for s in cur3.sql)


def test_ledger_brief_and_format_include_quote_ids_speaker_event_topic_text_as_of_week():
    rows = [{"quote_id": 5, "speaker_name": "Bryce Young", "speaker_type": "player", "person_key": "player:9",
             "team_id": 1, "team_abbr": "CAR", "season": 2035, "week": 8, "event": "quote_card",
             "topic": "offense", "text": "We own it.", "source_kind": "quote_card", "voiced_safe": True}]
    brief = ql.format_ledger_brief(rows, 2035, 9, "Carolina Panthers")
    assert brief["quotes"][0]["quote_id"] == 5
    assert brief["quotes"][0]["speaker"] == "Bryce Young"
    assert brief["quotes"][0]["text"] == "We own it."
    assert brief["quotes"][0]["voiced_safe"] is True
    assert "never invent a named quote" in brief["note"].lower()

    cur = _FakeCursor([
        True, True,
        [(5, None, "player", 9, "player:9", "Bryce Young", 1, "CAR", 2035, 8, "quote_card", None, "offense",
          "We own it.", "quote_card", "card:1", None, None, None, "a" * 64, "[]", "validated", True, None, 1,
          "active", "fake", "quote_card_v1", None)],
    ])
    block = ql.brief_block(cur, 1, 2035, 9)
    assert block and block["quotes"][0]["quote_id"] == 5
    assert any("week <= %s" in s for s in cur.sql)


# --------------------------------------------------------------------------------------- strict gate ---

LEDGER = [{"quote_id": 77, "speaker": "Bryce Young", "text": "We are going to win the division.",
           "source_kind": "quote_card", "season": 2035, "week": 8}]
EVIDENCE = json.dumps({"players": [{"name": "Bryce Young", "position": "QB", "team": "Carolina Panthers"}],
                       "head_coach": "Dave Canales", "team": "Carolina Panthers"})


def test_ledger_quote_passes_the_strict_gate_with_voiced_safe_true():
    article = 'Bryce Young said, "We are going to win the division."'
    res = groundedness.analyze(article, EVIDENCE, ledger_quotes=LEDGER, ledger_only=True)
    q = res["quotes"][0]
    assert q["provenance"] == "ledger"
    assert q["verified"] is True and q["voiced_safe"] is True
    assert q["ledger_quote_id"] == 77
    assert res["issues"] == []


def test_invented_named_quote_with_ledger_is_contradicted():
    article = 'Bryce Young said, "We are going to score forty points tonight."'
    res = groundedness.analyze(article, EVIDENCE, ledger_quotes=LEDGER, ledger_only=True)
    q = res["quotes"][0]
    assert q["provenance"] == "invented_named" and q["verified"] is False and q["voiced_safe"] is False
    assert any(i["check"] == "named_quote_ledger" and i["verdict"] == "CONTRADICTED" for i in res["issues"])
    assert res["summary"]["issues_by_check"]["quote_provenance"] == 1


def test_empty_active_ledger_still_rejects_named_quote_but_flag_off_allows_texture():
    article = 'Bryce Young said, "We are going to win the division."'
    strict = groundedness.analyze(article, EVIDENCE, ledger_quotes=[], ledger_only=True)
    assert strict["issues"][0]["check"] == "named_quote_ledger"
    default = groundedness.analyze(article, EVIDENCE)
    assert default["issues"] == [] and default["quotes"][0]["provenance"] == "invented_named"
    assert default["quotes"][0]["voiced_safe"] is False


def test_head_coach_transcript_rule_survives_ledger_mode():
    article = 'Dave Canales said, "We will score fifty points tonight."'
    res = groundedness.analyze(article, EVIDENCE, ledger_quotes=[], ledger_only=True)
    assert res["quotes"][0]["provenance"] == "invented_head_coach"
    assert res["issues"][0]["check"] == "head_coach_quote"


def test_quote_manifest_from_ledger_marks_only_ledger_quotes_safe():
    article = ('Bryce Young said, "We are going to win the division." '
               'Bryce Young said, "We are going to score forty points tonight."')
    manifest = groundedness.quote_manifest(article, EVIDENCE, ledger_quotes=LEDGER, ledger_only=True)
    assert len(manifest["safe"]) == 1 and manifest["safe"][0]["ledger_quote_id"] == 77
    assert len(manifest["unsafe"]) == 1 and manifest["unsafe"][0]["voiced_safe"] is False
    assert manifest["voiced_media_ok"] is False


def test_fact_gate_merges_ledger_finding_and_rewrite_prompt_names_ledger():
    from tests.test_fact_gate import _Client, _answer, _claim
    answers = [_answer([_claim("Some supported claim", "SUPPORTED", "evidence")]),
               _answer([_claim("Some supported claim", "SUPPORTED", "evidence")])]
    client = _Client(*answers)
    article = 'Bryce Young said, "We are going to score forty points tonight."'
    res = fact_gate.check(article, EVIDENCE, model="fake-checker", client=client,
                          ledger_quotes=LEDGER, ledger_only=True)
    assert any(c.get("check") == "named_quote_ledger" for c in res["claims"])
    assert res["ok"] is False
    assert res["grounding"]["issues"]
    prompt = fact_gate.rewrite_prompt([c for c in res["claims"] if c.get("check") == "named_quote_ledger"])
    assert "canonical quote ledger" in prompt.lower()
    assert "get_quotes" in prompt


def test_social_post_gate_rejects_unledgered_named_quote_and_accepts_ledger_quote():
    assignment = {"kind": "BEAT", "week": 9, "season": 2035, "facts": {"week": 9}}
    bad_raw = 'Bryce Young said, "We are going to score forty points tonight."'
    post, _similar = social_writer._finish(bad_raw, assignment, [], [], True, None, False,
                                           ledger_quotes=LEDGER, ledger_only=True)
    assert any(p.startswith(social_writer.UNLEDGERED_QUOTE_PROBLEM) for p in post["problems"])
    asks, reasons = social_writer._rewrite_asks(post, False)
    assert "unledgered quote" in reasons and any("canonical quote ledger" in a for a in asks)

    good_raw = 'Bryce Young said, "We are going to win the division."'
    post2, _ = social_writer._finish(good_raw, assignment, [], [], True, None, False,
                                     ledger_quotes=LEDGER, ledger_only=True)
    assert not any(p.startswith(social_writer.UNLEDGERED_QUOTE_PROBLEM) for p in post2["problems"])

    # flag-off path (no ledger supplied) is unchanged: no quote problem
    post3, _ = social_writer._finish(bad_raw, assignment, [], [], True, None, False)
    assert not any(p.startswith(social_writer.UNLEDGERED_QUOTE_PROBLEM) for p in post3["problems"])


def test_brief_block_and_gate_entries_are_as_of_week_and_missing_table_is_fail_open():
    # tables_ready False -> readers fail open
    class _Missing:
        def execute(self, sql, params=None):
            self.last = sql
        def fetchone(self):
            return (False,)
        def fetchall(self):
            return []
    cur = _Missing()
    assert ql.tables_ready(cur) is False
    assert ql.fetch_ledger_quotes(cur) == []
    assert ql.ledger_entries_for_gate(cur, 2035, 9) is None
    assert ql.brief_block(cur, 1, 2035, 9) is None


# -------------------------------------------------------------------------------------- scratch PG test ---

@pytest.mark.skipif(not DSN or "mu_scratch_" not in DSN,
                    reason="set MU_QUOTE_LEDGER_TEST_DSN to a mu_scratch_* scratch database built from db/init_db.sql")
def test_scratch_pg_migration_transcript_ingest_and_card_store_roundtrip():
    import psycopg
    assert "mu_scratch_" in DSN
    with psycopg.connect(DSN, autocommit=True) as conn, conn.cursor() as cur:
        cur.execute("SELECT to_regclass('public.press_conferences') IS NOT NULL")
        if not cur.fetchone()[0]:
            cur.execute((ROOT / "db/init_db.sql").read_text())
        cur.execute(MIGRATION.read_text())
        cur.execute(MIGRATION.read_text())          # replay is a no-op
        cur.execute("SELECT to_regclass('public.quote_ledger_cards'), to_regclass('public.quote_ledger_quotes')")
        assert cur.fetchone() == ("quote_ledger_cards", "quote_ledger_quotes")

    with psycopg.connect(DSN) as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO teams (name, city, abbreviation) VALUES ('ZZQuoteTeam', 'ZZCity', 'ZZQ') RETURNING id")
        tid = cur.fetchone()[0]
        cur.execute("INSERT INTO games (season, week, home_team_id, away_team_id, status) "
                    "VALUES (2099, 9, %s, %s, 'COMPLETED') RETURNING id", (tid, tid))
        gid = cur.fetchone()[0]
        cur.execute("INSERT INTO press_conferences (season, week, game_id, team_id, subject_type, subject_id, "
                    "subject_name, controller, status, facts) VALUES (2099, 9, %s, %s, 'coach', 501, 'Coach Test', "
                    "'AGENT', 'CLOSED', '{}'::jsonb) RETURNING id", (gid, tid))
        cid = cur.fetchone()[0]
        turns = [
            (1, "REPORTER", "QUESTION", "Coach, what happened?", True),
            (2, "SUBJECT", "OPENING", "We have to play better on offense.", True),
            (3, "SUBJECT", "ANSWER", "We own it. We have to play better.", True),
            (4, "SUBJECT", "ANSWER", "Secret off-record words that must not enter the ledger.", False),
            (5, "SUBJECT", "NO_COMMENT", "No comment at all here.", True),
        ]
        turn_ids = {}
        for seq, speaker, kind, text, on_record in turns:
            cur.execute("INSERT INTO press_turns (conference_id, seq, speaker, kind, text, source, on_record) "
                        "VALUES (%s, %s, %s, %s, %s, 'AGENT', %s) RETURNING id",
                        (cid, seq, speaker, kind, text, on_record))
            turn_ids[seq] = cur.fetchone()[0]
        # point the ANSWER at the reporter question
        cur.execute("UPDATE press_turns SET reply_to = %s WHERE id = %s", (turn_ids[1], turn_ids[3]))

        stats = ql.sync_press_transcripts(cur, season=2099)
        assert stats["inserted"] == 2, stats         # OPENING + on-record ANSWER only
        again = ql.sync_press_transcripts(cur, season=2099)
        assert again["inserted"] == 0 and again["skipped"] == 2, again

        rows = ql.fetch_ledger_quotes(cur, season=2099, team_id=tid)
        texts = {r["text"] for r in rows}
        assert texts == {"We have to play better on offense.", "We own it. We have to play better."}
        assert all(r["speaker_type"] == "head_coach" and r["speaker_name"] == "Coach Test" for r in rows)
        assert all(r["source_kind"] == "press_transcript" and r["voiced_safe"] is True for r in rows)
        assert all("Question" not in r["text"] and "off-record" not in r["text"] and "No comment" not in r["text"]
                   for r in rows)

        # changed transcript text supersedes the old version
        cur.execute("UPDATE press_turns SET text = %s WHERE id = %s",
                    ("We own it. We have to be better.", turn_ids[3]))
        superseded = ql.sync_press_transcripts(cur, season=2099)
        assert superseded["superseded"] == 1 and superseded["inserted"] == 1
        all_rows = ql.fetch_ledger_quotes(cur, season=2099, team_id=tid, include_superseded=True)
        changed = [r for r in all_rows if "be better" in r["text"]]
        assert len(changed) == 1 and changed[0]["version"] == 2 and changed[0]["supersedes_id"]
        assert all_rows and any(r["lifecycle"] == "superseded" for r in all_rows)

        # validated quote card round-trip + replay no-op + rejected card stores no quote text
        speaker = {"speaker_type": "player", "speaker_id": 900, "person_key": "player:900",
                   "speaker_name": "Test Player", "team_id": tid, "team_abbr": "ZZQ"}
        record = {"team_id": tid, "team_abbr": "ZZQ", "season": 2099, "week": 9, "speaker": speaker,
                  "topic": "offense", "model": "fake", "prompt_version": qd.PROMPT_VERSION,
                  "facts_packet_hash": "a" * 64, "validation_status": "validated", "voiced_safe": True,
                  "validation": {"issues": []},
                  "quote_text": "We have to play better on offense, and the work starts this week.",
                  "source_fact_ids": ["team:1"], "source_kind": "quote_card", "event": "weekly_availability"}
        stored = ql.store_card(cur, record)
        assert stored["card_id"] and stored["quotes"] == 1 and stored["quote_id"]
        assert ql.store_card(cur, record) == {"card_id": None, "quote_id": None, "quotes": 0}
        cur.execute("SELECT speaker_name, source_kind, validation_status, voiced_safe, facts_packet_hash, "
                    "source_fact_ids FROM quote_ledger_quotes WHERE id = %s", (stored["quote_id"],))
        assert cur.fetchone() == ("Test Player", "quote_card", "validated", True, "a" * 64, ["team:1"])

        rejected = {**record, "speaker": {**speaker, "person_key": "player:901", "speaker_name": "Bad Player"},
                    "validation_status": "rejected", "quote_text": "unvalidated text"}
        rej = ql.store_card(cur, rejected)
        assert rej["card_id"] and rej["quotes"] == 0
        cur.execute("SELECT count(*) FROM quote_ledger_quotes WHERE card_id = %s", (rej["card_id"],))
        assert cur.fetchone()[0] == 0

        # readers/gate see active rows as of week (superseded excluded)
        active = ql.fetch_ledger_quotes(cur, season=2099, team_id=tid)
        assert len(active) == 3
        gate = ql.ledger_entries_for_gate(cur, 2099, 9)
        assert len(gate) == 3 and all(g["quote_id"] for g in gate)
        block = ql.brief_block(cur, tid, 2099, 9)
        assert block and len(block["quotes"]) == 3 and block["quotes"][0]["quote_id"]
        conn.rollback()
