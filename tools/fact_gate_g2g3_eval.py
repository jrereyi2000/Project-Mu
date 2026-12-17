"""Offline evaluation harness for Spike 3 (G2/G3) fact-gate agreement + certificates.

Makes NO model calls and reads NO database. Two evidence sources:

1. The hand-verified set in ``tests/fixtures/fact_gate_agreement/verified_set.json`` (the 8 claims
   from ``docs/reference/FACT_GATE_FLAG_TRIAGE_2026-11-13.md`` §2 — 6 TP, 2 FP — plus known true
   positives and clean controls). Reader 1's stored verdicts are scored against gold labels under
   single-reader and mocked second-reader policies (oracle, agree-all, deny-all, unavailable), with
   the extra second-reader call count/prompt size per policy.
2. Stored fact-gate payloads from the archived comparison runs (git-ignored ``verify_output``,
   used when present): 22 articles total (18 from 2026-11-12 + 4 from the 2026-12-17 model-cast
   blind test), pairing each row's ``veracity.jsonl`` claims with its stored evidence. Runs the
   certificate builder and evidence-span verifier over every stored claim, measures the structured
   certificate parse/coverage rate and span-verification rate, and estimates the second reader's
   prompt size (one extra call per flagged article).

Run:
    python3 -m tools.fact_gate_g2g3_eval
    python3 -m tools.fact_gate_g2g3_eval --json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from newsroom import fact_gate, fact_gate_agreement as fga  # noqa: E402

FIXTURE_DIR = _ROOT / "tests" / "fixtures" / "fact_gate_agreement"
VERIFIED_FIXTURE = FIXTURE_DIR / "verified_set.json"
STORED_SAMPLE_FIXTURE = FIXTURE_DIR / "stored_payload_sample.json"

ARCHIVE_REPLAYS = (
    ("2026-11-12 comparison (18 articles)",
     _ROOT / "verify_output" / "model_compare" / "20261112_053537" / "results.jsonl",
     _ROOT / "verify_output" / "model_compare" / "20261112_053537" / "veracity.jsonl"),
    ("2026-12-17 model-cast blind (4 articles)",
     _ROOT / "verify_output" / "model_compare" / "20261217_model_cast_blind" / "results.jsonl",
     _ROOT / "verify_output" / "model_compare" / "20261217_model_cast_blind" / "veracity.jsonl"),
)


def load_verified() -> list:
    data = json.loads(VERIFIED_FIXTURE.read_text())
    return list(data.get("items") or [])


def load_stored_sample() -> dict:
    return json.loads(STORED_SAMPLE_FIXTURE.read_text())


def _ratio(numerator: int, denominator: int):
    if not denominator:
        return None
    return round(numerator / denominator, 4)


def _prediction(policy: str, item: dict) -> tuple[bool, str | None]:
    """(predicted contradiction, second-reader verdict used or None if no call)."""
    first = str(item.get("first_verdict") or "").strip().upper()
    flagged = first == "CONTRADICTED"
    if policy == "single_reader":
        return flagged, None
    if not flagged or item.get("hard"):
        return flagged, None
    gold = bool(item.get("gold_contradicted"))
    if policy == "two_reader_oracle":
        second = "CONTRADICTED" if gold else "UNSUPPORTED"
    elif policy == "two_reader_agree_all":
        second = "CONTRADICTED"
    elif policy == "two_reader_deny_all":
        second = "UNSUPPORTED"
    elif policy == "two_reader_unavailable":
        return flagged, None             # fail-open keeps the first reader's verdict
    else:
        raise ValueError(f"unknown policy: {policy}")
    return (second == "CONTRADICTED"), second


def simulate_policy(items: list, policy: str) -> dict:
    """Precision/recall + extra-call cost of one agreement policy over the verified set."""
    predictions = []
    contested_by_article: dict[str, list] = {}
    for item in items:
        pred, second = _prediction(policy, item)
        predictions.append((item, pred))
        first = str(item.get("first_verdict") or "").strip().upper()
        if (policy != "single_reader" and first == "CONTRADICTED"
                and not item.get("hard") and second is not None):
            contested_by_article.setdefault(str(item.get("article") or item.get("id")),
                                            []).append(item)
        elif policy == "two_reader_unavailable" and first == "CONTRADICTED" and not item.get("hard"):
            contested_by_article.setdefault(str(item.get("article") or item.get("id")),
                                            []).append(item)
    tp = sum(1 for item, pred in predictions if pred and item.get("gold_contradicted"))
    fp = sum(1 for item, pred in predictions if pred and not item.get("gold_contradicted"))
    fn = sum(1 for item, pred in predictions if not pred and item.get("gold_contradicted"))
    tn = sum(1 for item, pred in predictions if not pred and not item.get("gold_contradicted"))
    prompt_chars = 0
    for article, contested in contested_by_article.items():
        evidence = "\n".join(str(item.get("evidence") or "") for item in contested)
        prompt_chars += len(fga.second_reader_prompt(evidence, contested))
    articles = sorted({str(item.get("article") or item.get("id")) for item in items})
    return {
        "policy": policy,
        "tp": tp, "fp": fp, "fn": fn, "tn": tn,
        "precision": _ratio(tp, tp + fp),
        "recall": _ratio(tp, tp + fn),
        "articles": len(articles),
        "articles_flagged_for_second_call": len(contested_by_article),
        "extra_second_reader_calls": len(contested_by_article),
        "extra_prompt_chars_est": prompt_chars,
        "extra_prompt_tokens_est": prompt_chars // 4,
    }


def verified_set_report() -> dict:
    items = load_verified()
    policies = (
        "single_reader",
        "two_reader_oracle",
        "two_reader_agree_all",
        "two_reader_deny_all",
        "two_reader_unavailable",
    )
    return {
        "name": json.loads(VERIFIED_FIXTURE.read_text()).get("name"),
        "items": len(items),
        "gold_contradictions": sum(1 for i in items if i.get("gold_contradicted")),
        "gold_negative": sum(1 for i in items if not i.get("gold_contradicted")),
        "first_reader_predictions": sum(
            1 for i in items if str(i.get("first_verdict") or "").upper() == "CONTRADICTED"),
        "hard_items": sum(1 for i in items if i.get("hard")),
        "scenarios": [simulate_policy(items, policy) for policy in policies],
    }


def _certificate_is_valid(cert: dict) -> bool:
    if not isinstance(cert, dict):
        return False
    required = ("claim", "verdict", "check_type", "evidence_span", "span_status",
                "span_verified", "numeric_check", "code_rules")
    if any(key not in cert for key in required):
        return False
    if not isinstance(cert.get("numeric_check"), dict):
        return False
    if not isinstance(cert.get("code_rules"), list):
        return False
    if cert.get("span_verified") and (cert.get("span_start") is None
                                      or cert.get("span_end") is None):
        return False
    for field in cert.get("source_fields") or []:
        if not isinstance(field, dict) or "key" not in field or "number" not in field:
            return False
    return True


def _pair_rows(results: list, veracity: list) -> list:
    by_key = {}
    for row in results:
        by_key[(row.get("slot"), row.get("model"))] = row
    pairs = []
    for row in veracity:
        result = by_key.get((row.get("slot"), row.get("model")))
        if result is not None:
            pairs.append((row, result))
    return pairs


def replay_stored_file(results_path: Path, veracity_path: Path) -> dict:
    """Certificate coverage/span verification + second-reader cost estimate on stored payloads."""
    results = [json.loads(line) for line in results_path.read_text().splitlines() if line.strip()]
    veracity = [json.loads(line) for line in veracity_path.read_text().splitlines() if line.strip()]
    pairs = _pair_rows(results, veracity)
    claims_total = certificates_valid = 0
    contradicted = 0
    contradicted_span_verified = 0
    span_status: dict[str, int] = {}
    check_types: dict[str, int] = {}
    numeric_status: dict[str, int] = {}
    source_field_claims = 0
    articles_needing_second = 0
    second_prompt_chars = 0
    first_prompt_chars = 0
    first_prompt_articles = 0
    for row, result in pairs:
        evidence = str(result.get("evidence") or "")
        result_claims = [c for c in row.get("claims") or [] if isinstance(c, dict)]
        certified = fga.certify_result(
            {"model": row.get("model"), "claims": result_claims,
             "grounding": {}, "quote_provenance": []}, evidence)
        certs = certified.get("certificates") or []
        claims_total += len(result_claims)
        for cert in certs:
            if str(cert.get("verdict") or "").upper() == "CONTRADICTED" and cert.get("span_verified"):
                contradicted_span_verified += 1
            if _certificate_is_valid(cert):
                certificates_valid += 1
            status = str(cert.get("span_status") or "unknown")
            span_status[status] = span_status.get(status, 0) + 1
            check_type = str(cert.get("check_type") or "other")
            check_types[check_type] = check_types.get(check_type, 0) + 1
            num_status = str((cert.get("numeric_check") or {}).get("status") or "unknown")
            numeric_status[num_status] = numeric_status.get(num_status, 0) + 1
            if cert.get("source_fields"):
                source_field_claims += 1
        contested = [c for c in result_claims
                     if str(c.get("verdict") or "").strip().upper() == "CONTRADICTED"]
        contradicted += len(contested)
        if contested:
            articles_needing_second += 1
            second_prompt_chars += len(fga.second_reader_prompt(evidence, contested))
        try:
            first_prompt, _detail = fact_gate.render_prompt_detail(str(result.get("text") or ""),
                                                                   evidence)
            first_prompt_chars += len(first_prompt)
            first_prompt_articles += 1
        except Exception:
            pass
    return {
        "articles": len(pairs),
        "claims": claims_total,
        "contradicted_claims": contradicted,
        "certificates": claims_total,
        "certificate_parse_rate": _ratio(certificates_valid, claims_total),
        "span_status": span_status,
        "span_verified_rate_all_claims": _ratio(span_status.get("verified", 0), claims_total),
        "contradicted_span_verified": contradicted_span_verified,
        "span_verified_rate_contradicted": _ratio(contradicted_span_verified, contradicted),
        "check_types": dict(sorted(check_types.items(), key=lambda kv: (-kv[1], kv[0]))),
        "numeric_status": dict(sorted(numeric_status.items(), key=lambda kv: (-kv[1], kv[0]))),
        "claims_with_source_fields": source_field_claims,
        "articles_needing_second_call": articles_needing_second,
        "second_reader_calls_est": articles_needing_second,
        "second_prompt_chars_est": second_prompt_chars,
        "second_prompt_tokens_est": second_prompt_chars // 4,
        "first_prompt_chars": first_prompt_chars,
        "first_prompt_tokens_est": first_prompt_chars // 4,
        "second_to_first_prompt_ratio": _ratio(second_prompt_chars, first_prompt_chars),
        "avg_second_prompt_chars_per_flagged_article": (
            second_prompt_chars // articles_needing_second if articles_needing_second else 0),
        "avg_first_prompt_chars_per_article": (
            first_prompt_chars // first_prompt_articles if first_prompt_articles else 0),
    }


def stored_replay_report(include_archives: bool = True) -> dict:
    sample = load_stored_sample()
    sample_claims = [c for row in sample.get("rows") or [] for c in row.get("claims") or []]
    sample_certified = fga.certify_result({"model": "sample", "claims": sample_claims,
                                           "grounding": {}, "quote_provenance": []}, "")
    out = {
        "fixture_sample": {
            "rows": len(sample.get("rows") or []),
            "claims": len(sample_claims),
            "certificates": len(sample_certified.get("certificates") or []),
            "certificate_parse_rate": _ratio(
                sum(1 for c in sample_certified.get("certificates") or []
                    if _certificate_is_valid(c)), len(sample_claims)),
        },
        "archives": [],
    }
    if include_archives:
        for label, results_path, veracity_path in ARCHIVE_REPLAYS:
            if results_path.exists() and veracity_path.exists():
                stats = replay_stored_file(results_path, veracity_path)
                stats["name"] = label
                out["archives"].append(stats)
    total_articles = sum(a["articles"] for a in out["archives"])
    total_claims = sum(a["claims"] for a in out["archives"])
    out["archives_total"] = {
        "articles": total_articles,
        "claims": total_claims,
        "certificate_parse_rate": _ratio(
            sum(round((a["certificate_parse_rate"] or 0) * a["claims"]) for a in out["archives"]),
            total_claims),
        "span_verified": sum((a["span_status"] or {}).get("verified", 0) for a in out["archives"]),
        "span_verified_rate_all_claims": _ratio(
            sum((a["span_status"] or {}).get("verified", 0) for a in out["archives"]),
            total_claims),
        "articles_needing_second_call": sum(a["articles_needing_second_call"] for a in out["archives"]),
        "second_reader_calls_est": sum(a["second_reader_calls_est"] for a in out["archives"]),
        "second_prompt_tokens_est": sum(a["second_prompt_tokens_est"] for a in out["archives"]),
        "first_prompt_tokens_est": sum(a["first_prompt_tokens_est"] for a in out["archives"]),
        "second_to_first_prompt_ratio": _ratio(
            sum(a["second_prompt_chars_est"] for a in out["archives"]),
            sum(a["first_prompt_chars"] for a in out["archives"])),
    }
    return out


def run_all(include_archives: bool = True) -> dict:
    return {
        "verified_set": verified_set_report(),
        "stored_replay": stored_replay_report(include_archives=include_archives),
    }


def _print_human(report: dict) -> None:
    print("== Verified set ==")
    vs = report["verified_set"]
    print(f"{vs['name']}")
    print(f"items={vs['items']} gold_contradictions={vs['gold_contradictions']} "
          f"gold_negative={vs['gold_negative']} hard={vs['hard_items']}")
    print(f"{'policy':<26} {'TP':>3} {'FP':>3} {'FN':>3} {'prec':>7} {'recall':>7} "
          f"{'calls':>6} {'extra_tok':>9}")
    for row in vs["scenarios"]:
        print(f"{row['policy']:<26} {row['tp']:>3} {row['fp']:>3} {row['fn']:>3} "
              f"{str(row['precision']):>7} {str(row['recall']):>7} "
              f"{row['extra_second_reader_calls']:>6} {row['extra_prompt_tokens_est']:>9}")
    stored = report["stored_replay"]
    print("\n== Stored payload replay ==")
    sample = stored["fixture_sample"]
    print(f"fixture sample: {sample['rows']} rows, {sample['claims']} claims, "
          f"certificate_parse_rate={sample['certificate_parse_rate']}")
    for stats in stored["archives"]:
        print(f"{stats['name']}: articles={stats['articles']} claims={stats['claims']} "
              f"certificate_parse_rate={stats['certificate_parse_rate']} "
              f"span_verified={stats['span_status'].get('verified', 0)} "
              f"({stats['span_verified_rate_all_claims']})")
        print(f"   second calls est={stats['second_reader_calls_est']} "
              f"tokens est={stats['second_prompt_tokens_est']} "
              f"ratio to first={stats['second_to_first_prompt_ratio']}")
    if stored.get("archives_total", {}).get("articles"):
        total = stored["archives_total"]
        print(f"archives total: {total['articles']} articles, {total['claims']} claims, "
              f"certificate_parse_rate={total['certificate_parse_rate']}, "
              f"span_verified_rate={total['span_verified_rate_all_claims']}, "
              f"second call articles={total['articles_needing_second_call']}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Offline G2/G3 fact-gate agreement + certificates eval")
    parser.add_argument("--json", action="store_true", help="print JSON only")
    parser.add_argument("--no-replay", action="store_true", help="skip the stored archive replay")
    args = parser.parse_args(argv)
    report = run_all(include_archives=not args.no_replay)
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        _print_human(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
