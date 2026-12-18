"""Offline tests for the separate weekly opinion desk (JR D53, newsroom/opinion_desk.py; PROJECT_SPEC §7.7b).

No database, no model call: mocked LLM client callables, fake cursors/connections and synthetic packets.

Run: .venv/bin/python -m pytest -q tests/test_opinion_desk.py
"""
import hashlib
import json
import pathlib
from unittest import mock

import pytest

from newsroom import agent_memory, opinion_desk as od, relationships
from tests.test_social_desk import league

ROOT = pathlib.Path(__file__).resolve().parents[1]


def augmented_ctx(week=9):
    ctx = league(week=week)
    ctx["coaches"] = [{"id": 501, "name": "Dave Canales", "team_id": 1}]
    ctx["injuries"] = [{
        "team_id": 1, "player_name": "Player 1QB", "position": "QB", "overall_rating": 95, "popularity": 88.0,
        "injury_type": "Hamstring", "duration": "2 weeks", "weeks_remaining": 2, "is_ir": False,
        "is_starter": True, "is_key_injury": True, "is_starting_qb": True,
    }]
    ctx["moves"] = [{
        "id": 9, "type": "RELEASED", "week": 8, "team_id": 2, "player_id": 21, "player_name": "Player 2HB",
        "position": "HB", "line": "Team2 released HB Player 2HB", "notable": True, "rank_score": 1.0,
        "dead_money": 0, "seasons_with_team": 2,
    }]
    ctx["trades"] = [{
        "id": 7, "week": 8, "teams": [1, 3],
        "line": "Team1 traded WR Player 3WR to Team3 for a 2027 fourth-round pick.",
        "players": ["Player 3WR"], "gm_said": {},
    }]
    ctx["rumors"] = [{
        "id": 8, "week": 8, "teams": [4, 5],
        "line": "Team4 and Team5 have talked about a trade involving a pick.", "outcome": "open",
    }]
    ctx["press_excerpts"] = [{
        "fact_id": "press:1", "conference_id": 1, "team_id": 1, "week": 8, "subject_type": "coach",
        "subject": "Dave Canales", "opening": "We have to play better.",
        "exchanges": [{"question": "Coach?", "answer": "We own it. We have to play better."}],
    }]
    return ctx


@pytest.fixture()
def base_packet():
    return od.packet_from_context(augmented_ctx())


def account(agent_id="acct_1", archetype="DIE_HARD_FAN", team_id=1, person_key=None):
    return {"agent_id": agent_id, "archetype": archetype, "team_id": team_id, "handle": f"@{agent_id}",
            "display_name": agent_id, "persistent_memory": "I am a fan.", "person_key": person_key or agent_id}


def cfg(**overrides):
    base = {"takes_per_account": 2, "min_takes": 1, "max_attempts": 1, "max_workers": 1, "cliche_phrases": [],
            "season_call_weeks": [1, 9, 8], "season_call_role_caps": {"pundit": 2, "former": 2, "stats": 2,
                                                                     "insider": 2, "default": 1},
            "season_call_diversity_share": 0.25, "pick_enabled": True, "llm_verifier": False,
            "similarity_threshold": 0.55, "relationship_max_subjects": 2, "relationship_weekly_delta_cap": 0.04,
            "model": "glm-5.3-flash"}
    base.update(overrides)
    return base


def card_json(takes):
    return json.dumps({"takes": takes, "pick": None, "calls": [], "about": []})


def take(text, stype="team", sid=1, lean=1, **extra):
    return {"text": text, "subject_type": stype, "subject_id": sid, "lean": lean, "confidence": "medium",
            "source_fact_ids": extra.pop("source_fact_ids", []), **extra}


# ------------------------------------------------------------------------------------------- feature flag ---

def test_feature_flag_default_off_and_env_override(monkeypatch):
    monkeypatch.delenv("MU_OPINION_DESK_ENABLED", raising=False)
    assert od.load_config()["enabled"] is False
    assert od.enabled() is False
    assert od.enabled(env="1") is True
    assert od.enabled({"enabled": True}, env="0") is False
    assert od.enabled({"enabled": False}, env="true") is True


def test_disabled_week_touches_no_database_or_model(monkeypatch):
    monkeypatch.delenv("MU_OPINION_DESK_ENABLED", raising=False)
    with mock.patch("psycopg.connect", side_effect=AssertionError("no connect when disabled")):
        res = od.run_opinion_desk_week("dsn", 2026, 5, config={"enabled": False})
    assert res == {"status": "disabled", "season": 2026, "week": 5}


# ------------------------------------------------------------------------------------------------ packet ---

def test_packet_is_as_of_week_frozen_and_has_no_ratings_or_internal_metrics(base_packet):
    text = json.dumps(base_packet, default=str).lower()
    for bad in ("overall_rating", "popularity", "ovr", "madden", "excitement_index", "team_ovr"):
        assert bad not in text
    assert base_packet["season"] == 2035 and base_packet["week"] == 9 and base_packet["recap_week"] == 8
    # only recap games (week 8) and preview games (week 9), never a later/future score
    assert all(g["week"] == 8 for g in base_packet["recap_games"])
    assert all(g["week"] == 9 for g in base_packet["preview_games"])
    assert all("away_score" not in g for g in base_packet["preview_games"])
    assert base_packet["fact_ids"]
    assert base_packet["trades"][0]["status"] == "executed"
    assert base_packet["rumors"][0]["status"] == "rumor"
    assert base_packet["press"][0]["subject"] == "Dave Canales"


def test_packet_hash_and_account_team_slice_are_deterministic(base_packet):
    p1 = od.packet_from_context(augmented_ctx())
    p2 = od.packet_from_context(augmented_ctx())
    assert od.canonical_json(p1) == od.canonical_json(p2)
    assert od.packet_hash(p1) == od.packet_hash(p2)
    acct = account(team_id=1)
    ap = od.account_facts_packet(p1, acct)
    assert ap["your_team"]["team_id"] == 1
    assert ap["your_team"]["press"][0]["conference_id"] == 1
    assert ap["your_team"]["trades"][0]["trade_id"] == 7
    assert od.packet_hash(ap) != od.packet_hash(p1)
    neutral = od.account_facts_packet(p1, account(team_id=None))
    assert "your_team" not in neutral


def test_prompt_contract_carries_persona_memory_packet_and_private_rules(base_packet):
    ap = od.account_facts_packet(base_packet, account())
    system, prompt = od.build_opinion_prompt(account(), "You are a die-hard fan.", "Week 8: prior stance",
                                             "You dislike Team2.", ap, season_call_phase="midseason", config=cfg())
    assert "You are a die-hard fan." in system and "persona" in system.lower()
    assert "prior opinions, not evidence" in prompt.lower() or "opinions, not evidence" in prompt.lower()
    assert "at most 280" in system and "Madden" in system and "transcript-only" in system
    assert "private ledger opinions" in system and "not public posts" in system
    assert '"takes"' in prompt and '"pick"' in prompt and '"calls"' in prompt and '"about"' in prompt
    assert "Dave Canales" in prompt and "game:113" in prompt


# ---------------------------------------------------------------------------------------------- validation ---

def test_valid_hedged_and_specific_takes_pass_with_provenance(base_packet):
    ap = od.account_facts_packet(base_packet, account())
    game_id = base_packet["recap_games"][0]["game_id"]
    raw = card_json([
        take("Honestly the City1 Team1 look like a real contender to me.", "team", 1, 1, source_fact_ids=[f"game:{game_id}"]),
        take("Player 1QB threw for 250 yards and 2 TDs, and I buy the hype.", "player", 10, 1),
    ])
    res = od.validate_card(raw, account(), ap, prior_takes=[], corpus=[], config=cfg())
    assert res["validation_status"] == "validated"
    assert res["issues"] == []
    assert [t["ordinal"] for t in res["card"]["takes"]] == [1, 2]
    assert res["card"]["takes"][0]["source_fact_ids"] == [f"game:{game_id}"]
    assert res["card"]["takes"][0]["subject_name"] == "City1 Team1"
    assert res["voiced_safe"] is True


def test_wrong_numbers_names_positions_and_forbidden_content_rejected(base_packet):
    ap = od.account_facts_packet(base_packet, account())
    cases = [
        (take("Player 1QB threw for 999 yards and 7 TDs.", "player", 10, 1), "unsupported_number"),
        (take("The City1 Team1 are 99-0 and clearly the best ever.", "team", 1, 1), "unsupported_number"),
        (take("The City1 Team1 should sign Mystery Player.", "team", 1, 1), "unsupported_name"),
        (take("Player 1QB is a WR now apparently.", "player", 10, 1), "unsupported_position"),
        (take("A 95 OVR machine straight out of Madden.", "team", 1, 1), "forbidden_content"),
        (take("Player 1QB has an AC Joint injury and is out 9 weeks.", "player", 10, 1), "unsupported_status"),
    ]
    for item, kind in cases:
        res = od.validate_card(card_json([item]), account(), ap, prior_takes=[], corpus=[], config=cfg())
        assert res["validation_status"] == "empty", item["text"]
        assert res["card"]["takes"] == []
        assert any(i["kind"] == kind or (kind == "unsupported_status" and i["kind"] in
                                         ("unsupported_number", "unsupported_status", "unsupported_name"))
                   for i in res["issues"]), (item["text"], res["issues"])


def test_quotes_follow_t13_coach_transcript_rule_and_voiced_safe(base_packet):
    ap = od.account_facts_packet(base_packet, account())
    coach_ok = od.validate_card(card_json([
        take('Dave Canales said, "We own it. We have to play better."', "team", 1, 1)
    ]), account(), ap, prior_takes=[], corpus=[], config=cfg())
    assert coach_ok["validation_status"] == "validated" and coach_ok["issues"] == []
    assert coach_ok["card"]["takes"][0]["voiced_safe"] is True

    coach_bad = od.validate_card(card_json([
        take('Dave Canales said, "We will score fifty points tonight."', "team", 1, 1)
    ]), account(), ap, prior_takes=[], corpus=[], config=cfg())
    assert coach_bad["validation_status"] == "empty"
    assert any(i["kind"] == "head_coach_quote" for i in coach_bad["issues"])

    named = od.validate_card(card_json([
        take('Player 1QB said, "We are winning it all this year."', "player", 10, 1)
    ]), account(), ap, prior_takes=[], corpus=[], config=cfg())
    assert named["validation_status"] == "validated"
    assert named["card"]["takes"][0]["voiced_safe"] is False
    assert named["voiced_safe"] is False


def test_transactions_rumors_and_status_grounded_in_packet(base_packet):
    ap = od.account_facts_packet(base_packet, account())
    # executed trade can be asserted
    ok = od.validate_card(card_json([
        take("The City1 Team1 traded for a 2027 fourth-round pick, and I love it.", "team", 1, 1)
    ]), account(), ap, prior_takes=[], corpus=[], config=cfg())
    assert ok["validation_status"] == "validated", ok["issues"]
    # rumor worded as a done deal is rejected
    bad = od.validate_card(card_json([
        take("The City4 Team4 traded for the City5 Team5 player in a done deal.", "team", 4, 1)
    ]), account(team_id=4), ap, prior_takes=[], corpus=[], config=cfg())
    assert bad["validation_status"] == "empty"
    assert any(i["kind"] in ("rumor_as_done_deal", "unsupported_transaction") for i in bad["issues"])
    # supported injury status passes; invented status fails
    inj = od.validate_card(card_json([
        take("Player 1QB has a Hamstring injury and is out 2 weeks.", "player", 10, 1)
    ]), account(), ap, prior_takes=[], corpus=[], config=cfg())
    assert inj["validation_status"] == "validated", inj["issues"]
    bad_status = od.validate_card(card_json([
        take("Player 1QB is on IR with a broken leg.", "player", 10, 1)
    ]), account(), ap, prior_takes=[], corpus=[], config=cfg())
    assert bad_status["validation_status"] == "empty"


def test_pick_validation_winner_score_and_preview_only(base_packet):
    ap = od.account_facts_packet(base_packet, account())
    g = base_packet["preview_games"][0]
    gid, away, home = g["game_id"], g["away_team_id"], g["home_team_id"]
    raw = json.dumps({"takes": [take("I like the home side this week.", "team", home, 1)], "pick": {
        "game_id": gid, "winner_team_id": home, "confidence": "lock", "score": "28-24"}})
    res = od.validate_card(raw, account(), ap, prior_takes=[], corpus=[], config=cfg())
    assert res["validation_status"] == "validated"
    pick = res["card"]["pick"]
    assert (pick["game_id"], pick["winner_team_id"], pick["pick_type"], pick["label"]) == (gid, home, "SCORE", "lock")
    assert pick["winner_score"] == 28 and pick["loser_score"] == 24
    # winner-loser score is converted to away/home columns (team_a is away in agent_predictions)
    assert (pick["score_a"], pick["score_b"]) == (24, 28) if home != away else True
    bads = [
        {"game_id": gid, "winner_team_id": 999, "confidence": "lean"},
        {"game_id": gid, "winner_team_id": home, "confidence": "lean", "score": "24-28"},
        {"game_id": 999999, "winner_team_id": home, "confidence": "lean"},
        {"game_id": gid, "winner_team_id": home, "confidence": "certain"},
    ]
    for pick in bads:
        raw = json.dumps({"takes": [take("I like the home side this week.", "team", home, 1)], "pick": pick})
        res = od.validate_card(raw, account(), ap, prior_takes=[], corpus=[], config=cfg())
        assert res["card"]["pick"] is None
        assert any(i["kind"] == "invalid_pick" for i in res["issues"]), pick


def test_season_calls_window_role_caps_subject_and_diversity(base_packet):
    ap = od.account_facts_packet(base_packet, account())
    calls = [{"call_type": "MVP", "subject_type": "player", "subject_id": 10, "detail": "best QB"},
             {"call_type": "OPOY", "subject_type": "player", "subject_id": 12, "detail": "best WR"}]
    raw = json.dumps({"takes": [take("I have my midseason awards balloting ready.", "team", 1, 0)],
                      "calls": calls, "about": []})
    # outside the call windows: calls are dropped, never stored
    out_window = od.validate_card(raw, account(), ap, prior_takes=[], corpus=[], config=cfg(), season_call_phase=None)
    assert out_window["card"]["calls"] == []
    # in window: fan role cap 1 keeps the first call
    fan = od.validate_card(raw, account(archetype="DIE_HARD_FAN"), ap, prior_takes=[], corpus=[], config=cfg(),
                           season_call_phase="midseason")
    assert len(fan["card"]["calls"]) == 1 and fan["card"]["calls"][0]["call_type"] == "MVP"
    assert fan["card"]["calls"][0]["subject_id"] == 10
    # pundit role cap 2 keeps both
    pundit = od.validate_card(raw, account(archetype="STEPHEN_A"), ap, prior_takes=[], corpus=[], config=cfg(),
                              season_call_phase="midseason")
    assert [c["call_type"] for c in pundit["card"]["calls"]] == ["MVP", "OPOY"]
    # unresolved call subject rejected
    bad = json.loads(raw)
    bad["calls"] = [{"call_type": "MVP", "subject_type": "player", "subject_id": 999, "detail": "nobody"}]
    res = od.validate_card(json.dumps(bad), account(archetype="STEPHEN_A"), ap, prior_takes=[], corpus=[], config=cfg(),
                           season_call_phase="preseason")
    assert res["card"]["calls"] == []
    assert any(i["kind"] == "invalid_call" for i in res["issues"])
    # cross-account diversity: same call type+subject capped at ceil(callers * share)
    records = [{"card": {"agent_id": f"a{i}", "calls": [{"call_type": "MVP", "subject_type": "player", "subject_id": 10}]}}
               for i in range(4)]
    dropped = od.apply_call_diversity(records, cfg(season_call_diversity_share=0.25))
    kept = sum(len(r["card"]["calls"]) for r in records)
    assert dropped == 3 and kept == 1


def test_about_resolution_and_lean_clamp(base_packet):
    ap = od.account_facts_packet(base_packet, account())
    raw = json.dumps({"takes": [take("The City1 Team1 are my team and I love them.", "team", 1, 1)],
                      "about": [{"type": "team", "id": 1, "lean": 2, "name": "City1 Team1"},
                                {"type": "player", "id": 999, "lean": 1},
                                {"type": "owner", "id": 1, "lean": 1}]})
    res = od.validate_card(raw, account(), ap, prior_takes=[], corpus=[], config=cfg())
    assert res["card"]["about"] == [{"type": "team", "id": 1, "name": "City1 Team1", "lean": 1}]


def test_source_fact_ids_unknown_rejected_and_known_accepted(base_packet):
    ap = od.account_facts_packet(base_packet, account())
    good = od.validate_card(card_json([take("I like the City1 Team1 this week.", "team", 1, 0,
                                            source_fact_ids=[base_packet["fact_ids"][0]])]),
                            account(), ap, prior_takes=[], corpus=[], config=cfg())
    assert good["validation_status"] == "validated"
    assert good["card"]["takes"][0]["source_fact_ids"] == [base_packet["fact_ids"][0]]
    bad = od.validate_card(card_json([take("I like the City1 Team1 this week.", "team", 1, 0,
                                           source_fact_ids=["game:999999"])]),
                           account(), ap, prior_takes=[], corpus=[], config=cfg())
    assert bad["validation_status"] == "empty"
    assert any(i["kind"] == "unsupported_fact_id" for i in bad["issues"])


def test_dedup_echo_cliche_length_and_take_count(base_packet):
    ap = od.account_facts_packet(base_packet, account())
    text = "I think the City1 Team1 are a real problem for everyone in the conference."
    first = od.validate_card(card_json([take(text, "team", 1, 1)]), account(), ap, prior_takes=[], corpus=[],
                             config=cfg())
    assert first["validation_status"] == "validated"
    # cross-account echo: same wording against this week's corpus rejected
    echo = od.validate_card(card_json([take(text, "team", 1, 1)]), account("acct_2"), ap, prior_takes=[],
                            corpus=[text], config=cfg())
    assert echo["validation_status"] == "empty" and any(i["kind"] == "too_similar" for i in echo["issues"])
    own_prior = [{"id": 7, "subject_type": "team", "subject_id": 1, "subject_name": "City1 Team1", "lean": 1,
                  "week": 7, "text": "I think the City1 Team1 are a real problem for everyone in the conference."}]
    again = od.validate_card(card_json([take(text, "team", 1, 1)]), account(), ap, prior_takes=own_prior,
                             corpus=[], config=cfg())
    assert again["validation_status"] == "empty" and any(i["kind"] == "too_similar" for i in again["issues"])
    cliche = od.validate_card(card_json([take("The City1 Team1 are pure cardio on defense.", "team", 1, 1)]),
                              account(), ap, prior_takes=[], corpus=[], config=cfg(cliche_phrases=["pure cardio"]))
    assert cliche["validation_status"] == "empty" and any(i["kind"] == "cliche" for i in cliche["issues"])
    long_text = "The City1 Team1 are " + "really " * 50 + "good."
    lng = od.validate_card(card_json([take(long_text, "team", 1, 1)]), account(), ap, prior_takes=[], corpus=[],
                           config=cfg())
    assert lng["validation_status"] == "empty" and any(i["kind"] == "too_long" for i in lng["issues"])
    three = od.validate_card(card_json([
        take("I like the City1 Team1 offense right now.", "team", 1, 1),
        take("The City1 Team1 defense worries me a little.", "team", 1, 0),
        take("Player 1QB is my favorite to win the award.", "player", 10, 1),
    ]), account(), ap, prior_takes=[], corpus=[], config=cfg())
    assert len(three["card"]["takes"]) == 2
    assert any(i["kind"] == "too_many_takes" for i in three["issues"])


def test_change_of_mind_requires_note_and_supersedes(base_packet):
    ap = od.account_facts_packet(base_packet, account())
    prior = [{"id": 42, "subject_type": "team", "subject_id": 1, "subject_name": "City1 Team1", "lean": 1,
              "week": 8, "text": "I love the City1 Team1."}]
    text = "I was wrong about the City1 Team1; they are not real contenders."
    bad = od.validate_card(card_json([take(text, "team", 1, -1)]), account(), ap, prior_takes=prior, corpus=[],
                           config=cfg())
    assert bad["validation_status"] == "empty"
    assert any(i["kind"] == "unexplained_reversal" for i in bad["issues"])
    good = od.validate_card(card_json([take(text, "team", 1, -1, change_note="I had them too high.",
                                            supersedes=42)]),
                            account(), ap, prior_takes=prior, corpus=[], config=cfg())
    assert good["validation_status"] == "validated"
    assert good["card"]["takes"][0]["supersedes_id"] == 42
    assert good["card"]["takes"][0]["change_note"] == "I had them too high."


def test_invalid_json_and_optional_llm_verifier(base_packet):
    ap = od.account_facts_packet(base_packet, account())
    bad = od.validate_card("not json at all", account(), ap, prior_takes=[], corpus=[], config=cfg())
    assert bad["validation_status"] == "rejected" and bad["card"] is None
    assert bad["issues"][0]["kind"] == "invalid_json"
    raw = card_json([take("I like the City1 Team1 at home this week.", "team", 1, 1)])
    verified = od.validate_card(raw, account(), ap, prior_takes=[], corpus=[], config=cfg(),
                                verifier=lambda t: (False, "unsupported claim"))
    assert verified["validation_status"] == "empty"
    assert any(i["kind"] == "llm_verifier_rejected" for i in verified["issues"])
    # fail-open: a verifier exception does not drop the deterministically validated take
    fail_open = od.validate_card(raw, account(), ap, prior_takes=[], corpus=[], config=cfg(),
                                 verifier=lambda t: (_ for _ in ()).throw(RuntimeError("boom")))
    assert fail_open["validation_status"] == "validated"


# --------------------------------------------------------------------------------------------- orchestration ---

class FakeClient:
    """Offline mocked opinion client: one call per account prompt, deterministic valid card."""

    def __init__(self, base_packet, two_takes=False, calls=False, pick=True):
        self.base = base_packet
        self.two_takes = two_takes
        self.calls = calls
        self.pick = pick
        self.labels = []
        self.lock = __import__("threading").Lock()

    def __call__(self, prompt, label):
        with self.lock:
            self.labels.append(label)
            n = len(self.labels)
        aid = label.split()[-1]
        if "You verify one short opinion take" in prompt:
            return json.dumps({"ok": True, "reason": "ok"})
        token = "".join(chr(97 + (ord(c) % 26)) for c in f"x{aid}") + str(n).translate(str.maketrans("0123456789", "abcdefghij"))
        takes = [take(f"I think the City1 Team1 are real and the point {token} matters.", "team", 1, 1)]
        if self.two_takes:
            takes.append(take(f"Player 1QB gives the City1 Team1 a real edge {token} too.", "player", 10, 1))
        body = {"takes": takes, "pick": None, "calls": [], "about": []}
        if self.pick and self.base["preview_games"]:
            g = self.base["preview_games"][0]
            body["pick"] = {"game_id": g["game_id"], "winner_team_id": g["home_team_id"],
                            "confidence": "lean", "score": None}
        if self.calls and self.base["week"] == 9:
            body["calls"] = [{"call_type": "MVP", "subject_type": "player", "subject_id": 10, "detail": "best"}]
            body["about"] = [{"type": "team", "id": 1, "lean": 1}]
        return json.dumps(body)


def make_jobs(accounts, base_packet, prior=None, corpus=None):
    jobs = []
    corpus = corpus if corpus is not None else []
    for acct in accounts:
        ap = od.account_facts_packet(base_packet, acct)
        system, prompt = od.build_opinion_prompt(acct, "You are a writer.", "", "", ap, config=cfg())
        jobs.append({"account": acct, "system": system, "prompt": system + "\n\n" + prompt,
                     "packet": ap, "packet_obj": ap, "packet_hash": od.packet_hash(ap),
                     "prior_takes": (prior or {}).get(acct["agent_id"], []), "corpus": corpus})
    return jobs


def test_201_accounts_weekly_cadence_offline_mocked_client(base_packet):
    accounts = [account(f"acct_{i:03d}", archetype=["DIE_HARD_FAN", "STEPHEN_A", "LOCAL_BEAT_REPORTER"][i % 3],
                        team_id=(i % 32) + 1) for i in range(201)]
    jobs = make_jobs(accounts, base_packet)
    client = FakeClient(base_packet, pick=True)
    res = od.run_cards(jobs, client, season=2035, week=5, model="glm-5.3-flash",
                       config=cfg(similarity_threshold=1.0, max_workers=8))
    assert res["errors"] == []
    assert len(res["records"]) == 201
    assert res["stats"]["calls"] == 201 and len(client.labels) == 201
    assert all(r["validation_status"] == "validated" for r in res["records"])
    assert all(1 <= len(r["card"]["takes"]) <= 2 for r in res["records"])
    assert all(r["card"]["pick"] is not None for r in res["records"])
    assert all(r["facts_packet_hash"] == od.packet_hash(od.account_facts_packet(base_packet, a))
               for r, a in zip(res["records"], accounts))
    # private ledger: no public post API touched anywhere in the orchestration
    assert all(r["card"].get("public_posts", 0) == 0 for r in res["records"])


def test_retry_with_validator_feedback_then_partial_drop(base_packet):
    accounts = [account("acct_r", team_id=1)]
    jobs = make_jobs(accounts, base_packet)
    replies = [
        card_json([take("Player 1QB threw for 999 yards and 7 TDs.", "player", 10, 1)]),
        card_json([take("I like the City1 Team1 at home this week.", "team", 1, 1)]),
    ]
    prompts = []

    def llm(prompt, label):
        prompts.append(prompt)
        return replies.pop(0)

    res = od.run_cards(jobs, llm, season=2035, week=5, config=cfg(max_attempts=2, season_call_weeks=[1, 9, 8]))
    rec = res["records"][0]
    assert rec["attempts"] == 2
    assert rec["validation_status"] == "validated"
    assert len(rec["card"]["takes"]) == 1
    assert "REJECTED BY THE FACTS VALIDATOR" in prompts[1]
    assert "unsupported_number" in prompts[1]


def test_llm_verifier_default_off_and_when_on_adds_call(base_packet):
    accounts = [account("acct_v", team_id=1)]
    off = FakeClient(base_packet, pick=False)
    od.run_cards(make_jobs(accounts, base_packet), off, season=2035, week=5,
                 config=cfg(similarity_threshold=1.1, llm_verifier=False))
    assert len(off.labels) == 1
    on = FakeClient(base_packet, pick=False)
    od.run_cards(make_jobs(accounts, base_packet), on, season=2035, week=5,
                 config=cfg(similarity_threshold=1.1, llm_verifier=True))
    assert len(on.labels) == 2


# --------------------------------------------------------------------------------------------------- DB/run ---

class FakeCursor:
    def __init__(self, existing=()):
        self.existing = list(existing)
        self.sql = []
        self.params = []
        self._rows = []
        self._row = None
        self.card_id = 100

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        s = " ".join((sql or "").split())
        self.sql.append(s)
        self.params.append(params)
        self._rows, self._row = [], None
        if "to_regclass('public.opinion_desk_cards')" in s:
            self._row = (True,)
        elif s.startswith("SELECT agent_id FROM opinion_desk_cards"):
            self._rows = [(a,) for a in self.existing]
        elif "FROM opinion_desk_takes" in s and s.startswith("SELECT id, agent_id"):
            self._rows = []
        elif "SELECT text FROM agent_memory_entries" in s:
            self._rows = []
        elif s.startswith("INSERT INTO opinion_desk_cards"):
            self.card_id += 1
            self._row = (self.card_id,)
        elif s.startswith("INSERT INTO agent_memory_entries"):
            self._row = (900 + len(self.sql),)
        elif s.startswith(("INSERT INTO opinion_desk_takes", "INSERT INTO agent_predictions",
                           "INSERT INTO agent_season_calls", "SAVEPOINT", "RELEASE", "ROLLBACK")):
            self._row = None
        else:
            self._row = None

    def fetchone(self):
        return self._row

    def fetchall(self):
        return list(self._rows)


class FakeConn:
    def __init__(self, existing=()):
        self.cursor_obj = FakeCursor(existing)
        self.commits = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return self.cursor_obj

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks = getattr(self, "rollbacks", 0) + 1


def test_enabled_dry_run_makes_no_model_call_and_rolls_back(base_packet, monkeypatch):
    conn = FakeConn()
    acct = account("acct_dry", team_id=1)
    monkeypatch.setattr("newsroom.personas.build_persona_block", lambda *a, **kw: "You are a writer.")
    monkeypatch.setattr("newsroom.personas.load_personas", lambda: {})
    monkeypatch.setattr(agent_memory, "build_memory_block", lambda *a, **kw: "")
    monkeypatch.setattr(relationships, "relationship_block", lambda *a, **kw: "")
    calls = []
    with mock.patch("psycopg.connect", lambda *a, **kw: conn):
        res = od.run_opinion_desk_week(
            "dsn", 2035, 5, dry_run=True, llm_fn=lambda p, l: calls.append(l) or "{}",
            config=cfg(enabled=True, similarity_threshold=1.0), log=lambda *a, **k: None,
            facts_packet=base_packet, accounts=[acct], existing_cards=set(), prior_takes={}, corpus=[])
    assert res["status"] == "dry_run" and res["planned"] == 1 and calls == []
    assert conn.commits == 0 and conn.rollbacks == 1
    assert "INSERT INTO opinion_desk_cards" not in "\n".join(conn.cursor_obj.sql)


def test_run_week_enabled_dry_run_stores_private_ledger_and_no_news_feed(base_packet, monkeypatch):
    conn = FakeConn()
    acct = account("acct_db", archetype="STEPHEN_A", team_id=1)
    monkeypatch.setattr("newsroom.personas.build_persona_block", lambda *a, **kw: "You are a writer.")
    monkeypatch.setattr("newsroom.personas.load_personas", lambda: {})
    monkeypatch.setattr(agent_memory, "build_memory_block", lambda *a, **kw: "")
    monkeypatch.setattr(relationships, "relationship_block", lambda *a, **kw: "")
    applied = {}
    monkeypatch.setattr(relationships, "apply_take",
                        lambda cur, pk, s, w, about, **kw: applied.update({"pk": pk, "about": about, **kw}) or 1)
    client = FakeClient(base_packet, pick=True, calls=True)

    with mock.patch("psycopg.connect", lambda *a, **kw: conn):
        res = od.run_opinion_desk_week(
            "dsn", 2035, 9, llm_fn=client, config=cfg(enabled=True, similarity_threshold=1.0),
            log=lambda *a, **k: None, facts_packet=base_packet, accounts=[acct],
            existing_cards=set(), prior_takes={}, corpus=[])
    assert res["status"] == "published"
    assert res["cards"] == 1 and res["takes"] == 1 and res["picks"] == 1 and res["calls"] == 1 and res["about"] == 1
    assert res["public_posts"] == 0
    assert conn.commits == 1
    joined = "\n".join(conn.cursor_obj.sql)
    assert "INSERT INTO opinion_desk_cards" in joined
    assert "INSERT INTO opinion_desk_takes" in joined
    assert "INSERT INTO agent_memory_entries" in joined and "'TAKE'" in joined
    assert "INSERT INTO agent_predictions" in joined and "INSERT INTO agent_season_calls" in joined
    assert "news_feed" not in joined
    assert applied["max_subjects"] == 2 and applied["weekly_delta_cap"] == 0.04 and applied["ignore_zero"] is True
    assert applied["about"][0]["text"].startswith("I think the City1 Team1")
    # provenance params include packet hash, model, prompt version, validated status, voiced_safe
    card_params = next(p for s, p in zip(conn.cursor_obj.sql, conn.cursor_obj.params)
                       if s.startswith("INSERT INTO opinion_desk_cards"))
    assert card_params[4] == 9 and card_params[5] == "glm-5.3-flash" and card_params[6] == od.PROMPT_VERSION
    assert card_params[7] == od.packet_hash(od.account_facts_packet(base_packet, acct))
    assert card_params[2] == "STEPHEN_A"
    take_params = next(p for s, p in zip(conn.cursor_obj.sql, conn.cursor_obj.params)
                       if s.startswith("INSERT INTO opinion_desk_takes"))
    assert take_params[-1] is None or isinstance(take_params[-1], (str, type(None)))
    assert "FACTS_PACKET" in conn.cursor_obj.sql[conn.cursor_obj.sql.index(
        next(s for s in conn.cursor_obj.sql if s.startswith("INSERT INTO opinion_desk_takes")))]


def test_store_card_never_writes_text_for_rejected_or_empty_cards():
    cur = FakeCursor()
    rec = {
        "agent_id": "a", "person_key": "a", "archetype": "DIE_HARD_FAN", "season": 2035, "week": 5,
        "model": "glm-5.3-flash", "prompt_version": od.PROMPT_VERSION, "facts_packet_hash": "a" * 64,
        "validation_status": "rejected", "voiced_safe": False,
        "card": {"agent_id": "a", "person_key": "a", "season": 2035, "week": 5,
                 "takes": [{"text": "unvalidated text", "subject_type": "team", "subject_id": 1, "lean": 1}],
                 "pick": None, "calls": [], "about": []},
        "validation": {"issues": [{"kind": "unsupported_number", "detail": "999"}], "attempts": 2},
    }
    counts = od.store_card(cur, rec, cfg())
    assert counts["takes"] == 0 and counts["picks"] == 0 and counts["calls"] == 0 and counts["about"] == 0
    joined = "\n".join(cur.sql)
    assert "INSERT INTO opinion_desk_cards" in joined
    assert "INSERT INTO agent_memory_entries" not in joined
    assert "INSERT INTO opinion_desk_takes" not in joined
    assert "INSERT INTO agent_predictions" not in joined and "INSERT INTO agent_season_calls" not in joined


def test_memory_block_carries_only_take_text_not_desk_facts_or_provenance():
    block = agent_memory.format_memory_block(
        "", [{"week": 8, "text": "The City1 Team1 are real."}], [], [], (0, 0), opinions_not_evidence=True)
    assert "The City1 Team1 are real." in block
    for leaked in ("FACTS PACKET", "source_fact_ids", "facts_packet_hash", "fact_id", "voiced_safe", "subject_id"):
        assert leaked not in block
    # no article/generation module imports the desk packet into writer prompts
    swarm = (ROOT / "newsroom/swarm_dispatcher.py").read_text()
    assert "opinion_desk" not in swarm


def test_desk_prompt_excludes_labelled_off_record_press_memory():
    block = agent_memory.format_memory_block("", [], [], [], (0, 0), press=[
        {"week": 8, "text": "Week 8: Injury update? He is day to day.", "kind": agent_memory.PRESS_KIND},
        {"week": 8, "text": "Week 8: OFF THE RECORD secret answer.", "kind": agent_memory.PRESS_OFF_RECORD_KIND},
        {"week": 8, "text": "Week 8: OFF THE RECORD secret answer 2.", "off_record": True},
    ])
    assert "He is day to day." in block and "secret answer" not in block
    acct = account("acct_offrec", team_id=1)
    _system, prompt = od.build_opinion_prompt(
        acct, "You are a writer.", block, "",
        od.account_facts_packet(od.packet_from_context(augmented_ctx()), acct), config=cfg())
    assert "He is day to day." in prompt and "secret answer" not in prompt
    assert "off the record" not in prompt.lower()


def test_weekly_run_hook_does_not_call_desk_when_flag_off(monkeypatch):
    from tests.test_weekly_run_social import _Run
    import newsroom.opinion_desk as desk
    monkeypatch.delenv("MU_OPINION_DESK_ENABLED", raising=False)
    called = []
    monkeypatch.setattr(desk, "enabled", lambda *a, **kw: False)
    monkeypatch.setattr(desk, "run_opinion_desk_week", lambda *a, **kw: called.append(1))
    res, _calls, _log = _Run()._run({"article_weeks": [], "slates": {3: (0, 0)}})
    assert res["status"] == "published" and called == []


def test_run_week_skips_existing_cards_deterministically(base_packet, monkeypatch):
    conn = FakeConn()
    acct = account("acct_existing", team_id=1)
    monkeypatch.setattr("newsroom.personas.build_persona_block", lambda *a, **kw: "You are a writer.")
    monkeypatch.setattr("newsroom.personas.load_personas", lambda: {})
    monkeypatch.setattr(agent_memory, "build_memory_block", lambda *a, **kw: "")
    monkeypatch.setattr(relationships, "relationship_block", lambda *a, **kw: "")
    calls = []
    with mock.patch("psycopg.connect", lambda *a, **kw: conn):
        res = od.run_opinion_desk_week(
            "dsn", 2035, 5, llm_fn=lambda p, l: calls.append(l) or "{}",
            config=cfg(enabled=True, similarity_threshold=1.0), log=lambda *a, **k: None,
            facts_packet=base_packet, accounts=[acct], existing_cards={"acct_existing"},
            prior_takes={}, corpus=[])
    assert res["status"] == "published" and res["skipped_existing"] == 1
    assert res["cards"] == 0 and calls == []
    assert "INSERT INTO opinion_desk_cards" not in "\n".join(conn.cursor_obj.sql)


# -------------------------------------------------------------------------- memory, summaries, relationships ---

def test_memory_block_label_is_opt_in_and_caps_unchanged():
    kwargs = ("I've doubted Buffalo all year.", [{"week": 6, "text": "The Bills are frauds."}], [], [], (3, 1))
    default = agent_memory.format_memory_block(*kwargs)
    false = agent_memory.format_memory_block(*kwargs, opinions_not_evidence=False)
    true = agent_memory.format_memory_block(*kwargs, opinions_not_evidence=True)
    assert default == false
    assert "prior opinions, not evidence" not in default.lower()
    assert true.startswith("PRIOR OPINIONS, NOT EVIDENCE")
    assert "Week 6: The Bills are frauds." in true
    # same 6 recent + 3 subject + 3 press caps; label does not add takes
    takes = [{"week": w, "text": f"take {w}"} for w in range(10)]
    block = agent_memory.format_memory_block("", takes[:agent_memory.RECENT_TAKES], [], [], (0, 0),
                                             opinions_not_evidence=True)
    assert block.count("- Week ") == agent_memory.RECENT_TAKES


def test_summary_prompt_change_of_mind_is_opt_in_and_keeps_120_word_cap():
    args = ("Stephen A", "identity", "prev", [{"week": 8, "text": "t"}], [], 9)
    plain = agent_memory.summary_prompt(*args)
    off = agent_memory.summary_prompt(*args, change_of_mind=False)
    on = agent_memory.summary_prompt(*args, change_of_mind=True)
    assert plain == off
    assert "change of mind" not in plain
    assert "at most 120 words" in on and "change of mind" in on


def test_relationship_take_caps_pure_and_apply():
    about = [{"type": "team", "id": 1, "lean": 1, "text": "a"},
             {"type": "player", "id": 2, "lean": 1, "text": "b"},
             {"type": "coach", "id": 3, "lean": -1, "text": "c"},
             {"type": "team", "id": 4, "lean": 0, "text": "d"}]
    default = relationships.plan_take_items(about)
    assert [(t, i, d) for t, i, _l, _x, d in default] == [
        ("team", 1, relationships.GROW_STEP), ("player", 2, relationships.GROW_STEP),
        ("coach", 3, -relationships.GROW_STEP), ("team", 4, 0.0)]
    capped = relationships.plan_take_items(about, ignore_zero=True, max_subjects=2, weekly_delta_cap=0.04)
    assert [(t, i) for t, i, _l, _x, _d in capped] == [("team", 1), ("player", 2)]
    assert sum(abs(d) for *_rest, d in capped) <= 0.04 + 1e-9
    assert all(d == 0.02 for *_rest, d in capped)


def test_apply_take_with_caps_moves_less_than_default():
    from tests.test_relationships import FakeDB
    db_default, db_capped = FakeDB(), FakeDB()
    about = [{"type": "team", "id": 1, "lean": 1}, {"type": "player", "id": 2, "lean": 1}]
    assert relationships.apply_take(db_default, "p", 2036, 1, about) == 2
    assert relationships.apply_take(db_capped, "p", 2036, 1, about, ignore_zero=True, max_subjects=2,
                                    weekly_delta_cap=0.04) == 2
    total_default = sum(r["trust"] for r in db_default.rows.values())
    total_capped = sum(r["trust"] for r in db_capped.rows.values())
    assert total_default == pytest.approx(0.08)
    assert total_capped == pytest.approx(0.04)


# ------------------------------------------------------------------------------------------------- migration ---

def test_opinion_desk_migration_is_additive_idempotent_and_mirrored():
    mig = ROOT / "db/migrations/2027_03_11_opinion_desk.sql"
    sql = mig.read_text()
    init = (ROOT / "db/init_db.sql").read_text()
    low = sql.lower()
    assert low.startswith("--") and "begin;" in low and "commit;" in low
    for forbidden in ("drop table", "drop index", "alter table", "delete from", "update ", "insert into"):
        assert forbidden not in low
    for table in ("opinion_desk_cards", "opinion_desk_takes"):
        assert f"create table if not exists {table}" in low
        assert f"create table if not exists {table}" in init.lower()
    for idx in ("idx_opinion_desk_cards_week", "idx_opinion_desk_takes_agent",
                "idx_opinion_desk_takes_person", "idx_opinion_desk_takes_week"):
        assert f"create index if not exists {idx}" in low
        assert f"create index if not exists {idx}" in init.lower()
    for col in ("facts_packet_hash", "validation_status", "voiced_safe", "supersedes_id", "change_note",
                "source_fact_ids", "memory_entry_id", "subject_type", "subject_id", "subject_name",
                "lean", "confidence", "prompt_version", "source"):
        assert col in low
    # generated ledger block records the real sha256 (newlines normalized)
    digest = hashlib.sha256(mig.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n")).hexdigest()
    assert f"('2027_03_11_opinion_desk', '2027_03_11_opinion_desk.sql', '{digest}', 'init_db.sql')" in init


# ----------------------------------------------------------------------- M-5764 audit regressions ---

class FakePressCursor:
    """Minimal cursor for load_press_excerpts: conferences (id, week, team_id, subject_type, subject_name) and
    turns (conference_id, id, reply_to, kind, text, on_record, seq)."""

    def __init__(self, conferences, turns):
        self.conferences = conferences
        self.turns = turns
        self._rows = []

    @staticmethod
    def _conf(row):
        """5-tuple (id, week, team, type, subject) = current-season CLOSED, or 7-tuple
        (id, season, week, team, type, subject, status)."""
        if len(row) == 5:
            cid, w, tid, stype, subject = row
            return (cid, None, w, tid, stype, subject, "CLOSED")
        return tuple(row)

    def execute(self, sql, params=None):
        s = " ".join((sql or "").split())
        if "/* opinion_desk:press_turns */" in s:
            ids = set(params[0])
            rows = [t for t in self.turns
                    if t[0] in ids and t[3] in ("OPENING", "QUESTION", "FOLLOW_UP", "ANSWER",
                                                "NO_COMMENT", "CLOSING")]
            rows.sort(key=lambda t: (t[0], t[6], t[1]))
            self._rows = [(t[0], t[1], t[2], t[3], t[4], t[5]) for t in rows]
        elif "/* opinion_desk:press */" in s:
            season, week = params
            latest = {}
            rows = [self._conf(r) for r in self.conferences]
            for cid, rseason, w, tid, stype, subject, status in sorted(
                    rows, key=lambda r: (r[3], -r[2], -r[0])):
                if rseason is not None and rseason != season:
                    continue
                if status != "CLOSED":
                    continue
                if w < week and tid not in latest:
                    latest[tid] = (cid, w, tid, stype, subject)
            self._rows = list(latest.values())
        else:
            self._rows = []

    def fetchall(self):
        return list(self._rows)

    def fetchone(self):
        return self._rows[0] if self._rows else None


def test_load_press_excerpts_drops_withheld_turns_and_pairs_answers_correctly():
    conferences = [
        (101, 8, 1, "coach", "Dave Canales"),       # mixed: on-record + withheld
        (102, 8, 2, "coach", "Coach Two"),          # all withheld
        (103, 8, 3, "coach", "Coach Three"),        # reply_to pairing out of question order
        (104, 8, 4, "coach", "Coach Four"),         # answer after withheld never reattaches old question
        (105, 9, 5, "coach", "Current Week Coach"), # current week (not strictly before publication week)
    ]
    turns = [
        (101, 1, None, "OPENING", "We have to play better.", True, 1),
        (101, 2, None, "QUESTION", "What changed?", True, 2),
        (101, 3, None, "ANSWER", "I am going to retire tomorrow.", False, 3),
        (101, 4, None, "QUESTION", "Injury update?", True, 4),
        (101, 5, None, "ANSWER", "He is day to day and we will see.", True, 5),
        (102, 6, None, "OPENING", "Withheld opening words.", False, 1),
        (102, 7, None, "QUESTION", "Withheld question words?", False, 2),
        (102, 8, None, "ANSWER", "Withheld answer words.", False, 3),
        (103, 10, None, "QUESTION", "First visible question?", True, 1),
        (103, 11, None, "QUESTION", "Second visible question?", True, 2),
        (103, 12, 10, "ANSWER", "Answer paired to the first question.", True, 3),
        (104, 20, None, "QUESTION", "Visible question with withheld answer?", True, 1),
        (104, 21, 20, "ANSWER", "Hidden answer words here.", False, 2),
        (104, 22, None, "ANSWER", "On-record answer after the withheld turn.", True, 3),
        (105, 30, None, "OPENING", "Current week opening words.", True, 1),
    ]
    out = od.load_press_excerpts(FakePressCursor(conferences, turns), 2035, 9)
    by_id = {p["conference_id"]: p for p in out}
    assert sorted(by_id) == [101, 103, 104]
    assert by_id[101]["opening"] == "We have to play better."
    assert by_id[101]["exchanges"] == [{"question": "Injury update?",
                                        "answer": "He is day to day and we will see."}]
    assert by_id[103]["exchanges"] == [{"question": "First visible question?",
                                        "answer": "Answer paired to the first question."}]
    # the withheld answer broke the pairing: the later answer must not re-attach to the earlier question
    assert by_id[104]["exchanges"] == [{"question": "",
                                        "answer": "On-record answer after the withheld turn."}]
    blob = json.dumps(out)
    for secret in ("retire tomorrow", "Withheld opening", "Withheld question", "Withheld answer",
                   "Hidden answer words", "Current week opening"):
        assert secret not in blob


def test_invented_short_and_curly_head_coach_quotes_rejected(base_packet):
    ap = od.account_facts_packet(base_packet, account())
    for text in ('Dave Canales said, "I quit."',
                 'Dave Canales said, \u201cI quit.\u201d',
                 'Dave Canales said, \u201cQuit.\u201d'):
        res = od.validate_card(card_json([take(text, "team", 1, 1)]), account(), ap, prior_takes=[], corpus=[],
                               config=cfg())
        assert res["validation_status"] == "empty", (text, res["issues"])
        assert res["card"]["takes"] == [], text
        assert any(i["kind"] == "head_coach_quote" for i in res["issues"]), (text, res["issues"])


def test_short_invented_coach_quote_writes_zero_takes_and_memory(base_packet, monkeypatch):
    conn = FakeConn()
    acct = account("acct_short_quote", team_id=1)
    monkeypatch.setattr("newsroom.personas.build_persona_block", lambda *a, **kw: "You are a writer.")
    monkeypatch.setattr("newsroom.personas.load_personas", lambda: {})
    monkeypatch.setattr(agent_memory, "build_memory_block", lambda *a, **kw: "")
    monkeypatch.setattr(relationships, "relationship_block", lambda *a, **kw: "")
    llm = lambda prompt, label: card_json([take('Dave Canales said, "I quit."', "league", None)])
    with mock.patch("psycopg.connect", lambda *a, **kw: conn):
        res = od.run_opinion_desk_week(
            "dsn", 2035, 9, llm_fn=llm, config=cfg(enabled=True, similarity_threshold=1.0),
            log=lambda *a, **k: None, facts_packet=base_packet, accounts=[acct],
            existing_cards=set(), prior_takes={}, corpus=[])
    assert res["status"] == "published" and res["cards"] == 1 and res["takes"] == 0
    joined = "\n".join(conn.cursor_obj.sql)
    assert "INSERT INTO opinion_desk_cards" in joined
    assert "INSERT INTO agent_memory_entries" not in joined
    assert "INSERT INTO opinion_desk_takes" not in joined
    all_params = json.dumps(conn.cursor_obj.params, default=str)
    assert "I quit" not in all_params


def test_short_valid_transcript_coach_and_named_player_texture_controls(base_packet):
    # valid short verbatim coach transcript (below groundedness's 8-char/2-word speech heuristic)
    p = json.loads(json.dumps(base_packet))
    p["press"][0]["exchanges"] = [{"question": "Final?", "answer": "We won."}]
    ap_short = od.account_facts_packet(p, account())
    ok = od.validate_card(card_json([take('Dave Canales said, "We won."', "team", 1, 1)]),
                          account(), ap_short, prior_takes=[], corpus=[], config=cfg())
    assert ok["validation_status"] == "validated", ok["issues"]
    assert ok["card"]["takes"][0]["voiced_safe"] is True
    # invented named-player short speech stays legal texture but is never voiced_safe
    ap = od.account_facts_packet(base_packet, account())
    named = od.validate_card(card_json([take('Player 1QB said, "I quit."', "player", 10, 1)]),
                             account(), ap, prior_takes=[], corpus=[], config=cfg())
    assert named["validation_status"] == "validated", named["issues"]
    assert named["card"]["takes"][0]["voiced_safe"] is False
    assert named["voiced_safe"] is False


def test_quote_analysis_exception_missing_result_and_unknown_provenance_fail_closed(base_packet, monkeypatch):
    from newsroom import groundedness
    ap = od.account_facts_packet(base_packet, account())
    good = take("The City1 Team1 look like a real contender to me.", "team", 1, 1)

    def boom(*a, **k):
        raise RuntimeError("analyzer down")

    monkeypatch.setattr(groundedness, "analyze_quotes", boom)
    res = od.validate_card(card_json([good]), account(), ap, prior_takes=[], corpus=[], config=cfg())
    assert res["validation_status"] == "empty" and res["card"]["takes"] == []
    assert any(i["kind"] == "quote_check_failed" for i in res["issues"])

    # missing quote result: analyzer returns nothing though the take carries a coach quotation
    monkeypatch.setattr(groundedness, "analyze_quotes", lambda *a, **k: [])
    coach = take('Dave Canales said, "We will score fifty points tonight."', "team", 1, 1)
    missing = od.validate_card(card_json([coach]), account(), ap, prior_takes=[], corpus=[], config=cfg())
    assert missing["validation_status"] == "empty" and missing["card"]["takes"] == []
    assert any(i["kind"] == "head_coach_quote" for i in missing["issues"])

    # unknown provenance from the analyzer fails closed
    monkeypatch.setattr(groundedness, "analyze_quotes", lambda article, *a, **k: [{
        "quote": "We will score fifty points tonight.", "provenance": "mystery", "voiced_safe": True}])
    unknown = od.validate_card(card_json([coach]), account(), ap, prior_takes=[], corpus=[], config=cfg())
    assert unknown["validation_status"] == "empty" and unknown["card"]["takes"] == []
    assert any(i["kind"] in ("quote_provenance_unknown", "head_coach_quote") for i in unknown["issues"])


def test_validation_storage_keeps_codes_indices_counts_only():
    cur = FakeCursor()
    secret = "EXFILTRATE-SECRET-QUOTE-TEXT"
    rec = {
        "agent_id": "a", "person_key": "a", "archetype": "DIE_HARD_FAN", "season": 2035, "week": 5,
        "model": "glm-5.3-flash", "prompt_version": od.PROMPT_VERSION, "facts_packet_hash": "a" * 64,
        "validation_status": "rejected", "voiced_safe": False,
        "card": {"agent_id": "a", "person_key": "a", "season": 2035, "week": 5,
                 "takes": [], "pick": None, "calls": [], "about": []},
        "issues": [{"kind": "head_coach_quote", "detail": secret, "take_index": 0}],
        "validation": {"issues": [{"kind": "head_coach_quote", "detail": secret, "take_index": 0},
                                  {"kind": "unsupported_fact_id", "detail": secret, "take_index": 1}],
                       "attempts": 2, "takes": 0, "pick": False, "calls": 0, "about": 0,
                       "debug": secret},
    }
    od.store_card(cur, rec, cfg())
    card_params = next(p for s, p in zip(cur.sql, cur.params) if s.startswith("INSERT INTO opinion_desk_cards"))
    assert secret not in json.dumps(card_params, default=str)
    validation = json.loads(card_params[-1])
    assert validation == {
        "issues": [{"kind": "head_coach_quote", "take_index": 0},
                   {"kind": "unsupported_fact_id", "take_index": 1}],
        "attempts": 2, "takes": 0, "pick": False, "calls": 0, "about": 0,
    }


def test_run_cards_keeps_rejected_detail_retry_only_and_sanitizes_record(base_packet):
    secret_quote = 'Dave Canales said, "Sensitive invented coach speech here."'
    jobs = make_jobs([account("acct_sec1", team_id=1)], base_packet)
    replies = [card_json([take(secret_quote, "team", 1, 1)]),
               card_json([take("I like the City1 Team1 at home this week.", "team", 1, 1)])]
    prompts = []

    def llm(prompt, label):
        prompts.append(prompt)
        return replies.pop(0)

    res = od.run_cards(jobs, llm, season=2035, week=5,
                       config=cfg(max_attempts=2, similarity_threshold=1.0))
    rec = res["records"][0]
    assert rec["validation_status"] == "validated" and rec["attempts"] == 2
    assert "REJECTED BY THE FACTS VALIDATOR" in prompts[1]
    assert "Sensitive invented coach speech" in prompts[1]      # detailed feedback is transient
    assert "Sensitive invented coach speech" not in json.dumps(
        {"issues": rec["issues"], "validation": rec["validation"]}, default=str)

    # final rejection on the last attempt keeps one provenance row with codes/indices/counts only
    jobs2 = make_jobs([account("acct_sec2", team_id=1)], base_packet)
    res2 = od.run_cards(jobs2, lambda p, l: card_json([take(secret_quote, "team", 1, 1)]),
                        season=2035, week=5, config=cfg(max_attempts=1, similarity_threshold=1.0))
    rec2 = res2["records"][0]
    assert rec2["validation_status"] == "empty" and rec2["card"]["takes"] == []
    blob2 = json.dumps({"issues": rec2["issues"], "validation": rec2["validation"]}, default=str)
    assert "Sensitive invented coach speech" not in blob2
    assert any(i["kind"] == "head_coach_quote" for i in rec2["validation"]["issues"])
    assert all(set(i) <= {"kind", "take_index", "field"} for i in rec2["validation"]["issues"])


def test_run_cards_sanitizes_verifier_reason_and_invalid_fact_id_text(base_packet):
    reason = "SECRET-VERIFIER-MESSAGE-42"
    jobs = make_jobs([account("acct_sec_v", team_id=1)], base_packet)

    def llm(prompt, label):
        if "You verify one short opinion take" in prompt:
            return json.dumps({"ok": False, "reason": reason})
        return card_json([take("The City1 Team1 look real to me.", "team", 1, 1)])

    res = od.run_cards(jobs, llm, season=2035, week=5,
                       config=cfg(max_attempts=1, llm_verifier=True, similarity_threshold=1.0))
    rec = res["records"][0]
    assert rec["validation_status"] == "empty"
    assert any(i["kind"] == "llm_verifier_rejected" for i in rec["validation"]["issues"])
    assert reason not in json.dumps({"issues": rec["issues"], "validation": rec["validation"]}, default=str)

    token = "SECRET-INVALID-FACT-ID-99"
    jobs2 = make_jobs([account("acct_sec_f", team_id=1)], base_packet)
    res2 = od.run_cards(
        jobs2, lambda p, l: card_json([take("The City1 Team1 look real to me.", "team", 1, 1,
                                            source_fact_ids=[token])]),
        season=2035, week=5, config=cfg(max_attempts=1, similarity_threshold=1.0))
    rec2 = res2["records"][0]
    assert rec2["validation_status"] == "empty"
    assert any(i["kind"] == "unsupported_fact_id" for i in rec2["validation"]["issues"])
    assert token not in json.dumps({"issues": rec2["issues"], "validation": rec2["validation"]}, default=str)


# ---------------------------------------------------- M-5913 recheck regressions (H2, M1, L1, L2, L4) ---

def _ap():
    return od.account_facts_packet(od.packet_from_context(augmented_ctx()), account())


def test_unbalanced_and_unsupported_quote_marks_rejected_and_controls_pass():
    ap = _ap()
    bad_coach = [
        'Dave Canales said, "I quit today for good.',
        'Dave Canales said, \u201cI quit today for good.',
        'Dave Canales said, \u201cI quit today for good."',
        "Dave Canales said, 'I don't care anymore.'",
        'Dave Canales said, "I quit\ntoday for good."',
        'Dave Canales said, "I quit today.\n\n"I am going home."',
        'Dave Canales said, \u201eI quit today for good.\u201c',
        'Dave Canales said, \u00abI quit today for good.\u00bb',
        'Dave Canales said, `I quit today for good.`',
        "Dave Canales said, ''I quit today for good.''",
        'Dave Canales said, \uff02I quit today for good.\uff02',
    ]
    for text in bad_coach:
        res = od.validate_card(card_json([take(text, "league", None)]), account(), ap,
                               prior_takes=[], corpus=[], config=cfg(similarity_threshold=1.0))
        assert res["card"]["takes"] == [], (text, res["issues"])
        assert res["validation_status"] == "empty", (text, res["issues"])
        assert any(i["kind"] in ("quote_unparsed", "head_coach_quote") for i in res["issues"]), (text, res["issues"])
    # unclosed / guillemet named-player quotes fail closed on the marks
    for text in ['Player 1QB said, "I quit today for good.',
                 'Player 1QB said, \u00abI quit today for good.\u00bb']:
        res = od.validate_card(card_json([take(text, "player", 10)]), account(), ap,
                               prior_takes=[], corpus=[], config=cfg(similarity_threshold=1.0))
        assert res["card"]["takes"] == [], (text, res["issues"])
        assert any(i["kind"] == "quote_unparsed" for i in res["issues"]), (text, res["issues"])
    # single quote with an inner contraction is parsed (and never voice-safe for an invented named quote)
    named = od.validate_card(card_json([take("Player 1QB said, 'I don't care anymore.'", "player", 10)]),
                             account(), ap, prior_takes=[], corpus=[], config=cfg(similarity_threshold=1.0))
    assert named["card"]["takes"] and named["card"]["takes"][0]["voiced_safe"] is False
    assert named["voiced_safe"] is False
    # controls: apostrophes in prose and closed verbatim transcript quotes (with an apostrophe) pass
    prose = od.validate_card(card_json([take("The Team1's offense and Team2's defense both scare me.", "team", 1)]),
                             account(), ap, prior_takes=[], corpus=[], config=cfg(similarity_threshold=1.0))
    assert prose["validation_status"] == "validated" and prose["card"]["takes"]
    c = augmented_ctx()
    c["press_excerpts"][0]["exchanges"][0]["answer"] = "We own it. We don't quit."
    ap2 = od.account_facts_packet(od.packet_from_context(c), account())
    for text in ['Dave Canales said, "We own it."', 'Dave Canales said, "We don\'t quit."']:
        ok = od.validate_card(card_json([take(text, "team", 1)]), account(), ap2,
                              prior_takes=[], corpus=[], config=cfg(similarity_threshold=1.0))
        assert ok["validation_status"] == "validated" and ok["card"]["takes"], (text, ok["issues"])
        assert ok["card"]["takes"][0]["voiced_safe"] is True, text


def test_unresolved_speaker_invented_coach_speech_rejected_and_non_speech_controls_kept():
    ap = _ap()
    rejected = [
        'Dave Canales was blunt. "I quit today for good," he said.',
        'Dave Canales was blunt. He said, "I quit."',
        'Dave Canales walked to the podium. "I quit today for good."',
        'Dave Canales\'s message was blunt: "I quit today for good."',
        'Dave Canales joked, "I quit today for good."',
        'Dave Canales declared "I quit" and walked off.',
        'Dave said, "I quit."',
        'Dave Canales said, "We own it." Then came "I quit today for good."',
    ]
    for text in rejected:
        res = od.validate_card(card_json([take(text, "league", None)]), account(), ap,
                               prior_takes=[], corpus=[], config=cfg(similarity_threshold=1.0))
        assert res["card"]["takes"] == [], (text, res["issues"])
        assert res["validation_status"] == "empty", (text, res["issues"])
        assert any(i["kind"] == "head_coach_quote" for i in res["issues"]), (text, res["issues"])
    controls = [
        ('Coach Canales and his "next man up" talk will not fix this.', False),
        ('"Fire the coach" is all I hear about Dave Canales.', False),
        ('Our coach said, "We own it."', True),
    ]
    for text, voiced in controls:
        res = od.validate_card(card_json([take(text, "league", None)]), account(), ap,
                               prior_takes=[], corpus=[], config=cfg(similarity_threshold=1.0))
        assert res["validation_status"] == "validated" and res["card"]["takes"], (text, res["issues"])
        assert res["card"]["takes"][0]["voiced_safe"] is voiced, text


def test_free_text_fields_checked_and_league_subject_name_forced():
    from tests.test_opinion_desk import cfg as _cfg
    ap = _ap()
    secret = 'Dave Canales said, "I quit today for good."'
    mixed = json.dumps({
        "takes": [take(secret, "team", 1), take("I like this team a lot right now.", "league", None,
                                                subject_name=secret, change_note=secret + " 99-0 Vontavious")],
        "pick": None,
        "calls": [{"call_type": "MVP", "subject_type": "player", "subject_id": 10, "detail": secret}],
        "about": [],
    })
    res = od.validate_card(mixed, account(), ap, prior_takes=[], corpus=[],
                           config=_cfg(similarity_threshold=1.0), season_call_phase="midseason")
    assert res["validation_status"] == "validated"
    assert len(res["card"]["takes"]) == 1
    kept = res["card"]["takes"][0]
    assert kept["subject_name"] == "league" and kept["change_note"] is None
    assert res["card"]["calls"] == []
    assert any(i.get("field") == "change_note" for i in res["issues"])
    assert any(i.get("field") == "calls" for i in res["issues"])
    assert secret not in json.dumps(res["card"]) and "99-0" not in json.dumps(res["card"])
    # call-only card stores no rejected detail
    only = od.validate_card(json.dumps({
        "takes": [], "pick": None,
        "calls": [{"call_type": "MVP", "subject_type": "player", "subject_id": 10, "detail": secret}],
        "about": []}), account(), ap, prior_takes=[], corpus=[],
        config=_cfg(similarity_threshold=1.0), season_call_phase="midseason")
    assert only["card"]["calls"] == []
    assert secret not in json.dumps(only["card"])
    # clean change note / call detail are kept; oversize league subject_name becomes "league"
    clean = od.validate_card(json.dumps({
        "takes": [take("I like this team a lot right now.", "league", None,
                       subject_name="x" * 161, change_note="I was wrong about the defense.")],
        "pick": None,
        "calls": [{"call_type": "MVP", "subject_type": "player", "subject_id": 10, "detail": "will win it"}],
        "about": []}), account(), ap, prior_takes=[], corpus=[],
        config=_cfg(similarity_threshold=1.0), season_call_phase="midseason")
    assert clean["validation_status"] == "validated"
    assert clean["card"]["takes"][0]["subject_name"] == "league"
    assert clean["card"]["takes"][0]["change_note"] == "I was wrong about the defense."
    assert clean["card"]["calls"][0]["detail"] == "will win it"
    # invented number / unknown name in a change note also drops the note
    bad = od.validate_card(card_json([take("I like this team a lot right now.", "league", None,
                                           change_note="Wrong last week 99-0 Vontavious.")]),
                           account(), ap, prior_takes=[], corpus=[], config=_cfg(similarity_threshold=1.0))
    assert bad["card"]["takes"] and bad["card"]["takes"][0]["change_note"] is None
    assert "99-0" not in json.dumps(bad["card"])


def test_load_press_excerpts_no_comment_closing_pairing_and_closed_season_filters():
    conferences = [
        (201, 2035, 2, 1, "coach", "Coach A", "CLOSED"),    # withheld NO_COMMENT must consume its question
        (202, 2035, 2, 2, "coach", "Coach B", "CLOSED"),    # on-record NO_COMMENT consumes its question too
        (203, 2035, 2, 3, "coach", "Coach C", "CLOSED"),    # withheld answer then second answer to same Q
        (204, 2035, 2, 4, "coach", "Coach S", "SCHEDULED"),
        (205, 2035, 2, 5, "coach", "Coach L", "LIVE"),
        (206, 2035, 2, 6, "coach", "Coach R", "REVIEW"),
        (207, 2035, 2, 7, "coach", "Coach D", "DECLINED"),
        (208, 2035, 2, 8, "coach", "Coach F", "FAILED"),
        (209, 2034, 2, 9, "coach", "Coach Old", "CLOSED"),  # last season
        (210, 2035, 3, 10, "coach", "Coach Now", "CLOSED"), # current week
        (211, 2035, 2, 11, "coach", "Coach Z", "CLOSED"),   # on-record closing ends pairing
    ]
    turns = [
        (201, 2011, None, "QUESTION", "Hidden no-comment question?", True, 1),
        (201, 2012, 2011, "NO_COMMENT", "", False, 2),
        (201, 2013, None, "ANSWER", "After withheld no comment.", True, 3),
        (202, 2021, None, "QUESTION", "Visible question before no comment?", True, 1),
        (202, 2022, 2021, "NO_COMMENT", "", True, 2),
        (202, 2023, None, "ANSWER", "After visible no comment.", True, 3),
        (203, 2031, None, "QUESTION", "Q1 crossed answer?", True, 1),
        (203, 2032, 2031, "ANSWER", "Hidden crossed answer.", False, 2),
        (203, 2033, 2031, "ANSWER", "Visible second answer.", True, 3),
        (204, 2041, None, "OPENING", "HIDDEN scheduled words", True, 1),
        (205, 2051, None, "OPENING", "HIDDEN live words", True, 1),
        (206, 2061, None, "OPENING", "HIDDEN review words", True, 1),
        (207, 2071, None, "OPENING", "HIDDEN declined words", True, 1),
        (208, 2081, None, "OPENING", "HIDDEN failed words", True, 1),
        (209, 2091, None, "OPENING", "Hidden old season words", True, 1),
        (210, 2101, None, "OPENING", "Hidden current week words", True, 1),
        (211, 2111, None, "QUESTION", "Closing question?", True, 1),
        (211, 2112, None, "CLOSING", "Thanks everyone.", True, 2),
        (211, 2113, None, "ANSWER", "After closing answer.", True, 3),
    ]
    out = od.load_press_excerpts(FakePressCursor(conferences, turns), 2035, 3)
    by_team = {p["team_id"]: p for p in out}
    assert sorted(by_team) == [1, 2, 3, 11]
    assert by_team[1]["exchanges"] == [{"question": "", "answer": "After withheld no comment."}]
    assert by_team[2]["exchanges"] == [{"question": "", "answer": "After visible no comment."}]
    assert by_team[3]["exchanges"] == [{"question": "", "answer": "Visible second answer."}]
    assert by_team[11]["exchanges"] == [{"question": "", "answer": "After closing answer."}]
    blob = json.dumps(out)
    for secret in ("Hidden no-comment question", "Hidden crossed answer", "HIDDEN", "Hidden old season",
                   "Hidden current week"):
        assert secret not in blob


def test_explicit_quote_pass_exception_fails_closed_and_empty_card_voice_false(base_packet, monkeypatch):
    from newsroom import groundedness
    ap = od.account_facts_packet(base_packet, account())
    res = od.validate_card(card_json([take('Dave Canales said, "I quit today for good."', "league", None)]),
                           account(), ap, prior_takes=[], corpus=[], config=cfg(similarity_threshold=1.0))
    assert res["validation_status"] == "empty" and res["card"]["takes"] == []
    assert res["voiced_safe"] is False          # an empty card is never voiced_safe when its take failed quotes

    def boom(*a, **k):
        raise RuntimeError("resolver down")
    monkeypatch.setattr(groundedness, "analyze_quotes", lambda *a, **k: [])
    monkeypatch.setattr(groundedness, "extract_quotes", lambda *a, **k: [])
    monkeypatch.setattr(groundedness, "_resolve_speaker", boom)
    short = od.validate_card(card_json([take('Player 1QB said, "Yes."', "player", 10)]), account(), ap,
                             prior_takes=[], corpus=[], config=cfg(similarity_threshold=1.0))
    assert short["card"]["takes"] == [] and short["validation_status"] == "empty"
    assert any(i["kind"] == "quote_check_failed" for i in short["issues"])
