"""server/franchise_api.py: every /api/franchise endpoint on fake data (no database). The DB readers are patched with
fixtures and the writes (franchise_pending_moves, contract_offers) go to a recording fake cursor, so the tests check
the exact JSON shapes (§2.7a and the module docstring), the preview math, the 409s and what gets queued or stored."""
import datetime
import json
import unittest
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from engines import depth_chart_engine as dce
from server import franchise_api as fa

SEASON, WEEK = 2036, 5
CAR, ATL = 1, 2
NOW = datetime.datetime(2036, 10, 1, 12, 0)


class FakeCursor:
    """Records every execute; answers the INSERT ... RETURNING the module writes."""

    def __init__(self):
        self.executed = []
        self._row = None
        self._rows = []
        self.next_move = 100
        self.next_offer = 500
        self.answers = {}                      # SQL substring -> the row fetchone answers
        self.answer_rows = {}                  # SQL substring -> the rows fetchall answers

    def execute(self, sql, params=None):
        self.executed.append((sql, params))
        hit = next((row for key, row in self.answers.items() if key in sql), None)
        if hit is not None:
            self._row = hit(params) if callable(hit) else hit
        elif "INSERT INTO franchise_pending_moves" in sql:
            self.next_move += 1
            self._row = (self.next_move, params[1], "PENDING", NOW, json.loads(params[2]))
        elif "INSERT INTO contract_offers" in sql:
            self.next_offer += 1
            self._row = (self.next_offer,)
        else:
            self._row = None
        rows = next((r for key, r in self.answer_rows.items() if key in sql), None)
        self._rows = [] if rows is None else (rows(params) if callable(rows) else list(rows))

    def fetchone(self):
        return self._row

    def fetchall(self):
        return list(self._rows)

    def writes(self, table):
        return [(s, p) for s, p in self.executed if table in s and ("INSERT" in s or "UPDATE" in s)]

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeConn:
    def __init__(self, cur):
        self.cur = cur
        self.commits = 0

    def cursor(self):
        return self.cur

    def commit(self):
        self.commits += 1

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def contract_row(pid, length, remaining, total, bonus, years, ctype="STANDARD", drafted_round=None, team=CAR):
    return {"id": pid * 10, "player_id": pid, "team_id": team, "season": SEASON, "length": length,
            "years_remaining": remaining, "total_value": total, "bonus": bonus, "status": "ACTIVE",
            "contract_type": ctype, "guaranteed": 0, "signed_season": None, "signed_week": None,
            "last_restructure_season": None, "drafted_round": drafted_round, "years": years}


def player(pid, name, pos, ovr, age, yoe, contract=None, injury=None, archetype=None):
    return {"player_id": pid, "name": name, "position": pos, "age": age, "overall": ovr, "yoe": yoe,
            "archetype": archetype, "dev_trait": "Normal", "contract_row": contract, "injury": injury}


# QB: 4-year deal, $20M bonus ($5M a year), hits $30M/$30M/$25M in 2036-38; in 2036 he's in contract year 1.
QB = player(1, "Bryce Young", "QB", 84, 27, 4,
            contract_row(1, 4, 3, 100_000_000, 20_000_000, {2036: 30_000_000, 2037: 30_000_000, 2038: 25_000_000}))
# WR: $40M bonus ($10M a year) over 4 years, 2 left at $12M: cutting him costs more than his hit.
WR = player(2, "Old Receiver", "WR", 78, 31, 9,
            contract_row(2, 4, 2, 48_000_000, 40_000_000, {2036: 12_000_000, 2037: 12_000_000}))
RB = player(3, "Hurt Back", "HB", 72, 25, 3, contract_row(3, 2, 2, 4_000_000, 0, {2036: 2_000_000, 2037: 2_000_000}),
            injury={"injury": "Broken Leg", "weeks_out": 6, "on_ir": False})
LB = player(4, "Reserve Backer", "MLB", 70, 26, 4, contract_row(4, 1, 1, 1_500_000, 0, {2036: 1_500_000}),
            injury={"injury": "Torn ACL", "weeks_out": 10, "on_ir": True})
PS = player(5, "Squad Guard", "LG", 60, 23, 1)
VET = player(6, "Backup Passer", "QB", 70, 32, 10, contract_row(6, 2, 1, 6_000_000, 2_000_000, {2036: 3_000_000}))
ROOKIE = player(7, "Young Corner", "CB", 74, 22, 0,
                contract_row(7, 4, 4, 8_000_000, 2_000_000, {2036: 1_500_000, 2037: 2_000_000, 2038: 2_200_000,
                                                             2039: 2_300_000}, ctype="ROOKIE", drafted_round=1))
CAR_PLAYERS = [QB, WR, RB, LB, PS, VET, ROOKIE]
CAR_COMMITTED = 30_000_000 + 12_000_000 + 2_000_000 + 1_500_000 + 3_000_000 + 1_500_000
CAP = {SEASON: {"cap": 255_000_000, "cap_penalty": 1_000_000, "next_rookie_reserve": 10_000_000}}
ROOM = 255_000_000 - CAR_COMMITTED - 1_000_000

TEAMS = {"CAR": {"id": CAR, "abbr": "CAR", "name": "Panthers"}, "ATL": {"id": ATL, "abbr": "ATL", "name": "Falcons"},
         "AZ": {"id": 3, "abbr": "AZ", "name": "Cardinals"}}
QUEUED_KEYS = {"move_id", "kind", "status", "created_at", "player_id"}
ROSTER_PLAYER_KEYS = {"player_id", "name", "position", "age", "overall", "injury", "weeks_out", "contract", "cap_hit",
                      "ps_eligible", "ir_eligible", "pending_move"}
CONTRACT_KEYS = {"length", "years_left", "through", "total_value", "guaranteed", "contract_type"}
PREVIEW_KEYS = {"kind", "player_id", "name", "cap_hit", "cap_savings", "dead_money", "dead_money_next_year",
                "cap_room_before", "cap_room_after", "active_count_after", "practice_squad_count_after", "legal",
                "reasons"}
NEGOTIATION_KEYS = {"offer_id", "status", "utility", "bar", "parts", "counter", "note"}


def team_row(cur, abbr):
    clean = fa.ABBR_ALIASES.get(abbr.upper(), abbr.upper())
    if clean not in TEAMS:
        raise fa.HTTPException(404, f"Team '{abbr}' not found")
    return dict(TEAMS[clean])


class ApiTest(unittest.TestCase):
    players = CAR_PLAYERS

    def setUp(self):
        self.cur = FakeCursor()
        self.conn = FakeConn(self.cur)
        self.moves = []
        self.chart = (None, {})
        patches = {
            "_connect": lambda: self.conn,
            "user_teams": lambda: ["CAR"],
            "team_row": team_row,
            "league_state": lambda cur: (SEASON, WEEK),
            "roster_players": lambda cur, tid, s, w: [dict(p) for p in (self.players if tid == CAR else [])],
            "pending_moves": lambda cur, tid: list(self.moves),
            "cap_rows": lambda cur, tid, seasons: CAP if tid == CAR else {SEASON: {"cap": 255_000_000}},
            "stored_depth_chart": lambda cur, tid, s, w: self.chart,
            "team_scheme": lambda cur, tid, s: {},
            "player_ratings": lambda cur, ids, s: {},
            "market_fit": lambda cur, s: None,
            "team_context": lambda cur, tid, s: {"wins": 3, "losses": 1, "popularity_index": 60.0,
                                                 "direction": "CONTEND"},
        }
        self._patchers = [mock.patch.object(fa, k, v) for k, v in patches.items()]
        for p in self._patchers:
            p.start()
        app = FastAPI()
        app.include_router(fa.router)
        self.client = TestClient(app)

    def tearDown(self):
        for p in self._patchers:
            p.stop()

    def pending(self, kind, payload, move_id=7):
        self.moves.append({"move_id": move_id, "kind": kind, "status": "PENDING", "created_at": NOW,
                           "payload": payload})


class DepthChartTest(ApiTest):
    def check_shape(self, body, source):
        self.assertEqual(set(body), {"team", "season", "week", "source", "pending", "slots"})
        self.assertEqual((body["team"], body["season"], body["week"], body["source"]), ("CAR", SEASON, WEEK, source))
        self.assertEqual(set(body["slots"]), set(dce.POSITION_SLOTS))
        self.assertEqual(len(body["slots"]), 35)
        for entries in body["slots"].values():
            self.assertLessEqual(len(entries), 6)
            for e in entries:
                self.assertEqual(set(e), {"player_id", "name", "position", "overall", "injured"})
                self.assertIsInstance(e["injured"], bool)

    def test_stored_madden_chart(self):
        self.chart = ("MADDEN", {"QB": [1, 6], "HB": [3]})
        body = self.client.get("/api/franchise/CAR/depth-chart").json()
        self.check_shape(body, "MADDEN")
        self.assertIsNone(body["pending"])
        self.assertEqual([e["player_id"] for e in body["slots"]["QB"]], [1, 6])
        self.assertEqual(body["slots"]["QB"][0], {"player_id": 1, "name": "Bryce Young", "position": "QB",
                                                  "overall": 84, "injured": False})
        self.assertTrue(body["slots"]["HB"][0]["injured"])
        self.assertEqual(body["slots"]["WR"], [])

    def test_pending_jr_chart_wins(self):
        self.chart = ("MADDEN", {"QB": [1]})
        self.pending("DEPTH_CHART", {"slots": {"QB": [6, 1]}})
        body = self.client.get("/api/franchise/CAR/depth-chart").json()
        self.check_shape(body, "JR")
        self.assertEqual(set(body["pending"]), QUEUED_KEYS)
        self.assertIsNone(body["pending"]["player_id"])
        self.assertEqual([e["player_id"] for e in body["slots"]["QB"]], [6, 1])

    def test_no_chart_falls_back_to_staff(self):
        body = self.client.get("/api/franchise/CAR/depth-chart").json()
        self.check_shape(body, "MU_COACH")

    def test_put_queues_depth_chart_move(self):
        slots = {s: [] for s in dce.POSITION_SLOTS}
        slots["QB"] = [1, 6]
        r = self.client.put("/api/franchise/CAR/depth-chart", json={"slots": slots})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(set(body), QUEUED_KEYS)
        self.assertEqual((body["kind"], body["status"], body["player_id"]), ("DEPTH_CHART", "PENDING", None))
        self.assertEqual(body["created_at"], NOW.isoformat())
        inserts = [p for s, p in self.cur.writes("franchise_pending_moves") if "INSERT" in s]
        self.assertEqual(len(inserts), 1)
        self.assertEqual(inserts[0][1], "DEPTH_CHART")
        self.assertEqual(json.loads(inserts[0][2])["slots"]["QB"], [1, 6])
        self.assertTrue(any("CANCELLED" in s for s, _ in self.cur.writes("franchise_pending_moves")))
        self.assertEqual(self.conn.commits, 1)

    def test_put_refuses_bad_charts(self):
        slots = {s: [] for s in dce.POSITION_SLOTS}
        slots["QB"] = [999]
        self.assertEqual(self.client.put("/api/franchise/CAR/depth-chart", json={"slots": slots}).status_code, 400)
        slots["QB"] = [1, 1]
        self.assertEqual(self.client.put("/api/franchise/CAR/depth-chart", json={"slots": slots}).status_code, 400)
        del slots["QB"]
        r = self.client.put("/api/franchise/CAR/depth-chart", json={"slots": slots})
        self.assertEqual(r.status_code, 400)
        self.assertIn("detail", r.json())
        self.assertEqual(self.cur.writes("franchise_pending_moves"), [])

    def test_put_for_another_users_team_is_403(self):
        slots = {s: [] for s in dce.POSITION_SLOTS}
        self.assertEqual(self.client.put("/api/franchise/ATL/depth-chart", json={"slots": slots}).status_code, 403)

    def test_staff_returns_mu_coach_without_storing(self):
        r = self.client.post("/api/franchise/CAR/depth-chart/staff", json={})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.check_shape(body, "MU_COACH")
        self.assertIsNone(body["pending"])
        self.assertEqual(body["slots"]["QB"][0]["player_id"], 1)
        ids = {e["player_id"] for es in body["slots"].values() for e in es}
        self.assertNotIn(3, ids)                       # injured
        self.assertNotIn(5, ids)                       # practice squad
        self.assertFalse(any("INSERT" in s or "UPDATE" in s or "DELETE" in s for s, _ in self.cur.executed))
        self.assertEqual(self.conn.commits, 0)

    def test_unknown_team_404(self):
        r = self.client.get("/api/franchise/XXX/depth-chart")
        self.assertEqual(r.status_code, 404)
        self.assertIn("detail", r.json())

    def test_alias_abbreviation(self):
        self.assertEqual(self.client.get("/api/franchise/ARI/roster").json()["team"], "AZ")


class RosterCapTest(ApiTest):
    def test_roster_shape(self):
        self.pending("RELEASE", {"player_id": 2})
        body = self.client.get("/api/franchise/CAR/roster").json()
        self.assertEqual(set(body), {"team", "season", "week", "limits", "active", "practice_squad",
                                     "injured_reserve"})
        self.assertEqual(body["limits"], {"active": 65, "practice_squad": 12})
        self.assertEqual([p["player_id"] for p in body["active"]], [1, 2, 7, 3, 6])
        self.assertEqual([p["player_id"] for p in body["practice_squad"]], [5])
        self.assertEqual([p["player_id"] for p in body["injured_reserve"]], [4])
        for group in ("active", "practice_squad", "injured_reserve"):
            for p in body[group]:
                self.assertEqual(set(p), ROSTER_PLAYER_KEYS)
        qb = body["active"][0]
        self.assertEqual(set(qb["contract"]), CONTRACT_KEYS)
        self.assertEqual(qb["contract"], {"length": 4, "years_left": 3, "through": 2038, "total_value": 100_000_000,
                                          "guaranteed": 0, "contract_type": "STANDARD"})
        self.assertEqual(qb["cap_hit"], 30_000_000)
        self.assertIsNone(qb["injury"])
        self.assertIsNone(qb["weeks_out"])
        self.assertTrue(qb["ps_eligible"])             # 4 accrued, but a veteran slot is open
        squad = body["practice_squad"][0]
        self.assertIsNone(squad["contract"])
        self.assertIsNone(squad["cap_hit"])
        self.assertFalse(squad["ps_eligible"])
        rb = next(p for p in body["active"] if p["player_id"] == 3)
        self.assertEqual((rb["injury"], rb["weeks_out"], rb["ir_eligible"]), ("Broken Leg", 6, True))
        rookie = next(p for p in body["active"] if p["player_id"] == 7)
        self.assertTrue(rookie["ps_eligible"])
        self.assertEqual(body["active"][1]["pending_move"], "RELEASE")
        self.assertIsNone(body["active"][0]["pending_move"])

    def test_cap_shape_and_room(self):
        body = self.client.get("/api/franchise/CAR/cap?years=5").json()
        self.assertEqual(set(body), {"team", "season", "years"})
        self.assertEqual((body["team"], body["season"]), ("CAR", SEASON))
        self.assertEqual([y["season"] for y in body["years"]], list(range(2036, 2041)))
        for y in body["years"]:
            self.assertEqual(set(y), {"season", "cap", "committed", "dead_money", "rookie_reserve", "room",
                                      "estimated"})
            self.assertEqual(y["room"], y["cap"] - y["committed"] - y["dead_money"] - y["rookie_reserve"])
            for k in ("cap", "committed", "dead_money", "rookie_reserve", "room"):
                self.assertIsInstance(y[k], int)
        now, nxt = body["years"][0], body["years"][1]
        self.assertEqual((now["cap"], now["committed"], now["dead_money"], now["rookie_reserve"]),
                         (255_000_000, CAR_COMMITTED, 1_000_000, 0))
        self.assertFalse(now["estimated"])
        self.assertEqual(now["room"], ROOM)
        self.assertEqual(nxt["rookie_reserve"], 10_000_000)
        self.assertTrue(nxt["estimated"])
        self.assertEqual(nxt["committed"], 30_000_000 + 12_000_000 + 2_000_000 + 2_000_000)

    def test_cap_years_bounds(self):
        self.assertEqual(self.client.get("/api/franchise/CAR/cap?years=0").status_code, 400)

    def test_cap_years_deterministic_projection_and_recorded_rows(self):
        # 1. Unrecorded future years project deterministically with cap_history.cap_in and estimated: True
        # Ensure contracts_engine.next_cap is never called.
        caps = {2036: {"cap": 300_000_000, "next_rookie_reserve": 8_000_000}}
        with mock.patch("engines.contracts_engine.next_cap", side_effect=AssertionError("next_cap should not be called")):
            years = fa.cap_years([], caps, season=2036, T=2036, years=4)
        self.assertEqual(len(years), 4)
        # 2036: recorded, estimated is False
        self.assertEqual((years[0]["season"], years[0]["cap"], years[0]["estimated"]), (2036, 300_000_000, False))
        # 2037: unrecorded, 300M * 1.045 = 313.5M rounded to 100k -> 313_500_000, estimated True
        self.assertEqual((years[1]["season"], years[1]["cap"], years[1]["estimated"]), (2037, 313_500_000, True))
        # 2038: 313.5M * 1.045 = 327.6075M -> 327_600_000, estimated True
        self.assertEqual((years[2]["season"], years[2]["cap"], years[2]["estimated"]), (2038, 327_600_000, True))

        # 2. Recorded future year in caps is used and marked estimated: False
        caps_with_future = {
            2036: {"cap": 300_000_000, "next_rookie_reserve": 8_000_000},
            2037: {"cap": 320_000_000},
        }
        years2 = fa.cap_years([], caps_with_future, season=2036, T=2036, years=2)
        self.assertEqual((years2[1]["season"], years2[1]["cap"], years2[1]["estimated"]), (2037, 320_000_000, False))

        # 3. Clamping at CBA["MAX_SAVE_CAP"]
        caps_high = {2036: {"cap": 970_000_000, "next_rookie_reserve": 8_000_000}}
        years_clamped = fa.cap_years([], caps_high, season=2036, T=2036, years=3)
        self.assertEqual(years_clamped[2]["cap"], fa.ce.CBA["MAX_SAVE_CAP"])


class MovesTest(ApiTest):
    def preview(self, kind, pid, **extra):
        r = self.client.post("/api/franchise/CAR/moves/preview",
                             json={"kind": kind, "payload": dict({"player_id": pid}, **extra)})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(set(body), PREVIEW_KEYS)
        return body

    def test_release_pre_june1(self):
        p = self.preview("RELEASE", 1)
        self.assertEqual((p["cap_hit"], p["dead_money"], p["dead_money_next_year"], p["cap_savings"]),
                         (30_000_000, 15_000_000, 0, 15_000_000))
        self.assertEqual(p["cap_room_before"], ROOM)
        self.assertEqual(p["cap_room_after"], ROOM + 15_000_000)
        self.assertEqual((p["active_count_after"], p["practice_squad_count_after"]), (4, 1))
        self.assertTrue(p["legal"])
        self.assertEqual(p["name"], "Bryce Young")

    def test_release_post_june1_splits_dead_money(self):
        p = self.preview("RELEASE", 1, post_june1=True)
        self.assertEqual((p["dead_money"], p["dead_money_next_year"], p["cap_savings"]),
                         (5_000_000, 10_000_000, 25_000_000))
        self.assertTrue(any("post-June 1" in r for r in p["reasons"]))

    def test_release_negative_savings(self):
        p = self.preview("RELEASE", 2)
        self.assertEqual((p["cap_hit"], p["dead_money"], p["cap_savings"]), (12_000_000, 20_000_000, -8_000_000))
        self.assertEqual(p["cap_room_after"], ROOM - 8_000_000)
        self.assertTrue(p["legal"])

    def test_ps_demote_and_promote(self):
        # Week 5 (pre-deadline): non-vested rookie (pid 7) goes through waivers before PS (ps_n stays 1);
        # vested veteran (pid 6) is exempt from waivers and demotes directly to PS (ps_n becomes 2).
        p = self.preview("PS_DEMOTE", 7)
        self.assertTrue(p["legal"], p["reasons"])
        self.assertEqual((p["active_count_after"], p["practice_squad_count_after"]), (4, 1))
        self.assertTrue(any(r.startswith("PS eligibility") for r in p["reasons"]))
        self.assertTrue(any("waivers" in r for r in p["reasons"]))
        pv = self.preview("PS_DEMOTE", 6)
        self.assertTrue(pv["legal"], pv["reasons"])
        self.assertEqual((pv["active_count_after"], pv["practice_squad_count_after"]), (4, 2))
        p = self.preview("PS_PROMOTE", 5)
        self.assertTrue(p["legal"], p["reasons"])
        self.assertIsNone(p["cap_hit"])
        expected = fa.te.prorated_minimum_salary(1, 255_000_000, week=WEEK)
        self.assertEqual(p["cap_savings"], -expected)
        self.assertEqual(p["active_count_after"], 6)

    def test_ir_rules(self):
        self.assertTrue(self.preview("IR_PLACE", 3)["legal"])
        p = self.preview("IR_PLACE", 1)
        self.assertFalse(p["legal"])
        self.assertTrue(p["reasons"])
        p = self.preview("IR_ACTIVATE", 4)
        self.assertFalse(p["legal"])                   # still 10 weeks out
        self.assertEqual(p["cap_savings"], 0)

    def test_queue_move(self):
        r = self.client.post("/api/franchise/CAR/moves", json={"kind": "RELEASE", "payload": {"player_id": 2,
                                                                                               "post_june1": True}})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(set(body), QUEUED_KEYS)
        self.assertEqual((body["kind"], body["status"], body["player_id"]), ("RELEASE", "PENDING", 2))
        sql, params = self.cur.writes("franchise_pending_moves")[0]
        self.assertIn("'PENDING'", sql)
        payload = json.loads(params[2])
        self.assertEqual((payload["player_id"], payload["post_june1"]), (2, True))
        self.assertEqual(payload["preview"]["dead_money_next_year"], 10_000_000)
        self.assertNotIn("_problems", payload["preview"])
        self.assertEqual(self.conn.commits, 1)

    def test_illegal_move_is_409(self):
        r = self.client.post("/api/franchise/CAR/moves", json={"kind": "IR_PLACE", "payload": {"player_id": 1}})
        self.assertEqual(r.status_code, 409)
        self.assertIn("IR", r.json()["detail"])
        self.assertEqual(self.cur.writes("franchise_pending_moves"), [])

    def test_already_pending_is_409(self):
        self.pending("RELEASE", {"player_id": 1})
        r = self.client.post("/api/franchise/CAR/moves", json={"kind": "RELEASE", "payload": {"player_id": 1}})
        self.assertEqual(r.status_code, 409)

    def test_unknown_kind_and_player(self):
        r = self.client.post("/api/franchise/CAR/moves/preview", json={"kind": "TRADE", "payload": {"player_id": 1}})
        self.assertEqual(r.status_code, 400)
        r = self.client.post("/api/franchise/CAR/moves/preview", json={"kind": "RELEASE", "payload": {"player_id": 99}})
        self.assertEqual(r.status_code, 404)

    def test_ps_sign_unwaived_preview_and_409(self):
        fa_row = {"player_id": 88, "name": "Cut Rookie", "position": "WR", "age": 22, "overall": 68, "yoe": 1,
                  "archetype": None, "dev_trait": "Normal", "is_free_agent": True, "released_week": 0}
        with mock.patch.object(fa, "free_agent", lambda cur, s, pid: dict(fa_row)), \
                mock.patch.object(fa, "player_pgid", lambda cur, pid: 2142), \
                mock.patch.object(fa, "unwaived_pgids", lambda cur, s, w: {2142}):
            r = self.client.post("/api/franchise/CAR/moves/preview",
                                 json={"kind": "SIGN", "payload": {"player_id": 88, "list": "PracticeSquad"}})
            self.assertEqual(r.status_code, 200)
            body = r.json()
            self.assertFalse(body["legal"])
            self.assertTrue(any("on waivers" in reason for reason in body["reasons"]))
            q = self.client.post("/api/franchise/CAR/moves",
                                 json={"kind": "SIGN", "payload": {"player_id": 88, "list": "PracticeSquad"}})
            self.assertEqual(q.status_code, 409)
            self.assertIn("on waivers", q.json()["detail"])


class PreviewMathTest(unittest.TestCase):
    def test_promote_over_cap_is_illegal(self):
        p = fa.with_contract(dict(PS), SEASON)
        roster = {"ACTIVE": [], "PS": [p], "IR": []}
        out = fa.preview_move("PS_PROMOTE", p, roster, 100_000, SEASON, SEASON, False, {})
        self.assertFalse(out["legal"])
        self.assertLess(out["cap_room_after"], 0)

    def test_full_practice_squad(self):
        squad = [fa.with_contract(player(100 + i, f"P{i}", "WR", 50, 22, 0), SEASON) for i in range(12)]
        rookie = fa.with_contract(dict(ROOKIE), SEASON)
        vet = fa.with_contract(dict(VET), SEASON)
        roster = {"ACTIVE": [rookie, vet], "PS": squad, "IR": []}
        # In-season non-vested demotion goes through waivers -> legal even when PS is full
        out = fa.preview_move("PS_DEMOTE", rookie, roster, 1_000_000, SEASON, SEASON, False, {}, week=17)
        self.assertTrue(out["legal"], out["reasons"])
        self.assertEqual(out["practice_squad_count_after"], 12)
        self.assertTrue(any("In-season demotion goes through waivers" in r for r in out["reasons"]))
        # Cutdown non-vested demotion goes through waivers -> legal even when PS is full, with Cutdown note
        out_cut = fa.preview_move("PS_DEMOTE", rookie, roster, 1_000_000, SEASON, SEASON + 1, False, {}, week=31)
        self.assertTrue(out_cut["legal"], out_cut["reasons"])
        self.assertEqual(out_cut["practice_squad_count_after"], 12)
        self.assertTrue(any("Cutdown demotion goes through waivers" in r for r in out_cut["reasons"]))
        # Vested pre-deadline goes direct to PS -> refused when PS is full
        out_vet_pre = fa.preview_move("PS_DEMOTE", vet, roster, 1_000_000, SEASON, SEASON, False, {}, week=5)
        self.assertFalse(out_vet_pre["legal"])
        self.assertTrue(any("full" in r for r in out_vet_pre["reasons"]))
        # Vested veteran post-deadline goes to waivers -> FA even when PS is full
        out_vet = fa.preview_move("PS_DEMOTE", vet, roster, 1_000_000, SEASON, SEASON, False, {}, week=17)
        self.assertTrue(out_vet["legal"], out_vet["reasons"])
        self.assertEqual(out_vet["practice_squad_count_after"], 12)
        # Offseason (RESIGN week 25) non-vested goes direct to PS (no waivers): refused when PS full, legal when open
        out_off_full = fa.preview_move("PS_DEMOTE", rookie, roster, 1_000_000, SEASON, SEASON + 1, False, {}, week=25)
        self.assertFalse(out_off_full["legal"])
        self.assertFalse(any("waivers" in r for r in out_off_full["reasons"]))
        out_off_open = fa.preview_move("PS_DEMOTE", rookie, {"ACTIVE": [rookie], "PS": [], "IR": []},
                                       1_000_000, SEASON, SEASON + 1, False, {}, week=25)
        self.assertTrue(out_off_open["legal"], out_off_open["reasons"])
        self.assertEqual(out_off_open["practice_squad_count_after"], 1)
        self.assertFalse(any("waivers" in r for r in out_off_open["reasons"]))

    def test_ps_promote_prorates_in_season_and_postseason(self):
        ps_p = fa.with_contract(dict(PS), SEASON)
        roster = {"ACTIVE": [], "PS": [ps_p], "IR": []}
        cap = 300_000_000
        for wk in (5, 17, 19):
            out = fa.preview_move("PS_PROMOTE", ps_p, roster, 10_000_000, SEASON, SEASON, False, {}, cap=cap, week=wk)
            self.assertEqual(out["_contract"]["salary_by_year"],
                             [fa.te.prorated_minimum_salary(1, cap, week=wk)])
        off = fa.preview_move("PS_PROMOTE", ps_p, roster, 10_000_000, SEASON, SEASON + 1, False, {}, cap=cap, week=25)
        self.assertEqual(off["_contract"]["salary_by_year"], [fa.ce.minimum_salary(2, cap)])

    def test_veteran_slots(self):
        vets = [fa.with_contract(player(100 + i, f"V{i}", "WR", 50, 28, 5), SEASON) for i in range(4)]
        vet = fa.with_contract(dict(VET), SEASON)
        self.assertEqual(fa.ps_eligibility(vet, SEASON, SEASON, fa.ps_veterans(vets, SEASON, SEASON))[0], False)
        self.assertEqual(fa.ps_eligibility(vet, SEASON, SEASON, 3)[0], True)

    def test_stage_names(self):
        self.assertEqual((fa.stage_for(5), fa.stage_for(20), fa.stage_for(26), fa.stage_for(27)),
                         ("REGULAR_WEEK", "PLAYOFF_WEEK", "FREE_AGENCY", "FREE_AGENCY"))
        self.assertEqual(fa.league_year(2036, 25), 2037)

    def test_ps_sign_1c_waiver_lock(self):
        roster = {"ACTIVE": [], "PS": [], "IR": []}
        nonv = {"player_id": 88, "name": "Cut Rookie", "position": "WR", "yoe": 1, "is_free_agent": True}
        vet = {"player_id": 89, "name": "Cut Vet", "position": "WR", "yoe": 5, "is_free_agent": True}
        # Cutdown (T = SEASON + 1): unwaived non-vested refused with "on waivers until week 1"; vested allowed
        out_cut = fa.preview_move("SIGN", nonv, roster, 10_000_000, SEASON, SEASON + 1, False, {},
                                  week=31, move_list="PracticeSquad", unwaived=True)
        self.assertFalse(out_cut["legal"])
        self.assertTrue(any("on waivers until week 1" in r for r in out_cut["reasons"]))
        out_vet = fa.preview_move("SIGN", vet, roster, 10_000_000, SEASON, SEASON + 1, False, {},
                                  week=31, move_list="PracticeSquad", unwaived=True)
        self.assertTrue(out_vet["legal"], out_vet["reasons"])
        # Post-deadline vested veteran (released_week=9) refused in season
        vet_late = dict(vet, released_week=9)
        out_late = fa.preview_move("SIGN", vet_late, roster, 10_000_000, SEASON, SEASON, False, {},
                                   week=10, move_list="PracticeSquad", unwaived=True)
        self.assertFalse(out_late["legal"])
        self.assertTrue(any("on waivers until waivers clear" in r for r in out_late["reasons"]))
        # Cleared player (unwaived=False) is legal
        out_ok = fa.preview_move("SIGN", nonv, roster, 10_000_000, SEASON, SEASON, False, {},
                                 week=1, move_list="PracticeSquad", unwaived=False)
        self.assertTrue(out_ok["legal"], out_ok["reasons"])
        # NIT-S: Roster SIGN (or omitted list) is rejected in preview
        out_ros = fa.preview_move("SIGN", nonv, roster, 10_000_000, SEASON, SEASON, False, {},
                                  week=1, move_list="Roster", unwaived=False)
        self.assertFalse(out_ros["legal"])
        self.assertTrue(any("contract offers" in r for r in out_ros["reasons"]))

    def test_low_f_active_cycle_uses_written_new_year_run_when_league_state_lags(self):
        class CycleCur:
            def __init__(self, row):
                self.row = row
                self.sqls = []

            def execute(self, sql, params=None):
                self.sqls.append((sql, params))

            def fetchone(self):
                if "to_regclass" in self.sqls[-1][0]:
                    return ("league_office_runs",)
                return self.row

        cur = CycleCur((SEASON, 32, "PRESEASON"))
        self.assertEqual(fa._active_cycle(cur, SEASON, 17), (SEASON, "PRESEASON", 32, SEASON + 1))
        for st, wk in (("FREE_AGENCY", 26), ("COMBINE", 27), ("PRO_DAY", 28)):
            self.assertEqual(fa._active_cycle(CycleCur((SEASON, wk, st)), SEASON, 17), (SEASON, st, wk, SEASON))
        # Stale prior-season CUTDOWN when league_state is in-season SEASON does NOT override (LOW-D)
        cur_old = CycleCur((SEASON - 1, 31, "CUTDOWN"))
        self.assertEqual(fa._active_cycle(cur_old, SEASON, 17), (SEASON, "REGULAR_WEEK", 17, SEASON))


class MedicalOverviewTest(ApiTest):
    def test_medical_shape(self):
        body = self.client.get("/api/franchise/CAR/medical").json()
        self.assertEqual(set(body), {"team", "season", "week", "players"})
        keys = {"player_id", "name", "position", "overall", "injury", "weeks_out", "status", "on_ir", "ir_eligible",
                "pending_move"}
        for p in body["players"]:
            self.assertEqual(set(p), keys)
            self.assertIsInstance(p["weeks_out"], int)
        self.assertEqual([p["player_id"] for p in body["players"][:2]], [4, 3])
        lb, rb = body["players"][0], body["players"][1]
        self.assertEqual((lb["status"], lb["on_ir"], lb["weeks_out"]), ("OUT", True, 10))
        self.assertEqual((rb["status"], rb["ir_eligible"]), ("OUT", True))
        qb = next(p for p in body["players"] if p["player_id"] == 1)
        self.assertEqual((qb["status"], qb["injury"], qb["weeks_out"]), ("HEALTHY", None, 0))

    def test_overview(self):
        games = [(10, 4, CAR, ATL, 24, 17, "COMPLETED", "Sun 1:00 PM", "REGULAR_SEASON"),
                 (11, 5, 3, CAR, 0, 0, "SCHEDULED", "Sun 4:25 PM", "REGULAR_SEASON")]
        self.pending("RELEASE", {"player_id": 2})
        with mock.patch.object(fa, "season_games", lambda cur, s: games), \
                mock.patch.object(fa, "team_names", lambda cur: {t["id"]: t for t in TEAMS.values()}):
            body = self.client.get("/api/franchise/CAR/overview").json()
        self.assertEqual(set(body), {"team", "season", "week", "league_year", "user_controlled", "record", "cap",
                                     "roster_counts", "next_game", "pending_moves"})
        self.assertEqual(body["record"], {"wins": 1, "losses": 0, "ties": 0})
        self.assertEqual(body["cap"]["room"], ROOM)
        self.assertEqual(body["roster_counts"]["active"], 5)
        self.assertEqual(body["next_game"]["opponent"]["abbr"], "AZ")
        self.assertFalse(body["next_game"]["home"])
        self.assertEqual(set(body["pending_moves"][0]), QUEUED_KEYS | {"payload"})
        self.assertTrue(body["user_controlled"])


class MarketTest(ApiTest):
    FA = {"player_id": 50, "name": "Street Corner", "position": "CB", "age": 26, "overall": 76, "yoe": 4,
          "archetype": None, "dev_trait": "Normal"}

    def test_free_agents_shape(self):
        with mock.patch.object(fa, "free_agent_rows", lambda cur, s, *a: [dict(self.FA)]):
            body = self.client.get("/api/franchise/free-agents?team=CAR&position=CB").json()
        self.assertEqual(set(body), {"season", "week", "in_season", "players"})
        self.assertTrue(body["in_season"])
        p = body["players"][0]
        self.assertEqual(set(p), {"player_id", "name", "position", "age", "overall", "dev_trait", "scheme_fit",
                                  "market_worth", "asking"})
        self.assertEqual(set(p["asking"]), {"years", "total_value", "guaranteed"})
        self.assertEqual(p["asking"]["years"], 2)
        self.assertEqual(p["scheme_fit"], 0.5)
        self.assertIsNone(p["market_worth"])           # no market fit on fake data

    def test_free_agents_ls_uses_accrued_seasons_and_caps_years(self):
        from engines import contracts_engine as ce
        ls_old = {"player_id": 51, "name": "Old Snapper", "position": "LS", "age": 38, "overall": 82, "yoe": 12,
                  "archetype": None, "dev_trait": "Normal"}
        ls_mid = {"player_id": 52, "name": "Mid Snapper", "position": "LS", "age": 31, "overall": 78, "yoe": 6,
                  "archetype": None, "dev_trait": "Normal"}
        market = {"b": 0.09, "a_league": 15.0, "a": {}, "n": {}, "cap": 300_000_000}
        with mock.patch.object(fa, "free_agent_rows", lambda cur, s, *a: [ls_old, ls_mid]), \
             mock.patch.object(fa, "market_fit", lambda cur, s: market):
            body = self.client.get("/api/franchise/free-agents?team=CAR&position=LS").json()
        by_id = {p["player_id"]: p for p in body["players"]}
        assert by_id[51]["market_worth"] == ce.minimum_salary(12, 300_000_000)
        assert by_id[51]["market_worth"] > ce.minimum_salary(0, 300_000_000)
        assert by_id[51]["asking"]["years"] == 1
        assert by_id[52]["market_worth"] == ce.minimum_salary(6, 300_000_000)
        assert by_id[52]["asking"]["years"] == 2

    def test_offer_scored_and_stored(self):
        fa_row = dict(self.FA, is_free_agent=True)
        with mock.patch.object(fa, "free_agent", lambda cur, s, pid: fa_row):
            r = self.client.post("/api/franchise/CAR/offers", json={"player_id": 50, "years": 2,
                                                                    "total_value": 6_000_000, "bonus": 1_000_000,
                                                                    "guaranteed": 2_000_000})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(set(body), NEGOTIATION_KEYS)
        self.assertIn(body["status"], ("ACCEPT", "REJECT", "COUNTER"))
        self.assertEqual(set(body["parts"]), {"financial", "opportunity", "contention", "scheme", "persona"})
        self.assertIsInstance(body["utility"], float)
        self.assertIsInstance(body["bar"], float)
        (sql, params), = self.cur.writes("contract_offers")
        self.assertIn("true", sql)                      # from_user
        self.assertEqual(params[2], "FREE_AGENT")
        self.assertEqual(params[3:8], (50, CAR, 2, 6_000_000, 1_000_000))
        self.assertEqual(params[9], body["utility"])
        self.assertEqual(params[10], {"ACCEPT": "ACCEPTED", "REJECT": "REJECTED", "COUNTER": "COUNTERED"}[body["status"]])
        # P5: the offer carries the league week it was made in, which the REPORTER's move window reads.
        self.assertEqual(params[-1], WEEK)
        self.assertEqual(body["offer_id"], 501)
        self.assertEqual(self.cur.writes("franchise_pending_moves"), [])   # not a signing

    def test_offer_refusals(self):
        with mock.patch.object(fa, "free_agent", lambda cur, s, pid: dict(self.FA, is_free_agent=False)):
            r = self.client.post("/api/franchise/CAR/offers", json={"player_id": 50, "years": 2,
                                                                    "total_value": 6_000_000})
        self.assertEqual(r.status_code, 409)
        r = self.client.post("/api/franchise/CAR/offers", json={"player_id": 50, "years": 6, "total_value": 1})
        self.assertEqual(r.status_code, 400)
        with mock.patch.object(fa, "free_agent", lambda cur, s, pid: dict(self.FA, is_free_agent=True)):
            r = self.client.post("/api/franchise/CAR/offers", json={"player_id": 50, "years": 1,
                                                                    "total_value": 900_000_000})
        self.assertEqual(r.status_code, 409)          # doesn't fit the cap
        # LOW-G: at FREE_AGENCY (week 26), 70 active players is under the 80-man limit -> not 409
        big_roster = [player(1000 + i, f"Depth {i}", "WR", 65, 23, 1) for i in range(70)]
        with mock.patch.object(fa, "roster_players", lambda cur, tid, s, w: big_roster), \
                mock.patch.object(fa, "league_state", lambda cur: (SEASON, 26)), \
                mock.patch.object(fa, "free_agent", lambda cur, s, pid: dict(self.FA, is_free_agent=True)):
            r70 = self.client.post("/api/franchise/CAR/offers", json={"player_id": 50, "years": 2,
                                                                      "total_value": 6_000_000})
        self.assertEqual(r70.status_code, 200)
        # NIT-S: POST /moves SIGN with omitted list returns 409
        with mock.patch.object(fa, "free_agent", lambda cur, s, pid: dict(self.FA, is_free_agent=True)), \
                mock.patch.object(fa, "player_pgid", lambda cur, pid: 2142), \
                mock.patch.object(fa, "unwaived_pgids", lambda cur, s, w: set()):
            q = self.client.post("/api/franchise/CAR/moves", json={"kind": "SIGN", "payload": {"player_id": 50}})
            self.assertEqual(q.status_code, 409)
            self.assertIn("contract offers", q.json()["detail"])


class ContractsTest(ApiTest):
    def test_expiring(self):
        with mock.patch.object(fa, "salaries_by_position",
                               lambda cur, s, T: {"QB": [50_000_000, 45_000_000, 40_000_000, 30_000_000, 3_000_000],
                                                  "CB": [20_000_000, 15_000_000, 10_000_000, 5_000_000]}):
            body = self.client.get("/api/franchise/CAR/contracts/expiring").json()
        self.assertEqual(set(body), {"team", "season", "week", "players"})
        ids = [p["player_id"] for p in body["players"]]
        self.assertEqual(ids[:1], [6])                  # the expiring deal first
        vet = body["players"][0]
        self.assertEqual(set(vet), {"player_id", "name", "position", "overall", "age", "contract", "cap_hit",
                                    "eligible", "eligible_reason", "options"})
        self.assertTrue(vet["eligible"])
        self.assertEqual(set(vet["contract"]), CONTRACT_KEYS)
        self.assertEqual(vet["options"]["tag_value"], 33_600_000)           # top-5 QB average
        self.assertIn("transition_tag_value", vet["options"])
        self.assertNotIn(1, ids)                        # not eligible, not expiring

    def test_fifth_year_option(self):
        p = fa.with_contract(dict(ROOKIE), 2038)       # contract year index 2, not his final year
        opt = fa.contract_options(p, 2038, {"CB": [20_000_000, 15_000_000, 10_000_000, 5_000_000]})
        self.assertEqual(opt["fifth_year_option"]["tier"], 4)
        self.assertNotIn("tag_value", opt)

    def test_propose(self):
        r = self.client.post("/api/franchise/CAR/contracts/6/propose",
                             json={"years": 2, "total_value": 8_000_000, "bonus": 2_000_000, "guaranteed": 4_000_000})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(set(r.json()), NEGOTIATION_KEYS)
        (sql, params), = self.cur.writes("contract_offers")
        self.assertEqual((params[2], params[3]), ("RESIGN", 6))
        self.assertIn("true", sql)

    def test_propose_ineligible_409(self):
        r = self.client.post("/api/franchise/CAR/contracts/1/propose", json={"years": 3, "total_value": 90_000_000})
        self.assertEqual(r.status_code, 409)
        self.assertIn("veteran", r.json()["detail"])

    def test_restructure_preview(self):
        r = self.client.post("/api/franchise/CAR/contracts/1/restructure-preview", json={"amount": 10_000_000})
        body = r.json()
        self.assertEqual(set(body), {"player_id", "amount", "max_amount", "cap_hit_before", "cap_hit_after",
                                     "cap_savings_now", "added_dead_money_future", "by_year", "legal", "reasons"})
        self.assertEqual(body["max_amount"], 22_500_000)
        self.assertEqual(body["cap_hit_before"], 30_000_000)
        self.assertEqual(body["cap_savings_now"], 10_000_000 - 3_333_334)
        self.assertEqual(body["added_dead_money_future"], 6_666_666)
        self.assertEqual([y["season"] for y in body["by_year"]], [2036, 2037, 2038])
        self.assertEqual(set(body["by_year"][0]), {"season", "cap_hit_before", "cap_hit_after"})
        self.assertTrue(body["legal"])
        body = self.client.post("/api/franchise/CAR/contracts/1/restructure-preview", json={"amount": 30_000_000}).json()
        self.assertFalse(body["legal"])
        self.assertEqual(body["cap_savings_now"], 0)
        self.assertTrue(body["reasons"])

    def test_picks(self):
        with mock.patch.object(fa, "pick_rows", lambda cur, tid, s, n: [(2037, 1, "CAR", None), (2037, 2, "ATL", 40)]):
            body = self.client.get("/api/franchise/CAR/picks?seasons=3").json()
        self.assertEqual(body, {"team": "CAR", "picks": [
            {"season": 2037, "round": 1, "original_team": "CAR", "overall_pick": None},
            {"season": 2037, "round": 2, "original_team": "ATL", "overall_pick": 40}]})


class TradeTest(ApiTest):
    KEYS = {"surplus_us", "surplus_them", "verdict", "counter", "cap_legal_us", "cap_legal_them", "cap_room_after_us",
            "cap_room_after_them", "reasons", "dialogue"}

    def evaluate(self, response, body=None):
        seen = {}

        def negotiate(cur, b, valuer, user, other, assets):
            seen["assets"] = assets
            eng = [{"type": "PLAYER", "player_id": 1, "from": CAR, "to": ATL},
                   {"type": "PICK", "pick": (2037, 2, ATL), "from": ATL, "to": CAR}]
            return {"engine_assets": eng, "response": response, "dialogue": "GM: hello"}

        with mock.patch.object(fa, "trade_books", lambda cur: ({}, None)), \
                mock.patch.object(fa, "negotiate_trade", negotiate), \
                mock.patch.object(fa, "contract_rows", lambda cur, s, ids: {1: QB["contract_row"]}):
            r = self.client.post("/api/franchise/CAR/trades/evaluate", json=body or {
                "other_team": "ATL", "send": {"players": [1], "picks": []},
                "receive": {"players": [], "picks": [{"season": 2037, "round": 2, "original_team": "ATL"}]}})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json(), seen

    def test_walk_away_is_reject_with_cap(self):
        body, seen = self.evaluate({"action": "WALK_AWAY", "judge": {"su": 5_000_000, "sg": -9_000_000,
                                                                     "mood": "INSULTED"}, "reasons": []})
        self.assertEqual(set(body), self.KEYS)
        self.assertEqual(body["verdict"], "REJECT")
        self.assertEqual((body["surplus_us"], body["surplus_them"]), (5_000_000, -9_000_000))
        self.assertIsNone(body["counter"])
        self.assertTrue(body["cap_legal_us"] and body["cap_legal_them"])
        # CAR sends a $30M hit and keeps $15M of bonus proration as dead money; ATL takes the $30M hit.
        self.assertEqual(body["cap_room_after_us"], ROOM + 30_000_000 - 15_000_000)
        self.assertEqual(body["cap_room_after_them"], 255_000_000 - 30_000_000)
        self.assertEqual(body["dialogue"], "GM: hello")
        self.assertEqual(seen["assets"][0], {"type": "PLAYER", "player_id": 1, "from": "CAR", "to": "ATL"})
        self.assertEqual(seen["assets"][1]["from"], "ATL")

    def test_counter_from_our_side(self):
        counter = {"assets": [{"type": "PLAYER", "player_id": 1, "from": CAR, "to": ATL},
                              {"type": "PICK", "pick": (2037, 3, CAR), "from": CAR, "to": ATL}]}
        body, _ = self.evaluate({"action": "COUNTER", "judge": {"su": 1, "sg": 2, "mood": "CLOSE"},
                                 "counter": counter, "reasons": []})
        self.assertEqual(body["verdict"], "COUNTER")
        self.assertEqual(body["counter"], {"send": {"players": [1], "picks": [{"season": 2037, "round": 3,
                                                                               "original_team": "CAR"}]},
                                           "receive": {"players": [], "picks": []}})

    def test_empty_trade_400(self):
        r = self.client.post("/api/franchise/CAR/trades/evaluate", json={"other_team": "ATL"})
        self.assertEqual(r.status_code, 400)


PUBLIC_TALK = {
    "id": 41, "kind": "CPU", "season": SEASON, "weeks": [4, 5], "status": "AGREED", "proposal_id": 512,
    "teams": [{"abbr": "CAR", "gm": "Dan Morgan", "role": "initiator"},
              {"abbr": "ATL", "gm": "Terry Fontenot"}],
    "turns": [{"turn_no": 1, "week": 4, "team": "CAR", "action": "OFFER", "posture": "ANCHOR",
               "assets": [{"from": "CAR", "to": "ATL", "label": "2027 R2 (CAR)"}], "message": "Opening."},
              {"turn_no": 2, "week": 4, "team": "ATL", "action": "ACCEPT", "posture": None,
               "assets": [{"from": "CAR", "to": "ATL", "label": "2027 R2 (CAR)"}], "message": "Agreed."}],
    "final": {"assets": [{"from": "CAR", "to": "ATL", "label": "2027 R2 (CAR)"}]},
}


class TradeTalksTest(ApiTest):
    """GET /trade-talks and /trade-talks/{id}: published CPU transcripts, the plan's public shape (§2.3, §2.7)."""

    def setUp(self):
        super().setUp()
        self.cur.answers["to_regclass"] = (True,)
        self.talk_json = mock.patch("engines.gm_talks.talk_json",
                                    lambda cur, nid, public=True: dict(PUBLIC_TALK, id=nid))
        self.talk_json.start()
        self.addCleanup(self.talk_json.stop)

    def test_list_is_newest_first_and_public_only(self):
        self.cur.answer_rows["FROM gm_trade_negotiations WHERE kind = 'CPU'"] = [(42,), (41,)]
        r = self.client.get("/api/franchise/trade-talks")
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual([t["id"] for t in body["talks"]], [42, 41])
        sql, params = next((s, p) for s, p in self.cur.executed
                           if "FROM gm_trade_negotiations WHERE kind = 'CPU'" in s)
        self.assertIn("published_at IS NOT NULL", sql)
        self.assertIn("ORDER BY published_at DESC, id DESC", sql)
        self.assertEqual(params, (SEASON,))                 # season defaults to league_state's
        text = json.dumps(body["talks"])
        for key in ('"su"', '"sg"', '"options"', '"choice_source"', '"legality"'):
            self.assertNotIn(key, text)

    def test_week_keeps_the_talks_live_that_week(self):
        self.cur.answer_rows["FROM gm_trade_negotiations WHERE kind = 'CPU'"] = [(41,)]
        r = self.client.get("/api/franchise/trade-talks?season=2035&week=6")
        self.assertEqual(r.status_code, 200, r.text)
        sql, params = next((s, p) for s, p in self.cur.executed
                           if "FROM gm_trade_negotiations WHERE kind = 'CPU'" in s)
        self.assertIn("BETWEEN week AND week + COALESCE(carried_weeks, 0)", sql)
        self.assertEqual(params, (2035, 6))

    def test_missing_table_is_an_empty_list(self):
        self.cur.answers["to_regclass"] = (False,)
        self.assertEqual(self.client.get("/api/franchise/trade-talks").json(), {"talks": []})

    def detail(self, kind, published_at):
        self.cur.answers["SELECT kind, published_at FROM gm_trade_negotiations WHERE id"] = (kind, published_at)
        return self.client.get("/api/franchise/trade-talks/41")

    def test_detail_404s_unless_published_cpu(self):
        self.assertEqual(self.detail("CPU", None).status_code, 404)        # not published
        self.assertEqual(self.detail("USER", NOW).status_code, 404)        # JR's own talk
        r = self.detail("CPU", NOW)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["id"], 41)
        self.assertEqual(self.detail("CPU", NOW).json()["turns"][0]["posture"], "ANCHOR")


class GameTest(ApiTest):
    def test_game_center(self):
        games = [(10, 4, CAR, ATL, 24, 17, "COMPLETED", "Sun 1:00 PM", "REGULAR_SEASON"),
                 (11, 5, ATL, CAR, 0, 0, "SCHEDULED", "Sun 4:25 PM", "REGULAR_SEASON")]
        rows = [(CAR, 1, 24, 17, 380, 300, 250, 200, 130, 100, 1, 2),
                (ATL, 1, 17, 24, 300, 380, 200, 250, 100, 130, 2, 1)]
        with mock.patch.object(fa, "season_games", lambda cur, s: games), \
                mock.patch.object(fa, "team_names", lambda cur: {t["id"]: t for t in TEAMS.values()}), \
                mock.patch.object(fa, "rank_rows", lambda cur, s: rows), \
                mock.patch.object(fa, "team_ratings", lambda cur, tid, s: {"team_ovr": 80}):
            body = self.client.get("/api/franchise/CAR/game-center").json()
        self.assertEqual(set(body), {"team", "season", "week", "record", "next_game", "opponent", "ratings", "ranks",
                                     "matchups"})
        self.assertEqual(body["opponent"]["abbr"], "ATL")
        self.assertEqual(body["opponent"]["record"], {"wins": 0, "losses": 1, "ties": 0})
        self.assertEqual(body["ranks"]["team"]["points_for"], {"value": 24.0, "rank": 1})
        self.assertEqual(body["ranks"]["opponent"]["points_against"], {"value": 24.0, "rank": 2})
        self.assertEqual(len(body["matchups"]), 6)
        self.assertEqual(set(body["matchups"][0]), {"unit", "team_stat", "team_value", "team_rank", "opponent_stat",
                                                    "opponent_value", "opponent_rank", "edge"})

    def test_launch_calls_game_launch(self):
        out = {"pack": "Mu FOX Tier2 Mudded", "command": "cmd.exe ...", "started": False, "refused": None,
               "game": None}
        with mock.patch("pipeline.game_launch.launch", return_value=out) as launch:
            r = self.client.post("/api/franchise/CAR/game/launch", json={"dry_run": True})
        self.assertEqual(r.json(), out)
        args, kwargs = launch.call_args
        self.assertEqual(args[:3], ("CAR", None, None))
        self.assertTrue(kwargs["dry_run"])


class NoSaveWritesTest(unittest.TestCase):
    def test_module_never_touches_the_writer(self):
        import inspect
        src = inspect.getsource(fa)
        self.assertNotIn("save_writer.mjs", src.replace("calls save_writer", ""))
        self.assertNotIn("subprocess", src)


if __name__ == "__main__":
    unittest.main()


# ------------------------------------------------ personality contract policy (U4) ----
from engines import personality_contract_policy as cpol                                  # noqa: E402

UNIVERSE = {"universe_id": "mu:test", "league_id": "1", "pgid_lifetime": "1"}


def policy_view(traits, revision=1):
    return {"status": "stored", "origin": "generated", "sliders": {}, "traits": list(traits), "revision": revision,
            "persona_id": "p-50", "catalogue_version": "c", "core_version": "v", "view_version": "views-v2"}


class PolicyTest(ApiTest):
    FA = dict(MarketTest.FA, is_free_agent=True)
    BODY = {"player_id": 50, "years": 2, "total_value": 6_000_000, "bonus": 1_000_000, "guaranteed": 2_000_000}

    def setUp(self):
        super().setUp()
        self.mode = "active"
        self.traits = ["MONEY_FIRST"]
        self.receipts, self.events, self.loads = [], [], []
        test = self

        def load(cur, **kw):
            deps = kw["dependencies"]
            test.loads.append(dict(kw, current_team=deps["current_team"](kw["player_id"], kw["as_of"]),
                                   career=deps["career"](kw["player_id"], kw["as_of"])))
            view = policy_view(test.traits)
            ctx = cpol.neutral_context(kw["universe_id"], kw["player_id"], kw["as_of"], kw["batch_id"],
                                       persona_id="p-50", revision=1, team_ids=kw["team_ids"])
            return view, ctx

        def record(cur, receipt):
            test.receipts.append((receipt, test.conn.commits))
            return dict(receipt, input_hash="h", status="recorded")

        def enqueue(cur, receipt, facts):
            test.events.append(facts)
            return [f"{receipt['decision_id']}:{f['kind']}" for f in facts]

        for target, name, value in (
                (fa, "franchise_universe", lambda cur: UNIVERSE), (fa, "player_pgid", lambda cur, pid: 7001),
                (fa.pcs, "read_contract_activation",
                 lambda cur, uid: {"config": cpol.trial_config(mode=test.mode), "source": "switchboard",
                                   "families": {}}),
                (fa.pcc, "load_contract_context", load), (fa.pcs, "record_contract_decision", record),
                (fa.pcs, "enqueue_contract_events", enqueue),
                (fa, "free_agent", lambda cur, s, pid: dict(test.FA))):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def offer(self, **extra):
        return self.client.post("/api/franchise/CAR/offers", json=dict(self.BODY, **extra))

    def test_active_offer_explains_signed_delta_and_records_receipt_atomically(self):
        r = self.offer()
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(set(body), NEGOTIATION_KEYS | {"policy_explanation"})
        pe = body["policy_explanation"]
        self.assertEqual(pe["mode"], "active")
        self.assertTrue(pe["applied"])
        self.assertEqual(body["parts"]["persona"], pe["delta"])
        self.assertAlmostEqual(body["utility"], pe["adjusted_utility"])
        self.assertAlmostEqual(pe["adjusted_utility"], round(pe["base_utility"] + pe["delta"], 4), places=3)
        (receipt, commits_then), = self.receipts
        self.assertEqual(commits_then, 0)                          # inside the offer's transaction
        self.assertEqual(self.conn.commits, 1)
        self.assertEqual(receipt["decision_id"], "offer:501")
        self.assertEqual(receipt["result"]["offer_id"], 501)
        self.assertIsNone(receipt["result"]["execution_id"])       # an accepted offer isn't an executed contract
        self.assertEqual(receipt["snapshot"]["view"]["traits"], ["MONEY_FIRST"])
        self.assertEqual([f["kind"] for f in self.events[0]],
                         ["CONTRACT_OFFER_SUBMITTED", "CONTRACT_RESPONSE_RECORDED"])
        self.assertIsNone(self.loads[0]["current_team"])           # a free agent has no current team
        self.assertEqual(self.loads[0]["alias_namespace"], "save-pgid:1")

    def test_shadow_keeps_baseline_answer(self):
        self.mode = "shadow"
        body = self.offer().json()
        pe = body["policy_explanation"]
        self.assertFalse(pe["applied"])
        self.assertEqual(body["utility"], pe["base_utility"])
        self.assertEqual(body["parts"]["persona"], 0.0)
        self.mode = "off"
        self.cur.next_offer = 500
        off = self.offer().json()
        self.assertEqual((off["status"], off["utility"]), (body["status"], body["utility"]))
        self.assertNotIn("policy_explanation", off)

    def test_off_mode_is_the_original_path(self):
        self.mode = "off"
        body = self.offer().json()
        self.assertEqual(set(body), NEGOTIATION_KEYS)
        self.assertEqual(self.receipts, [])
        self.assertEqual(self.loads, [])

    def test_stale_fingerprint_409_with_refreshed_result_and_nothing_stored(self):
        r = self.offer(expected_fingerprint="stale")
        self.assertEqual(r.status_code, 409)
        body = r.json()
        self.assertIn("changed", body["detail"])
        self.assertIn("policy_explanation", body["result"])
        self.assertEqual(self.cur.writes("contract_offers"), [])
        self.assertEqual(self.receipts, [])
        fresh = body["result"]["policy_explanation"]["fingerprint"]
        self.assertEqual(self.offer(expected_fingerprint=fresh).status_code, 200)

    def test_client_cannot_set_the_policy(self):
        self.mode = "off"
        r = self.offer(policy={"mode": "active", "coefficient": 0.19}, mode="active")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("policy_explanation", r.json())

    def test_negative_delta_in_response(self):
        self.mode = "shadow"
        self.traits = ["RING_CHASER"]
        body = self.offer().json()
        self.assertEqual(body["policy_explanation"]["delta"], 0.0)          # gates unknown: neutral with reasons
        self.assertTrue(any(x.startswith("ring_gate_") for x in body["policy_explanation"]["reasons"]))

    def test_receipt_failure_rolls_back_the_offer(self):
        def boom(cur, receipt):
            raise RuntimeError("receipt write failed")
        with mock.patch.object(fa.pcs, "record_contract_decision", boom):
            with self.assertRaises(RuntimeError):
                self.offer()
        self.assertEqual(self.conn.commits, 0)

    def test_propose_route_uses_the_same_adapter(self):
        r = self.client.post("/api/franchise/CAR/contracts/6/propose",
                             json={"years": 2, "total_value": 8_000_000, "bonus": 2_000_000, "guaranteed": 4_000_000})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("policy_explanation", r.json())
        self.assertEqual(self.loads[0]["current_team"], CAR)
        self.assertEqual(self.loads[0]["career"]["established"], True)       # VET: 10 seasons
        self.assertEqual(self.receipts[0][0]["result"]["kind"], "RESIGN")

    def test_receipt_endpoint_authorized_by_offer_team(self):
        stored = {"decision_id": "offer:9", "mode": "active", "policy_version": "v", "input_hash": "h",
                  "persona_id": "p-50", "revision": 1, "snapshot": {"view": {}}, "result": {"offer_id": 9}}
        self.cur.answers["FROM contract_offers o JOIN teams t"] = lambda params: (
            {9: ("CAR",), 10: ("ATL",), 12: ("CAR",)}.get(params[0]))
        with mock.patch.object(fa, "_regclass", lambda cur, t: True), \
                mock.patch.object(fa.pcs, "read_contract_decision",
                                  lambda cur, uid, did: stored if did == "offer:9" else None):
            ok = self.client.get("/api/franchise/offers/9/policy")
            self.assertEqual(ok.status_code, 200, ok.text)
            self.assertEqual(ok.json()["decision_id"], "offer:9")
            self.assertEqual(self.client.get("/api/franchise/offers/10/policy").status_code, 403)
            self.assertEqual(self.client.get("/api/franchise/offers/11/policy").status_code, 404)   # no offer
            self.assertEqual(self.client.get("/api/franchise/offers/12/policy").status_code, 404)   # no receipt


class UserTeamRuleTest(ApiTest):
    """P8-08 (JR, 2026-11-12): an empty registry means NOBODY is JR's, never all 32.

    The fixture patches `user_teams` to ["CAR"], so these tests move that one list — the module's own view of the
    registry — and check the two places the franchise API answered the question: the write gate
    (`require_user_team`) and the overview flag the page reads (`user_controlled`).
    """

    GAMES = [(10, 4, CAR, ATL, 24, 17, "COMPLETED", "Sun 1:00 PM", "REGULAR_SEASON")]

    def overview(self, abbr):
        with mock.patch.object(fa, "season_games", lambda cur, s: self.GAMES), \
                mock.patch.object(fa, "team_names", lambda cur: {t["id"]: t for t in TEAMS.values()}):
            r = self.client.get(f"/api/franchise/{abbr}/overview")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_an_empty_registry_refuses_every_team_with_the_honest_message(self):
        slots = {s: [] for s in dce.POSITION_SLOTS}
        with mock.patch.object(fa, "user_teams", lambda: []):
            for abbr in ("CAR", "ATL", "AZ"):
                r = self.client.put(f"/api/franchise/{abbr}/depth-chart", json={"slots": slots})
                self.assertEqual(r.status_code, 403, r.text)
                self.assertEqual(r.json()["detail"], "no user team is registered for this franchise")
        self.assertEqual(self.cur.writes("franchise_pending_moves"), [])

    def test_an_empty_registry_marks_no_team_user_controlled(self):
        with mock.patch.object(fa, "user_teams", lambda: []):
            for abbr in ("CAR", "ATL", "AZ"):
                self.assertFalse(self.overview(abbr)["user_controlled"], abbr)

    def test_one_user_team_still_serves_that_team_only(self):
        self.assertTrue(self.overview("CAR")["user_controlled"])          # unchanged: the fixture's ["CAR"]
        self.assertFalse(self.overview("ATL")["user_controlled"])
        r = self.client.put("/api/franchise/ATL/depth-chart", json={"slots": {s: [] for s in dce.POSITION_SLOTS}})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["detail"], "ATL isn't one of your user teams (CAR)")


class LowHAndLowG2Test(ApiTest):
    """LOW-H + LOW-G2 + preview limits (M-3467): /offers waiver lock and 80-man offseason limits."""

    def test_make_offer_refuses_unwaived_cut_with_409(self):
        fa_nonv = {"player_id": 88, "name": "Rookie Cut", "position": "WR", "age": 22, "overall": 75,
                   "yoe": 1, "archetype": "Deep Threat", "dev_trait": "Normal", "is_free_agent": True,
                   "released_week": 5}
        fa_vet = {"player_id": 89, "name": "Vet Cut", "position": "WR", "age": 29, "overall": 76,
                  "yoe": 5, "archetype": "Deep Threat", "dev_trait": "Normal", "is_free_agent": True,
                  "released_week": 5}
        with mock.patch.object(fa, "free_agent", lambda cur, s, pid: fa_nonv if pid == 88 else fa_vet), \
                mock.patch.object(fa, "player_pgid", lambda cur, pid: 880 if pid == 88 else 890), \
                mock.patch.object(fa, "unwaived_pgids", lambda cur, s, w: {880, 890}):
            r = self.client.post("/api/franchise/CAR/offers",
                                 json={"player_id": 88, "years": 1, "total_value": 1_500_000,
                                       "bonus": 0, "guaranteed": 0})
            self.assertEqual(r.status_code, 409, r.text)
            self.assertIn("on waivers until waivers clear", r.json()["detail"])

            ok = self.client.post("/api/franchise/CAR/offers",
                                  json={"player_id": 89, "years": 1, "total_value": 1_500_000,
                                        "bonus": 0, "guaranteed": 0})
            self.assertEqual(ok.status_code, 200, ok.text)

    def test_offseason_active_cycle_uses_80_limit_for_offers_overview_roster_and_previews(self):
        """LOW-G2 + NITs: when league_state lags at week 17 but a WRITTEN FREE_AGENCY run exists,
        overview, roster, PS_PROMOTE/IR_ACTIVATE previews, and /offers all use the 80-man limit."""
        c70 = contract_row(1000, 1, 1, 1_000_000, 0, {SEASON: 1_000_000}, ctype="MINIMUM")
        active_70 = [
            {"player_id": 1000 + i, "name": f"Player {i}", "position": "WR", "age": 24, "overall": 70,
             "yoe": 2, "archetype": "Deep Threat", "dev_trait": "Normal", "injury": None,
             "contract_row": dict(c70, player_id=1000 + i)}
            for i in range(70)
        ]
        ps_p = {"player_id": 2001, "name": "Squad Guy", "position": "WR", "age": 23, "overall": 68,
                "yoe": 1, "archetype": "Deep Threat", "dev_trait": "Normal", "injury": None, "contract_row": None}
        ir_p = {"player_id": 2002, "name": "Healed IR", "position": "WR", "age": 25, "overall": 72,
                "yoe": 3, "archetype": "Deep Threat", "dev_trait": "Normal",
                "injury": {"injury": "Ankle", "weeks_out": 0, "on_ir": True},
                "contract_row": dict(c70, player_id=2002)}
        fa_p = {"player_id": 99, "name": "Offseason FA", "position": "WR", "age": 25, "overall": 76,
                "yoe": 3, "archetype": "Deep Threat", "dev_trait": "Normal", "is_free_agent": True,
                "released_week": None}
        players = active_70 + [ps_p, ir_p]
        self.cur.answers["FROM league_office_runs"] = (SEASON, 26, "FREE_AGENCY")
        with mock.patch.object(fa, "_regclass", lambda cur, t: t == "league_office_runs" or t == "league_picks"), \
                mock.patch.object(fa, "league_state", lambda cur: (SEASON, 17)), \
                mock.patch.object(fa, "roster_players", lambda cur, tid, s, w: players), \
                mock.patch.object(fa, "free_agent", lambda cur, s, pid: fa_p), \
                mock.patch.object(fa, "player_pgid", lambda cur, pid: 990), \
                mock.patch.object(fa, "season_games", lambda cur, s: []), \
                mock.patch.object(fa, "team_names", lambda cur: {t["id"]: t for t in TEAMS.values()}):
            ov = self.client.get("/api/franchise/CAR/overview")
            self.assertEqual(ov.status_code, 200, ov.text)
            self.assertEqual(ov.json()["roster_counts"]["limits"]["active"], 80)

            rs = self.client.get("/api/franchise/CAR/roster")
            self.assertEqual(rs.status_code, 200, rs.text)
            self.assertEqual(rs.json()["limits"]["active"], 80)

            pv_ps = self.client.post("/api/franchise/CAR/moves/preview",
                                     json={"kind": "PS_PROMOTE", "payload": {"player_id": 2001}})
            self.assertEqual(pv_ps.status_code, 200, pv_ps.text)
            self.assertTrue(pv_ps.json()["legal"], pv_ps.json())

            pv_ir = self.client.post("/api/franchise/CAR/moves/preview",
                                     json={"kind": "IR_ACTIVATE", "payload": {"player_id": 2002}})
            self.assertEqual(pv_ir.status_code, 200, pv_ir.text)
            self.assertTrue(pv_ir.json()["legal"], pv_ir.json())

            off = self.client.post("/api/franchise/CAR/offers",
                                   json={"player_id": 99, "years": 1, "total_value": 2_000_000,
                                         "bonus": 500_000, "guaranteed": 500_000})
            self.assertEqual(off.status_code, 200, off.text)


# ------------------------------------------------ T-40 facility-input parity in _score ----
from engines import report_card_engine as rce                                             # noqa: E402
from engines import free_agency_engine as fae_parity                                      # noqa: E402

FACILITY_CARD = dict.fromkeys(rce.CATEGORIES, "A+")
FACILITY_CARD.update(team_travel="F-", family_treatment="F-")


class TeamContextFacilityTest(unittest.TestCase):
    """T-40: team_context reads the latest report card's composite and eight category grades, or None."""

    class Cur:
        def __init__(self, installed=True, card_row=None):
            self.installed, self.card_row, self.calls, self._row = installed, card_row, [], None

        def execute(self, sql, params=None):
            self.calls.append((sql, params))
            if "to_regclass" in sql:
                self._row = (self.installed,)
            elif "FROM team_seasons" in sql:
                self._row = (3, 1, 60.0)
            elif "FROM team_report_cards" in sql:
                self._row = self.card_row
            elif "FROM gm_team_seasons" in sql:
                self._row = ("CONTEND",) if self.installed else None

        def fetchone(self):
            return self._row

    def test_reads_composite_and_grades_from_the_latest_card(self):
        from engines import transactions_engine as te_p
        card = dict(zip(te_p.CARD_GRADE_COLS, ("A+", "B", "C", "D+", "F-", "A-", "B+", "C-")))
        cur = self.Cur(True, (0.58,) + tuple(card[k] for k in te_p.CARD_GRADE_COLS))
        out = fa.team_context(cur, CAR, SEASON)
        self.assertEqual(out, {"wins": 3, "losses": 1, "popularity_index": 60.0, "direction": "CONTEND",
                               "facility_score": 0.58, "facility_grades": card})
        sql, params = next((s, p) for s, p in cur.calls if "FROM team_report_cards" in s)
        self.assertIn("ORDER BY season DESC LIMIT 1", sql)
        self.assertEqual(params, (CAR, SEASON))

    def test_missing_table_or_card_leaves_both_facility_inputs_none(self):
        no_table = self.Cur(False, None)
        out = fa.team_context(no_table, CAR, SEASON)
        self.assertEqual((out["facility_score"], out["facility_grades"], out["direction"]), (None, None, None))
        no_card = self.Cur(True, None)
        out = fa.team_context(no_card, CAR, SEASON)
        self.assertEqual((out["facility_score"], out["facility_grades"], out["direction"]),
                         (None, None, "CONTEND"))


class OfferFacilityParityTest(ApiTest):
    """T-40 (JR option A, 2026-12-17): /offers matches the engine's FA wave team dict (eight facility_grades,
    no facility_score composite; S_scheme neutral), and /propose matches the engine's contract context
    (facility_score + grades). Engine-side team dicts come from the engine's own builders, not hand copies."""

    FA = {"player_id": 50, "name": "Vet Corner", "position": "CB", "age": 32, "overall": 76, "yoe": 10,
          "archetype": None, "dev_trait": "Normal", "is_free_agent": True}
    BODY = {"player_id": 50, "years": 2, "total_value": 6_000_000, "bonus": 1_000_000,
            "guaranteed": 2_000_000}
    PROPOSE_BODY = {"years": 2, "total_value": 8_000_000, "bonus": 2_000_000, "guaranteed": 4_000_000}

    def setUp(self):
        super().setUp()
        self.mode, self.traits, self.sliders = "active", [], {}
        self.week = WEEK
        self.team_wins, self.team_losses = 3, 1
        self.team_popularity, self.team_direction = 60.0, "CONTEND"
        self.facility_grades = dict(FACILITY_CARD)
        self.facility_score = rce.facility_score(self.facility_grades)
        self.loaded = self.policy = None
        test = self

        def team_ctx(cur, tid, s):
            grades = None if test.facility_grades is None else dict(test.facility_grades)
            return {"wins": test.team_wins, "losses": test.team_losses,
                    "popularity_index": test.team_popularity, "direction": test.team_direction,
                    "facility_score": test.facility_score, "facility_grades": grades}

        def load(cur, **kw):
            view = policy_view(test.traits)
            view["sliders"] = dict(test.sliders)
            ctx = cpol.neutral_context(kw["universe_id"], kw["player_id"], kw["as_of"], kw["batch_id"],
                                       persona_id="p-50", revision=1, team_ids=kw["team_ids"])
            test.loaded = (view, ctx)
            return view, ctx

        def activation(cur, uid):
            cfg = cpol.trial_config(mode=test.mode)
            test.policy = cfg
            return {"config": cfg, "source": "switchboard", "families": {}}

        def record(cur, receipt):
            return dict(receipt, input_hash="h", status="recorded")

        for target, name, value in (
                (fa, "franchise_universe", lambda cur: UNIVERSE),
                (fa, "player_pgid", lambda cur, pid: 7001),
                (fa, "free_agent", lambda cur, s, pid: dict(test.FA)),
                (fa, "team_context", team_ctx),
                (fa.pcs, "read_contract_activation", activation),
                (fa.pcc, "load_contract_context", load),
                (fa.pcs, "record_contract_decision", record),
                (fa.pcs, "enqueue_contract_events", lambda cur, stored, facts: [f"{stored['decision_id']}:o"]) ):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def offer(self, body=None, **extra):
        with mock.patch.object(fa, "league_state", lambda cur: (SEASON, self.week)):
            return self.client.post("/api/franchise/CAR/offers", json=dict(self.BODY, **(body or {}), **extra))

    def propose(self, player_id=6, body=None, **extra):
        with mock.patch.object(fa, "league_state", lambda cur: (SEASON, self.week)):
            return self.client.post(f"/api/franchise/CAR/contracts/{player_id}/propose",
                                    json=dict(self.PROPOSE_BODY, **(body or {}), **extra))

    def engine_fa_team(self, p):
        """The FA-wave team dict built by transactions_engine.plan_offers for CAR (the engine's own builder)."""
        from engines import transactions_engine as te_p
        from engines import trade_value as tv_p
        from engines.gm_direction import SLOTS
        positions = {"QB": "QB", "RB": "HB", "WR": "WR", "TE": "TE", "OT": "LT", "IOL": "C", "EDGE": "LEDG",
                     "DT": "DT", "LB": "MIKE", "CB": "CB", "S": "FS", "K": "K", "P": "P", "LS": "LS"}
        S, T = SEASON, fa.league_year(SEASON, self.week)
        players, pid = {}, 1000
        for t in (CAR, ATL):
            for group, n in SLOTS.items():
                for k in range(n + 1):
                    players[pid] = {"id": pid, "team_id": t, "pos": positions[group], "group": group,
                                    "ovr": 75 if k < n else 65, "age": 26, "dev": "Normal", "yoe": 4,
                                    "status": "ROSTER", "contract": None, "contract_start": None}
                    pid += 1
        players[p["player_id"]] = {
            "id": p["player_id"], "team_id": None, "pos": p["position"],
            "group": fa.position_group(p["position"]), "ovr": p["overall"], "age": p["age"],
            "dev": p.get("dev_trait"), "yoe": p.get("yoe") or 0, "status": "FA",
            "contract": None, "contract_start": None}
        grades = None if self.facility_grades is None else dict(self.facility_grades)
        teams = {
            CAR: {"team_id": CAR, "abbr": "CAR", "wins": self.team_wins, "losses": self.team_losses,
                  "direction": self.team_direction, "popularity_index": self.team_popularity,
                  "facility_grades": grades},
            ATL: {"team_id": ATL, "abbr": "ATL", "wins": 8, "losses": 9, "direction": None,
                  "popularity_index": 50, "facility_grades": None},
        }
        league = {"season": S, "target": T, "teams": teams, "cap": {CAR: 255_000_000, ATL: 255_000_000},
                  "players": players, "fits": tv_p.build_fits([], [], [])}
        for i in range(200):
            offers = te_p.plan_offers(league, "FREE_AGENCY", 3, f"t40-{i}")
            hit = next((o for o in offers if o["team_id"] == CAR and o["player_id"] == p["player_id"]), None)
            if hit is not None:
                return hit["team"]
        self.fail("plan_offers produced no CAR offer to read the engine FA team dict from")

    def engine_result(self, body=None, strip_grades=False):
        """Run free_agency_engine.offer_utility/acceptance for the FA offer on the plan_offers team dict."""
        terms = dict(self.BODY, **(body or {}))
        view, ctx = self.loaded
        p = dict(self.FA)
        T = fa.league_year(SEASON, self.week)
        player = fa.fa_player(p, SEASON, T)
        depth = fa.projected_depth(p, [dict(x) for x in CAR_PLAYERS])
        team = self.engine_fa_team(p)
        self.assertEqual(team["projected_depth"].get(p["player_id"]), depth)
        if strip_grades:
            team = {k: v for k, v in team.items() if k != "facility_grades"}
        offer = {"team_id": CAR, "player_id": p["player_id"], "years": terms["years"],
                 "total_value": terms["total_value"], "bonus": terms["bonus"],
                 "guaranteed": terms["guaranteed"], "projected_depth": depth}
        kw = {"contract_context": ctx, "policy": self.policy}
        score = fae_parity.offer_utility(offer, player, team, None, view, **kw)
        trace = {}
        decision, counter = fae_parity.acceptance({"offer": offer, "team": team, "market": None,
                                                   "score": score}, player, fa.in_season(self.week),
                                                  persona=view, trace=trace, **kw)
        return score, decision, counter, trace

    def engine_resign_result(self, player_id, terms):
        """Run the engine's re-sign/extension builder (evaluate_voluntary_contract) on a league whose CAR
        context comes from transactions_engine.contexts (facility_score + facility_grades both supplied)."""
        from engines import transactions_engine as te_p
        from engines import personality_contract_context as pcc_p
        S, T = SEASON, fa.league_year(SEASON, self.week)
        players = {}
        for pp in CAR_PLAYERS:
            on_roster = pp.get("contract_row") is not None
            players[pp["player_id"]] = {
                "id": pp["player_id"], "team_id": CAR, "pos": pp["position"],
                "group": fa.position_group(pp["position"]), "ovr": pp["overall"], "age": pp["age"],
                "dev": pp.get("dev_trait"), "yoe": pp.get("yoe") or 0,
                "status": "ROSTER" if on_roster else "PS", "contract": None, "contract_start": None}
        grades = None if self.facility_grades is None else dict(self.facility_grades)
        team = {"team_id": CAR, "abbr": "CAR", "wins": self.team_wins, "losses": self.team_losses,
                "direction": self.team_direction, "popularity_index": self.team_popularity,
                "facility_score": self.facility_score, "facility_grades": grades}
        league = {"season": S, "target": T, "teams": {CAR: team}, "cap": {CAR: 255_000_000},
                  "players": players, "fits": {}}
        ctx = te_p.contexts(league)[CAR]
        view, context = self.loaded
        inp = {"view": view, "context": context, "policy": self.policy}
        return pcc_p.evaluate_voluntary_contract(league, ctx, players[player_id], terms,
                                                 contract_inputs=inp, seed="t40-resign")

    def test_user_offer_matches_engine_fa_wave_team_dict_grades_only(self):
        r = self.offer()
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        score, decision, counter, _trace = self.engine_result()
        self.assertEqual(body["utility"], score["utility"])
        self.assertEqual((body["status"], body["counter"]), (decision, counter))
        self.assertEqual(score["facility_sensitivity"]["reasons"], ["persona_veteran_family_travel"])
        self.assertIn("facility_persona", score)
        self.assertNotIn("facility", score)                    # no composite on the FA wave path
        # Under option A the old composite term would have moved the user FA score; it no longer does.
        p = dict(self.FA)
        T = fa.league_year(SEASON, self.week)
        team = self.engine_fa_team(p)
        view, ctx = self.loaded
        offer = {"team_id": CAR, "player_id": p["player_id"], "years": self.BODY["years"],
                 "total_value": self.BODY["total_value"], "bonus": self.BODY["bonus"],
                 "guaranteed": self.BODY["guaranteed"],
                 "projected_depth": fa.projected_depth(p, [dict(x) for x in CAR_PLAYERS])}
        old = fae_parity.offer_utility(offer, fa.fa_player(p, SEASON, T),
                                       dict(team, facility_score=self.facility_score), None, view,
                                       contract_context=ctx, policy=self.policy)
        self.assertNotEqual(old["utility"], score["utility"])

    def test_absent_facility_data_preserves_pre_fix_score_and_decision(self):
        self.facility_score = None
        self.facility_grades = None
        body = self.offer().json()
        old_score, old_decision, old_counter, _ = self.engine_result(strip_grades=True)
        none_score, none_decision, none_counter, _ = self.engine_result()
        self.assertEqual(body["utility"], old_score["utility"])
        self.assertEqual(body["utility"], none_score["utility"])
        self.assertEqual((body["status"], body["counter"]), (old_decision, old_counter))
        self.assertEqual((body["status"], body["counter"]), (none_decision, none_counter))
        self.assertNotIn("facility_sensitivity", none_score)

    def test_high_ego_f_graded_refusal_matches_engine(self):
        self.sliders = {"confidence": 9}
        self.facility_grades = dict.fromkeys(rce.CATEGORIES, "F")
        self.facility_score = rce.facility_score(self.facility_grades)
        generous = {"years": 5, "total_value": 200_000_000, "bonus": 50_000_000, "guaranteed": 150_000_000}
        body = self.offer(generous).json()
        score, decision, counter, trace = self.engine_result(body=generous)
        self.assertEqual((decision, counter), ("REJECT", None))
        self.assertEqual(trace.get("refusal"), "facility_f_high_ego")
        self.assertEqual((body["status"], body["counter"]), (decision, counter))
        self.assertEqual(body["utility"], score["utility"])
        # Same generous offer is not refused when the facility grades are absent.
        self.facility_grades = None
        self.facility_score = None
        bare_body = self.offer(generous).json()
        bare_score, bare_decision, _, bare_trace = self.engine_result(body=generous)
        self.assertNotEqual(bare_decision, "REJECT")
        self.assertNotIn("refusal", bare_trace)
        self.assertNotIn("facility_sensitivity", bare_score)
        self.assertEqual((bare_body["status"], bare_body["utility"]), (bare_decision, bare_score["utility"]))

    def test_audit_repro_all_plus_and_all_minus_offers_match_the_fa_wave(self):
        """M-5391 F1 repro shape (CAR 10-7 CONTEND, CB age 27 OVR 78, offseason week 30, active neutral policy):
        the user FA offer matches the engine's plan_offers team dict for both all-A+ $3.0M/2y and all-D- $3.5M;
        the old composite-carrying user team dict would have differed. The real-PG status numbers live in
        tests/test_facility_score_scale.py."""
        self.traits, self.sliders = [], {}
        self.week = 30
        self.team_wins, self.team_losses = 10, 7
        self.team_popularity, self.team_direction = 60.0, "CONTEND"
        self.FA = {"player_id": 50, "name": "Young Corner", "position": "CB", "age": 27, "overall": 78,
                   "yoe": 5, "archetype": None, "dev_trait": "Normal", "is_free_agent": True}
        a_plus = {"player_id": 50, "years": 2, "total_value": 3_000_000, "bonus": 375_000,
                  "guaranteed": 1_000_000}
        d_minus = {"player_id": 50, "years": 2, "total_value": 3_500_000, "bonus": 437_500,
                   "guaranteed": 1_166_667}
        for card, offer_body in ((dict.fromkeys(rce.CATEGORIES, "A+"), a_plus),
                                 (dict.fromkeys(rce.CATEGORIES, "D-"), d_minus)):
            self.facility_grades = card
            self.facility_score = rce.facility_score(card)
            body = self.offer(offer_body)
            self.assertEqual(body.status_code, 200, body.text)
            body = body.json()
            score, decision, counter, _ = self.engine_result(body=offer_body)
            self.assertEqual((body["status"], body["counter"]), (decision, counter))
            self.assertEqual(body["utility"], score["utility"])
            self.assertNotIn("facility", score)
            p = dict(self.FA)
            T = fa.league_year(SEASON, self.week)
            team = self.engine_fa_team(p)
            view, ctx = self.loaded
            offer = {"team_id": CAR, "player_id": p["player_id"], "years": 2,
                     "total_value": offer_body["total_value"], "bonus": offer_body["bonus"],
                     "guaranteed": offer_body["guaranteed"],
                     "projected_depth": fa.projected_depth(p, [dict(x) for x in CAR_PLAYERS])}
            old = fae_parity.offer_utility(offer, fa.fa_player(p, SEASON, T),
                                           dict(team, facility_score=self.facility_score), None, view,
                                           contract_context=ctx, policy=self.policy)
            self.assertNotEqual(old["utility"], score["utility"])

    def test_scheme_fit_is_neutral_like_the_engine(self):
        """T-40 F3: the engine's FA and contract-context builders pass no scheme_fit (S_scheme NEUTRAL)."""
        self.FA = dict(self.FA, archetype="CB_Zone")
        scheme = {"defense": "cover 2"}
        self.assertEqual(fa.scheme_fit_value(dict(self.FA), scheme), 1.0)   # the fixture would score 1.0
        with mock.patch.object(fa, "team_scheme", lambda cur, tid, s: dict(scheme)):
            r = self.offer()
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["parts"]["scheme"], 0.5)
        score, decision, counter, _ = self.engine_result()
        self.assertEqual((body["utility"], body["status"], body["counter"]),
                         (score["utility"], decision, counter))
        self.assertEqual(score["scheme"], 0.5)

    def test_resign_proposal_matches_engine_voluntary_contract_with_composite_and_grades(self):
        """Re-sign/extension keeps facility_score + grades as fixed in 036a2b0f (option A only changes FA)."""
        r = self.propose(6, self.PROPOSE_BODY)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        ev = self.engine_resign_result(6, self.PROPOSE_BODY)
        self.assertEqual(body["utility"], ev["score"]["utility"])
        self.assertEqual((body["status"], body["counter"]), (ev["status"], ev["counter"]))
        self.assertIn("facility", ev["score"])                 # the composite is still passed for RESIGN
        self.assertEqual(ev["score"]["facility_sensitivity"]["reasons"], ["persona_veteran_family_travel"])
        self.assertIn("facility_persona", ev["score"])
