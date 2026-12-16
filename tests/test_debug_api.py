"""server/debug_api.py jobs: start, one at a time, status from the exit code, stop, token. A dummy command
stands in for the weekly run (a real one would take over the console); no database."""
import os, sys, tempfile, time, unittest
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

import server.debug_api as dbg


def wait_for(client, job_id, status, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        job = client.get(f"/api/debug/jobs/{job_id}/log").json()["job"]
        if job["status"] == status:
            return job
        time.sleep(0.1)
    raise AssertionError(f"job {job_id} never reached {status}")


def wait_for_log(client, job_id, text, timeout=10):
    """Wait until the job's own log shows `text`. A bounded wait on what the job reports it is doing, so a
    loaded machine can't win a race the test meant to lose only on purpose."""
    end = time.time() + timeout
    while time.time() < end:
        if text in client.get(f"/api/debug/jobs/{job_id}/log").json()["log"]:
            return
        time.sleep(0.05)
    raise AssertionError(f"job {job_id} never logged {text!r}")


class JobsTest(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(dbg.router)
        self.client = TestClient(app)
        self.tmp = tempfile.mkdtemp()
        self.script = "print('hello from the job')"
        patches = [mock.patch.object(dbg, "JOBS_DIR", self.tmp),
                   mock.patch.object(dbg, "env", lambda k, d=None: "tok" if k == "DEBUG_TOKEN" else d),
                   mock.patch.object(dbg, "job_command", lambda kind, resume=None, week=None: [sys.executable, "-c", self.script])]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.h = {"X-Debug-Token": "tok"}

    def start(self, kind="backfill_week"):
        r = self.client.post("/api/debug/jobs", json={"kind": kind}, headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def test_token_required(self):
        self.assertEqual(self.client.post("/api/debug/jobs", json={"kind": "scan_week"}).status_code, 401)
        self.assertEqual(self.client.post("/api/debug/jobs", json={"kind": "scan_week"},
                                          headers={"X-Debug-Token": "nope"}).status_code, 401)

    def test_job_runs_and_logs(self):
        job_id = self.start()
        job = wait_for(self.client, job_id, "done")
        self.assertEqual(job["exit_code"], 0)
        self.assertIn("hello from the job", self.client.get(f"/api/debug/jobs/{job_id}/log").json()["log"])
        listed = self.client.get("/api/debug/jobs").json()
        self.assertEqual(listed[0]["kind_label"], "Backfill previous week (no articles)")

    def test_roster_scan_job(self):
        job_id = self.start(kind="roster_scan")
        job = wait_for(self.client, job_id, "done")
        self.assertEqual(job["exit_code"], 0)
        listed = self.client.get("/api/debug/jobs").json()
        self.assertEqual(listed[0]["kind_label"], "Roster scan")

    def test_season_scan_job(self):
        job_id = self.start(kind="season_scan")
        job = wait_for(self.client, job_id, "done")
        self.assertEqual(job["exit_code"], 0)
        listed = self.client.get("/api/debug/jobs").json()
        self.assertEqual(listed[0]["kind_label"], "Season scan (schedule, rosters, contracts, draft board)")

    def test_contract_scan_job(self):
        job_id = self.start(kind="contract_scan")
        job = wait_for(self.client, job_id, "done")
        self.assertEqual(job["exit_code"], 0)
        listed = self.client.get("/api/debug/jobs").json()
        self.assertEqual(listed[0]["kind_label"], "Contract scan (Team Salary, all 32 teams)")
        self.assertEqual(dbg.JOB_KINDS["contract_scan"][1], ["--mode", "contracts", "--no-articles"])

    def test_draft_scan_job(self):
        job_id = self.start(kind="draft_scan")
        job = wait_for(self.client, job_id, "done")
        self.assertEqual(job["exit_code"], 0)
        listed = self.client.get("/api/debug/jobs").json()
        self.assertEqual(listed[0]["kind_label"], "Draft prospect scan")

    def test_failure_and_one_at_a_time(self):
        self.script = "import time, sys; time.sleep(1.5); sys.exit(3)"
        job_id = self.start()
        busy = self.client.post("/api/debug/jobs", json={"kind": "scan_week"}, headers=self.h)
        self.assertEqual(busy.status_code, 409)
        job = wait_for(self.client, job_id, "failed")
        self.assertEqual(job["exit_code"], 3)

    def test_stop(self):
        # The marker is printed from *inside* the try, so seeing it proves the child is past its interpreter
        # start-up with the KeyboardInterrupt handler reachable. A fixed sleep here was the race: a SIGINT that
        # arrives while `sh` is still forking the child (or python is still starting) is swallowed by the shell's
        # own `trap : INT` or lands before the try, and the job then runs its 30 s sleep to exit 0 — "done", not
        # "stopped" (probed: delays under ~10 ms give 0/1/"no exit file", 50 ms gives 130).
        self.script = ("import time\ntry:\n    print('sleeping', flush=True)\n    time.sleep(30)\n"
                       "except KeyboardInterrupt:\n    print('interrupted'); raise SystemExit(130)")
        job_id = self.start()
        wait_for(self.client, job_id, "running")
        wait_for_log(self.client, job_id, "sleeping")     # the dummy is inside its sleep, handler installed
        self.assertEqual(self.client.post(f"/api/debug/jobs/{job_id}/stop", headers=self.h).status_code, 200)
        job = wait_for(self.client, job_id, "stopped")
        self.assertEqual(job["exit_code"], 130)

    def test_resume_must_be_a_captures_folder(self):
        r = self.client.post("/api/debug/jobs", json={"kind": "scan_week", "resume": "../etc"}, headers=self.h)
        self.assertEqual(r.status_code, 400)

    def test_publish_articles_job(self):
        job_id = self.start(kind="publish_articles")
        job = wait_for(self.client, job_id, "done")
        self.assertEqual(job["exit_code"], 0)
        listed = self.client.get("/api/debug/jobs").json()
        self.assertEqual(listed[0]["kind_label"], "Publish articles (newsroom run)")

    def test_publish_articles_with_week(self):
        r = self.client.post("/api/debug/jobs", json={"kind": "publish_articles", "week": 18}, headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        job_id = r.json()["id"]
        job = wait_for(self.client, job_id, "done")
        self.assertEqual(job["exit_code"], 0)
        self.assertEqual(job.get("week"), 18)

    def test_job_invalid_week(self):
        r = self.client.post("/api/debug/jobs", json={"kind": "publish_articles", "week": 99}, headers=self.h)
        self.assertEqual(r.status_code, 400)

    def test_news_summary_endpoint(self):
        fake_conn = mock.MagicMock()
        fake_conn.__enter__.return_value = fake_conn
        fake_conn.execute.side_effect = [
            mock.MagicMock(fetchone=lambda: {"current_season": 2035, "current_week": 21}),
            mock.MagicMock(fetchall=lambda: [
                {"season": 2035, "week": 21, "articles": 9, "tweets": 10, "flagged": 2}
            ]),
            mock.MagicMock(fetchone=lambda: {
                "total_articles": 9, "total_tweets": 10, "total_flagged": 2
            }),
        ]
        with mock.patch.object(dbg, "connect", return_value=fake_conn):
            r = self.client.get("/api/debug/news")
            self.assertEqual(r.status_code, 200)
            data = r.json()
            self.assertEqual(data["current_season"], 2035)
            self.assertEqual(data["current_week"], 21)
            self.assertEqual(data["total_articles"], 9)
            self.assertEqual(data["total_tweets"], 10)
            # The fact gate's verdict (§7.3) is reported per week and in total (R5b F1).
            self.assertEqual(data["total_flagged"], 2)
            self.assertEqual(data["summary"][0]["flagged"], 2)
            self.assertEqual(len(data["summary"]), 1)

    def test_news_summary_endpoint_reports_zero_flags_without_a_count(self):
        """A partial totals row (no total_flagged key) reports 0 instead of raising (R5b F1)."""
        fake_conn = mock.MagicMock()
        fake_conn.__enter__.return_value = fake_conn
        fake_conn.execute.side_effect = [
            mock.MagicMock(fetchone=lambda: {"current_season": 2035, "current_week": 21}),
            mock.MagicMock(fetchall=lambda: [
                {"season": 2035, "week": 21, "articles": 9, "tweets": 10, "flagged": 0}
            ]),
            mock.MagicMock(fetchone=lambda: {"total_articles": 9, "total_tweets": 10}),
        ]
        with mock.patch.object(dbg, "connect", return_value=fake_conn):
            r = self.client.get("/api/debug/news")
            self.assertEqual(r.status_code, 200, r.text)
            data = r.json()
            self.assertEqual(data["total_flagged"], 0)
            self.assertEqual(data["summary"][0]["flagged"], 0)

    def test_clear_news_validation(self):
        r = self.client.post("/api/debug/news/clear", json={"content_type": "ARTICLE"})
        self.assertEqual(r.status_code, 401)
        r = self.client.post("/api/debug/news/clear", json={"content_type": "ARTICLE"}, headers={"X-Debug-Token": "bad"})
        self.assertEqual(r.status_code, 401)
        r = self.client.post("/api/debug/news/clear", json={"content_type": "INVALID"}, headers=self.h)
        self.assertEqual(r.status_code, 400)
        r = self.client.post("/api/debug/news/clear", json={"content_type": "ARTICLE", "week": 25}, headers=self.h)
        self.assertEqual(r.status_code, 400)
        r = self.client.post("/api/debug/news/clear", json={"content_type": "ARTICLE", "season": 1999}, headers=self.h)
        self.assertEqual(r.status_code, 400)

    def test_clear_news_execution(self):
        fake_conn = mock.MagicMock()
        fake_conn.__enter__.return_value = fake_conn
        fake_cursor = mock.MagicMock()
        fake_conn.transaction.return_value.__enter__.return_value = fake_cursor
        fake_conn.execute.side_effect = [
            mock.MagicMock(fetchall=lambda: [{"id": 1}, {"id": 2}]),  # DELETE news_feed
            mock.MagicMock(fetchone=lambda: {"ex": True}),             # to_regclass agent_season_summaries
            mock.MagicMock(),                                          # DELETE agent_season_summaries
            mock.MagicMock(fetchone=lambda: {"remaining_articles": 5, "remaining_tweets": 20}),
        ]
        with mock.patch.object(dbg, "connect", return_value=fake_conn), \
             mock.patch.object(dbg, "backup_news_tables", return_value="news_feed_backup_mock.sql"):
            r = self.client.post("/api/debug/news/clear",
                                 json={"season": 2035, "week": 21, "content_type": "ARTICLE", "backup": True},
                                 headers=self.h)
            self.assertEqual(r.status_code, 200, r.text)
            data = r.json()
            self.assertEqual(data["deleted"], 2)
            self.assertEqual(data["remaining_articles"], 5)
            self.assertEqual(data["remaining_tweets"], 20)
            self.assertEqual(data["backup_file"], "news_feed_backup_mock.sql")
            self.assertEqual(data["scope"]["week"], 21)


if __name__ == "__main__":
    unittest.main()


class TransactionsDebugTest(unittest.TestCase):
    """League Transactions (team management step 2): the job kind and GET /api/debug/transactions, the latter
    against a temporary database only when TX_TEST_DATABASE_URL is set (never the live one)."""
    def test_job_kind(self):
        self.assertEqual(dbg.JOB_KINDS["transactions_scan"],
                         ("League transactions scan", ["--mode", "transactions", "--no-articles"]))
        cmd = dbg.job_command("transactions_scan")
        self.assertEqual(cmd[-4:], ["pipeline.weekly_engines", "--mode", "transactions", "--no-articles"])

    @unittest.skipUnless(os.environ.get("TX_TEST_DATABASE_URL"), "needs a scratch database")
    def test_endpoint_on_scratch_db(self):
        app = FastAPI()
        app.include_router(dbg.router)
        with mock.patch.object(dbg, "CONN_INFO", os.environ["TX_TEST_DATABASE_URL"]):
            body = TestClient(app).get("/api/debug/transactions?season=2036").json()
        self.assertTrue(body["installed"])
        self.assertIn("unparsed", body)


class FrontOfficeTest(unittest.TestCase):
    """Front Office endpoints (team management step 3) with connect() mocked: no database."""

    class Conn:
        def __init__(self):
            self.committed = self.rolled_back = 0

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def cursor(self, row_factory=None):
            return object()

        def commit(self):
            self.committed += 1

        def rollback(self):
            self.rolled_back += 1

    def setUp(self):
        app = FastAPI()
        app.include_router(dbg.router)
        self.client = TestClient(app)
        self.conn = self.Conn()
        self.calls = []
        from engines import front_office as fo
        self.fo = fo
        patches = [mock.patch.object(dbg, "connect", lambda: self.conn),
                   mock.patch.object(dbg, "env", lambda k, d=None: "tok" if k == "DEBUG_TOKEN" else d),
                   mock.patch.object(fo, "installed", lambda cur: True),
                   mock.patch.object(fo, "front_office_state", lambda cur, season=None: {"installed": True, "season": season}),
                   mock.patch.object(fo, "approve", lambda cur, pid: self.calls.append(("approve", pid)) or {"id": pid}),
                   mock.patch.object(fo, "reject", lambda cur, pid, r=None: self.calls.append(("reject", pid, r)) or {}),
                   mock.patch.object(fo, "confirm", lambda cur, pid: self.calls.append(("confirm", pid)) or {"warnings": []}),
                   mock.patch.object(fo, "could_not_make", lambda cur, pid, r=None: self.calls.append(("cnm", pid, r)) or {}),
                   mock.patch.object(fo, "record", lambda cur, a, b, assets, pid=None, note=None:
                                     self.calls.append(("record", a, b, len(assets), pid)) or {}),
                   mock.patch.object(fo, "apply_sighting", lambda cur, sid, assets=None:
                                     self.calls.append(("apply", sid, assets)) or {})]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.h = {"X-Debug-Token": "tok"}

    def test_state_is_open(self):
        self.assertEqual(self.client.get("/api/debug/front-office?season=2036").json(), {"installed": True, "season": 2036})

    def test_writes_need_the_token(self):
        for path in ("/api/debug/front-office/proposals/3/approve", "/api/debug/front-office/proposals/3/confirm",
                     "/api/debug/front-office/sightings/1/apply"):
            self.assertEqual(self.client.post(path).status_code, 401)
        self.assertEqual(self.client.post("/api/debug/front-office/record",
                                          json={"team_a": "CAR", "team_b": "NO", "assets": []}).status_code, 401)
        self.assertEqual(self.calls, [])

    def test_actions(self):
        for action in ("approve", "confirm"):
            self.assertEqual(self.client.post(f"/api/debug/front-office/proposals/3/{action}", headers=self.h).status_code, 200)
        self.client.post("/api/debug/front-office/proposals/3/reject", json={"reason": "no"}, headers=self.h)
        self.client.post("/api/debug/front-office/proposals/3/could-not-make", json={"reason": "refused"}, headers=self.h)
        self.client.post("/api/debug/front-office/record", headers=self.h,
                         json={"team_a": "CAR", "team_b": "NO", "assets": [{"type": "PLAYER", "player_id": 1,
                                                                            "from": "CAR", "to": "NO"}]})
        self.client.post("/api/debug/front-office/sightings/5/apply", headers=self.h)
        self.assertEqual(self.calls, [("approve", 3), ("confirm", 3), ("reject", 3, "no"), ("cnm", 3, "refused"),
                                      ("record", "CAR", "NO", 1, None), ("apply", 5, None)])
        self.assertEqual(self.client.post("/api/debug/front-office/proposals/3/explode", headers=self.h).status_code, 404)
        self.assertGreaterEqual(self.conn.committed, 6)

    def test_refused_action_rolls_back(self):
        def refuse(cur, pid):
            raise self.fo.FrontOfficeError(409, "proposal 3 is EXECUTED")
        with mock.patch.object(self.fo, "confirm", refuse):
            r = self.client.post("/api/debug/front-office/proposals/3/confirm", headers=self.h)
        self.assertEqual(r.status_code, 409)
        self.assertEqual(self.conn.rolled_back, 1)

    def test_gm_proposals_job_command(self):
        self.assertEqual(dbg.JOB_KINDS["gm_proposals"][0], "GM trade proposals (this week)")
        self.assertEqual(dbg.job_command("gm_proposals")[-2:], ["-m", "engines.gm_trade_engine"])
        self.assertEqual(dbg.job_command("gm_proposals", week=5)[-2:], ["--week", "5"])
        self.assertEqual(dbg.job_command("gm_offseason_stage")[-6:],
                         ["-m", "pipeline.weekly_engines", "--mode", "transactions", "--no-articles", "--gm-next-stage"])


class DraftRoomApiTest(unittest.TestCase):
    """Draft Room endpoints (team management step 4) with connect() mocked: no database."""

    def setUp(self):
        app = FastAPI()
        app.include_router(dbg.router)
        self.client = TestClient(app)
        self.conn = FrontOfficeTest.Conn()
        self.calls = []
        from engines import draft_room as dr
        self.dr = dr
        patches = [mock.patch.object(dbg, "connect", lambda: self.conn),
                   mock.patch.object(dbg, "env", lambda k, d=None: "tok" if k == "DEBUG_TOKEN" else d),
                   mock.patch("engines.gm_llm.make_llm", lambda *a, **k: None),
                   mock.patch.object(dr, "installed", lambda cur: True),
                   mock.patch.object(dr, "state", lambda cur, ds=None, team=None: {"installed": True, "team": team}),
                   mock.patch.object(dr, "lock_order", lambda cur, ds, fixes=None: self.calls.append(("lock", fixes)) or {}),
                   mock.patch.object(dr, "record", lambda cur, ds, n, key, llm=None: self.calls.append(("pick", n, key)) or {}),
                   mock.patch.object(dr, "undo_last", lambda cur, ds, n=None: self.calls.append(("undo", n)) or {})]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.h = {"X-Debug-Token": "tok"}

    def test_state_is_open(self):
        self.assertEqual(self.client.get("/api/debug/draft-room?team=car").json(), {"installed": True, "team": "car"})

    def test_writes_need_the_token(self):
        for path, body in (("/api/debug/draft-room/lock-order", {}), ("/api/debug/draft-room/picks/1",
                                                                       {"prospect_key": "k"}),
                           ("/api/debug/draft-room/picks/1/undo", None)):
            self.assertEqual(self.client.post(path, json=body).status_code, 401)
        self.assertEqual(self.calls, [])

    def test_actions(self):
        self.client.post("/api/debug/draft-room/lock-order", json={"fixes": {"5": "DEN"}}, headers=self.h)
        self.client.post("/api/debug/draft-room/picks/3", json={"prospect_key": "2037:X:WR"}, headers=self.h)
        self.client.post("/api/debug/draft-room/picks/3/undo", headers=self.h)
        self.assertEqual(self.calls, [("lock", {"5": "DEN"}), ("pick", 3, "2037:X:WR"), ("undo", 3)])
        self.assertEqual(self.conn.committed, 3)

    def test_refusal_rolls_back(self):
        def refuse(cur, ds, n, key, llm=None):
            raise self.dr.DraftRoomError(409, "pick 2 is on the clock, not 7")
        with mock.patch.object(self.dr, "record", refuse):
            r = self.client.post("/api/debug/draft-room/picks/7", json={"prospect_key": "k"}, headers=self.h)
        self.assertEqual((r.status_code, r.json()["detail"]), (409, "pick 2 is on the clock, not 7"))
        self.assertEqual(self.conn.rolled_back, 1)


class TradeFinderTest(unittest.TestCase):
    """#debug trade finder endpoints (read-only) with connect() and front_office mocked: no database."""

    def setUp(self):
        app = FastAPI()
        app.include_router(dbg.router)
        self.client = TestClient(app)
        from engines import front_office as fo
        conn = FrontOfficeTest.Conn()
        patches = [mock.patch.object(dbg, "connect", lambda: conn),
                   mock.patch.object(fo, "installed", lambda cur: True),
                   mock.patch.object(fo, "search_players", lambda cur, q, season=None: [{"player_id": 1, "name": q}]),
                   mock.patch.object(fo, "trade_finder", lambda cur, pid, per_team=3, team=None:
                                     {"player": {"player_id": pid}, "team": team, "per_team": per_team})]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_player_search_and_finder_need_no_token(self):
        self.assertEqual(self.client.get("/api/debug/front-office/players?q=ha").json(), [{"player_id": 1, "name": "ha"}])
        self.assertEqual(self.client.get("/api/debug/front-office/players?q=h").json(), [])
        r = self.client.get("/api/debug/front-office/trade-finder?player_id=7&team=CAR&per_team=50").json()
        self.assertEqual(r, {"player": {"player_id": 7}, "team": "CAR", "per_team": 10})
