"""Offline tests for the E2 prompt/program optimization spike (tools/e2_prompt_opt.py).

No test constructs a Go client or touches the network/database.  The optimizer's live-loop
selection, held-out evaluation, budget ceilings and blind packet are exercised through small
in-memory fake runners and monkeypatched call functions.
"""
from __future__ import annotations

import json
import socket

import pytest

from tools import e2_prompt_opt as e2


# --------------------------------------------------------------------------------- fixtures


def _fact_data():
    return e2._load_json(e2.DEFAULT_FACT_FIXTURE)


def _wire_capture():
    return e2._load_json(e2.DEFAULT_WIRE_CAPTURE)


def _wire_split():
    return e2._load_json(e2.DEFAULT_WIRE_SPLIT)


class _FakeRunner:
    max_list_usd = 3.0

    def __init__(self):
        self.calls_started = 0
        self.map_calls = 0
        self._cost = 0.0

    def client(self):
        return object()

    def before_call(self):
        if self.calls_started >= 1000:
            raise e2.BudgetExceeded("test ceiling")
        self.calls_started += 1

    def map(self, fn, items):
        self.map_calls += len(items)
        return [fn(item) for item in items]

    def can_start_batch(self, n):
        if self.calls_started + n > 1000:
            return "test call ceiling"
        return None

    def ledger(self):
        return {"calls": self.calls_started, "list_cost_usd": self._cost, "allowance_usd": 0.0,
                "input_tokens": 0, "cached_tokens": 0, "output_tokens": 0, "models": []}


# --------------------------------------------------------------------------- fixture validation


def test_fact_fixture_is_self_contained_and_split_isolated():
    data = _fact_data()
    info = e2.validate_fact_fixture(data)
    assert info["counts"] == {"dev": 12, "heldout": 8}
    assert info["weeks"] == {"dev": ["2036-w18"], "heldout": ["2026-w2"]}
    cases = {c["id"]: c for c in data["cases"]}
    assert len(cases) == 20
    assert all(c["expected"] in ("SUPPORTED", "CONTRADICTED", "UNSUPPORTED") for c in data["cases"])
    assert {c["expected"] for c in data["cases"]} == {"SUPPORTED", "CONTRADICTED", "UNSUPPORTED"}
    # Every held-out case comes from the hand-verified triage document.
    assert all(c["source"].startswith("FACT_GATE_FLAG_TRIAGE_2026-11-13.md")
               for c in data["cases"] if c["split"] == "heldout")


def test_fact_fixture_rejects_bad_shapes():
    base = _fact_data()
    bad = json.loads(json.dumps(base))
    bad["cases"][0]["split"] = "train"
    with pytest.raises(ValueError):
        e2.validate_fact_fixture(bad)

    bad2 = json.loads(json.dumps(base))
    bad2["cases"][-1]["week"] = "2036-w18"
    with pytest.raises(ValueError, match="overlap"):
        e2.validate_fact_fixture(bad2)

    bad3 = json.loads(json.dumps(base))
    bad3["cases"][1]["id"] = bad3["cases"][0]["id"]
    with pytest.raises(ValueError, match="duplicate"):
        e2.validate_fact_fixture(bad3)


def test_wire_split_is_account_disjoint_and_excludes_replies():
    capture = _wire_capture()
    split = _wire_split()
    info = e2.validate_wire_split(capture, split)
    assert info["dev"] == 10 and info["heldout"] == 8
    assert info["account_disjoint"] is True
    posts = {p["n"]: p for p in capture["posts"]}
    assert all(posts[n]["reply_to"] is None for n in split["dev"] + split["heldout"])

    bad = dict(split, dev=list(split["dev"]) + [3])
    with pytest.raises(ValueError, match="overlap"):
        e2.validate_wire_split(capture, bad)

    bad2 = dict(split, dev=list(split["dev"]) + [19])
    with pytest.raises(ValueError, match="REPLY"):
        e2.validate_wire_split(capture, bad2)


# --------------------------------------------------------------------------- prompt programs


def test_fact_program_appends_blocks_and_caps_growth():
    from newsroom import fact_gate
    base = fact_gate.build_rubric()
    baseline = e2.build_fact_program(base, [])
    assert baseline["id"] == "baseline" and baseline["rubric"] == base
    assert baseline["extra_chars"] == 0

    one = e2.build_fact_program(base, ["record_tied"])
    assert one["id"] == "record_tied"
    assert one["extra_chars"] == len(e2.FACT_GATE_MUTATIONS["record_tied"])
    assert one["rubric"].startswith(base)
    assert one["sha256"] != baseline["sha256"]

    with pytest.raises(ValueError, match="unknown"):
        e2.build_fact_program(base, ["not_a_block"])
    with pytest.raises(ValueError, match="cap"):
        e2.build_fact_program(base, ["record_tied"], max_extra_chars=10)
    # Building a candidate never mutates the production rubric.
    assert fact_gate.build_rubric() == base


def test_wire_program_appends_blocks_and_caps_growth():
    base = "SYSTEM BASE"
    baseline = e2.build_wire_program(base, [])
    assert baseline["id"] == "baseline" and baseline["system"] == base
    one = e2.build_wire_program(base, ["format_variety"])
    assert one["system"].startswith(base)
    assert e2.AGENT_WIRE_MUTATIONS["format_variety"] in one["system"]
    assert one["extra_chars"] == len(e2.AGENT_WIRE_MUTATIONS["format_variety"])
    with pytest.raises(ValueError, match="unknown"):
        e2.build_wire_program(base, ["nope"])
    with pytest.raises(ValueError, match="cap"):
        e2.build_wire_program(base, ["format_variety"], max_extra_chars=5)


def test_wire_prompt_rebuild_is_deterministic_and_uses_configs():
    capture = _wire_capture()
    accounts, personas = e2._load_wire_configs()
    posts = {p["n"]: p for p in capture["posts"]}
    p1 = e2.build_wire_prompt(posts[1], capture, accounts, personas)
    p1b = e2.build_wire_prompt(posts[1], capture, accounts, personas)
    assert p1["system"] == p1b["system"] and p1["user"] == p1b["user"]
    assert "ROLE & PERSONA:" in p1["system"] and "POST TYPE: REACTION" in p1["user"]
    assert "AGENT WIRE POSTING RULES" in p1["system"]
    # A missing account in agent_accounts.json (Former_Cam_Newton) still builds from capture fields.
    p8 = e2.build_wire_prompt(posts[8], capture, accounts, personas)
    assert "ROLE & PERSONA:" in p8["system"] and p8["archetype"] == "FORMER_PLAYER"


# ------------------------------------------------------------------------------- fact scoring


def test_fact_scoring_matches_target_claim_and_verdict():
    case = {"id": "x", "claim": "The 49ers beat the Vikings 32-29.", "expected": "CONTRADICTED"}
    answer = {"claims": [
        {"claim": "The 49ers beat the Vikings 32-29.", "verdict": "CONTRADICTED", "evidence": "Vikings 32 @ 49ers 29"},
        {"claim": "Unrelated line.", "verdict": "SUPPORTED", "evidence": "x"},
    ]}
    row = e2.score_fact_answer(case, answer, True)
    assert row["score"] == 1.0 and row["verdict"] == "CONTRADICTED"
    assert row["evidence_quote"].startswith("Vikings 32")
    wrong = {"claims": [{"claim": "The 49ers beat the Vikings 32-29.", "verdict": "SUPPORTED", "evidence": "x"}]}
    assert e2.score_fact_answer(case, wrong, True)["score"] == 0.0
    assert e2.score_fact_answer(case, None, False)["score"] == 0.0
    assert e2.score_fact_answer(case, {"claims": [{"claim": "A different sentence entirely.", "verdict": "SUPPORTED"}]}, True)["score"] == 0.0


def test_claim_similarity_and_match_claim():
    assert e2.claim_similarity("The Bears ran for 219 yards against Carolina.",
                               "The Bears ran for 219 yards against Carolina.") == 1.0
    claims = [{"claim": "Green Bay, Dallas and Atlanta all won by running.", "verdict": "CONTRADICTED"},
              {"claim": "The weather was cold.", "verdict": "UNSUPPORTED"}]
    matched, sim = e2.match_claim(claims, "Green Bay, Dallas and Atlanta all won their openers by running the football.")
    assert matched["verdict"] == "CONTRADICTED" and sim >= 0.45


# ------------------------------------------------------------------------------ budget helpers


def test_usage_window_guard_flags_each_window():
    usage = {"windows": {"rolling": {"percent": 10}, "weekly": {"percent": 85},
                         "monthly": {"percent": 46}}}
    assert e2.check_usage_windows(usage) is None
    assert "weekly" in e2.check_usage_windows(usage, weekly=85)
    assert "rolling" in e2.check_usage_windows(usage, rolling=10)
    assert "monthly" in e2.check_usage_windows(usage, monthly=40)
    assert e2.check_usage_windows({"error": "no key"}) is None


def test_live_runner_ceiling_and_ledger_delta(tmp_path):
    ledger = tmp_path / "go_allowance.jsonl"
    ledger.write_text(
        json.dumps({"label": "other", "model": "x", "list_cost_usd": 9.0, "allowance_usd": 9.0}) + "\n"
        + json.dumps({"label": "e2_prompt_opt", "model": "deepseek-v4.1-flash", "list_cost_usd": 0.01,
                      "allowance_usd": 0.005, "input_tokens": 100, "cached_tokens": 10,
                      "output_tokens": 5}) + "\n",
        encoding="utf-8",
    )
    start = 1  # only our label line is after this point
    delta = e2.ledger_delta(start, str(ledger))
    assert delta["calls"] == 1 and delta["list_cost_usd"] == 0.01
    assert delta["allowance_usd"] == 0.005 and delta["input_tokens"] == 100

    runner = e2.LiveRunner(max_calls=2, max_list_usd=3.0, workers=1, ledger_path=str(ledger))
    assert runner.can_start_batch(2) is None
    runner.before_call(); runner.before_call()
    assert runner.can_start_batch(1) and "ceiling" in runner.can_start_batch(1)
    with pytest.raises(e2.BudgetExceeded):
        runner.before_call()

    runner2 = e2.LiveRunner(max_calls=10, max_list_usd=0.005, workers=1, ledger_path=str(ledger))
    assert runner2.can_start_batch(1) is None  # no new ledger lines after start => $0
    # simulate cost reached
    with open(ledger, "a", encoding="utf-8") as f:
        f.write(json.dumps({"label": "e2_prompt_opt", "model": "m", "list_cost_usd": 0.01,
                            "allowance_usd": 0.005}) + "\n")
    assert "list-cost" in runner2.can_start_batch(1)


# ------------------------------------------------------------------------- optimizer loop (fakes)


_BLOCK_MARKERS = {
    "record_tied": "the record is TIED",
    "definition_note": "scale_note explains",
    "single_game_rate": "Single-game totals vs season rates",
    "invented_person": "Known people vs invented people",
    "wrong_name_identity": "Names and game results",
}


def _fake_fact_answer(case, rubric):
    """Deterministic fake metric behaviour keyed by blocks present in the candidate rubric."""
    expected = case["expected"]
    wrong = {"SUPPORTED": "CONTRADICTED", "CONTRADICTED": "UNSUPPORTED",
             "UNSUPPORTED": "SUPPORTED"}[expected]
    needs = {
        "dev-davis-record-broken": "record_tied",
        "dev-davis-record-tied": "record_tied",
        "dev-jason-rivers-name": "wrong_name_identity",
        "dev-invented-receiver": "invented_person",
        # baseline is wrong on these held-out cases too; invented_person fixes one, and the
        # other blocks are not selected by the dev split.
        "heldout-dan-quinn": "invented_person",
        "heldout-bears-219": "single_game_rate",
        "heldout-trench-edge-advantage": "definition_note",
    }
    block = needs.get(case["id"])
    verdict = expected if block is None or _BLOCK_MARKERS[block] in rubric else wrong
    return {"case_id": case["id"], "score": 1.0 if verdict == expected else 0.0,
            "expected": expected, "verdict": verdict, "matched_claim": case["claim"],
            "similarity": 1.0, "parse_ok": True, "claims": 1,
            "evidence_quote": "evidence" if verdict == expected and expected != "UNSUPPORTED" else ""}


def test_fact_track_selects_dev_winner_and_reports_heldout(monkeypatch):
    import tools.e2_prompt_opt as mod

    def fake_call(client, model, rubric, case):
        return _fake_fact_answer(case, rubric)

    monkeypatch.setattr(mod, "ask_fact_candidate", fake_call)
    runner = _FakeRunner()
    result = mod.run_fact_gate_track(live=True, runner=runner, model="fake-go-model")

    assert result["no_auto_apply"] is True
    assert result["fixture"]["counts"] == {"dev": 12, "heldout": 8}
    assert result["dev"]["baseline"]["accuracy"] == pytest.approx(8 / 12, abs=1e-4)
    assert result["dev"]["record_tied"]["accuracy"] == pytest.approx(10 / 12, abs=1e-4)
    assert result["selected_dev_program"]["id"] == "record_tied+invented_person"
    assert result["dev"][result["selected_dev_program"]["id"]]["accuracy"] == pytest.approx(11 / 12, abs=1e-4)
    assert result["heldout"]["baseline"]["accuracy"] == pytest.approx(5 / 8, abs=1e-4)
    assert result["heldout"]["record_tied+invented_person"]["accuracy"] == pytest.approx(6 / 8, abs=1e-4)
    assert result["heldout_result"]["winner"] == "selected"
    assert result["heldout_result"]["delta_accuracy"] == pytest.approx(0.125)
    # baseline + 5 singles + 1 combo on dev, baseline + selected on heldout
    assert runner.calls_started == (1 + len(mod.FACT_GATE_MUTATIONS) + 1) * 12 + 2 * 8
    assert result["status"] == "ok"


def test_fact_track_baseline_wins_when_no_candidate_improves(monkeypatch):
    import tools.e2_prompt_opt as mod

    def always_correct(client, model, rubric, case):
        return {"case_id": case["id"], "score": 1.0, "expected": case["expected"],
                "verdict": case["expected"], "matched_claim": case["claim"], "similarity": 1.0,
                "parse_ok": True, "claims": 1, "evidence_quote": "x"}

    monkeypatch.setattr(mod, "ask_fact_candidate", always_correct)
    runner = _FakeRunner()
    result = mod.run_fact_gate_track(live=True, runner=runner, model="fake-go-model")
    assert result["selected_dev_program"]["id"] == "baseline"
    assert result["heldout_result"]["winner"] == "baseline-unchanged"
    assert result["heldout_result"]["delta_accuracy"] == 0.0
    # identical candidate on heldout is only evaluated once
    assert set(result["heldout"]) == {"baseline", "_details"}


def _wire_score_rows(block_present: bool):
    return block_present


def _fake_wire_posts(prompt, blocks):
    """Fake post outputs: baseline is clean but flat/formulaic; format_variety improves the
    real-X format shares and removes a stock phrase."""
    n = prompt["n"]
    kind = prompt["kind"]
    if "beat_texture" in blocks and kind == "BEAT":
        text = f"Observed from the sideline: the {n} detail nobody else has."
        return {"n": n, "kind": kind, "archetype": prompt["archetype"], "text": text,
                "structured": True, "problems": [], "calls": 1}
    if "format_variety" in blocks:
        variants = [
            f"Watched the tape — this {n} is real #NFL",
            f"Question for the timeline: who {n} actually stops next week?",
            f"whole game flipped on {n}\non one snap",
            f"yep {n}",
        ]
        text = variants[n % len(variants)]
        return {"n": n, "kind": kind, "archetype": prompt["archetype"], "text": text,
                "structured": True, "problems": [], "calls": 1}
    if "fresh_openers" in blocks:
        text = f"The detail everyone missed: {n} changed the game"
        return {"n": n, "kind": kind, "archetype": prompt["archetype"], "text": text,
                "structured": True, "problems": [], "calls": 1}
    text = f"I feel like this aura thing is bad for {n} and it is cinema"
    return {"n": n, "kind": kind, "archetype": prompt["archetype"], "text": text,
            "structured": True, "problems": [], "calls": 1}


def test_wire_track_selects_dev_winner_and_writes_blind_packet(monkeypatch, tmp_path):
    import tools.e2_prompt_opt as mod

    def fake_post_runner(runner, client, model, program, prompt, post):
        runner.before_call()
        return _fake_wire_posts(prompt, program["blocks"])

    monkeypatch.setattr(mod, "_wire_post_runner", fake_post_runner)
    runner = _FakeRunner()
    result = mod.run_agent_wire_track(live=True, runner=runner, model="fake-go-model",
                                      out_dir=str(tmp_path), write_blind=True)

    assert result["no_auto_apply"] is True
    assert result["benchmark"]["dev"] == 10 and result["benchmark"]["heldout"] == 8
    assert result["e1_manifest"]["week_is_heldout"] is True
    assert result["selected_dev_program"]["id"] == "format_variety"
    assert result["heldout_result"]["winner"] == "selected"
    assert result["heldout_result"]["delta_score"] > 0
    assert result["dev"]["format_variety"]["components"]["structured_rate"] == 1.0
    assert result["dev"]["format_variety"]["components"]["cliche_score"] > result["dev"]["baseline"]["components"]["cliche_score"]
    # blind packet hides baseline/candidate labels and model ids; key records them
    packet = tmp_path / "agent_wire_heldout_blind.md"
    key = tmp_path / "agent_wire_heldout_key.json"
    sheet = tmp_path / "agent_wire_heldout_sheet.csv"
    assert packet.exists() and key.exists() and sheet.exists()
    packet_text = packet.read_text(encoding="utf-8")
    assert "fake-go-model" not in packet_text and "baseline" not in packet_text.lower()
    assert "candidate" not in packet_text.lower()
    key_data = json.loads(key.read_text(encoding="utf-8"))
    assert key_data["candidate_id"] == "format_variety"
    assert set(key_data["pairs"]) == {str(n) for n in _wire_split()["heldout"]}


def test_wire_track_baseline_wins_when_no_improvement(monkeypatch, tmp_path):
    import tools.e2_prompt_opt as mod

    def same_runner(runner, client, model, program, prompt, post):
        runner.before_call()
        return {"n": prompt["n"], "kind": prompt["kind"], "archetype": prompt["archetype"],
                "text": "identical post for every candidate", "structured": True,
                "problems": [], "calls": 1}

    monkeypatch.setattr(mod, "_wire_post_runner", same_runner)
    result = mod.run_agent_wire_track(live=True, runner=_FakeRunner(), model="fake-go-model",
                                      out_dir=str(tmp_path), write_blind=False)
    assert result["selected_dev_program"]["id"] == "baseline"
    assert result["heldout_result"]["winner"] == "baseline-unchanged"
    assert "blind_read" not in result


# ------------------------------------------------------------------------ offline / no network


def test_wire_scorer_components_and_cliches():
    good = [
        {"text": "Watched the tape — this is real #NFL", "structured": True, "problems": []},
        {"text": "Who actually stops them next week?", "structured": True, "problems": []},
        {"text": "whole game flipped\non one snap #Team", "structured": True, "problems": []},
        {"text": "yep", "structured": True, "problems": []},
    ]
    bad = [{"text": f"pure cinema aura tuddies {i} {i+1} {i+2}", "structured": False,
            "problems": ["over 280"]} for i in range(4)]
    g = e2.score_wire_posts(good)
    b = e2.score_wire_posts(bad)
    assert g["score"] > b["score"]
    assert g["shares"]["hashtag_share"] > 0 and g["shares"]["multiline_share"] > 0
    assert g["shares"]["question_share"] > 0
    assert b["shares"]["cliche_post_share"] == 1.0
    assert b["components"]["structured_rate"] == 0.0 and b["components"]["guard_clean_rate"] == 0.0
    assert e2._cliche_hits("That is pure cinema") == ["cinema"]


def test_offline_run_makes_no_network_call_and_is_deterministic(monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError("network call made in offline mode")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)
    one = e2.run_offline()
    two = e2.run_offline()
    one.pop("created", None)
    two.pop("created", None)
    assert one == two
    assert one["mode"] == "offline" and one["no_auto_apply"] is True
    fg = one["fact_gate"]
    assert fg["status"] == "offline-validation-only"
    assert len(fg["candidate_programs"]) == 1 + len(e2.FACT_GATE_MUTATIONS)
    assert fg["fixture"]["counts"] == {"dev": 12, "heldout": 8}
    aw = one["agent_wire"]
    assert aw["status"] == "offline-validation-only"
    assert aw["e1_manifest"]["week_is_heldout"] is True
    assert len(aw["dev_prompt_hashes"]) == 10 and len(aw["heldout_prompt_hashes"]) == 8
    assert set(aw["captured_baselines"]) == {"gemini-3.8-flash", "glm-5.3-flash",
                                             "muse-spark-1.3-contributor"}
    assert aw["captured_baselines"]["glm-5.3-flash"]["scored_posts"] == 18


def test_cli_offline_fact_gate_track_writes_json(tmp_path):
    out = tmp_path / "fact.json"
    rc = e2.main(["fact-gate", "--offline", "--out", str(out)])
    assert rc == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["track"] == "fact-gate" and data["live"] is False
    assert data["no_auto_apply"] is True
    assert len(data["candidate_programs"]) == 6


def test_cli_live_refuses_non_go_model(tmp_path):
    out = tmp_path / "bad.json"
    with pytest.raises(ValueError, match="Go model"):
        e2.run_live(advice_fact_model="gemini-3.8-flash", out_dir=str(tmp_path))
    assert not out.exists()


def test_live_run_refuses_when_usage_window_guard_trips(monkeypatch, tmp_path):
    usage = {"windows": {"rolling": {"percent": 10}, "weekly": {"percent": 97},
                         "monthly": {"percent": 50}}}
    monkeypatch.setattr(e2, "snapshot_go_usage", lambda: usage)
    with pytest.raises(e2.BudgetExceeded, match="weekly"):
        e2.run_live(out_dir=str(tmp_path))
