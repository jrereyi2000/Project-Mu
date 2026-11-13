"""`SwarmDispatcher` reserved ids: the INSERT branches, the plan functions)Skip and the
dispatch wrappers' reserve-only-when-saving rule (plan U1).

Offline: a fake google-genai client and a fake psycopg.connect.
Run: pytest -m "not integration" tests/test_swarm_feed_ids.py
"""
import os
from types import SimpleNamespace
from unittest import mock

import pytest

from newsroom.article_jobs import ArticleJob


class _Response:
    def __init__(self, text):
        self.text = text
        self.candidates = []


class _Chat:
    def __init__(self, client, config):
        self.client = client
        self.config = config

    def send_message(self, prompt):
        return self.client.models._generate_content(model="fake", contents=prompt)


class _Chats:
    def __init__(self, client):
        self.client = client

    def create(self, **kwargs):
        return _Chat(self.client, kwargs.get("config"))


class _Models:
    def __init__(self):
        self.calls = 0

    def _generate_content(self, *args, **kwargs):
        self.calls += 1
        return _Response("Mock analysis body.")


class _Client:
    def __init__(self):
        self.models = _Models()
        self.chats = _Chats(self)


class _FakeCur:
    def __init__(self, article_id):
        self.article_id = article_id
        self.statements = []
        self.params = []

    def execute(self, sql, params=None):
        self.statements.append(sql)
        self.params.append(params)

    def fetchone(self):
        return (self.article_id,)

    def fetchall(self):
        return []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _FakeConn:
    def __init__(self, cur):
        self.cur = cur
        self.commits = 0

    def cursor(self):
        return self.cur

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def commit(self):
        self.commits += 1


class _NoopTagger:
    def extract_and_store_entities(self, **kwargs):
        return {"teams": [], "players": []}


def _dispatcher():
    from newsroom.swarm_dispatcher import SwarmDispatcher
    disp = SwarmDispatcher(api_key="fake-key", debug_mode=False)
    disp.tools_for = lambda article_type=None: []
    disp._ballot_brief = lambda *a, **k: None
    disp.entity_tagger = _NoopTagger()
    disp._record_agent_memory = lambda *a, **k: None
    return disp


def _prompt(**extra):
    base = {
        "display_name": "Tester", "handle": "TESTER", "content_type": "ARTICLE",
        "article_type": "MACRO_SLATE_RECAP", "article_type_name": "Slate Recap", "slot": "Hero Slot",
        "system_instruction": "Write like a columnist.", "task_instruction": "Write the recap.",
        "archetype": "TESTER",
    }
    base.update(extra)
    return base


def _run_insert(dispatcher, cur, *, feed_id):
    """Drive `_execute_agent` through the save path with a fake client and connect."""
    os.environ["FACT_GATE_ARTICLES"] = "0"
    client = _Client()
    with mock.patch("newsroom.swarm_dispatcher.psycopg.connect", return_value=_FakeConn(cur)), \
         mock.patch("db.llm_usage.UsageMeter.record"):
        dispatcher._execute_agent(
            _prompt(), 2036, 4, None, live=True, model="m", save_to_db=True,
            client=client, feed_id=feed_id,
        )
    assert client.models.calls == 1


# --- _execute_agent(feed_id=...) puts id first in both INSERT branches ---


def test_feed_id_is_first_column_in_the_fact_gate_insert():
    cur = _FakeCur(article_id=7)
    disp = _dispatcher()
    disp._fact_gate_columns_available = lambda cur=None: True
    _run_insert(disp, cur, feed_id=55)
    sql = cur.statements[0]
    assert sql.lstrip().startswith("INSERT INTO news_feed (id, season")
    assert cur.params[0][0] == 55


def test_feed_id_is_first_column_in_the_legacy_insert():
    cur = _FakeCur(article_id=8)
    disp = _dispatcher()
    disp._fact_gate_columns_available = lambda cur=None: False
    _run_insert(disp, cur, feed_id=66)
    sql = cur.statements[0]
    assert sql.lstrip().startswith("INSERT INTO news_feed (id, season")
    assert cur.params[0][0] == 66


def test_sql_is_unchanged_without_feed_id():
    os.environ["FACT_GATE_ARTICLES"] = "0"
    cur = _FakeCur(article_id=9)
    disp = _dispatcher()
    disp._fact_gate_columns_available = lambda cur=None: True
    client = _Client()
    with mock.patch("newsroom.swarm_dispatcher.psycopg.connect", return_value=_FakeConn(cur)), \
         mock.patch("db.llm_usage.UsageMeter.record"):
        disp._execute_agent(_prompt(), 2036, 4, None, live=True, model="m", save_to_db=True,
                            client=client)
    sql = cur.statements[0]
    assert sql.lstrip().startswith("INSERT INTO news_feed (season, week, team_id")
    assert not sql.lstrip().startswith("INSERT INTO news_feed (id, season")


# --- plan_weekly_national returns commission order ---


def _article_job(**kw):
    base = dict(desk="national", slot="Slot 1", label="x by y", prompt={"display_name": "y"},
                team_id=None, article_type="MACRO_SLATE_RECAP", feed_id=None)
    base.update(kw)
    return ArticleJob(**base)


def test_plan_weekly_national_returns_commission_order():
    disp = _dispatcher()
    commissioned = [
        {"slot": "Hero Slot", "article_type_id": "MACRO_SLATE_RECAP", "article_type_name": "Slate Recap",
         "display_name": "Writer A", "archetype": "A",
         "agent_record": ["a", "A", "mem", "handleA", "Writer A", 7], "target": None},
        {"slot": "Slot 1", "article_type_id": "SLATE_LOOKAHEAD_PREDICTIONS", "article_type_name": "Lookahead",
         "display_name": "Writer B", "archetype": "B",
         "agent_record": ["b", "B", "mem", "handleB", "Writer B", 8],
         "target": {"team_id": 21, "team_name": "Panthers"}},
        {"slot": "Standalone", "article_type_id": "POWER_RANKINGS", "article_type_name": "Power Rankings",
         "display_name": "Writer C", "archetype": "C",
         "agent_record": ["c", "C", "mem", "handleC", "Writer C", 9], "target": None},
    ]
    with mock.patch.object(disp, "commission_weekly_editorial_slate", return_value=commissioned), \
         mock.patch.object(disp, "compile_agent_prompt", return_value={"display_name": "x"}) as cap:
        jobs = disp.plan_weekly_national({"k": 1}, 2036, 4)
    assert [j.slot for j in jobs] == ["Hero Slot", "Slot 1", "Standalone"]
    assert [j.article_type for j in jobs] == ["MACRO_SLATE_RECAP", "SLATE_LOOKAHEAD_PREDICTIONS",
                                              "POWER_RANKINGS"]
    assert [j.desk for j in jobs] == ["national"] * 3
    assert jobs[0].team_id == 7      # untargeted slot -> writer's assigned team
    assert jobs[1].team_id == 21     # targeted slot -> subject team
    assert all(j.feed_id is None for j in jobs)
    assert cap.call_count == 3


# --- plan_weekly_fantasy returns [] in week 20 ---


def test_plan_weekly_fantasy_returns_empty_in_week_20():
    disp = _dispatcher()
    assert disp.plan_weekly_fantasy(2036, 20) == []


def test_plan_weekly_fantasy_returns_jobs_in_an_active_week():
    disp = _dispatcher()
    slate = [
        {"slot": "Fantasy 1", "article_type_id": "FANTASY_START_SIT", "article_type_name": "Start/Sit",
         "display_name": "BERRY", "archetype": "BERRY",
         "agent_record": ["berry", "BERRY", "mem", "@berry", "BERRY", None], "desk_note": None},
        {"slot": "Fantasy Shelf 1", "article_type_id": "FANTASY_RANKINGS_TIERS",
         "article_type_name": "Rankings & Tiers", "display_name": "YATES", "archetype": "YATES",
         "agent_record": ["yates", "YATES", "mem", "@yates", "YATES", None], "desk_note": None},
    ]
    with mock.patch.object(disp, "commission_fantasy_slate", return_value=slate), \
         mock.patch.object(disp, "compile_agent_prompt", return_value={"display_name": "x"}) as cap:
        jobs = disp.plan_weekly_fantasy(2036, 4)
    assert [j.slot for j in jobs] == ["Fantasy 1", "Fantasy Shelf 1"]
    assert [j.desk for j in jobs] == ["fantasy"] * 2
    assert all(j.team_id is None for j in jobs)
    assert cap.call_count == 2


# --- dispatch_weekly_* reserve only when live and save_to_db ---


def test_dispatch_weekly_national_reserves_only_when_live_and_save_to_db():
    disp = _dispatcher()
    job = _article_job(feed_id=None)
    with mock.patch.object(disp, "plan_weekly_national", return_value=[job]), \
         mock.patch("newsroom.swarm_dispatcher.reserve_feed_ids", return_value=[999]) as reserve, \
         mock.patch("newsroom.swarm_dispatcher.psycopg.connect") as conn, \
         mock.patch("newsroom.swarm_dispatcher.run_article_jobs", return_value=[{}]) as run:
        disp.dispatch_weekly_national({}, 2036, 4, live=False, save_to_db=True)
        disp.dispatch_weekly_national({}, 2036, 4, live=True, save_to_db=False)
        reserve.assert_not_called()
        run.assert_called()
        disp.dispatch_weekly_national({}, 2036, 4, live=True, save_to_db=True)
    reserve.assert_called_once()
    assert job.feed_id == 999


def test_dispatch_weekly_fantasy_reserves_only_when_live_and_save_to_db():
    disp = _dispatcher()
    job = _article_job(desk="fantasy", slot="Fantasy 1", feed_id=None)
    with mock.patch.object(disp, "plan_weekly_fantasy", return_value=[job]), \
         mock.patch("newsroom.swarm_dispatcher.reserve_feed_ids", return_value=[1000]) as reserve, \
         mock.patch("newsroom.swarm_dispatcher.psycopg.connect") as conn, \
         mock.patch("newsroom.swarm_dispatcher.run_article_jobs", return_value=[{}]) as run:
        disp.dispatch_weekly_fantasy(2036, 4, live=False, save_to_db=True)
        disp.dispatch_weekly_fantasy(2036, 4, live=True, save_to_db=False)
        reserve.assert_not_called()
        disp.dispatch_weekly_fantasy(2036, 4, live=True, save_to_db=True)
    reserve.assert_called_once()
    assert job.feed_id == 1000