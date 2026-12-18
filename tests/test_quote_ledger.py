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
    base = {"enabled": True, "model": "glm-5.3-flash", "max_workers": 1,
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
        text = " ".join(str(sql).split())
        self.sql.append(text)
        if text.split(" ", 1)[0].upper() in ("SAVEPOINT", "RELEASE") or text.upper().startswith("ROLLBACK TO SAVEPOINT"):
            return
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
    # single flag: no dead strict_quoting switch remains (M-5800 L3)
    assert "strict_quoting" not in qd.load_config()
    assert not hasattr(qd, "strict_enabled")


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
        # H4: week-9 press rows are hidden from publication week 9 and appear at week 10; cards <= week 10
        assert len(ql.ledger_entries_for_gate(cur, 2099, 9)) == 1
        gate = ql.ledger_entries_for_gate(cur, 2099, 10)
        assert len(gate) == 3 and all(g["quote_id"] for g in gate)
        block = ql.brief_block(cur, tid, 2099, 10)
        assert block and len(block["quotes"]) == 3 and block["quotes"][0]["quote_id"]
        conn.rollback()


# ------------------------------------------------------------------- M-5800 H3 / M3 strict gate sharpness ---

_LEDGER_QUOTES = [
    {"quote_id": 1, "speaker": "Bryce Young", "text": "We have to play better on offense, and the work starts this week.",
     "source_kind": "quote_card", "week": 3},
    {"quote_id": 2, "speaker": "Dave Canales", "text": "We own it. We have to be better.",
     "source_kind": "press_transcript", "week": 2},
    {"quote_id": 3, "speaker": "Jaycee Horn", "text": "I did not play well enough and I will not hide from it.",
     "source_kind": "quote_card", "week": 3},
    {"quote_id": 4, "speaker": "Josh Allen", "text": "I told the guys to keep swinging until the clock hits zero.",
     "source_kind": "quote_card", "team_abbr": "BUF", "week": 3},
]
_EVIDENCE = json.dumps({"players": [
    {"name": "Bryce Young", "position": "QB", "team": "Carolina Panthers"},
    {"name": "Jaycee Horn", "position": "CB", "team": "Carolina Panthers"}],
    "head_coach": "Dave Canales", "team": "Carolina Panthers"})


@pytest.mark.parametrize("article", [
    'Bryce Young said, "I quit."',
    'Bryce Young said, "Garbage."',
    'Bryce Young joked, "I am demanding a trade tomorrow morning."',
    'Bryce Young: "I am demanding a trade tomorrow morning."',
    'Bryce Young\'s message was blunt. "I am demanding a trade tomorrow morning."',
    'Bryce Young walked to the podium. "I am demanding a trade tomorrow morning," he said.',
    'Bryce Young hugged Jaycee Horn. "I am demanding a trade tomorrow morning," he said.',
    'Bryce Young said, "We have to play better on offense, and the work starts this week." '
    'He paused. "I am demanding a trade tomorrow morning."',
    'Bryce Young said, "I am demanding a trade tomorrow.\n\nNobody here listens to me."',
    'Bryce Young said, "' + ("I am demanding a trade tomorrow morning. " * 16) + '"',
    'The Panthers quarterback said, "I am demanding a trade tomorrow morning."',
    'Jaycee Horn said, "I did ... play well enough."',
    'Jaguars pass rusher Josh Allen said, "I told the guys to keep swinging until the clock hits zero."',
    # M-6044 H3(a) no-comma reporting verbs
    'Bryce Young said "I am demanding a trade tomorrow morning."',
    'Jaycee Horn said "I quit."',
    'Bryce Young tells @x "I quit."',
    # M-6044 H3(b) possessive + noun + colon
    'Bryce Young\'s message: "I am demanding a trade tomorrow morning."',
    # M-6044 H3(c) trailing attribution after ./!/? without a comma
    '"I am demanding a trade tomorrow morning." Bryce Young said.',
    '"I am demanding a trade tomorrow morning!" Bryce Young shouted.',
    # M-6044 M4 single-segment substring that drops the ledger's negation
    'Jaycee Horn said, "play well enough."',
])
def test_ledger_strict_gate_catches_ordinary_invented_named_quotes(article):
    res = groundedness.analyze(article, _EVIDENCE, ledger_quotes=_LEDGER_QUOTES, ledger_only=True)
    assert any(i.get("check") == "named_quote_ledger" for i in res["issues"]), (article, res["issues"])
    assert all(not q["voiced_safe"] for q in res["quotes"] if q["provenance"] != "ledger")


@pytest.mark.parametrize("article, expected_check", [
    ('Bryce Young said, "We have to play better on offense, and the work starts this week."', None),
    ('Bryce Young said, "I quit."', "named_quote_ledger"),
])
def test_ledger_twin_attribution_styles_pass_for_their_exact_ledger_quote(article, expected_check):
    checks = [i.get("check") for i in groundedness.analyze(
        article, _EVIDENCE, ledger_quotes=_LEDGER_QUOTES, ledger_only=True)["issues"]]
    assert (expected_check in checks) if expected_check else (checks == []), checks


def test_short_and_odd_attribution_styles_pass_with_verbatim_ledger_twin():
    q = 'We have to play better on offense, and the work starts this week.'
    for art in (
        f'Bryce Young joked, "{q}"',
        f'Bryce Young: "{q}"',
        f'Bryce Young said "{q}"',
        f'Bryce Young\'s message: "{q}"',
        f'"{q}" Bryce Young said.',
        f"Bryce Young's message was blunt. \"{q}\"",
        f'Bryce Young walked to the podium. "{q}," he said.',
        f'Bryce Young said, "{q}" He paused. "{q}"',
        f'The Panthers quarterback said, "{q}"',
    ):
        res = groundedness.analyze(art, _EVIDENCE, ledger_quotes=_LEDGER_QUOTES, ledger_only=True)
        assert res["issues"] == [], (art, res["issues"])
        assert any(qq["provenance"] == "ledger" and qq["voiced_safe"] for qq in res["quotes"])


@pytest.mark.parametrize("article", [
    'Bryce Young said the "no huddle offense" was the right call.',
    'Jaycee Horn told reporters he loves the "Legion of Boom" tapes.',
    'Jaycee Horn said he watched "Remember the Titans" on Friday.',
    'The old line "defense wins championships" still holds, said Jaycee Horn.',
    'Asked "are you worried about your job," Bryce Young shrugged.',
])
def test_ledger_strict_gate_does_not_flag_non_speech_quoted_phrases(article):
    res = groundedness.analyze(article, _EVIDENCE, ledger_quotes=_LEDGER_QUOTES, ledger_only=True)
    assert res["issues"] == [], (article, res["issues"])


def test_ledger_mode_voiced_safe_only_from_ledger_or_transcript():
    ev = _EVIDENCE + "\nThe locker room has quit on him. We are ready for the challenge."
    article = ('A league source said, "The locker room has quit on him." '
               'A defensive coordinator said, "We are ready for the challenge." '
               '"We are ready for the challenge."')
    res = groundedness.analyze(article, ev, ledger_quotes=_LEDGER_QUOTES, ledger_only=True)
    assert res["quotes"]
    assert all(q["voiced_safe"] is False for q in res["quotes"])
    manifest = groundedness.quote_manifest(article, ev, ledger_quotes=_LEDGER_QUOTES, ledger_only=True)
    assert manifest["safe"] == [] and manifest["voiced_media_ok"] is False


def test_ledger_ellipsis_that_drops_a_negation_is_rejected_but_full_quote_passes():
    full = 'Jaycee Horn said, "I did not play well enough and I will not hide from it."'
    ok = groundedness.analyze(full, _EVIDENCE, ledger_quotes=_LEDGER_QUOTES, ledger_only=True)
    assert ok["issues"] == [] and ok["quotes"][0]["voiced_safe"] is True
    drop = 'Jaycee Horn said, "I did ... play well enough."'
    bad = groundedness.analyze(drop, _EVIDENCE, ledger_quotes=_LEDGER_QUOTES, ledger_only=True)
    assert bad["issues"][0]["check"] == "named_quote_ledger"
    assert bad["quotes"][0]["voiced_safe"] is False
    # M-6044 M4: a single-segment substring must not drop the entry's negation either.
    single = 'Jaycee Horn said, "play well enough."'
    bad2 = groundedness.analyze(single, _EVIDENCE, ledger_quotes=_LEDGER_QUOTES, ledger_only=True)
    assert bad2["issues"][0]["check"] == "named_quote_ledger"
    assert bad2["quotes"][0]["voiced_safe"] is False


def test_ledger_wrong_speaker_verbatim_quote_is_rejected():
    """M-5800 test gap: a verbatim ledger quote attributed to the wrong speaker is not voiced-safe."""
    wrong = 'Bryce Young said, "I did not play well enough and I will not hide from it."'
    res = groundedness.analyze(wrong, _EVIDENCE, ledger_quotes=_LEDGER_QUOTES, ledger_only=True)
    assert any(i.get("check") == "named_quote_ledger" for i in res["issues"])
    assert res["quotes"][0]["speaker"] == "Bryce Young"
    assert res["quotes"][0]["voiced_safe"] is False
    # head coach's transcript quote attributed to a player is likewise rejected
    coach = 'Bryce Young said, "We own it. We have to be better."'
    res2 = groundedness.analyze(coach, _EVIDENCE, ledger_quotes=_LEDGER_QUOTES, ledger_only=True)
    assert any(i.get("check") == "named_quote_ledger" for i in res2["issues"])
    assert all(not q["voiced_safe"] for q in res2["quotes"])


def test_flag_off_rewrite_prompt_never_names_quotes_tool_for_strict_named():
    strict = [{"claim": 'Quotation attributed to Bryce Young is not verbatim in the evidence: "x"',
               "verdict": "CONTRADICTED", "evidence": "not in evidence", "derived": False,
               "category": "quote_provenance", "check": "named_quote_strict"}]
    prompt = fact_gate.rewrite_prompt(strict)
    assert "get_quotes" not in prompt and "canonical quote ledger" not in prompt.lower()
    ledger = [{"claim": 'Quotation attributed to Bryce Young is not verbatim in the canonical quote ledger: "x"',
               "verdict": "CONTRADICTED", "evidence": "not in ledger", "derived": False,
               "category": "quote_provenance", "check": "named_quote_ledger"}]
    lprompt = fact_gate.rewrite_prompt(ledger)
    assert "canonical quote ledger" in lprompt.lower() and "get_quotes" in lprompt


def test_checker_down_still_runs_ledger_deterministic_gate_and_requests_one_rewrite(monkeypatch):
    class _NoClient:
        def client(self, model):
            return None
    article = 'Bryce Young said, "I am demanding a trade tomorrow morning."'
    res = fact_gate.check(article, _EVIDENCE, model="fake-checker", session=_NoClient(),
                          ledger_quotes=_LEDGER_QUOTES, ledger_only=True)
    assert not res.get("skipped")
    assert res["ok"] is False and res["counts"]["CONTRADICTED"] >= 1
    assert any(c.get("check") == "named_quote_ledger" for c in res["claims"])
    # _apply_fact_gate requests the rewrite despite the checker being down
    from newsroom import swarm_dispatcher
    monkeypatch.setattr(fact_gate, "client_for_model", lambda model: (None, "no checker"))
    sent = []

    class _Chat:
        def send_message(self, text):
            sent.append(text)
            class _R:
                text = "# Fixed headline\n\nNo invented named quote remains."
            return _R()
    disp = swarm_dispatcher.SwarmDispatcher.__new__(swarm_dispatcher.SwarmDispatcher)
    status, payload, text = disp._apply_fact_gate(_Chat(), article, _EVIDENCE, [], ledger_quotes=_LEDGER_QUOTES)
    assert sent and "canonical quote ledger" in sent[0].lower()
    assert payload["rewrite_attempted"] is True


# ------------------------------------------------------------------- D59 policy + M-6044 L5a/tests ---

def test_d59_remove_unledgered_quote_keeps_other_prose_and_noops_flag_off():
    art = ('# Headline\n\nBryce Young said, "I am demanding a trade tomorrow morning."\n\n'
           'The Panthers host Atlanta on Sunday.')
    res = groundedness.remove_unledgered_quotes(art, _EVIDENCE, ledger_quotes=_LEDGER_QUOTES, ledger_only=True)
    assert res["removed"] == 1 and "demanding a trade" not in res["text"]
    assert "Panthers host Atlanta" in res["text"] and res["issues"] == []
    good = '# Headline\n\nBryce Young said, "We have to play better on offense, and the work starts this week."'
    keep = groundedness.remove_unledgered_quotes(good, _EVIDENCE, ledger_quotes=_LEDGER_QUOTES, ledger_only=True)
    assert keep["removed"] == 0 and keep["text"] == good
    off = groundedness.remove_unledgered_quotes(art, _EVIDENCE)
    assert off["removed"] == 0 and off["text"] == art
    coach = 'Dave Canales said, "We will score fifty points tonight."\n\nNext sentence.'
    bad_coach = groundedness.remove_unledgered_quotes(coach, _EVIDENCE, ledger_quotes=_LEDGER_QUOTES,
                                                      ledger_only=True)
    assert bad_coach["removed"] == 1 and "fifty points" not in bad_coach["text"]
    assert "Next sentence." in bad_coach["text"]


def test_d59_surviving_invented_quote_held_removed_then_published(monkeypatch):
    from newsroom import swarm_dispatcher
    monkeypatch.setattr(fact_gate, "client_for_model", lambda model: (None, "no checker"))
    article = ('# Headline\n\nBryce Young said, "I am demanding a trade tomorrow morning."\n\n'
               'The team says it is focused on Sunday.')
    sent = []

    class _Chat:
        def send_message(self, text):
            sent.append(text)

            class _R:
                text = article
            return _R()
    disp = swarm_dispatcher.SwarmDispatcher.__new__(swarm_dispatcher.SwarmDispatcher)
    status, payload, text = disp._apply_fact_gate(_Chat(), article, _EVIDENCE, [], ledger_quotes=_LEDGER_QUOTES)
    assert len(sent) == 1
    assert "demanding a trade" not in text and "focused on Sunday" in text
    assert payload["quote_hold"] == {"held": False, "removed": 1}
    assert status == "rewritten"


def test_d59_article_with_unremovable_quote_is_held(monkeypatch):
    from newsroom import swarm_dispatcher
    monkeypatch.setattr(fact_gate, "client_for_model", lambda model: (None, "no checker"))
    article = '# Headline\n\nBryce Young said, "I am demanding a trade tomorrow morning."'
    monkeypatch.setattr(groundedness, "remove_unledgered_quotes",
                        lambda *a, **k: {"text": article, "removed": 0, "issues": [{"check": "named_quote_ledger"}]})

    class _Chat:
        def send_message(self, text):
            class _R:
                text = article
            return _R()
    disp = swarm_dispatcher.SwarmDispatcher.__new__(swarm_dispatcher.SwarmDispatcher)
    status, payload, text = disp._apply_fact_gate(_Chat(), article, _EVIDENCE, [], ledger_quotes=_LEDGER_QUOTES)
    assert payload["quote_hold"] == {"held": True, "removed": 0}
    assert status == "flagged"


def test_d59_execute_agent_does_not_save_a_held_article(monkeypatch):
    from tests.test_swarm_fact_gate import _saving_dispatcher, _save, _Client
    monkeypatch.setenv("FACT_GATE_ARTICLES", "1")
    dispatcher, conn = _saving_dispatcher()
    held_text = '# Headline\n\nBryce Young said, "I quit."'
    dispatcher._apply_fact_gate = lambda *a, **k: (
        "flagged", {"quote_hold": {"held": True, "removed": 0}}, held_text)
    result = _save(dispatcher, conn, _Client([held_text]))
    assert result["article_id"] is None
    assert "quote ledger hold" in (result["error"] or "")
    assert conn.cur.inserts() == []


def test_d59_social_post_removes_surviving_quote_and_publishes_rest(monkeypatch):
    from newsroom import social_publish as sp
    ledger = [{"quote_id": 1, "speaker": "Bryce Young", "text": "We are going to win the division.",
               "source_kind": "quote_card", "week": 3}]
    bad_raw = json.dumps({"text": 'Bryce Young said, "I am demanding a trade tomorrow morning." '
                                  'The Panthers host Atlanta on Sunday.'})
    replies = iter([bad_raw, bad_raw])
    monkeypatch.setattr("engines.llm_provider.call_ollama",
                        lambda **kw: (next(replies), {"input_tokens": 1, "output_tokens": 1}))
    monkeypatch.setattr("db.llm_usage.log_usage", lambda **kw: None)
    a = {"kind": "BEAT", "week": 3, "season": 2035, "facts": {"week": 3}}
    post = social_writer.write_post(None, "ollama:test", "SYS", "PROMPT", assignment=a,
                                    ledger_quotes=ledger, ledger_only=True)
    assert "demanding a trade" not in post["text"] and "Panthers host Atlanta" in post["text"]
    assert post["quotes_removed"] == 1
    assert not any(p.startswith(social_writer.UNLEDGERED_QUOTE_PROBLEM) for p in post["problems"])
    assert sp.publishable(post) is True


def test_m6044_l5a_offseason_quote_sync_commits_inside_connection_context(monkeypatch):
    import psycopg
    from newsroom import offseason_run, quote_desk
    state = {"open": False, "commit_open": False, "closed_commit_attempt": False}

    class _Cur:
        def __enter__(self):
            return self
        def __exit__(self, *exc):
            return False

    class _Conn:
        def __enter__(self):
            state["open"] = True
            return self
        def __exit__(self, *exc):
            state["open"] = False
            return False
        def cursor(self):
            return _Cur()
        def commit(self):
            if not state["open"]:
                state["closed_commit_attempt"] = True
                raise psycopg.OperationalError("the connection is closed")
            state["commit_open"] = True

    monkeypatch.setattr(quote_desk, "enabled", lambda: True)
    monkeypatch.setattr(psycopg, "connect", lambda *a, **k: _Conn())
    monkeypatch.setattr(ql, "sync_press_transcripts", lambda *a, **k: {"inserted": 1, "retired": 0})
    monkeypatch.setattr(ql, "sync_gm_trade_rationales", lambda *a, **k: {"inserted": 2})
    monkeypatch.setattr(ql, "sync_player_statements", lambda *a, **k: {"inserted": 3})
    res = offseason_run.sync_offseason_quote_ledger("dsn", 2097)
    assert res and res["press_transcript"]["inserted"] == 1
    assert res["gm_trade_rationale"]["inserted"] == 2 and res["player_statement"]["inserted"] == 3
    assert state["commit_open"] is True and state["closed_commit_attempt"] is False


def test_d59_cross_season_filter_keeps_one_prior_season_only():
    rows = [
        {"quote_id": 1, "season": 2095, "week": 4, "source_kind": "quote_card", "text": "too old"},
        {"quote_id": 2, "season": 2096, "week": 8, "source_kind": "quote_card", "text": "one prior"},
        {"quote_id": 3, "season": 2097, "week": 3, "source_kind": "quote_card", "text": "current"},
        {"quote_id": 4, "season": 2098, "week": 1, "source_kind": "quote_card", "text": "future"},
    ]
    kept = ql._filter_as_of(rows, 4, season=2097)
    assert [r["text"] for r in kept] == ["one prior", "current"]
    assert [r["text"] for r in ql._order_recency(kept, 2097)] == ["current", "one prior"]
    assert ql._order_recency(kept, 2097)[0]["recency_weight"] == 1.0
    assert ql._order_recency(kept, 2097)[1]["recency_weight"] == ql.PRIOR_SEASON_WEIGHT


def test_rejected_quote_card_persists_only_kinds_counts_and_blank_topic():
    sl = qd.team_slice(_packet(), 1)
    speaker = qd.select_speakers(sl, _cfg())[0]
    bad = json.dumps({"quote_text": "Vontavious Secretname scored 77 points on us.",
                      "topic": "Vontavious Secretname quit",
                      "source_fact_ids": ["REJECTED FREE TEXT from the model"]})
    job = {"card_key": "T01:player:player:10", "speaker": speaker, "team": sl["team"], "packet": sl,
           "packet_hash": qd.packet_hash(sl), "system": "SYS", "prompt": "PROMPT"}
    out = qd.run_cards([job], lambda p, l: bad, season=2035, week=9, model="fake",
                       config=_cfg(max_attempts=1))
    rec = out["records"][0]
    assert rec["validation_status"] == "rejected" and rec["topic"] == ""
    assert rec["quote_text"] == "" and rec["source_fact_ids"] == []
    blob = json.dumps(rec["validation"])
    assert "Vontavious" not in blob and "REJECTED FREE TEXT" not in blob and "detail" not in blob
    assert set(rec["validation"]) == {"issue_kinds", "issue_counts", "attempts"}
    assert sum(rec["validation"]["issue_counts"].values()) == len(rec["validation"]["issue_kinds"]) >= 1


def test_social_gate_unledgered_quote_is_not_publishable_and_rewrite_can_fix_or_repeat(monkeypatch):
    from newsroom import social_publish as sp
    ledger = [{"quote_id": 1, "speaker": "Bryce Young", "text": "We are going to win the division.",
               "source_kind": "quote_card", "week": 3}]
    good_raw = json.dumps({"text": 'Bryce Young said, "We are going to win the division."'})
    bad_raw = json.dumps({"text": 'Bryce Young said, "I am demanding a trade tomorrow morning."'})
    # two invented replies: rewrite still invents -> not publishable
    replies = iter([bad_raw, bad_raw, bad_raw, good_raw])
    monkeypatch.setattr("engines.llm_provider.call_ollama",
                        lambda **kw: (next(replies), {"input_tokens": 1, "output_tokens": 1}))
    monkeypatch.setattr("db.llm_usage.log_usage", lambda **kw: None)
    a = {"kind": "BEAT", "week": 3, "season": 2035, "facts": {"week": 3}}
    post = social_writer.write_post(None, "ollama:test", "SYS", "PROMPT", assignment=a,
                                    ledger_quotes=ledger, ledger_only=True)
    # D59: after the one rewrite the invented quote sentence is deterministically removed; nothing is
    # left of this quote-only post, so it is held (not publishable) rather than published with the quote.
    assert post["text"] == "" and post["quotes_removed"] == 1
    assert not any(p.startswith(social_writer.UNLEDGERED_QUOTE_PROBLEM) for p in post["problems"])
    assert sp.publishable(post) is False
    # rewrite fixes it -> publishable
    post2 = social_writer.write_post(None, "ollama:test", "SYS", "PROMPT", assignment=a,
                                     ledger_quotes=ledger, ledger_only=True)
    assert not any(p.startswith(social_writer.UNLEDGERED_QUOTE_PROBLEM) for p in post2["problems"])
    assert sp.publishable(post2) is True
    # _publish must not call save_post for a non-publishable unledgered post, but publishes the fixed one
    from newsroom import social_publish
    saved_calls = []
    a_assign = {"agent_id": "a1", "kind": "BEAT", "handle": "@a1", "archetype": "STEPHEN_A",
                "subject": {"type": "team", "id": 1, "label": "Panthers"}}
    ctx = {"season": 2035, "week": 3, "teams": {}, "recap_games": [], "preview_games": []}
    class _W:
        max_workers = 1
        accounts = {"a1": {"handle": "@a1", "display_name": "A1"}}
        def __init__(self, results): self.results = results
        def write(self, to_write): return [self.results[i] for i in range(len(to_write))]
    with mock.patch.object(social_publish, "find_existing_tweet_for_assignment", return_value=None), \
            mock.patch.object(social_publish, "save_post", side_effect=lambda *a, **k: saved_calls.append(a) or 55):
        saved, failed, _ = social_publish._publish(
            mock.MagicMock(), mock.MagicMock(), ctx, [a_assign], _W([post]), {"a1": 1000},
            social_publish.load_config(), "Agent Wire", None, lambda *a: None)
        assert saved == [] and failed == 1 and saved_calls == []
        saved2, failed2, _ = social_publish._publish(
            mock.MagicMock(), mock.MagicMock(), ctx, [a_assign], _W([post2]), {"a1": 1000},
            social_publish.load_config(), "Agent Wire", None, lambda *a: None)
        assert len(saved2) == 1 and failed2 == 0 and len(saved_calls) == 1


# ------------------------------------------------------------- M-5800 H1/H4/M2/M5/M6/L1/H2 scratch PG ---

_SCRATCH_SKIP = pytest.mark.skipif(
    not DSN or "mu_scratch_" not in DSN,
    reason="set MU_QUOTE_LEDGER_TEST_DSN to a mu_scratch_* scratch database built from db/init_db.sql")


def _ensure_scratch_schema():
    import psycopg
    with psycopg.connect(DSN, autocommit=True) as conn, conn.cursor() as cur:
        cur.execute("SELECT to_regclass('public.agent_memory_entries') IS NOT NULL, "
                    "to_regclass('public.quote_ledger_quotes') IS NOT NULL")
        memory_ready, ql_ready = cur.fetchone()
        if not memory_ready:
            cur.execute((ROOT / "db/init_db.sql").read_text())
        if not ql_ready:
            cur.execute(MIGRATION.read_text())


def _new_team(cur, tag, code=None):
    abbr = (code or tag[:6]).upper()
    cur.execute("INSERT INTO teams(name, city, abbreviation) VALUES (%s, %s, %s) RETURNING id",
                (f"{tag} Name", f"{tag} City", abbr))
    return cur.fetchone()[0], abbr


def _presser(cur, tid, opp, season, week, turns, status="CLOSED", name="Coach Test"):
    cur.execute("INSERT INTO games(season, week, home_team_id, away_team_id, status) "
                "VALUES (%s, %s, %s, %s, 'COMPLETED') RETURNING id", (season, week, tid, opp))
    gid = cur.fetchone()[0]
    cur.execute("INSERT INTO press_conferences(season, week, game_id, team_id, subject_type, subject_id, "
                "subject_name, controller, status, facts) VALUES (%s, %s, %s, %s, 'coach', %s, %s, 'USER', %s, "
                "'{}'::jsonb) RETURNING id", (season, week, gid, tid, 500 + week * 10 + tid % 50, name, status))
    cid = cur.fetchone()[0]
    ids = []
    for i, (speaker, kind, text, on_record) in enumerate(turns, 1):
        cur.execute("INSERT INTO press_turns(conference_id, seq, speaker, kind, text, source, on_record) "
                    "VALUES (%s, %s, %s, %s, %s, 'AGENT', %s) RETURNING id",
                    (cid, i, speaker, kind, text, on_record))
        ids.append(cur.fetchone()[0])
    return cid, gid, ids


def _ledger_rollback(cur, season):
    cur.execute("DELETE FROM quote_ledger_quotes WHERE season = %s", (season,))
    cur.execute("DELETE FROM quote_ledger_cards WHERE season = %s", (season,))


def _cleanup_test_season(cur, season, team_names=()):
    _ledger_rollback(cur, season)
    cur.execute("DELETE FROM press_turns WHERE conference_id IN (SELECT id FROM press_conferences WHERE season = %s)",
                (season,))
    cur.execute("DELETE FROM press_conferences WHERE season = %s", (season,))
    cur.execute("DELETE FROM games WHERE season = %s", (season,))
    if team_names:
        cur.execute("DELETE FROM teams WHERE name = ANY(%s)", (list(team_names),))


@_SCRATCH_SKIP
def test_scratch_pg_h1_withheld_press_turns_never_reach_quote_desk_prompt_or_storage(monkeypatch):
    """H1: all-withheld, mixed, and withheld-opening pressers never reach the quote prompt/packet/rows."""
    import psycopg
    _ensure_scratch_schema()
    monkeypatch.delenv("MU_QUOTE_LEDGER_ENABLED", raising=False)
    season, week = 2093, 5
    with psycopg.connect(DSN) as conn, conn.cursor() as cur:
        _cleanup_test_season(cur, season, ('H1AllWithheld Name', 'H1Mixed Name', 'H1WithheldOpen Name'))
        conn.commit()
        ta, abbr_a = _new_team(cur, "H1AllWithheld", "H1A")
        tb, abbr_b = _new_team(cur, "H1Mixed", "H1B")
        tc, abbr_c = _new_team(cur, "H1WithheldOpen", "H1C")
        _presser(cur, ta, tb, season, 4, [
            ("SUBJECT", "OPENING", "Withheld opening secret alpha.", False),
            ("REPORTER", "QUESTION", "All withheld question alpha?", True),
            ("SUBJECT", "ANSWER", "All withheld answer alpha.", False)])
        _presser(cur, tb, ta, season, 4, [
            ("SUBJECT", "OPENING", "We have to play better.", True),
            ("REPORTER", "QUESTION", "What changed in the plan?", True),
            ("SUBJECT", "ANSWER", "I am going to retire tomorrow.", False),
            ("REPORTER", "QUESTION", "Injury update?", True),
            ("SUBJECT", "ANSWER", "He is day to day and we will see.", True)])
        _presser(cur, tc, ta, season, 4, [
            ("SUBJECT", "OPENING", "Withheld opening secret gamma.", False),
            ("REPORTER", "QUESTION", "Visible question gamma?", True),
            ("SUBJECT", "ANSWER", "Visible answer gamma stays.", True)])
        conn.commit()
        press = od.load_press_excerpts(cur, season, week)
        blob = json.dumps(press)
        for secret in ("All withheld question", "All withheld answer", "Withheld opening secret",
                       "I am going to retire tomorrow", "What changed in the plan"):
            assert secret not in blob
        by_team = {p["team_id"]: p for p in press}
        assert ta not in by_team
        assert by_team[tb]["opening"] == "We have to play better."
        assert by_team[tb]["exchanges"] == [{"question": "Injury update?",
                                             "answer": "He is day to day and we will see."}]
        assert by_team[tc]["opening"] == ""
        assert by_team[tc]["exchanges"] == [{"question": "Visible question gamma?",
                                             "answer": "Visible answer gamma stays."}]

        def team_entry(tid, name, abbr, coach):
            return {"fact_id": f"team:{tid}", "team_id": tid, "team": name, "full_name": name,
                    "city": name, "nickname": name, "abbr": abbr, "conference": "AFC",
                    "division": "AFC East", "record": "0-0", "head_coach": coach}
        teams = [team_entry(ta, "H1AllWithheld Name", abbr_a, "Coach A"),
                 team_entry(tb, "H1Mixed Name", abbr_b, "Coach B"),
                 team_entry(tc, "H1WithheldOpen Name", abbr_c, "Coach C")]
        players, pid_to_team = [], {}
        pid = 93001
        for tid in (ta, tb, tc):
            for pos in ("QB", "RB", "WR", "TE"):
                players.append({"fact_id": f"player:{pid}", "player_id": pid, "name": f"Quote Player {pid}",
                                "position": pos, "team_id": tid, "team": f"Team {tid}"})
                pid_to_team[pid] = tid
                pid += 1
        packet = {"packet_version": 1, "season": season, "week": week, "recap_week": week - 1,
                  "teams": teams, "coaches": [{"fact_id": f"coach:{t['team_id']}", "coach_id": t["team_id"],
                                               "name": t["head_coach"], "team_id": t["team_id"]} for t in teams],
                  "players": players, "recap_games": [], "preview_games": [], "standings": [],
                  "player_lines": [], "defense_lines": [], "injuries": [], "moves": [], "trades": [],
                  "rumors": [], "player_statements": [], "press": press, "topics": [], "draft_movers": {},
                  "fact_ids": sorted(od._collect_fact_ids({"teams": teams, "players": players, "press": press}))}
        prompts = []

        def llm(prompt, label):
            prompts.append(prompt)
            pk = label.rsplit(":", 1)[-1]
            tid = pid_to_team[int(pk)]
            return json.dumps({"quote_text": "We have to play better on offense this week.",
                               "topic": "offense", "source_fact_ids": [f"team:{tid}"]})
        res = qd.run_quote_ledger_week(DSN, season, week, llm_fn=llm, facts_packet=packet, log=None,
                                       config={"enabled": True, "max_workers": 1, "cards_per_team_min": 1,
                                               "cards_per_team_max": 1, "max_attempts": 1})
        assert res["status"] == "published" and res["store_failures"] == 0
        assert len(prompts) == 3
        all_text = "\n".join(prompts) + "\n" + json.dumps(packet)
        for secret in ("All withheld question", "All withheld answer", "Withheld opening secret",
                       "I am going to retire tomorrow", "What changed in the plan"):
            assert secret not in all_text
        assert "Injury update?" in all_text and "He is day to day and we will see." in all_text
        assert "Visible answer gamma stays." in all_text
        cur.execute("SELECT topic, validation::text, speaker_name FROM quote_ledger_cards WHERE season = %s", (season,))
        card_blob = json.dumps(cur.fetchall())
        cur.execute("SELECT quote_text, topic, source_fact_ids::text FROM quote_ledger_quotes WHERE season = %s", (season,))
        quote_blob = json.dumps(cur.fetchall())
        for secret in ("All withheld", "Withheld opening", "retire tomorrow", "What changed"):
            assert secret not in card_blob and secret not in quote_blob
        _ledger_rollback(cur, season)
        cur.execute("DELETE FROM press_turns WHERE conference_id IN (SELECT id FROM press_conferences WHERE season = %s)",
                    (season,))
        cur.execute("DELETE FROM press_conferences WHERE season = %s", (season,))
        cur.execute("DELETE FROM games WHERE season = %s", (season,))
        cur.execute("DELETE FROM teams WHERE id = ANY(%s)", ([ta, tb, tc],))
        conn.commit()


@_SCRATCH_SKIP
def test_scratch_pg_h4_as_of_week_agrees_across_gate_brief_and_tool(monkeypatch):
    import psycopg
    _ensure_scratch_schema()
    season = 2092
    monkeypatch.setenv("DATABASE_URL", DSN)
    from newsroom import run_context as rc
    from db.db_handler import DatabaseHandler
    with psycopg.connect(DSN) as conn, conn.cursor() as cur:
        _cleanup_test_season(cur, season, ('H4AsOf Name',))
        conn.commit()
        tid, abbr = _new_team(cur, "H4AsOf", "H4A")
        for wk, text in ((4, "Week four card words are here."),
                         (5, "Week five card words are here."),
                         (9, "Week nine card words are here.")):
            sp = {"speaker_type": "player", "speaker_id": wk, "person_key": f"player:{wk}",
                  "speaker_name": f"Card Speaker {chr(64 + wk)}", "team_id": tid, "team_abbr": abbr}
            st = ql.store_card(cur, {"team_id": tid, "team_abbr": abbr, "season": season, "week": wk,
                                     "speaker": sp, "topic": "week", "quote_text": text,
                                     "validation_status": "validated", "facts_packet_hash": "h",
                                     "source_fact_ids": [f"team:{tid}"]})
            assert st["quotes"] == 1
        _presser(cur, tid, tid, season, 4, [("SUBJECT", "ANSWER", "We won the week four game.", True)],
                 name="Coach Four")
        _presser(cur, tid, tid, season, 5, [("SUBJECT", "ANSWER", "We just won the week five game.", True)],
                 name="Coach Five")
        conn.commit()
        sync = ql.sync_press_transcripts(cur, season=season)
        assert sync["inserted"] == 2
        conn.commit()
        expected = {
            4: {"Week four card words are here."},
            5: {"Week four card words are here.", "Week five card words are here.",
                "We won the week four game."},
            6: {"Week four card words are here.", "Week five card words are here.",
                "We won the week four game.", "We just won the week five game."},
        }
        for wk, texts in expected.items():
            gate = ql.ledger_entries_for_gate(cur, season, wk)
            assert gate is not None and {g["text"] for g in gate} == texts, (wk, gate)
            brief = ql.brief_block(cur, tid, season, wk, limit=50)
            assert brief and {q["text"] for q in brief["quotes"]} == texts, (wk, brief)
        has_db = DatabaseHandler
        assert has_db is not None
        tok = rc.set_article_context(season, 4)
        try:
            def tool_texts(**kw):
                out = json.loads(ql.get_quotes(abbr, **kw))
                return {q["text"] for q in out["quotes"]}
            assert tool_texts() == expected[4]
            assert tool_texts(season=season, week=9) == expected[4]
            assert tool_texts(season=season, week=5) == expected[4]
            later = json.loads(ql.get_quotes(abbr, season=season + 1, week=1))
            assert later["quotes"] == []
        finally:
            rc.reset_article_context(tok)
        tok = rc.set_article_context(season, 5)
        try:
            assert tool_texts(season=season, week=9) == expected[5]
            assert "We just won the week five game." not in tool_texts(season=season, week=9)
        finally:
            rc.reset_article_context(tok)
        tok = rc.set_article_context(season, 6)
        try:
            assert tool_texts(season=season, week=9) == expected[6]
        finally:
            rc.reset_article_context(tok)
        _cleanup_test_season(cur, season, ('H4AsOf Name',))
        conn.commit()


def _alpha_name(i):
    s = ""
    i = int(i)
    while True:
        s = chr(65 + i % 26) + s
        i = i // 26 - 1
        if i < 0:
            break
    return "Cardplayer " + s


@_SCRATCH_SKIP
def test_scratch_pg_m2_gate_has_no_500_row_cap_every_active_as_of_row_passes():
    import psycopg
    _ensure_scratch_schema()
    season = 2091
    with psycopg.connect(DSN) as conn, conn.cursor() as cur:
        _cleanup_test_season(cur, season, ('M2Cap Name',))
        conn.commit()
        tid, abbr = _new_team(cur, "M2Cap", "M2A")
        n = 0
        for wk in (2, 3, 4):
            for i in range(192):
                n += 1
                name = "Zedplayer " + _alpha_name(n) + "q"
                sp = {"speaker_type": "player", "speaker_id": n, "person_key": f"player:{n}",
                      "speaker_name": name, "team_id": tid, "team_abbr": abbr}
                text = f"Ledger words number {_alpha_name(n + 7000)} belong to card {_alpha_name(n)}."
                st = ql.store_card(cur, {"team_id": tid, "team_abbr": abbr, "season": season, "week": wk,
                                         "speaker": sp, "topic": "cap", "quote_text": text,
                                         "validation_status": "validated", "facts_packet_hash": "h",
                                         "source_fact_ids": []})
                assert st["quotes"] == 1
        conn.commit()
        gate = ql.ledger_entries_for_gate(cur, season, 4)
        assert len(gate) == 576 == n
        # every active as-of row is present and passes the strict ledger gate
        for i in range(0, len(gate), 48):
            group = gate[i:i + 48]
            art = "\n\n".join(f'{e["speaker"]} said, "{e["text"]}"' for e in group)
            res = groundedness.analyze(art, "{}", ledger_quotes=gate, ledger_only=True)
            assert res["issues"] == [], (i, res["issues"][:3])
            assert len(res["quotes"]) == len(group)
            assert all(q["provenance"] == "ledger" and q["voiced_safe"] for q in res["quotes"])
        _ledger_rollback(cur, season)
        cur.execute("DELETE FROM teams WHERE id = %s", (tid,))
        conn.commit()


@_SCRATCH_SKIP
def test_scratch_pg_m5_withdrawn_and_deleted_transcripts_retire_and_replay_is_idempotent():
    import psycopg
    _ensure_scratch_schema()
    season = 2090
    with psycopg.connect(DSN) as conn, conn.cursor() as cur:
        _cleanup_test_season(cur, season, ('M5Retire Name',))
        conn.commit()
        tid, _ = _new_team(cur, "M5Retire", "M5A")
        cid, _, tids = _presser(cur, tid, tid, season, 4, [
            ("SUBJECT", "ANSWER", "We have to play better on offense.", True),
            ("SUBJECT", "ANSWER", "We will keep working at it daily.", True)], name="Coach Five")
        conn.commit()
        first = ql.sync_press_transcripts(cur, season=season)
        assert first["inserted"] == 2 and first["retired"] == 0
        assert len(ql.fetch_ledger_quotes(cur, season=season)) == 2
        cur.execute("UPDATE press_turns SET on_record = FALSE WHERE id = %s", (tids[0],))
        second = ql.sync_press_transcripts(cur, season=season)
        assert second["retired"] == 1
        active = ql.fetch_ledger_quotes(cur, season=season)
        assert [r["text"] for r in active] == ["We will keep working at it daily."]
        cur.execute("DELETE FROM press_conferences WHERE id = %s", (cid,))
        third = ql.sync_press_transcripts(cur, season=season)
        assert third["retired"] == 1
        assert ql.fetch_ledger_quotes(cur, season=season) == []
        all_rows = ql.fetch_ledger_quotes(cur, season=season, include_superseded=True)
        assert all_rows and all(r["lifecycle"] == "retired" for r in all_rows)
        replay = ql.sync_press_transcripts(cur, season=season)
        assert replay["retired"] == 0 and replay["inserted"] == 0
        _ledger_rollback(cur, season)
        cur.execute("DELETE FROM press_turns WHERE conference_id = %s", (cid,))
        cur.execute("DELETE FROM press_conferences WHERE id = %s", (cid,))
        cur.execute("DELETE FROM games WHERE season = %s", (season,))
        cur.execute("DELETE FROM teams WHERE id = %s", (tid,))
        conn.commit()


@_SCRATCH_SKIP
def test_scratch_pg_m6_savepoint_survives_bad_card_and_renamed_column_and_empty_rejects():
    import psycopg
    _ensure_scratch_schema()
    season = 2089
    with psycopg.connect(DSN) as conn, conn.cursor() as cur:
        _cleanup_test_season(cur, season, ('M6Save Name',))
        conn.commit()
        tid, abbr = _new_team(cur, "M6Save", "M6A")
        players = [{"fact_id": f"player:{pid}", "player_id": pid,
                    "name": name, "position": pos, "team_id": tid, "team": "M6Save Name"}
                   for pid, name, pos in ((98001, "Good Card", "QB"), (98002, "Bad Card", "RB"),
                                          (98003, "Other Good", "WR"))]
        packet = {"packet_version": 1, "season": season, "week": 3, "recap_week": 2,
                  "teams": [{"fact_id": f"team:{tid}", "team_id": tid, "team": "M6Save Name",
                             "full_name": "M6Save Name", "city": "M6Save", "nickname": "M6Save",
                             "abbr": abbr, "conference": "AFC", "division": "AFC East", "record": "0-0"}],
                  "coaches": [], "players": players, "recap_games": [], "preview_games": [],
                  "standings": [], "player_lines": [], "defense_lines": [], "injuries": [], "moves": [],
                  "trades": [], "rumors": [], "player_statements": [], "press": [], "topics": [],
                  "draft_movers": {},
                  "fact_ids": sorted(od._collect_fact_ids({"teams": [{"fact_id": f"team:{tid}",
                                                                     "team_id": tid}], "players": players}))}
        cur.execute("""
            CREATE OR REPLACE FUNCTION mu_scratch_quote_fail() RETURNS trigger AS $$
            BEGIN IF NEW.speaker_name = 'Bad Card' THEN RAISE EXCEPTION 'injected card failure'; END IF;
                  RETURN NEW; END; $$ LANGUAGE plpgsql;
            DROP TRIGGER IF EXISTS mu_scratch_quote_fail_trg ON quote_ledger_cards;
            CREATE TRIGGER mu_scratch_quote_fail_trg BEFORE INSERT ON quote_ledger_cards
            FOR EACH ROW EXECUTE FUNCTION mu_scratch_quote_fail();
        """)
        conn.commit()
        by_pid = {98001: "We have to play better on offense this week.",
                  98002: "We will keep working at it every day.",
                  98003: "We have to play better on offense this week."}

        def llm(prompt, label):
            pid = int(label.rsplit(":", 1)[-1])
            return json.dumps({"quote_text": by_pid[pid], "topic": "offense",
                               "source_fact_ids": [f"team:{tid}"]})
        try:
            res = qd.run_quote_ledger_week(DSN, season, 3, llm_fn=llm, facts_packet=packet, log=None,
                                           config={"enabled": True, "max_workers": 1,
                                                   "cards_per_team_min": 3, "cards_per_team_max": 3,
                                                   "max_attempts": 1})
            assert res["status"] == "published"
            assert res["cards"] == 2 and res["quotes"] == 2 and res["store_failures"] == 1, res
            cur.execute("SELECT speaker_name FROM quote_ledger_cards WHERE season = %s ORDER BY id", (season,))
            assert [r[0] for r in cur.fetchall()] == ["Good Card", "Other Good"]
            cur.execute("SELECT count(*) FROM quote_ledger_quotes WHERE season = %s", (season,))
            assert cur.fetchone()[0] == 2
        finally:
            cur.execute("DROP TRIGGER IF EXISTS mu_scratch_quote_fail_trg ON quote_ledger_cards; "
                        "DROP FUNCTION IF EXISTS mu_scratch_quote_fail();")
            conn.commit()
        # readable empty ledger rejects (distinct from None)
        assert ql.ledger_entries_for_gate(cur, 2087, 9) == []
        empty = groundedness.analyze('Bryce Young said, "I quit."', "{}", ledger_quotes=[], ledger_only=True)
        assert empty["issues"][0]["check"] == "named_quote_ledger"
        conn.commit()
        _ledger_rollback(cur, season)
        cur.execute("DELETE FROM teams WHERE id = %s", (tid,))
        conn.commit()
    # renamed column -> unreadable ledger returns None and caller's cursor stays usable
    with psycopg.connect(DSN, autocommit=True) as conn, conn.cursor() as cur:
        cur.execute("ALTER TABLE quote_ledger_quotes RENAME COLUMN topic TO topic_mu_tmp")
    try:
        with psycopg.connect(DSN) as conn, conn.cursor() as cur:
            assert ql.ledger_entries_for_gate(cur, 2087, 9) is None
            assert ql.fetch_ledger_quotes(cur, season=2087) is None
            cur.execute("SELECT 1")
            assert cur.fetchone() == (1,)
            conn.rollback()
    finally:
        with psycopg.connect(DSN, autocommit=True) as conn, conn.cursor() as cur:
            cur.execute("ALTER TABLE quote_ledger_quotes RENAME COLUMN topic_mu_tmp TO topic")


@_SCRATCH_SKIP
def test_scratch_pg_l1_and_nul_scrubbing_persist_no_rejected_model_text():
    import psycopg
    _ensure_scratch_schema()
    season = 2086
    with psycopg.connect(DSN) as conn, conn.cursor() as cur:
        _cleanup_test_season(cur, season, ('L1Reject Name',))
        conn.commit()
        tid, abbr = _new_team(cur, "L1Reject", "L1A")
        sp = {"speaker_type": "player", "speaker_id": 1, "person_key": "player:1",
              "speaker_name": "Frank Reject", "team_id": tid, "team_abbr": abbr}
        bad = {"team_abbr": abbr, "season": season, "week": 9, "speaker": sp,
               "topic": "Vontavious Secretname quit",
               "quote_text": "Vontavious Secretname scored 77 points on us.",
               "validation_status": "rejected",
               "validation": {"issue_kinds": ["unsupported_name", "unsupported_number"],
                              "issue_counts": {"unsupported_name": 1, "unsupported_number": 1},
                              "attempts": 1},
               "facts_packet_hash": "h", "source_fact_ids": []}
        st = ql.store_card(cur, bad)
        assert st["card_id"] and st["quotes"] == 0
        # direct NUL in otherwise valid/nul-bearing fields is stripped before storage
        nul = {"team_abbr": abbr, "season": season, "week": 8, "speaker": {**sp, "speaker_id": 2,
               "person_key": "player:2", "speaker_name": "Nul\u0000 Player"},
               "topic": "clean\u0000topic", "quote_text": "Clean\u0000 quote text here.",
               "validation_status": "validated", "validation": {"note": "x\u0000y"},
               "facts_packet_hash": "h", "source_fact_ids": ["team:1\u0000"]}
        st2 = ql.store_card(cur, nul)
        assert st2["card_id"] and st2["quotes"] == 1
        conn.commit()
        cur.execute("SELECT row_to_json(c)::text FROM quote_ledger_cards c WHERE season = %s", (season,))
        cards = "\n".join(r[0] for r in cur.fetchall())
        cur.execute("SELECT row_to_json(q)::text FROM quote_ledger_quotes q WHERE season = %s", (season,))
        quotes = "\n".join(r[0] for r in cur.fetchall())
        blob = cards + "\n" + quotes
        for secret in ("Vontavious", "77 points", "\u0000", "x\\u0000y"):
            assert secret not in blob
        assert "clean" in cards and "Clean" in quotes
        _ledger_rollback(cur, season)
        cur.execute("DELETE FROM teams WHERE id = %s", (tid,))
        conn.commit()


@_SCRATCH_SKIP
def test_scratch_pg_l5c_on_demand_retries_a_rejected_card():
    import psycopg
    _ensure_scratch_schema()
    season = 2085
    with psycopg.connect(DSN) as conn, conn.cursor() as cur:
        _cleanup_test_season(cur, season, ('L5cRetry Name',))
        conn.commit()
        tid, abbr = _new_team(cur, "L5cRetry", "L5A")
        player = {"fact_id": "player:97001", "player_id": 97001, "name": "Retry Player",
                  "position": "QB", "team_id": tid, "team": "L5cRetry Name"}
        packet = {"packet_version": 1, "season": season, "week": 3, "recap_week": 2,
                  "teams": [{"fact_id": f"team:{tid}", "team_id": tid, "team": "L5cRetry Name",
                             "full_name": "L5cRetry Name", "city": "L5cRetry", "nickname": "L5cRetry",
                             "abbr": abbr, "conference": "AFC", "division": "AFC East", "record": "0-0"}],
                  "coaches": [], "players": [player], "recap_games": [], "preview_games": [],
                  "standings": [], "player_lines": [], "defense_lines": [], "injuries": [], "moves": [],
                  "trades": [], "rumors": [], "player_statements": [], "press": [], "topics": [],
                  "draft_movers": {},
                  "fact_ids": sorted(od._collect_fact_ids({"teams": [{"fact_id": f"team:{tid}",
                                                                     "team_id": tid}], "players": [player]}))}
        conn.commit()
        calls = []

        def bad_llm(prompt, label):
            calls.append("bad")
            return json.dumps({"quote_text": "We scored 99 points and nobody could stop us.",
                               "topic": "offense", "source_fact_ids": [f"team:{tid}"]})

        cfg = {"enabled": True, "max_workers": 1, "cards_per_team_min": 1, "cards_per_team_max": 1,
               "max_attempts": 1}
        first = qd.run_quote_ledger_week(DSN, season, 3, llm_fn=bad_llm, facts_packet=packet, log=None,
                                         config=cfg)
        assert first["cards"] == 1 and first["quotes"] == 0 and len(calls) == 1
        replay = qd.run_quote_ledger_week(DSN, season, 3, llm_fn=bad_llm, facts_packet=packet, log=None,
                                          config=cfg)
        assert replay["status"] == "published" and len(calls) == 1      # normal rerun still skips existing

        def good_llm(prompt, label):
            calls.append("good")
            return json.dumps({"quote_text": "We have to play better on offense this week.",
                               "topic": "offense", "source_fact_ids": [f"team:{tid}"]})
        retry = qd.run_quote_ledger_week(DSN, season, 3, llm_fn=good_llm, facts_packet=packet, log=None,
                                         config=cfg, on_demand=True)
        assert len(calls) == 2 and retry["cards"] == 1 and retry["quotes"] == 1
        cur.execute("SELECT validation_status FROM quote_ledger_cards WHERE season = %s", (season,))
        assert cur.fetchone()[0] == "validated"
        assert len(ql.fetch_ledger_quotes(cur, season=season)) == 1
        _ledger_rollback(cur, season)
        cur.execute("DELETE FROM teams WHERE id = %s", (tid,))
        conn.commit()


@_SCRATCH_SKIP
def test_scratch_pg_h2_unledgered_social_post_is_never_saved_to_news_feed():
    import psycopg
    from newsroom import social_publish as sp
    _ensure_scratch_schema()
    season, week = 2084, 9
    ledger = [{"quote_id": 1, "speaker": "Bryce Young", "text": "We are going to win the division.",
               "source_kind": "quote_card", "week": 8}]
    a = {"agent_id": "h2_agent", "kind": "BEAT", "handle": "@h2", "archetype": "LOCAL_BEAT_REPORTER",
         "subject": {"type": "team", "id": 1, "label": "H2 Team"}}
    bad_post, _ = social_writer._finish(
        json.dumps({"text": 'Bryce Young said, "I am demanding a trade tomorrow morning."'}),
        a, [], False, False, None, False, ledger_quotes=ledger, ledger_only=True)
    good_post, _ = social_writer._finish(
        json.dumps({"text": 'Bryce Young said, "We are going to win the division."'}),
        a, [], False, False, None, False, ledger_quotes=ledger, ledger_only=True)
    assert sp.publishable(bad_post) is False and sp.publishable(good_post) is True
    ctx = {"season": season, "week": week, "teams": {1: {"name": "H2 Team", "city": "H2City",
            "popularity": 50, "division": "AFC East"}}, "players": {}, "games": {},
           "recap_games": [], "preview_games": [], "player_lines": []}

    class _W:
        max_workers = 1
        accounts = {"h2_agent": {"handle": "@h2", "display_name": "H2", "archetype": "LOCAL_BEAT_REPORTER"}}
        def __init__(self, post): self.post = post
        def write(self, to_write): return [self.post for _ in to_write]
    with psycopg.connect(DSN) as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM news_feed WHERE season = %s AND week = %s", (season, week))
        conn.commit()
        try:
            saved, failed, _ = sp._publish(conn, cur, ctx, [a], _W(bad_post), {"h2_agent": 1000},
                                           sp.load_config(), "Agent Wire", None, lambda *x: None)
            assert saved == [] and failed == 1
            cur.execute("SELECT count(*) FROM news_feed WHERE season = %s AND week = %s", (season, week))
            assert cur.fetchone()[0] == 0
            saved2, failed2, _ = sp._publish(conn, cur, ctx, [a], _W(good_post), {"h2_agent": 1000},
                                             sp.load_config(), "Agent Wire", None, lambda *x: None)
            assert len(saved2) == 1 and failed2 == 0
            cur.execute("SELECT count(*) FROM news_feed WHERE season = %s AND week = %s", (season, week))
            assert cur.fetchone()[0] == 1
        finally:
            cur.execute("DELETE FROM news_feed WHERE season = %s AND week = %s", (season, week))
            conn.commit()


@_SCRATCH_SKIP
def test_scratch_pg_non_closed_presser_is_not_synced_until_closed():
    """M-5800 test gap: a non-CLOSED presser's on-record answer never enters the ledger."""
    import psycopg
    _ensure_scratch_schema()
    season = 2078
    with psycopg.connect(DSN) as conn, conn.cursor() as cur:
        _cleanup_test_season(cur, season, ('NonClosed Name',))
        conn.commit()
        tid, _abbr = _new_team(cur, "NonClosed", "NC1")
        cid, _gid, _tids = _presser(
            cur, tid, tid, season, 4,
            [("SUBJECT", "ANSWER", "We will not be quoted while live.", True)],
            status="LIVE", name="Coach Live")
        conn.commit()
        try:
            sync = ql.sync_press_transcripts(cur, season=season)
            assert sync["inserted"] == 0 and sync["retired"] == 0
            assert ql.fetch_ledger_quotes(cur, season=season) == []
            cur.execute("UPDATE press_conferences SET status = 'CLOSED' WHERE id = %s", (cid,))
            sync2 = ql.sync_press_transcripts(cur, season=season)
            assert sync2["inserted"] == 1
            assert [r["text"] for r in ql.fetch_ledger_quotes(cur, season=season)] == [
                "We will not be quoted while live."]
            cur.execute("UPDATE press_conferences SET status = 'REVIEW' WHERE id = %s", (cid,))
            sync3 = ql.sync_press_transcripts(cur, season=season)
            assert sync3["retired"] == 1
            assert ql.fetch_ledger_quotes(cur, season=season) == []
        finally:
            _cleanup_test_season(cur, season, ('NonClosed Name',))
            conn.commit()


@_SCRATCH_SKIP
def test_scratch_pg_d59_sync_gm_rationale_and_player_statement_sources():
    """D59: executed GM trade rationales and public player statements are canonical ledger sources."""
    import psycopg
    _ensure_scratch_schema()
    season = 2077
    pid = 97001
    with psycopg.connect(DSN) as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM agent_loop_decisions WHERE season = %s", (season,))
        cur.execute("DELETE FROM gm_trade_proposals WHERE season = %s", (season,))
        cur.execute("DELETE FROM gm_profiles WHERE team_id IN "
                    "(SELECT id FROM teams WHERE name = ANY(%s))",
                    (['D59Source Name', 'D59Other Name'],))
        _cleanup_test_season(cur, season, ('D59Source Name', 'D59Other Name'))
        conn.commit()
        tid, abbr = _new_team(cur, "D59Source", "DS1")
        tid2, abbr2 = _new_team(cur, "D59Other", "DS2")
        for team_id, gm in ((tid, "Silas Jessup"), (tid2, "Vera Greer")):
            cur.execute("INSERT INTO gm_profiles(team_id, gm_name, start_season, risk_appetite, "
                        "aggressiveness, pick_affinity, youth_bias, seed) "
                        "VALUES (%s, %s, %s, 0.5, 0.5, 1.0, 0.0, 'seed')", (team_id, gm, season - 1))
        cur.execute("INSERT INTO gm_trade_proposals(season, week, team_a_id, team_b_id, rationale_a, "
                    "rationale_b, status, deal_hash) VALUES (%s, 3, %s, %s, %s, %s, 'EXECUTED', %s)",
                    (season, tid, tid2,
                     "Silas Jessup: We needed an edge rusher and he fits our timeline.",
                     "We like the return and the pick fits our rebuild.", "deal-d59"))
        cur.execute("INSERT INTO agent_loop_decisions(league_id, season, tick, kind, subject_key, options, "
                    "policy_key, chosen_key, choice_source, text, visibility, facts) "
                    "VALUES (0, %s, 3, 'LEAK', %s, '[]'::jsonb, 'LEAK_AND_COUNTER', 'LEAK_AND_COUNTER', "
                    "'POLICY', %s, 'public', %s::jsonb)",
                    (season, f"player:{pid}:leak",
                     "I want a new deal done here and I have made my ask.",
                     json.dumps({"player_id": pid, "player": "Dana Rivers", "position": "QB",
                                 "team": "D59Source Name"})))
        conn.commit()
        try:
            gs = ql.sync_gm_trade_rationales(cur, season=season, before_week=5)
            ps = ql.sync_player_statements(cur, season=season)
            assert gs["inserted"] == 2, gs
            assert ps["inserted"] == 1, ps
            rows = ql.fetch_ledger_quotes(cur, season=season)
            gm_rows = [r for r in rows if r["source_kind"] == "gm_trade_rationale"]
            assert {r["speaker_name"] for r in gm_rows} == {"Silas Jessup", "Vera Greer"}
            silas = next(r for r in gm_rows if r["speaker_name"] == "Silas Jessup")
            assert silas["text"] == "We needed an edge rusher and he fits our timeline."
            assert silas["team_id"] == tid and silas["event"] == "trade_rationale"
            assert silas["voiced_safe"] is True and silas["source_ref"].startswith("trade:")
            player_row = next(r for r in rows if r["source_kind"] == "player_statement")
            assert player_row["speaker_name"] == "Dana Rivers"
            assert player_row["person_key"] == f"player:{pid}" and player_row["team_abbr"] == abbr
            assert player_row["voiced_safe"] is True and player_row["event"] == "player_statement"
            gate = ql.ledger_entries_for_gate(cur, season, 5)
            assert {g["source_kind"] for g in gate} == {"gm_trade_rationale", "player_statement"}
            art = ('Silas Jessup said, "We needed an edge rusher and he fits our timeline." '
                   'Dana Rivers said, "I want a new deal done here and I have made my ask."')
            ev = json.dumps({"team": "D59Source Name", "players": [
                {"name": "Dana Rivers", "position": "QB", "team": "D59Source Name"}]})
            res = groundedness.analyze(art, ev, ledger_quotes=gate, ledger_only=True)
            assert res["issues"] == [], res["issues"]
            assert all(q["provenance"] == "ledger" and q["voiced_safe"] for q in res["quotes"])
            replay_g = ql.sync_gm_trade_rationales(cur, season=season, before_week=5)
            replay_p = ql.sync_player_statements(cur, season=season)
            assert replay_g["inserted"] == 0 and replay_g["skipped"] == 2
            assert replay_p["inserted"] == 0 and replay_p["skipped"] == 1
            cur.execute("UPDATE gm_trade_proposals SET rationale_b = %s WHERE deal_hash = 'deal-d59'",
                        ("We like the return and the pick fits our rebuild better now.",))
            changed = ql.sync_gm_trade_rationales(cur, season=season, before_week=5)
            assert changed["superseded"] == 1 and changed["inserted"] == 1
            cur.execute("DELETE FROM agent_loop_decisions WHERE season = %s", (season,))
            retired = ql.sync_player_statements(cur, season=season)
            assert retired["retired"] == 1
        finally:
            cur.execute("DELETE FROM agent_loop_decisions WHERE season = %s", (season,))
            cur.execute("DELETE FROM gm_trade_proposals WHERE season = %s", (season,))
            cur.execute("DELETE FROM gm_profiles WHERE team_id IN (%s, %s)", (tid, tid2))
            _cleanup_test_season(cur, season, ('D59Source Name', 'D59Other Name'))
            conn.commit()


@_SCRATCH_SKIP
def test_scratch_pg_d59_one_prior_season_only_strong_recency_weighting(monkeypatch):
    """D59: current season primary, one prior season allowed and weighted down, never older/future."""
    import psycopg
    _ensure_scratch_schema()
    season = 2076
    monkeypatch.setenv("DATABASE_URL", DSN)
    from newsroom import run_context as rc
    from db.db_handler import DatabaseHandler
    with psycopg.connect(DSN) as conn, conn.cursor() as cur:
        _cleanup_test_season(cur, season, ('D59Weight Name',))
        cur.execute("DELETE FROM quote_ledger_quotes WHERE season IN (%s, %s, %s, %s)",
                    (season - 2, season - 1, season, season + 1))
        cur.execute("DELETE FROM quote_ledger_cards WHERE season IN (%s, %s, %s, %s)",
                    (season - 2, season - 1, season, season + 1))
        conn.commit()
        tid, abbr = _new_team(cur, "D59Weight", "DW1")
        for season_i, week, speaker, text in (
                (season - 2, 2, "Old Speaker", "Old season quote is not quotable now."),
                (season - 1, 20, "Prior Speaker", "Prior season quote remains quotable once."),
                (season, 3, "Current Speaker", "Current season quote is primary."),
                (season + 1, 1, "Future Speaker", "Future season quote is never visible.")):
            sp = {"speaker_type": "player", "speaker_id": week, "person_key": f"player:{season_i}",
                  "speaker_name": speaker, "team_id": tid, "team_abbr": abbr}
            st = ql.store_card(cur, {"team_id": tid, "team_abbr": abbr, "season": season_i, "week": week,
                                     "speaker": sp, "topic": "recency", "quote_text": text,
                                     "validation_status": "validated", "facts_packet_hash": "h",
                                     "source_fact_ids": []})
            assert st["quotes"] == 1
        conn.commit()
        try:
            gate = ql.ledger_entries_for_gate(cur, season, 5)
            assert [g["text"] for g in gate] == [
                "Current season quote is primary.", "Prior season quote remains quotable once."]
            assert gate[0]["recency_weight"] == 1.0 and gate[1]["recency_weight"] == ql.PRIOR_SEASON_WEIGHT
            block = ql.brief_block(cur, tid, season, 5, limit=8)
            assert [q["text"] for q in block["quotes"]] == [
                "Current season quote is primary.", "Prior season quote remains quotable once."]
            one = ql.brief_block(cur, tid, season, 5, limit=1)
            assert [q["text"] for q in one["quotes"]] == ["Current season quote is primary."]
            tok = rc.set_article_context(season, 5)
            try:
                out = json.loads(ql.get_quotes(abbr, season=season, week=5))
                assert [q["text"] for q in out["quotes"]] == [
                    "Current season quote is primary.", "Prior season quote remains quotable once."]
                assert "Old season quote" not in json.dumps(out)
                assert "Future season quote" not in json.dumps(out)
            finally:
                rc.reset_article_context(tok)
            # prior-season quote passes the strict gate verbatim for its attributed speaker
            res = groundedness.analyze('Prior Speaker said, "Prior season quote remains quotable once."',
                                       "{}", ledger_quotes=gate, ledger_only=True)
            assert res["issues"] == [] and res["quotes"][0]["voiced_safe"] is True
            old = groundedness.analyze('Old Speaker said, "Old season quote is not quotable now."',
                                       "{}", ledger_quotes=gate, ledger_only=True)
            assert old["issues"][0]["check"] == "named_quote_ledger"
        finally:
            cur.execute("DELETE FROM quote_ledger_quotes WHERE season IN (%s, %s, %s, %s)",
                        (season - 2, season - 1, season, season + 1))
            cur.execute("DELETE FROM quote_ledger_cards WHERE season IN (%s, %s, %s, %s)",
                        (season - 2, season - 1, season, season + 1))
            cur.execute("DELETE FROM teams WHERE id = %s", (tid,))
            conn.commit()
