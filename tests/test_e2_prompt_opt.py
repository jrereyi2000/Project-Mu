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
    ]
    for shape in refused:
        assert e2.check_usage_windows(shape), shape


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


def test_fact_scorer_is_order_independent_and_key_token_guarded():
    data = _fact_data()
    for case in data["cases"]:
        claim = case["claim"]
        key_phrase = " ".join(case["key_tokens"])
        target_tokens = e2._norm_tokens(claim)
        key_set = set(e2._norm_tokens(key_phrase))
        other = [t for t in target_tokens if t not in key_set]
        other_claim = " ".join(other) or claim
        if case["expected"] == "CONTRADICTED":
            claims = [
                {"claim": key_phrase, "verdict": "CONTRADICTED", "evidence": "e"},
                {"claim": other_claim, "verdict": "SUPPORTED", "evidence": "e"},
            ]
            for order in (claims, claims[::-1]):
                row = e2.score_fact_answer(case, {"claims": order}, True)
                assert row["score"] == 1.0, (case["id"], order, row)
                assert len(row["normalized_claims"]) == 2
            all_supported = [{"claim": c["claim"], "verdict": "SUPPORTED", "evidence": "e"} for c in claims]
            assert e2.score_fact_answer(case, {"claims": all_supported}, True)["score"] == 0.0
            # A contradiction on a fragment that does not cover the false part must not pass.
            unrelated = other[0] if other else "unrelated"
            bad = [
                {"claim": key_phrase, "verdict": "SUPPORTED", "evidence": "e"},
                {"claim": unrelated, "verdict": "CONTRADICTED", "evidence": "e"},
            ]
            for order in (bad, bad[::-1]):
                assert e2.score_fact_answer(case, {"claims": order}, True)["score"] == 0.0
        elif case["expected"] == "SUPPORTED":
            claims = [
                {"claim": key_phrase, "verdict": "SUPPORTED", "evidence": "e"},
                {"claim": other_claim, "verdict": "SUPPORTED", "evidence": "e"},
            ]
            for order in (claims, claims[::-1]):
                assert e2.score_fact_answer(case, {"claims": order}, True)["score"] == 1.0
            bad = [
                {"claim": key_phrase, "verdict": "CONTRADICTED", "evidence": "e"},
                {"claim": other_claim, "verdict": "SUPPORTED", "evidence": "e"},
            ]
            assert e2.score_fact_answer(case, {"claims": bad}, True)["score"] == 0.0
        else:
            unsupported = [{"claim": claim, "verdict": "UNSUPPORTED", "evidence": "e"}]
            assert e2.score_fact_answer(case, {"claims": unsupported}, True)["score"] == 1.0
            bad = [
                {"claim": claim, "verdict": "CONTRADICTED", "evidence": "e"},
                {"claim": claim, "verdict": "UNSUPPORTED", "evidence": "e"},
            ]
            assert e2.score_fact_answer(case, {"claims": bad}, True)["score"] == 0.0


def test_fact_fixture_evidence_has_no_label_commentary():
    forbidden = ("supported", "contradicted", "unsupported", "won by throwing",
                 "no isaiah carson appears", "label_basis", "expected verdict")
    for case in _fact_data()["cases"]:
        low = case["evidence"].lower()
        for phrase in forbidden:
            assert phrase not in low, (case["id"], phrase)


def test_candidate_blocks_do_not_restate_heldout_cases():
    forbidden = ("trench_edge_ovr", "head_coaches", "bears-219", "dan-quinn",
                 "gb-dal-atl-running", "afc-west-1-0")
    for table in (e2.FACT_GATE_MUTATIONS, e2.AGENT_WIRE_MUTATIONS):
        for bid, text in table.items():
            low = text.lower()
            for phrase in forbidden:
                assert phrase not in low, (bid, phrase)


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
