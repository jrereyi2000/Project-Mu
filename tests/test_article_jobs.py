"""`newsroom/article_jobs.py`: reserved ids and the parallel article job pool (plan U1).

Offline: a fake cursor for `reserve_feed_ids` and a fake dispatcher for `run_article_jobs`.
Run: pytest -m "not integration" tests/test_article_jobs.py
"""
import time
from concurrent.futures import ThreadPoolExecutor

from newsroom.article_jobs import ArticleJob, reserve_feed_ids, run_article_jobs


class _Cur:
    def __init__(self, rows=None):
        self.rows = list(rows or [])
        self.executed = []
        self.fetched = False

    def execute(self, sql, params=None):
        self.executed.append((sql, params))

    def fetchall(self):
        return self.rows


def _job(article_type="MACRO_SLATE_RECAP", slot="Slot 1", feed_id=None, desk="national"):
    return ArticleJob(
        desk=desk,
        slot=slot,
        label=f"{article_type} by Writer",
        prompt={"display_name": "Writer", "handle": "W", "content_type": "ARTICLE",
                "article_type": article_type, "article_type_name": article_type,
                "slot": slot, "system_instruction": "sys", "task_instruction": "task",
                "archetype": "WRITER"},
        team_id=1,
        article_type=article_type,
        feed_id=feed_id,
    )


# --- reserve_feed_ids ---


def test_reserve_feed_ids_issues_one_nextval_query_for_n():
    cur = _Cur(rows=[(11,), (12,), (13,)])
    ids = reserve_feed_ids(cur, 3)
    assert len(cur.executed) == 1
    sql, params = cur.executed[0]
    assert "nextval" in sql
    assert "generate_series(1, %s)" in sql
    assert params == (3,)
    assert ids == [11, 12, 13]


def test_reserve_feed_ids_returns_ascending_ids_regardless_of_row_order():
    cur = _Cur(rows=[(13,), (11,), (12,)])  # the server may return rows out of order
    assert reserve_feed_ids(cur, 3) == [11, 12, 13]


def test_reserve_feed_ids_zero_returns_empty_without_a_query():
    cur = _Cur()
    assert reserve_feed_ids(cur, 0) == []
    assert cur.executed == []


# --- run_article_jobs ---


class _FakeDispatcher:
    """Records the feed_id each job is handed; the job can finish out of order."""

    def __init__(self):
        self.calls = []       # (label, feed_id, article_type, slot)
        self.out_of_order = False

    def _execute_agent(self, prompt, season, week, team_id, live=False, model=None,
                       save_to_db=False, slot=None, article_type=None, feed_id=None):
        if self.out_of_order and len(self.calls) % 2 == 0:
            time.sleep(0.02)  # make the even-indexed job finish last
        self.calls.append((prompt.get("article_type_name"), feed_id, article_type, slot))
        return {"article_type": article_type, "slot": slot, "error": None,
                "text": f"{slot} text", "article_id": 1, "headline": None, "excerpt": None,
                "fact_gate_status": None, "fact_gate": None}


def test_each_job_gets_its_own_feed_id_even_in_reverse_finish_order():
    jobs = [_job("A", "Slot 1", feed_id=101), _job("B", "Slot 2", feed_id=102),
            _job("C", "Slot 3", feed_id=103)]
    disp = _FakeDispatcher()
    disp.out_of_order = True
    run_article_jobs(disp, jobs, season=2036, week=4, live=False, model="m", save_to_db=False, max_workers=3)

    # every job is called exactly once, each with its own feed_id
    assert len(disp.calls) == 3
    by_slot = {c[3]: c[1] for c in disp.calls}
    assert by_slot == {"Slot 1": 101, "Slot 2": 102, "Slot 3": 103}


def test_results_are_returned_in_job_order():
    jobs = [_job("A", "Slot 1"), _job("B", "Slot 2"), _job("C", "Slot 3")]
    disp = _FakeDispatcher()
    disp.out_of_order = True
    results = run_article_jobs(disp, jobs, season=2036, week=4, live=False, model="m",
                               save_to_db=False, max_workers=3)
    assert [r["slot"] for r in results] == ["Slot 1", "Slot 2", "Slot 3"]
    assert [r["text"] for r in results] == ["Slot 1 text", "Slot 2 text", "Slot 3 text"]


def test_a_raising_job_is_logged_and_the_others_carry_on():
    class _Boom(_FakeDispatcher):
        def _execute_agent(self, *a, **k):
            if k.get("article_type") == "BOOM":
                raise RuntimeError("rate limited out")
            return {"article_type": k.get("article_type"), "slot": k.get("slot"),
                    "error": None, "text": "ok", "article_id": 1, "headline": None,
                    "excerpt": None, "fact_gate_status": None, "fact_gate": None}

    jobs = [_job("BOOM", "Slot 1", feed_id=201), _job("B", "Slot 2", feed_id=202)]
    logged = []
    results = run_article_jobs(_Boom(), jobs, season=2036, week=4, live=False, model="m",
                               save_to_db=False, max_workers=2, log=logged.append)
    # results are in job order; the raising job's error is captured, the other finished
    assert len(results) == 2
    assert "rate limited out" in results[0]["error"]
    assert results[1]["text"] == "ok"
    assert any("BOOM" in line for line in logged)


def test_requeues_a_job_once_when_should_requeue_is_true_and_never_twice():
    calls = []

    class _RateLimited(_FakeDispatcher):
        def _execute_agent(self, prompt, season, week, team_id, live=False, model=None,
                           save_to_db=False, slot=None, article_type=None, feed_id=None):
            calls.append((slot, feed_id))
            if slot == "Slot 1" and len([c for c in calls if c[0] == slot]) == 1:
                return {"article_type": article_type, "slot": slot, "error": "429 rate limit",
                        "text": "", "article_id": None, "headline": None, "excerpt": None,
                        "fact_gate_status": None, "fact_gate": None}
            return {"article_type": article_type, "slot": slot, "error": None,
                    "text": "ok", "article_id": 5, "headline": None, "excerpt": None,
                    "fact_gate_status": None, "fact_gate": None}

    jobs = [_job("A", "Slot 1", feed_id=301), _job("B", "Slot 2", feed_id=302)]
    disp = _RateLimited()
    should_requeue = lambda r: r is not None and (r.get("error") or "").startswith("429")
    results = run_article_jobs(disp, jobs, season=2036, week=4, live=False, model="m",
                               save_to_db=False, max_workers=2,
                               should_requeue=should_requeue, requeue_workers=2)
    # both jobs are run once, then the 429 one exactly once more (never twice);
    # the initial pool's two calls may finish in either order, so compare sorted
    assert sorted(c[0] for c in calls) == ["Slot 1", "Slot 1", "Slot 2"]
    assert [c[0] for c in calls].count("Slot 1") == 2   # initial + one requeue, never twice
    assert [c[0] for c in calls].count("Slot 2") == 1
    assert results[0]["error"] is None
    assert results[0]["text"] == "ok"
    # the requeued job kept its feed_id
    assert {c[1] for c in calls} == {301, 302}
    assert all(c[1] == 301 for c in calls if c[0] == "Slot 1")


def test_never_requeues_when_should_requeue_is_none():
    calls = []

    class _FailOnce(_FakeDispatcher):
        def _execute_agent(self, prompt, season, week, team_id, live=False, model=None,
                           save_to_db=False, slot=None, article_type=None, feed_id=None):
            calls.append(slot)
            return {"article_type": article_type, "slot": slot, "error": "429 rate limit",
                    "text": "", "article_id": None, "headline": None, "excerpt": None,
                    "fact_gate_status": None, "fact_gate": None}

    jobs = [_job("A", "Slot 1", feed_id=401)]
    results = run_article_jobs(_FailOnce(), jobs, season=2036, week=4, live=False, model="m",
                               save_to_db=False, max_workers=2)
    assert calls == ["Slot 1"]   # run once, never requeued
    assert results[0]["error"] == "429 rate limit"

# --- the log tells a saved article from a failed one (AUDIT newsroom LOW) ---


def test_a_failed_job_logs_not_saved_and_the_summary_counts_the_slate():
    """`✅` printed for every job, so with 19 interleaved jobs its count said nothing about the slate."""
    class _Mixed(_FakeDispatcher):
        def _execute_agent(self, prompt, season, week, team_id, live=False, model=None,
                           save_to_db=False, slot=None, article_type=None, feed_id=None):
            ok = article_type != "FAILED"
            return {"article_type": article_type, "slot": slot,
                    "error": None if ok else "Go model error: 429 rate limit",
                    "text": "ok" if ok else "", "article_id": 9 if ok else None, "headline": None,
                    "excerpt": None, "fact_gate_status": None, "fact_gate": None}

    logged = []
    results = run_article_jobs(_Mixed(), [_job("A", "Slot 1"), _job("FAILED", "Slot 2")],
                               season=2036, week=4, live=True, model="m",
                               save_to_db=True, max_workers=1, log=logged.append)
    assert [r["article_id"] for r in results] == [9, None]
    assert sum(1 for line in logged if line.startswith("✅")) == 1
    assert sum(1 for line in logged if line.startswith("⏭️")) == 1
    assert any("not saved: Go model error: 429 rate limit" in line for line in logged)
    assert "articles: 1 saved, 1 failed, 0 requeued" in logged[-1]


def test_a_raising_job_is_not_logged_saved_either():
    class _Boom(_FakeDispatcher):
        def _execute_agent(self, *a, **k):
            if k.get("article_type") == "BOOM":
                raise RuntimeError("rate limited out")
            return super()._execute_agent(*a, **k)

    logged = []
    run_article_jobs(_Boom(), [_job("BOOM", "Slot 1"), _job("B", "Slot 2")],
                     season=2036, week=4, live=True, model="m",
                     save_to_db=True, max_workers=1, log=logged.append)
    assert any(line.startswith("❌") for line in logged)
    assert sum(1 for line in logged if line.startswith("✅")) == 1, "only Slot 2 saved"
    assert "articles: 1 saved, 1 failed, 0 requeued" in logged[-1]
