"""The write-time fact gate wired into `_execute_agent`, its storage and the weekly notice line.

Offline: the writer runs on the fake Go-transport client from tests/test_swarm_capture.py, the checker is a
patched `newsroom.swarm_dispatcher.fact_gate.check`, and the save path talks to a FakeConn/FakeCursor.

Run: pytest -m "not integration" tests/test_swarm_fact_gate.py
"""
import json
from types import SimpleNamespace
from unittest import mock

import pytest

from tests.test_swarm_capture import _Client, _dispatcher, _prompt


@pytest.fixture(autouse=True)
def _gate_on(monkeypatch):
    """tests/conftest.py switches the gate off for the unit tier; these tests are the gate."""
    monkeypatch.setenv("FACT_GATE_ARTICLES", "1")


CONTRADICTED_CLAIM = {
    "claim": "Isaiah Carson threw for 4,102 yards",
    "verdict": "CONTRADICTED",
    "evidence": "not in evidence",
    "derived": False,
}
SUPPORTED_CLAIM = {
    "claim": "Sam Hollis threw for 3,900 yards",
    "verdict": "SUPPORTED",
    "evidence": "Hollis 3900 passing yards",
    "derived": False,
}


def _gate(contradicted=0, model="deepseek-v4.1-flash"):
    """The shape newsroom/fact_gate.py documents: claims, counts, ok, model."""
    claims = list([CONTRADICTED_CLAIM] * contradicted) + [SUPPORTED_CLAIM]
    return {
        "claims": claims,
        "counts": {"SUPPORTED": 1, "CONTRADICTED": contradicted, "UNSUPPORTED": 0},
        "ok": contradicted == 0,
        "model": model,
    }


def _gate_with(claims, truncated=False, truncation=None, model="deepseek-v4.1-flash"):
    """A gate answer carrying exactly `claims` (the `_gate` helper's counts follow from them)."""
    counts = {"SUPPORTED": 0, "CONTRADICTED": 0, "UNSUPPORTED": 0}
    for claim in claims:
        counts[claim["verdict"]] += 1
    return {
        "claims": claims,
        "counts": counts,
        "ok": counts["CONTRADICTED"] == 0,
        "model": model,
        "truncated": truncated,
        **({"truncation": truncation} if truncation is not None else {}),
    }


class _FakeCursor:
    """Records every statement; answers the column probe, the INSERT's RETURNING id and a count query."""

    def __init__(self, columns=True, count_row=(3, 2, 1), count_raises=False):
        self.columns = columns
        self.count_row = count_row
        self.count_raises = count_raises
        self.executed = []
        self._next = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        sql = " ".join(str(sql).split())
        self.executed.append((sql, params))
        upper = sql.upper()
        if "INFORMATION_SCHEMA.COLUMNS" in upper:
            self._next = [(1,)] if self.columns else []
        elif "INSERT INTO NEWS_FEED" in upper:
            self._next = [(42,)]
        elif "COUNT(*)" in upper:
            if self.count_raises:
                raise RuntimeError("column fact_gate_status does not exist")
            self._next = [self.count_row]
        else:
            self._next = []

    def fetchone(self):
        return self._next.pop(0) if self._next else None

    def inserts(self):
        return [(sql, params) for sql, params in self.executed if "INSERT INTO NEWS_FEED" in sql.upper()]


class _FakeConn:
    def __init__(self, columns=True, count_row=(3, 2, 1), count_raises=False):
        self.cur = _FakeCursor(columns=columns, count_row=count_row, count_raises=count_raises)
        self.commits = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return self.cur

    def commit(self):
        self.commits += 1


def _saving_dispatcher(tools=None, columns=True):
    dispatcher = _dispatcher(tools=tools)
    dispatcher.entity_tagger = SimpleNamespace(
        extract_and_store_entities=lambda **kwargs: {"teams": [], "players": []})
    dispatcher._record_agent_memory = lambda *a, **k: None
    conn = _FakeConn(columns=columns)
    return dispatcher, conn


def _save(dispatcher, conn, client, capture=None, **kwargs):
    # capture=None is the production write path — the only one the gate runs on (a capture run is the
    # model-comparison seam and is deliberately not gated).
    with mock.patch("newsroom.swarm_dispatcher.psycopg.connect", return_value=conn):
        return dispatcher._execute_agent(
            _prompt(), 2036, 18, None, live=True, model="muse-spark-1.3-contributor",
            save_to_db=True, client=client, capture=capture, **kwargs)


# ------------------------------------------------------------------------------------------------ the gate ---

def test_a_contradiction_triggers_one_rewrite_one_recheck_and_records_it():
    def lookup(city: str) -> str:
        """Look up a city."""
        return "18C and clear in " + city

    dispatcher = _dispatcher(tools=[lookup])
    client = _Client(["# Headline\n\nIsaiah Carson threw for 4,102 yards.", "# Headline\n\nHollis threw for 3,900."])
    with mock.patch("newsroom.swarm_dispatcher.fact_gate.check",
                    side_effect=[_gate(1), _gate(0)]) as check, \
         mock.patch("newsroom.swarm_dispatcher.fact_gate.rewrite_prompt", return_value="fix it") as prompt:
        result = dispatcher._execute_agent(_prompt(), 2036, 18, None, live=True,
                                           model="muse-spark-1.3-contributor", save_to_db=False,
                                           client=client)

    assert check.call_count == 2                     # one check, one re-check, never a second rewrite
    assert prompt.call_count == 1
    assert client.models.calls == 2                  # one writer call, one correction call
    assert result["text"].startswith("# Headline\n\nHollis")   # the corrected version is published
    assert result["fact_gate_status"] == "rewritten"
    payload = result["fact_gate"]
    assert payload["rewritten"] is True
    assert payload["contradicted_kept"] == 0
    assert payload["contradicted_discarded"] == 1
    assert [a["counts"]["CONTRADICTED"] for a in payload["attempts"]] == [1, 0]
    assert {a["model"] for a in payload["attempts"]} == {"deepseek-v4.1-flash"}
    # the evidence is the assignment plus what the writer's own tool actually returned
    sent_evidence = check.call_args_list[0][0][1]
    assert sent_evidence.startswith("Write the recap.")
    assert "TOOL lookup(" in sent_evidence and "18C" in sent_evidence
    # the re-check judges the rewrite against the same evidence
    assert check.call_args_list[1][0][0] == result["text"]
    assert check.call_args_list[1][0][1] == sent_evidence
    assert payload["claims"] == []                  # the kept, corrected version contradicts nothing


def test_a_still_contradicted_article_saves_flagged_with_its_claims():
    dispatcher, conn = _saving_dispatcher(columns=True)
    client = _Client(["first draft", "second draft"])
    with mock.patch("newsroom.swarm_dispatcher.fact_gate.check", side_effect=[_gate(1), _gate(1)]), \
         mock.patch("newsroom.swarm_dispatcher.fact_gate.rewrite_prompt", return_value="fix it"):
        result = _save(dispatcher, conn, client)

    assert result["fact_gate_status"] == "flagged"
    # The rewrite was tried and discarded (it contradicted just as much), so the published text is the
    # writer's and the payload says so; only the attempt is recorded (R5a F5).
    assert result["text"] == "first draft"
    assert result["fact_gate"]["rewritten"] is False
    assert result["fact_gate"]["rewrite_attempted"] is True
    (sql, params), = conn.cur.inserts()
    assert "fact_gate_status" in sql and "fact_gate" in sql
    assert params[-2] == "flagged"
    assert params[9] == "first draft"
    stored = json.loads(params[-1])
    assert stored["counts"]["CONTRADICTED"] == 1
    assert stored["claims"] == [{"claim": CONTRADICTED_CLAIM["claim"],
                                 "evidence": CONTRADICTED_CLAIM["evidence"]}]
    assert stored["contradicted_kept"] == 1
    assert stored["rewritten"] is False
    assert stored["rewrite_attempted"] is True
    assert "first draft" not in params[-1] and "second draft" not in params[-1]   # never the article


def test_a_successful_rewrite_saves_rewritten():
    dispatcher, conn = _saving_dispatcher(columns=True)
    client = _Client(["wrong draft", "corrected draft"])
    with mock.patch("newsroom.swarm_dispatcher.fact_gate.check", side_effect=[_gate(1), _gate(0)]), \
         mock.patch("newsroom.swarm_dispatcher.fact_gate.rewrite_prompt", return_value="fix it"):
        result = _save(dispatcher, conn, client)

    assert result["fact_gate_status"] == "rewritten"
    (sql, params), = conn.cur.inserts()
    assert params[-2] == "rewritten"
    assert json.loads(params[-1])["rewritten"] is True
    assert "corrected draft" in params[9]            # the kept text is what is stored


def test_a_clean_first_check_saves_clean_and_never_rewrites():
    dispatcher, conn = _saving_dispatcher(columns=True)
    client = _Client(["a true article"])
    with mock.patch("newsroom.swarm_dispatcher.fact_gate.check", return_value=_gate(0)) as check, \
         mock.patch("newsroom.swarm_dispatcher.fact_gate.rewrite_prompt") as prompt:
        result = _save(dispatcher, conn, client)

    check.assert_called_once()
    prompt.assert_not_called()
    assert client.models.calls == 1
    assert result["fact_gate_status"] == "clean"
    (sql, params), = conn.cur.inserts()
    assert params[-2] == "clean"
    assert json.loads(params[-1])["claims"] == []
    assert json.loads(params[-1])["rewritten"] is False


def test_mu_no_llm_skips_the_gate_without_calling_the_checker(monkeypatch):
    dispatcher, conn = _saving_dispatcher(columns=True)
    client = _Client(["a mocked article"])
    monkeypatch.setenv("MU_NO_LLM", "1")
    with mock.patch("newsroom.swarm_dispatcher.fact_gate.check") as check:
        result = _save(dispatcher, conn, client)

    check.assert_not_called()
    assert client.models.calls == 1                  # exactly one model call, as today
    assert result["fact_gate_status"] == "skipped"
    assert result["fact_gate"] is None
    (sql, params), = conn.cur.inserts()
    assert params[-2] == "skipped" and params[-1] is None


def test_fact_gate_articles_zero_leaves_the_writer_path_as_today(monkeypatch):
    def lookup(city: str) -> str:
        """Look up a city."""
        return "18C and clear in " + city

    dispatcher, conn = _saving_dispatcher(tools=[lookup], columns=False)
    client = _Client(["a true article"])
    capture = {}                                     # a capture run with the gate off: today's path exactly
    monkeypatch.setenv("FACT_GATE_ARTICLES", "0")
    with mock.patch("newsroom.swarm_dispatcher.fact_gate.check") as check:
        result = _save(dispatcher, conn, client, capture=capture)

    check.assert_not_called()
    assert client.models.calls == 1                  # one writer call, no correction call
    assert capture["rewrites"] == []
    assert len(capture["tool_calls"]) == 1           # the tool trace is what it was: no helper evidence
    assert set(capture["tool_calls"][0]) == {"name", "args", "result", "error"}
    assert result["fact_gate_status"] == "skipped"
    assert result["fact_gate"] is None
    (sql, params), = conn.cur.inserts()
    assert "fact_gate_status" not in sql             # the old INSERT, unchanged
    assert len(params) == 11


def test_fact_gate_rewrite_zero_flags_without_a_correction_pass(monkeypatch, capsys):
    """R4's switch: judge, store the verdict and the claims, never send the correction message."""
    dispatcher, conn = _saving_dispatcher(columns=True)
    client = _Client(["a draft that contradicts the evidence"])
    monkeypatch.setenv("FACT_GATE_REWRITE", "0")
    with mock.patch("newsroom.swarm_dispatcher.fact_gate.check", return_value=_gate(2)) as check, \
         mock.patch("newsroom.swarm_dispatcher.fact_gate.rewrite_prompt") as prompt:
        result = _save(dispatcher, conn, client)

    check.assert_called_once()                       # one check, no re-check
    prompt.assert_not_called()
    assert client.models.calls == 1                  # one writer call, no correction call
    assert result["fact_gate_status"] == "flagged"
    payload = result["fact_gate"]
    assert payload["rewritten"] is False
    assert payload["contradicted_kept"] == 2
    assert len(payload["claims"]) == 2
    assert [a["counts"]["CONTRADICTED"] for a in payload["attempts"]] == [2]
    (sql, params), = conn.cur.inserts()
    assert params[-2] == "flagged"
    stored = json.loads(params[-1])
    assert stored["claims"] and stored["rewritten"] is False
    assert stored["counts"]["CONTRADICTED"] == 2
    assert "rewrite disabled" in capsys.readouterr().out.lower()


@pytest.mark.parametrize("value", ["off", "false", "OFF"])
def test_fact_gate_rewrite_also_accepts_off_and_false(monkeypatch, value):
    dispatcher, conn = _saving_dispatcher(columns=True)
    client = _Client(["a draft"])
    monkeypatch.setenv("FACT_GATE_REWRITE", value)
    with mock.patch("newsroom.swarm_dispatcher.fact_gate.check", return_value=_gate(1)) as check, \
         mock.patch("newsroom.swarm_dispatcher.fact_gate.rewrite_prompt") as prompt:
        result = _save(dispatcher, conn, client)

    check.assert_called_once()
    prompt.assert_not_called()
    assert client.models.calls == 1
    assert result["fact_gate_status"] == "flagged"


def test_fact_gate_rewrite_defaults_on(monkeypatch):
    """Unset means the correction pass runs, as every other gate test assumes."""
    monkeypatch.delenv("FACT_GATE_REWRITE", raising=False)
    dispatcher, conn = _saving_dispatcher(columns=True)
    client = _Client(["first draft", "second draft"])
    with mock.patch("newsroom.swarm_dispatcher.fact_gate.check", side_effect=[_gate(1), _gate(0)]), \
         mock.patch("newsroom.swarm_dispatcher.fact_gate.rewrite_prompt", return_value="fix it"):
        result = _save(dispatcher, conn, client)

    assert result["fact_gate_status"] == "rewritten"
    assert client.models.calls == 2


def test_a_database_without_the_columns_still_saves_the_article(capsys):
    dispatcher, conn = _saving_dispatcher(columns=False)
    client = _Client(["a true article", "a rewrite"])
    with mock.patch("newsroom.swarm_dispatcher.fact_gate.check", return_value=_gate(0)):
        result = _save(dispatcher, conn, client)

    assert result["article_id"] == 42
    assert result["fact_gate_status"] == "clean"      # still judged and logged
    (sql, params), = conn.cur.inserts()
    assert "fact_gate_status" not in sql
    assert len(params) == 11
    probes = [s for s, _ in conn.cur.executed if "INFORMATION_SCHEMA.COLUMNS" in s.upper()]
    assert len(probes) == 1                           # probed once, then the old INSERT
    assert "[FACT GATE COLUMN MISSING]" in capsys.readouterr().out


def test_a_checker_that_raises_is_caught_and_the_article_still_saves():
    dispatcher, conn = _saving_dispatcher(columns=True)
    client = _Client(["a true article"])
    with mock.patch("newsroom.swarm_dispatcher.fact_gate.check", side_effect=RuntimeError("checker down")):
        result = _save(dispatcher, conn, client)

    assert result["fact_gate_status"] == "skipped"
    assert result["fact_gate"] is None
    assert result["article_id"] == 42
    (sql, params), = conn.cur.inserts()
    assert params[-2] == "skipped" and params[-1] is None


def test_a_rewrite_that_returns_nothing_keeps_the_flagged_article():
    dispatcher = _dispatcher(tools=[])
    client = _Client(["first draft"])
    original_create = client.chats.create

    def create(**kwargs):
        chat = original_create(**kwargs)
        calls = {"n": 0}
        send = chat.send_message

        def send_message(prompt):
            calls["n"] += 1
            if calls["n"] > 1:                        # the correction call returns no text
                return SimpleNamespace(text=None, candidates=[])
            return send(prompt)
        chat.send_message = send_message
        return chat
    client.chats.create = create

    with mock.patch("newsroom.swarm_dispatcher.fact_gate.check", return_value=_gate(1)), \
         mock.patch("newsroom.swarm_dispatcher.fact_gate.rewrite_prompt", return_value="fix it"):
        result = dispatcher._execute_agent(_prompt(), 2036, 18, None, live=True,
                                           model="muse-spark-1.3-contributor", save_to_db=False,
                                           client=client)

    assert result["fact_gate_status"] == "flagged"
    assert result["text"] == "first draft"            # the contradicting text stands, visibly flagged
    assert result["fact_gate"]["rewritten"] is False   # nothing was adopted (R5a F5)
    assert result["fact_gate"]["rewrite_attempted"] is True


def test_a_comparison_capture_run_is_not_gated():
    """The capture seam records the writer's raw output (tools/article_model_compare.py): no checker call,
    no correction pass, no evidence list, whatever the environment says."""
    dispatcher = _dispatcher(tools=[])
    client = _Client(["raw text"])
    capture = {}
    with mock.patch("newsroom.swarm_dispatcher.fact_gate.check") as check:
        result = dispatcher._execute_agent(_prompt(), 2036, 18, None, live=True,
                                           model="muse-spark-1.3-contributor", save_to_db=False,
                                           client=client, capture=capture)

    check.assert_not_called()
    assert client.models.calls == 1
    assert result["fact_gate"] is None                # no verdict on a run that is never saved
    assert result["fact_gate_status"] in (None, "skipped")
    assert capture["text"] == "raw text"
    assert capture["rewrites"] == []


def test_an_offline_mock_run_is_not_gated():
    dispatcher = _dispatcher(tools=[])
    with mock.patch("newsroom.swarm_dispatcher.fact_gate.check") as check:
        result = dispatcher._execute_agent(_prompt(), 2036, 18, None, live=False, save_to_db=False)
    check.assert_not_called()
    assert result["fact_gate_status"] is None
    assert result["fact_gate"] is None


def test_an_unmigrated_database_is_gated_log_only_and_never_rewritten(capsys):
    """R5a F2: with no fact_gate_status column nothing may be rewritten — a rewrite saved with no
    record of it is silent alteration, which is worse than a flagged original."""
    dispatcher, conn = _saving_dispatcher(columns=False)
    client = _Client(["wrong draft", "corrected draft"])
    with mock.patch("newsroom.swarm_dispatcher.fact_gate.check", return_value=_gate(1)) as check, \
         mock.patch("newsroom.swarm_dispatcher.fact_gate.rewrite_prompt") as prompt:
        result = _save(dispatcher, conn, client)

    check.assert_called_once()                        # judged, never re-checked
    prompt.assert_not_called()                        # no correction message at all
    assert client.models.calls == 1                   # the writer's call only
    assert result["text"] == "wrong draft"            # the writer's own text is what ships
    assert result["fact_gate_status"] == "flagged"
    assert result["fact_gate"]["rewritten"] is False
    assert result["fact_gate"]["rewrite_attempted"] is False
    (sql, params), = conn.cur.inserts()
    assert "fact_gate_status" not in sql              # the old INSERT
    assert params[9] == "wrong draft"
    probes = [s for s, _ in conn.cur.executed if "INFORMATION_SCHEMA.COLUMNS" in s.upper()]
    assert len(probes) == 1 and "table_schema = current_schema()" in probes[0]   # R5a F6
    out = capsys.readouterr().out
    assert "[FACT GATE COLUMN MISSING]" in out and "log-only" in out


def test_the_checker_is_never_handed_the_writers_client_or_model():
    """R5a F1, as landed in 45e58d1: the checker builds its own client for FACT_GATE_MODEL, so the
    writer's client is not billed for it and the writer's Go model is not silently 'skipped'."""
    dispatcher, conn = _saving_dispatcher(columns=True)
    client = _Client(["a draft"])
    with mock.patch("newsroom.swarm_dispatcher.fact_gate.check", return_value=_gate(0)) as check:
        _save(dispatcher, conn, client)

    args, kwargs = check.call_args
    from newsroom import fact_gate as fact_gate_module
    assert set(kwargs) == {"session"}                 # no client=, no model= (the 546b9fa defect)
    assert isinstance(kwargs["session"], fact_gate_module.CheckerSession)
    assert len(args) == 2                             # (text, evidence) only
    assert args[0] == "a draft"
    assert client.models.calls == 1                   # one writer call; the checker's is its own


def test_the_checker_sees_the_whole_tool_result_past_twelve_thousand_characters():
    """R5a F3: a 12,000-character slice cut facts the writer saw out of the checker's view while the
    writer still had them, so real claims came back 'not in evidence'."""
    tail = "TAIL_FACT: Sam Hollis threw for 3,900 yards."

    def long_lookup(city: str) -> str:
        """A tool result longer than the old 12,000-character evidence cap."""
        return "x" * 13_000 + tail

    dispatcher = _dispatcher(tools=[long_lookup])
    client = _Client(["a draft"])
    with mock.patch("newsroom.swarm_dispatcher.fact_gate.check", return_value=_gate(0)) as check:
        dispatcher._execute_agent(_prompt(), 2036, 18, None, live=True,
                                  model="muse-spark-1.3-contributor", save_to_db=False,
                                  client=client)

    evidence = check.call_args[0][1]
    assert tail in evidence
    assert len(evidence) > 13_000


def test_a_rewrite_that_breaks_a_structured_article_is_rejected(capsys):
    """R5a F5: a fact-gate correction that drops a team from the Power Rankings is discarded — the
    pre-rewrite validated text ships — instead of publishing a page no table can be stored from."""
    dispatcher = _dispatcher(tools=[])
    dispatcher._power_rankings_team_index = lambda: []
    first = "# Power Rankings\n\n1. Bears\n2. Bills\n...\n32. Cardinals"
    broken = "# Power Rankings\n\n1. Bears"
    client = _Client([first, broken])

    with mock.patch("newsroom.swarm_dispatcher.parse_power_rankings",
                    side_effect=lambda text, index: ([], ["Missing ranks: [32]"] if text == broken else [])), \
         mock.patch("newsroom.swarm_dispatcher.fact_gate.check", side_effect=[_gate(1), _gate(0)]), \
         mock.patch("newsroom.swarm_dispatcher.fact_gate.rewrite_prompt", return_value="fix it"):
        result = dispatcher._execute_agent(_prompt(article_type="POWER_RANKINGS"), 2036, 18, None,
                                          live=True, model="muse-spark-1.3-contributor",
                                          save_to_db=False, client=client)

    assert client.models.calls == 2                   # writer + correction
    assert result["text"] == first                    # the validated original stands
    assert result["fact_gate_status"] == "flagged"
    assert result["fact_gate"]["rewritten"] is False
    assert result["fact_gate"]["rewrite_attempted"] is True
    assert "rewrite rejected" in capsys.readouterr().out


def test_an_all_pro_rewrite_off_the_stored_ballot_is_rejected(capsys):
    """audit-fact-gate-2 N1: `_structured_article_errors` returned on the type's own parser first,
    so the stored-ballot branches could never run for the only two types a ballot exists for. With
    the media panel's ballot stored, a rewrite that names another player must be rejected — the
    original ships labelled `flagged` — not adopted and published as `rewritten`."""
    dispatcher = _dispatcher(tools=[])
    dispatcher._all_pro_roster_index = lambda season: {}
    dispatcher._ballot_brief = lambda season, week, at_id: {
        "kind": "all_pro", "stored": [{"award_type": "First Team All-Pro", "slot": "QB", "player_id": 1}],
        "text": "STORED BALLOT RESULTS"}
    first = "# All-Pro Roster\n\n- **QB**: Stored Guy, Carolina Panthers — voted in by the panel"
    off_ballot = "# All-Pro Roster\n\n- **QB**: Other Guy, Chicago Bears — my own pick"
    client = _Client([first, off_ballot])

    def stored_check(text, stored, index):
        return [] if text == first else [
            "First Team All-Pro: Other Guy at QB was not voted in by the media panel"]

    with mock.patch("newsroom.swarm_dispatcher.parse_all_pro", return_value=([], [])), \
         mock.patch("newsroom.swarm_dispatcher.check_all_pro_against_stored", side_effect=stored_check), \
         mock.patch("newsroom.swarm_dispatcher.fact_gate.check", side_effect=[_gate(1), _gate(0)]), \
         mock.patch("newsroom.swarm_dispatcher.fact_gate.rewrite_prompt", return_value="fix it"):
        result = dispatcher._execute_agent(_prompt(article_type="OFFICIAL_AP_ALL_PRO_ROSTER"), 2036, 19,
                                           None, live=True, model="muse-spark-1.3-contributor",
                                           save_to_db=False, client=client)

    assert client.models.calls == 2                   # writer + one correction pass
    assert result["text"] == first                    # the on-ballot original stands
    assert result["fact_gate_status"] == "flagged"
    assert result["fact_gate"]["rewritten"] is False   # off-ballot is never a rewrite
    assert result["fact_gate"]["rewrite_attempted"] is True
    out = capsys.readouterr().out
    assert "rewrite rejected" in out and "not voted in by the media panel" in out


def test_a_week_22_awards_rewrite_off_the_stored_ballot_is_rejected(capsys):
    """audit-fact-gate-2 N1, the awards half: the Week 22 AWARDS_TRACKER rewrite is checked against
    the stored winners, so naming anyone but the panel's winner is rejected."""
    dispatcher = _dispatcher(tools=[])
    dispatcher._all_pro_roster_index = lambda season: {}
    dispatcher._coach_index = lambda season: {}
    dispatcher._ballot_brief = lambda season, week, at_id: {
        "kind": "awards", "stored": {"MVP": {"player_id": 1, "name": "Stored Guy", "team_id": 1}},
        "text": "STORED BALLOT RESULTS"}
    first = "# Awards\n\n- **MVP**: Stored Guy, Carolina Panthers — the panel's winner"
    off_ballot = "# Awards\n\n- **MVP**: Other Guy, Chicago Bears — my own pick"
    client = _Client([first, off_ballot])

    def stored_check(text, stored, roster_index, coach_index):
        return [] if text == first else [
            "MVP: the article names Other Guy, but the media panel's ballots chose Stored Guy"]

    with mock.patch("newsroom.swarm_dispatcher.parse_award_winners", return_value=([], [])), \
         mock.patch("newsroom.swarm_dispatcher.check_awards_against_stored", side_effect=stored_check), \
         mock.patch("newsroom.swarm_dispatcher.fact_gate.check", side_effect=[_gate(1), _gate(0)]), \
         mock.patch("newsroom.swarm_dispatcher.fact_gate.rewrite_prompt", return_value="fix it"):
        result = dispatcher._execute_agent(_prompt(article_type="AWARDS_TRACKER"), 2036, 22, None,
                                           live=True, model="muse-spark-1.3-contributor",
                                           save_to_db=False, client=client)

    assert result["text"] == first
    assert result["fact_gate_status"] == "flagged"
    assert result["fact_gate"]["rewritten"] is False
    assert result["fact_gate"]["rewrite_attempted"] is True
    out = capsys.readouterr().out
    assert "rewrite rejected" in out and "media panel's ballots chose Stored Guy" in out


def test_a_validator_that_raises_rejects_the_rewrite(capsys):
    """audit-fact-gate-2 N3: the structural check caught every exception and returned [], so a
    validator that could not read the rewrite let it through. It now fails closed."""
    dispatcher = _dispatcher(tools=[])
    dispatcher._power_rankings_team_index = lambda: []
    first = "# Power Rankings\n\n1. Bears\n2. Bills\n...\n32. Cardinals"
    broken = "# Power Rankings\n\n1. Bears"
    client = _Client([first, broken])

    def parse(text, index):
        if text == broken:
            raise RuntimeError("parser blew up on the rewrite")
        return [], []

    with mock.patch("newsroom.swarm_dispatcher.parse_power_rankings", side_effect=parse), \
         mock.patch("newsroom.swarm_dispatcher.fact_gate.check", side_effect=[_gate(1), _gate(0)]), \
         mock.patch("newsroom.swarm_dispatcher.fact_gate.rewrite_prompt", return_value="fix it"):
        result = dispatcher._execute_agent(_prompt(article_type="POWER_RANKINGS"), 2036, 18, None,
                                           live=True, model="muse-spark-1.3-contributor",
                                           save_to_db=False, client=client)

    assert result["text"] == first                    # a rewrite nothing could read is not published
    assert result["fact_gate_status"] == "flagged"
    assert result["fact_gate"]["rewritten"] is False
    assert result["fact_gate"]["rewrite_attempted"] is True
    out = capsys.readouterr().out
    assert "rewrite rejected" in out and "could not be validated" in out




def test_a_fully_corrected_article_keeps_the_drafts_contradicted_claims():
    """Triage §6.4: today only the kept text's claims are stored, so an article the correction pass
    fixed completely loses the record of what was wrong. `claims_first` keeps the draft's."""
    dispatcher, conn = _saving_dispatcher(columns=True)
    client = _Client(["a wrong draft", "a corrected draft"])
    draft = [dict(CONTRADICTED_CLAIM, claim=f"Wrong claim {i}.") for i in range(3)]
    kept = [SUPPORTED_CLAIM]
    with mock.patch("newsroom.swarm_dispatcher.fact_gate.check",
                    side_effect=[_gate_with(draft), _gate_with(kept)]), \
         mock.patch("newsroom.swarm_dispatcher.fact_gate.rewrite_prompt", return_value="fix it"):
        result = _save(dispatcher, conn, client)

    assert result["fact_gate_status"] == "rewritten"
    payload = result["fact_gate"]
    assert [c["claim"] for c in payload["claims_first"]] == [f"Wrong claim {i}." for i in range(3)]
    assert payload["claims"] == []                     # the published text contradicts nothing
    (sql, params), = conn.cur.inserts()
    stored = json.loads(params[-1])
    assert [c["claim"] for c in stored["claims_first"]] == [f"Wrong claim {i}." for i in range(3)]
    assert stored["claims"] == []                      # the reading view renders `claims` as before
    assert "a wrong draft" not in params[-1] and "a corrected draft" not in params[-1]


def test_the_draft_claims_are_kept_even_when_the_rewrite_is_discarded():
    dispatcher, conn = _saving_dispatcher(columns=True)
    client = _Client(["first draft", "second draft"])
    draft = [dict(CONTRADICTED_CLAIM, claim="Draft-only error.")]
    with mock.patch("newsroom.swarm_dispatcher.fact_gate.check",
                    side_effect=[_gate_with(draft), _gate(1)]), \
         mock.patch("newsroom.swarm_dispatcher.fact_gate.rewrite_prompt", return_value="fix it"):
        result = _save(dispatcher, conn, client)

    assert result["fact_gate_status"] == "flagged"
    assert result["fact_gate"]["rewritten"] is False
    assert [c["claim"] for c in result["fact_gate"]["claims_first"]] == ["Draft-only error."]


def test_a_cut_evidence_window_stores_truncated_with_its_counts():
    """Triage §4.3: the gate knows the window was cut; the row must say so, additively."""
    dispatcher, conn = _saving_dispatcher(columns=True)
    client = _Client(["a true article"])
    truncation = {"truncated": True, "evidence_truncated": True, "evidence_missing": 1234,
                  "brief_truncated": False, "brief_missing": 0}
    with mock.patch("newsroom.swarm_dispatcher.fact_gate.check",
                    return_value=_gate_with([SUPPORTED_CLAIM], truncated=True,
                                            truncation=truncation)):
        result = _save(dispatcher, conn, client)

    payload = result["fact_gate"]
    assert payload["truncated"] is True
    assert payload["truncation"]["evidence_missing"] == 1234
    assert payload["attempts"][0]["truncated"] is True
    (sql, params), = conn.cur.inserts()
    stored = json.loads(params[-1])
    assert stored["truncated"] is True
    assert stored["truncation"] == truncation
    assert stored["attempts"][0]["truncated"] is True


def test_a_guarded_claim_is_stored_with_what_the_machine_removed():
    """F4 (triage §6.4): a per-game downgrade is not silent. The claim leaves `claims` (it is no
    longer CONTRADICTED) but the payload's `guarded` says what the rule took out."""
    dispatcher, conn = _saving_dispatcher(columns=True)
    client = _Client(["a draft that only an average refutes"])
    guarded_claim = {
        "claim": "The Bears ran for 219 yards against Carolina.",
        "verdict": "UNSUPPORTED",
        "evidence": 'Bears "rush_yds_per_game": 113.0',
        "derived": False,
        "checker_verdict": "CONTRADICTED",
        "guard": "per_game",
    }
    with mock.patch("newsroom.swarm_dispatcher.fact_gate.check",
                    return_value=_gate_with([guarded_claim])):
        result = _save(dispatcher, conn, client)

    assert result["fact_gate_status"] == "clean"
    payload = result["fact_gate"]
    assert payload["claims"] == []
    assert payload["guarded"] == [{"claim": "The Bears ran for 219 yards against Carolina.",
                                   "evidence": 'Bears "rush_yds_per_game": 113.0'}]
    (sql, params), = conn.cur.inserts()
    stored = json.loads(params[-1])
    assert stored["guarded"] == payload["guarded"]
    assert stored["claims"] == []


def test_a_payload_without_a_guarded_claim_stores_an_empty_list():
    """The key is always present, so a reader never has to guess whether the guard ran."""
    dispatcher, conn = _saving_dispatcher(columns=True)
    client = _Client(["a true article"])
    with mock.patch("newsroom.swarm_dispatcher.fact_gate.check", return_value=_gate(0)):
        _save(dispatcher, conn, client)

    (sql, params), = conn.cur.inserts()
    assert json.loads(params[-1])["guarded"] == []


def test_a_whole_window_stores_truncated_false():
    """`false` is stored, not left absent, so a row can be read either way without guessing."""
    dispatcher, conn = _saving_dispatcher(columns=True)
    client = _Client(["a true article"])
    with mock.patch("newsroom.swarm_dispatcher.fact_gate.check", return_value=_gate(0)):
        _save(dispatcher, conn, client)

    (sql, params), = conn.cur.inserts()
    stored = json.loads(params[-1])
    assert stored["truncated"] is False
    assert stored["attempts"][0]["truncated"] is False


def test_the_stored_truncation_is_the_check_that_produced_the_published_text():
    """An adopted rewrite re-checked over a whole window is not reported as cut because the draft was."""
    dispatcher, conn = _saving_dispatcher(columns=True)
    client = _Client(["wrong draft", "corrected draft"])
    first = _gate_with([CONTRADICTED_CLAIM], truncated=True,
                       truncation={"truncated": True, "evidence_truncated": True,
                                   "evidence_missing": 900, "brief_truncated": False,
                                   "brief_missing": 0})
    second = _gate_with([SUPPORTED_CLAIM], truncated=False)
    with mock.patch("newsroom.swarm_dispatcher.fact_gate.check", side_effect=[first, second]), \
         mock.patch("newsroom.swarm_dispatcher.fact_gate.rewrite_prompt", return_value="fix it"):
        result = _save(dispatcher, conn, client)

    payload = result["fact_gate"]
    assert payload["truncated"] is False
    assert [a["truncated"] for a in payload["attempts"]] == [True, False]
    (sql, params), = conn.cur.inserts()
    assert json.loads(params[-1])["truncated"] is False


def test_the_notice_counts_the_weeks_articles():
    from newsroom.weekly_run import fact_gate_summary
    cur = _FakeCursor(count_row=(12, 10, 1))
    line = fact_gate_summary(cur, 2036, 18)
    assert line == "12 articles written, 10 fact-gated (1 flagged)"
    assert "content_type = 'ARTICLE'" in cur.executed[0][0]   # TWEET rows are never articles
    assert cur.executed[0][1] == (2036, 18)


def test_the_notice_is_silent_without_the_column():
    from newsroom.weekly_run import fact_gate_summary
    assert fact_gate_summary(_FakeCursor(count_raises=True), 2036, 18) is None


def test_a_correction_replys_preamble_is_never_published():
    """The rewrite adoption defect found in the 2026 week-2 slate: the reply to `rewrite_prompt` is
    published in place of the article, and article #4's reply opened with a sentence about the fix
    ("The claim is correct ... Corrected article below"), which the reading view rendered as the
    article's lead paragraph. Only the reply's article is adopted, and the re-check judges that."""
    dispatcher = _dispatcher(tools=[])
    first = "# Headline\n\nDeMarco Ward led the front."
    reply = ("The claim is correct in every particular except the first name: the evidence names him "
             "Divine Deablo, not DeMarco. Corrected article below, with only that line changed.\n\n"
             "---\n\n# Headline\n\nDivine Deablo led the front.")
    corrected = "# Headline\n\nDivine Deablo led the front."
    client = _Client([first, reply])

    with mock.patch("newsroom.swarm_dispatcher.fact_gate.check",
                    side_effect=[_gate(1), _gate(0)]) as check, \
         mock.patch("newsroom.swarm_dispatcher.fact_gate.rewrite_prompt", return_value="fix it"):
        result = dispatcher._execute_agent(_prompt(), 2036, 18, None, live=True,
                                           model="muse-spark-1.3-contributor", save_to_db=False,
                                           client=client)

    assert result["text"] == corrected             # the note about the fix is not article text
    assert result["fact_gate_status"] == "rewritten"
    assert result["fact_gate"]["rewritten"] is True
    assert "Corrected article below" not in result["text"]
    assert check.call_args_list[1][0][0] == corrected   # the re-check judged the article, not the note


# ------------------------------------------------- T-13 grounded quote provenance in the payload

def test_the_payload_stores_quote_provenance_and_grounding():
    dispatcher, conn = _saving_dispatcher(columns=True)
    client = _Client(["a true article"])
    gate = _gate(0)
    gate["quote_provenance"] = [{
        "quote": "We own it.", "speaker": "Dave Canales", "speaker_kind": "head_coach",
        "provenance": "transcript", "verified": True, "voiced_safe": True,
    }]
    gate["grounding"] = {"issues": [], "summary": {"quotes_total": 1, "issues": 0}}
    with mock.patch("newsroom.swarm_dispatcher.fact_gate.check", return_value=gate):
        result = _save(dispatcher, conn, client)

    payload = result["fact_gate"]
    assert payload["quote_provenance"][0]["provenance"] == "transcript"
    assert payload["quote_provenance"][0]["voiced_safe"] is True
    assert payload["grounding"]["summary"]["quotes_total"] == 1
    (sql, params), = conn.cur.inserts()
    stored = json.loads(params[-1])
    assert stored["quote_provenance"] == payload["quote_provenance"]
    assert stored["grounding"] == payload["grounding"]


def test_a_deterministic_quote_finding_triggers_a_rewrite_and_the_new_provenance_is_kept():
    dispatcher, conn = _saving_dispatcher(columns=True)
    client = _Client(["first draft", "second draft"])
    draft = _gate_with([{
        "claim": 'Head-coach quotation attributed to Dave Canales is not verbatim in any press '
                 'conference transcript: "Totally invented words."',
        "verdict": "CONTRADICTED",
        "evidence": "not in press conference transcript (head-coach quotes are transcript-only)",
        "derived": False, "category": "quote_provenance", "check": "head_coach_quote",
    }])
    draft["quote_provenance"] = [{
        "quote": "Totally invented words.", "speaker": "Dave Canales",
        "speaker_kind": "head_coach", "provenance": "invented_head_coach",
        "verified": False, "voiced_safe": False,
    }]
    draft["grounding"] = {"issues": [{
        "claim": draft["claims"][0]["claim"], "verdict": "CONTRADICTED",
        "evidence": draft["claims"][0]["evidence"], "category": "quote_provenance",
        "check": "head_coach_quote",
    }], "summary": {"quotes_total": 1, "issues": 1}}
    fixed = _gate_with([SUPPORTED_CLAIM])
    fixed["quote_provenance"] = []
    fixed["grounding"] = {"issues": [], "summary": {"quotes_total": 0, "issues": 0}}
    with mock.patch("newsroom.swarm_dispatcher.fact_gate.check", side_effect=[draft, fixed]) as check, \
         mock.patch("newsroom.swarm_dispatcher.fact_gate.rewrite_prompt", return_value="fix the quote") as prompt:
        result = _save(dispatcher, conn, client)

    assert result["fact_gate_status"] == "rewritten"
    assert result["text"] == "second draft"
    assert prompt.called
    payload = result["fact_gate"]
    assert payload["rewritten"] is True
    assert payload["quote_provenance"] == []
    assert payload["grounding"]["issues"] == []
    assert payload["claims_first"][0]["claim"].startswith("Head-coach quotation")
    assert len(check.call_args_list) == 2


def test_a_clean_mock_checker_still_triggers_one_rewrite_and_keeps_the_draft_provenance():
    """M-5472: deterministic groundedness is enough even when the LLM checker reports nothing wrong.

    The rewrite is still wrong (a different invented head-coach quote), so it is discarded and the
    retained draft's provenance — not the rewrite's — is what the saved payload describes.
    """
    class _CleanChecker:
        def __init__(self):
            self.models = self
            self.calls = 0

        def generate_content(self, model=None, contents=None, config=None):
            self.calls += 1
            return SimpleNamespace(text=json.dumps({"claims": [SUPPORTED_CLAIM]}))

    def brief(city: str) -> str:
        """Return the team brief."""
        # Another coach's transcript carries the first draft's words: only speaker-attributed matching
        # refuses them for Canales, so this test fails on the pre-fix build (no rewrite is triggered).
        return ('ASSIGNMENT BRIEF:\n{"season": 2036, "team": "Carolina Panthers", '
                '"head_coach": "Dave Canales (season 2 with the team)"}\n\n'
                'TOOL get_press_conference(team_identifier="KC"):\n'
                'KC Andy Reid: Week 1 vs ATL, W 24-17 (CLOSED)\n'
                'Q joe: Coach?\n'
                'A: Totally invented words.\n')

    dispatcher, conn = _saving_dispatcher(tools=[brief])
    client = _Client([
        '# Headline\n\nHead coach Dave Canales said, "Totally invented words."',
        '# Headline\n\nHead coach Dave Canales said, "Different invented words."',
    ])
    checker = _CleanChecker()
    with mock.patch("newsroom.fact_gate.client_for_model", return_value=(checker, None)):
        result = _save(dispatcher, conn, client)

    assert result["fact_gate_status"] == "flagged"
    assert result["text"].endswith('"Totally invented words."')
    payload = result["fact_gate"]
    assert payload["rewritten"] is False
    assert payload["rewrite_attempted"] is True
    assert client.models.calls == 2                 # one draft + one correction reply, no second rewrite
    assert checker.calls == 2                       # draft check + one re-check
    assert len(payload["attempts"]) == 2
    assert [a["counts"]["CONTRADICTED"] for a in payload["attempts"]] == [1, 1]
    assert len(payload["quote_provenance"]) == 1
    assert payload["quote_provenance"][0]["quote"] == "Totally invented words."
    assert payload["quote_provenance"][0]["provenance"] == "invented_head_coach"
    assert payload["grounding"]["issues"][0]["check"] == "head_coach_quote"
    (sql, params), = conn.cur.inserts()
    stored = json.loads(params[-1])
    assert stored["quote_provenance"] == payload["quote_provenance"]
    assert stored["rewritten"] is False and stored["rewrite_attempted"] is True


def test_fact_gate_check_and_recheck_reuse_one_checker_client():
    """C1: the re-check after a rewrite uses the first check's checker client/session, not a second Go
    session. On the pre-fix build `client_for_model` is called twice (one per check())."""
    class _Checker:
        def __init__(self):
            self.models = self
            self.calls = 0

        def generate_content(self, model=None, contents=None, config=None):
            self.calls += 1
            claim = CONTRADICTED_CLAIM if self.calls == 1 else SUPPORTED_CLAIM
            return SimpleNamespace(text=json.dumps({"claims": [claim]}))

    dispatcher, conn = _saving_dispatcher(columns=True)
    writer = _Client(["first draft", "corrected draft"])
    checker = _Checker()
    with mock.patch("newsroom.fact_gate.client_for_model",
                    return_value=(checker, None)) as factory:
        result = _save(dispatcher, conn, writer)

    assert result["fact_gate_status"] == "rewritten"
    assert checker.calls == 2                         # check + re-check
    assert factory.call_count == 1                    # one checker client/session built, reused
    assert writer.models.calls == 2                   # writer client still separate
