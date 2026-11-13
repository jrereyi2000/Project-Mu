"""The offline veracity CLI (`tools/article_factcheck.py`).

The tool must judge by the same rules as the write-time gate: the rubric names the evidence's
per-game keys and `apply_per_game_guard` runs on the answer, so a per-game average cannot refute a
one-game claim in an offline audit any more than it can in production (audit F5 of 1c14e48a).

Run: pytest -m "not integration" tests/test_article_factcheck.py
"""
import json
from unittest import mock

from tools import article_factcheck


class _Response:
    def __init__(self, text):
        self.text = text
        self.candidates = []


class _Models:
    def __init__(self, answers):
        self._answers = list(answers)
        self.prompts = []
        self.configs = []

    def generate_content(self, model=None, contents=None, config=None):
        self.prompts.append(contents)
        self.configs.append(config)
        return _Response(self._answers.pop(0))


class _Client:
    """The shape `judge` uses: `client.models.generate_content(...)` -> object with `.text`."""

    def __init__(self, *answers):
        self.models = _Models(answers)


def _answer(claims, note="ok"):
    return json.dumps({"claims": claims, "note": note})


def _claim(claim, verdict, evidence):
    return {"claim": claim, "verdict": verdict, "evidence": evidence, "derived": False}


def _capture_dir(tmp_path, evidence, text):
    (tmp_path / "prompts.json").write_text(json.dumps(
        {"jobs": [{"slot": "Slot 1", "task_instruction": "Write the recap."}]}))
    (tmp_path / "results.jsonl").write_text(json.dumps(
        {"slot": "Slot 1", "model": "writer", "text": text, "evidence": evidence}) + "\n")
    return tmp_path


TRIAGE_CLAIM = "The Bears ran for 219 yards against Carolina."
TRIAGE_QUOTE = 'Bears "rush_yds_per_game": 113.0'


def test_the_offline_audit_applies_the_per_game_guard(tmp_path, capsys):
    """A per-game-only quote with several games played and no game line is UNSUPPORTED here too."""
    evidence = ('{"team": "Chicago Bears", "record": "2-1", "rush_yds_per_game": 113.0, '
                '"pass_yds_per_game": 210.5}')
    _capture_dir(tmp_path, evidence, TRIAGE_CLAIM)
    client = _Client(_answer([_claim(TRIAGE_CLAIM, "CONTRADICTED", TRIAGE_QUOTE)]))

    with mock.patch.object(article_factcheck, "client_for_model", return_value=(client, None)):
        assert article_factcheck.verify(str(tmp_path), "fake-checker", None, 40) == 0

    row = json.loads((tmp_path / "veracity.jsonl").read_text().strip().splitlines()[0])
    assert row["claims"][0]["verdict"] == "UNSUPPORTED"
    assert row["claims"][0]["guard"] == "per_game"
    assert row["claims"][0]["checker_verdict"] == "CONTRADICTED"
    assert row["counts"]["CONTRADICTED"] == 0


def test_the_offline_audit_names_the_per_game_keys_in_the_rubric(tmp_path):
    """The checker is told which evidence keys are per-game, as on the live path."""
    evidence = '{"team": "Chicago Bears", "record": "2-1", "rush_yds_per_game": 113.0}'
    _capture_dir(tmp_path, evidence, TRIAGE_CLAIM)
    client = _Client(_answer([_claim(TRIAGE_CLAIM, "CONTRADICTED", TRIAGE_QUOTE)]))

    with mock.patch.object(article_factcheck, "client_for_model", return_value=(client, None)):
        assert article_factcheck.verify(str(tmp_path), "fake-checker", None, 40) == 0

    assert "rush_yds_per_game" in client.models.configs[0].system_instruction


def test_the_offline_audit_keeps_a_one_game_claim_contradicted(tmp_path):
    """One game played: the average is that game, so the audit keeps the checker's verdict."""
    evidence = '{"team": "Chicago Bears", "record": "1-0", "rush_yds_per_game": 113.0}'
    _capture_dir(tmp_path, evidence, TRIAGE_CLAIM)
    client = _Client(_answer([_claim(TRIAGE_CLAIM, "CONTRADICTED", TRIAGE_QUOTE)]))

    with mock.patch.object(article_factcheck, "client_for_model", return_value=(client, None)):
        assert article_factcheck.verify(str(tmp_path), "fake-checker", None, 40) == 0

    row = json.loads((tmp_path / "veracity.jsonl").read_text().strip().splitlines()[0])
    assert row["claims"][0]["verdict"] == "CONTRADICTED"
    assert "guard" not in row["claims"][0]
