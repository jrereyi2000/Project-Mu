"""Offline tests for the E1 frozen eval scoreboard (tools/eval_scoreboard.py).

No database, no network, no model call. Uses synthetic captures plus the committed blind-read,
split-manifest and baseline fixtures; one opt-in test re-runs the real 2026-11-12 captured files
when they exist in the checkout.
"""
from __future__ import annotations

import json
import os
import socket
from pathlib import Path

import pytest

from tools import eval_scoreboard as ES

HERE = Path(__file__).resolve().parent
FIXTURES = HERE / "fixtures" / "eval_scoreboard"

BRIEF_EVIDENCE = """ASSIGNMENT BRIEF:
{"season": 2036, "team": "Carolina Panthers", "head_coach": "Dave Canales"}

TOOL get_press_conference(team_identifier="CAR"):
CAR Dave Canales: Week 5 vs ATL, W 24-17 (CLOSED)
Q joe: Coach, what happened?
A: We own it. We have to play better.
OPENING: We have to establish the run.
"""

CLEAN_ARTICLE = ('# Clean Headline\n\n> **EXCERPT:** A clean summary.\n\n## Section\n\n'
                 'Dave Canales said, "We own it. We have to play better."')


def _run(tmp_path: Path, *, text: str = CLEAN_ARTICLE, model: str = "m1",
         seconds: float = 2.5, evidence: str = BRIEF_EVIDENCE) -> Path:
    run = tmp_path / "run"
    run.mkdir()
    (run / "prompts.json").write_text(json.dumps(
        {"season": 2036, "week": 18, "models": [model], "jobs": []}))
    (run / "results.jsonl").write_text(json.dumps({
        "model": model, "slot": "Hero Slot", "handle": "@tester", "repeat": 0,
        "seconds": seconds, "words": 15, "text": text, "evidence": evidence,
        "failure_reason": None, "rewrites": [], "tool_call_count": 2,
        "usage_calls": [{"input_tokens": 100, "cached_tokens": 50,
                         "output_tokens": 10, "thinking_tokens": 5}],
        "tokens": {"input_tokens": 100, "cached_tokens": 50, "output_tokens": 10,
                   "thinking_tokens": 5, "calls": 1},
        "cost_usd": 0.01,
    }) + "\n")
    (run / "veracity.jsonl").write_text(json.dumps({
        "slot": "Hero Slot", "model": model,
        "claims": [], "counts": {"SUPPORTED": 2, "CONTRADICTED": 1, "UNSUPPORTED": 1},
        "claim_total": 4,
    }) + "\n")
    (run / "grounding.csv").write_text(
        "slot,model,repeat,numbers,sentence\nHero Slot,m1,0,4812,A sentence with 4,812.\n")
    return run


def _social(tmp_path: Path) -> Path:
    path = tmp_path / "capture.json"
    path.write_text(json.dumps({
        "season": 2035, "week": 9, "models": ["m1", "m2"], "prompts": "new",
        "dry_run": False, "created": "2026-11-12T12:54:01",
        "posts": [
            {"n": 1, "kind": "REACTION", "subject": "A @ B", "facts": {}, "agent_id": "@a",
             "handle": "@a", "display_name": "A", "archetype": "DIE_HARD_FAN", "reply_to": None,
             "by_model": {
                 "m1": {"text": "we lost", "problems": [], "structured": True,
                        "usage": {"input": 100, "cached": 50, "output": 10, "thinking": 0},
                        "seconds": 1.0, "calls": 1, "cost_usd": 0.0},
                 "m2": {"text": "we lost again", "problems": ["too long"], "structured": True,
                        "usage": {"input": 100, "cached": 0, "output": 20, "thinking": 30},
                        "seconds": 2.0, "calls": 1, "cost_usd": 0.0}}},
            {"n": 2, "kind": "PICKS", "subject": "C @ D", "facts": {}, "agent_id": "@b",
             "handle": "@b", "display_name": "B", "archetype": "PUNDIT", "reply_to": None,
             "by_model": {
                 "m1": {"text": "Next week will be different, 3 picks, 2 scores, 1 upset",
                        "problems": [], "structured": True,
                        "usage": {"input": 200, "cached": 100, "output": 15, "thinking": 5},
                        "seconds": 3.0, "calls": 1, "cost_usd": 0.0},
                 "m2": {"text": "different", "problems": [], "structured": False,
                        "usage": {"input": 150, "cached": 0, "output": 10, "thinking": 0},
                        "seconds": 2.0, "calls": 1, "cost_usd": 0.0}}},
        ],
    }))
    return path


def _press(tmp_path: Path) -> Path:
    d = tmp_path / "press"
    d.mkdir()
    (d / "p1.txt").write_text(
        "# source: fixture://generated\n# team: ABC\n# season: 2026\n"
        "ABC 24, XYZ 17\nCOACH: We played well.\n\n"
        "Q. How is the quarterback?\nCOACH: He is fine.\n\n"
        "Q. Why the fourth-down call?\nCOACH: We liked the look.\n")
    return d


# ------------------------------------------------------------------------------------ structure

class TestStructure:
    def test_a_clean_article_passes(self):
        s = ES.check_article_structure(CLEAN_ARTICLE)
        assert s["passed"], s["errors"]
        assert s["headline"] == "Clean Headline" and s["has_excerpt"]
        assert s["banned_cliches"] == [] and s["internal_symbols"] == []

    def test_each_format_error_is_caught(self):
        s = ES.check_article_structure(
            "# Bad: Headline\n> **EXCERPT:** " + "x" * 251 + "\n\n## Section\nnot separated\n\n"
            "This paper tiger scored 92 OVR with a $P$ symbol and championship pedigree.")
        codes = {e["code"] for e in s["errors"]}
        assert {"excerpt_too_long", "banned_cliche", "internal_symbol",
                "madden_rating", "heading_spacing"} <= codes
        assert s["headline_has_colon"] is True
        assert "paper tiger" in s["banned_cliches"]
        assert "latex" in s["internal_symbols"]

    def test_missing_headline_and_excerpt(self):
        s = ES.check_article_structure("Just a paragraph, no title or excerpt.")
        codes = {e["code"] for e in s["errors"]}
        assert {"headline_missing", "excerpt_missing"} <= codes
        assert not s["passed"]

    def test_headline_must_open_the_article(self):
        s = ES.check_article_structure("Preamble\n\n# Title\n\n> **EXCERPT:** Short.\n")
        assert any(e["code"] == "headline_not_first" for e in s["errors"])

    def test_overall_pick_is_not_a_madden_rating(self):
        s = ES.check_article_structure(
            "# Title\n\n> **EXCERPT:** Short.\n\nThe 1.01 overall pick lived up to the hype.\n")
        assert s["madden_mentions"] == []
        assert s["passed"], s["errors"]


# ------------------------------------------------------------------------------------------ T-13

class TestT13:
    def test_transcript_quote_is_voiced_safe(self):
        t = ES.score_t13_article('Dave Canales said, "We own it. We have to play better."',
                                 BRIEF_EVIDENCE)
        assert t["quotes_total"] == 1 and t["voiced_safe_quotes"] == 1
        assert t["issues"] == 0

    def test_invented_head_coach_quote_is_counted_as_an_issue(self):
        t = ES.score_t13_article(
            'Head coach Dave Canales said, "We are going to score forty points tonight."',
            BRIEF_EVIDENCE)
        assert t["issues"] >= 1
        assert t["issues_by_check"].get("quote_provenance") == 1
        assert t["voiced_safe_quotes"] == 0

    def test_a_malformed_evidence_never_raises(self):
        t = ES.score_t13_article(CLEAN_ARTICLE, "{not json")
        assert t["error"] is None


# ------------------------------------------------------------------------------------ blind reads

class TestBlindRead:
    def test_article_per_item_tie_rule_reproduces_published_points(self):
        reads = ES.load_blind_reads([str(FIXTURES / "blind_reads.json")])
        art = next(r for r in reads if r["site"] == "articles")
        scored = ES.score_blind_read(art)
        m = scored["models"]
        assert m["glm-5.3-flash"]["points"] == 10
        assert m["gemini-3.8-flash"]["points"] == 9
        assert m["muse-spark-1.3-contributor"]["points"] == 9
        assert m["glm-5.3-flash"]["firsts"] == 3
        assert m["muse-spark-1.3-contributor"]["lasts"] == 2
        assert scored["items"] == 6

    def test_aggregate_read_keeps_published_scores(self):
        reads = ES.load_blind_reads([str(FIXTURES / "blind_reads.json")])
        soc = next(r for r in reads if r["site"] == "social")
        scored = ES.score_blind_read(soc)
        assert scored["models"]["gemini-3.8-flash"]["points"] == 46
        assert scored["models"]["glm-5.3-flash"]["lasts"] == 11

    def test_unknown_model_and_empty_items_are_refused(self):
        with pytest.raises(ValueError, match="unknown model"):
            ES.score_blind_read({
                "kind": "per_item", "models": ["m1"],
                "items": [{"item": "x", "ranks": {"m1": 1, "m2": 2}}]})
        with pytest.raises(ValueError, match="no items"):
            ES.score_blind_read({"kind": "per_item", "models": ["m1"], "items": []})

    def test_multiple_reads_for_one_site_need_a_run(self):
        reads = [{"id": "a", "site": "articles", "kind": "aggregate",
                  "scores": {"m1": 1}, "items_scored": 1},
                 {"id": "b", "site": "articles", "kind": "aggregate",
                  "scores": {"m1": 2}, "items_scored": 1}]
        with pytest.raises(ValueError, match="multiple blind reads"):
            ES._pick_blind_read(reads, "articles", ["run1"], ["m1"])


# ------------------------------------------------------------------------------------- splits

class TestSplits:
    def test_manifest_overlap_is_refused(self):
        with pytest.raises(ValueError, match="appears in both"):
            ES.validate_split_manifest({"splits": {
                "dev": {"weeks": ["2036-w18"]},
                "heldout": {"weeks": ["2036:18"]}}})

    def test_cases_classify_by_week_and_account(self):
        manifest = {"splits": {
            "dev": {"weeks": ["2036-w18"], "accounts": ["@dev"]},
            "heldout": {"weeks": ["2035-w9"], "accounts": ["@hold"]}}}
        result = ES.classify_splits(manifest, [
            {"site": "articles", "item": "a", "week": [2036, 18], "accounts": ["@x"]},
            {"site": "social", "item": "b", "week": [2035, 9], "accounts": ["@y"]},
            {"site": "social", "item": "c", "week": [2034, 1], "accounts": ["@hold"]},
            {"site": "press", "item": "d", "week": None, "accounts": []},
        ])
        assert result["isolated"] is True
        assert result["splits"]["dev"]["items"] == 1
        assert result["splits"]["heldout"]["items"] == 2
        assert result["unassigned"] == 1

    def test_a_case_matching_two_splits_is_a_conflict(self):
        manifest = {"splits": {
            "dev": {"weeks": ["2036-w18"]},
            "heldout": {"accounts": ["@hold"]}}}
        result = ES.classify_splits(manifest, [
            {"site": "social", "item": "x", "week": [2036, 18], "accounts": ["@hold"]}])
        assert result["isolated"] is False
        assert result["conflicts"][0]["splits"] == ["dev", "heldout"]


# ------------------------------------------------------------------------------------ baselines

class TestBaselines:
    def test_baseline_checks_tolerance_and_missing_paths(self):
        sb = {"a": {"x": 583.3, "cost": 0.317097, "ok": True, "name": "glm"}}
        res = ES.check_baselines(sb, {"name": "t", "checks": [
            {"path": ["a", "x"], "expected": 583.3, "tolerance": 0.05},
            {"path": ["a", "cost"], "expected": 0.3171, "tolerance": 0.0001},
            {"path": ["a", "ok"], "expected": True},
            {"path": ["a", "name"], "expected": "glm"},
            {"path": ["a", "missing"], "expected": 1},
        ]})
        assert res["passed"] is False
        assert [c["passed"] for c in res["checks"]] == [True, True, True, True, False]

    def test_all_matching_baseline_passes(self):
        sb = {"a": {"x": 10}}
        assert ES.check_baselines(sb, {"checks": [{"path": ["a", "x"], "expected": 10}]})["passed"]

    def test_missing_path_never_matches_null_and_comparisons_are_typed(self):
        sb = {"a": {"flag": True, "zero": False, "nothing": None, "one": 1, "n": 0}}
        result = ES.check_baselines(sb, {"name": "t", "checks": [
            {"name": "absent null", "path": ["a", "absent"], "expected": None},
            {"name": "explicit null", "path": ["a", "nothing"], "expected": None},
            {"name": "true", "path": ["a", "flag"], "expected": True},
            {"name": "false", "path": ["a", "zero"], "expected": False},
            {"name": "flag vs 1", "path": ["a", "flag"], "expected": 1},
            {"name": "1 vs true", "path": ["a", "one"], "expected": True},
            {"name": "zero vs 0", "path": ["a", "zero"], "expected": 0},
            {"name": "0 vs false", "path": ["a", "n"], "expected": False},
        ]})
        assert result["passed"] is False
        by_name = {c["name"]: c for c in result["checks"]}
        assert by_name["absent null"]["passed"] is False
        assert by_name["absent null"]["note"] == "metric missing"
        assert by_name["absent null"]["actual"] is None
        assert by_name["explicit null"]["passed"] is True
        assert by_name["true"]["passed"] is True
        assert by_name["false"]["passed"] is True
        for name in ("flag vs 1", "1 vs true", "zero vs 0", "0 vs false"):
            assert by_name[name]["passed"] is False, name

    def test_malformed_baseline_check_without_expected_is_refused(self):
        with pytest.raises(ValueError):
            ES.check_baselines({"a": {"x": 10}}, {"checks": [{"path": ["a", "x"]}]})

    def test_known_baseline_fixture_pins_51_checks(self):
        spec = json.loads((FIXTURES / "known_baselines.json").read_text())
        assert len(spec["checks"]) == 51

    def test_typed_comparison_is_recursive_in_containers(self):
        sb = {"a": {"list": [1, 2], "obj": {"k": 1}, "good_list": [True, 2],
                    "good_obj": {"k": True}}}
        bad = ES.check_baselines(sb, {"checks": [
            {"path": ["a", "list"], "expected": [True, 2]},
            {"path": ["a", "obj"], "expected": {"k": True}},
            {"path": ["a", "good_list"], "expected": [True, 2]},
            {"path": ["a", "good_obj"], "expected": {"k": True}},
        ]})
        assert [c["passed"] for c in bad["checks"]] == [False, False, True, True]

    def test_malformed_path_segment_and_tolerance_raise_value_error(self):
        with pytest.raises(ValueError, match="path segments"):
            ES.check_baselines({"a": {"x": 10}}, {"checks": [
                {"path": ["a", ["x"]], "expected": 1}]})
        for tol in ([1], "x", True, -1, float("nan"), float("inf")):
            with pytest.raises(ValueError, match="tolerance"):
                ES.check_baselines({"a": {"x": 10}}, {"checks": [
                    {"path": ["a", "x"], "expected": 9, "tolerance": tol}]})


# ----------------------------------------------------------------------------------- scoring

class TestScoring:
    def test_articles_score_fact_gate_t13_structure_tokens_latency(self, tmp_path):
        run = _run(tmp_path)
        report, cases, _ = ES._score_articles(str(run))
        m = report["models"]["m1"]
        assert m["articles"] == 1 and m["words_total"] == 15
        assert m["tool_calls_total"] == 2 and m["seconds_total"] == 2.5
        assert m["tokens"]["input_tokens"] == 100
        assert m["cache_hit_rate"] == 0.5
        assert m["fact_gate"]["claims_total"] == 4
        assert m["fact_gate"]["CONTRADICTED"] == 1
        assert m["fact_gate"]["contradicted_pct"] == 25.0
        assert m["t13"]["quotes_total"] == 1 and m["t13"]["voiced_safe_quotes"] == 1
        assert m["structure"]["passed"] == 1 and m["structure"]["pass_rate"] == 1.0
        assert m["grounding_flags"] == {"flags": 1, "distinct_numbers": 1}
        assert cases[0]["week"] == [2036, 18] and cases[0]["accounts"] == ["@tester"]

    def test_article_score_counts_structure_and_t13_errors(self, tmp_path):
        bad = ('# Bad\n\n> **EXCERPT:** ' + "x" * 251 + "\n\n"
               'This paper tiger scored 92 OVR. Head coach Dave Canales said, "We will score forty."')
        run = _run(tmp_path, text=bad)
        report, _, _ = ES._score_articles(str(run))
        m = report["models"]["m1"]
        assert m["structure"]["passed"] == 0
        assert m["structure"]["error_counts"]["banned_cliche"] == 1
        assert m["structure"]["error_counts"]["madden_rating"] == 1
        assert m["t13"]["issues_total"] >= 1
        assert m["t13"]["articles_with_issues"] == 1

    def test_social_score_maps_parse_guards_metrics_tokens_latency(self, tmp_path):
        report, cases, _ = ES._score_social(str(_social(tmp_path)))
        m1, m2 = report["models"]["m1"], report["models"]["m2"]
        assert m1["posts"] == 2 and m1["structured_rate"] == 1.0
        assert m1["guard_problems_total"] == 0
        assert m2["guard_problem_posts"] == 1 and m2["guard_problems_total"] == 1
        assert m2["structured_rate"] == 0.5
        assert m1["tokens"] == {"input": 300, "cached": 150, "output": 25, "thinking": 5, "calls": 2}
        assert m1["cache_hit_rate"] == 0.5
        assert m1["seconds_total"] == 4.0
        assert m1["metrics"]["posts"] == 2
        assert m1["metrics"]["share_3plus_numbers"] == 0.5
        assert len(cases) == 2

    def test_press_score_uses_corpus_stats(self, tmp_path):
        report, cases, _ = ES._score_press(str(_press(tmp_path)))
        assert report["generated"]["pressers"] == 1
        assert report["generated"]["questions"] == 2
        assert report["corpus"]["questions"] == 2092
        assert "question_type_mix" in report["verdict"]
        assert len(cases) == 1


# ------------------------------------------------------------------------------------------ CLI

class TestCLI:
    def test_end_to_end_is_deterministic_and_writes_json_and_markdown(self, tmp_path):
        run, social, press = _run(tmp_path), _social(tmp_path), _press(tmp_path)
        manifest = tmp_path / "manifest.json"
        manifest.write_text(json.dumps({"splits": {
            "dev": {"weeks": ["2036-w18"]}, "heldout": {"weeks": ["2035-w9"]}}}))
        baseline = tmp_path / "baseline.json"
        baseline.write_text(json.dumps({"name": "t", "checks": [
            {"path": ["articles", "models", "m1", "fact_gate", "CONTRADICTED"], "expected": 1},
            {"path": ["social", "models", "m2", "guard_problems_total"], "expected": 1},
        ]}))
        argv = ["--articles", str(run), "--social", str(social), "--press", str(press),
                "--blind-read", str(FIXTURES / "blind_reads.json"),
                "--manifest", str(manifest), "--baseline", str(baseline),
                "--check-baseline", "--quiet"]
        out1, md1 = tmp_path / "one.json", tmp_path / "one.md"
        out2, md2 = tmp_path / "two.json", tmp_path / "two.md"
        assert ES.main(argv + ["--out", str(out1), "--md", str(md1)]) == 0
        assert ES.main(argv + ["--out", str(out2), "--md", str(md2)]) == 0
        assert out1.read_bytes() == out2.read_bytes()
        assert md1.read_bytes() == md2.read_bytes()
        sb = json.loads(out1.read_text())
        assert sb["summary"] == {"sections": ["articles", "social", "press"],
                                 "baseline_ok": True, "splits_isolated": True}
        md = md1.read_text()
        assert "## Articles" in md and "## Agent Wire / social" in md
        assert "## Press conferences" in md and "Baseline: **PASS**" in md
        # Inputs include hashes, not timestamps; article results path is relative.
        assert all("sha256" in i and len(i["sha256"]) == 64 for i in sb["inputs"])

    def test_check_baseline_exits_1_on_mismatch(self, tmp_path):
        run = _run(tmp_path)
        baseline = tmp_path / "baseline.json"
        baseline.write_text(json.dumps({"checks": [
            {"path": ["articles", "models", "m1", "fact_gate", "CONTRADICTED"], "expected": 99}]}))
        assert ES.main(["--articles", str(run), "--baseline", str(baseline),
                        "--check-baseline", "--quiet"]) == 1

    def test_usage_error_and_missing_input_exit_2(self, tmp_path, capsys):
        assert ES.main([]) == 2
        assert ES.main(["--articles", str(tmp_path / "nope"), "--quiet"]) == 2

    def test_missing_null_and_bool_int_mismatches_exit_1(self, tmp_path):
        run = _run(tmp_path)
        for checks in (
            [{"path": ["articles", "models", "m1", "absent"], "expected": None}],
            [{"path": ["articles", "models", "m1", "articles"], "expected": True}],
            [{"path": ["splits", "isolated"], "expected": 1}],
        ):
            baseline = tmp_path / "bad.json"
            baseline.write_text(json.dumps({"checks": checks}))
            assert ES.main(["--articles", str(run), "--baseline", str(baseline),
                            "--check-baseline", "--quiet"]) == 1, checks
        assert ES.main(["--articles", str(run), "--baseline", str(tmp_path / "bad.json"),
                        "--quiet"]) == 0

    def test_malformed_baseline_check_missing_expected_exits_2(self, tmp_path, capsys):
        run = _run(tmp_path)
        baseline = tmp_path / "malformed.json"
        baseline.write_text(json.dumps({"checks": [
            {"path": ["articles", "models", "m1", "articles"]}]}))
        assert ES.main(["--articles", str(run), "--baseline", str(baseline),
                        "--check-baseline", "--quiet"]) == 2
        assert "required 'expected'" in capsys.readouterr().err

    def test_check_baseline_with_zero_checks_exits_2(self, tmp_path, capsys):
        run = _run(tmp_path)
        # No --baseline at all, and the three empty/misspelled check-list shapes (LOW-1).
        assert ES.main(["--articles", str(run), "--check-baseline", "--quiet"]) == 2
        assert "at least one check" in capsys.readouterr().err
        for body in ({"checks": []}, {}, {"check": [
                {"path": ["articles", "models", "m1", "articles"], "expected": 1}]}):
            path = tmp_path / "empty.json"
            path.write_text(json.dumps(body))
            assert ES.main(["--articles", str(run), "--baseline", str(path),
                            "--check-baseline", "--quiet"]) == 2, body
            assert "at least one check" in capsys.readouterr().err

    def test_malformed_tolerance_and_path_segment_exit_2(self, tmp_path, capsys):
        run = _run(tmp_path)
        for check in (
            {"path": ["articles", "models", "m1", "articles"], "expected": 1,
             "tolerance": [1]},
            {"path": ["articles", ["models"]], "expected": 1},
        ):
            path = tmp_path / "bad.json"
            path.write_text(json.dumps({"checks": [check]}))
            assert ES.main(["--articles", str(run), "--baseline", str(path),
                            "--check-baseline", "--quiet"]) == 2, check
            assert "error:" in capsys.readouterr().err

    def test_scoring_makes_no_network_call(self, tmp_path, monkeypatch):
        def boom(*a, **k):
            raise AssertionError("network call attempted")
        monkeypatch.setattr(socket.socket, "connect", boom)
        run = _run(tmp_path)
        report, _, _ = ES._score_articles(str(run))
        assert report["models"]["m1"]["articles"] == 1


# -------------------------------------------------------------------- real captured baseline

REAL_ARTICLE_RUN = HERE.parent / "verify_output" / "model_compare" / "20261112_053537"
REAL_SOCIAL_CAPTURE = HERE.parent / "captures" / "social_compare" / "2035_w9_20261112_125730.json"


@pytest.mark.skipif(not (REAL_ARTICLE_RUN.is_dir() and REAL_SOCIAL_CAPTURE.is_file()),
                    reason="local 2026-11-12 comparison captures are not present")
def test_reproduces_the_known_2026_11_12_baselines(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("network call attempted")
    monkeypatch.setattr(socket.socket, "connect", boom)
    out = tmp_path / "scoreboard.json"
    md = tmp_path / "scoreboard.md"
    code = ES.main([
        "--articles", str(REAL_ARTICLE_RUN), "--social", str(REAL_SOCIAL_CAPTURE),
        "--press", str(HERE / "fixtures" / "press_corpus"),
        "--blind-read", str(FIXTURES / "blind_reads.json"),
        "--manifest", str(FIXTURES / "benchmark_manifest.json"),
        "--baseline", str(FIXTURES / "known_baselines.json"),
        "--out", str(out), "--md", str(md), "--check-baseline", "--quiet",
    ])
    assert code == 0, md.read_text() if md.exists() else ""
    sb = json.loads(out.read_text())
    assert sb["baselines"]["passed"] is True
    assert len(sb["baselines"]["checks"]) == 51
    assert all(c["passed"] for c in sb["baselines"]["checks"])
    assert sb["articles"]["models"]["glm-5.3-flash"]["words_total"] == 11999
    assert sb["articles"]["models"]["glm-5.3-flash"]["fact_gate"]["CONTRADICTED"] == 13
    assert sb["social"]["models"]["muse-spark-1.3-contributor"]["posts"] == 20
    assert sb["articles"]["voice_blind_read"]["models"]["glm-5.3-flash"]["points"] == 10
    assert sb["social"]["voice_blind_read"]["models"]["gemini-3.8-flash"]["points"] == 46
    assert sb["splits"]["isolated"] is True
