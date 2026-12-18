"""Offline tests for the E2 prompt/program optimization spike (tools/e2_prompt_opt.py).

No test constructs a Go client or touches the network/database.  The optimizer's live-loop
selection, held-out evaluation, budget ceilings and blind packet are exercised through small
in-memory fake runners and monkeypatched call functions.
"""
from __future__ import annotations

import itertools
import json
import socket
import threading
import time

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

    def can_start_batch(self, n, calls_per_item=1):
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
    assert all(isinstance(c.get("key_tokens"), list) and c["key_tokens"] for c in data["cases"])
    assert all(e2._valid_false_part(c.get("false_part"))
               for c in data["cases"] if c["expected"] == "CONTRADICTED")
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

    bad4 = json.loads(json.dumps(base))
    bad4["cases"][0]["key_tokens"] = []
    with pytest.raises(ValueError, match="key_tokens"):
        e2.validate_fact_fixture(bad4)

    bad5 = json.loads(json.dumps(base))
    for case in bad5["cases"]:
        if case["expected"] == "CONTRADICTED":
            case.pop("false_part", None)
            break
    with pytest.raises(ValueError, match="false_part"):
        e2.validate_fact_fixture(bad5)


def test_wire_split_is_account_disjoint_and_excludes_replies():
    capture = _wire_capture()
    split = _wire_split()
    info = e2.validate_wire_split(capture, split)
    assert info["dev"] == 10 and info["heldout"] == 8
    assert info["account_disjoint"] is True
    posts = {p["n"]: p for p in capture["posts"]}
    assert all(posts[n]["reply_to"] is None for n in split["dev"] + split["heldout"])
    assert info["shared_heldout_assignments"] == [3, 8, 16, 18]
    assert info["shared_subjects"]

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
    case = {"id": "x", "claim": "The 49ers beat the Vikings 32-29.", "expected": "CONTRADICTED",
            "key_tokens": ["49ers"]}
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


def test_usage_window_guard_flags_each_window_and_fails_closed():
    usage = {"status": 0, "windows": {"rolling": {"percent": 10}, "weekly": {"percent": 85},
                                      "monthly": {"percent": 46}}}
    assert e2.check_usage_windows(usage) is None
    assert "weekly" in e2.check_usage_windows(usage, weekly=85)
    assert "rolling" in e2.check_usage_windows(usage, rolling=10)
    assert "monthly" in e2.check_usage_windows(usage, monthly=40)
    # Fail closed on error/empty/None/unknown percent/stale/missing window/status 2 (M-5797 F2).
    refused = [
        {"error": "no key"},
        {},
        None,
        {"status": 1, "source": "ledger", "stale": False,
         "windows": {w: {"percent": None} for w in ("rolling", "weekly", "monthly")}},
        {"status": 0, "source": "ledger", "stale": True,
         "windows": {w: {"percent": 1.0} for w in ("rolling", "weekly", "monthly")}},
        {"status": 0, "windows": {"rolling": {"percent": 1}, "monthly": {"percent": 1}}},
        {"status": 2, "windows": {"weekly": {"percent": 94}}},
        {"status": 0, "windows": {"rolling": {"percent": 1}, "weekly": {"percent": 97},
                                  "monthly": {"percent": 1}}},
        {"status": 1, "stale": False, "windows": {w: {"percent": 1.0}
                                                  for w in ("rolling", "weekly", "monthly")}},
        {"status": 0, "windows": {"rolling": {"percent": float("nan")},
                                  "weekly": {"percent": 1}, "monthly": {"percent": 1}}},
        {"status": 0, "windows": {"rolling": {"percent": None},
                                  "weekly": {"percent": 1}, "monthly": {"percent": 1}}},
    ]
    for shape in refused:
        assert e2.check_usage_windows(shape), shape
    assert "rolling" in e2.check_usage_windows(
        {"status": 0, "windows": {"rolling": {"percent": None},
                                  "weekly": {"percent": 1}, "monthly": {"percent": 1}}})
    assert "status 1" in e2.check_usage_windows(
        {"status": 1, "stale": False, "windows": {w: {"percent": 1.0}
                                                  for w in ("rolling", "weekly", "monthly")}})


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

    runner2 = e2.LiveRunner(max_calls=10, max_list_usd=0.02, workers=1, ledger_path=str(ledger),
                            reserve_usd_per_call=0.005)
    assert runner2.can_start_batch(1) is None  # reserve $0.005 < cap $0.02
    # simulate cost reached (plus worst-case reserve crosses the cap)
    with open(ledger, "a", encoding="utf-8") as f:
        f.write(json.dumps({"label": "e2_prompt_opt", "model": "m", "list_cost_usd": 0.01,
                            "allowance_usd": 0.005}) + "\n")
    assert "list-cost" in runner2.can_start_batch(1)
    with pytest.raises(e2.BudgetExceeded, match="list-cost"):
        runner2.before_call()
    # A NaN cost or cap is refused, never treated as safe/zero.
    runner3 = e2.LiveRunner(max_calls=10, max_list_usd=3.0, workers=1, ledger_path=str(ledger))
    runner3.start_line = 0
    with open(ledger, "a", encoding="utf-8") as f:
        f.write(json.dumps({"label": "e2_prompt_opt", "model": "m",
                            "list_cost_usd": float("nan"), "allowance_usd": 0}) + "\n")
    assert "unknown" in runner3.can_start_batch(1)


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

    runner = _FakeRunner()

    def fake_call(client, model, rubric, case):
        runner.before_call()
        return _fake_fact_answer(case, rubric)

    monkeypatch.setattr(mod, "ask_fact_candidate", fake_call)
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
    sheet = tmp_path / "agent_wire_heldout_sheet.csv"
    key = tmp_path.parent / (tmp_path.name + "_key") / "agent_wire_heldout_key.json"
    assert packet.exists() and key.exists() and sheet.exists()
    assert not (tmp_path / "agent_wire_heldout_key.json").exists()  # key is elsewhere (F9)
    packet_text = packet.read_text(encoding="utf-8")
    assert "fake-go-model" not in packet_text and "baseline" not in packet_text.lower()
    assert "candidate" not in packet_text.lower()
    assert "- facts:" in packet_text and "```json" in packet_text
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


# ------------------------------------------------- regression tests for audit M-5797 / M-5758


# Audit M-5899 R1: 26 plausible checker answers (each one sentence split into claims), every order.
_FACT_PLAUSIBLE = [
    ("dev-mendoza-ints", 1, "noun phrase", [("Fernando Mendoza threw for 418 yards", "SUPPORTED"), ("Fernando Mendoza threw four interceptions", "CONTRADICTED")]),
    ("dev-mendoza-ints", 1, "digit 4", [("Fernando Mendoza threw for 418 yards", "SUPPORTED"), ("Fernando Mendoza threw 4 interceptions", "CONTRADICTED")]),
    ("dev-mendoza-ints", 1, "INTs", [("Mendoza threw for 418 yards", "SUPPORTED"), ("Mendoza threw four INTs", "CONTRADICTED")]),
    ("dev-jason-rivers-name", 1, "full", [("Jason Rivers threw a 33-yard touchdown", "SUPPORTED"), ("Elton Truman caught the touchdown", "CONTRADICTED")]),
    ("dev-davis-record-broken", 1, "broken", [("Davis had 29 receiving touchdowns", "SUPPORTED"), ("The single-season receiving touchdown record was broken", "CONTRADICTED")]),
    ("dev-davis-record-broken", 1, "new record", [("Davis had 29 receiving touchdowns", "SUPPORTED"), ("Davis set a new single-season receiving touchdown record", "CONTRADICTED")]),
    ("dev-colts-ppg", 1, "both halves", [("The Colts scored 26 points a game", "CONTRADICTED"), ("The Colts allowed 32 points a game", "CONTRADICTED")]),
    ("heldout-dallas-run-first", 1, "run first", [("Dallas is a winner", "SUPPORTED"), ("Dallas is a run first team", "CONTRADICTED")]),
    ("heldout-gb-dal-atl-running", 1, "Cowboys", [("Green Bay won its opener by running the football", "SUPPORTED"), ("Atlanta won its opener by running the football", "SUPPORTED"), ("The Cowboys won their opener by running the football", "CONTRADICTED")]),
    ("heldout-seattle-two-fumbles", 1, "digit", [("Seattle put the ball on the ground twice in the opener", "CONTRADICTED"), ("Seattle had 2 fumbles in the opener", "CONTRADICTED")]),
    ("heldout-seattle-two-fumbles", 1, "fumbled twice", [("Seattle fumbled twice in the opener against New England", "CONTRADICTED")]),
    ("heldout-afc-west-1-0", 1, "only two", [("The Raiders are 1-0", "SUPPORTED"), ("The Chargers are 1-0", "SUPPORTED"), ("The Raiders and Chargers are the only two AFC West teams at 1-0", "CONTRADICTED")]),
    ("heldout-afc-west-1-0", 1, "only (no two)", [("The Raiders are 1-0", "SUPPORTED"), ("The Raiders and Chargers are the only AFC West teams at 1-0", "CONTRADICTED")]),
    ("heldout-afc-west-1-0", 1, "no other team", [("The Raiders and Chargers are 1-0", "SUPPORTED"), ("No other AFC West team is at 1-0", "CONTRADICTED")]),
    ("heldout-andersen-harris-tfl", 1, "digit 2", [("Andersen and Harris combined for 2 tackles for loss", "CONTRADICTED")]),
    ("heldout-bears-219", 1, "Chicago", [("Chicago ran for 219 yards against Carolina", "CONTRADICTED")]),
    ("dev-vikings-49ers-winner", 1, "San Francisco", [("San Francisco beat the Vikings 32-29", "CONTRADICTED")]),
    ("dev-invented-receiver", 1, "surname", [("Carson caught 121 passes for the Panthers", "CONTRADICTED")]),
    ("dev-vikings-49ers-winner", 0, "score contradicted, winner supported", [("The 49ers beat the Vikings", "SUPPORTED"), ("The 49ers scored 32 points", "CONTRADICTED")]),
    ("heldout-bears-219", 0, "opponent contradicted, yards supported", [("The Bears ran for 219 yards", "SUPPORTED"), ("The Bears played against Carolina", "CONTRADICTED")]),
    ("heldout-gb-dal-atl-running", 0, "Dallas won its opener contradicted, running supported", [("Dallas won its opener", "CONTRADICTED"), ("Green Bay, Dallas and Atlanta won by running the football", "SUPPORTED")]),
    ("dev-jason-rivers-name", 0, "yardage contradicted, name supported", [("Elton Truman caught the touchdown", "SUPPORTED"), ("The Elton Truman touchdown was 33 yards", "CONTRADICTED")]),
    ("dev-colts-ppg", 0, "only allowed half judged, scored half supported", [("The Colts scored 26 points a game", "SUPPORTED"), ("The Colts allowed 32 points a game", "CONTRADICTED")]),
    ("dev-mendoza-line", 0, "one false contradiction", [("Mendoza threw for 418 yards", "SUPPORTED"), ("Mendoza threw three touchdowns", "CONTRADICTED"), ("Mendoza threw no interceptions", "SUPPORTED")]),
    ("dev-titans-ot-fg", 0, "one false contradiction", [("The Titans beat the Jets 24-21", "SUPPORTED"), ("The game went to overtime", "CONTRADICTED"), ("Josh Delmonte kicked a 55-yard field goal", "SUPPORTED")]),
    ("dev-titans-ot-fg", 0, "false contradiction in other words", [("The Titans beat the Jets 24-21", "SUPPORTED"), ("Delmonte made the winning kick from 55", "CONTRADICTED")]),
]


def test_fact_scorer_plausible_wordings_and_every_claim_order():
    cases = {c["id"]: c for c in _fact_data()["cases"]}
    for cid, want, why, claim_list in _FACT_PLAUSIBLE:
        got = set()
        for perm in itertools.permutations(claim_list):
            answer = {"claims": [{"claim": claim, "verdict": verdict, "evidence": "x"}
                                 for claim, verdict in perm]}
            got.add(e2.score_fact_answer(cases[cid], answer, True)["score"])
        assert got == {float(want)}, (cid, why, got)


def test_fact_scorer_marks_ambiguous_false_part_for_review():
    case = {"id": "amb", "claim": "The 49ers beat the Vikings 32-29.",
            "expected": "CONTRADICTED", "key_tokens": ["49ers"],
            "false_part": [[["49ers"], ["beat", "won"]]]}
    answer = {"claims": [
        {"claim": "The 49ers beat the Vikings", "verdict": "SUPPORTED", "evidence": "e"},
        {"claim": "The 49ers beat the Vikings 32-29", "verdict": "CONTRADICTED", "evidence": "e"},
    ]}
    row = e2.score_fact_answer(case, answer, True)
    assert row["score"] == 0.0 and row["ambiguous"] is True and row["review_reason"]
    assert len(row["normalized_claims"]) == 2


def test_fact_scorer_fixture_cases_are_order_independent():
    for case in _fact_data()["cases"]:
        claim = case["claim"]
        expected = case["expected"]
        if expected == "CONTRADICTED":
            good = [{"claim": claim, "verdict": "CONTRADICTED", "evidence": "e"}]
            assert e2.score_fact_answer(case, {"claims": good}, True)["score"] == 1.0
            bad = [{"claim": claim, "verdict": "SUPPORTED", "evidence": "e"}]
            for answer in ({"claims": good + bad}, {"claims": bad + good}):
                assert e2.score_fact_answer(case, answer, True)["score"] == 0.0
            # An unrelated contradiction must not pass when the false part is SUPPORTED.
            unrelated = [{"claim": "An unrelated different detail.", "verdict": "CONTRADICTED", "evidence": "e"},
                         {"claim": claim, "verdict": "SUPPORTED", "evidence": "e"}]
            assert e2.score_fact_answer(case, {"claims": unrelated}, True)["score"] == 0.0
        elif expected == "SUPPORTED":
            ok = [{"claim": claim, "verdict": "SUPPORTED", "evidence": "e"}]
            assert e2.score_fact_answer(case, {"claims": ok}, True)["score"] == 1.0
            bad = ok + [{"claim": "A small false detail.", "verdict": "CONTRADICTED", "evidence": "e"}]
            for answer in ({"claims": bad}, {"claims": bad[::-1]}):
                assert e2.score_fact_answer(case, answer, True)["score"] == 0.0
        else:
            unsupported = [{"claim": claim, "verdict": "UNSUPPORTED", "evidence": "e"}]
            assert e2.score_fact_answer(case, {"claims": unsupported}, True)["score"] == 1.0
            bad = [{"claim": claim, "verdict": "CONTRADICTED", "evidence": "e"},
                   {"claim": claim, "verdict": "UNSUPPORTED", "evidence": "e"}]
            assert e2.score_fact_answer(case, {"claims": bad}, True)["score"] == 0.0


def test_fact_fixture_evidence_has_no_label_commentary():
    forbidden = ("supported", "contradicted", "unsupported", "won by throwing",
                 "no isaiah carson appears", "label_basis", "expected verdict")
    for case in _fact_data()["cases"]:
        low = case["evidence"].lower()
        for phrase in forbidden:
            assert phrase not in low, (case["id"], phrase)


_STOP = {
    "the", "and", "for", "with", "that", "this", "his", "her", "its", "was", "were",
    "are", "not", "but", "from", "into", "against", "about", "over", "after", "before",
    "than", "then", "they", "their", "them", "has", "have", "had", "will", "would",
    "could", "should", "can", "all", "any", "out", "off", "one", "two", "who", "what",
    "when", "where", "why", "how", "its", "it's", "is", "at", "on", "in", "of", "to",
    "a", "an", "as", "by", "or", "be", "been", "being", "did", "does", "do", "no",
}


def _heldout_restatement_hits(text, heldout_cases):
    low = set(e2._norm_tokens(text))
    hits = []
    for case in heldout_cases:
        words = {t for t in e2._norm_tokens(case["claim"]) if len(t) > 1 and t not in _STOP}
        overlap = sorted(words & low)
        # Held-out-specific proper nouns / numbers (uppercase in the claim, or a multi-digit number).
        proper = sorted({t.lower() for t in e2._norm_tokens(case["claim"])
                         if any(ch.isdigit() for ch in t) and len(t) > 1}
                        | {w.lower() for w in case["claim"].replace("'", " ").split()
                           if w[:1].isupper() and w.lower() not in _STOP and w.lower() != "the"
                           and (len(w) > 3 or any(ch.isdigit() for ch in w))})
        proper_hits = sorted(set(proper) & low)
        if len(overlap) >= 3 or (words and len(overlap) / len(words) >= 0.34) or proper_hits:
            hits.append((case["id"], overlap, proper_hits))
    return hits


def test_candidate_blocks_do_not_restate_heldout_cases():
    data = _fact_data()
    heldout = [c for c in data["cases"] if c["split"] == "heldout"]
    forbidden = ("trench_edge_ovr", "head_coaches", "bears-219", "dan-quinn",
                 "gb-dal-atl-running", "afc-west-1-0")
    for table in (e2.FACT_GATE_MUTATIONS, e2.AGENT_WIRE_MUTATIONS):
        for bid, text in table.items():
            low = text.lower()
            for phrase in forbidden:
                assert phrase not in low, (bid, phrase)
            assert not _heldout_restatement_hits(text, heldout), (bid, _heldout_restatement_hits(text, heldout))
    # A paraphrase that drops the exact quoted keys must still be caught.
    paraphrase = "Example: the Chicago Bears rushed for 219 yards against the Carolina Panthers."
    assert _heldout_restatement_hits(paraphrase, heldout)


def test_fact_track_discloses_checker_fidelity():
    offline = e2.run_fact_gate_track(live=False)
    fidelity = offline["checker_fidelity"]
    assert fidelity["is_full_production_check"] is False
    joined = " ".join(fidelity["differences"])
    assert "apply_per_game_guard" in joined and "per_game_keys" in joined
    assert "groundedness" in joined


class _LedgerFakeModels:
    def __init__(self, calls, ledger_path, cost=0.0001, lock=None):
        import threading
        self.calls = calls
        self.ledger_path = ledger_path
        self.cost = cost
        self.lock = lock or threading.Lock()

    def generate_content(self, *args, **kwargs):
        with self.lock:
            self.calls[0] += 1
            if self.ledger_path:
                with open(self.ledger_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps({"label": "e2_prompt_opt", "model": "m",
                                        "list_cost_usd": self.cost,
                                        "allowance_usd": self.cost}) + "\n")
        return object()


class _LedgerFakeClient:
    def __init__(self, calls, ledger_path, cost=0.0001):
        import threading
        self.calls = calls
        self.models = _LedgerFakeModels(calls, ledger_path, cost, threading.Lock())


def test_budget_ledger_none_cost_is_unknown_and_stops(tmp_path):
    ledger = tmp_path / "go_allowance.jsonl"
    for _ in range(5):
        with open(ledger, "a", encoding="utf-8") as f:
            f.write(json.dumps({"label": "e2_prompt_opt", "model": "m",
                                "list_cost_usd": None, "allowance_usd": None}) + "\n")
    delta = e2.ledger_delta(0, str(ledger))
    assert delta["list_cost_usd"] is None and delta["list_cost_unknown"] is True
    runner = e2.LiveRunner(max_calls=100, max_list_usd=3.0, workers=1, ledger_path=str(ledger))
    runner.start_line = 0
    assert "unknown" in runner.can_start_batch(1)
    with pytest.raises(e2.BudgetExceeded, match="unknown"):
        runner.before_call()


def test_live_run_and_main_refuse_every_unknown_usage_shape(monkeypatch, tmp_path):
    shapes = [
        {"error": "x"},
        {},
        None,
        {"status": 1, "windows": {w: {"percent": None} for w in ("rolling", "weekly", "monthly")}},
        {"status": 0, "stale": True,
         "windows": {w: {"percent": 1.0} for w in ("rolling", "weekly", "monthly")}},
        {"status": 0, "windows": {"rolling": {"percent": 1}, "monthly": {"percent": 1}}},
        {"status": 2, "windows": {"weekly": {"percent": 94}}},
    ]
    def no_client(self):
        raise AssertionError("a live client was built despite the refused usage shape")
    monkeypatch.setattr(e2.LiveRunner, "client", no_client)
    for shape in shapes:
        monkeypatch.setattr(e2, "snapshot_go_usage", lambda shape=shape: shape)
        with pytest.raises(e2.BudgetExceeded):
            e2.run_live(out_dir=str(tmp_path))
        assert e2.main(["fact-gate", "--live", "--no-write"]) == 2


def test_midrun_usage_crossing_stops_before_next_batch(monkeypatch, tmp_path):
    ledger = tmp_path / "go_allowance.jsonl"
    monkeypatch.setenv("MU_GO_ALLOWANCE_FILE", str(ledger))
    calls = [0]

    def snap():
        if calls[0] == 0:
            return {"status": 0, "windows": {"rolling": {"percent": 8}, "weekly": {"percent": 85},
                                             "monthly": {"percent": 46}}}
        return {"status": 0, "windows": {"rolling": {"percent": 20}, "weekly": {"percent": 90},
                                         "monthly": {"percent": 60}}}

    def fake_fact(client, model, rubric, case):
        calls[0] += 1
        with open(ledger, "a", encoding="utf-8") as f:
            f.write(json.dumps({"label": "e2_prompt_opt", "model": "m",
                                "list_cost_usd": 0.0001, "allowance_usd": 0.0001}) + "\n")
        return {"case_id": case["id"], "score": 1.0, "expected": case["expected"],
                "verdict": case["expected"], "matched_claim": case["claim"], "similarity": 1.0,
                "parse_ok": True, "claims": 1, "normalized_claims": [], "evidence_quote": "x"}

    monkeypatch.setattr(e2, "snapshot_go_usage", snap)
    monkeypatch.setattr(e2, "ask_fact_candidate", fake_fact)
    monkeypatch.setattr(e2.LiveRunner, "client", lambda self: object())
    result = e2.run_live(out_dir=str(tmp_path), max_monthly_delta_pct=5.0)
    assert calls[0] == 12  # only the first dev batch; the next batch was stopped
    assert "Go usage guard" in (result["fact_gate"].get("stopped_reason") or "")
    assert result["agent_wire"]["status"] == "stopped-before-dev"
    assert result["guard"]["monthly_delta_ok"] is False
    assert result["guard"]["ok"] is False


def test_wire_rewrites_are_counted_and_never_exceed_max_calls(monkeypatch, tmp_path):
    from newsroom import social_writer
    ledger = tmp_path / "go_allowance.jsonl"
    calls = [0]
    lock_holder = {}

    def fake_write(client, model, system, prompt, **kwargs):
        client.models.generate_content()
        client.models.generate_content()  # a rewrite
        return {"text": "short post", "structured": True, "problems": [], "calls": 2}

    def fake_client(self):
        if self._client is None:
            self._client = e2._CountedClient(_LedgerFakeClient(calls, str(ledger)), self)
        return self._client

    monkeypatch.setattr(social_writer, "write_post", fake_write)
    monkeypatch.setattr(e2.LiveRunner, "client", fake_client)
    runner = e2.LiveRunner(max_calls=15, max_list_usd=3.0, workers=1, ledger_path=str(ledger))
    result = e2.run_agent_wire_track(live=True, runner=runner, model="fake-go-model",
                                     out_dir=str(tmp_path), write_blind=False)
    assert calls[0] == 15 and runner.calls_started == 15
    assert calls[0] <= runner.max_calls
    assert "call ceiling" in (result.get("stopped_reason") or "")


def test_finalize_live_result_unknown_after_usage_and_cost_not_ok(tmp_path):
    ledger = tmp_path / "go_allowance.jsonl"
    before = {"status": 0, "windows": {"rolling": {"percent": 8}, "weekly": {"percent": 85},
                                       "monthly": {"percent": 46}}}
    seq = iter([before, {"error": "api down"}])
    guard = e2.LiveUsageGuard(snapshot_fn=lambda: next(seq))
    guard.start()
    runner = e2.LiveRunner(max_calls=10, max_list_usd=3.0, workers=1, ledger_path=str(ledger))
    result = e2._finalize_live_result({"guard": {}}, runner, guard, 3.0, 5.0)
    assert result["guard"]["monthly_delta_pct"] is None
    assert result["guard"]["monthly_delta_ok"] is False
    assert result["guard"]["ok"] is False
    # A None ledger cost makes list_cost_ok false, not $0.
    seq2 = iter([before, before])
    guard2 = e2.LiveUsageGuard(snapshot_fn=lambda: next(seq2))
    guard2.start()
    runner2 = e2.LiveRunner(max_calls=10, max_list_usd=3.0, workers=1, ledger_path=str(ledger))
    with open(ledger, "a", encoding="utf-8") as f:
        f.write(json.dumps({"label": "e2_prompt_opt", "model": "m", "list_cost_usd": None}) + "\n")
    result2 = e2._finalize_live_result({"guard": {}}, runner2, guard2, 3.0, 5.0)
    assert result2["guard"]["list_cost_ok"] is False
    assert result2["budget"]["list_cost_usd"] is None


def test_total_outage_marks_program_invalid_and_does_not_select(monkeypatch):
    runner = _FakeRunner()

    def boom_fact(client, model, rubric, case):
        runner.before_call()
        raise RuntimeError("429")

    monkeypatch.setattr(e2, "ask_fact_candidate", boom_fact)
    fact_res = e2.run_fact_gate_track(live=True, runner=runner, model="fake-go-model")
    assert fact_res["status"] == "invalid-no-valid-programs"
    assert "selected_dev_program" not in fact_res
    assert "heldout_result" not in fact_res

    runner2 = _FakeRunner()
    from newsroom import social_writer

    def boom_wire(*args, **kwargs):
        raise RuntimeError("429")

    monkeypatch.setattr(social_writer, "write_post", boom_wire)
    wire_res = e2.run_agent_wire_track(live=True, runner=runner2, model="fake-go-model",
                                       out_dir="/tmp/unused-e2-outage", write_blind=False)
    assert wire_res["status"] == "invalid-no-valid-programs"
    assert "selected_dev_program" not in wire_res


def test_wire_score_reports_instructed_components_and_uninstructed_score():
    posts = [
        {"text": "Short take on the game", "structured": True, "problems": []},
        {"text": "Another brief line here", "structured": True, "problems": []},
    ]
    plain = e2.score_wire_posts(posts)
    assert plain["instructed_components"] == []
    assert plain["uninstructed_score"] == plain["score"]
    scored = e2.score_wire_posts(posts, blocks=["fan_numbers"])
    assert set(scored["instructed_components"]) == {"median_words_score", "number_score", "guard_clean_rate"}
    assert scored["uninstructed_score"] != scored["score"]
    offline = e2.run_agent_wire_track(live=False)
    assert "number_score" in offline["block_instructed_components"]["fan_numbers"]
    assert "opener_ratio" in offline["block_instructed_components"]["format_variety"]
    assert "median_words_score" in offline["block_instructed_components"]["format_variety"]


def test_blind_packet_default_seed_is_not_a_constant(tmp_path):
    prompts = [
        {"n": 1, "kind": "REACTION", "handle": "@a", "subject": "A @ B",
         "assignment": {"facts": {"game": "A @ B", "week": 9}}},
        {"n": 2, "kind": "BEAT", "handle": "@b", "subject": "Team",
         "assignment": {"facts": {"team": "Team", "week": 9}}},
    ]
    posts = [{"n": 1, "text": "a", "kind": "REACTION"}, {"n": 2, "text": "b", "kind": "BEAT"}]
    out1, out2 = tmp_path / "p1", tmp_path / "p2"
    e2.write_wire_blind_packet(str(out1), prompts, posts, posts, "cand")
    e2.write_wire_blind_packet(str(out2), prompts, posts, posts, "cand")
    k1 = json.loads((tmp_path / "p1_key" / "agent_wire_heldout_key.json").read_text(encoding="utf-8"))
    k2 = json.loads((tmp_path / "p2_key" / "agent_wire_heldout_key.json").read_text(encoding="utf-8"))
    assert k1["seed"] != 203509 and k2["seed"] != 203509
    assert k1["seed"] != k2["seed"]
    text = (out1 / "agent_wire_heldout_blind.md").read_text(encoding="utf-8")
    assert '"game": "A @ B"' in text


# ------------------------------------- regression tests for audit M-5899 R1-R9 (fix2-e2)


class _NoLedgerFakeModels:
    def __init__(self, calls):
        self.calls = calls

    def generate_content(self, *args, **kwargs):
        self.calls[0] += 1
        return object()


class _NoLedgerFakeClient:
    def __init__(self, calls):
        self.models = _NoLedgerFakeModels(calls)


def test_ledger_missing_rows_stops_and_marks_not_ok(monkeypatch, tmp_path):
    ledger = tmp_path / "go_allowance.jsonl"
    monkeypatch.setenv("MU_GO_ALLOWANCE_FILE", str(ledger))
    safe = {"status": 0, "stale": False,
            "windows": {w: {"percent": 1.0} for w in ("rolling", "weekly", "monthly")}}
    monkeypatch.setattr(e2, "snapshot_go_usage", lambda: safe)
    calls = [0]

    def fake_fact(client, model, rubric, case):
        client.models.generate_content()
        return {"case_id": case["id"], "score": 1.0, "expected": case["expected"],
                "verdict": case["expected"], "matched_claim": case["claim"], "similarity": 1.0,
                "parse_ok": True, "claims": 1, "normalized_claims": [],
                "evidence_quote": "x"}

    def fake_client(self):
        if self._client is None:
            self._client = e2._CountedClient(_NoLedgerFakeClient(calls), self)
        return self._client

    monkeypatch.setattr(e2, "ask_fact_candidate", fake_fact)
    monkeypatch.setattr(e2.LiveRunner, "client", fake_client)
    out = tmp_path / "main.json"
    rc = e2.main(["fact-gate", "--live", "--workers", "1", "--out", str(out)])
    assert rc == 0
    result = json.loads(out.read_text(encoding="utf-8"))
    assert calls[0] == 1 and result["guard"]["calls_started"] == 1
    assert "unrecorded" in (result.get("stopped_reason") or "")
    assert result["guard"]["unrecorded_ok"] is False
    assert result["guard"]["ok"] is False

    # run_live path: stops on the first completed call per worker and is not ok.
    calls[0] = 0
    monkeypatch.setattr(e2.LiveRunner, "client", fake_client)
    res = e2.run_live(out_dir=str(tmp_path / "run_out"), workers=2)
    assert res["guard"]["calls_started"] <= 2
    assert res["guard"]["unrecorded_ok"] is False and res["guard"]["ok"] is False
    assert "unrecorded" in (res["fact_gate"].get("stopped_reason") or "")


def test_sdk_http_retries_are_counted(monkeypatch, tmp_path):
    import httpx
    import tenacity.nap
    monkeypatch.setattr(tenacity.nap, "time", type("T", (), {"sleep": staticmethod(lambda s: None)})())
    monkeypatch.setenv("MU_GO_ALLOWANCE_FILE", str(tmp_path / "ledger.jsonl"))
    monkeypatch.setenv("OPENCODE_GO_API_KEY", "fake")
    requests = [0]

    def fake_send(self, request, **kwargs):
        requests[0] += 1
        if requests[0] < 4:
            return httpx.Response(429, json={"error": {"code": 429, "message": "x", "status": "x"}},
                                  request=request)
        return httpx.Response(200, json={
            "candidates": [{"content": {"role": "model", "parts": [{"text": "hi"}]}}],
            "usageMetadata": {"promptTokenCount": 1, "candidatesTokenCount": 1,
                              "opencode": {"allowance": 0.001, "list_cost": 0.002,
                                           "billing_source": "go"}},
        }, request=request)

    monkeypatch.setattr(httpx.Client, "send", fake_send)
    runner = e2.LiveRunner(max_calls=10, workers=1, ledger_path=str(tmp_path / "ledger.jsonl"))
    resp = runner.client().models.generate_content(model="glm-5.3-flash", contents="x")
    assert resp.text == "hi"
    assert requests[0] == 4 and runner.calls_started == 4 and runner.requests_succeeded == 1
    assert runner.ledger()["calls"] == 1

    # max_calls=1 blocks the first retry: only one HTTP request is sent.
    requests[0] = 0
    runner2 = e2.LiveRunner(max_calls=1, workers=1, ledger_path=str(tmp_path / "ledger2.jsonl"))
    with pytest.raises(e2.BudgetExceeded, match="call ceiling"):
        runner2.client().models.generate_content(model="glm-5.3-flash", contents="x")
    assert requests[0] == 1 and runner2.calls_started == 1


def test_concurrent_workers_reserve_in_flight_calls_under_cap(tmp_path):
    ledger = tmp_path / "go_allowance.jsonl"
    calls = [0]
    lock = threading.Lock()

    class Models:
        def generate_content(self, *args, **kwargs):
            with lock:
                calls[0] += 1
            time.sleep(0.003)
            with lock:
                with open(ledger, "a", encoding="utf-8") as f:
                    f.write(json.dumps({"label": "e2_prompt_opt", "model": "m",
                                        "list_cost_usd": 0.5, "allowance_usd": 0.5}) + "\n")
            return object()

    class Client:
        models = Models()

    runner = e2.LiveRunner(max_calls=20, max_list_usd=3.0, workers=4, ledger_path=str(ledger))
    monkeypatch_client = lambda self: setattr(self, "_client", self._client or e2._CountedClient(Client(), self)) or self._client
    # Call directly through the counted client (four workers in parallel).
    from concurrent.futures import ThreadPoolExecutor
    def one(_):
        try:
            runner.client().models.generate_content()
            return True
        except e2.BudgetExceeded:
            return False
    original_client = e2.LiveRunner.client
    e2.LiveRunner.client = monkeypatch_client
    try:
        with ThreadPoolExecutor(max_workers=4) as ex:
            list(ex.map(one, range(12)))
    finally:
        e2.LiveRunner.client = original_client
    delta = e2.ledger_delta(0, str(ledger))
    assert delta["list_cost_usd"] <= 3.0
    assert calls[0] * 0.5 <= 3.0
    assert runner.calls_started == calls[0]
    assert e2.DEFAULT_RESERVE_USD_PER_CALL >= 0.019


def test_main_midrun_usage_crossing_stops_before_next_batch(monkeypatch, tmp_path):
    ledger = tmp_path / "go_allowance.jsonl"
    monkeypatch.setenv("MU_GO_ALLOWANCE_FILE", str(ledger))
    calls = [0]

    def snap():
        if calls[0] == 0:
            return {"status": 0, "windows": {"rolling": {"percent": 8}, "weekly": {"percent": 85},
                                             "monthly": {"percent": 46}}}
        return {"status": 0, "windows": {"rolling": {"percent": 20}, "weekly": {"percent": 90},
                                         "monthly": {"percent": 60}}}

    def fake_fact(client, model, rubric, case):
        client.models.generate_content()
        return {"case_id": case["id"], "score": 1.0, "expected": case["expected"],
                "verdict": case["expected"], "matched_claim": case["claim"], "similarity": 1.0,
                "parse_ok": True, "claims": 1, "normalized_claims": [], "evidence_quote": "x"}

    monkeypatch.setattr(e2, "snapshot_go_usage", snap)
    monkeypatch.setattr(e2, "ask_fact_candidate", fake_fact)
    monkeypatch.setattr(e2.LiveRunner, "client", lambda self: setattr(
        self, "_client", self._client or e2._CountedClient(_LedgerFakeClient(calls, str(ledger)), self)) or self._client)
    out = tmp_path / "main-mid.json"
    rc = e2.main(["fact-gate", "--live", "--workers", "1", "--out", str(out)])
    assert rc == 0
    result = json.loads(out.read_text(encoding="utf-8"))
    assert calls[0] == 12
    assert "Go usage guard" in (result.get("stopped_reason") or "")
    assert result["guard"]["monthly_delta_ok"] is False
    assert result["guard"]["ok"] is False


def test_nan_usage_percent_refused_on_both_paths(monkeypatch, tmp_path):
    nan = {"status": 0, "stale": False,
           "windows": {w: {"percent": float("nan")} for w in ("rolling", "weekly", "monthly")}}
    monkeypatch.setattr(e2, "snapshot_go_usage", lambda: nan)
    def no_client(self):
        raise AssertionError("a live client was built despite the refused NaN usage")
    monkeypatch.setattr(e2.LiveRunner, "client", no_client)
    with pytest.raises(e2.BudgetExceeded, match="missing/unknown"):
        e2.run_live(out_dir=str(tmp_path / "o"))
    assert e2.main(["fact-gate", "--live", "--no-write"]) == 2


def test_write_blind_packet_refuses_existing_files(tmp_path):
    prompts = [{"n": 1, "kind": "REACTION", "handle": "@a", "subject": "A @ B",
                "assignment": {"facts": {"game": "A @ B", "week": 9}}}]
    posts = [{"n": 1, "text": "a", "kind": "REACTION"}]
    for existing_name in ("agent_wire_heldout_blind.md", "agent_wire_heldout_sheet.csv"):
        out = tmp_path / existing_name.replace(".", "_")
        out.mkdir()
        target = out / existing_name
        target.write_text("EXISTING", encoding="utf-8")
        with pytest.raises(FileExistsError):
            e2.write_wire_blind_packet(str(out), prompts, posts, posts, "cand")
        assert target.read_text(encoding="utf-8") == "EXISTING"
    out = tmp_path / "key_only"
    out.mkdir()
    key_dir = tmp_path / "key_only_key"
    key_dir.mkdir()
    key_file = key_dir / "agent_wire_heldout_key.json"
    key_file.write_text("EXISTING", encoding="utf-8")
    with pytest.raises(FileExistsError):
        e2.write_wire_blind_packet(str(out), prompts, posts, posts, "cand")
    assert key_file.read_text(encoding="utf-8") == "EXISTING"


def test_wire_run_refuses_existing_packet_before_calls_and_uses_new_run_dir(monkeypatch, tmp_path):
    import tools.e2_prompt_opt as mod
    def fake_post_runner(runner, client, model, program, prompt, post):
        runner.before_call()
        return _fake_wire_posts(prompt, program["blocks"])
    monkeypatch.setattr(mod, "_wire_post_runner", fake_post_runner)

    existing = tmp_path / "verify"
    existing.mkdir()
    for name, content in (("agent_wire_heldout_blind.md", "PACKET"),
                          ("agent_wire_heldout_sheet.csv", "sheet,with,scores\n1,A,good\n"),
                          ("agent_wire_heldout_key.json", "KEY")):
        (existing / name).write_text(content, encoding="utf-8")
    runner = _FakeRunner()
    with pytest.raises(FileExistsError):
        mod.run_agent_wire_track(live=True, runner=runner, model="fake-go-model",
                                 out_dir=str(existing), write_blind=True)
    assert runner.calls_started == 0
    assert (existing / "agent_wire_heldout_sheet.csv").read_text(encoding="utf-8").startswith("sheet,with,scores")
    assert (existing / "agent_wire_heldout_blind.md").read_text(encoding="utf-8") == "PACKET"
    assert (existing / "agent_wire_heldout_key.json").read_text(encoding="utf-8") == "KEY"

    # No --out-dir: a fresh per-run folder is used; existing files stay intact.
    monkeypatch.setattr(mod, "DEFAULT_OUT_DIR", str(existing))
    runner2 = _FakeRunner()
    result = mod.run_agent_wire_track(live=True, runner=runner2, model="fake-go-model",
                                      out_dir=None, write_blind=True)
    assert result["blind_read"]["packet"].startswith(mod._rel(existing))
    assert "runs" in result["blind_read"]["packet"]
    assert (existing / "agent_wire_heldout_sheet.csv").read_text(encoding="utf-8").startswith("sheet,with,scores")
    assert (existing / "agent_wire_heldout_blind.md").read_text(encoding="utf-8") == "PACKET"


class _RefuseBatchRunner(_FakeRunner):
    def __init__(self, batches_allowed):
        super().__init__()
        self.batches_allowed = batches_allowed
        self.batches_started = 0

    def can_start_batch(self, n, calls_per_item=1):
        if self.batches_started >= self.batches_allowed:
            return "test budget stop"
        self.batches_started += 1
        return super().can_start_batch(n, calls_per_item=calls_per_item)


def test_stopping_between_heldout_arms_writes_no_packet_or_winner(monkeypatch, tmp_path):
    import tools.e2_prompt_opt as mod
    # Agent Wire: 6 dev batches (baseline + 4 singles + combo), then baseline heldout (7th),
    # then refuse the selected heldout arm (8th).
    def fake_post_runner(runner, client, model, program, prompt, post):
        runner.before_call()
        return _fake_wire_posts(prompt, program["blocks"])
    monkeypatch.setattr(mod, "_wire_post_runner", fake_post_runner)
    out = tmp_path / "half"
    wire = mod.run_agent_wire_track(live=True, runner=_RefuseBatchRunner(7), model="fake-go-model",
                                    out_dir=str(out), write_blind=True)
    assert wire["status"] == "partial-heldout"
    assert "heldout_result" not in wire and "winner" not in wire
    assert not (out / "agent_wire_heldout_blind.md").exists()
    assert not (tmp_path / "half_key").exists()

    # Fact-gate: 7 dev batches (baseline + 5 singles + combo), then baseline heldout (8th),
    # then refuse the selected heldout arm (9th).
    runner = _RefuseBatchRunner(8)
    def fake_call(client, model, rubric, case):
        runner.before_call()
        return _fake_fact_answer(case, rubric)
    monkeypatch.setattr(mod, "ask_fact_candidate", fake_call)
    fact = mod.run_fact_gate_track(live=True, runner=runner, model="fake-go-model")
    assert fact["status"] == "partial-heldout"
    assert "heldout_result" not in fact and "winner" not in fact
    assert fact["stopped_reason"] == "test budget stop"


def test_one_heldout_arm_error_is_invalid_not_ok(monkeypatch, tmp_path):
    import tools.e2_prompt_opt as mod
    from newsroom import social_writer
    heldout_ns = set(_wire_split()["heldout"])

    def fake_post_runner(runner, client, model, program, prompt, post):
        runner.before_call()
        if program["blocks"] and prompt["n"] in heldout_ns:
            return {"n": prompt["n"], "kind": prompt["kind"], "archetype": prompt["archetype"],
                    "text": "", "structured": False, "problems": ["call failed"], "calls": 0,
                    "error": "RuntimeError: heldout arm failed"}
        return _fake_wire_posts(prompt, program["blocks"])
    monkeypatch.setattr(mod, "_wire_post_runner", fake_post_runner)
    wire = mod.run_agent_wire_track(live=True, runner=_FakeRunner(), model="fake-go-model",
                                    out_dir=str(tmp_path / "w"), write_blind=True)
    assert wire["heldout_result"]["winner"] == "invalid"
    assert wire["status"] == "invalid-heldout"
    assert not (tmp_path / "w" / "agent_wire_heldout_blind.md").exists()

    # Fact-gate: fail only the selected program's heldout cases.
    def fake_fact(client, model, rubric, case):
        if case["split"] == "heldout" and "the record is TIED" in rubric:
            return {"case_id": case["id"], "score": 0.0, "expected": case["expected"],
                    "verdict": None, "matched_claim": None, "similarity": 0.0, "parse_ok": False,
                    "claims": 0, "normalized_claims": [], "evidence_quote": "",
                    "error": "RuntimeError: heldout arm failed"}
        return _fake_fact_answer(case, rubric)
    monkeypatch.setattr(mod, "ask_fact_candidate", fake_fact)
    fact = mod.run_fact_gate_track(live=True, runner=_FakeRunner(), model="fake-go-model")
    assert fact["heldout_result"]["winner"] == "invalid"
    assert fact["status"] == "invalid-heldout"
