"""Unit tests for the Agent Wire social desk planner (newsroom/social_desk.py). No database required.

Run: python3 -m unittest tests.test_social_desk
"""
import collections
import json
import re
import unittest
from unittest import mock

from newsroom.social_desk import ROLE_CAPS, Accounts, Week, plan_social_week, plan_team_wakeup, tidy_name, week_topics

PUNDITS = ("STEPHEN_A", "MCAFEE", "SHANNON", "OCHOCINCO", "JJ_WATT", "RG3", "COWHERD", "WINGO", "EISEN", "CLARK", "SKIP_TWEET")

DIVS = [f"{c} {d}" for c in ("AFC", "NFC") for d in ("East", "North", "South", "West")]


def league(season=2035, week=9, played_weeks=None, playoff=None, articles=None, projections=True):
    """A synthetic 32-team league. Regular-season games every week before `week` (or `played_weeks`);
    `playoff` = {week: [(away, home, status)]} adds postseason games."""
    teams = {i: {"id": i, "name": f"Team{i}", "city": f"City{i}", "abbr": f"T{i:02d}", "conference": DIVS[(i - 1) // 4][:3],
                 "division": DIVS[(i - 1) // 4], "popularity": float(100 - i)} for i in range(1, 33)}
    accounts = []
    for t in teams:
        for n in range(2):
            accounts.append({"agent_id": f"fan_{t}_{n}", "archetype": "DIE_HARD_FAN", "team_id": t, "handle": f"@fan{t}_{n}", "display_name": "x"})
        accounts.append({"agent_id": f"beat_{t}", "archetype": "LOCAL_BEAT_REPORTER", "team_id": t, "handle": f"@beat{t}", "display_name": "x"})
    for n in range(6):
        accounts.append({"agent_id": f"bw_{n}", "archetype": "BANDWAGON_FAN", "team_id": None, "handle": f"@bw{n}", "display_name": "x"})
    for i, (name, tid, pos) in enumerate((("Old Qb", 1, "QB"), ("Old Wr", 17, "WR"), ("Old Rb", 5, "RB"), ("Old Lb", 9, "LB"))):
        accounts.append({"agent_id": f"former_{i}", "archetype": "FORMER_PLAYER", "team_id": tid, "handle": f"@former{i}",
                         "display_name": name, "persistent_memory": f"I am {name}. I played {pos} for the City{tid} Team{tid} and retired before 2035."})
    for arch in ("STEPHEN_A", "MCAFEE", "SHANNON", "OCHOCINCO", "JJ_WATT", "RG3", "COWHERD", "WINGO", "EISEN", "CLARK",
                 "SKIP_TWEET", "BERRY", "YATES", "FANTASY_GURU", "NFL_MEMES", "DRAFT_SICKO", "SKIP_BAYLESS", "BARNWELL",
                 "ROUNDTABLE_PANEL"):
        accounts.append({"agent_id": arch.lower(), "archetype": arch, "team_id": None, "handle": f"@{arch.lower()}", "display_name": "x"})

    games, gid = [], 0
    weeks = played_weeks if played_weeks is not None else range(1, week)
    for w in list(weeks) + [week]:
        for i in range(1, 17):
            gid += 1
            done = w < week
            games.append({"id": gid, "week": w, "home_team_id": i, "away_team_id": i + 16,
                          "home_score": (20 + (i * w) % 17) if done else 0, "away_score": (13 + (i * 3 + w) % 21) if done else 0,
                          "status": "COMPLETED" if done else "SCHEDULED", "game_time": "Sun 1:00 PM",
                          "game_type": "REGULAR_SEASON", "excitement_index": 40.0 + i * 3, "projected_excitement": 40.0 + i * 2})
    for w, matchups in (playoff or {}).items():
        games = [g for g in games if g["week"] != w]
        for away, home, status in matchups:
            gid += 1
            games.append({"id": gid, "week": w, "home_team_id": home, "away_team_id": away,
                          "home_score": 27 if status == "COMPLETED" else 0, "away_score": 20 if status == "COMPLETED" else 0,
                          "status": status, "game_time": "Sat 4:30 PM", "game_type": "PLAYOFF",
                          "excitement_index": 80.0, "projected_excitement": 70.0})
    lines = []
    for g in games:
        if g["status"] != "COMPLETED" or g["week"] >= week:
            continue
        for team in (g["home_team_id"], g["away_team_id"]):
            for pos, k in (("QB", 0), ("HB", 1), ("WR", 2)):
                lines.append({"week": g["week"], "game_id": g["id"], "team_id": team, "position": pos,
                              "short_name": f"P.{team}{pos}", "name": f"Player {team}{pos}", "player_id": team * 10 + k,
                              "popularity": float(team), "completions": 20 if pos == "QB" else 0, "pass_attempts": 30 if pos == "QB" else 0,
                              "pass_yards": 250 if pos == "QB" else 0, "pass_tds": 2 if pos == "QB" else 0, "interceptions": 0,
                              "rush_attempts": 15 if pos == "HB" else 0, "rush_yards": 60 + team if pos == "HB" else 0, "rush_tds": 1 if pos == "HB" else 0,
                              "receptions": 6 if pos == "WR" else 0, "rec_yards": 70 + g["id"] % 50 if pos == "WR" else 0, "rec_tds": 1 if pos == "WR" else 0,
                              "fantasy_points": float(10 + team + g["id"] % 7)})
                if team == 2 and pos == "WR" and g["week"] == week - 1:   # a star WR's flop last week
                    lines[-1].update(receptions=1, rec_yards=8, rec_tds=0, fantasy_points=1.8)
    ctx = {"season": season, "week": week, "recap_week": week - 1, "teams": teams, "accounts": accounts,
           "games": [g for g in games if g["week"] < week and g["status"] == "COMPLETED"],
           "recap_games": [g for g in games if g["week"] == week - 1 and g["status"] == "COMPLETED"],
           "preview_games": [g for g in games if g["week"] == week],
           "player_lines": lines, "articles": articles or [],
           "projections": [{"name": f"Player {t}{p}", "team_id": t, "position": p, "projected_points": 30.0 - t / 2,
                            "matchup_stars": 3, "pos_rank": None} for t in range(1, 33) for p in ("QB", "HB", "WR", "TE")] if projections else []}
    return ctx


def by_kind(plan):
    out = collections.defaultdict(list)
    for a in plan["assignments"]:
        out[a["kind"]].append(a)
    return out


class SocialDeskTests(unittest.TestCase):
    def test_regular_week_follows_the_mix_with_one_reaction_per_team(self):
        plan = plan_social_week(league(week=9))
        self.assertEqual(sum(plan["counts"].values()), sum(plan["mix"].values()))
        self.assertTrue(80 <= sum(plan["counts"].values()) <= 130)
        reacting_teams = {a["team_id"] for a in by_kind(plan)["REACTION"] if a["archetype"] == "DIE_HARD_FAN"}
        self.assertEqual(reacting_teams, set(range(1, 33)))

    def test_only_die_hards_react_to_games(self):
        plan = plan_social_week(league(week=9))
        self.assertEqual({a["archetype"] for a in by_kind(plan)["REACTION"]}, {"DIE_HARD_FAN"})
        self.assertEqual(len(by_kind(plan)["REACTION"]), 32)

    def test_player_first_mix(self):
        plan = plan_social_week(league(week=9))
        kinds = by_kind(plan)
        self.assertGreaterEqual(len(kinds["PERFORMANCE"]), plan["mix"]["PERFORMANCE"])
        self.assertNotIn("DIE_HARD_FAN", {a["archetype"] for a in kinds["PERFORMANCE"]})
        self.assertIn("BANDWAGON_FAN", {a["archetype"] for a in kinds["PERFORMANCE"]})
        self.assertIn("FORMER_PLAYER", {a["archetype"] for a in kinds["PERFORMANCE"]})
        self.assertEqual(len(kinds["COMPARISON"]), plan["mix"]["COMPARISON"])
        self.assertEqual(len(kinds["REPLY"]), plan["mix"]["REPLY"])
        self.assertTrue(10 <= len(kinds["REPLY"]) <= 20)

    def test_bad_games_clown_the_flop(self):
        plan = plan_social_week(league(week=9))
        bad = by_kind(plan)["BAD_GAME"]
        self.assertTrue(bad)
        self.assertEqual(bad[0]["subject"]["label"], "Player 2WR (WR, T02)")
        self.assertIn(bad[0]["archetype"], ("BANDWAGON_FAN", "NFL_MEMES") + tuple(PUNDITS))
        self.assertGreater(bad[0]["facts"]["season_average_before_this_game_ppr"], bad[0]["facts"]["fantasy_points_ppr"])

    def test_comparisons(self):
        plan = plan_social_week(league(week=9))
        comps = by_kind(plan)["COMPARISON"]
        n = plan["mix"]["COMPARISON"]
        fans = [a for a in comps if a["archetype"] == "DIE_HARD_FAN"]
        self.assertEqual(len(fans), n // 2)
        for a in fans:
            self.assertEqual(a["facts"]["your_player"]["player"].split("(")[1].split(",")[0],
                             a["facts"]["their_player"]["player"].split("(")[1].split(",")[0])   # same position
            self.assertIn(f"City{a['team_id']} Team{a['team_id']}", a["facts"]["your_player"]["player"])
        legends = [a for a in comps if a["archetype"] == "FORMER_PLAYER"]
        self.assertEqual(len(legends), (n * 3) // 10)
        for a in legends:
            self.assertTrue(a["slant_team"].startswith("City"))
            self.assertIn("top_five_this_season", a["facts"])

    def test_ex_players_are_not_filed_under_their_old_team(self):
        plan = plan_social_week(league(week=9))
        self.assertFalse([a for a in plan["assignments"] if a["archetype"] == "FORMER_PLAYER" and a["team_id"]])

    def test_shares_reduce_reactions_and_keep_the_total(self):
        arts = [{"id": i, "persona": p, "team_id": None, "headline": f"A{i}", "excerpt": "e", "slot": f"Slot {i}",
                 "article_type": "X"} for i, p in enumerate(["BARNWELL", "SKIP_BAYLESS", "ROUNDTABLE_PANEL", "YATES"], 1)]
        plan = plan_social_week(league(week=9, articles=arts))
        shares = by_kind(plan)["SHARE"]
        self.assertEqual(len(shares), 3)                       # the roundtable panel never posts
        skip = next(s for s in shares if s["subject"]["id"] == 2)
        self.assertEqual(skip["archetype"], "SKIP_TWEET")       # Skip's column is shared from @RealSkipBayless
        self.assertEqual(sum(plan["counts"].values()), sum(plan["mix"].values()))

    def test_previews_never_show_this_weeks_scores(self):
        ctx = league(week=9)
        for g in ctx["preview_games"]:                          # replanning an old week: games already played
            g.update(status="COMPLETED", home_score=997, away_score=998)
        plan = plan_social_week(ctx)
        text = json.dumps(plan)
        self.assertNotIn("997", text)
        self.assertNotIn("998", text)
        self.assertFalse([a for a in by_kind(plan)["PREVIEW"] if re.search(r" \d+ @ \S+ \d+$", a["subject"]["label"])])

    def test_weekly_caps_hold(self):
        plan = plan_social_week(league(week=9))
        acc = Accounts(league()["accounts"], seed="x")
        uses = collections.Counter(a["agent_id"] for a in plan["assignments"] if a["agent_id"] and a["kind"] != "SHARE")
        for agent_id, n in uses.items():
            self.assertLessEqual(n, ROLE_CAPS[acc.role[agent_id] or "pundit"], agent_id)

    def test_fantasy_start_sit_only_in_fantasy_season(self):
        self.assertEqual(len([a for a in by_kind(plan_social_week(league(week=9)))["PREVIEW"] if a["subject"]["type"] == "fantasy"]), 2)
        self.assertFalse([a for a in by_kind(plan_social_week(league(week=18)))["PREVIEW"] if a["subject"]["type"] == "fantasy"])

    def test_no_fantasy_tweets_in_playoffs_or_offseason(self):
        import json
        for w in (19, 20, 21, 22, 23):
            wc = [(17, 1, "COMPLETED"), (18, 2, "COMPLETED")]
            div = [(1, 7, "SCHEDULED")]
            ctx = league(week=w, played_weeks=range(1, min(w, 19)), playoff={19: wc, 20: div})
            plan = plan_social_week(ctx)
            # 1. No fantasy accounts
            self.assertFalse([a for a in plan["assignments"] if a.get("archetype") in ("FANTASY_GURU", "BERRY", "YATES")])
            # 2. No fantasy subject types
            self.assertFalse([a for a in plan["assignments"] if a.get("subject", {}).get("type") == "fantasy"])
            # 3. No fantasy angles
            self.assertFalse([a for a in plan["assignments"] if a.get("angle") == "what it means for fantasy managers"])
            # 4. No fantasy kinds
            self.assertFalse([a for a in plan["assignments"] if a.get("kind") == "FANTASY_PREVIEW"])
            # 5. No PPR or fantasy points mentions in any assignment facts
            for a in plan["assignments"]:
                dumped = json.dumps(a).lower()
                for term in ("fantasy", "full-ppr", "ppr points", "ppr)", "fantasy_points"):
                    self.assertNotIn(term, dumped, f"Found {term} in week {w} assignment: {a}")

    def test_plan_is_deterministic(self):
        self.assertEqual(plan_social_week(league(week=9)), plan_social_week(league(week=9)))

    def test_preseason_fills_with_previews(self):
        plan = plan_social_week(league(week=1, played_weeks=[]))
        kinds = by_kind(plan)
        self.assertFalse(kinds["REACTION"])
        self.assertFalse(kinds["PERFORMANCE"])
        self.assertEqual(sum(plan["counts"].values()), sum(plan["mix"].values()))
        self.assertEqual({a["team_id"] for a in kinds["PREVIEW"] if a["archetype"] == "DIE_HARD_FAN"}, set(range(1, 33)))

    def test_postseason_follows_the_mix_and_eliminated_fans_post_about_players(self):
        # Week 20 (Divisional) after a Wild Card round: 4 teams scheduled this week, 6 played last week.
        wc = [(17, 1, "COMPLETED"), (18, 2, "COMPLETED"), (19, 3, "COMPLETED"), (20, 4, "COMPLETED"), (21, 5, "COMPLETED"), (22, 6, "COMPLETED")]
        div = [(1, 7, "SCHEDULED"), (2, 8, "SCHEDULED")]
        ctx = league(week=20, played_weeks=range(1, 19), playoff={19: wc, 20: div})
        plan = plan_social_week(ctx)
        self.assertEqual(sum(plan["counts"].values()), sum(plan["mix"].values()))
        player_posts = by_kind(plan)["PLAYER"]
        self.assertTrue(player_posts)
        alive = {1, 2, 7, 8}
        self.assertTrue(all(a["team_id"] not in alive for a in player_posts))
        self.assertFalse([a for a in by_kind(plan)["PREVIEW"] if a["subject"]["type"] == "fantasy"])

    def test_super_bowl_bye_week_keeps_conference_champions_alive(self):
        conf = [(1, 2, "COMPLETED"), (17, 18, "COMPLETED")]       # home teams 2 and 18 win
        ctx = league(week=22, played_weeks=range(1, 19), playoff={21: conf, 22: []})
        plan = plan_social_week(ctx)
        self.assertEqual(sum(plan["counts"].values()), sum(plan["mix"].values()))
        self.assertFalse([a for a in by_kind(plan)["PLAYER"] if a["team_id"] in (2, 18)])


def dominate(ctx, team, us=40, them=10):
    """Make `team` win every completed game it played (its opponents lose them)."""
    for g in ctx["games"]:
        if team == g["home_team_id"]:
            g["home_score"], g["away_score"] = us, them
        elif team == g["away_team_id"]:
            g["home_score"], g["away_score"] = them, us


class BuzzTests(unittest.TestCase):
    def test_big_game_gets_more_posts(self):
        ctx = league(week=9)
        star = next(l for l in ctx["player_lines"] if l["week"] == 8 and l["team_id"] == 20 and l["position"] == "WR")
        star.update(receptions=12, rec_yards=212, rec_tds=3, fantasy_points=57.2)
        W = Week(ctx)
        tier, reasons = W.player_buzz(star)
        self.assertEqual(tier, 2)
        self.assertIn("212 receiving yards, the most in a game this season", reasons)
        plan = plan_social_week(ctx)
        on_star = [a for a in plan["assignments"] if a["subject"].get("id") == star["player_id"] and a["kind"] == "PERFORMANCE"]
        self.assertEqual(len(on_star), 4)
        self.assertEqual(len({a["agent_id"] for a in on_star}), 4)            # four different voices
        self.assertEqual({a["buzz_tier"] for a in on_star}, {2})
        self.assertIn("why_people_are_talking", on_star[0]["facts"])
        self.assertEqual(len({a["angle"] for a in on_star}), 4)
        ranking = [a for a in by_kind(plan)["COMPARISON"] if a.get("buzz_tier")]
        self.assertEqual(len(ranking), 1)
        self.assertIn("best_WR_games_this_season", ranking[0]["facts"])
        self.assertEqual(sum(plan["counts"].values()), sum(plan["mix"].values()))

    def test_ordinary_lines_and_common_milestones_are_not_news(self):
        ctx = league(week=9)
        W = Week(ctx)
        ordinary = next(l for l in ctx["player_lines"] if l["week"] == 8 and l["team_id"] == 4 and l["position"] == "HB")
        self.assertEqual(W.player_buzz(ordinary), (0, []))
        self.assertTrue(all(l["fantasy_points"] >= 40 for l, _, _ in W.buzz_lines()))   # only the 40+ PPR lines here
        qb = next(l for l in ctx["player_lines"] if l["week"] == 8 and l["team_id"] == 4 and l["position"] == "QB")
        for l in ctx["player_lines"]:                                  # 4,000 yards crossed last week: not news alone
            if l["player_id"] == qb["player_id"]:
                l["pass_yards"] = 3990 // 7 if l["week"] < 8 else 120
        self.assertEqual(Week(ctx).player_buzz(qb)[0], 0)

    def test_season_record_broken(self):
        ctx = league(week=12)
        wr = [l for l in ctx["player_lines"] if l["team_id"] == 6 and l["position"] == "WR"]
        for l in wr:
            l["rec_tds"] = 2                                           # 20 through Week 10
        wr[-1]["rec_tds"] = 4                                          # 24 after Week 11: past Moss's 23
        tier, reasons = Week(ctx).player_buzz(wr[-1])
        self.assertEqual(tier, 2)
        self.assertTrue(any("broke the NFL single-season record for receiving TDs" in r and "Randy Moss" in r for r in reasons))

    def test_team_storylines(self):
        ctx = league(week=12)
        dominate(ctx, 3)                                               # 11-0; team 19 (its opponent every week) 0-11
        W = Week(ctx)
        stories = {s["team_id"]: s for s in W.team_stories()}
        self.assertEqual(stories[3]["tier"], 2)
        self.assertTrue(stories[3]["positive"])
        self.assertEqual(stories[3]["reasons"][0], "Perfect at 11-0")
        self.assertTrue(stories[3]["history"])
        self.assertEqual(stories[19]["reasons"][0], "Still winless at 0-11")
        self.assertFalse(stories[19]["positive"])
        plan = plan_social_week(ctx)
        story_posts = by_kind(plan)["TEAM_STORY"]
        on_three = [a for a in story_posts if a["subject"]["id"] == 3]
        self.assertEqual(len(on_three), 4)
        self.assertEqual({a["team_id"] for a in on_three}, {3})          # filed under the team
        self.assertIn("nfl_history_through_2025", on_three[0]["facts"])
        self.assertTrue(all(a["archetype"] not in ("DIE_HARD_FAN", "LOCAL_BEAT_REPORTER") for a in story_posts))
        self.assertEqual(sum(plan["counts"].values()), sum(plan["mix"].values()))
        wake = plan_team_wakeup(ctx, 3)
        self.assertEqual([a["kind"] for a in wake["assignments"] if a["kind"] == "TEAM_STORY"], ["TEAM_STORY"])

    def test_first_loss_after_perfect_start(self):
        ctx = league(week=12)
        dominate(ctx, 3)
        last = next(g for g in ctx["recap_games"] if g["home_team_id"] == 3)
        last["home_score"], last["away_score"] = 17, 24
        s = next(s for s in Week(ctx).team_stories() if s["team_id"] == 3)
        self.assertEqual((s["tier"], s["positive"]), (2, False))
        self.assertTrue(s["reasons"][0].startswith("First loss of the season after a 10-0 start"))

    def test_no_storylines_in_the_postseason_or_preseason(self):
        self.assertEqual(Week(league(week=1, played_weeks=[])).team_stories(), [])


DEF_KEYS = ("def_tackles", "def_sacks", "def_tfl", "def_ints", "def_deflections", "def_forced_fumbles",
            "def_fumble_recoveries", "def_tds", "def_safeties", "kick_fgm", "kick_fga", "kick_fg_long",
            "kick_fgm_50", "kick_fga_50", "kick_xpm", "kick_xpa")


def def_line(ctx, game_id, team, pid, name, position, **stats):
    """A captured defensive or kicking game line (game_stat_lines) for last week's game `game_id`."""
    line = {"week": ctx["recap_week"], "game_id": game_id, "team_id": team, "position": position, "short_name": name,
            "name": name, "player_id": pid, "popularity": 50.0, **{k: None for k in DEF_KEYS}}
    line.update({k: float(v) for k, v in stats.items()})
    ctx.setdefault("defense_lines", []).append(line)
    return line


class DefensePerformanceTests(unittest.TestCase):
    @staticmethod
    def quiet():
        """A week with no buzz games, so the performance posts have ordinary slots."""
        ctx = league(week=9)
        for l in ctx["player_lines"]:
            l["fantasy_points"] = min(l["fantasy_points"], 30.0)
        return ctx

    def captured(self):
        ctx = self.quiet()
        g = next(g for g in ctx["recap_games"] if g["home_team_id"] == 3)
        def_line(ctx, g["id"], 3, 9001, "Edge Rusher", "LE", def_tackles=5, def_sacks=3, def_tfl=3, def_forced_fumbles=1)
        def_line(ctx, g["id"], 19, 9002, "Ball Hawk", "CB", def_tackles=4, def_ints=1, def_tds=1)
        def_line(ctx, g["id"], 3, 9003, "Big Leg", "K", kick_fgm=4, kick_fga=4, kick_fg_long=56, kick_fgm_50=2,
                 kick_fga_50=2, kick_xpm=2, kick_xpa=2)
        def_line(ctx, g["id"], 19, 9004, "Tackle Machine", "MLB", def_tackles=14, def_sacks=1)   # ordinary: no post
        def_line(ctx, g["id"], 19, 9005, "Steady Leg", "K", kick_fgm=2, kick_fga=2, kick_fg_long=41, kick_xpm=1, kick_xpa=1)
        return ctx, g

    def test_big_defensive_and_kicking_games_join_the_performances(self):
        ctx, g = self.captured()
        base = len(by_kind(plan_social_week(self.quiet()))["PERFORMANCE"])
        plan = plan_social_week(ctx)
        perf = by_kind(plan)["PERFORMANCE"]
        self.assertEqual(len(perf), base)                                   # same count, mixed in
        self.assertEqual(sum(plan["counts"].values()), sum(plan["mix"].values()))
        ordinary = [a["subject"]["id"] for a in perf if not a.get("buzz_tier")]
        self.assertGreaterEqual(len(ordinary), 8)                           # a quiet week: all ordinary slots
        self.assertEqual([i for i in ordinary if i >= 9000], [9003, 9001, 9002])  # biggest first, ordinary lines left out
        self.assertEqual([ordinary.index(i) for i in (9003, 9001, 9002)], [1, 4, 7])  # 2nd, 5th and 8th ordinary post
        self.assertNotIn("DIE_HARD_FAN", {a["archetype"] for a in perf})
        self.assertEqual(Week(ctx).defense_performances()[2]["player_id"], 9002)   # next in line on a lighter week
        rusher = next(a for a in perf if a["subject"]["id"] == 9001)
        self.assertEqual(rusher["facts"]["stat_line"], "5 tkl, 3 sacks, 3 TFL, 1 FF")
        self.assertEqual(rusher["facts"]["game"], Week(ctx).game_label(g))
        self.assertNotIn("fantasy_points_ppr", rusher["facts"])
        kicker = next(a for a in perf if a["subject"]["id"] == 9003)
        self.assertEqual(kicker["facts"]["stat_line"], "4/4 FG (long 56), 2/2 from 50+, 2/2 XP")

    def test_games_without_captured_lines_contribute_none(self):
        ctx = league(week=9)
        self.assertEqual(Week(ctx).defense_performances(), [])
        def_line(ctx, 1, 1, 9001, "Old Week", "LE", def_tackles=5, def_sacks=4)  # game 1 is Week 1, not last week
        self.assertEqual(Week(ctx).defense_performances(), [])
        offense_only = [a["subject"]["id"] for a in by_kind(plan_social_week(ctx))["PERFORMANCE"]]
        self.assertNotIn(9001, offense_only)


def book(franchise=None, league=None, full=()):
    import collections as _c
    b = {"franchise": _c.defaultdict(list), "league": _c.defaultdict(list), "full": set(full)}
    for k, rows in (franchise or {}).items():
        b["franchise"][k] = list(rows)
        b["league"][k[1]] += list(rows)
    for k, rows in (league or {}).items():
        b["league"][k] += list(rows)
    return b


class RecordBookTests(unittest.TestCase):
    def test_franchise_season_record_broken_this_week(self):
        ctx = league(week=12)
        ctx["record_book"] = book(franchise={(6, "season_rec_tds"): [(10.0, "Old Guy", 2010)]},
                                  league={"season_rec_tds": [(23.0, "Randy Moss", 2007)]}, full=("season_rec_tds",))
        wr = next(l for l in ctx["player_lines"] if l["week"] == 11 and l["team_id"] == 6 and l["position"] == "WR")
        tier, reasons = Week(ctx).player_buzz(wr)
        self.assertGreaterEqual(tier, 1)
        self.assertIn("the most receiving TDs in a season in Team6 history: 11 (old record 10, Old Guy, 2010)", reasons)

    def test_nfl_records_come_from_the_book(self):
        ctx = league(week=12)
        ctx["record_book"] = book(league={"season_pass_tds": [(20.0, "Someone", 2030)]}, full=("season_pass_tds",))
        self.assertEqual(Week(ctx).season_record_marks()["pass_tds"], ("passing TDs", 20, "Someone, 2030"))
        self.assertEqual(Week(league(week=12)).season_record_marks()["pass_tds"][1], 55)     # no book: the constants

    def test_single_game_record_tie_and_partial_categories(self):
        ctx = league(week=12)
        ctx["record_book"] = book(league={"game_pass_tds": [(7.0, "Drew Brees", 2015), (7.0, "Nick Foles", 2013),
                                                            (7.0, "Peyton Manning", 2013)],
                                          "game_rec_tds": [(5.0, "B. Book", 2029)]},
                                  full=("game_pass_tds",))
        qb = next(l for l in ctx["player_lines"] if l["week"] == 11 and l["team_id"] == 4 and l["position"] == "QB")
        qb["pass_tds"] = 7
        tier, reasons = Week(ctx).player_buzz(qb)
        self.assertEqual(tier, 2)
        self.assertIn("tied the NFL single-game record for passing TDs: 7, shared with 3 players, most recently Drew Brees, 2015", reasons)
        wr = next(l for l in ctx["player_lines"] if l["week"] == 11 and l["team_id"] == 4 and l["position"] == "WR")
        self.assertFalse([r for r in Week(ctx).player_buzz(wr)[1] if "NFL history" in r])   # BOOK-only list: no NFL rank

    def test_team_franchise_wins_record(self):
        ctx = league(week=12)
        dominate(ctx, 3)
        ctx["record_book"] = book(franchise={(3, "season_team_wins"): [(10.0, "2010 City3 Team3", 2010)]})
        story = next(st for st in Week(ctx).team_stories() if st["team_id"] == 3)
        self.assertTrue(any(r.startswith("Most wins in a season in Team3 history: 11 (old record 10, the 2010 City3 Team3)")
                            for r in story["reasons"]), story)


class NameTests(unittest.TestCase):
    def test_tidy_name(self):
        self.assertEqual(tidy_name("OMAR COOPER JR."), "Omar Cooper Jr.")
        self.assertEqual(tidy_name("D'ANDRE SMITH III"), "D'Andre Smith III")
        self.assertEqual(tidy_name("Ka'Von Franklin"), "Ka'Von Franklin")


if __name__ == "__main__":
    unittest.main()


def move(mid, team_id, mtype="SIGNED", notable=True, score=10.0, dead=None, line=None):
    return {"id": mid, "type": mtype, "week": 9, "team_id": team_id, "player_id": 9000 + mid,
            "player_name": f"Mover {mid}", "position": "WR",
            "line": line or f"Week 9 · {mtype} · Team{team_id} signed WR Mover {mid} (free agent): 1 year, $3.93M",
            "money": ["$3.93M"], "notable": notable, "notable_reasons": ["starter"] if notable else [],
            "rank_score": score, "depth_slot": 2, "dead_money": dead, "seasons_with_team": 4}


def moves_league(moves, caps=None, injuries=None):
    ctx = league(week=9)
    for arch in ("SCHEFTER_TWEET", "RAPOPORT"):
        ctx["accounts"].append({"agent_id": arch.lower(), "archetype": arch, "team_id": None,
                                "handle": f"@{arch.lower()}", "display_name": "x"})
    ctx["moves"] = moves
    ctx["team_caps"] = caps or {t: {"line": f"Team{t}: $10M in cap space (scanned Week 8)", "cap_space": 10_000_000,
                                    "dead_money": 0, "basis": "scanned Week 8"} for t in range(1, 33)}
    if injuries:
        ctx["injuries_by_team"] = injuries
    return ctx


class AgentWireMoveTests(unittest.TestCase):
    """Roster moves on the Agent Wire (team management step 5, phase 5)."""

    def test_insiders_break_at_most_three_notable_moves(self):
        moves = [move(i, i, score=20 - i) for i in range(1, 7)] + [move(50, 20, notable=False)]
        plan = plan_social_week(moves_league(moves))
        news = by_kind(plan)["MOVE_NEWS"]
        self.assertEqual(len(news), 3)
        self.assertEqual({a["archetype"] for a in news}, {"SCHEFTER_TWEET", "RAPOPORT"})
        self.assertEqual([a["subject"]["id"] for a in news], [9001, 9002, 9003])   # most notable first
        self.assertIn("$3.93M", news[0]["facts"]["move"])
        self.assertEqual(sum(plan["counts"].values()), sum(plan["mix"].values()))

    def test_no_moves_no_move_posts(self):
        plan = plan_social_week(moves_league([]))
        for kind in ("MOVE_NEWS", "BEAT_MOVE", "MOVE_REACTION", "CAP_TAKE"):
            self.assertFalse(by_kind(plan)[kind], kind)
        self.assertEqual(sum(plan["counts"].values()), sum(plan["mix"].values()))

    def test_beat_move_replaces_the_note_but_not_a_starter_injury(self):
        injury = {"team_id": 32, "player_name": "Hurt Guy", "position": "QB", "injury_type": "Knee", "duration": "4 weeks",
                  "weeks_remaining": 4, "is_ir": False, "is_starter": True, "is_key_injury": False}
        moves = [move(1, 16), move(2, 32)]
        plan = plan_social_week(moves_league(moves, injuries={32: [injury]}))
        beat = {a["team_id"]: a["kind"] for a in plan["assignments"] if a["kind"].startswith("BEAT")}
        self.assertEqual(beat.get(16), "BEAT_MOVE")
        self.assertEqual(beat.get(32), "BEAT_INJURY")
        facts = next(a["facts"] for a in plan["assignments"] if a["kind"] == "BEAT_MOVE")
        self.assertIn("Mover 1", facts["moves_this_week"][0])
        self.assertIn("cap", facts)

    def test_move_reactions_come_from_the_teams_die_hards(self):
        plan = plan_social_week(moves_league([move(1, 5, "RELEASED", score=30), move(2, 6, score=20), move(3, 7, score=10)]))
        reactions = by_kind(plan)["MOVE_REACTION"]
        self.assertEqual([(a["archetype"], a["team_id"]) for a in reactions], [("DIE_HARD_FAN", 5), ("DIE_HARD_FAN", 6)])
        self.assertEqual(reactions[0]["facts"]["seasons_with_your_team"], 4)

    def test_cap_take_only_when_its_trigger_holds(self):
        plan = plan_social_week(moves_league([move(1, 5)]))
        self.assertFalse(by_kind(plan)["CAP_TAKE"])
        caps = {t: {"line": f"Team{t}: $10M in cap space", "cap_space": 10_000_000, "dead_money": 0, "basis": "x"}
                for t in range(1, 33)}
        caps[9] = {"line": "Team9: -$29.5M in cap space, $37.8M dead money (scanned Week 8)", "cap_space": -29_500_000,
                   "dead_money": 37_800_000, "basis": "scanned Week 8"}
        take = by_kind(plan_social_week(moves_league([move(1, 5)], caps)))["CAP_TAKE"]
        self.assertEqual(len(take), 1)
        self.assertEqual(take[0]["team_id"], 9)
        self.assertIn("-$29.5M", take[0]["facts"]["cap"])
        released = move(2, 12, "RELEASED", dead=12_000_000,
                        line="Week 9 · RELEASED · Team12 released WR Mover 2 · dead money $12M · free agent since Week 9")
        take = by_kind(plan_social_week(moves_league([move(1, 5), released])))["CAP_TAKE"]
        self.assertEqual([(a["team_id"], a["facts"]["release"][:6]) for a in take], [(12, "Week 9")])

    def test_team_wakeup_beat_move(self):
        plan = plan_team_wakeup(moves_league([move(1, 16)]), 16)
        self.assertIn("BEAT_MOVE", [a["kind"] for a in plan["assignments"]])
        plan = plan_team_wakeup(moves_league([move(1, 16, notable=False)]), 16)
        self.assertNotIn("BEAT_MOVE", [a["kind"] for a in plan["assignments"]])


# ------------------------------------------------------------------------- AGENT_WIRE_VOICE_PLAN U3 (planner) ---

import newsroom.social_desk as desk  # noqa: E402
from newsroom.social_desk import (MIX_KINDS, SEASON_CALL_WEEKS, TRADE_DEADLINE_WEEK, load_desk_config,  # noqa: E402
                                  load_league_topics, plan_draft_position, plan_live_moments, plan_picks,
                                  plan_quarter_updates, plan_replies, plan_season_calls, plan_trade_ideas, week_mix,
                                  week_signals)


def script_for(ctx, g):
    """A small game script in the engine's shape (§2.14) for a recap game."""
    a, h = ctx["teams"][g["away_team_id"]]["abbr"], ctx["teams"][g["home_team_id"]]["abbr"]
    hs, as_ = g["home_score"], g["away_score"]
    return {
        "quarter_scores": {a: [0, 7, 0, as_ - 7], h: [7, 0, 3, hs - 10]},
        "scoring": [
            {"period": "Q1", "clock": "8:00", "team": h, "play": f"{h} 12-yard touchdown run", "points": 7,
             "tags": ["opening score"], "score": f"{h} 7-0", "score_after": {a: 0, h: 7}},
            {"period": "Q2", "clock": "1:10", "team": a, "play": f"{a} 40-yard touchdown catch", "points": 7,
             "tags": ["tying"], "score": "7-7", "score_after": {a: 7, h: 7}},
            {"period": "Q3", "clock": "5:00", "team": h, "play": f"{h} 31-yard field goal", "points": 3,
             "tags": ["go-ahead", "lead for good"], "score": f"{h} 10-7", "score_after": {a: 7, h: 10}},
        ],
        "key_moments": [{"period": "Q4", "clock": "2:00", "team": a, "type": "takeaway",
                         "text": f"{a} intercepted at midfield"}],
        "adjustments": [], "storyline": f"{h} held on", "halftime": f"{a} 7, {h} 7",
    }


def with_scripts(ctx):
    ctx["game_scripts"] = {g["id"]: script_for(ctx, g) for g in ctx["recap_games"]}
    return ctx


def add_national(ctx, *archs):
    for arch in archs:
        ctx["accounts"].append({"agent_id": arch.lower(), "archetype": arch, "team_id": None,
                                "handle": f"@{arch.lower()}", "display_name": "x"})
    return ctx


class WeekMixTests(unittest.TestCase):
    def test_total_stays_in_range_and_matches_the_formula(self):
        cfg = load_desk_config()["mix_total"]
        for w, kw in ((9, {}), (1, {"played_weeks": []}), (12, {}), (5, {})):
            ctx = league(week=w, **kw)
            mix = week_mix(ctx, "s")
            self.assertTrue(80 <= sum(mix.values()) <= 130, (w, mix))
            sig = week_signals(ctx)
            expect = max(cfg["min"], min(cfg["max"], cfg["base"] + cfg["tier1"] * sig["tier1"] + cfg["tier2"] * sig["tier2"]
                                         + cfg["trade"] * sig["trades"] + cfg["one_score"] * sig["one_score"]
                                         + cfg["playoff"] * sig["playoff"]))
            self.assertEqual(sum(mix.values()), expect, w)

    def test_deterministic_per_seed_and_jittered_across_seeds(self):
        ctx = league(week=12)
        self.assertEqual(week_mix(ctx, "a"), week_mix(ctx, "a"))
        self.assertTrue(any(week_mix(ctx, s) != week_mix(ctx, "a") for s in ("b", "c", "d", "e")))

    def quiet(self, week=5):
        """No buzz games, no storylines (too early for runs and streaks), no one-score games."""
        ctx = league(week=week)
        for l in ctx["player_lines"]:
            l["fantasy_points"] = min(l["fantasy_points"], 30.0)
        for g in ctx["recap_games"]:                       # no one-score games either
            g["home_score"], g["away_score"] = 30, 10
        return ctx

    def test_buzz_and_trades_grow_the_week(self):
        ctx = self.quiet()
        base = sum(week_mix(ctx, "s").values())
        self.assertEqual(base, 80)
        self.assertEqual(week_signals(ctx)["tier1"] + week_signals(ctx)["tier2"], 0)
        star = next(l for l in ctx["player_lines"] if l["week"] == 4 and l["team_id"] == 20 and l["position"] == "WR")
        star.update(receptions=12, rec_yards=212, rec_tds=3, fantasy_points=57.2)     # one tier-2 game
        buzz_mix = week_mix(ctx, "s")
        self.assertGreater(sum(buzz_mix.values()), base)
        self.assertGreaterEqual(buzz_mix["PERFORMANCE"], 4)                          # its posts are a floor
        ctx = self.quiet()
        ctx["trades"] = [{"id": i, "week": 9, "teams": [i, i + 1], "line": f"trade {i}", "money": [], "players": [],
                          "gm_said": {}} for i in (1, 3)]
        traded = week_mix(ctx, "s")
        self.assertEqual(sum(traded.values()), base + 2 * load_desk_config()["mix_total"]["trade"])
        self.assertEqual(traded["TRADE_NEWS"], 2)
        self.assertEqual(traded["TRADE_REACTION"], 4)

    def test_floors_and_ceilings_hold(self):
        limits = load_desk_config()["mix_limits"]
        for w in (5, 9, 12, 15):
            ctx = with_scripts(league(week=w))
            for seed in ("x", "y"):
                mix = week_mix(ctx, seed)
                for k in MIX_KINDS:
                    if k in ("PERFORMANCE", "PREVIEW", "PLAYER"):    # spill kinds may pass their ceiling
                        continue
                    self.assertLessEqual(mix.get(k, 0), limits[k][1], (w, k, mix))
                self.assertTrue(limits["PICKS"][0] <= mix["PICKS"] <= limits["PICKS"][1])
                self.assertTrue(limits["REPLY"][0] <= mix["REPLY"] <= limits["REPLY"][1])
                self.assertGreaterEqual(mix.get("LIVE_MOMENT", 0), limits["LIVE_MOMENT"][0])
                self.assertEqual(mix["REACTION"], 32)                 # event-driven, inside the total

    def test_kinds_only_when_they_apply(self):
        mix = week_mix(league(week=1, played_weeks=[]), "s")
        for k in ("PERFORMANCE", "REACTION", "LIVE_MOMENT", "DRAFT_POSITION", "STANDINGS"):
            self.assertNotIn(k, mix)
        self.assertIn("SEASON_CALL", mix)
        self.assertNotIn("SEASON_CALL", week_mix(league(week=12), "s"))
        self.assertNotIn("LIVE_MOMENT", week_mix(league(week=12), "s"))    # no scripts, no live posts

    def test_new_kinds_have_kind_factors(self):
        factors = load_desk_config()["kind_factor"]
        for k in ("PICKS", "HOT_TAKE", "AWARD_RACE", "POWER_TAKE", "QUESTION", "SEASON_CALL", "LIVE_MOMENT",
                  "QUARTER_UPDATE", "TRADE_IDEA", "DRAFT_POSITION"):
            self.assertIn(k, factors)
            self.assertIn(k, desk.WINDOWS)


class OldBucketsGoneTests(unittest.TestCase):
    def test_fixed_buckets_and_angle_lists_are_removed(self):
        for name in ("BUCKET_SIZES", "TRIM_ORDER", "TARGET_POSTS", "FAN_ANGLES", "BANDWAGON_ANGLES", "BEAT_ANGLES",
                     "PREVIEW_ANGLES", "REPLY_STANCES", "REPLY_RANGE"):
            self.assertFalse(hasattr(desk, name), name)

    def test_every_assignment_carries_the_new_fields(self):
        ctx = with_scripts(league(week=9))
        plan = plan_social_week(ctx)
        for a in plan["assignments"]:
            for k in ("focus", "pick_games", "subjects", "topic_id"):
                self.assertIn(k, a)
            for s in a["subjects"]:
                self.assertEqual(set(s), {"type", "id"})
        fans = [a for a in by_kind(plan)["REACTION"]]
        self.assertTrue(all(a["angle"] is None for a in fans))          # angle is only an optional hint now
        self.assertTrue(all(len(a["focus"]) == 1 for a in fans))
        self.assertTrue(all("records_after_game" not in a["facts"] for a in fans))
        self.assertTrue(all("result" in a["facts"] for a in fans))       # the score stays as background
        g = ctx["recap_games"][0]
        two = [a for a in fans if a["subject"]["id"] == g["id"]]
        self.assertEqual(len(two), 2)
        self.assertTrue(all(a["subjects"] for a in plan["assignments"] if a["subject"]["type"] == "game"))
        wake = plan_team_wakeup(ctx, 1)
        self.assertTrue(all("focus" in a for a in wake["assignments"]))
        self.assertFalse([a for a in wake["assignments"] if a["kind"] == "BEAT" and a["angle"]])


class PicksAndCallsTests(unittest.TestCase):
    def test_plan_picks_assigns_valid_spread_cards(self):
        ctx = league(week=9)
        W = Week(ctx)
        acc = Accounts(ctx["accounts"], seed="p")
        picks = plan_picks(ctx, acc, 14, W)
        self.assertEqual(len(picks), 14)
        slate = {g["id"]: g for g in ctx["preview_games"]}
        firsts = set()
        for a in picks:
            self.assertEqual(a["kind"], "PICKS")
            self.assertTrue(1 <= len(a["pick_games"]) <= desk.PICK_GAMES_MAX)
            for c in a["pick_games"]:
                self.assertIn(c["game_id"], slate)
                g = slate[c["game_id"]]
                self.assertEqual((c["away_id"], c["home_id"]), (g["away_team_id"], g["home_team_id"]))
                self.assertEqual(c["game"], f"T{g['away_team_id']:02d} @ T{g['home_team_id']:02d}")
            self.assertEqual(len({c["game_id"] for c in a["pick_games"]}), len(a["pick_games"]))
            self.assertNotIn("score", json.dumps(a["facts"]).lower().replace("a score if you like", ""))
            if a["archetype"] == "DIE_HARD_FAN":
                own = a["pick_games"][0]
                self.assertIn(a["team_id"], (own["away_id"], own["home_id"]))   # die-hards pick their own game
            firsts.add(a["pick_games"][0]["game_id"])
        self.assertGreater(len(firsts), 3)                                       # spread across the slate
        roles = collections.Counter(acc.role[a["agent_id"]] for a in picks)
        self.assertGreaterEqual(roles["pundit"], 5)
        self.assertGreaterEqual(roles["fan"], 3)

    def test_least_used_writers_pick_first(self):
        ctx = league(week=9)
        ctx["pick_history"] = {p.lower(): 5 for p in PUNDITS[:6]}
        picks = plan_picks(ctx, Accounts(ctx["accounts"], seed="p"), 10)
        chosen = {a["agent_id"] for a in picks}
        self.assertFalse(chosen & set(ctx["pick_history"]))

    def test_week_plan_has_10_to_16_pickers(self):
        for w in (3, 9, 12):
            n = len(by_kind(plan_social_week(league(week=w)))["PICKS"])
            self.assertTrue(10 <= n <= 16, (w, n))

    def test_season_calls_only_in_call_weeks(self):
        self.assertEqual(set(SEASON_CALL_WEEKS), {1, 9, TRADE_DEADLINE_WEEK})
        for w, kw in ((1, {"played_weeks": []}), (9, {}), (TRADE_DEADLINE_WEEK, {})):
            calls = by_kind(plan_social_week(league(week=w, **kw)))["SEASON_CALL"]
            self.assertTrue(6 <= len(calls) <= 10, (w, len(calls)))
            self.assertTrue(all(len(a["call_types"]) == 2 and a["focus"] for a in calls))
            self.assertTrue(all(a["archetype"] not in ("DIE_HARD_FAN", "LOCAL_BEAT_REPORTER") for a in calls))
        self.assertFalse(by_kind(plan_social_week(league(week=12)))["SEASON_CALL"])
        ctx = league(week=12)
        self.assertEqual(plan_season_calls(ctx, Accounts(ctx["accounts"], seed="c"), 8), [])

    def test_season_call_candidates_resolve(self):
        """A model-named subject on a SEASON_CALL post resolves and stores (candidates in the assignment's facts)."""
        from newsroom.social_writer import parse_post_json
        ctx = league(week=9)
        ctx["coaches"] = [{"id": 77, "name": "Coach Seven", "team_id": 7}]
        a = by_kind(plan_social_week(ctx))["SEASON_CALL"][0]
        cand = a["facts"]["candidates"]
        self.assertIn({"type": "team", "id": 5, "name": "City5 Team5"}, cand)
        self.assertTrue(any(c["type"] == "player" for c in cand))
        player = next(c for c in cand if c["type"] == "player")

        def resolve(call_type, subject):
            raw = json.dumps({"text": f"{call_type}: {subject}", "about": [], "picks": [],
                              "calls": [{"call_type": call_type, "subject": subject, "detail": "x"}]})
            return parse_post_json(raw, a)["calls"][0]

        self.assertEqual((resolve("MVP", player["name"])["subject_type"], resolve("MVP", player["name"])["subject_id"]),
                         ("player", player["id"]))
        self.assertEqual((resolve("SUPER_BOWL", "Team5")["subject_type"], resolve("SUPER_BOWL", "Team5")["subject_id"]),
                         ("team", 5))
        self.assertEqual((resolve("COACH_FIRED", "Coach Seven")["subject_type"],
                          resolve("COACH_FIRED", "Coach Seven")["subject_id"]), ("coach", 77))


class LiveAndFanKindsTests(unittest.TestCase):
    def test_live_moments_know_only_the_score_at_the_time(self):
        ctx = with_scripts(league(week=9))
        W = Week(ctx)
        live = plan_live_moments(ctx, Accounts(ctx["accounts"], seed="l"), 6, W)
        self.assertEqual(len(live), 6)
        for a in live:
            g = next(g for g in ctx["recap_games"] if g["id"] == a["live"]["game_id"])
            self.assertNotIn(W.game_label(g), json.dumps(a["facts"]))          # no final score
            self.assertIn(a["live"]["period"], ("Q1", "Q2", "Q3", "Q4"))
            self.assertEqual(len(a["focus"]), 1)
            if a["facts"]["when"].startswith("Q1"):
                self.assertTrue(a["facts"]["score_at_the_time"].endswith("7") or " 7" in a["facts"]["score_at_the_time"])
        self.assertTrue({"DIE_HARD_FAN"} & {a["archetype"] for a in live})
        self.assertTrue(set(PUNDITS) & {a["archetype"] for a in live})

    def test_quarter_updates_come_from_beat_writers(self):
        ctx = with_scripts(league(week=9))
        W = Week(ctx)
        ups = plan_quarter_updates(ctx, Accounts(ctx["accounts"], seed="q"), 4, W)
        self.assertEqual(len(ups), 4)
        for a in ups:
            self.assertEqual(a["archetype"], "LOCAL_BEAT_REPORTER")
            g = next(g for g in ctx["recap_games"] if g["id"] == a["live"]["game_id"])
            self.assertIn(a["team_id"], (g["home_team_id"], g["away_team_id"]))
            self.assertIn(a["facts"]["end_of"], desk.QUARTER_NAMES.values())
            self.assertNotIn(W.game_label(g), json.dumps(a["facts"]))
        plan = plan_social_week(ctx)
        self.assertTrue(by_kind(plan)["LIVE_MOMENT"])
        self.assertTrue(by_kind(plan)["QUARTER_UPDATE"])

    def test_trade_ideas_and_draft_position(self):
        ctx = league(week=12)
        ctx["team_needs"] = {t: ["CB", "OT"] for t in range(1, 33)}
        W = Week(ctx)
        acc = Accounts(ctx["accounts"], seed="t")
        ideas = plan_trade_ideas(ctx, acc, 4, W)
        self.assertEqual(len(ideas), 4)
        self.assertTrue(all(a["facts"]["biggest_needs"] == ["CB", "OT"] and "$" not in json.dumps(a["facts"]) for a in ideas))
        self.assertIn("DIE_HARD_FAN", {a["archetype"] for a in ideas})
        dp = plan_draft_position(ctx, acc, 3, W)
        self.assertTrue(dp)
        losers = {W.winner_loser(g)[1] for g in ctx["recap_games"]}
        for a in dp:
            self.assertEqual(a["archetype"], "DIE_HARD_FAN")
            self.assertIn(a["team_id"], losers)
            self.assertIn("if the season ended today", a["focus"][0])

    def test_aggregator_and_stats_desk_join_the_mix(self):
        ctx = add_national(league(week=9), "AGGREGATOR", "STATS_DESK")
        ctx["trades"] = [{"id": 1, "week": 8, "teams": [1, 2], "line": "Team1 trade Team2", "money": [], "players": [],
                          "gm_said": {}}]
        add_national(ctx, "SCHEFTER_TWEET", "RAPOPORT")
        plan = plan_social_week(ctx)
        agg = [a for a in plan["assignments"] if a["archetype"] == "AGGREGATOR"]
        stats = [a for a in plan["assignments"] if a["archetype"] == "STATS_DESK"]
        self.assertIn("TRADE_NEWS", {a["kind"] for a in agg})
        self.assertIn("PERFORMANCE", {a["kind"] for a in agg})
        self.assertIn("PERFORMANCE", {a["kind"] for a in stats})
        self.assertNotIn("AGGREGATOR", {a["archetype"] for a in by_kind(plan)["PREVIEW"]})   # never a random pundit

    def test_quote_replies(self):
        ctx = add_national(league(week=9), "SCHEFTER_TWEET", "RAPOPORT")
        ctx["trades"] = [{"id": 1, "week": 8, "teams": [1, 2], "line": "Team1 trade Team2", "money": [], "players": [],
                          "gm_said": {}}]
        plan = plan_social_week(ctx)
        posts = []
        first = [a for a in plan["assignments"] if a["kind"] == "TRADE_NEWS"] + \
            [a for a in plan["assignments"] if a["kind"] not in ("REPLY", "TRADE_NEWS") and a["agent_id"]]
        for i, a in enumerate(first):
            posts.append({"id": 1000 + i, "assignment": a, "text": f"post {i}", "likes": 10_000 - i,
                          "agent_id": a["agent_id"], "handle": a["handle"], "display_name": a["handle"]})
        replies = plan_replies(ctx, plan, posts)
        self.assertTrue(all("quote" in r and "stance" not in r for r in replies))
        on_insider = [r for r in replies if r["parent"]["id"] == 1000]
        self.assertTrue(on_insider and all(r["quote"] for r in on_insider))
        self.assertEqual(on_insider[0]["archetype"], "LOCAL_BEAT_REPORTER")          # a beat writer quotes the insider
        self.assertIn(on_insider[0]["team_id"], (1, 2))
        self.assertTrue(any(not r["quote"] for r in replies))
        self.assertEqual(len(replies), plan["mix"]["REPLY"])


class TopicPostTests(unittest.TestCase):
    def test_topic_posts_carry_topic_and_subjects(self):
        plan = plan_social_week(league(week=12))
        topical = [a for a in plan["assignments"] if a["kind"] in ("HOT_TAKE", "AWARD_RACE", "POWER_TAKE", "QUESTION")]
        self.assertTrue(topical)
        for a in topical:
            self.assertTrue(a["topic_id"])
            self.assertTrue(a["focus"])
            self.assertEqual(a["subject"]["id"], a["topic_id"])
        self.assertIn("mvp_race:2035:12", {a["topic_id"] for a in topical})


class RelationshipAngleTests(unittest.TestCase):
    def test_a_strong_relationship_becomes_the_assignment_angle(self):
        from newsroom.social_desk import _relationship_line
        ctx = league(week=9)
        line = _relationship_line("team", "Team1", 0.8)
        ctx["strong_relationships"] = {("fan_1_0", "team", "1"): line}
        plan = plan_social_week(ctx)
        on_team = next(a for a in plan["assignments"] if a["agent_id"] == "fan_1_0"
                       and {"type": "team", "id": 1} in a["subjects"])
        self.assertEqual(on_team["angle"], line)
        self.assertTrue(on_team["relationship_angle"])

    def test_relationship_line_reads_plainly_both_ways(self):
        from newsroom.social_desk import _relationship_line
        self.assertIn("believer", _relationship_line("player", "Jalen Hurts", 0.6))
        self.assertIn("can't stand", _relationship_line("team", "Cowboys", -0.6))
        self.assertIn("all in", _relationship_line("team", "Bills", 0.7))


class FakeCursor:
    """Answers the planner's tagged queries (/* topics:x */, /* desk:x */) from canned rows; a tag without rows
    raises like a missing table."""

    def __init__(self, data, missing=()):
        self.data, self.missing, self.rows, self.log = data, set(missing), [], []

    def execute(self, sql, params=None):
        self.log.append((sql, params))
        if sql.split()[0] in ("SAVEPOINT", "ROLLBACK", "RELEASE"):
            return
        m = re.search(r"/\* (\w+:\w+) \*/", sql)
        tag = m.group(1) if m else None
        if tag is None or tag in self.missing or tag not in self.data:
            raise RuntimeError(f'relation for "{tag}" does not exist')
        self.rows = list(self.data[tag])

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.rows[0] if self.rows else None


def topic_data(week=10, season=2036):
    ctx = league(season=season, week=week + 1)                   # games and lines through Week N (inclusive)
    teams = [(t["id"], t["name"], t["city"], t["abbr"], t["conference"], t["division"]) for t in ctx["teams"].values()]
    games = [(g["id"], g["week"], g["home_team_id"], g["away_team_id"], g["home_score"], g["away_score"], g["status"],
              g["game_time"], g["game_type"], g["excitement_index"], g["projected_excitement"]) for g in ctx["games"]]
    game_types = {g["id"]: g["game_type"] for g in ctx["games"]}
    cols = ("week", "game_type", "game_id", "team_id", "position", "short_name", "name", "player_id", "popularity",
            "completions", "pass_attempts", "pass_yards", "pass_tds", "interceptions", "rush_attempts", "rush_yards",
            "rush_tds", "receptions", "rec_yards", "rec_tds", "fantasy_points")
    lines = []
    for l in ctx["player_lines"]:
        if l["week"] == week and l["team_id"] == 9 and l["position"] == "QB":
            l = {**l, "pass_yards": 9000, "pass_tds": 40}          # Week N: must never count
        lines.append(tuple({**l, "game_type": game_types[l["game_id"]]}[c] for c in cols))
    return {
        "desk:teams": teams, "desk:games": games, "desk:player_lines": lines,
        "topics:power": [(week - 1, 1, 5, 2, "7-2"), (week - 1, 2, 6, -4, "7-2"), (week, 1, 7, 9, "9-1")],
        "topics:coty": [(1, 3, "Coach Three", ["undefeated"], 33)],
        "topics:hot_seat": [(season - 1, 11, 111, "Shaky Coach", 0.9, False, "BLACK_MONDAY", None, None, None),
                            (season, 12, 112, "Fired Coach", 1.4, True, "BLACK_MONDAY", None, None, None),
                            (season, 13, 113, "Mid Coach", 1.5, True, "MIDSEASON", "8", "1", "7")],
        # the mid-season row's decision week: the team reached its 8 games by Week 9 (M-4206 F2)
        "topics:midseason_week": [(9,)],
        "topics:playoff_exit_weeks": [],
        "topics:contract_year": [(501, "Walk Year", "WR", 4)],
        "topics:rookies": [(601, "Rookie Late", "HB", 8, week, 1, 0, 0, 500, 0, 3)],
        "topics:injuries": [(week - 1, 2, 701, "Hurt Star", "QB", "6 weeks", "Knee", False),
                            (week, 3, 702, "Future Hurt", "QB", "8 weeks", "Ankle", True)],
    }


class SeasonTotalsTests(unittest.TestCase):
    """M-4175 defect 2: a season total is a regular-season total, so a playoff game's line never inflates the
    leaderboards, records and paces that every season topic cites."""

    def test_playoff_lines_do_not_count_toward_the_season_totals(self):
        ctx = league(week=21, playoff={19: [(17, 1, "COMPLETED")], 20: [(1, 2, "COMPLETED")]})
        kinds = {g["id"]: g["game_type"] for g in ctx["games"]}
        for l in ctx["player_lines"]:
            l["game_type"] = kinds[l["game_id"]]
        W = Week(ctx)
        qb = W.season_totals[(10, 1, "QB")]                  # Team 1's QB, 250 passing yards a game
        self.assertEqual(qb["games"], 18)                    # his 18 regular-season games, not 20
        self.assertEqual(qb["pass_yards"], 4500)             # 18 x 250; the two playoff lines added 500 before the fix
        self.assertTrue([l for l in W.recap_lines if l["game_type"] != "REGULAR_SEASON"],
                        "the playoff game still recaps its own week's lines")
        yds = [f for t in week_topics(W) for f in t["focus"] if "pass yds" in f]
        self.assertTrue(yds)
        self.assertFalse([f for f in yds if "5,000" in f or "6,000" in f], f"no playoff-inflated total: {yds}")


class LeagueTopicTests(unittest.TestCase):
    def test_topics_use_only_data_before_week_n(self):
        week = 10
        topics = load_league_topics(FakeCursor(topic_data(week)), 2036, week)
        ids = {t["topic_id"] for t in topics}
        text = json.dumps(topics)
        for t in topics:
            self.assertEqual(set(t), {"topic_id", "kind_hint", "label", "subjects", "focus", "heat"})
        self.assertNotIn("9,000", text)                         # Week N's line never counts
        self.assertNotIn("Future Hurt", text)                   # Week N's injury report never counts
        top = next(t for t in topics if t["topic_id"].startswith("power_top"))
        self.assertEqual(top["subjects"], [{"type": "team", "id": 5}])        # Week N-1's ranking, not Week N's
        self.assertIn("power_move:6:2036:9", ids)
        # no week on the Black Monday rows here, so it is not post-season news yet; the MIDSEASON row IS dated
        # (its decision week is 9, so Week 10 is its one news week — M-4206 F2)
        self.assertNotIn("coaches_fired:2036", ids)
        self.assertIn("coaches_fired_midseason:2036:10", ids)
        self.assertIn("hot_seat:2036:10", ids)                  # last season's survivor
        self.assertIn("contract_year:2036:10", ids)
        self.assertFalse([i for i in ids if i.startswith("roy_race")])          # its latest game is Week N
        self.assertIn("injury:701:2036:9", ids)
        self.assertIn("mvp_race:2036:10", ids)
        self.assertEqual(topics, sorted(topics, key=lambda t: -t["heat"]))
        cur = FakeCursor(topic_data(week))
        load_league_topics(cur, 2036, week)
        for sql, params in cur.log:
            if "week <" in sql and params:
                self.assertIn(week, params)

    def test_after_the_regular_season_coty_and_firings_join(self):
        topics = load_league_topics(FakeCursor(topic_data(19)), 2036, 19)
        ids = {t["topic_id"] for t in topics}
        self.assertIn("coty_race:2036", ids)
        self.assertIn("coaches_fired:2036", ids)
        coty = next(t for t in topics if t["topic_id"] == "coty_race:2036")
        self.assertNotIn("score", json.dumps(coty).lower())

    def test_black_monday_firings_are_week_19_news_only(self):
        """M-4175 defect 3: the Week 18 run's firings belong to the Week 19 slate, not to every later playoff week
        (the 2026 Week 22 slate posted three-week-old Black Monday firings as news)."""
        for week in (20, 21, 22, 23, 24):
            ids = {t["topic_id"] for t in load_league_topics(FakeCursor(topic_data(week)), 2036, week)}
            self.assertFalse([i for i in ids if i.startswith("coaches_fired")],
                             f"no firing news in the Week {week} slate")

    def test_a_playoff_exit_firing_is_news_the_week_after_that_game(self):
        """A coach fired after his team's playoff exit is news once, the week after the loss (`PLAYOFF_EXIT`)."""
        def data(week):
            d = topic_data(week)
            d["topics:hot_seat"] = [(2036, 12, 112, "Exit Coach", 1.4, True, "PLAYOFF_EXIT",
                                     None, None, None)]
            d["topics:playoff_exit_weeks"] = [(12, 20)]           # team 12's last playoff game was Week 20
            return d
        at_news_week = load_league_topics(FakeCursor(data(21)), 2036, 21)
        topic = next(t for t in at_news_week if t["topic_id"].startswith("coaches_fired_exits"))
        self.assertEqual(topic["label"], "Coaches fired")
        self.assertEqual(topic["subjects"], [{"type": "coach", "id": 112}])
        for week in (20, 22):
            ids = {t["topic_id"] for t in load_league_topics(FakeCursor(data(week)), 2036, week)}
            self.assertFalse([i for i in ids if i.startswith("coaches_fired")],
                             f"the exit firing is stale by Week {week}")

    def test_a_super_bowl_losers_exit_firing_is_clamped_to_the_last_publication_week(self):
        """M-4206 F3: the Super Bowl loser's last game is Week 23, so its firing would be Week 24 news and there is
        no Week 24 slate; the window clamps to the last publication week instead of dropping the firing for ever."""
        d = topic_data(23)
        d["topics:hot_seat"] = [(2036, 12, 112, "SB Loser Coach", 1.4, True, "PLAYOFF_EXIT", None, None, None)]
        d["topics:playoff_exit_weeks"] = [(12, 23)]               # its last playoff game was the Super Bowl
        topics = load_league_topics(FakeCursor(d), 2036, 23)
        topic = next(t for t in topics if t["topic_id"].startswith("coaches_fired_exits"))
        self.assertIn("SB Loser Coach fired by the City12 Team12 after its playoff exit", topic["focus"][0])
        ids = {t["topic_id"] for t in load_league_topics(FakeCursor(topic_data(22)), 2036, 22)}
        self.assertFalse([i for i in ids if i.startswith("coaches_fired_exits")])

    def test_a_midseason_firing_is_news_the_week_after_its_decision_week(self):
        """M-4206 F2: a `MIDSEASON` firing has no week on its row, so its decision week comes from the record it was
        fired on (`inputs.games`, the first week the team had played that many); it is news the week after."""
        for week in (9, 11, 12, 19, 20):
            ids = {t["topic_id"] for t in load_league_topics(FakeCursor(topic_data(week)), 2036, week)}
            self.assertFalse([i for i in ids if i.startswith("coaches_fired_midseason")],
                             f"the mid-season firing is not Week {week} news")
        topics = load_league_topics(FakeCursor(topic_data(10)), 2036, 10)
        topic = next(t for t in topics if t["topic_id"] == "coaches_fired_midseason:2036:10")
        self.assertEqual(topic["label"], "Coaches fired")
        self.assertEqual(topic["subjects"], [{"type": "coach", "id": 113}])
        self.assertIn("Mid Coach fired by the City13 Team13 mid-season after a 1-7 start", topic["focus"][0])

    def test_missing_tables_mean_no_topics_of_that_type(self):
        data = topic_data(10)
        topics = load_league_topics(FakeCursor(data, missing=("topics:power", "topics:hot_seat")), 2036, 10)
        ids = {t["topic_id"] for t in topics}
        self.assertFalse([i for i in ids if i.startswith(("power_", "hot_seat"))])
        self.assertIn("contract_year:2036:10", ids)
        self.assertEqual(load_league_topics(FakeCursor({}), 2036, 10), [])


class MidseasonWeekTests(unittest.TestCase):
    def test_decision_week_is_the_first_week_the_team_reached_the_record(self):
        """M-4206 F2: the row stores the record he was fired on; the plan asks which week the team first had that
        many completed games, one team at a time, on regular-season games only."""
        from newsroom.social_desk import _midseason_weeks
        weeks = {(1, 8): 9, (2, 10): 12}

        class Cur:
            def __init__(self):
                self.calls, self.params = 0, None

            def execute(self, sql, params=None):
                self.calls += 1
                self.params = params
                assert "COALESCE(game_type, 'REGULAR_SEASON') = 'REGULAR_SEASON'" in sql

            def fetchone(self):
                return (weeks[(self.params[1], self.params[3])],)

        cur = Cur()
        self.assertEqual(_midseason_weeks(cur, 2036, {1: 8, 2: 10}), {1: 9, 2: 12})
        self.assertEqual(cur.calls, 2)
        self.assertEqual(_midseason_weeks(Cur(), 2036, {3: 0}), {3: None})


class TopicSQLTests(unittest.TestCase):
    def test_the_rookie_topic_uses_the_shared_season_aware_rule(self):
        """M-4206 F4: `years_of_experience = 0` named parked draftees instead of the real rookies; the query now
        carries engines/rookie_rule.py's rule and its next-season join."""
        from engines import rookie_rule
        cur = FakeCursor(topic_data(10))
        load_league_topics(cur, 2036, 10)
        (sql, _params), = [(s, p) for s, p in cur.log if "topics:rookies" in s]
        flat = " ".join(sql.split())
        self.assertIn(rookie_rule.rookie_sql(cur="pse", nxt="pse_next", ply="p"), flat)
        self.assertIn(rookie_rule.rookie_join_sql(cur="pse", nxt="pse_next"), flat)
        # the raw exp-0 test exists only inside the fragment's parked-draftee guard (M-4245 NEW-M1)
        self.assertIn(rookie_rule.LEGACY_ROOKIE_SQL.format(cur="pse", nxt="pse_next"), flat)

    def test_a_null_game_type_is_read_as_regular_season_in_the_player_lines(self):
        """M-4206 F5: `games.game_type` is nullable, so the player-line query COALESCEs it instead of dropping the
        line from every season total."""
        cur = FakeCursor(topic_data(10))
        load_league_topics(cur, 2036, 10)
        (sql, _params), = [(s, p) for s, p in cur.log if "desk:player_lines" in s]
        self.assertIn("COALESCE(g.game_type, 'REGULAR_SEASON') AS game_type", " ".join(sql.split()))


class SeasonTotalsNullGameTypeTests(unittest.TestCase):
    def test_a_null_game_type_counts_as_regular_season(self):
        """M-4206 F5: a NULL game_type must not drop a line from the season totals (the SQL COALESCEs it; the
        reader treats a missing or NULL value as regular season too)."""
        ctx = league(week=10)
        for l in ctx["player_lines"]:
            l["game_type"] = None
        W = Week(ctx)
        self.assertEqual(W.season_totals[(10, 1, "QB")]["games"], 9)
        self.assertEqual(W.season_totals[(10, 1, "QB")]["pass_yards"], 9 * 250)


# --------------------------------------------------------------- trade leaks (commit 8376564, kept by U3) ---
class FakeTradeCursor:
    """Answers every query with the same team rows; load_trades' other reads are patched."""

    def __init__(self, team_rows):
        self.team_rows, self.sql = team_rows, []

    def execute(self, q, params=None):
        self.sql.append(" ".join(q.split()))

    def fetchall(self):
        return self.team_rows


def trade_leak(rid, week, stage="CLOSE", insider="SCHEFTER_TWEET", named=True):
    """A trade_rumors leak row as fetch_rumors passes it through (source LEAK)."""
    return {"rumor_id": f"leak:{rid}", "week": week, "teams": ["NYJ", "NE"], "source": "LEAK", "stage": stage,
            "insider_key": insider, "outcome": "stalled" if stage == "STALLED" else "open",
            "named": [{"player_id": 7, "name": "Tre Reyes", "position": "CB"}] if named else [],
            "assets": [{"type": "PLAYER", "position": "CB", "from": "NE", "to": "NYJ"}]}


class LeakRoutingTests(unittest.TestCase):
    """Leaks on the Agent Wire (TRADE_LEAKS_PLAN U6): the insider who got it first, then everyone else."""

    def load(self, week, fresh, older):
        from newsroom.social_desk import load_trades

        def fake(cur, season, w):
            return [], {week: fresh, week - 1: older}.get(w, [])

        with mock.patch("newsroom.db_tools.new_week_trades", side_effect=fake), \
                mock.patch("newsroom.db_tools._team_names", return_value={"NYJ": "Jets", "NE": "Patriots"}):
            return load_trades(FakeTradeCursor([("NYJ", 3), ("NE", 4)]), 2035, week)

    def test_a_fresh_leak_is_insider_first_and_older_leaks_are_open(self):
        _, rumors = self.load(8, [trade_leak(7, 7)], [trade_leak(6, 6)])
        self.assertEqual([(r["id"], r["fresh"], r["insider_key"]) for r in rumors],
                         [("leak:7", True, "SCHEFTER_TWEET"), ("leak:6", False, "SCHEFTER_TWEET")])
        self.assertIn("per a source, the Jets and the Patriots have talked about CB Tre Reyes; talks are close",
                      rumors[0]["line"])
        self.assertEqual([r["teams"] for r in rumors], [[3, 4], [3, 4]])

    def test_older_leak_seen_this_edition_is_not_duplicated(self):
        _, rumors = self.load(8, [trade_leak(7, 7)], [trade_leak(7, 7)])
        self.assertEqual([r["id"] for r in rumors], ["leak:7"])          # de-duplicated by rumor_id

    def test_planner_gives_a_fresh_leak_to_its_insider(self):
        from newsroom.social_desk import plan_social_week
        ctx = moves_league([])
        ctx["rumors"] = [{"id": "leak:7", "week": 8, "teams": [3, 4], "line": "per a source ...",
                          "outcome": "open", "source": "LEAK", "insider_key": "SCHEFTER_TWEET", "fresh": True,
                          "named": [{"player_id": 1, "name": "Tre Reyes", "position": "CB"}]}]
        rumors = by_kind(plan_social_week(ctx))["TRADE_RUMOR"]
        self.assertEqual([a["archetype"] for a in rumors], ["SCHEFTER_TWEET"])
        self.assertIn("A player the leak names may be named", rumors[0]["facts"]["grounding"])

    def test_a_named_leak_and_an_unnamed_rumor_ground_differently(self):
        from newsroom.social_desk import Week
        W = Week(moves_league([]))
        named = W.rumor_facts({"teams": [3, 4], "line": "x", "named": [{"name": "Tre Reyes"}]})
        unnamed = W.rumor_facts({"teams": [3, 4], "line": "x"})
        self.assertIn("may be named", named["grounding"])
        self.assertIn("Never name a player", unnamed["grounding"])

    def test_the_two_rumor_cap_still_applies(self):
        from newsroom.social_desk import TRADE_RUMOR_MAX, plan_social_week
        ctx = moves_league([])
        ctx["rumors"] = [{"id": f"leak:{i}", "week": 8, "teams": [3, 4], "line": "per a source ...",
                          "outcome": "open", "source": "LEAK", "insider_key": "SCHEFTER_TWEET", "fresh": True}
                         for i in range(3)]
        self.assertEqual(len(by_kind(plan_social_week(ctx))["TRADE_RUMOR"]), TRADE_RUMOR_MAX)


def test_preseason_award_calls_have_player_candidates():
    """B10 (chunk 8): at Week 1 there are no season totals, so MVP/OPOY/DPOY/ROY calls could name nobody and every
    preseason award call was dropped. They resolve against last season's roster."""
    ctx = league(week=1, played_weeks=[])
    ctx["season_totals"] = {}
    ctx["award_candidates"] = [{"id": 9001, "name": "Vet Star"}, {"id": 9002, "name": "Other Star"}]
    ctx["coaches"] = []
    a = by_kind(plan_social_week(ctx))["SEASON_CALL"][0]
    players = [c for c in a["facts"]["candidates"] if c["type"] == "player"]
    assert {"type": "player", "id": 9001, "name": "Vet Star"} in players


def test_preseason_award_candidates_come_from_last_seasons_roster():
    """Chunk 8 B10 (M-0125): the query used TOP_PLAYERS, which social_desk never imported — a swallowed NameError
    left the candidate list empty on every preseason edition."""
    from newsroom import social_desk as sd

    class Cur:
        def __init__(self):
            self.params = None

        def execute(self, sql, params=()):
            self.params = params

        def fetchall(self):
            return [(9001, "Vet Star"), (9002, "Other Star")]

    cur = Cur()
    got = sd._award_candidates(cur, 2026)
    assert got == [{"id": 9001, "name": "Vet Star"}, {"id": 9002, "name": "Other Star"}]
    assert cur.params == (2025, sd.PRESEASON_CANDIDATES)          # last season's roster
