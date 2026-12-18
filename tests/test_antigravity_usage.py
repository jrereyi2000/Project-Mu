"""Tests for the Antigravity usage ledger (tools/antigravity_usage.py).

Offline: every case uses a tmp ledger, and the recorded payload is the exact shape `agy -p
--output-format json` returned on 2026-11-12 (a 9,657-token Hydrogen probe).
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from tools import antigravity_usage as au

REPO_ROOT = Path(__file__).resolve().parents[1]
PROBE = {
    "conversation_id": "c802f7bb-22a4-4c4f-8aba-f1a4117bdeff",
    "status": "SUCCESS",
    "response": "ok\n",
    "duration_seconds": 2.11993504,
    "num_turns": 1,
    "usage": {"input_tokens": 9630, "output_tokens": 27, "thinking_tokens": 22,
              "cache_read_tokens": 0, "total_tokens": 9657},
}


def test_parse_result_reads_the_cli_usage_block():
    record = au.parse_result(PROBE, model="gemini-4-hydrogen-high")

    assert record["input_tokens"] == 9630
    assert record["output_tokens"] == 27
    assert record["thinking_tokens"] == 22
    assert record["total_tokens"] == 9657
    assert record["conversation_id"] == PROBE["conversation_id"]
    assert record["model"] == "gemini-4-hydrogen-high"
    # 9,630 x $1.50/M + 27 x $7.50/M = $0.014445 + $0.0002025
    assert record["list_cost_usd"] == pytest.approx(0.014647, abs=1e-6)


def test_parse_result_keeps_thinking_inside_output():
    """agy's own probe totals input + output; thinking is a subset, so it is never added again."""
    record = au.parse_result(PROBE)
    assert record["total_tokens"] == record["input_tokens"] + record["output_tokens"]


def test_parse_result_accepts_a_bare_usage_block_and_rejects_a_body_without_one():
    assert au.parse_result(PROBE["usage"])["total_tokens"] == 9657
    with pytest.raises(au.BadRecord):
        au.parse_result({"status": "SUCCESS", "response": "no usage here"})
    with pytest.raises(au.BadRecord):
        au.parse_result({"usage": {"input_tokens": 0, "output_tokens": 0}})


def test_cache_reads_are_a_subset_of_input_tokens_for_pricing():
    record = {"model": "gemini-4-hydrogen-high", "input_tokens": 1_000_000,
              "cache_read_tokens": 1_000_000, "output_tokens": 0}
    assert au.list_cost(record) == pytest.approx(0.075)


def test_model_family_matches_the_variants_and_nothing_else():
    assert au.model_family("gemini-4-hydrogen-xhigh") == "hydrogen"
    assert au.model_family("gemini-helium-high") == "hydrogen"     # D58: Helium runs the hydrogen family
    assert au.model_family("gemini-helium2-xhigh") == "hydrogen"
    assert au.model_family("gemini-4-argon-medium") == "argon"
    assert au.model_family("claude-opus-5-5") is None
    assert au.list_cost({"model": "unknown", "input_tokens": 10, "output_tokens": 10}) == 0.0


def test_helium_record_is_priced_under_the_hydrogen_route_family():
    """D58: `gemini-helium-high` records its tokens and maps to the hydrogen list-cost proxy."""
    record = au.parse_result(PROBE, model="gemini-helium-high")
    assert record["model"] == "gemini-helium-high"
    assert record["list_cost_usd"] is not None and record["list_cost_usd"] > 0
    assert au.list_cost(record) == au.list_cost({**record, "model": "gemini-4-hydrogen-high"})


def test_record_then_summarise_round_trip(tmp_path: Path):
    ledger = tmp_path / "usage.jsonl"
    au.append_record(au.parse_result(PROBE, model="gemini-4-hydrogen-high"), ledger)
    au.append_record(au.parse_result(PROBE, model="gemini-4-hydrogen-high"), ledger)

    rows, skipped = au.entries(ledger)
    summary = au.summarise(rows, since_hours=24)

    assert skipped == 0
    assert len(rows) == 2
    assert summary["runs"] == 2
    assert summary["tokens"] == 2 * 9657
    assert summary["models"] == {"gemini-4-hydrogen-high": 2}


def test_check_exits_1_with_nothing_measured_and_2_over_budget(tmp_path: Path):
    ledger = tmp_path / "usage.jsonl"
    code, message, _ = au.check(path=ledger)
    assert code == 1 and "nothing measured" in message

    au.append_record(au.parse_result(PROBE, model="gemini-4-hydrogen-high"), ledger)
    code, message, document = au.check(path=ledger, max_tokens=100_000)
    assert code == 0 and document["plan_quota"].startswith("unknown")

    code, message, _ = au.check(path=ledger, max_tokens=9_000)
    assert code == 2 and "OVER" in message


def test_check_never_invents_a_plan_percentage(tmp_path: Path):
    ledger = tmp_path / "usage.jsonl"
    au.append_record(au.parse_result(PROBE, model="gemini-4-hydrogen-high"), ledger)
    code, message, document = au.check(path=ledger, max_usd=1.0)
    assert code == 0
    assert "%" not in message
    assert document["plan_quota"].startswith("unknown")


def test_entries_skips_a_malformed_line(tmp_path: Path):
    ledger = tmp_path / "usage.jsonl"
    ledger.write_text("{not json}\n" + json.dumps(au.parse_result(PROBE)) + "\n", encoding="utf-8")
    rows, skipped = au.entries(ledger)
    assert len(rows) == 1 and skipped == 1


def test_check_trips_at_exactly_the_budget(tmp_path: Path):
    """'at or over', not 'over': the boundary is the documented one (M-0957 F11)."""
    ledger = tmp_path / "usage.jsonl"
    au.append_record(au.parse_result(PROBE, model="gemini-4-hydrogen-high"), ledger)

    assert au.check(path=ledger, max_tokens=9_657)[0] == 2
    assert au.check(path=ledger, max_tokens=9_658)[0] == 0


def test_bad_value_types_are_skipped_not_a_traceback(tmp_path: Path):
    """A row with "lots" / Infinity must not turn the exit-2 guard into exit 1 (M-0957 F10)."""
    ledger = tmp_path / "usage.jsonl"
    au.append_record(au.parse_result(PROBE, model="gemini-4-hydrogen-high"), ledger)
    au.append_record(au.parse_result(PROBE, model="gemini-4-hydrogen-high"), ledger)
    with ledger.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"at": "2099-01-01T00:00:00+00:00",
                                 "total_tokens": "lots", "list_cost_usd": "n/a"}) + "\n")
        handle.write('{"at": "2099-01-01T00:00:00+00:00", "total_tokens": Infinity, '
                     '"list_cost_usd": 1.0}\n')

    code, message, document = au.check(path=ledger, max_tokens=10_000)

    assert code == 2 and "OVER" in message
    assert document["skipped"] >= 1
    assert document["tokens"] == 2 * 9_657


def test_cli_json_reports_the_skipped_bad_rows(tmp_path: Path):
    ledger = tmp_path / "usage.jsonl"
    au.append_record(au.parse_result(PROBE, model="gemini-4-hydrogen-high"), ledger)
    with ledger.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"at": "2099-01-01T00:00:00+00:00",
                                 "total_tokens": "lots", "list_cost_usd": "n/a"}) + "\n")

    result = subprocess.run(
        [sys.executable, "-m", "tools.antigravity_usage", "--ledger", str(ledger),
         "--max-tokens", "1000", "--json"],
        cwd=REPO_ROOT, capture_output=True, text=True, check=False,
    )

    assert result.returncode == 2, result.stderr
    document = json.loads(result.stdout)
    assert document["status"] == 2 and document["skipped"] >= 1


def test_cli_refuses_a_negative_budget_or_a_dead_window(tmp_path: Path):
    for extra in (["--max-tokens", "-1"], ["--since-hours", "0"], ["--since-hours", "-5"]):
        result = subprocess.run(
            [sys.executable, "-m", "tools.antigravity_usage",
             "--ledger", str(tmp_path / "usage.jsonl"), *extra],
            cwd=REPO_ROOT, capture_output=True, text=True, check=False,
        )
        assert result.returncode == 2, (extra, result.stdout, result.stderr)
        assert "must" in result.stderr


def test_cli_record_appends_and_reports(tmp_path: Path):
    ledger = tmp_path / "usage.jsonl"
    result = json.loads(json.dumps(PROBE))
    payload = tmp_path / "probe.json"
    payload.write_text(json.dumps(result), encoding="utf-8")

    recorded = subprocess.run(
        [sys.executable, "-m", "tools.antigravity_usage", "record", str(payload),
         "--model", "gemini-4-hydrogen-high", "--ledger", str(ledger)],
        cwd=REPO_ROOT, capture_output=True, text=True, check=False,
    )
    assert recorded.returncode == 0, recorded.stderr
    assert "9,657 tokens" in recorded.stdout

    checked = subprocess.run(
        [sys.executable, "-m", "tools.antigravity_usage", "--ledger", str(ledger),
         "--max-tokens", "20000", "--json"],
        cwd=REPO_ROOT, capture_output=True, text=True, check=False,
    )
    assert checked.returncode == 0, checked.stderr
    document = json.loads(checked.stdout)
    assert document["runs"] == 1
    assert document["tokens"] == 9657


def test_cli_record_rejects_a_body_without_usage(tmp_path: Path):
    payload = tmp_path / "bad.json"
    payload.write_text('{"status": "SUCCESS"}', encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-m", "tools.antigravity_usage", "record", str(payload),
         "--ledger", str(tmp_path / "usage.jsonl")],
        cwd=REPO_ROOT, capture_output=True, text=True, check=False,
    )
    assert result.returncode == 3
    assert "cannot record" in result.stderr


# --- the second Antigravity account has its own ledger (builder-93, M-2302) ----------------------------------------

def test_second_account_has_its_own_default_ledger_and_env(monkeypatch, tmp_path: Path):
    second = tmp_path / "antigravity2.jsonl"
    monkeypatch.setenv("MU_ANTIGRAVITY2_LEDGER", str(second))
    assert au.ledger_path(account="antigravity2") == second
    monkeypatch.delenv("MU_ANTIGRAVITY2_LEDGER")

    assert au.ledger_path(account="antigravity2").name == "antigravity2_usage.jsonl"
    assert au.ledger_path(account="antigravity").name == "antigravity_usage.jsonl"
    assert au.ledger_path(account="antigravity2") != au.ledger_path(account="antigravity")
    # an explicit path still wins for either account
    assert au.ledger_path(tmp_path / "x.jsonl", account="antigravity2") == tmp_path / "x.jsonl"


def test_the_two_accounts_ledgers_do_not_mix_budgets(monkeypatch, tmp_path: Path):
    first = tmp_path / "one.jsonl"
    second = tmp_path / "two.jsonl"
    monkeypatch.setenv("MU_ANTIGRAVITY_LEDGER", str(first))
    monkeypatch.setenv("MU_ANTIGRAVITY2_LEDGER", str(second))

    au.append_record(au.parse_result(PROBE, model="gemini-4-hydrogen-high"))
    assert first.exists() and not second.exists()

    # account 1's spend is not account 2's: the second account's guard still sees nothing measured
    code, message, document = au.check(account="antigravity2", max_tokens=10_000)
    assert code == 1 and "nothing measured" in message
    assert document["ledger"] == str(second)
    assert au.check(account="antigravity2", max_tokens=1_000)[0] == 1

    au.append_record(au.parse_result(PROBE, model="gemini-4-argon-high"), account="antigravity2")
    assert au.check(account="antigravity2", max_tokens=10_000)[0] == 0
    assert au.check(account="antigravity2", max_tokens=9_000)[0] == 2
    # and account 1 is unchanged by account 2's record
    assert au.check(account="antigravity", max_tokens=9_658)[0] == 0


def test_cli_account_flag_records_and_checks_the_second_ledger(monkeypatch, tmp_path: Path):
    second = tmp_path / "two.jsonl"
    monkeypatch.setenv("MU_ANTIGRAVITY2_LEDGER", str(second))
    payload = tmp_path / "probe.json"
    payload.write_text(json.dumps(PROBE), encoding="utf-8")

    recorded = subprocess.run(
        [sys.executable, "-m", "tools.antigravity_usage", "record", str(payload),
         "--model", "gemini-4-hydrogen-high", "--account", "antigravity2"],
        cwd=REPO_ROOT, capture_output=True, text=True, check=False,
    )
    assert recorded.returncode == 0, recorded.stderr
    assert str(second) in recorded.stdout

    checked = subprocess.run(
        [sys.executable, "-m", "tools.antigravity_usage", "--account", "antigravity2",
         "--max-tokens", "100000", "--json"],
        cwd=REPO_ROOT, capture_output=True, text=True, check=False,
    )
    assert checked.returncode == 0, checked.stderr
    document = json.loads(checked.stdout)
    assert document["runs"] == 1 and document["tokens"] == 9657
    assert document["ledger"] == str(second)


def test_neon_records_tokens_with_unknown_cost_and_no_price_row(tmp_path: Path):
    """JR 2026-11-28 (M-2797): Neon has no price row; tokens are recorded and cost reports as unknown."""
    assert au.model_family("gemini-4-neon-high") == "neon"
    assert au.model_family("gemini-4-neon2-xhigh") == "neon"
    assert au.FAMILIES["neon"] is None

    record = au.parse_result(PROBE, model="gemini-4-neon-high")
    assert record["total_tokens"] == 9657
    assert record["list_cost_usd"] is None
    assert au.list_cost(record) is None

    ledger = tmp_path / "neon.jsonl"
    payload = tmp_path / "probe.json"
    payload.write_text(json.dumps(PROBE), encoding="utf-8")
    recorded = subprocess.run(
        [sys.executable, "-m", "tools.antigravity_usage", "record", str(payload),
         "--model", "gemini-4-neon-high", "--ledger", str(ledger)],
        cwd=REPO_ROOT, capture_output=True, text=True, check=False,
    )
    assert recorded.returncode == 0, recorded.stderr
    assert "9,657 tokens" in recorded.stdout
    assert "cost unknown" in recorded.stdout

    code_ok, msg_ok, doc_ok = au.check(path=ledger, max_tokens=20_000)
    assert code_ok == 0 and "cost unknown" in msg_ok and doc_ok["usd"] is None and doc_ok["unpriced_runs"] == 1
    assert doc_ok["skipped"] == 0

    code_over, msg_over, _ = au.check(path=ledger, max_tokens=9_000)
    assert code_over == 2 and "OVER" in msg_over

    code_usd, msg_usd, _ = au.check(path=ledger, max_usd=1.0)
    assert code_usd == 1 and "cost unknown" in msg_usd


def test_mixed_ledger_with_unpriced_neon_and_max_usd_only_exits_1(tmp_path: Path):
    """LOW-2 (audit-cp M-2812): a mixed Neon + Hydrogen ledger must not report under budget on `--max-usd` alone."""
    ledger = tmp_path / "mixed.jsonl"
    au.append_record(au.parse_result(PROBE, model="gemini-4-neon-high"), ledger)
    au.append_record(au.parse_result(PROBE, model="gemini-4-hydrogen-high"), ledger)

    code, message, doc = au.check(path=ledger, max_usd=1.0)
    assert code == 1, message
    assert "cost unknown" in message and "pass --max-tokens" in message
    assert doc["unpriced_runs"] == 1
    assert doc["tokens"] == 2 * 9657

    # Token guard still works normally on the mixed ledger.
    assert au.check(path=ledger, max_tokens=100_000)[0] == 0
    assert au.check(path=ledger, max_tokens=10_000)[0] == 2

