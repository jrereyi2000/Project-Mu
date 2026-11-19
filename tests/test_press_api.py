"""server/press_api.py: the eight podium endpoints on a bare FastAPI app with patched lifecycle and fake data.

No live database: the DB cursor answers the two reads the GET makes, every press_room lifecycle function is
patched, and the shapes are checked against Mu_Network/src/types/press.ts (§2.11).
"""
import contextlib
import io
import threading
import unittest
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from newsroom import press_room
from server import press_api

SEASON, WEEK = 2036, 5
REAL_THREAD = threading.Thread      # captured before any test patches `threading.Thread` in the module under test
CAR, ATL = 1, 2

CONF = {"id": 7, "season": SEASON, "week": WEEK, "game_id": 100, "team": "CAR", "opponent": "ATL",
        "result": "W", "score": "24-17", "subject_name": "Marcus Whitfield", "controller": "USER",
        "status": "SCHEDULED", "end_reason": None, "tier": "BIG", "attendees": [], "turns": []}
LIVE_CONF = dict(CONF, status="LIVE")
REVIEW_CONF = dict(CONF, status="REVIEW")
CLOSED_CONF = dict(CONF, status="CLOSED")
ROW = {"id": 7, "team_id": CAR, "controller": "USER", "season": SEASON, "week": WEEK, "status": "SCHEDULED"}
HANDS = [{"agent_id": "beat_car", "display_name": "Joe Beat", "handle": "@beat_car", "role": "BEAT",
          "pool_tier": None, "picked_so_far": 0, "follow_up": False}]
QUESTION = {"id": 11, "seq": 2, "speaker": "REPORTER", "kind": "QUESTION",
            "reporter": {"agent_id": "beat_car", "display_name": "Joe Beat", "handle": "@beat_car",
                         "role": "BEAT", "pool_tier": None},
            "text": "Coach, what changed?", "reply_to": None, "source": "AGENT", "issues": [], "on_record": True}
ANSWER = {"id": 12, "seq": 3, "speaker": "SUBJECT", "kind": "ANSWER", "reporter": None,
          "text": "We played hard.", "reply_to": 11, "source": "USER", "issues": [], "on_record": True}


class FakeCursor:
    def __init__(self):
        self._row = None
        self.executed = []

    def execute(self, sql, params=None):
        self.executed.append((sql, params))
        if "api_last_game" in sql:
            self._row = (100, CAR, ATL)
        elif "api_team_game_conference" in sql:
            self._row = (7,) if params[1] == CAR else (8, "SCHEDULED")
        else:
            self._row = None

    def fetchone(self):
        return self._row

    def fetchall(self):
        return []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeConn:
    def __init__(self):
        self.cursors = []
        self.commits = 0

    def cursor(self):
        cur = FakeCursor()
        self.cursors.append(cur)
        return cur

    def commit(self):
        self.commits += 1

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def team_row(cur, abbr):
    clean = press_api.ABBR_ALIASES.get((abbr or "").upper(), (abbr or "").upper())
    if clean == "CAR":
        return {"id": CAR, "abbr": "CAR", "name": "Panthers"}
    if clean == "ATL":
        return {"id": ATL, "abbr": "ATL", "name": "Falcons"}
    raise press_api.HTTPException(404, f"Team '{abbr}' not found")


def conference_row(cur, cid):
    return ROW if cid == 7 else None


class ApiTest(unittest.TestCase):
    def setUp(self):
        self.conn = FakeConn()
        self.row = dict(ROW)
        self.conf = dict(CONF)
        self.patchers = [
            mock.patch.object(press_api, "_connect", lambda: self.conn),
            mock.patch.object(press_api, "team_row", team_row),
            mock.patch.object(press_api, "league_state", lambda cur: (SEASON, WEEK)),
            mock.patch.object(press_api.press_room, "get_conference_row", lambda cur, cid: self.row if cid == 7 else None),
            mock.patch.object(press_api.press_room, "build_conference", lambda cur, cid, include_hands=None: self.conf),
        ]
        for patcher in self.patchers:
            patcher.start()
        app = FastAPI()
        app.include_router(press_api.router)
        self.client = TestClient(app)

    def tearDown(self):
        for patcher in self.patchers:
            patcher.stop()

    def status(self, method, path, **kwargs):
        return getattr(self.client, method)(path, **kwargs)


class GetPressTest(ApiTest):
    def test_get_returns_conference_and_opponent(self):
        body = self.status("get", "/api/franchise/CAR/press").json()
        self.assertEqual(set(body), {"conference", "opponent_presser"})
        self.assertEqual(body["conference"]["id"], 7)
        self.assertEqual(body["opponent_presser"], {"conference_id": 8, "status": "SCHEDULED"})

    def test_unknown_team_is_404(self):
        response = self.status("get", "/api/franchise/XXX/press")
        self.assertEqual(response.status_code, 404)


class LifecycleTest(ApiTest):
    def test_start_returns_conference_and_hands(self):
        with mock.patch.object(press_api.press_room, "start_user",
                               lambda cur, cid, opening=None: {"conference": self.conf, "hands": HANDS}):
            response = self.status("post", "/api/franchise/CAR/press/7/start", json={"opening": "Thanks"})
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(set(body), {"conference", "hands"})
        self.assertEqual(body["hands"][0]["agent_id"], "beat_car")

    def test_start_is_403_for_ai_team(self):
        def forbidden(cur, cid, opening=None):
            raise press_room.PressForbidden("This press conference belongs to an AI coach.")

        self.row = dict(ROW, controller="AGENT")
        with mock.patch.object(press_api.press_room, "start_user", forbidden):
            response = self.status("post", "/api/franchise/CAR/press/7/start", json={})
        self.assertEqual(response.status_code, 403)

    def test_start_is_409_in_wrong_state(self):
        def conflict(cur, cid, opening=None):
            raise press_room.PressConflict("Press conference 7 is LIVE; expected SCHEDULED.")

        with mock.patch.object(press_api.press_room, "start_user", conflict):
            response = self.status("post", "/api/franchise/CAR/press/7/start", json={})
        self.assertEqual(response.status_code, 409)

    def test_pick_refuses_unraised_hand(self):
        def bad(cur, cid, agent_id):
            raise press_room.PressBadRequest("That reporter does not have a hand up.")

        with mock.patch.object(press_api.press_room, "pick_user", bad):
            response = self.status("post", "/api/franchise/CAR/press/7/pick", json={"agent_id": "nobody"})
        self.assertEqual(response.status_code, 400)

    def test_pick_returns_question(self):
        with mock.patch.object(press_api.press_room, "pick_user", lambda cur, cid, agent_id: QUESTION):
            body = self.status("post", "/api/franchise/CAR/press/7/pick", json={"agent_id": "beat_car"}).json()
        self.assertEqual(set(body), {"question"})
        self.assertEqual(body["question"]["kind"], "QUESTION")
        self.assertIsNotNone(body["question"]["reporter"])

    def test_answer_returns_next_hands(self):
        payload = {"answer": ANSWER, "hands": HANDS, "ended": False, "end_reason": None}
        with mock.patch.object(press_api.press_room, "answer_user",
                               lambda cur, cid, tid, text, no_comment: payload):
            body = self.status("post", "/api/franchise/CAR/press/7/answer",
                               json={"turn_id": 11, "answer": "We played hard."}).json()
        self.assertEqual(set(body), {"answer", "hands", "ended", "end_reason"})
        self.assertEqual(body["hands"][0]["agent_id"], "beat_car")

    def test_answer_requires_exactly_one_of_answer_or_no_comment(self):
        response = self.status("post", "/api/franchise/CAR/press/7/answer", json={"turn_id": 11})
        self.assertEqual(response.status_code, 400)
        response = self.status("post", "/api/franchise/CAR/press/7/answer",
                               json={"turn_id": 11, "answer": "x", "no_comment": True})
        self.assertEqual(response.status_code, 400)

    def test_end_returns_review_conference(self):
        self.conf = dict(REVIEW_CONF)
        with mock.patch.object(press_api.press_room, "end_user", lambda cur, cid: self.conf):
            body = self.status("post", "/api/franchise/CAR/press/7/end", json={}).json()
        self.assertEqual(body["status"], "REVIEW")

    def test_edit_turn(self):
        with mock.patch.object(press_api.press_room, "edit_user",
                               lambda cur, cid, tid, text=None, on_record=None: ANSWER):
            body = self.status("put", "/api/franchise/CAR/press/7/turns/12",
                               json={"answer": "We played hard.", "on_record": True}).json()
        self.assertEqual(body["id"], 12)
        self.assertEqual(body["speaker"], "SUBJECT")

    def test_approve_reports_effects_and_wakeup(self):
        self.conf = dict(CLOSED_CONF)
        with mock.patch.object(press_api.press_room, "approve", lambda cur, cid: self.conf), \
                mock.patch.object(press_api, "_start_close_and_wakeup",
                                  lambda cid, team, s, w: (True, False, "beat wakeup: boom")):
            response = self.status("post", "/api/franchise/CAR/press/7/approve", json={})
        self.assertEqual(response.status_code, 200)
        body = response.json()
        # P8-09: the two flags are what each background part actually reached, and a failure travels with a reason
        self.assertEqual(set(body), {"conference", "effects_started", "wakeup_started", "effects_note"})
        self.assertEqual((body["effects_started"], body["wakeup_started"]), (True, False))
        self.assertEqual(body["effects_note"], "beat wakeup: boom")

    def test_history_returns_closed_conferences(self):
        with mock.patch.object(press_api.press_room, "history_ids", lambda cur, s, w: [7]):
            body = self.status("get", "/api/franchise/CAR/press/history?season=2036&week=5").json()
        self.assertEqual(set(body), {"conferences"})
        self.assertEqual(body["conferences"][0]["id"], 7)

    def test_approve_commits_the_closed_transition_before_it_dispatches(self):
        """P8-09: the worker runs on its own connection under READ COMMITTED, so the REVIEW -> CLOSED transition
        must be committed *before* it starts. Pre-fix the dispatch happened inside the request's open transaction,
        the worker read REVIEW, `close_effects` answered `not_closed`, and the response still said
        `effects_started: true`."""
        self.conf = dict(CLOSED_CONF)
        seen = {}

        def dispatch(cid, team, season, week):
            seen["commits_at_dispatch"] = self.conn.commits
            seen["approved"] = True
            return True, True, None

        with mock.patch.object(press_api.press_room, "approve", lambda cur, cid: self.conf), \
                mock.patch.object(press_api, "_start_close_and_wakeup", dispatch):
            response = self.status("post", "/api/franchise/CAR/press/7/approve", json={})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(seen.get("approved"))
        self.assertGreaterEqual(seen["commits_at_dispatch"], 1,
                               "the CLOSED transition must be committed before the worker is started")
        self.assertIsNone(response.json()["effects_note"])

    def test_conference_must_belong_to_the_team(self):
        self.row = dict(ROW, team_id=ATL)
        response = self.status("post", "/api/franchise/CAR/press/7/start", json={})
        self.assertEqual(response.status_code, 404)


if __name__ == "__main__":
    unittest.main()


def test_approve_runs_the_beat_wakeup_on_a_dict_cursor(monkeypatch):
    """maybe_start_team_wakeup indexes st["current_season"], so a default tuple cursor raised TypeError inside a
    swallowed except and the beat wakeup never started after Approve or Decline."""
    from psycopg.rows import dict_row
    import server.api as api
    from server import press_api as pa
    from newsroom import press_room

    seen = {}

    class FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class FakeConn:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def cursor(self):
            return FakeCursor()

        def commit(self):
            seen["committed"] = True

    def fake_connect(dsn, **kw):
        seen["row_factory"] = kw.get("row_factory")
        return FakeConn()

    class SyncThread:                                  # run the background work inline
        def __init__(self, target, **kw):
            self.target = target

        def start(self):
            self.target()

    monkeypatch.setattr(pa.psycopg, "connect", fake_connect)
    monkeypatch.setattr(pa.threading, "Thread", SyncThread)
    monkeypatch.setattr(press_room, "close_effects", lambda *a, **k: {"status": "ok"})
    monkeypatch.setattr(api, "maybe_start_team_wakeup", lambda cur, tid, season: seen.setdefault("woke", tid))
    pa._start_close_and_wakeup(1, {"id": 12}, 2026, 5)
    assert seen["row_factory"] is dict_row and seen.get("woke") == 12 and seen.get("committed")


class _SyncThread:                                     # runs the background work inline, so the outcome is ready
    def __init__(self, target, **kw):
        self.target = target

    def start(self):
        self.target()


class _FakeConn:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def cursor(self):
        return self

    def commit(self):
        self.committed = True


class EffectsRunTest(unittest.TestCase):
    """P8-09: `_start_close_and_wakeup` reports what each part actually reached, never a constant `True, True`.

    Pre-fix the function returned `(True, True)` whatever happened, so `close_effects` raising and the wakeup
    raising (or refusing) all read as success in `POST .../approve` and in the panel's approve notice.
    """

    def setUp(self):
        self.close = mock.patch.object(press_api.press_room, "close_effects",
                                       lambda *a, **k: {"status": "ok"})
        self.close.start()
        self.conn = mock.patch.object(press_api.psycopg, "connect", lambda *a, **k: _FakeConn())
        self.conn.start()
        self.thread = mock.patch.object(press_api.threading, "Thread", _SyncThread)
        self.thread.start()
        import server.api as api
        self.api = api
        self.wake = mock.patch.object(api, "maybe_start_team_wakeup", lambda cur, tid, season: True)
        self.wake.start()
        self.addCleanup(mock.patch.stopall)

    def test_success_reports_both_parts(self):
        effects, wakeup, note = press_api._start_close_and_wakeup(7, {"id": CAR}, SEASON, WEEK)
        self.assertEqual((effects, wakeup, note), (True, True, None))

    def test_not_closed_is_false_with_a_note(self):
        """P8-09: the worker used to run before approve's CLOSED commit, so `close_effects` read REVIEW and
        returned `{"status": "not_closed"}`; the wrapper still answered `effects_started: true`. A status that is
        not `ok`/`already` means nothing was applied, and the note must name it."""
        self.close.stop()
        self.close = mock.patch.object(press_api.press_room, "close_effects",
                                       lambda *a, **k: {"status": "not_closed", "judged": 0,
                                                        "memories": 0, "events": 0})
        self.close.start()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            effects, wakeup, note = press_api._start_close_and_wakeup(7, {"id": CAR}, SEASON, WEEK)
        self.assertFalse(effects, "not_closed means the effects did not run")
        self.assertTrue(wakeup, "the wakeup is an independent part and still runs")
        self.assertIn("press effects", note)
        self.assertIn("not_closed", note)
        self.assertIn("[press] 7: press effects", out.getvalue())

    def test_already_applied_counts_as_applied(self):
        """An earlier run applied the effects and wrote `effects_applied`: `already` is success, and it is the
        reason a retry never duplicates them."""
        self.close.stop()
        self.close = mock.patch.object(press_api.press_room, "close_effects",
                                       lambda *a, **k: {"status": "already", "judged": 0,
                                                        "memories": 0, "events": 0})
        self.close.start()
        effects, wakeup, note = press_api._start_close_and_wakeup(7, {"id": CAR}, SEASON, WEEK)
        self.assertEqual((effects, wakeup, note), (True, True, None))

    def test_a_return_without_a_status_is_not_success(self):
        """A return that carries no status says nothing about the effects, so it is reported, not assumed."""
        self.close.stop()
        self.close = mock.patch.object(press_api.press_room, "close_effects", lambda *a, **k: None)
        self.close.start()
        effects, wakeup, note = press_api._start_close_and_wakeup(7, {"id": CAR}, SEASON, WEEK)
        self.assertFalse(effects)
        self.assertIn("press effects", note)
        self.assertIn("no status", note)

    def test_a_refused_wakeup_is_false_without_a_reason(self):
        """`maybe_start_team_wakeup` returning False is the designed answer (auto-wakeup off, coverage existing,
        the presser still holding it) — the flag is honest and there is nothing to report as a failure."""
        self.wake.stop()
        self.wake = mock.patch.object(self.api, "maybe_start_team_wakeup", lambda cur, tid, season: False)
        self.wake.start()
        effects, wakeup, note = press_api._start_close_and_wakeup(7, {"id": CAR}, SEASON, WEEK)
        self.assertEqual((effects, wakeup, note), (True, False, None))

    def test_failing_close_effects_is_false_with_a_reason_and_a_log_line(self):
        self.close.stop()
        self.close = mock.patch.object(press_api.press_room, "close_effects",
                                       mock.Mock(side_effect=RuntimeError("judgments blew up")))
        self.close.start()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            effects, wakeup, note = press_api._start_close_and_wakeup(7, {"id": CAR}, SEASON, WEEK)
        self.assertFalse(effects, "a failed close_effects must not report effects_started")
        self.assertTrue(wakeup, "the wakeup is an independent part and still runs")
        self.assertIn("press effects", note)
        self.assertIn("judgments blew up", note)
        self.assertIn("[press] 7: press effects", out.getvalue(), "the failure must be in the log too")

    def test_failing_wakeup_is_false_with_a_reason_and_a_log_line(self):
        self.wake.stop()
        self.wake = mock.patch.object(self.api, "maybe_start_team_wakeup",
                                      mock.Mock(side_effect=RuntimeError("no dict cursor")))
        self.wake.start()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            effects, wakeup, note = press_api._start_close_and_wakeup(7, {"id": CAR}, SEASON, WEEK)
        self.assertTrue(effects)
        self.assertFalse(wakeup, "a raising wakeup must not report wakeup_started")
        self.assertIn("beat wakeup", note)
        self.assertIn("no dict cursor", note)
        self.assertIn("[press] 7: beat wakeup", out.getvalue())

    def test_both_failing_names_each_part(self):
        self.close.stop()
        self.close = mock.patch.object(press_api.press_room, "close_effects",
                                       mock.Mock(side_effect=RuntimeError("effects")))
        self.close.start()
        self.wake.stop()
        self.wake = mock.patch.object(self.api, "maybe_start_team_wakeup",
                                      mock.Mock(side_effect=RuntimeError("wakeup")))
        self.wake.start()
        effects, wakeup, note = press_api._start_close_and_wakeup(7, {"id": CAR}, SEASON, WEEK)
        self.assertEqual((effects, wakeup), (False, False))
        self.assertIn("press effects", note)
        self.assertIn("beat wakeup", note)

    def test_a_hung_part_is_reported_as_unfinished_not_as_started(self):
        """The request must not claim a part it stopped waiting for; the wait is bounded so it can't hang."""
        created = []

        class RecordingThread:                     # a real thread, recorded so the test can let it finish
            def __init__(self, target=None, **kw):
                self.thread = REAL_THREAD(target=target, **kw)
                created.append(self.thread)

            def start(self):
                self.thread.start()

        self.thread.stop()
        self.thread = mock.patch.object(press_api.threading, "Thread", RecordingThread)
        self.thread.start()
        gate = threading.Event()
        self.close.stop()
        self.close = mock.patch.object(press_api.press_room, "close_effects",
                                       lambda *a, **k: gate.wait(5.0) and {"status": "ok"})
        self.close.start()
        with mock.patch.object(press_api, "PRESS_EFFECTS_WAIT_S", 0.01):
            effects, wakeup, note = press_api._start_close_and_wakeup(7, {"id": CAR}, SEASON, WEEK)
        self.assertEqual((effects, wakeup), (False, False))
        self.assertIn("still running", note)
        gate.set()                                 # let the worker finish while the fakes are still in place
        for thread in created:
            thread.join(5.0)
