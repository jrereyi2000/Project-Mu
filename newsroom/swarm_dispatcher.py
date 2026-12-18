import os
import re
import json
import psycopg
import functools
import random
import collections
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from db.db_handler import DatabaseHandler
from newsroom.slot_targets import load_league_snapshot, resolve_slot_targets
from newsroom.entity_patterns import team_mention_pattern
from newsroom.run_context import reset_article_context, set_article_context
from newsroom.model_default import DEFAULT_WRITER_MODEL
from newsroom.roster_moves import (brief_block, cap_line, is_starter_rank, new_this_week, new_trades, team_block,
                                   trade_grades_due, trade_grades_target, trades_block)
from newsroom.local_portfolio import PRIMER as LOCAL_PRIMER, plan_local_portfolio
from newsroom.season_landscape import (REGULAR_SEASON_FINAL_WEEK, division_standings,
                                       head_coach_lines, head_coaches, records_by_team)
from newsroom import agent_memory, fact_gate, fact_gate_agreement, personas as persona_lib
from newsroom import media_guard
from newsroom.article_jobs import ArticleJob, reserve_feed_ids, run_article_jobs
from newsroom.playoff_overrides import find_active_override, normalize_temporal_mode, validate_playoff_overrides
from newsroom.power_rankings import (
    FINAL_RANKINGS_WEEK,
    fix_prompt as power_rankings_fix_prompt,
    load_team_index,
    parse_power_rankings,
    previous_rankings_directive,
    store_power_rankings,
)
from newsroom import award_ballots
from newsroom.all_pro import (
    all_pro_fix_prompt,
    check_against_stored as check_all_pro_against_stored,
    load_roster_index,
    load_stored_teams as load_stored_all_pro,
    parse_all_pro,
    store_all_pro_teams,
)
from newsroom.award_winners import (
    award_winners_fix_prompt,
    check_against_stored as check_awards_against_stored,
    load_coach_index,
    load_stored_winners,
    parse_award_winners,
    parse_sb_mvp,
    sb_mvp_fix_prompt,
    store_award_winners,
    store_sb_mvp,
    stored_winners_fix_prompt,
)
from engines.gotw_engine import display_excitement
from engines.game_script_engine import get_scripts, script_summary
from engines.records_engine import find_records_broken_in_week
from engines.coach_profile import league_staff_directory
from newsroom.db_tools import (
    get_game_box_score,
    get_player_season_stats,
    get_player_context,
    get_team_context,
    get_team_season_schedule,
    get_league_leaderboards,
    get_advanced_team_analytics,
    get_advanced_game_analytics,
    get_opponent_adjusted_credit,
    get_coach_of_the_year_race,
    get_award_race,
    get_clutch_profile,
    get_coach_profile,
    get_player_career,
    get_offseason_movement,
    get_team_history,
    get_player_scheme_splits,
    get_team_efficiency_profile,
    get_matchup_edges,
    get_weekly_slate,
    get_season_standings,
    get_top_popular_players,
    get_top_rated_players,
    get_defense_special_teams_leaders,
    get_all_team_popularities,
    get_draft_order,
    get_team_draft_needs,
    get_team_roster_depth_chart,
    get_draft_trade_value,
    get_franchise_rebuild_status,
    get_mock_draft,
    get_scouted_draft_board,
    get_team_articles,
    get_player_articles,
    get_team_injury_report,
    get_record_book,
    get_team_cap_sheet,
    get_player_contract,
    get_player_progression,
    get_league_transactions,
    get_trade_rumors,
    check_trade_package,
    get_draft_risers_fallers,
    get_team_draft_record,
    get_front_office_standing,
    get_front_office_rankings,
    get_gm_record,
    search_league_memory,
    get_press_conference,
    get_quotes,
    fetch_cap_rows,
    fetch_moves,
    fetch_rumors,
    fetch_trades,
    new_week_trades,
    _team_names,
)
from newsroom.fantasy_tools import FANTASY_TOOLS
from newsroom.fantasy_desk import (
    FANTASY_DESK_GUIDELINES,
    fantasy_phase,
    fantasy_slate,
    fantasy_temporal_instruction,
    fantasy_week_label,
)

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config")

TEMPORAL_ARTICLE_MODES = {
    # Retrospective Recaps (focus on week - 1 completed slate)
    "MACRO_SLATE_RECAP": "RETROSPECTIVE",
    "SINGLE_GAME_SCHEMATIC_AUTOPSY": "RETROSPECTIVE",
    "LOCAL_POSTGAME_REPORT_CARD": "RETROSPECTIVE",
    "PLAYOFF_AUTOPSY": "RETROSPECTIVE",
    "HISTORIC_RECORD_BREAK": "RETROSPECTIVE",

    # Prospective Previews (focus on upcoming week scheduled matchups)
    "SLATE_LOOKAHEAD_PREDICTIONS": "PROSPECTIVE",
    "LOCAL_MATCHUP_PRIMER": "PROSPECTIVE",
    "SUPER_BOWL_COMPREHENSIVE_PREVIEW": "PROSPECTIVE",
    "SUPER_BOWL_ROUNDTABLE_CONSENSUS": "PROSPECTIVE",
    "QUARTERBACK_DUEL_TAPE_BREAKDOWN": "PROSPECTIVE",
    "SUPER_BOWL_MEDIA_INTERVIEW_AUDIT": "PROSPECTIVE",
    "X_FACTOR_VOLATILITY_SPOTLIGHT": "PROSPECTIVE",

    # Cumulative / Season-to-Date (focus on Weeks 1 through week - 1 cumulative)
    "POWER_RANKINGS": "CUMULATIVE",
    "AWARDS_TRACKER": "CUMULATIVE",
    "PLAYER_DEEP_PROFILE": "CUMULATIVE",
    "SEASON_PROGRESS_AUDIT": "CUMULATIVE",
    "FRANCHISE_STATE_OF_THE_UNION": "CUMULATIVE",
    "COACHING_HOT_SEAT_AUDIT": "CUMULATIVE",
    "PLAYOFF_PREDICTOR": "CUMULATIVE",
    "SUPER_BOWL_CONTENDER_BLUEPRINT": "CUMULATIVE",
    "POSITIONAL_PLAYER_TIERS": "CUMULATIVE",
    "POSITIONAL_TOP_10_HIERARCHY": "CUMULATIVE",
    "PLAYER_PROGRESS_REPORT": "CUMULATIVE",
    "PRE_SEASON_ROSTER_TIERS": "CUMULATIVE",
    "NFL_TOP_100_HIERARCHY": "CUMULATIVE",
    "NATIONAL_OPINION_COLUMN": "CUMULATIVE",
    "OFFICIAL_AP_ALL_PRO_ROSTER": "CUMULATIVE",
    "MARKET_GRAVITY_LEGACY_AUDIT": "CUMULATIVE",
    "FRANCHISE_ARCHITECTURE_BLUEPRINT": "CUMULATIVE",
    "DRAFT_BLUEPRINT_ROSTER_AUDIT": "CUMULATIVE",
    "OFFSEASON_MOCK_DRAFT": "CUMULATIVE",
    "SUPER_BOWL_HISTORICAL_STAKES": "CUMULATIVE",
    "LOCAL_PLAYER_SPOTLIGHT": "CUMULATIVE",
    "LOCAL_SEASON_PROGRESS_REPORT": "CUMULATIVE",
}

def build_weekly_assignment_brief(db_conn_info: str, season: int, week: int) -> dict:
    """Builds a dual-horizon Weekly Slate Digest containing completed recaps (from week - 1),
    upcoming previews (for week), standout performances, and cumulative league context."""
    recap_week = max(1, week - 1) if week > 1 else 1

    brief = {
        "season": season,
        "calendar_week": week,
        "recap_week": recap_week if week > 1 else None,
        # Explicit recap slate (from the just-concluded week)
        "recap_slate": {
            "week": recap_week if week > 1 else week,
            "status": "COMPLETED",
            "total_games": 0,
            "all_games": []
        },
        # Explicit preview slate (for the upcoming week)
        "preview_slate": {
            "week": week,
            "status": "SCHEDULED",
            "total_games": 0,
            "all_games": []
        },
        "standout_performances": [],
        # League as it stood entering this week: regular-season division standings plus culture leaders
        "season_landscape": {
            "standings_through_week": min(week - 1, REGULAR_SEASON_FINAL_WEEK),
            "standings_note": (
                "Regular-season division standings from completed games before this week, best record first "
                "(PF/PA = points for/against, diff = point differential). Playoff games are not included."
            ),
            "division_standings": {},
            "head_coaches_note": (
                "Each team's head coach this season, from coach_tenures (the same tenure rule "
                "get_team_profile and get_coach_profile use). A team with no recorded head coach has no "
                "line here, never a placeholder; ask get_coach_profile for his record and scheme."
            ),
            "head_coaches": [],
            "most_watchable_teams": [],
            "most_popular_teams": []
        },
        "excitement_scale_note": (
            "Excitement Index values are on a 70–100 scale: about 70 is a dull game, about 80 is typical, "
            "90+ is a classic. projected_excitement is a pre-game projection; actual games often land well "
            "above or below it."
        ),
        "curatorial_guidance": (
            "CURATORIAL AUTONOMY: If your instructions include an EDITORIAL DESK SUBJECT ASSIGNMENT, that "
            "team or game is your subject and is not negotiable; the freedom below applies only to the angles, "
            "players and storylines you choose within it. Otherwise, you have complete editorial independence "
            "to choose which matchups, teams, or players from this slate to highlight. Do NOT feel obligated to "
            "write about the same games as other journalists. Select games and storylines that align with your "
            "distinct journalistic beat and persona. You have access to autonomous database tools to investigate "
            "box scores, player stats, season standings, and team analytics for any game or franchise."
        )
    }

    with psycopg.connect(db_conn_info, **media_guard.db_connect_kwargs()) as conn:
        with conn.cursor() as cur:
            # 1. Fetch completed games for the RECAP slate (recap_week)
            cur.execute("""
                SELECT 
                    g.id,
                    at.name AS away_team, g.away_score,
                    ht.name AS home_team, g.home_score,
                    ABS(COALESCE(g.home_score, 0) - COALESCE(g.away_score, 0)) AS margin,
                    COALESCE(g.excitement_index, 0) as excitement_index,
                    g.home_team_id, g.away_team_id
                FROM games g
                JOIN teams ht ON g.home_team_id = ht.id
                JOIN teams at ON g.away_team_id = at.id
                WHERE g.season = %s AND g.week = %s AND g.status = 'COMPLETED'
                ORDER BY g.excitement_index DESC NULLS LAST;
            """, (season, recap_week))
            recap_games = cur.fetchall()

            for g in recap_games:
                game_dict = {
                    "game_id": g[0],
                    "matchup": f"{g[1]} {g[2]} @ {g[3]} {g[4]}",
                    "away_team": f"{g[1]} (ID: {g[8]})",
                    "home_team": f"{g[3]} (ID: {g[7]})",
                    "away_score": g[2],
                    "home_score": g[4],
                    "margin": g[5],
                    "excitement_index": display_excitement(g[6]) if g[6] else None
                }
                brief["recap_slate"]["all_games"].append(game_dict)

            brief["recap_slate"]["total_games"] = len(recap_games)
            if recap_games and week > 1:
                # Each game's canonical story (§2.14); the full script is in get_game_box_score
                scripts = get_scripts(db_conn_info, [g[0] for g in recap_games])
                for game_dict in brief["recap_slate"]["all_games"]:
                    if game_dict["game_id"] in scripts:
                        game_dict["game_story"] = script_summary(scripts[game_dict["game_id"]], moments=2)

            # 2. Fetch upcoming scheduled games for the PREVIEW slate (week)
            cur.execute("""
                SELECT 
                    g.id,
                    at.name AS away_team,
                    ht.name AS home_team,
                    COALESCE(g.game_time, 'TBD') as kickoff_time,
                    g.projected_excitement,
                    g.home_team_id, g.away_team_id
                FROM games g
                JOIN teams ht ON g.home_team_id = ht.id
                JOIN teams at ON g.away_team_id = at.id
                WHERE g.season = %s AND g.week = %s AND g.status IN ('SCHEDULED', 'BYE')
                ORDER BY g.projected_excitement DESC NULLS LAST;
            """, (season, week))
            preview_games = cur.fetchall()

            # Query key injuries for upcoming matchup previews (threshold: OVR >= 88 OR Pop >= 50 OR starting QB)
            cur.execute("""
                SELECT DISTINCT week FROM injuries
                WHERE season = %s AND week <= %s
                ORDER BY week DESC LIMIT 1;
            """, (season, week))
            w_row = cur.fetchone()
            q_week = w_row[0] if w_row else week

            cur.execute("""
                WITH ranked_roster AS (
                    SELECT 
                        player_id,
                        position,
                        overall_rating,
                        ROW_NUMBER() OVER (PARTITION BY team_id, position ORDER BY overall_rating DESC) as pos_rank
                    FROM player_seasons
                    WHERE season = %s AND (released_week IS NULL OR released_week > %s)
                )
                SELECT 
                    i.team_id,
                    COALESCE(p.full_name, p.player_name, i.player_name) as player_name,
                    COALESCE(ps.position, i.position) as position,
                    COALESCE(ps.overall_rating, i.ovr) as ovr,
                    COALESCE(ps.popularity_index, 0.0) as pop,
                    i.injury_type,
                    i.duration,
                    i.weeks_remaining,
                    i.is_ir,
                    (rr.pos_rank = 1 AND COALESCE(ps.position, i.position) = 'QB') as is_qb_star
                FROM injuries i
                JOIN teams t ON t.id = i.team_id
                LEFT JOIN players p ON p.id = i.player_id
                LEFT JOIN player_seasons ps ON ps.player_id = i.player_id AND ps.season = i.season
                LEFT JOIN ranked_roster rr ON rr.player_id = i.player_id
                WHERE i.season = %s AND i.week = %s AND (ps.released_week IS NULL OR ps.released_week > %s)
                  AND (
                      COALESCE(ps.overall_rating, i.ovr) >= 88
                      OR COALESCE(ps.popularity_index, 0.0) >= 50.0
                      OR (rr.pos_rank = 1 AND COALESCE(ps.position, i.position) = 'QB')
                  )
                ORDER BY COALESCE(ps.overall_rating, i.ovr) DESC;
            """, (season, week, season, q_week, week))  # released players (roster_moves.on_roster) are off
            key_injuries_by_team = defaultdict(list)
            for tid, pname, pos, ovr, pop, inj_type, dur, w_rem, is_ir, is_qb_star in cur.fetchall():
                key_injuries_by_team[tid].append({
                    "player_name": pname,
                    "position": pos,
                    "overall_rating": int(ovr or 0),
                    "popularity_index": round(float(pop or 0.0), 1),
                    "injury_type": inj_type,
                    "duration": dur,
                    "weeks_remaining": int(w_rem or 0),
                    "is_ir": bool(is_ir),
                    "is_starting_qb": bool(is_qb_star),
                })

            for pg in preview_games:
                home_tid, away_tid = pg[5], pg[6]
                game_dict = {
                    "game_id": pg[0],
                    "matchup": f"{pg[1]} @ {pg[2]}",
                    "away_team": f"{pg[1]} (ID: {away_tid})",
                    "home_team": f"{pg[2]} (ID: {home_tid})",
                    "kickoff_time": pg[3],
                    "projected_excitement": display_excitement(pg[4])
                }
                away_injs = key_injuries_by_team.get(away_tid, [])
                home_injs = key_injuries_by_team.get(home_tid, [])
                if away_injs or home_injs:
                    game_dict["key_injuries"] = {
                        "away": away_injs,
                        "home": home_injs
                    }
                brief["preview_slate"]["all_games"].append(game_dict)
            brief["preview_slate"]["total_games"] = len(preview_games)

            # 3. Fetch standout player stat lines from the completed recap week
            cur.execute("""
                SELECT 
                    ps.player_name, ps.position, t.name AS team_name,
                    ps.pass_yards, ps.pass_tds, ps.rush_yards, ps.rush_tds, 
                    ps.rec_yards, ps.rec_tds, ps.team_id, p.id AS player_id
                FROM player_stats ps
                JOIN games g ON ps.game_id = g.id
                JOIN teams t ON ps.team_id = t.id
                LEFT JOIN players p ON ps.player_name = p.player_name
                WHERE g.season = %s AND g.week = %s
                ORDER BY (
                    COALESCE(ps.pass_yards, 0) * 0.04 + COALESCE(ps.pass_tds, 0) * 4 +
                    COALESCE(ps.rush_yards, 0) * 0.1 + COALESCE(ps.rush_tds, 0) * 6 +
                    COALESCE(ps.rec_yards, 0) * 0.1 + COALESCE(ps.rec_tds, 0) * 6
                ) DESC NULLS LAST
                LIMIT 5;
            """, (season, recap_week))
            standouts = cur.fetchall()

            for s in standouts:
                line_parts = []
                if s[3] and s[3] > 0: line_parts.append(f"{s[3]} pass yds, {s[4]} pass TD")
                if s[5] and s[5] > 0: line_parts.append(f"{s[5]} rush yds, {s[6]} rush TD")
                if s[7] and s[7] > 0: line_parts.append(f"{s[7]} rec yds, {s[8]} rec TD")
                perf_item = {
                    "player": f"{s[0]} ({s[1]}, {s[2]})",
                    "player_id": s[10],
                    "team_id": s[9],
                    "week_earned": recap_week,
                    "stats": ", ".join(line_parts)
                }
                brief["standout_performances"].append(perf_item)

            # 4. Season landscape: division standings entering this week (newsroom/season_landscape.py)
            cur.execute("SELECT id, name, city, conference, division FROM teams;")
            teams = [dict(zip(("id", "name", "city", "conference", "division"), r)) for r in cur.fetchall()]
            cur.execute("""
                SELECT week, home_team_id, away_team_id, home_score, away_score
                FROM games
                WHERE season = %s AND week < %s AND status = 'COMPLETED'
                  AND home_score IS NOT NULL AND away_score IS NOT NULL;
            """, (season, week))
            games = [dict(zip(("week", "home_team_id", "away_team_id", "home_score", "away_score"), r))
                     for r in cur.fetchall()]
            # 5-year history chips (seasons season-5 .. season-1)
            history_chips = {}
            try:
                cur.execute("""
                    SELECT team_id, season, wins, playoff_result
                    FROM team_season_results
                    WHERE season < %s AND season >= %s
                    ORDER BY team_id, season ASC;
                """, (season, season - 5))
                by_team = defaultdict(list)
                for tid, s_yr, w, post in cur.fetchall():
                    by_team[tid].append((s_yr, w, post))
                for tid, s_list in by_team.items():
                    wins_str = "-".join(str(w) for _, w, _ in s_list)
                    sb_count = sum(1 for _, _, p in s_list if p in ("CHAMPION", "SUPER_BOWL_LOSS"))
                    po_count = sum(1 for _, _, p in s_list if p != "MISSED")
                    notes = []
                    if sb_count > 0:
                        notes.append(f"{sb_count} SB")
                    if po_count > 0:
                        notes.append(f"{po_count} PO")
                    history_chips[tid] = f"5-Yr: {wins_str}" + (f" ({', '.join(notes)})" if notes else "")
            except Exception:
                history_chips = {}

            standings = division_standings(teams, games, before_week=week, history_chips=history_chips)
            landscape = brief["season_landscape"]
            landscape["division_standings"] = standings
            records = records_by_team(standings)

            # Each team's current head coach, so a league-wide notebook's ordinary coach reference is
            # inside its evidence (the 2026 week-2 triage's "Washington is Dan Quinn's team", §3.1). The
            # season-bounded tenure rule is fetch_team_coach's, so the brief and get_team_profile agree.
            cur.execute("""
                SELECT ct.team_id, ct.coach_id, c.coach_name, ct.start_season, ct.end_season
                FROM coach_tenures ct JOIN coaches c ON c.id = ct.coach_id
                WHERE ct.start_season <= %s AND COALESCE(ct.end_season, 9999) >= %s;
            """, (season, season))
            tenures = [dict(zip(("team_id", "coach_id", "coach_name", "start_season", "end_season"), r))
                       for r in cur.fetchall()]
            landscape["head_coaches"] = head_coach_lines(teams, head_coaches(tenures, season))

            # Top watchable and popular teams (records from the standings above)
            cur.execute("""
                SELECT t.name, ts.team_id, ts.watchability_index
                FROM teams t JOIN team_seasons ts ON t.id = ts.team_id
                WHERE ts.season = %s ORDER BY ts.watchability_index DESC NULLS LAST LIMIT 5;
            """, (season,))
            landscape["most_watchable_teams"] = [
                f"{r[0]} ({records.get(r[1], '0-0')}, Watchability: {round(float(r[2] or 0), 1)})" for r in cur.fetchall()
            ]

            cur.execute("""
                SELECT t.name, ts.team_id, ts.popularity_index
                FROM teams t JOIN team_seasons ts ON t.id = ts.team_id
                WHERE ts.season = %s ORDER BY ts.popularity_index DESC NULLS LAST LIMIT 5;
            """, (season,))
            landscape["most_popular_teams"] = [
                f"{r[0]} ({records.get(r[1], '0-0')}, Popularity: {round(float(r[2] or 0), 1)})" for r in cur.fetchall()
            ]

            # 5. Check for all-time NFL records broken or tied in the recap week
            try:
                broken_records = find_records_broken_in_week(cur, season, recap_week)
                if broken_records:
                    brief["records_broken_in_recap_week"] = broken_records
                    brief["records_notice"] = (
                        f"HISTORIC MILESTONES: In Week {recap_week}, {len(broken_records)} all-time NFL record(s) were broken or tied! "
                        "These are monumental historical events. All writers covering recap narratives, awards, or historical context "
                        "should acknowledge these milestones."
                    )
            except Exception as e:
                pass

            # 6. League roster moves new since last week's edition (newsroom/roster_moves.py; last, since a missing
            # transactions table aborts the connection's transaction)
            try:
                moves = new_this_week(fetch_moves(cur, season, ctx=(season, week, True)), season, week)
                block = brief_block(moves, week, fetch_cap_rows(cur, season))
                if block:
                    brief["league_transactions"] = block
            except Exception as e:
                print(f"⚠️  Could not load league transactions: {e}")

            # 7. Executed trades and trade rumors new this edition (team management step 5, Phase 8)
            try:
                trades, rumors = new_week_trades(cur, season, week)
                block = trades_block(trades, rumors, _team_names(cur), week)
                if block:
                    brief["league_trades"] = block
            except Exception as e:
                print(f"⚠️  Could not load trades: {e}")

    return brief


# ==============================================================================
# NFL EDITORIAL MATRIX CONFIGURATION (18-Week Regular Season & 5-Week Postseason)
# ==============================================================================

REGULAR_SEASON_FEATURE_POOLS = {
    1: {  # Phase 1: Early Identity & Overreactions (Weeks 1–5)
        "pool": [
            "PLAYER_DEEP_PROFILE",
            "PLAYER_PROGRESS_REPORT",
            "FRANCHISE_STATE_OF_THE_UNION",
            "SEASON_PROGRESS_AUDIT",
            "ROTATING_COLUMNIST",
        ],
        "columnists": ["SIMMONS", "KIMES", "ACHO", "SKIP_BAYLESS"],
    },
    2: {  # Phase 2: Midseason Separation & Roster Diagnostics (Weeks 6–10)
        "pool": [
            "POSITIONAL_PLAYER_TIERS",
            "POSITIONAL_TOP_10_HIERARCHY",
            "AWARDS_TRACKER",
            "SEASON_PROGRESS_AUDIT",
            "PLAYER_PROGRESS_REPORT",
            "FRANCHISE_STATE_OF_THE_UNION",
            "ROTATING_COLUMNIST",
        ],
        "columnists": ["YATES", "KIMES", "ACHO", "SIMMONS", "SKIP_BAYLESS"],
    },
    3: {  # Phase 3: The Stretch Run & Postseason Pathing (Weeks 11–14)
        "pool": [
            "PLAYOFF_PREDICTOR",
            "AWARDS_TRACKER",
            "POSITIONAL_PLAYER_TIERS",
            "POSITIONAL_TOP_10_HIERARCHY",
            "SEASON_PROGRESS_AUDIT",
            "PLAYER_PROGRESS_REPORT",
            "ROTATING_COLUMNIST",
        ],
        "columnists": ["SKIP_BAYLESS", "KIMES", "YATES", "ACHO"],
    },
    4: {  # Phase 4: Elimination & Championship Windows (Weeks 15–18)
        "pool": [
            "SUPER_BOWL_CONTENDER_BLUEPRINT",
            "PLAYOFF_PREDICTOR",
            "AWARDS_TRACKER",
            "FRANCHISE_STATE_OF_THE_UNION",
            "SEASON_PROGRESS_AUDIT",
            "ROTATING_COLUMNIST",
        ],
        "columnists": ["SIMMONS", "SKIP_BAYLESS", "YATES", "KIMES"],
    },
}

# Week 19's Power Rankings (entering the Wild Card round, through Week 18) is the season's final ranking; the
# playoff weeks run without one so the regular-season order is not re-ranked (newsroom/power_rankings.FINAL_RANKINGS_WEEK).
POSTSEASON_EDITORIAL_SLATES = {
    19: [  # Week 19: Wild Card Eve
        ("Hero Slot", "MACRO_SLATE_RECAP"),
        ("Slot 1", "SLATE_LOOKAHEAD_PREDICTIONS"),
        ("Slot 2", "SINGLE_GAME_SCHEMATIC_AUTOPSY"),
        ("Slot 3", "PLAYOFF_PREDICTOR"),
        ("Slot 4", "OFFICIAL_AP_ALL_PRO_ROSTER"),
        ("Slot 5", "NATIONAL_OPINION_COLUMN"),
        ("Slot 6", "COACHING_HOT_SEAT_AUDIT"),
        ("Slot 7", "FRANCHISE_STATE_OF_THE_UNION"),
        ("Slot 8", "LOCAL_MATCHUP_PRIMER"),
        ("Standalone", "POWER_RANKINGS"),
    ],
    20: [  # Week 20: Divisional Eve
        ("Hero Slot", "MACRO_SLATE_RECAP"),
        ("Slot 1", "SLATE_LOOKAHEAD_PREDICTIONS"),
        ("Slot 2", "SINGLE_GAME_SCHEMATIC_AUTOPSY"),
        ("Slot 3", "SUPER_BOWL_CONTENDER_BLUEPRINT"),
        ("Slot 4", "OFFSEASON_MOCK_DRAFT"),
        ("Slot 5", "NATIONAL_OPINION_COLUMN"),
        ("Slot 6", "PLAYOFF_AUTOPSY"),
        ("Slot 7", "PLAYOFF_AUTOPSY"),
        ("Slot 8", "LOCAL_MATCHUP_PRIMER"),
    ],
    21: [  # Week 21: Championship Eve
        ("Hero Slot", "MACRO_SLATE_RECAP"),
        ("Slot 1", "SLATE_LOOKAHEAD_PREDICTIONS"),
        ("Slot 2", "SINGLE_GAME_SCHEMATIC_AUTOPSY"),
        ("Slot 3", "SUPER_BOWL_CONTENDER_BLUEPRINT"),
        ("Slot 4", "AWARDS_TRACKER"),
        ("Slot 5", "DRAFT_BLUEPRINT_ROSTER_AUDIT"),
        ("Slot 6", "PLAYOFF_AUTOPSY"),
        ("Slot 7", "PLAYOFF_AUTOPSY"),
        ("Slot 8", "LOCAL_MATCHUP_PRIMER"),
    ],
    22: [  # Week 22: Super Bowl Bye
        ("Hero Slot", "MACRO_SLATE_RECAP"),
        ("Slot 1", "SLATE_LOOKAHEAD_PREDICTIONS"),
        ("Slot 2", "SINGLE_GAME_SCHEMATIC_AUTOPSY"),
        ("Slot 3", "AWARDS_TRACKER"),
        ("Slot 4", "FRANCHISE_ARCHITECTURE_BLUEPRINT"),
        ("Slot 5", "SEASON_PROGRESS_AUDIT"),
        ("Slot 6", "PLAYOFF_AUTOPSY"),
        ("Slot 7", "PLAYOFF_AUTOPSY"),
        ("Slot 8", "SUPER_BOWL_HISTORICAL_STAKES"),
    ],
    23: [  # Week 23: Super Bowl Week
        ("Hero Slot", "SUPER_BOWL_COMPREHENSIVE_PREVIEW"),
        ("Slot 1", "SINGLE_GAME_SCHEMATIC_AUTOPSY"),
        ("Slot 2", "QUARTERBACK_DUEL_TAPE_BREAKDOWN"),
        ("Slot 3", "SUPER_BOWL_ROUNDTABLE_CONSENSUS"),
        ("Slot 4", "SUPER_BOWL_MEDIA_INTERVIEW_AUDIT"),
        ("Slot 5", "X_FACTOR_VOLATILITY_SPOTLIGHT"),
        ("Slot 6", "LOCAL_MATCHUP_PRIMER"),
        ("Slot 7", "LOCAL_MATCHUP_PRIMER"),
        ("Slot 8", "MARKET_GRAVITY_LEGACY_AUDIT"),
    ],
}

# Agents never drawn as random "pundits" for Agent Wire posts (newsroom/social_desk.PUNDIT_EXCLUDED mirrors this list): long-form-only writers (their personas are
# article voices; SKIP_BAYLESS's tweets come from SKIP_TWEET, so Skip never tweets twice), the roundtable panel,
# beat reporters, and fans (fans tweet through their own selection rules).
TWEET_EXCLUDED_ARCHETYPES = (
    "BARNWELL", "SANDO", "JOYNER", "ROSENTHAL", "CHADIHA", "KIMES", "ORLOVSKY",
    "SKIP_BAYLESS", "ROUNDTABLE_PANEL", "MEL_KIPER",
    "LOCAL_BEAT_REPORTER", "DIE_HARD_FAN", "BANDWAGON_FAN",
)

# Old or shorthand writer names -> the archetype used in agent_personas.json, curatorial directives and agent_memories.
WRITER_ARCHETYPE_ALIASES = {
    "BAYLESS": "SKIP_BAYLESS",
}


def canonical_writer_archetype(archetype: str) -> str:
    arch = (archetype or "").upper().strip()
    return WRITER_ARCHETYPE_ALIASES.get(arch, arch)


class EntityTaggingService:
    """Extracts and resolves mentioned teams and players from generated articles, storing them in article_teams and article_players."""

    def __init__(self, db_conn_info: str):
        self.db_conn_info = db_conn_info
        self._team_cache = None
        self._player_cache = {}

    def _load_team_cache(self, cur):
        if self._team_cache is not None:
            return self._team_cache

        cur.execute("SELECT id, name, city, abbreviation FROM teams;")
        teams = []
        for tid, name, city, abbr in cur.fetchall():
            # Case-sensitive, and word-like abbreviations (NO, WAS, TEN...) are skipped: see newsroom/entity_patterns.py
            combined_pat = team_mention_pattern(name, city, abbr)
            teams.append({
                "id": tid,
                "name": name,
                "city": city,
                "abbr": abbr,
                "pattern": combined_pat
            })

        self._team_cache = teams
        return self._team_cache

    def _load_player_cache(self, cur, season: int = None):
        cache_key = season or 0
        if cache_key in self._player_cache:
            return self._player_cache[cache_key]

        if season:
            cur.execute("""
                SELECT p.id, p.full_name, ps.team_id, ps.overall_rating
                FROM players p
                JOIN player_seasons ps ON p.id = ps.player_id
                WHERE ps.season = %s AND p.full_name IS NOT NULL AND length(trim(p.full_name)) > 2
                ORDER BY ps.overall_rating DESC, p.id ASC;
            """, (season,))
        else:
            cur.execute("""
                SELECT p.id, p.full_name, ps.team_id, ps.overall_rating
                FROM players p
                LEFT JOIN player_seasons ps ON p.id = ps.player_id AND ps.source <> 'SYNTH'
                WHERE p.full_name IS NOT NULL AND length(trim(p.full_name)) > 2
                ORDER BY (p.origin IS NOT NULL), ps.overall_rating DESC NULLS LAST, p.id ASC;
            """)

        raw_players = cur.fetchall()
        # Group by normalized lowercase full_name to deduplicate and pick highest overall rating / lowest id
        grouped = {}
        for pid, full_name, team_id, ovr in raw_players:
            clean_name = full_name.strip()
            norm = clean_name.lower()
            ovr_val = ovr or 0
            if norm not in grouped:
                grouped[norm] = {
                    "id": pid,
                    "full_name": clean_name,
                    "team_id": team_id,
                    "ovr": ovr_val,
                    "pattern": re.compile(r"\b" + re.escape(clean_name) + r"\b", re.IGNORECASE)
                }

        players_list = list(grouped.values())
        self._player_cache[cache_key] = players_list
        return players_list

    def extract_and_store_entities(
        self,
        cur,
        article_id: int,
        headline: str,
        content: str,
        season: int = None,
        assigned_team_id: int = None
    ) -> dict:
        """Extracts referenced teams and players from the headline and content, classifying and storing them."""
        if not article_id:
            return {"teams": [], "players": []}

        headline_text = headline or ""
        body_text = content or ""
        full_text = f"{headline_text}\n{body_text}"

        # Extract top-level Markdown headers for primary focus detection
        header_lines = [line.strip() for line in full_text.splitlines() if line.strip().startswith("#")]
        header_text = f"{headline_text}\n" + "\n".join(header_lines)

        # 1. Resolve Teams
        teams = self._load_team_cache(cur)
        team_tags = {}
        for t in teams:
            tid = t["id"]
            body_matches = t["pattern"].findall(full_text)
            count = len(body_matches)
            header_hit = bool(t["pattern"].search(header_text))

            if count > 0 or tid == assigned_team_id:
                if tid == assigned_team_id or header_hit or count >= 5:
                    mtype = "PRIMARY"
                elif count >= 3:
                    mtype = "FEATURED"
                else:
                    mtype = "MENTIONED"
                team_tags[tid] = {
                    "team_id": tid,
                    "mention_type": mtype,
                    "mention_count": max(1, count)
                }

        # 2. Resolve Players
        players = self._load_player_cache(cur, season)
        player_tags = {}
        for p in players:
            matches = p["pattern"].findall(full_text)
            count = len(matches)
            if count > 0:
                pid = p["id"]
                header_hit = bool(p["pattern"].search(header_text))
                if header_hit or count >= 5:
                    mtype = "PRIMARY"
                elif count >= 3:
                    mtype = "FEATURED"
                else:
                    mtype = "MENTIONED"
                player_tags[pid] = {
                    "player_id": pid,
                    "team_id": p["team_id"],
                    "mention_type": mtype,
                    "mention_count": count
                }

        # 3. Insert into article_teams
        for tag in team_tags.values():
            cur.execute("""
                INSERT INTO article_teams (article_id, team_id, mention_type, mention_count, created_at)
                VALUES (%s, %s, %s, %s, NOW())
                ON CONFLICT (article_id, team_id) DO UPDATE SET
                    mention_type = EXCLUDED.mention_type,
                    mention_count = EXCLUDED.mention_count;
            """, (article_id, tag["team_id"], tag["mention_type"], tag["mention_count"]))

        # 4. Insert into article_players
        for tag in player_tags.values():
            cur.execute("""
                INSERT INTO article_players (article_id, player_id, team_id, mention_type, mention_count, created_at)
                VALUES (%s, %s, %s, %s, %s, NOW())
                ON CONFLICT (article_id, player_id) DO UPDATE SET
                    team_id = EXCLUDED.team_id,
                    mention_type = EXCLUDED.mention_type,
                    mention_count = EXCLUDED.mention_count;
            """, (article_id, tag["player_id"], tag["team_id"], tag["mention_type"], tag["mention_count"]))

        return {
            "teams": list(team_tags.values()),
            "players": list(player_tags.values())
        }

class SwarmDispatcher:
    def __init__(self, api_key: str = None, debug_mode: bool = True):
        # `api_key` is accepted for caller compatibility only and ignored: the writer runs on the OpenCode Go
        # transport (OPENCODE_GO_API_KEY) and no Google API key is loaded or read.
        del api_key
        self.db = DatabaseHandler()
        self.debug_mode = debug_mode

        # Writer personas (newsroom/personas.py renders one per piece; ARTICLE habits live in each persona's formats)
        self.personas_data = persona_lib.load_personas(os.path.join(CONFIG_DIR, "agent_personas.json"))

        # Load article structure directives
        directives_path = os.path.join(CONFIG_DIR, "article_structure_directives.json")
        if os.path.exists(directives_path):
            with open(directives_path, "r") as f:
                self.article_structure_directives = json.load(f)
        else:
            self.article_structure_directives = {}

        # Fantasy desk voices (FANTASY_* articles only; see newsroom/config/fantasy_writers.json)
        fantasy_writers_path = os.path.join(CONFIG_DIR, "fantasy_writers.json")
        if os.path.exists(fantasy_writers_path):
            with open(fantasy_writers_path, "r") as f:
                self.fantasy_writers = json.load(f).get("writers", {})
        else:
            self.fantasy_writers = {}

        # Load curatorial autonomy directives
        curatorial_path = os.path.join(CONFIG_DIR, "curatorial_autonomy_directives.json")
        if os.path.exists(curatorial_path):
            with open(curatorial_path, "r") as f:
                self.curatorial_autonomy_directives = json.load(f)
        else:
            self.curatorial_autonomy_directives = {}

        # Load article types taxonomy
        article_types_path = os.path.join(CONFIG_DIR, "article_types.json")
        if os.path.exists(article_types_path):
            with open(article_types_path, "r") as f:
                self.article_types_data = json.load(f).get("article_types", {})
        else:
            self.article_types_data = {}

        # Load playoff specific overrides
        playoff_overrides_path = os.path.join(CONFIG_DIR, "playoff_overrides.json")
        if os.path.exists(playoff_overrides_path):
            with open(playoff_overrides_path, "r") as f:
                self.playoff_overrides = json.load(f).get("playoff_overrides", {})
        else:
            self.playoff_overrides = {}
        for problem in validate_playoff_overrides(self.playoff_overrides, self.article_types_data.keys()):
            print(f"⚠️ playoff_overrides.json: {problem}")

        self.tools = [
            get_game_box_score,
            get_player_season_stats,
            get_player_context,
            get_team_context,
            get_team_season_schedule,
            get_league_leaderboards,
            get_advanced_team_analytics,
            get_advanced_game_analytics,
            get_opponent_adjusted_credit,
            get_coach_of_the_year_race,
            get_award_race,
            get_clutch_profile,
            get_coach_profile,
            get_player_career,
            get_offseason_movement,
            get_team_history,
            get_player_scheme_splits,
            get_team_efficiency_profile,
            get_matchup_edges,
            get_weekly_slate,
            get_season_standings,
            get_top_popular_players,
            get_top_rated_players,
            get_defense_special_teams_leaders,
            get_all_team_popularities,
            get_draft_order,
            get_team_draft_needs,
            get_team_roster_depth_chart,
            get_draft_trade_value,
            get_franchise_rebuild_status,
            get_mock_draft,
            get_scouted_draft_board,
            get_team_articles,
            get_player_articles,
            get_team_injury_report,
            get_record_book,
            get_team_cap_sheet,
            get_player_contract,
            get_player_progression,
            get_league_transactions,
            get_trade_rumors,
            check_trade_package,
            get_draft_risers_fallers,
            get_team_draft_record,
            get_front_office_standing,
            get_front_office_rankings,
            get_gm_record,
            search_league_memory,
            get_press_conference,
        ]

        self.entity_tagger = EntityTaggingService(self.db.db_conn_info)

    def _all_tools_by_name(self) -> dict:
        """Every writer tool (base + D54 ledger tool when enabled + fantasy) keyed by registered name."""
        tools = list(self.tools)
        try:
            from newsroom import quote_desk
            if quote_desk.enabled():
                tools = tools + [get_quotes]
        except Exception:
            pass
        return {t.name: t for t in (tools + FANTASY_TOOLS)}

    def tools_for(self, article_type: str = None, mode: str = "full") -> list:
        """Research tools for an article: the base set, plus the fantasy tools (newsroom/fantasy_tools.py) for
        FANTASY_* article types only, so other prompts don't carry their descriptions.

        `mode="full"` is the default and preserves the pre-dossier writer. `mode="slim"` returns the
        deterministic family slim set + follow-up tools (newsroom/config/slim_tool_sets.json), falling back
        to the full list for exploratory types or any type whose directive names a tool outside its set.
        `mode="none"` / `"dossier_only"` / `"planner_writer"` expose no tools.
        """
        from newsroom.tool_loop.evidence_prompt import normalize_tool_mode, slim_tool_plan
        resolved_mode = normalize_tool_mode(mode)
        tools = list(self.tools)
        try:
            from newsroom import quote_desk
            if quote_desk.enabled():
                tools = tools + [get_quotes]          # D54 canonical quote ledger tool (flag off: identical list)
        except Exception:
            pass
        if resolved_mode == "full":
            if article_type and str(article_type).upper().startswith("FANTASY_"):
                return tools + FANTASY_TOOLS
            return tools
        if resolved_mode != "slim":
            return []
        by_name = self._all_tools_by_name()
        plan = slim_tool_plan(article_type, known_tool_names=set(by_name))
        if plan.get("fallback_full"):
            return self.tools_for(article_type)
        names = list(plan["tool_names"])
        try:
            from newsroom import quote_desk
            if quote_desk.enabled() and "get_quotes" in by_name and "get_quotes" not in names:
                names.append("get_quotes")            # D54 canonical quote ledger read-only tool
        except Exception:
            pass
        return [by_name[name] for name in names]

    def get_article_type_for_writer(self, archetype: str, requested_type: str = None) -> dict:
        """Finds the article type configuration assigned to a writer archetype or requested type."""
        if requested_type:
            req_upper = requested_type.upper().strip()
            if req_upper in self.article_types_data:
                return {"id": req_upper, **self.article_types_data[req_upper]}
            normalized = req_upper.replace("-", "_").replace(" ", "_")
            if normalized in self.article_types_data:
                return {"id": normalized, **self.article_types_data[normalized]}
            for at_id, at_info in self.article_types_data.items():
                if req_upper == at_id.replace("_", ""):
                    return {"id": at_id, **at_info}
                if req_upper in at_info.get("name", "").upper() or req_upper in at_info.get("writing_archetype_category", "").upper():
                    return {"id": at_id, **at_info}

        arch_upper = archetype.upper().strip()
        if arch_upper == "LOCAL_BEAT_REPORTER":
            # For beat reporters without a specified type, default to postgame report card
            default_id = "LOCAL_POSTGAME_REPORT_CARD"
            if default_id in self.article_types_data:
                return {"id": default_id, **self.article_types_data[default_id]}

        for at_id, at_info in self.article_types_data.items():
            if arch_upper in [w.upper() for w in at_info.get("allowed_writers", [])]:
                return {"id": at_id, **at_info}
            if arch_upper == at_info.get("writing_archetype_category", "").upper():
                return {"id": at_id, **at_info}
        return None

    def compile_agent_prompt(
        self,
        agent_id: str,
        archetype: str,
        persistent_memory: str,
        handle: str,
        display_name: str,
        assigned_team_id: int,
        brief: dict,
        season: int,
        week: int,
        content_type: str,
        article_type: str = None,
        slot_target: dict = None,
        desk_note: str = None,
        evidence_mode: str = None,
        tool_mode: str = None,
        dossier: dict = None,
        evidence_pack: dict = None,
        tool_runner=None,
        dossier_cache=None,
        slot: str = None,
    ) -> dict:
        """Assembles the exact persona, memory, assignment brief, and tools prompt for an agent.

        slot_target (from newsroom.slot_targets) pins the article's subject chosen by the Editorial Desk.
        desk_note is a plain-text assignment from the desk (the fantasy desk uses it, e.g. a draft-tier position).
        evidence_mode/tool_mode/dossier/evidence_pack are the default-off dossier seam (U1): `full` (default)
        keeps the pre-dossier prompt byte-for-byte; `dossier_slim`/`planner_writer` add the dossier block,
        slim availability-specific tool list and directives."""
        archetype = canonical_writer_archetype(archetype)
        is_fantasy = bool(content_type == "ARTICLE" and article_type and str(article_type).upper().startswith("FANTASY_"))
        fantasy_voice = self.fantasy_writers.get(archetype, {}) if is_fantasy else {}
        base_archetype_prompt = fantasy_voice.get("persona")
        if not base_archetype_prompt:
            persona = self.personas_data.get(archetype, f"You are an NFL media agent with archetype {archetype}.")
            subject_team = slot_target["team_id"] if slot_target else assigned_team_id
            try:
                with psycopg.connect(self.db.db_conn_info) as pconn, pconn.cursor() as pcur:
                    base_archetype_prompt = persona_lib.build_persona_block(
                        pcur, persona, agent_id=agent_id, archetype=archetype, season=season, week=week,
                        fmt="ARTICLE" if content_type == "ARTICLE" else "POST", article_type=article_type,
                        team_id=subject_team, subject_key=str((slot_target or {}).get("game_id") or ""))
            except Exception as e:
                print(f"⚠️  [PERSONA CONTEXT UNAVAILABLE] {agent_id}: {e}")
                base_archetype_prompt = persona_lib.render_persona(
                    persona, "ARTICLE" if content_type == "ARTICLE" else "POST", persona_lib.article_tags(article_type),
                    seed=f"{agent_id}:{season}:{week}")

        if not display_name and persistent_memory and persistent_memory.startswith("I am "):
            try:
                extracted_name = persistent_memory.split("I am ", 1)[1].split(",", 1)[0].strip()
                if extracted_name:
                    display_name = extracted_name
                    if not handle:
                        handle = f"@{extracted_name.replace(' ', '')}"
            except Exception:
                pass

        from newsroom.tool_loop import evidence_prompt as _evidence_prompt
        requested_mode = evidence_mode if evidence_mode is not None else os.environ.get("MU_WRITER_EVIDENCE_MODE", "full")
        effective_mode = str(requested_mode or "full").strip().lower() or "full"
        if effective_mode not in ("full", "dossier_slim", "planner_writer"):
            raise ValueError(f"unknown evidence_mode {requested_mode!r}")
        if tool_mode is not None:
            effective_tool_mode = _evidence_prompt.normalize_tool_mode(tool_mode)
        elif effective_mode == "dossier_slim":
            effective_tool_mode = "slim"
        elif effective_mode == "planner_writer":
            effective_tool_mode = "dossier_only"
        elif dossier is not None or evidence_pack is not None:
            effective_tool_mode = "dossier_only" if evidence_pack is not None else "slim"
        else:
            effective_tool_mode = "full"
        at_for_tools = article_type
        if not at_for_tools and content_type == "ARTICLE":
            _info_hint = self.get_article_type_for_writer(archetype, requested_type=article_type)
            at_for_tools = (_info_hint or {}).get("id")
        if effective_tool_mode == "full":
            tool_list = self.tools_for(article_type)
        elif effective_tool_mode == "slim":
            tool_list = self.tools_for(at_for_tools, mode="slim")
        else:
            tool_list = []
        tool_names = [getattr(t, "name", getattr(t, "__name__", str(t))) for t in tool_list]
        prompt_tool_mode = effective_tool_mode
        if effective_tool_mode == "slim":
            _slim_plan = _evidence_prompt.slim_tool_plan(
                at_for_tools, known_tool_names=set(self._all_tools_by_name()))
            if _slim_plan.get("fallback_full"):
                prompt_tool_mode = "full"
        allowed_names = list(tool_names)
        if effective_mode in ("dossier_slim", "planner_writer") and dossier is None:
            from newsroom.dossier import build_article_dossier
            dossier = build_article_dossier(
                slot=slot or (brief.get("slot") if isinstance(brief, dict) else "") or "",
                brief=brief, season=season, week=week, article_type=at_for_tools or article_type or "",
                agent_id=agent_id, slot_target=slot_target, tool_runner=tool_runner, cache=dossier_cache,
            )
        tool_descriptions = "\n".join([f"- `{t.name}`: {t.description}" for t in tool_list])

        article_type_info = None
        article_type_directive = ""
        format_display = content_type
        active_playoff_override = None
        if content_type == "ARTICLE":
            article_type_info = self.get_article_type_for_writer(archetype, requested_type=article_type)
            if article_type_info:
                # Check for playoff-specific overrides based on target_weeks
                active_playoff_override = find_active_override(self.playoff_overrides, article_type_info.get("id"), week)

                format_display = f"ARTICLE - {article_type_info['name']} (Writing Category: {article_type_info['writing_archetype_category']})"
                if active_playoff_override:
                    format_display += f" [PLAYOFF OVERRIDE: {active_playoff_override.get('override_name')}]"

                chosen_directive = (
                    active_playoff_override.get("directive_override")
                    if active_playoff_override and active_playoff_override.get("directive_override")
                    else article_type_info["directive"]
                )
                article_type_directive = f"""
{chosen_directive}
Example Prompt Hook: {article_type_info.get('example_prompt_hook', '')}
"""

        # Evolving memory (newsroom/agent_memory.py): season summary, recent takes, takes about this subject, and
        # graded predictions, all from before this publication week. Missing tables -> no block.
        memory_block = ""
        try:
            with psycopg.connect(self.db.db_conn_info) as mconn, mconn.cursor() as mcur:
                subject_team = slot_target["team_id"] if slot_target else assigned_team_id
                block = agent_memory.build_memory_block(mcur, agent_id, season, week, subject_team)
                memory_block = f"\n{block}\n" if block else ""
        except Exception as e:
            print(f"⚠️  [MEMORY UNAVAILABLE] {agent_id}: {e}")

        # This league's coaching staffs (engines/coach_profile.py), so writers never fall back on real-life coaches
        staff_block = ""
        try:
            with psycopg.connect(self.db.db_conn_info) as sconn, sconn.cursor() as scur:
                lines = league_staff_directory(scur, season)
            if lines:
                staff_block = f"""
LEAGUE COACHING STAFFS (Season {season}):
This league's head coaches and coordinators differ from the real NFL: coaches have been fired, hired and promoted
here. Whenever you name a team's head coach, offensive coordinator or defensive coordinator, use only the names
below, never one you remember from real life. "unnamed" means the job is filled but the coach has no recorded
name: call him "the offensive coordinator" / "the defensive coordinator" and never supply a name.
""" + "\n".join(f"- {line}" for line in lines) + "\n"
        except Exception as e:
            print(f"⚠️  [STAFF DIRECTORY UNAVAILABLE] {agent_id}: {e}")

        tool_inventory_section = _evidence_prompt.tool_inventory_block(
            prompt_tool_mode, allowed_names, tool_descriptions)
        system_instruction = f"""ROLE & PERSONA:
{base_archetype_prompt}

IDENTITY & HANDLE:
- Name: {display_name or agent_id}
- Handle: {handle or '@NFL_Insider'}
- Content Format: {format_display} (Write in character matching this format!)

PERSISTENT WORLDVIEW & MEMORIES:
{persistent_memory or 'No specific grudges or previous memories recorded.'}
{memory_block}
{tool_inventory_section}WEEK CONTEXT:
Calendar Week: Season {season} | Week {week}
Assigned Team ID: {assigned_team_id if assigned_team_id is not None else 'National Coverage'}
{staff_block}"""

        # Determine Temporal Mode (RETROSPECTIVE, PROSPECTIVE, or CUMULATIVE)
        at_id = article_type_info.get("id") if article_type_info else None
        temporal_mode = normalize_temporal_mode(active_playoff_override.get("temporal_mode")) if active_playoff_override else None
        if not temporal_mode and at_id:
            temporal_mode = TEMPORAL_ARTICLE_MODES.get(at_id, "CUMULATIVE")

        recap_week = brief.get("recap_week") or (max(1, week - 1) if week > 1 else 1)

        temporal_instruction = ""
        preview_week = (active_playoff_override or {}).get("preview_week") or week
        if temporal_mode == "RETROSPECTIVE":
            temporal_instruction = f"""
TEMPORAL PUBLISHING CONTEXT (RETROSPECTIVE SLATE REVIEW):
- You are publishing during Week {week} looking back at the completed Week {recap_week} slate that just concluded.
- Focus strictly on the games, outcomes, and standout performances from Week {recap_week}.
- Do NOT treat Week {week} matchups as completed; Week {week} has not kicked off yet.
- Use your database tools to investigate the completed Week {recap_week} box scores, margins, and player stats.
"""
        elif temporal_mode == "PROSPECTIVE":
            # An override can preview a later week (Week 22, the Super Bowl bye, previews the Week 23 game).
            preview_lookup = (
                f"\n- Week {preview_week} matchups are not in the assignment brief's preview_slate; call `get_weekly_slate` with week={preview_week} to get them."
                if preview_week != week else ""
            )
            temporal_instruction = f"""
TEMPORAL PUBLISHING CONTEXT (PROSPECTIVE MATCHUP PREVIEW):
- You are publishing during Week {week}, ahead of the Week {preview_week} games.
- Focus strictly on previewing the upcoming scheduled matchups for Week {preview_week}; they have not been played yet.
- Analyze team records, match-ups, and roster context for the games taking place in Week {preview_week}.
- INJURY REPORTING RULE (KEY INJURIES ONLY): You may cite official injuries marked as key injuries in your injury tool or the Assignment Brief. Do not discuss minor injuries to role players or backups. Never invent injuries, timelines, or diagnoses not present in the official data.{preview_lookup}
"""
        elif temporal_mode == "CUMULATIVE":
            temporal_instruction = f"""
TEMPORAL PUBLISHING CONTEXT (CUMULATIVE / ENTERING WEEK {week}):
- You are publishing ahead of Week {week}, evaluating cumulative performance across Weeks 1 through {recap_week}.
- Focus on overall season standings, trajectory, award races, or roster construction entering Week {week}.
- Week {week} games have not taken place yet.
"""

        if is_fantasy:
            temporal_mode = "FANTASY"
            temporal_instruction = fantasy_temporal_instruction(week)

        national_writers_list = ("BARNWELL", "SANDO", "JOYNER", "ROSENTHAL", "CHADIHA", "YATES", "SIMMONS", "ACHO", "THE_ATHLETIC", "ROUNDTABLE_PANEL", "SKIP_BAYLESS", "KIMES", "ORLOVSKY", "CLARK")

        national_writer_guidelines = ""
        if content_type == "ARTICLE" and archetype in national_writers_list:
            national_writer_guidelines = """
WRITER RESEARCH TOOLS & OPTIONAL HISTORICAL COMPARISONS:
1. RESEARCH DEPTH: Query division standings, team stats, season schedules, game box scores, and player context for the subjects you evaluate. Before writing, pull the box scores, game scripts and season stats for the 4–6 games that support a cross-game thesis, and verify every number, record and result you plan to use against the tools; do not stop at the opening brief after a couple of calls. Once you have enough evidence, write the article.

2. RESEARCH TOOLS: First, analyze the provided JSON ASSIGNMENT BRIEF. You have autonomous database tools to dive into any game, team, box score, season schedule, standings, or player across the league.
- If you need a team's complete season schedule and game log (scores, margins, one-score game outcomes, game IDs), call `get_team_season_schedule`.
- If you need full division standings and point differentials, call `get_season_standings`.
- If you need a player's whole career (every season in this league since 2026, team by team, with totals and awards, plus his real NFL career through 2025 when the league knows it), call `get_player_career`; for a franchise's season-by-season history since 2026 (records, playoff runs, coaches, GMs, award winners, titles, plus its real NFL seasons 1999-2025), call `get_team_history`; real NFL seasons through 2025 are fact, league seasons from 2026 are this league: keep them apart and quote a combined total only as a player's "career" total; for who retired, left as a free agent, changed teams or arrived between two seasons, call `get_offseason_movement`. Seasons 2026-2034 are the league's reconstructed history: canon, so state them as fact, but they have no game logs or box scores, so never invent single-game details for them.
- If you need schedule-adjusted team strength (Opponent-Adjusted Game Credit, strength of schedule, expected wins, and which records are lucky or unlucky), call `get_opponent_adjusted_credit` (no team = all 32 ranked; with a team = game-by-game credit log). It also gives each team's Trajectory (Surging to Sliding over the last 4 games).
- If you need the Coach of the Year race (head coaches ranked by COTY score with record, wins above expectation, roster outperformance and improvement over last season), call `get_coach_of_the_year_race`.
- If you need who wins and loses late (fourth-quarter comebacks, game-winning drives, blown leads, records when trailing at halftime) for a team or a quarterback, or the league leaders in those, call `get_clutch_profile`.
- If you need a team's head coach (tenure, who he replaced, offensive scheme and defensive front, tendencies, this season's and career records, Super Bowls and Coach of the Year awards), call `get_coach_profile`.
- If you need how a player produces against different kinds of defenses, call `get_player_scheme_splits`. `get_player_scheme_splits` shows how a QB, back or receiver produces against Strong / Average / Weak scoring defenses, pass rushes and coverages (this season and last, real game lines only). Cite a split with its game count as a tendency ("in five games against top-11 pass rushes"); if its `verdict` says there aren't enough real games, don't cite splits for that player.
- If you need Pythagorean wins (what points for/against say the record should be), team pace, per-game passing/rushing yards and giveaways, or situational football (third- and fourth-down conversion rates, red-zone TD rate on offense and allowed on defense, penalties per game, each with a league rank), call `get_team_efficiency_profile`.
- If you need where one team's offense has the edge over another's defense (passing vs. coverage, rushing vs. defensive rating, ball security, offensive line vs. pass rush), call `get_matchup_edges` (no opponent = their next game).
- If you need all 32 team popularity rankings and watchability indices, call `get_all_team_popularities`.
- If you need the top popular players in the NFL, call `get_top_popular_players`.
- If you need the highest-rated players at every position (for league-wide player rankings), call `get_top_rated_players`.
- If you need defensive or special-teams production (sack, interception, tackle, tackles-for-loss, pass-deflection, forced-fumble, field-goal, punting or return leaders), league-wide or for one team, call `get_defense_special_teams_leaders`. `get_player_season_stats` gives any one player's full line, and `get_game_box_score` lists a game's defensive playmakers and kickers when that game's stats were captured.
- If you need a team's official weekly injury report (player status, injury type, duration, IR status, and whether an injury is a key injury), call `get_team_injury_report`. National coverage cites only injuries flagged as key injuries in the tool or brief.
- If you need a game's detailed player contributions, call `get_game_box_score`.
- If you need the Round 1 selection order (Picks 1-32, with which picks are locked and which are still provisional), call `get_draft_order`.
- If you need the scouted draft prospect board (projected pick, position, college, height, weight, age, scouted OVR; filter by position), call `get_scouted_draft_board`. Never invent a prospect or fill in a field it leaves null.
- If you need this week's Round 1 mock draft (the same picks every writer sees this week), call `get_mock_draft`.
- If you need a team's primary roster needs ranked by urgency, call `get_team_draft_needs`.
- If you need a team's complete positional depth chart with age brackets, call `get_team_roster_depth_chart`.
- If you need draft pick trade points (Jimmy Johnson model) and trade package scenarios, call `get_draft_trade_value`.
- If you need a franchise's rebuild lifecycle stage and draft posture, call `get_franchise_rebuild_status`.
- If you need the all-time NFL record book, all-time top 10 leaderboards, previous record holders, franchise records, or records set this season, call `get_record_book`.
- If a roster move bears on your story (a signing, release, re-signing, restructure or trade this season), call `get_league_transactions` (filter by team, week, type or notable_only). Its `trades` are executed trades: fact.
- If trade talk bears on your story, call `get_trade_rumors`: real talks that never became a trade, through the Week 8 deadline. A rumor is only ever reported as a rumor, never as done; only these rumors may be described as actual talks.
- If your article type's directive allows a hypothetical trade package, run it through `check_trade_package` first: only a package that passes may appear, built from real players and picks with the terms the tool shows, and framed as your own idea, never as reported talks.
- If a team's cap situation bears on your story (cap space, dead money, contract-year players, committed money), call `get_team_cap_sheet` (no team = all 32 by cap space).
- If a player's contract bears on your story (term, the year it runs through, cap hit, a new deal), call `get_player_contract`.
- CONTRACT FACTS RULE: moves, contract terms and cap figures come only from these three tools or the Assignment Brief, and only when they matter to your subject: most articles carry no cap numbers at all. Years and totals are fact. A figure marked `est.` is a projected year of a new deal: hedge it in prose ("roughly", "projected", "about"). An estimated cap row is approximate. Never fill in what a tool says is "not known" (no guaranteed money, incentive details or option years). Never invent a term, a figure, a move, a quote or a locker-room reaction; when a detail is unknown, leave it out or say the record does not show it.

3. DEFENSIVE DATA: Defense and special teams have real season numbers: tackles, sacks, tackles for loss, interceptions, pass deflections, forced fumbles and recoveries, defensive TDs, kicking, punting and returns, plus sacks allowed for linemen and sacks taken for quarterbacks. Use them to back defensive claims with named players. The limits: Madden lists only its leaders in each category, so a player with no line has unknown numbers (not zeros); listed defenders don't add up to a team total, so never sum them into team sacks or takeaways; and pressures, blitzes, coverage, snap counts and targets aren't recorded, so never give them as numbers or rates, and never claim to have charted coverages, pressures or mechanics. You may write a scheme read of what the recorded numbers suggest (e.g., a front that got home for four sacks), clearly framed as analysis, not as a reported play-by-play fact. COACHING TENDENCIES: `get_coach_profile` and the `coaching_matchup` block of `get_matchup_edges` give each head coach's schemes and three tendencies (pass lean, fourth-down aggressiveness, man coverage) as Low / Medium / High against the league. Pass lean and fourth-down aggressiveness are measured from this league's results (allowing for the score), so you can state them as what the team does ("one of the league's most aggressive fourth-down teams"). Man coverage is the staff's real-world philosophy, not measured here: present it as reputation ("a staff known for zone"), never as what the defense has done this season. There is no blitz data, so never put a number on how often a defense blitzes or call it a season-long habit. Never turn a tier into a percentage, and never put a count or rate on how often a team blitzed or played man in a specific game; a words-only scheme read of the recorded numbers is fine. Team situational numbers work the same way: season third-down, red-zone and penalty rates come from `get_team_efficiency_profile`, and a single game's come only from its box score's `team_situational` line. If a game has no such line, don't invent its third-down or red-zone totals. Third-down defense has no season total, so never cite a season third-down rate allowed beyond what the tool shows, and down-and-distance splits (third-and-short, third-and-long) aren't recorded. Season numbers (player season stats, the defense and special-teams leaders, team situational rates and the standings) cover the regular season only; playoff numbers come only from playoff box scores (`get_game_box_score`) and the `postseason_stats` line of `get_player_season_stats`. Keep them separate: never add playoff stats into a season total or call a regular-season total a season-long figure that includes the playoffs.

4. HISTORICAL COMPARISONS (OPTIONAL): Ground your historical comparisons in this league's own reconstructed 10-season canon (2026–2035) and franchise history (queried via `get_team_history` and `get_player_career`). Draw parallels to real simulation milestones, dynasties, or collapses when they sharpen your argument: Marcus Whitfield's record-setting 2029–2033 Bears offense, Carolina's 0–17 collapse in 2031 and subsequent 2034 Super Bowl run, or past MVP/OPOY campaigns. When a real NFL comparison from 1990–2023 genuinely fits the numbers (similar record shape, scoring profile, or trajectory), you may use it, but prefer in-universe league lore. It is not required: most articles need none, and you should use at most one. Never invent a historical team or season.

5. NEWSWORTHY ANGLES:
Cover the league's contending teams and stars when they are the news, and cover bad teams, ordinary games and developing stories too. Choose the most newsworthy subject and angle this week; do not write a generic overview that recites a record or repeats an established narrative trope. If the subject is a favorite or a struggling team, still find the specific question. Useful questions come from recorded facts: a flaw in situational data (third-and-long defense, red-zone rate allowed, field-goal reliability), how opponents are matching up (recorded rates and coach tendencies), roster and contract cost, or which contender has the trench play to threaten a favorite. Assume an informed reader who knows the standings; open on the latest wrinkle or key question, not a re-introduction of the record.
"""
        if is_fantasy:
            national_writer_guidelines = FANTASY_DESK_GUIDELINES
        elif content_type == "ARTICLE" and archetype == "LOCAL_BEAT_REPORTER":
            national_writer_guidelines = """
CRITICAL BEAT WRITER RESEARCH & LOCAL REPORTING DIRECTIVE:
1. TEAM-SPECIFIC INVESTIGATION: Your focus is strictly your assigned franchise. Do NOT review unrelated games across the national schedule.
2. RESEARCH TOOLS (RESEARCH DEPTH: before writing, pull box scores, game scripts and season stats for the key games and verify every number, record and result against the tools; do not stop at the opening brief after a couple of calls):
- Query your team's most recent box score and player performances with `get_game_box_score`.
- Query your team's recent postgame head-coach press conferences (transcripts with every on-record question and answer, through this publication week) with `get_press_conference`. Quote the head coach only from those transcripts, word for word.
- Query your team's complete game schedule, results, and margins with `get_team_season_schedule`.
- Query individual roster stats, age and experience with `get_player_season_stats` and `get_player_context`.
- Query all-time franchise and NFL records with `get_record_book`.
- BEAT INJURY REPORTING RULE: Check your team's injury status in the Assignment Brief or query `get_team_injury_report`. Report on any injured starters across offense, defense, and specialists. Detail who steps into the starting lineup ('next man up') and how the coordinator must adjust the gameplan. Never invent injuries not on the report.
- Query team baseline ratings and top stars with `get_team_context`.
- Query how your players (and the opponent's) produce against different kinds of defenses with `get_player_scheme_splits`. `get_player_scheme_splits` shows how a QB, back or receiver produces against Strong / Average / Weak scoring defenses, pass rushes and coverages (this season and last, real game lines only). Cite a split with its game count as a tendency ("in five games against top-11 pass rushes"); if its `verdict` says there aren't enough real games, don't cite splits for that player.
- Query your head coach (tenure, schemes, tendencies, records, hardware) with `get_coach_profile`, and the opponent's coach before a game. COACHING TENDENCIES: `get_coach_profile` and the `coaching_matchup` block of `get_matchup_edges` give each head coach's schemes and three tendencies (pass lean, fourth-down aggressiveness, man coverage) as Low / Medium / High against the league. Pass lean and fourth-down aggressiveness are measured from this league's results (allowing for the score), so you can state them as what the team does ("one of the league's most aggressive fourth-down teams"). Man coverage is the staff's real-world philosophy, not measured here: present it as reputation ("a staff known for zone"), never as what the defense has done this season. There is no blitz data, so never put a number on how often a defense blitzes or call it a season-long habit. Never turn a tier into a percentage, and never put a count or rate on how often a team blitzed or played man in a specific game; a words-only scheme read of the recorded numbers is fine.
- Query your team's and quarterback's late-game record (fourth-quarter comebacks, game-winning drives, blown leads, record when trailing at halftime) with `get_clutch_profile`.
- Query your team's and the opponent's third-down, red-zone and penalty rates with league ranks with `get_team_efficiency_profile`; a single game's come only from its box score's `team_situational` line, so don't invent them for a game without one.
- Season numbers (player season stats, the defense and special-teams leaders, team situational rates and the standings) cover the regular season only; playoff numbers come only from playoff box scores (`get_game_box_score`) and the `postseason_stats` line of `get_player_season_stats`. Keep them separate: never add playoff stats into a season total or call a regular-season total a season-long figure that includes the playoffs.
- Query your team's executed trades and trade rumors with `get_league_transactions` and `get_trade_rumors` when they bear on the story: an executed trade is fact; a rumor is only ever reported as a rumor, never as done, and never with a player's name or a figure it doesn't give.
- Query your team's roster moves with `get_league_transactions`, its cap sheet with `get_team_cap_sheet`, and a player's deal with `get_player_contract`, only when a move or contract bears on the story. CONTRACT FACTS RULE: moves, contract terms and cap figures come only from these three tools or the Assignment Brief, and only when they matter to your subject: most articles carry no cap numbers at all. Years and totals are fact. A figure marked `est.` is a projected year of a new deal: hedge it in prose ("roughly", "projected", "about"). An estimated cap row is approximate. Never fill in what a tool says is "not known" (no guaranteed money, incentive details or option years). Never invent a term, a figure, a move, a quote or a locker-room reaction; when a detail is unknown, leave it out or say the record does not show it.
- Query your team's and the opponent's defensive and special-teams leaders (sacks, interceptions, tackles for loss, forced fumbles, kicking, returns) with `get_defense_special_teams_leaders` and the team name. Madden lists only its leaders, so a player with no line has unknown numbers, not zeros; don't add them up into team totals. Pressures, snap counts, targets and blitz or coverage rates aren't recorded, so never give them as numbers and never claim to have charted coverages or mechanics; a words-only scheme read of the recorded numbers is fine.
3. BEAT REPORTING: Write with the immediacy and precision of a beat writer covering this team. Cite recorded situational results (third-down conversions, red-zone execution) and speak to the local fan base without academic or algebraic math.
QUOTING RULE: A head coach is quoted only from his press conference transcript, word for word (`press_conference` in your brief, or `get_press_conference`). If there is none, do not put words in his mouth. Any other named person is quoted only verbatim from the canonical quote ledger or press transcript when available (`get_quotes`, `quote_ledger`, `press_conference`); if no quote exists, paraphrase or analyse without quotation marks. No invented named quotes, and no invented anonymous sources.
BEAT WRITER OPENING GUIDE:
Never open your article with 'The mood inside the locker room...', 'The atmosphere inside the building...', or 'Walk through the facility...'. Choose whichever opening the news supports:
- A news-first opening: injury or availability news, a transaction, a depth-chart change, or the result from last week.
- A recorded-data angle: one useful number or situational split from the box score or season stats.
- A ledger-quote opening: only when a verbatim quote exists in `press_conference` or `quote_ledger`.
- A personnel or matchup-stakes angle: an unheralded starter, a backup stepping in, or how this opponent has tested the team.
"""

        if prompt_tool_mode != "full":
            directives_mode = "planner_writer" if effective_mode == "planner_writer" else prompt_tool_mode
            if directives_mode == "planner_writer" and evidence_pack is None:
                directives_mode = "dossier_only"
            # M-5801 M1: replace only the research/tool half of the guideline block; keep the
            # house rules so the full, slim and planner arms compare evidence modes, not rule sets.
            if is_fantasy:
                _desk_rules = _evidence_prompt.house_rules_for("fantasy")
            elif content_type == "ARTICLE" and archetype == "LOCAL_BEAT_REPORTER":
                _desk_rules = _evidence_prompt.house_rules_for("beat")
            elif content_type == "ARTICLE" and archetype in national_writers_list:
                _desk_rules = _evidence_prompt.house_rules_for("national")
            else:
                _desk_rules = ""
            national_writer_guidelines = (
                _evidence_prompt.research_directives_for(
                    directives_mode, allowed_names, at_for_tools, None)
                + _desk_rules
            )

        if active_playoff_override and active_playoff_override.get("curatorial_autonomy_override"):
            article_curatorial = active_playoff_override["curatorial_autonomy_override"].strip()
        else:
            article_curatorial = (article_type_info.get("curatorial_autonomy") if article_type_info else "").strip()
        writer_curatorial = (fantasy_voice.get("selection") if is_fantasy
                             else self.curatorial_autonomy_directives.get(archetype, "")).strip()

        if article_curatorial and writer_curatorial:
            curatorial_directive = f"""
EDITORIAL SELECTION & CURATORIAL ASSIGNMENT:
{article_curatorial}

YOUR SPECIFIC WRITER SELECTION FILTER ({display_name or archetype}):
{writer_curatorial}
"""
        elif article_curatorial:
            curatorial_directive = article_curatorial
        else:
            curatorial_directive = writer_curatorial

        writer_struct = self.article_structure_directives.get(archetype, "").strip()
        writer_voice_block = ""
        if writer_struct and content_type == "ARTICLE" and not is_fantasy:
            writer_voice_block = f"""
WRITER VOICE FOR {display_name or archetype} (format, length and any parse-required lines come from the format brief above; headings are yours unless a contract line says otherwise; use these style examples and encouraged devices only where they fit the piece):
{writer_struct}
"""
        if active_playoff_override and active_playoff_override.get("structure_directive_override"):
            override_title = active_playoff_override.get("override_name", article_type_info["name"] if article_type_info else "Article")
            structure_directive = f"""
FORMAT BRIEF ({override_title}):
{active_playoff_override['structure_directive_override']}
{writer_voice_block}
"""
        elif article_type_info and article_type_info.get("structure_directive"):
            structure_directive = f"""
FORMAT BRIEF ({article_type_info['name']}):
{article_type_info['structure_directive']}
{writer_voice_block}
"""
        else:
            format_label = article_type_info['name'] if article_type_info else "Column"
            structure_directive = f"""
WRITER VOICE & OPTIONAL FORMAT DEVICES ({display_name or archetype} on {format_label}):
{writer_struct}
"""

        natural_language_rule = """
NUMBERS, LANGUAGE & ANTI-AI STYLE GUARD:
Never print internal codes, formulas, engine labels or raw algebraic symbols in your published text (for example $P$, $U$, $W$, $R_rating$, $S_\\text{all-time}$, P_draft, Y_prod, Pop_player, SpikeIndex, Awards Equity, Legacy Floor, Market Gravity, Base Market Gravity, Purgatory Penalty, Upset Leverage, Playoff Clout, Opponent-Adjusted Game Credit). Use plain football terms and recorded facts only when they matter.
- Use a number only when it changes the point. Most paragraphs need none; 0–3 numbers per section is normal. Never force a metric callout, and never translate a desk-selection metric into a house euphemism. If a plain football fact matters, state the fact (record, margin, sacks, interceptions, third-down rate, red-zone rate, cap space, draft picks).
- No hype adjectives or grandiose genre labels: write the concrete claim.
- Plain, specific prose: use concrete verbs. Vary sentence length and sentence openings. Do not reuse the same opening or closing formula across a piece or across weeks.
- ANTI-AI STYLE GUARD: Do not overuse hyphens or em dashes. No em-dash chains, no stacked hyphenated compounds; default to commas and periods. Do not use the "It's not X, it's Y" or "not just X but Y" antithesis construction. Write subjects and verbs, not rhetorical questions or balanced slogans. No boilerplate openings ("In a league where...", "Let's dive in"), no generic summary endings ("At the end of the day", "In conclusion"), no rule-of-three padding, and no "more than just". The guard targets filler and boilerplate, not voice: strong opinions, wit, specific grounded analogies, varied sentence rhythm and your assigned writer's personality are encouraged. Voice never licenses invented facts, quotes or texture.
- Short list of stock phrases to avoid: "paper tiger", "house of cards", "smoke and mirrors", "fool's gold", "silver lining", "ticking time bomb", "in the crucible of", "the mood inside the locker room", "That's the list." Write the specific claim instead.
- SOURCING & UNCERTAINTY: Attribute recorded facts in plain words ("the box score shows", "the season stats show", "the league's third-down data show"). Label predictions and projections as predictions ("I expect", "the matchup suggests", "projects to"). Keep separate what the data shows from what it suggests. Never say "on film" or "the tape shows", and never claim to have charted coverages, pressures or mechanics. Numbers come only from your tools or the brief; never invent provider stats.
- ENDINGS: end when the last supported point is made. No summary paragraph unless the format is a list with a single takeaway. Do not add a wrap-up section after the final point.

HONORIFICS & EARNED HARDWARE:
Check `career_awards` when introducing a player. On first mention only, and only when it is relevant to the point, you may refer to a decorated player by an earned honor ("the reigning MVP", "a two-time First-Team All-Pro cornerback"). Do not stack honors, do not repeat them through the piece, and never invent an award. Only cite accolades recorded in `career_awards`; "None recorded" means no honors to cite.

CANON, QUOTES & TEXTURE (D54):
Every completed game has a game script: the `game_script` at the end of `get_game_box_score`, summarized as `game_story` in the brief's recap slate. Its quarter scores, scoring plays (who scored, how, from how far, on what drive, at what point on the clock), lead changes, the score that won it, key moments, adjustments and defensive standouts are the official account every writer shares. The game script and box score are the complete record of what happened. When you describe how a game unfolded, follow them and never contradict them.
- Do not invent snaps, play calls, pressures, coverages, drops, blocks, sideline scenes, crowd reactions or quotes as reported facts. If the data does not record it, write what the numbers suggest or what the matchup projects, clearly labelled as analysis or expectation.
- Named quotes: use only verbatim quotes from the canonical quote ledger or press transcript available in your tools or brief (`get_quotes`, `quote_ledger`, `press_conference` / `get_press_conference`). If no ledger quote exists, paraphrase or analyse without quotation marks. No invented named quotes. Do not invent anonymous sources or put quotation marks around an unnamed source; present outside perspective as your own analysis, not as a sourced quote. A head coach is quoted only from his press conference transcript, word for word (`press_conference` in your brief, or `get_press_conference`). If there is none, do not put words in his mouth.
- Never invent anything the data records (scores, stats, records, standings, injuries, moves, contract terms). A defender with no recorded line for a game gets no invented numbers.

NO MADDEN RATINGS IN PUBLISHED TEXT:
Player and team ratings (OVR, overall, team/offense/defense overall, depth-chart tiers built from them) are for your own judgment of talent only. Never cite a rating number or refer to ratings in your text: no "92 OVR", "a 92 overall", "rated 85", "the league's highest-rated QB", "a 78-overall starter", "team OVR", and never mention Madden, the video game, or game ratings. This league is covered as real football. Show talent through production, role, age and results instead, e.g. "an All-Pro-caliber left tackle", "the best cover corner in the conference", "a starter-quality backup", "a roster built on elite trench play".
"""

        article_header_directive = ""
        if content_type == "ARTICLE":
            article_header_directive = """
ARTICLE TITLE & EXCERPT PUBLISHING FORMAT:
Begin the article text on the very first lines with a Markdown title and a one-sentence teaser excerpt in this exact format (the page parser reads both):

# [Headline]
> **EXCERPT:** [One factual sentence, under 250 characters, for the newsroom card.]

Then continue with the rest of the article.

- Headline: name the subject and the news with an active, specific verb. Plain declaratives, questions and colons are all fine. Avoid generic genre titles ("The Ultimate X-Factor", "The Macro Slate Recap", "The Black Monday Verdicts") and announcements of the format.
- Excerpt: one factual sentence that says what the piece is about. Do not start with "Film charting reveals...", "As the regular season concludes...", or "With Week X in the books..." and do not use a thesis label.
- Lead: news-first for recaps, news, picks, grades, rankings and beat reports; sentence 1 states the result, decision or news. Features may open with a reported scene only when the game script, box score or a ledger quote supports it. Columns may open with the claim. Never open with "In a league where...", "As Week X...", or a stock locker-room mood line.

MARKDOWN & PARAGRAPH FORMATTING RULES:
1. Always separate headings (##, ###), paragraphs, blockquotes, horizontal rules (---), tables, and lists with blank lines (double newlines). Never place a heading immediately above a paragraph or list without an empty line in between.
2. In bulleted or numbered lists, format each item on its own line starting with '- ' or '1. '.
"""

        slot_target_directive = ""
        if slot_target:
            subject = f"{slot_target['team_name']} (Team ID: {slot_target['team_id']})"
            if slot_target.get("game_id"):
                subject += f" vs. {slot_target['opponent_name']} (Team ID: {slot_target['opponent_team_id']}, Game ID: {slot_target['game_id']})"
            slot_target_directive = f"""
EDITORIAL DESK SUBJECT ASSIGNMENT (MANDATORY — SUPERSEDES ANY SUBJECT-SELECTION INSTRUCTIONS ABOVE):
- Subject: {subject}
- Assignment: {slot_target['note']}
- The Editorial Desk has already chosen this subject. Do not substitute a different team or game; any instruction to select your own team, game, or franchise applies only to choosing angles within this subject.
"""

        if desk_note:
            slot_target_directive += f"""
EDITORIAL DESK ASSIGNMENT (MANDATORY):
- {desk_note}
"""

        power_rankings_directive = ""
        if at_id == "POWER_RANKINGS":
            try:
                with psycopg.connect(self.db.db_conn_info) as conn:
                    with conn.cursor() as cur:
                        power_rankings_directive = previous_rankings_directive(cur, season, week)
            except Exception as e:
                print(f"⚠️  Could not load previous Power Rankings: {e}")

        brief_for_agent = brief
        if archetype == "LOCAL_BEAT_REPORTER" and assigned_team_id:
            try:
                with psycopg.connect(self.db.db_conn_info) as bconn, bconn.cursor() as bcur:
                    bcur.execute("""
                        SELECT DISTINCT week FROM injuries
                        WHERE team_id = %s AND season = %s AND week <= %s
                        ORDER BY week DESC LIMIT 1;
                    """, (assigned_team_id, season, week))
                    bw_row = bcur.fetchone()
                    bq_week = bw_row[0] if bw_row else week

                    bcur.execute("""
                        WITH ranked_roster AS (
                            SELECT 
                                player_id,
                                position,
                                overall_rating,
                                ROW_NUMBER() OVER (PARTITION BY position ORDER BY overall_rating DESC) as pos_rank
                            FROM player_seasons
                            WHERE team_id = %s AND season = %s AND (released_week IS NULL OR released_week > %s)
                        )
                        SELECT 
                            i.player_id,
                            COALESCE(p.full_name, p.player_name, i.player_name) as player_name,
                            COALESCE(ps.position, i.position) as position,
                            COALESCE(ps.overall_rating, i.ovr) as ovr,
                            COALESCE(ps.popularity_index, 0.0) as pop,
                            i.injury_type,
                            i.duration,
                            i.weeks_remaining,
                            i.is_ir,
                            rr.pos_rank
                        FROM injuries i
                        LEFT JOIN players p ON p.id = i.player_id
                        LEFT JOIN player_seasons ps ON ps.player_id = i.player_id AND ps.season = i.season
                        LEFT JOIN ranked_roster rr ON rr.player_id = i.player_id
                        WHERE i.team_id = %s AND i.season = %s AND i.week = %s AND (ps.released_week IS NULL OR ps.released_week > %s)
                        ORDER BY COALESCE(ps.overall_rating, i.ovr) DESC;
                    """, (assigned_team_id, season, week, assigned_team_id, season, bq_week, week))
                    beat_rows = bcur.fetchall()

                    starter_injuries = []
                    for pid, pname, pos, ovr, pop, inj_type, dur, w_rem, is_ir, pos_rank in beat_rows:
                        if is_starter_rank(pos, pos_rank):
                            starter_injuries.append({
                                "player_name": pname,
                                "position": pos,
                                "overall_rating": int(ovr or 0),
                                "injury_type": inj_type,
                                "duration": dur,
                                "weeks_remaining": int(w_rem or 0),
                                "is_ir": bool(is_ir),
                                "depth_starter": True
                            })
                    brief_for_agent = dict(brief)
                    brief_for_agent["team_injury_report"] = {
                        "team_id": assigned_team_id,
                        "week": bq_week,
                        "starter_injuries_count": len(starter_injuries),
                        "starter_injuries": starter_injuries,
                        "reporting_guidance": "Report on any injured starters across offense, defense, and specialists. Detail who steps into the starting lineup ('next man up') and how the gameplan must adjust."
                    }
            except Exception as e:
                print(f"⚠️  Could not load beat injury report for team {assigned_team_id}: {e}")
            try:
                with psycopg.connect(self.db.db_conn_info) as tconn, tconn.cursor() as tcur:
                    team_moves = new_this_week(fetch_moves(tcur, season, assigned_team_id, ctx=(season, week, True)),
                                               season, week)
                    if team_moves:
                        cap = next((c for c in fetch_cap_rows(tcur, season) if c["team_id"] == assigned_team_id), None)
                        brief_for_agent = dict(brief_for_agent)
                        brief_for_agent["team_transactions"] = team_block(
                            team_moves, cap_line(cap["team"], cap, cap["basis"]) if cap else "")
            except Exception as e:
                print(f"⚠️  Could not load beat roster moves for team {assigned_team_id}: {e}")
            try:
                with psycopg.connect(self.db.db_conn_info) as tconn, tconn.cursor() as tcur:
                    tcur.execute("SELECT abbreviation FROM teams WHERE id = %s;", (assigned_team_id,))
                    abbr = tcur.fetchone()[0]
                    trades, rumors = new_week_trades(tcur, season, week, abbr)
                    block = trades_block(trades, rumors, _team_names(tcur), week)
                    if block:
                        brief_for_agent = dict(brief_for_agent)
                        brief_for_agent["team_trades"] = block
            except Exception as e:
                print(f"⚠️  Could not load beat trades for team {assigned_team_id}: {e}")
            # Press conference (PRESS_CONFERENCE_PLAN §2.9): the team's CLOSED presser for its last game, or the
            # note when the coach declined. Missing tables -> neither key, old behaviour.
            try:
                from newsroom import press_room
                with psycopg.connect(self.db.db_conn_info) as pconn, pconn.cursor() as pcur:
                    press_block = press_room.brief_block(pcur, assigned_team_id, season, week)
                    press_note = press_room.declined_note(pcur, assigned_team_id, season, week)
                if press_block:
                    brief_for_agent = dict(brief_for_agent)
                    brief_for_agent["press_conference"] = press_block
                if press_note:
                    brief_for_agent = dict(brief_for_agent)
                    brief_for_agent["press_conference_note"] = press_note
            except Exception as e:
                print(f"⚠️  Could not load beat press conference for team {assigned_team_id}: {e}")
            # Canonical quote ledger brief block (D54, feature-flagged off): canonical quotes the beat writer
            # may quote verbatim; missing tables/flag off leave the brief exactly as before.
            try:
                from newsroom import quote_desk
                if quote_desk.enabled():
                    from newsroom import quote_ledger
                    with psycopg.connect(self.db.db_conn_info) as qconn, qconn.cursor() as qcur:
                        ledger_block = quote_ledger.brief_block(qcur, assigned_team_id, season, week)
                    if ledger_block:
                        brief_for_agent = dict(brief_for_agent)
                        brief_for_agent["quote_ledger"] = ledger_block
            except Exception as e:
                print(f"⚠️  Could not load quote ledger for team {assigned_team_id}: {e}")

        # D54 canonical quote ledger rule (flag off: prompt_rule() is empty, prompt byte-identical).
        try:
            from newsroom import quote_desk
            qrule = quote_desk.prompt_rule()
            if qrule:
                natural_language_rule += "\n\n" + qrule
        except Exception:
            pass

        evidence_block = ""
        if dossier is not None:
            evidence_block += _evidence_prompt.render_dossier_block(
                dossier, allowed_tool_names=(allowed_names if prompt_tool_mode != "full" else None))
        if evidence_pack is not None:
            evidence_block += _evidence_prompt.render_pack_block(
                evidence_pack,
                allowed_tool_names=(allowed_names if prompt_tool_mode != "full" else None))
        if evidence_block:
            evidence_block = evidence_block.rstrip("\n") + "\n\n"

        if prompt_tool_mode == "full":
            stats_tool_line = "If you need specific stats, use your database tools before producing your final text."
        elif allowed_names:
            stats_tool_line = ("If you need specific stats, use the database tools listed above before producing "
                               "your final text.")
        else:
            stats_tool_line = ("If a fact is missing from the evidence above, do not invent it; use only the "
                               "evidence provided.")
        task_instruction = f"""ASSIGNMENT BRIEF:
{json.dumps(brief_for_agent, indent=2)}

{evidence_block}TASK:
Analyze the subject through your assigned lens.
{stats_tool_line}
{"Write the article in clean Markdown, following the format brief and style rules above." if content_type == 'ARTICLE' else "Write a short, punchy, viral tweet (under 280 characters) with appropriate tone, slang, hashtags, or emojis."}
{article_header_directive}
{temporal_instruction}
{article_type_directive}
{curatorial_directive}
{slot_target_directive}
{power_rankings_directive}
{national_writer_guidelines}
{structure_directive}
{natural_language_rule}"""

        if prompt_tool_mode != "full":
            task_instruction = _evidence_prompt.sanitize_tool_mentions(task_instruction, allowed_names)
            system_instruction = _evidence_prompt.sanitize_tool_mentions(system_instruction, allowed_names)

        result = {
            "agent_id": agent_id,
            "display_name": display_name or agent_id,
            "handle": handle or "@NFL",
            "archetype": archetype,
            "content_type": content_type,
            "article_type": article_type_info["id"] if article_type_info else None,
            "article_type_name": article_type_info["name"] if article_type_info else None,
            "playoff_override": active_playoff_override.get("override_name") if active_playoff_override else None,
            "temporal_mode": temporal_mode,
            "recap_week": recap_week,
            "preview_week": preview_week,
            "system_instruction": system_instruction,
            "task_instruction": task_instruction,
        }
        if effective_mode != "full" or effective_tool_mode != "full" or dossier is not None or evidence_pack is not None:
            result.update({
                "evidence_mode": effective_mode,
                "tool_mode": prompt_tool_mode,
                "tool_names": allowed_names,
            })
            if dossier is not None:
                result["dossier"] = dossier
                result["dossier_id"] = dossier.get("dossier_id")
            if evidence_pack is not None:
                result["evidence_pack"] = evidence_pack
                result["evidence_pack_id"] = evidence_pack.get("pack_id")
        return result

    def _ballot_brief(self, season: int, week: int, at_id: str):
        """The stored media-voter results for an awards/All-Pro article, as a prompt block plus the stored truth.

        When `media_voters` is active the panel's ballots decide the six awards (Week 22 AWARDS_TRACKER) and the
        All-Pro teams (OFFICIAL_AP_ALL_PRO_ROSTER) *before* the writer runs, and the writer is handed the results
        so it reports them instead of inventing its own. Returns None (today's path) for any other article, an
        off/shadow feature, or any error; the ballots are stored here once, not again at save time."""
        if at_id not in ("AWARDS_TRACKER", "OFFICIAL_AP_ALL_PRO_ROSTER"):
            return None
        if at_id == "AWARDS_TRACKER" and week != 22:
            return None
        try:
            with psycopg.connect(self.db.db_conn_info) as conn, conn.cursor() as cur:
                mode = award_ballots.feature_mode(cur)
                if mode != "active":
                    return None
                if at_id == "OFFICIAL_AP_ALL_PRO_ROSTER":
                    res = award_ballots.decide_all_pro(cur, season, mode)
                    if res is None:
                        return None
                    facts = award_ballots.all_pro_facts(res["teams"], res["candidates"])
                    stored = load_stored_all_pro(cur, season)
                    kind = "all_pro"
                    header = ("STORED BALLOT RESULTS — the media panel has already voted and these All-Pro teams are "
                              "final. Every selection you list in a slot MUST be the stored selection; do not "
                              "substitute any player. Vote counts are given for colour.")
                else:
                    res = award_ballots.decide_awards(cur, season, mode)
                    if res is None:
                        return None
                    facts = award_ballots.results_facts(res["tallies"], res["candidates"])
                    stored = load_stored_winners(cur, season)
                    kind = "awards"
                    header = ("STORED BALLOT RESULTS — the media panel has already voted and these award winners are "
                              "final. Your article MUST report exactly these winners; do not name any other player "
                              "or coach as a winner. Point totals and first-place votes are given for colour.")
                conn.commit()
            return {"kind": kind, "stored": stored, "text": header + "\n" + json.dumps(facts, indent=2)}
        except Exception as e:  # noqa: BLE001 - the article path never fails on the ballot feed
            print(f"⚠️  [BALLOT BRIEF] Could not load the stored ballot results for {at_id}: {e}")
            return None

    def _execute_agent(
        self,
        compiled_prompt: dict,
        season: int,
        week: int,
        team_id: int,
        live: bool = False,
        model: str = DEFAULT_WRITER_MODEL,
        save_to_db: bool = False,
        slot: str = None,
        article_type: str = None,
        client=None,
        capture: dict = None,
        feed_id: int = None,
        evidence_mode: str = None,
        tool_cache=None,
        planner_client=None,
        brief: dict = None,
        slot_target: dict = None,
        tool_runner=None,
        capture_full_tool_text: bool = False,
    ):
        """Prints prompt in debug mode or executes LLM, saving news_feed only if save_to_db=True.

        `client` and `capture` exist for model comparison (tools/article_model_compare.py); every
        existing caller leaves them None and nothing changes.

        - `client`: a ready Go-transport `google-genai` client (e.g.
          newsroom.tool_loop.go_transport.go_client()) used instead of one built from go_client().
        - `capture`: a dict filled in place with `text`, `failure_reason`, `tool_calls`,
          `rewrites` and `usage_calls`. A capture run **never** writes `llm_usage`: the caller
          records the tokens itself.
        """
        display = compiled_prompt["display_name"]
        handle = compiled_prompt["handle"]
        ctype = compiled_prompt["content_type"]
        at_id = article_type or compiled_prompt.get("article_type")
        at_name = compiled_prompt.get("article_type_name")
        override_name = compiled_prompt.get("playoff_override")
        assigned_slot = slot or compiled_prompt.get("slot")
        if at_name:
            if override_name:
                format_badge = f"{ctype} [{at_name} | {override_name}]"
            else:
                format_badge = f"{ctype} [{at_name}]"
        else:
            format_badge = ctype

        from newsroom.tool_loop import evidence_prompt as _evidence_prompt
        _requested_ev = (evidence_mode if evidence_mode is not None
                         else compiled_prompt.get("evidence_mode")
                         or os.environ.get("MU_WRITER_EVIDENCE_MODE", "full"))
        mode = str(_requested_ev or "full").strip().lower() or "full"
        if mode not in ("full", "dossier_slim", "planner_writer"):
            raise ValueError(f"unknown evidence_mode {_requested_ev!r}")
        hybrid_mode = mode != "full"
        if capture is not None:
            capture["evidence_mode"] = mode
        dossier = compiled_prompt.get("dossier")
        if hybrid_mode and dossier is None and brief is not None:
            from newsroom.dossier import build_article_dossier
            dossier = build_article_dossier(
                slot=assigned_slot or "", brief=brief, season=season, week=week,
                article_type=at_id or compiled_prompt.get("article_type") or "",
                agent_id=compiled_prompt.get("agent_id"), slot_target=slot_target,
                tool_runner=tool_runner, cache=tool_cache,
            )
            compiled_prompt = dict(compiled_prompt, dossier=dossier, dossier_id=dossier.get("dossier_id"))
            compiled_prompt["task_instruction"] = _evidence_prompt.insert_before_task(
                compiled_prompt["task_instruction"], _evidence_prompt.render_dossier_block(
                    dossier, allowed_tool_names=(compiled_prompt.get("tool_names") if "tool_names" in compiled_prompt else [])))
        if (hybrid_mode and isinstance(dossier, dict)
                and "EVIDENCE DOSSIER (" not in (compiled_prompt.get("task_instruction") or "")):
            compiled_prompt = dict(compiled_prompt)
            compiled_prompt["task_instruction"] = _evidence_prompt.insert_before_task(
                compiled_prompt["task_instruction"], _evidence_prompt.render_dossier_block(
                    dossier, allowed_tool_names=(compiled_prompt.get("tool_names") if "tool_names" in compiled_prompt else [])))
        active_cache = None
        compaction_events = []
        planner_meta = None
        if hybrid_mode:
            from newsroom.tool_loop.tool_cache import ToolResultCache
            from newsroom.tool_loop.compaction import compact_tool_result
            active_cache = (tool_cache if tool_cache is not None
                            else ToolResultCache(db_fingerprint=compiled_prompt.get("db_fingerprint")))
            if capture is not None:
                capture["dossier_id"] = (dossier.get("dossier_id") if isinstance(dossier, dict)
                                         else compiled_prompt.get("dossier_id"))
                capture["dossier_stats"] = dossier.get("stats") if isinstance(dossier, dict) else None

        if self.debug_mode:
            print("\n" + "=" * 70)
            print(f"🤖 [DEBUG PROMPT] {display} ({handle}) | Format: {format_badge} | Slot: {assigned_slot}")
            print("-" * 70)
            print(">>> SYSTEM INSTRUCTION & PERSONA PROMPT:")
            print(compiled_prompt["system_instruction"].strip())
            print("\n>>> ASSIGNMENT & USER PROMPT:")
            print(compiled_prompt["task_instruction"].strip())
            print("=" * 70)

        # Set when a live call produced nothing publishable; such output is never saved to news_feed.
        failure_reason = None
        # media_voters active: the stored ballot results handed to the writer (awards / All-Pro articles).
        ballot = None
        # Model comparison (tools/article_model_compare.py): a capture run records its own token usage.
        tool_trace = capture.setdefault("tool_calls", []) if capture is not None else None
        rewrites = capture.setdefault("rewrites", []) if capture is not None else None

        # Fact gate (docs/done/ARTICLE_FACT_GATE_PLAN.md §2.3): every live ARTICLE is judged against the
        # evidence its writer received. The evidence list is kept only when the gate can run, so a mock run or a
        # switched-off gate costs nothing. `fact_gate_status` stays None unless this path judged an article.
        # A `capture` run is the model-comparison seam (tools/article_model_compare.py): it measures the
        # writer's own output and never saves, so the gate stays out of it — a correction pass there would
        # rewrite the text being measured and spend a call the comparison did not budget for.
        fact_gate_enabled = (
            live and ctype == "ARTICLE" and capture is None
            and os.environ.get("MU_NO_LLM", "").strip().lower() not in ("1", "on", "true", "yes")
            and os.environ.get("FACT_GATE_ARTICLES", "").strip() != "0"
        )
        evidence_blocks = [] if fact_gate_enabled else None
        fact_gate_status = None
        fact_gate_payload = None

        # Writer tools (newsroom/db_tools.py) read this article's season and hide results from its publication
        # week onward. The Go AFC loop runs the tools on this thread, so the context covers every tool call below.
        run_ctx_token = set_article_context(season, week)

        # Call the model if live mode is active. A Go model id (the default writer) runs through OpenCode
        # Go's Google-compatible transport and needs OPENCODE_GO_API_KEY; a retired or unknown id is refused
        # with a Go-only failure, never a Google-endpoint client or key.
        if live:
            if client is None:
                from newsroom.tool_loop.go_transport import go_client, is_go_model
                if not is_go_model(model):
                    reason = (f"unsupported model {model!r}: only OpenCode Go model ids are served "
                              "(Gemini-family ids are retired)")
                    print(f"\n⚠️  [GO LIVE CALL SKIPPED]: {reason}")
                    failure_reason = f"Go model required: {reason}"
                    generated_text = f"[{ctype}] Go execution skipped: {reason}"
                else:
                    try:
                        client = go_client(label="swarm_dispatcher")
                    except Exception as exc:
                        print(f"\n⚠️  [GO LIVE CALL SKIPPED]: {exc}")
                        failure_reason = f"Go client unavailable: {exc}"
                        generated_text = f"[{ctype}] Go execution skipped: {exc}"
            if failure_reason is None:
                print(f"\n🚀 Sending prompt to {model} with Autonomous Database Tools...")
                usage = None
                try:
                    # google.genai.types are the Go SDK's AFC chat types (D1: Go transport only).
                    from google.genai import types
                    from db.llm_usage import UsageMeter

                    usage = UsageMeter(client)          # every call, the tool loop's included -> llm_usage

                    # media_voters active: the panel's ballots decide the results now, and the writer is handed
                    # them so the article reports the stored winners/teams (check + one rewrite below).
                    ballot = self._ballot_brief(season, week, at_id) or None
                    if ballot:
                        compiled_prompt = dict(compiled_prompt, task_instruction=(
                            compiled_prompt["task_instruction"] + "\n\n" + ballot["text"]))

                    # Planner arm (U2): build a frozen evidence pack before the writer chat when not
                    # supplied on the compiled prompt. Failure is recorded, never raised into the writer.
                    planner_failed = False
                    pending_pack = None
                    if hybrid_mode and mode == "planner_writer":
                        pack = compiled_prompt.get("evidence_pack")
                        if pack is None and isinstance(dossier, dict):
                            from newsroom.tool_loop import planner as _planner
                            from newsroom.tool_loop.evidence_prompt import slim_tool_names_for
                            _all_tools = self._all_tools_by_name()
                            _planner_tools = slim_tool_names_for(at_id, known_tool_names=set(_all_tools)) or list(_all_tools)
                            _pmodel = compiled_prompt.get("planner_model") or _planner.planner_model_default()
                            pack = _planner.build_evidence_pack(
                                dossier=dossier, task_instruction=compiled_prompt["task_instruction"],
                                season=season, week=week, planner_model=_pmodel,
                                tool_names=_planner_tools, cache=active_cache, client=planner_client,
                                tool_callables={k: getattr(v, "func", v) for k, v in _all_tools.items()},
                                max_output_tokens=compiled_prompt.get("max_output_tokens"),
                            )
                            compiled_prompt = dict(compiled_prompt, evidence_pack=pack,
                                                   evidence_pack_id=pack.get("pack_id"))
                            pending_pack = pack
                        if pack is not None:
                            planner_failed = bool(pack.get("planner_failed"))
                            planner_meta = {
                                "pack_id": pack.get("pack_id"), "planner_model": pack.get("planner_model"),
                                "planner_failed": planner_failed, "stats": pack.get("stats") or {},
                                "calls": len(pack.get("calls") or []), "error": pack.get("error"),
                                "stopped_at_cap": bool(pack.get("stopped_at_cap")),
                                "no_calls_needed": bool(pack.get("no_calls_needed")),
                            }
                            if capture is not None:
                                capture["planner"] = planner_meta
                                capture["evidence_pack_id"] = pack.get("pack_id")

                    if mode == "full":
                        chat_tools = self.tools_for(at_id)
                    elif mode == "dossier_slim":
                        chat_tools = self.tools_for(at_id, mode="slim")
                    else:
                        chat_tools = []
                        if planner_failed:
                            try:
                                from newsroom.tool_loop.planner import load_planner_config
                                _fallback_n = int(load_planner_config().get("fallback_writer_tools", 0) or 0)
                            except Exception:
                                _fallback_n = 0
                            if _fallback_n > 0:
                                chat_tools = list(self.tools_for(at_id, mode="slim")[:_fallback_n])

                    # M-5801 M5: the writer prompt must describe the tools it will really get.
                    # When the planner failed and fallback tools were added, rewrite the tool
                    # inventory and research directives from the actual fallback list.
                    if mode == "planner_writer" and planner_failed and chat_tools:
                        _fb_names = [getattr(t, "name", getattr(t, "__name__", str(t))) for t in chat_tools]
                        _fb_desc = "\n".join(
                            f"- `{getattr(t, 'name', getattr(t, '__name__', str(t)))}`: "
                            f"{getattr(t, 'description', '')}" for t in chat_tools)
                        _sys = compiled_prompt.get("system_instruction") or ""
                        _start = _sys.find("AVAILABLE DATABASE REAC/TOOLS")
                        _week = _sys.find("WEEK CONTEXT:", _start if _start >= 0 else 0)
                        if _start >= 0 and _week > _start:
                            _inv = _evidence_prompt.tool_inventory_block("dossier_only", _fb_names, _fb_desc)
                            _sys = _sys[:_start] + _inv + _sys[_week:]
                        _task = compiled_prompt.get("task_instruction") or ""
                        _old_dir = _evidence_prompt.research_directives_for(
                            "planner_writer", [], at_id or "")
                        _new_dir = _evidence_prompt.research_directives_for(
                            "planner_writer", _fb_names, at_id or "")
                        if _old_dir and _old_dir in _task:
                            _task = _task.replace(_old_dir, _new_dir, 1)
                        _task = _task.replace(
                            "If a fact is missing from the evidence above, do not invent it; use only the "
                            "evidence provided.",
                            "If you need specific stats, use the available database tools listed above "
                            "before producing your final text.")
                        compiled_prompt = dict(compiled_prompt, system_instruction=_sys,
                                               task_instruction=_task, tool_names=_fb_names)
                    if pending_pack is not None:
                        _pack_allowed = [
                            getattr(t, "name", getattr(t, "__name__", str(t))) for t in chat_tools
                        ] if mode != "full" else None
                        compiled_prompt = dict(compiled_prompt)
                        compiled_prompt["task_instruction"] = _evidence_prompt.insert_before_task(
                            compiled_prompt["task_instruction"],
                            _evidence_prompt.render_pack_block(
                                pending_pack, allowed_tool_names=_pack_allowed))

                    # Prepare raw functions with logging wrappers for the Go AFC loop (preserving signatures)
                    tool_call_counts = collections.defaultdict(int)
                    tools_for_chat = []
                    for t in chat_tools:  # same tool set the prompt listed
                        fn = getattr(t, "func", t)
                        def make_wrapper(inner_fn):
                            proxy_info = getattr(inner_fn, "_mu_call_info", None)
                            proxy_scope = getattr(inner_fn, "_mu_dispatch_scope", None)
                            @functools.wraps(inner_fn)
                            def tool_wrapper(*args, **kwargs):
                                display_name = inner_fn.__name__
                                display_args = {**kwargs} or {"args": args}
                                if callable(proxy_info):
                                    try:
                                        info = proxy_info(args, kwargs)
                                        if isinstance(info, dict):
                                            display_name = str(info.get("name") or display_name)
                                            if isinstance(info.get("args"), dict):
                                                display_args = info["args"]
                                    except Exception:
                                        pass
                                tool_call_counts[display_name] += 1
                                call_idx = sum(tool_call_counts.values())
                                if callable(proxy_info):
                                    call_repr = f"{display_name}({', '.join(f'{k}={v}' for k, v in display_args.items())})"
                                else:
                                    call_repr = f"{inner_fn.__name__}({', '.join([str(a) for a in args] + [f'{k}={v}' for k, v in kwargs.items()])})"
                                print(f"\n⚙️  [DATABASE TOOL #{call_idx} INVOKED] {call_repr}")
                                entry = {"name": display_name, "args": display_args, "result": None, "error": None}
                                def _invoke_inner():
                                    if callable(proxy_scope):
                                        with proxy_scope():
                                            return inner_fn(*args, **kwargs)
                                    return inner_fn(*args, **kwargs)
                                try:
                                    if hybrid_mode:
                                        if callable(proxy_info):
                                            res = active_cache.get_or_call(display_name, _invoke_inner, **display_args)
                                        else:
                                            res = active_cache.get_or_call(inner_fn.__name__, inner_fn, *args, **kwargs)
                                        res_text_raw = str(res)
                                        res_text, cmeta = compact_tool_result(display_name, res_text_raw)
                                        if cmeta.get("shortened"):
                                            compaction_events.append({"tool": display_name, **cmeta})
                                        preview = res_text[:160] + "..." if len(res_text) > 160 else res_text
                                        print(f"   -> Result preview: {preview}")
                                        if tool_trace is not None:
                                            entry["result"] = res_text[:12000]   # same compacted text the writer saw
                                            if capture_full_tool_text:
                                                entry["full_result"] = res_text  # exact sent text for the runner evidence
                                            entry["chars_before"] = cmeta.get("original_chars")
                                            entry["chars_after"] = cmeta.get("sent_chars")
                                            entry["chars_omitted"] = cmeta.get("omitted_chars")
                                            if cmeta.get("shortened"):
                                                entry["omission_marker"] = cmeta.get("marker")
                                            tool_trace.append(entry)
                                        if evidence_blocks is not None:
                                            # Same compacted text the writer saw; omission markers visible to both.
                                            evidence_blocks.append(f"TOOL {call_repr}:\n{res_text}")
                                        return res_text
                                    res = _invoke_inner()
                                    res_text = str(res)
                                    preview = res_text[:160] + "..." if len(res_text) > 160 else res_text
                                    print(f"   -> Result preview: {preview}")
                                    if tool_trace is not None:
                                        entry["result"] = res_text[:12000]   # grounding needs the tool text; 4k truncated real numbers
                                        if capture_full_tool_text:
                                            entry["full_result"] = res_text  # exact sent text for the runner evidence
                                        tool_trace.append(entry)
                                    if evidence_blocks is not None:
                                        # The fact gate's evidence: what this writer actually retrieved.
                                        # The whole result: a 12k slice here cut real players out of the
                                        # checker's view while the writer still saw them (R5a F3). Any
                                        # cut now happens visibly in `fact_gate.window_evidence`.
                                        evidence_blocks.append(f"TOOL {call_repr}:\n{res_text}")
                                    return res_text
                                except Exception as ex:
                                    print(f"   -> Tool Error: {ex}")
                                    if tool_trace is not None:
                                        entry["error"] = str(ex)
                                        tool_trace.append(entry)
                                    return f"Tool Error: {ex}"
                            return tool_wrapper
                        tools_for_chat.append(make_wrapper(fn))

                    # M-5929 F4: capture the exact task text sent to the writer (after the ballot,
                    # planner pack and fallback-tool rewrites) so the runner's evidence is what the
                    # writer actually saw, including every planner-pack fact.
                    if capture is not None:
                        capture["system_instruction"] = compiled_prompt.get("system_instruction") or ""
                        capture["task_instruction"] = compiled_prompt.get("task_instruction") or ""
                    _gen_config = {
                        "system_instruction": compiled_prompt["system_instruction"],
                        "tools": tools_for_chat,
                        "temperature": 0.7,
                        "automatic_function_calling": types.AutomaticFunctionCallingConfig(
                            maximum_remote_calls=50
                        ),
                    }
                    if compiled_prompt.get("max_output_tokens"):
                        _gen_config["max_output_tokens"] = int(compiled_prompt["max_output_tokens"])
                    chat = client.chats.create(
                        model=model,
                        config=types.GenerateContentConfig(**_gen_config)
                    )

                    response = chat.send_message(compiled_prompt["task_instruction"])
                    generated_text = response.text

                    if not generated_text and hasattr(response, "candidates") and response.candidates:
                        parts = response.candidates[0].content.parts
                        text_chunks = [p.text for p in parts if hasattr(p, "text") and p.text]
                        if text_chunks:
                            generated_text = "\n".join(text_chunks)

                    # Fallback if AFC cycle completed without final synthesized markdown text
                    if not generated_text:
                        print("\n⚠️ [AFC TURN COMPLETED WITHOUT FINAL TEXT] Prompting model to synthesize research into final output...")
                        followup = chat.send_message(
                            "Now, using the database research and data you gathered, write your complete final article following your assigned article structure and formatting directives. Do not execute any further tool calls."
                        )
                        generated_text = followup.text
                        if not generated_text and hasattr(followup, "candidates") and followup.candidates:
                            parts = followup.candidates[0].content.parts
                            text_chunks = [p.text for p in parts if hasattr(p, "text") and p.text]
                            if text_chunks:
                                generated_text = "\n".join(text_chunks)

                    # Power Rankings must name all 32 teams exactly once to be stored; give the writer one rewrite
                    if at_id == "POWER_RANKINGS" and generated_text:
                        _, pr_errors = parse_power_rankings(generated_text, self._power_rankings_team_index())
                        if pr_errors:
                            if rewrites is not None:
                                rewrites.append("POWER_RANKINGS")
                            print("\n⚠️ [POWER RANKINGS FAILED VALIDATION] Requesting one rewrite:\n   " + "\n   ".join(pr_errors))
                            retry = chat.send_message(power_rankings_fix_prompt(pr_errors))
                            retry_text = retry.text
                            if not retry_text and hasattr(retry, "candidates") and retry.candidates:
                                parts = retry.candidates[0].content.parts
                                retry_text = "\n".join(p.text for p in parts if hasattr(p, "text") and p.text)
                            if retry_text:
                                generated_text = retry_text

                    # All-Pro Roster must have valid 29 First-Team and 29 Second-Team selections; give writer one rewrite
                    if at_id == "OFFICIAL_AP_ALL_PRO_ROSTER" and generated_text:
                        _, ap_errors = parse_all_pro(generated_text, self._all_pro_roster_index(season))
                        if ap_errors:
                            if rewrites is not None:
                                rewrites.append("OFFICIAL_AP_ALL_PRO_ROSTER")
                            print("\n⚠️ [ALL-PRO ROSTER FAILED VALIDATION] Requesting one rewrite:\n   " + "\n   ".join(ap_errors[:8]))
                            retry = chat.send_message(all_pro_fix_prompt(ap_errors))
                            retry_text = retry.text
                            if not retry_text and hasattr(retry, "candidates") and retry.candidates:
                                parts = retry.candidates[0].content.parts
                                retry_text = "\n".join(p.text for p in parts if hasattr(p, "text") and p.text)
                            if retry_text:
                                generated_text = retry_text

                    # Award Winners article (Week 22 AWARDS_TRACKER) must have all 6 valid award winners; give writer one rewrite
                    if at_id == "AWARDS_TRACKER" and week == 22 and generated_text:
                        _, aw_errors = parse_award_winners(generated_text, self._all_pro_roster_index(season), self._coach_index(season))
                        if aw_errors:
                            if rewrites is not None:
                                rewrites.append("AWARDS_TRACKER")
                            print("\n⚠️ [AWARDS WINNERS FAILED VALIDATION] Requesting one rewrite:\n   " + "\n   ".join(aw_errors[:8]))
                            retry = chat.send_message(award_winners_fix_prompt(aw_errors))
                            retry_text = retry.text
                            if not retry_text and hasattr(retry, "candidates") and retry.candidates:
                                parts = retry.candidates[0].content.parts
                                retry_text = "\n".join(p.text for p in parts if hasattr(p, "text") and p.text)
                            if retry_text:
                                generated_text = retry_text

                    # media_voters active: the article must name the stored ballot results, not its own picks.
                    # One rewrite against the stored truth (P1-12).
                    if ballot and generated_text:
                        if ballot["kind"] == "all_pro":
                            stored_errors = check_all_pro_against_stored(
                                generated_text, ballot["stored"], self._all_pro_roster_index(season))
                            stored_fix = all_pro_fix_prompt
                        else:
                            stored_errors = check_awards_against_stored(
                                generated_text, ballot["stored"], self._all_pro_roster_index(season),
                                self._coach_index(season))
                            stored_fix = lambda errs: stored_winners_fix_prompt(errs, ballot["stored"])  # noqa: E731
                        if stored_errors:
                            if rewrites is not None:
                                rewrites.append("STORED_BALLOT")
                            print("\n⚠️  [STORED BALLOT MISMATCH] Requesting one rewrite:\n   "
                                  + "\n   ".join(stored_errors[:8]))
                            retry = chat.send_message(stored_fix(stored_errors))
                            retry_text = retry.text
                            if not retry_text and hasattr(retry, "candidates") and retry.candidates:
                                parts = retry.candidates[0].content.parts
                                retry_text = "\n".join(p.text for p in parts if hasattr(p, "text") and p.text)
                            if retry_text:
                                generated_text = retry_text

                    # Super Bowl Game Recap article must name a valid Super Bowl MVP; give writer one rewrite
                    if at_id == "SUPER_BOWL_GAME_RECAP" and generated_text:
                        _, sb_errors = parse_sb_mvp(generated_text, self._all_pro_roster_index(season))
                        if sb_errors:
                            if rewrites is not None:
                                rewrites.append("SUPER_BOWL_GAME_RECAP")
                            print("\n⚠️ [SUPER BOWL MVP FAILED VALIDATION] Requesting one rewrite:\n   " + "\n   ".join(sb_errors[:8]))
                            retry = chat.send_message(sb_mvp_fix_prompt(sb_errors))
                            retry_text = retry.text
                            if not retry_text and hasattr(retry, "candidates") and retry.candidates:
                                parts = retry.candidates[0].content.parts
                                retry_text = "\n".join(p.text for p in parts if hasattr(p, "text") and p.text)
                            if retry_text:
                                generated_text = retry_text

                    # Fact gate (plan §2.3): the article must not contradict the evidence its writer had.
                    # One correction pass at most; the kept version is whichever has fewer contradictions.
                    if live and ctype == "ARTICLE" and failure_reason is None and (generated_text or "").strip():
                        if fact_gate_enabled:
                            # Probe the schema BEFORE gating (R5a F2): without `fact_gate_status` a rewrite
                            # would be stored with no record of it, which is silent alteration. The gate
                            # still judges and flags, but it never rewrites what it cannot label.
                            rewrite_allowed = True
                            if save_to_db and not self._fact_gate_columns_available():
                                rewrite_allowed = False
                                if not getattr(self, "_fact_gate_missing_notice", False):
                                    print("[FACT GATE COLUMN MISSING] news_feed has no fact_gate_status column "
                                          "(apply db/migrations/2027_02_30_fact_gate.sql); the gate ran log-only: "
                                          "the article is judged and flagged, never rewritten, and this article "
                                          "is saved without its verdict.")
                                    self._fact_gate_missing_notice = True
                            evidence = compiled_prompt.get("task_instruction") or ""
                            if evidence_blocks:
                                evidence += "\n\n" + "\n\n".join(evidence_blocks)
                            _task_text = compiled_prompt.get("task_instruction") or ""
                            _dossier_omitted = 0
                            if isinstance(dossier, dict):
                                _dossier_omitted = int((dossier.get("stats") or {}).get("omitted_rows") or 0)
                            # M-5929 F5: a planner pack whose calls were compacted is partial evidence
                            # too, even though the pack block itself carries no dispatcher TRUNCATED line.
                            _pack_for_partial = (pending_pack if pending_pack is not None
                                                 else compiled_prompt.get("evidence_pack"))
                            _planner_pack_omitted = bool(
                                isinstance(_pack_for_partial, dict) and any(
                                    int(call.get("omitted_chars") or 0) > 0
                                    for call in (_pack_for_partial.get("calls") or [])
                                    if isinstance(call, dict))
                            )
                            evidence_partial = bool(
                                hybrid_mode and (
                                    compaction_events
                                    or _dossier_omitted > 0
                                    or _planner_pack_omitted
                                    or "[EVIDENCE DOSSIER TRUNCATED" in _task_text
                                    or "[EVIDENCE PACK TRUNCATED" in _task_text
                                    or any("[TRUNCATED:" in (b or "") for b in (evidence_blocks or []))
                                )
                            )
                            ledger_quotes = None
                            try:
                                from newsroom import quote_desk, quote_ledger
                                if quote_desk.enabled():
                                    with psycopg.connect(self.db.db_conn_info) as qconn, qconn.cursor() as qcur:
                                        ledger_quotes = quote_ledger.ledger_entries_for_gate(
                                            qcur, int(season), int(week))
                            except Exception:
                                ledger_quotes = None       # fail-open: unflagged T-13 behaviour when ledger unreadable
                            try:
                                fact_gate_status, fact_gate_payload, generated_text = self._apply_fact_gate(
                                    chat, generated_text, evidence, rewrites,
                                    rewrite_allowed=rewrite_allowed,
                                    validate=lambda candidate: self._structured_article_errors(
                                        candidate, at_id, season, week, ballot),
                                    ledger_quotes=ledger_quotes,
                                    evidence_partial=evidence_partial)
                            except Exception as exc:  # noqa: BLE001 - the gate must never fail a write
                                print(f"⚠️  [FACT GATE] gate failed: {exc}")
                                fact_gate_status, fact_gate_payload = "skipped", None
                            if isinstance(fact_gate_payload, dict) \
                                    and (fact_gate_payload.get("quote_hold") or {}).get("held"):
                                failure_reason = "quote ledger hold: invented named quote could not be removed"
                        else:
                            fact_gate_status = "skipped"

                    if not (generated_text or "").strip():
                        failure_reason = "model returned no text"
                        generated_text = ""

                    total_tool_calls = sum(tool_call_counts.values())
                    print("\n📊 --- RESEARCH TOOL USAGE SUMMARY ---")
                    print(f"Total Database Tool Calls: {total_tool_calls} (Cap: 50)")
                    if tool_call_counts:
                        for tool_name, count in sorted(tool_call_counts.items(), key=lambda x: x[1], reverse=True):
                            print(f"   • {tool_name}: {count} call{'s' if count != 1 else ''}")
                    else:
                        print("   • No database tools invoked (used Assignment Brief context directly).")
                    print("---------------------------------------\n")

                    print("\n" + "=" * 70)
                    print(f"📰 GENERATED {format_badge} BY {display} ({handle}):")
                    print("=" * 70)
                    print(generated_text)
                    print("=" * 70 + "\n")
                except Exception as e:
                    print(f"\n❌ Error calling Go model: {e}")
                    import traceback
                    traceback.print_exc()
                    failure_reason = f"Go model error: {e}"
                    generated_text = f"Error calling Go model: {e}"
                finally:
                    if usage is not None:
                        if capture is None:
                            usage.record("newsroom", label=f"{handle} {at_id or ctype}", model=model)
                        else:
                            capture["usage_calls"] = list(usage.calls)
        else:
            t_mode = compiled_prompt.get("temporal_mode")
            r_week = compiled_prompt.get("recap_week") or (max(1, week - 1) if week > 1 else 1)
            if t_mode == "RETROSPECTIVE":
                generated_text = f"[{ctype}] Mock analysis by {display} ({handle}) reviewing Week {r_week} action."
            else:
                generated_text = f"[{ctype}] Mock analysis by {display} ({handle}) analyzing Week {week} action."

        reset_article_context(run_ctx_token)

        if capture is not None:
            capture["text"] = generated_text
            capture["failure_reason"] = failure_reason
            capture.setdefault("usage_calls", [])
            if hybrid_mode:
                capture["tool_cache"] = active_cache.stats() if active_cache is not None else None
                capture["compaction"] = {
                    "events": len(compaction_events),
                    "omitted_chars": sum(int(e.get("omitted_chars") or 0) for e in compaction_events),
                }
                if planner_meta is not None:
                    capture["planner"] = planner_meta

        excerpt = None
        if ctype == "ARTICLE":
            t_mode = compiled_prompt.get("temporal_mode")
            r_week = compiled_prompt.get("recap_week") or (max(1, week - 1) if week > 1 else 1)
            
            # Default fallback headline
            if t_mode == "RETROSPECTIVE" and at_name:
                default_headline = f"{at_name}: Week {r_week} Recap by {display}"
            elif t_mode == "PROSPECTIVE" and at_name:
                default_headline = f"{at_name}: Week {week} Preview by {display}"
            elif at_name:
                default_headline = f"{at_name}: Entering Week {week} by {display}"
            else:
                default_headline = f"Week {week} Breakdown by {display}"

            # 1. Parse creative title from markdown `# [Title]`
            h_match = re.search(r"^#\s+(.+)$", generated_text, re.MULTILINE)
            if h_match:
                extracted_headline = h_match.group(1).strip()
                headline = extracted_headline if len(extracted_headline) > 3 else default_headline
            else:
                headline = default_headline

            # 2. Parse teaser excerpt from `> **EXCERPT:** [Text]`
            e_match = re.search(r"^>\s*(?:\*\*)?EXCERPT:(?:\*\*)?\s*(.+)$", generated_text, re.MULTILINE | re.IGNORECASE)
            if e_match:
                excerpt = e_match.group(1).strip()
            else:
                # Fallback: first non-header, non-blockquote body paragraph
                clean_lines = [
                    line.strip() for line in generated_text.splitlines() 
                    if line.strip() and not line.strip().startswith("#") and not line.strip().startswith(">")
                ]
                if clean_lines:
                    first_p = re.sub(r"[*_`]", "", clean_lines[0]).strip()
                    excerpt = first_p[:280] + ("..." if len(first_p) > 280 else "")
                else:
                    excerpt = f"Analysis by {display} ({handle}) covering {at_name or 'NFL action'}."
        else:
            headline = None
            excerpt = None

        # Save output to news_feed table ONLY if explicitly enabled, and only real model output:
        # error text, empty responses and offline mock text are never published.
        article_id = None
        if save_to_db and not live:
            print(f"⏭️  [NOT SAVED] {display} [{assigned_slot}]: mock output (live=False) is never written to news_feed.")
        elif save_to_db and failure_reason:
            print(f"⏭️  [NOT SAVED] {display} [{assigned_slot}]: {failure_reason}.")
        elif save_to_db:
            try:
                with psycopg.connect(self.db.db_conn_info) as conn:
                    with conn.cursor() as cur:
                        # A live franchise database may not have the fact-gate columns yet (2027_02_30 is
                        # JR's to apply). Probed before the gate ran (R5a F2, `_fact_gate_columns_available`)
                        # and cached here: without them this is a schema state, not an article failure, so
                        # the old 11-column INSERT is used unchanged.
                        store_fact_gate = self._fact_gate_columns_available(cur)

                        if store_fact_gate:
                            if feed_id is not None:
                                cur.execute("""
                                    INSERT INTO news_feed (id, season, week, team_id, content_type, persona, article_type, slot, headline, excerpt, content, agent_id, created_at, fact_gate_status, fact_gate)
                                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW(), %s, %s)
                                    RETURNING id;
                                """, (
                                    feed_id,
                                    season,
                                    week,
                                    team_id,
                                    ctype,
                                    compiled_prompt["archetype"],
                                    at_id,
                                    assigned_slot,
                                    headline,
                                    excerpt,
                                    generated_text,
                                    compiled_prompt.get("agent_id"),
                                    fact_gate_status,
                                    json.dumps(fact_gate_payload) if fact_gate_payload is not None else None,
                                ))
                            else:
                                cur.execute("""
                                    INSERT INTO news_feed (season, week, team_id, content_type, persona, article_type, slot, headline, excerpt, content, agent_id, created_at, fact_gate_status, fact_gate)
                                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW(), %s, %s)
                                    RETURNING id;
                                """, (
                                    season,
                                    week,
                                    team_id,
                                    ctype,
                                    compiled_prompt["archetype"],
                                    at_id,
                                    assigned_slot,
                                    headline,
                                    excerpt,
                                    generated_text,
                                    compiled_prompt.get("agent_id"),
                                    fact_gate_status,
                                    json.dumps(fact_gate_payload) if fact_gate_payload is not None else None,
                                ))
                        else:
                            if ctype == "ARTICLE" and not getattr(self, "_fact_gate_missing_notice", False):
                                print("[FACT GATE COLUMN MISSING] news_feed has no fact_gate_status column "
                                      "(apply db/migrations/2027_02_30_fact_gate.sql); the gate ran and logged, "
                                      "and this article is saved without its verdict.")
                                self._fact_gate_missing_notice = True
                            if feed_id is not None:
                                cur.execute("""
                                    INSERT INTO news_feed (id, season, week, team_id, content_type, persona, article_type, slot, headline, excerpt, content, agent_id, created_at)
                                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
                                    RETURNING id;
                                """, (
                                    feed_id,
                                    season,
                                    week,
                                    team_id,
                                    ctype,
                                    compiled_prompt["archetype"],
                                    at_id,
                                    assigned_slot,
                                    headline,
                                    excerpt,
                                    generated_text,
                                    compiled_prompt.get("agent_id")
                                ))
                            else:
                                cur.execute("""
                                    INSERT INTO news_feed (season, week, team_id, content_type, persona, article_type, slot, headline, excerpt, content, agent_id, created_at)
                                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
                                    RETURNING id;
                                """, (
                                    season,
                                    week,
                                    team_id,
                                    ctype,
                                    compiled_prompt["archetype"],
                                    at_id,
                                    assigned_slot,
                                    headline,
                                    excerpt,
                                    generated_text,
                                    compiled_prompt.get("agent_id")
                                ))
                        row = cur.fetchone()
                        article_id = row[0] if row else None

                        if article_id and ctype == "ARTICLE":
                            tag_res = self.entity_tagger.extract_and_store_entities(
                                cur=cur,
                                article_id=article_id,
                                headline=headline,
                                content=generated_text,
                                season=season,
                                assigned_team_id=team_id
                            )
                            t_cnt = len(tag_res.get("teams", []))
                            p_cnt = len(tag_res.get("players", []))
                            print(f"🏷️  [ENTITY TAGGING] Article #{article_id} tagged with {t_cnt} teams and {p_cnt} players.")

                        if article_id and ctype == "ARTICLE" and at_id == "POWER_RANKINGS" and week > FINAL_RANKINGS_WEEK:
                            print(f"⚠️  [POWER RANKINGS NOT STORED] Week {week} is after the final ranking week ({FINAL_RANKINGS_WEEK}).")
                        elif article_id and ctype == "ARTICLE" and at_id == "POWER_RANKINGS":
                            entries, pr_errors = parse_power_rankings(generated_text, load_team_index(cur))
                            if pr_errors:
                                print(f"⚠️  [POWER RANKINGS NOT STORED] Article #{article_id}: " + " | ".join(pr_errors))
                            else:
                                n = store_power_rankings(cur, season, week, article_id, compiled_prompt["archetype"], entries)
                                print(f"📊 [POWER RANKINGS STORED] Season {season} Week {week}: {n} teams from article #{article_id}.")

                        # The ballots only decide when the panel actually stored them: a failed ballot brief (B9,
                        # chunk 9) left nothing stored, and the check-then-nothing branch published no All-Pro team
                        # at all. With nothing stored, fall through to the article-parse path as before f770fb4.
                        if article_id and ctype == "ARTICLE" and at_id == "OFFICIAL_AP_ALL_PRO_ROSTER" and \
                                award_ballots.feature_mode(cur) == "active" and load_stored_all_pro(cur, season):
                            # media_voters active: the panel's ballots decided and stored the teams; check the article
                            ap_errors = check_all_pro_against_stored(generated_text, load_stored_all_pro(cur, season),
                                                                     load_roster_index(cur, season))
                            print(f"🗳️  [ALL-PRO BALLOTS] Season {season}: stored from the media panel; article #{article_id} "
                                  + ("matches." if not ap_errors else "differs: " + " | ".join(ap_errors[:5])))
                        elif article_id and ctype == "ARTICLE" and at_id == "OFFICIAL_AP_ALL_PRO_ROSTER":
                            entries, ap_errors = parse_all_pro(generated_text, load_roster_index(cur, season))
                            if ap_errors:
                                print(f"⚠️  [ALL-PRO NOT STORED] Article #{article_id}: " + " | ".join(ap_errors[:5]))
                            else:
                                n = store_all_pro_teams(cur, season, week, article_id, compiled_prompt["archetype"], entries)
                                print(f"🏆 [ALL-PRO STORED] Season {season} Week {week}: {n} selections saved to awards from article #{article_id}.")

                        if article_id and ctype == "ARTICLE" and at_id == "AWARDS_TRACKER" and week == 22 and \
                                award_ballots.feature_mode(cur) == "active" and load_stored_winners(cur, season):
                            # media_voters active: the panel's ballots decided and stored the winners; check the article
                            aw_errors = check_awards_against_stored(generated_text, load_stored_winners(cur, season),
                                                                    load_roster_index(cur, season), load_coach_index(cur, season))
                            print(f"🗳️  [AWARD BALLOTS] Season {season}: winners stored from the media panel; article #{article_id} "
                                  + ("matches." if not aw_errors else "differs: " + " | ".join(aw_errors[:5])))
                        elif article_id and ctype == "ARTICLE" and at_id == "AWARDS_TRACKER" and week == 22:
                            entries, aw_errors = parse_award_winners(generated_text, load_roster_index(cur, season), load_coach_index(cur, season))
                            if aw_errors:
                                print(f"⚠️  [AWARDS NOT STORED] Article #{article_id}: " + " | ".join(aw_errors[:5]))
                            else:
                                n = store_award_winners(cur, season, week, article_id, compiled_prompt["archetype"], entries)
                                print(f"🏆 [AWARDS STORED] Season {season} Week {week}: {n} major award winners saved to awards from article #{article_id}.")

                        if article_id and ctype == "ARTICLE" and at_id == "SUPER_BOWL_GAME_RECAP":
                            entry, sb_errors = parse_sb_mvp(generated_text, load_roster_index(cur, season))
                            if sb_errors:
                                print(f"⚠️  [SBMVP NOT STORED] Article #{article_id}: " + " | ".join(sb_errors[:5]))
                            else:
                                n = store_sb_mvp(cur, season, week, article_id, compiled_prompt["archetype"], entry)
                                print(f"🏆 [SUPER BOWL MVP STORED] Season {season} Week {week}: {entry['player_name']} ({entry['position']}) saved to awards from article #{article_id}.")
                    conn.commit()
            except Exception as e:
                print(f"Failed to record news_feed entry for {display}: {e}")

            if article_id:
                self._record_agent_memory(compiled_prompt, season, week, team_id, article_id, headline, generated_text, model)

        return {
            "text": generated_text,
            "headline": headline,
            "excerpt": excerpt,
            "article_id": article_id,
            "slot": assigned_slot,
            "article_type": at_id,
            "error": failure_reason,
            "fact_gate_status": fact_gate_status,
            "fact_gate": fact_gate_payload,
        }

    def _fact_gate_columns_available(self, cur=None) -> bool:
        """Whether `news_feed` has the fact-gate columns, probed once per dispatcher.

        Schema-qualified (R5a F6): a same-named table in another schema is not this one. The answer is
        cached on the instance, so a run probes once; a later migration takes effect in a new dispatcher.
        """
        if getattr(self, "_fact_gate_columns", None) is None:
            sql = ("SELECT 1 FROM information_schema.columns "
                   "WHERE table_schema = current_schema() AND table_name = 'news_feed' "
                   "AND column_name = 'fact_gate_status'")
            try:
                if cur is not None:
                    cur.execute(sql)
                    self._fact_gate_columns = cur.fetchone() is not None
                else:
                    with psycopg.connect(self.db.db_conn_info) as conn, conn.cursor() as own_cur:
                        own_cur.execute(sql)
                        self._fact_gate_columns = own_cur.fetchone() is not None
            except Exception:
                self._fact_gate_columns = False
        return bool(self._fact_gate_columns)

    def _structured_article_errors(self, text: str, at_id, season: int, week: int, ballot=None) -> list:
        """The structural errors of `text` for an article a table is stored from, or [].

        `POWER_RANKINGS`, `OFFICIAL_AP_ALL_PRO_ROSTER`, the Week 22 `AWARDS_TRACKER` and
        `SUPER_BOWL_GAME_RECAP` are validated before they are saved; a fact-gate rewrite is checked
        with this same rule, so a correction that drops a team or a winner is rejected instead of
        shipping a page whose structured table cannot be stored (R5a F5).

        When the media panel's ballots decided the article (`ballot` is set), the stored ballot is
        the rule, exactly as it is on the save path (`:1986-2006`): the `check_*_against_stored`
        check parses the page first itself, so a rewrite that is off-ballot — or whose table no
        longer parses — is rejected rather than published as `rewritten`. The type's own parser is
        the rule only when no ballot decided it. The old `if` chain returned on the type's parser
        first, which made the ballot branches unreachable for the only two article types a ballot
        exists for (audit-fact-gate-2 N1).

        A validator that raises is an error, never a pass (audit-fact-gate-2 N3): the check cannot
        read the rewrite, so the rewrite must not be adopted. Never raises.
        """
        if not (text or "").strip() or not at_id:
            return []
        try:
            if ballot and ballot.get("stored"):
                if ballot.get("kind") == "all_pro":
                    errors = check_all_pro_against_stored(text, ballot["stored"],
                                                          self._all_pro_roster_index(season))
                else:
                    errors = check_awards_against_stored(text, ballot["stored"],
                                                         self._all_pro_roster_index(season),
                                                         self._coach_index(season))
            elif at_id == "POWER_RANKINGS":
                errors = parse_power_rankings(text, self._power_rankings_team_index())[1]
            elif at_id == "OFFICIAL_AP_ALL_PRO_ROSTER":
                errors = parse_all_pro(text, self._all_pro_roster_index(season))[1]
            elif at_id == "AWARDS_TRACKER" and week == 22:
                errors = parse_award_winners(text, self._all_pro_roster_index(season),
                                             self._coach_index(season))[1]
            elif at_id == "SUPER_BOWL_GAME_RECAP":
                errors = parse_sb_mvp(text, self._all_pro_roster_index(season))[1]
            else:
                errors = []
        except Exception as exc:  # noqa: BLE001 - a check that cannot read the rewrite rejects it
            return [f"{at_id} structure could not be validated: {exc}"]
        return list(errors or [])

    def _apply_fact_gate(self, chat, text: str, evidence: str, rewrites,
                         rewrite_allowed: bool = True, validate=None, ledger_quotes=None,
                         evidence_partial: bool = False):
        """Judge `text` against the evidence its writer had and correct it at most once (plan §2.3).

        Returns `(status, payload, text)`: status is "clean", "rewritten", "flagged" or "skipped"; payload is
        the small dict stored in `news_feed.fact_gate` (counts, contradicted claims and quotes, the checker
        model, the attempts, the kept/discarded counts — never the article itself); text is the version to
        publish. A checker outage is a skip and a failed rewrite leaves the article flagged; nothing here
        ever raises into the save path.

        The checker builds its own client for `FACT_GATE_MODEL` (a Go checker is a second Go session, never
        the writer's), so a comparison capture run — which has its own client and must stay untouched —
        never runs this method at all.

        `FACT_GATE_REWRITE=0` (also "off"/"false") is plan R4's switch: the check still runs and the
        verdict and claims are still stored, but no correction message is sent and a contradicting
        article is labelled "flagged" rather than "rewritten".

        `rewrite_allowed=False` is the schema state (R5a F2): `news_feed` has no `fact_gate_status`
        column, so the verdict cannot be stored and the article is judged and flagged, never altered.
        `validate` is the article type's structural check (R5a F5): a rewrite that breaks it is
        discarded like one that made the article worse.
        """
        # F4 dispatcher seam: `fact_gate` below delegates every attribute to the real module except
        # `.check`, which goes through `fact_gate_agreement.maybe_check` (flag off = the unchanged
        # `fact_gate.check`; flag on = two-reader agreement).
        fact_gate = fact_gate_agreement.dispatcher_gate()
        # R4's switch. Unset or "1" means the correction pass runs; 0/off/false means judge and flag only.
        rewrite_disabled = (not rewrite_allowed or
                            os.environ.get("FACT_GATE_REWRITE", "").strip().lower() in ("0", "off", "false"))
        # One checker client/session for both this check and the re-check after the writer's rewrite
        # (C1, docs/reference/CACHE_AND_PROMPT_ORDER_AUDIT.md): a per-call client used to give the two
        # calls different Go x-opencode-session ids, losing their prefix-cache affinity. The session
        # builds lazily inside check(), so the writer's client/model are never borrowed.
        checker_session = fact_gate.CheckerSession()

        def _gate_check(candidate: str):
            kwargs = {}
            if evidence_partial:
                kwargs["partial"] = True
            if ledger_quotes is not None:
                return fact_gate.check(candidate, evidence, session=checker_session,
                                       ledger_quotes=ledger_quotes, ledger_only=True, **kwargs)
            return fact_gate.check(candidate, evidence, session=checker_session, **kwargs)

        try:
            gate = _gate_check(text)
        except Exception as exc:  # noqa: BLE001 - a gate outage must never fail a write
            print(f"⚠️  [FACT GATE] checker failed: {exc}")
            return "skipped", None, text
        if gate.get("skipped"):
            print(f"⚠️  [FACT GATE] skipped: {gate.get('skipped')}")
            return "skipped", None, text

        def _gate_extras(gate_result: dict) -> dict:
            """Additive agreement payload keys, only when the result carries them (flag off = none)."""
            if not any(k in (gate_result or {})
                       for k in ("certificates", "evidence_ledger", "agreement")):
                return {}
            return fact_gate_agreement.payload_extras(gate_result)

        model = gate.get("model")
        first_counts = dict(gate.get("counts") or {})
        first_contradicted = int(first_counts.get("CONTRADICTED") or 0)
        # The draft's own contradictions, kept under their own key so a fully corrected article still
        # records what the correction pass was asked to fix (triage §6.4). `claims` stays the published
        # text's, which is what the reading view renders.
        first_claims = [{"claim": c.get("claim"), "evidence": c.get("evidence")}
                        for c in (gate.get("claims") or [])
                        if str(c.get("verdict") or "").strip().upper() == "CONTRADICTED"]
        # Whether the checker's window was cut, and by how much: the row must be able to prove a cut in
        # or out by itself (triage §4.3). `truncated` alone for a checker that reports only the flag.
        first_truncated = bool(gate.get("truncated"))
        first_truncation = dict(gate.get("truncation") or {})
        first_provenance = list(gate.get("quote_provenance") or [])
        first_grounding = dict(gate.get("grounding") or {})
        first_extras = _gate_extras(gate)
        first_downgraded = {
            fact_gate_agreement._claim_norm(c.get("claim"))
            for c in (gate.get("claims") or [])
            if isinstance(c, dict) and c.get("guard") == "two_reader_disagreement"
        }
        first_downgraded.discard("")
        attempts = [{"counts": first_counts, "model": model, "truncated": first_truncated}]
        kept, kept_counts, kept_claims = text, first_counts, list(gate.get("claims") or [])
        kept_truncated, kept_truncation = first_truncated, first_truncation
        kept_provenance, kept_grounding = first_provenance, first_grounding
        kept_extras = first_extras
        # `rewritten` means the published text IS the rewrite (adopted), not that one was attempted:
        # a discarded, empty or failed rewrite leaves the original in place, and the payload must say so
        # (R5a F5). `rewrite_attempted` records the attempt separately.
        rewritten = False
        rewrite_attempted = False

        if first_contradicted and rewrite_disabled and "FACT_GATE" not in (rewrites or []):
            why = ("rewrite disabled (FACT_GATE_REWRITE=0)" if rewrite_allowed
                   else "no fact_gate_status column, so log-only")
            print(f"\n⚠️  [FACT GATE] {why}: "
                  f"{first_contradicted} contradicted claim(s) kept and flagged, no correction pass")

        if first_contradicted and not rewrite_disabled and "FACT_GATE" not in (rewrites or []):
            contradicted = [c for c in kept_claims
                            if str(c.get("verdict") or "").strip().upper() == "CONTRADICTED"]
            rewrite_attempted = True
            if rewrites is not None:
                rewrites.append("FACT_GATE")
            print(f"\n⚠️  [FACT GATE] {first_contradicted} contradicted claim(s); requesting one rewrite")
            retry_text = ""
            try:
                retry = chat.send_message(fact_gate.rewrite_prompt(contradicted))
                retry_text = getattr(retry, "text", "") or ""
                if not retry_text and getattr(retry, "candidates", None):
                    parts = retry.candidates[0].content.parts
                    retry_text = "\n".join(p.text for p in parts if getattr(p, "text", None))
            except Exception as exc:  # noqa: BLE001 - the correction pass is best-effort
                print(f"⚠️  [FACT GATE] rewrite failed: {exc}")
            if (retry_text or "").strip():
                cleaned = fact_gate.strip_rewrite_preamble(retry_text, kept)
                if cleaned != retry_text:
                    # The reply's opening sentence about the fix is not article text (article #4 of the
                    # 2026 week-2 slate published one as its lead paragraph, FACT_GATE_FLAG_TRIAGE doc).
                    print(f"   -> The correction reply opened with {len(retry_text) - len(cleaned)} "
                          f"characters of preamble before the article's headline; dropped it.")
                    retry_text = cleaned
                try:
                    second = _gate_check(retry_text)
                except Exception as exc:  # noqa: BLE001 - keep the first version when the re-check fails
                    print(f"⚠️  [FACT GATE] re-check failed: {exc}")
                    second = None
                if second and not second.get("skipped"):
                    second_counts = dict(second.get("counts") or {})
                    attempts.append({"counts": second_counts, "model": second.get("model"),
                                     "truncated": bool(second.get("truncated"))})
                    # A re-check CONTRADICTED drop caused only by a second-reader disagreement
                    # downgrade is not evidence the rewrite corrected the article (F4). Count only
                    # *new* downgrades against the rewrite: a claim reader 2 already cleared in the
                    # draft and clears again in the re-check must not discard a genuine correction
                    # (M-5925 F4). If the re-check rewords such a claim its norm looks new and the
                    # draft is kept, which is the safe direction.
                    new_second_disagreements = 0
                    for c in (second.get("claims") or []):
                        if not isinstance(c, dict) or c.get("guard") != "two_reader_disagreement":
                            continue
                        norm = fact_gate_agreement._claim_norm(c.get("claim"))
                        if not norm or norm not in first_downgraded:
                            new_second_disagreements += 1
                    second_effective = (int(second_counts.get("CONTRADICTED") or 0)
                                        + new_second_disagreements)
                    adopted = second_effective < first_contradicted
                    broken = []
                    if adopted and validate is not None:
                        # A rewrite that breaks a stored-shape article is not a correction (R5a F5).
                        broken = validate(retry_text) or []
                        if broken:
                            print("⚠️  [FACT GATE] rewrite rejected: it breaks the article's "
                                  "structure: " + " | ".join(str(e) for e in broken[:5]))
                    if adopted and not broken:
                        # R4: a rewrite that made the article worse is discarded, not published.
                        kept, kept_counts, kept_claims = (retry_text, second_counts,
                                                          list(second.get("claims") or []))
                        # The truncation recorded is the check that produced the published text.
                        kept_truncated = bool(second.get("truncated"))
                        kept_truncation = dict(second.get("truncation") or {})
                        kept_provenance = list(second.get("quote_provenance") or [])
                        kept_grounding = dict(second.get("grounding") or {})
                        kept_extras = _gate_extras(second)
                        rewritten = True
            else:
                print("   -> The rewrite returned no text; the contradicting article stands (flagged).")

        # D59 (JR, 2026-12-18): an invented named quote that survives the one rewrite is never published
        # flagged with the quote intact. Hold the article, deterministically delete the quote sentence, then
        # publish the cleaned text; if removal cannot clear every quote finding the article is held (not saved).
        quote_checks = ("named_quote_ledger", "head_coach_quote", "named_quote_strict")

        def _quote_provenance_contradictions(claims):
            return [c for c in (claims or [])
                    if isinstance(c, dict)
                    and str(c.get("verdict") or "").strip().upper() == "CONTRADICTED"
                    and str(c.get("category") or "") == "quote_provenance"
                    and str(c.get("check") or "") in quote_checks]

        quotes_removed = 0
        quote_hold_failed = False
        if ledger_quotes is not None and _quote_provenance_contradictions(kept_claims):
            try:
                from newsroom import groundedness
                removal = groundedness.remove_unledgered_quotes(
                    kept, evidence, ledger_quotes=ledger_quotes, ledger_only=True)
            except Exception as exc:  # noqa: BLE001 - a failed removal holds, never publishes the quote
                removal = {"text": kept, "removed": 0, "issues": []}
                print(f"⚠️  [FACT GATE] quote removal failed: {exc}")
            removed_n = int(removal.get("removed") or 0)
            cleaned = removal.get("text") or ""
            if removed_n > 0 and cleaned.strip() and cleaned != kept:
                broken = validate(cleaned) if validate is not None else []
                if broken:
                    quote_hold_failed = True
                    print("⚠️  [FACT GATE] unledgered-quote removal rejected: it breaks the article's "
                          "structure: " + " | ".join(str(e) for e in broken[:5]))
                else:
                    try:
                        cleaned_gate = _gate_check(cleaned)
                    except Exception as exc:  # noqa: BLE001 - cannot verify removal -> hold
                        cleaned_gate = None
                        print(f"⚠️  [FACT GATE] post-removal re-check failed: {exc}")
                    if (cleaned_gate and not cleaned_gate.get("skipped")
                            and not _quote_provenance_contradictions(cleaned_gate.get("claims"))):
                        attempts.append({"counts": dict(cleaned_gate.get("counts") or {}),
                                         "model": cleaned_gate.get("model"),
                                         "truncated": bool(cleaned_gate.get("truncated"))})
                        kept = cleaned
                        kept_counts = dict(cleaned_gate.get("counts") or {})
                        kept_claims = list(cleaned_gate.get("claims") or [])
                        kept_truncated = bool(cleaned_gate.get("truncated"))
                        kept_truncation = dict(cleaned_gate.get("truncation") or {})
                        kept_provenance = list(cleaned_gate.get("quote_provenance") or [])
                        kept_grounding = dict(cleaned_gate.get("grounding") or {})
                        kept_extras = _gate_extras(cleaned_gate)
                        rewritten = True
                        quotes_removed = removed_n
                        print(f"🔒 [FACT GATE] held article; removed {removed_n} invented named quote(s) before publish")
                    else:
                        quote_hold_failed = True
                        print("🔒 [FACT GATE] article held: quote findings remain after deterministic removal")
            else:
                quote_hold_failed = True
                if removed_n == 0:
                    print("🔒 [FACT GATE] article held: invented named quote could not be removed")

        kept_contradicted = int(kept_counts.get("CONTRADICTED") or 0)
        if not first_contradicted:
            status = "clean"
        elif kept_contradicted == 0:
            status = "rewritten"
        else:
            status = "flagged"

        payload = {
            "model": model,
            "counts": kept_counts,
            "claims": [{"claim": c.get("claim"), "evidence": c.get("evidence")}
                       for c in kept_claims
                       if str(c.get("verdict") or "").strip().upper() == "CONTRADICTED"],
            # Additive keys (triage §6.3/§6.4; PROJECT_SPEC §7.3): the draft's contradicted claims and
            # the checker's cut state. Nothing the frontend reads today changes.
            "claims_first": first_claims,
            # What the machine rule removed: a CONTRADICTED claim the per-game guard or the
            # two-reader disagreement guard downgraded is no longer in `claims`, so the payload must
            # carry it (F4); per-game entries keep their old shape and two-reader entries name their
            # guard. The checker's own verdict rides on each item.
            "guarded": [
                {**{"claim": c.get("claim"), "evidence": c.get("evidence")},
                 **({"guard": c.get("guard")} if c.get("guard") != "per_game" else {})}
                for c in kept_claims
                if c.get("guard") in ("per_game", "two_reader_disagreement")
            ],
            "truncated": kept_truncated,
            "truncation": kept_truncation,
            "attempts": attempts,
            "rewritten": rewritten,
            "rewrite_attempted": rewrite_attempted,
            "contradicted_kept": kept_contradicted,
            "contradicted_discarded": 0 if kept is text else first_contradicted - kept_contradicted,
            # T-13 groundedness (additive, `docs/reference/T13_GROUNDEDNESS_AUDIT.md`): per-quote
            # provenance (transcript / evidence-backed / invented texture / anonymous) and the
            # deterministic identity/record/quote findings for the published text.
            "quote_provenance": kept_provenance,
            "grounding": kept_grounding,
            **({"quote_hold": {"held": bool(quote_hold_failed), "removed": int(quotes_removed)}}
               if ledger_quotes is not None and (quotes_removed or quote_hold_failed) else {}),
            **kept_extras,
        }
        two_reader_guarded = [c for c in kept_claims
                              if c.get("guard") == "two_reader_disagreement"]
        if two_reader_guarded:
            print(f"   [FACT GATE] {len(two_reader_guarded)} claim(s) downgraded by "
                  "two_reader_disagreement (second reader disagreed; kept as UNSUPPORTED)")
        mark = "⚠️ " if status == "flagged" else "✅"
        print(f"{mark} [FACT GATE] {status}: {kept_contradicted} contradicted claim(s) kept of "
              f"{first_contradicted} found")
        return status, payload, kept

    def _record_agent_memory(self, compiled_prompt: dict, season: int, week: int, team_id, article_id: int,
                             headline: str, text: str, model: str):
        """After a saved post: tweets become a take as-is; articles get their score predictions parsed and up to 3
        takes extracted with one extra model call. Failures are logged and never affect the saved article."""
        agent_id = compiled_prompt.get("agent_id")
        display = compiled_prompt.get("display_name") or agent_id
        try:
            with psycopg.connect(self.db.db_conn_info) as conn, conn.cursor() as cur:
                if not agent_memory.tables_exist(cur):
                    return
                team_index = load_team_index(cur)
                if compiled_prompt.get("content_type") == "TWEET":
                    agent_memory.store_tweet_take(cur, agent_id, season, week, article_id, text, team_id)
                    conn.commit()
                    return
                n_preds = 0
                if compiled_prompt.get("temporal_mode") == "PROSPECTIVE":
                    preds = agent_memory.parse_score_predictions(
                        text, team_index, panel=compiled_prompt.get("article_type") == "SUPER_BOWL_ROUNDTABLE_CONSENSUS")
                    n_preds = agent_memory.store_predictions(cur, agent_id, season, compiled_prompt.get("preview_week") or week,
                                                             article_id, preds)
                conn.commit()
                raw = agent_memory.memory_text(model, agent_memory.takes_extraction_prompt(display, headline, text),
                                               label=f"takes #{article_id}")
                n_takes = agent_memory.store_takes(cur, agent_id, season, week, article_id,
                                                   agent_memory.parse_takes_json(raw), team_index)
                conn.commit()
                print(f"🧠 [MEMORY] {display}: {n_takes} takes, {n_preds} predictions from article #{article_id}.")
        except Exception as e:
            print(f"⚠️  [MEMORY NOT RECORDED] {display} article #{article_id}: {e}")

    def _power_rankings_team_index(self) -> list:
        with psycopg.connect(self.db.db_conn_info) as conn:
            with conn.cursor() as cur:
                return load_team_index(cur)

    def _all_pro_roster_index(self, season: int) -> dict:
        with psycopg.connect(self.db.db_conn_info) as conn:
            with conn.cursor() as cur:
                return load_roster_index(cur, season)

    def _coach_index(self, season: int) -> dict:
        with psycopg.connect(self.db.db_conn_info) as conn:
            with conn.cursor() as cur:
                return load_coach_index(cur, season)

    def get_agent_record(self, archetype: str) -> tuple:
        """Retrieves or synthesizes the agent memory record for a writer archetype."""
        # Exact archetype match only: Skip Bayless's tweet account (SKIP_TWEET) is a separate agent and must
        # never be picked up for his columns.
        arch_upper = canonical_writer_archetype(archetype)

        display_names = {
            "THE_ATHLETIC": "The Athletic Staff",
            "ROUNDTABLE_PANEL": "Super Bowl Roundtable Panel (Kimes, Simmons, Acho, Yates)",
            "SKIP_BAYLESS": "Skip Bayless",
            "BARNWELL": "Bill Barnwell",
            "SANDO": "Mike Sando",
            "JOYNER": "KC Joyner",
            "ROSENTHAL": "Gregg Rosenthal",
            "CHADIHA": "Jeffri Chadiha",
            "YATES": "Field Yates",
            "SIMMONS": "Bill Simmons",
            "ACHO": "Emmanuel Acho",
            "KIMES": "Mina Kimes",
            "ORLOVSKY": "Dan Orlovsky",
            "CLARK": "Ryan Clark",
            "BERRY": "Matthew Berry",
        }

        with psycopg.connect(self.db.db_conn_info) as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT agent_id, archetype, persistent_memory, handle, display_name, assigned_team_id 
                    FROM agent_memories 
                    WHERE UPPER(archetype) = %s
                    ORDER BY id ASC LIMIT 1;
                """, (arch_upper,))
                agent = cur.fetchone()
                if agent:
                    agent_id, arch, memory, handle, display, assigned_team = agent
                    if not display:
                        display = display_names.get(arch_upper, agent_id.replace("_", " "))
                    if not handle:
                        handle = f"@{display.replace(' ', '')}"
                    return (agent_id, arch, memory, handle, display, assigned_team)

        # Fallback if not yet in database
        display = display_names.get(arch_upper, arch_upper.replace("_", " "))
        handle = f"@{display.replace(' ', '')}"
        memory = "Standard national football analyst perspective."
        return (arch_upper, arch_upper, memory, handle, display, None)

    def _get_distinct_beat_reporter(self, used_ids: set, season: int = None, team_id: int = None) -> tuple:
        """Finds a distinct beat reporter not yet assigned this week (restricted to team_id when given)."""
        try:
            with psycopg.connect(self.db.db_conn_info) as conn:
                with conn.cursor() as cur:
                    cur.execute("""
                        SELECT agent_id, archetype, persistent_memory, handle, display_name, assigned_team_id
                        FROM agent_memories
                        WHERE archetype = 'LOCAL_BEAT_REPORTER'
                          AND NOT (agent_id = ANY(%s))
                          AND (%s::int IS NULL OR assigned_team_id = %s::int)
                        ORDER BY RANDOM() LIMIT 1;
                    """, (list(used_ids), team_id, team_id))
                    row = cur.fetchone()
                    if row:
                        agent_id, arch, memory, handle, display, assigned_team = row
                        if not display:
                            display = agent_id.replace("_", " ")
                        if not handle:
                            handle = f"@{display.replace(' ', '')}"
                        return (agent_id, arch, memory, handle, display, assigned_team)
        except Exception:
            pass
        return self.get_agent_record("LOCAL_BEAT_REPORTER")

    def commission_weekly_editorial_slate(self, season: int, week: int, target_articles: int = None) -> list[dict]:
        """Editorial Desk: Decides which article types to commission and assigns qualified writer agents
        following the official NFL 18-Week Regular Season & 5-Week Postseason Editorial Matrix."""
        if not self.article_types_data:
            return []

        # 1. Determine the planned article slots for this week based on the Editorial Matrix
        if week in POSTSEASON_EDITORIAL_SLATES:
            raw_slots = list(POSTSEASON_EDITORIAL_SLATES[week])
        else:
            if week == 1:
                hero = ("Hero Slot", "PRE_SEASON_ROSTER_TIERS")
                slot1 = ("Slot 1", "SLATE_LOOKAHEAD_PREDICTIONS")
                slot2 = ("Slot 2", "NFL_TOP_100_HIERARCHY")
            else:
                hero = ("Hero Slot", "MACRO_SLATE_RECAP")
                slot1 = ("Slot 1", "SLATE_LOOKAHEAD_PREDICTIONS")
                slot2 = ("Slot 2", "SINGLE_GAME_SCHEMATIC_AUTOPSY")

            if 1 <= week <= 5:
                phase = 1
            elif 6 <= week <= 10:
                phase = 2
            elif 11 <= week <= 14:
                phase = 3
            else:
                phase = 4

            phase_data = REGULAR_SEASON_FEATURE_POOLS[phase]
            pool = list(phase_data["pool"])
            if phase == 2:
                if week < 10 and "PLAYOFF_PREDICTOR" in pool:
                    pool.remove("PLAYOFF_PREDICTOR")
                elif week >= 10 and "PLAYOFF_PREDICTOR" not in pool:
                    pool.append("PLAYOFF_PREDICTOR")

            # Filter pool against available article types
            available_pool = [t for t in pool if t == "ROTATING_COLUMNIST" or t in self.article_types_data]
            sample_size = min(3, len(available_pool))
            selected_features = random.sample(available_pool, sample_size)

            feature_slots = []
            for idx, feature_type in enumerate(selected_features, 3):
                if feature_type == "ROTATING_COLUMNIST":
                    columnist = random.choice(phase_data["columnists"])
                    feature_slots.append((f"Slot {idx}", "NATIONAL_OPINION_COLUMN", columnist))
                else:
                    feature_slots.append((f"Slot {idx}", feature_type))

            # The week after an executed trade, TRADE_GRADES takes the last Feature Trio slot (EDITORIAL_MATRIX
            # "Trade Grades"; team management step 5, Phase 8).
            grades = self._trade_grades_target(season, week) if "TRADE_GRADES" in self.article_types_data else None
            if grades and feature_slots:
                feature_slots[-1] = (feature_slots[-1][0], "TRADE_GRADES", None, grades)

            raw_slots = [
                hero,
                slot1,
                slot2,
                *feature_slots,
                ("Slot 6", "LOCAL_MATCHUP_PRIMER"),
                ("Slot 7", "LOCAL_MATCHUP_PRIMER"),
                ("Slot 8", "LOCAL_MATCHUP_PRIMER"),
                ("Standalone", "POWER_RANKINGS"),
            ]

        # Check for NFL-wide records broken or tied in the recap week (expand the slate with dedicated coverage!)
        recap_week = max(1, week - 1) if week > 1 else None
        if recap_week is not None and "HISTORIC_RECORD_BREAK" in self.article_types_data:
            try:
                with psycopg.connect(self.db.db_conn_info) as conn:
                    with conn.cursor() as cur:
                        broken_records = find_records_broken_in_week(cur, season, recap_week)
                        for idx, rec in enumerate(broken_records):
                            slot_name = f"Record Breaker Slot {idx + 1}" if len(broken_records) > 1 else "Record Breaker Slot"
                            prev_holders_str = ", ".join(rec.get("old_holders") or []) if rec.get("old_holders") else "Unknown"
                            rec_target = {
                                "team_id": rec["team_id"],
                                "team_name": rec["team"],
                                "game_id": rec.get("game_id"),
                                "opponent_team_id": rec.get("opponent_team_id"),
                                "opponent_name": rec.get("opponent_name"),
                                "player_id": rec.get("player_id"),
                                "player_name": rec.get("holder"),
                                "category": rec["category"],
                                "label": rec["label"],
                                "value": rec["value"],
                                "old_value": rec.get("old_value"),
                                "old_holders": rec.get("old_holders"),
                                "result": rec["result"],
                                "kind": "HISTORIC_RECORD_BREAK",
                                "note": (
                                    f"HISTORIC ALL-TIME NFL RECORD: {rec['holder']} ({rec['team']}) "
                                    f"{rec['result'].upper()} the all-time NFL record for {rec['label']} with {rec['value']} "
                                    f"(previous record: {rec.get('old_value')}, held by {prev_holders_str}). "
                                    f"Report the record as news first, then give the previous mark, how it was set and what the new mark means."
                                )
                            }
                            raw_slots.append((slot_name, "HISTORIC_RECORD_BREAK", None, rec_target))
            except Exception as e:
                pass

        # Optional truncation for tests/debugging only; production runs the full matrix
        if target_articles is not None:
            raw_slots = raw_slots[:target_articles]

        # 2. Resolve slot subjects (teams/games) per the matrix's Slot Targeting Rules
        slot_targets = self._resolve_slot_targets(season, week, raw_slots)

        # 3. Assign qualified writer agents to each commissioned article slot
        writer_assignment_counts = collections.defaultdict(int)
        commissioned_slate = []
        used_beat_reporter_ids = set()

        for slot_tuple, slot_target in zip(raw_slots, slot_targets):
            slot_name = slot_tuple[0]
            at_id = slot_tuple[1]
            preferred_archetype = slot_tuple[2] if len(slot_tuple) > 2 else None
            if len(slot_tuple) > 3 and slot_tuple[3]:
                slot_target = slot_tuple[3]

            at_info = self.article_types_data.get(at_id)
            if not at_info:
                continue

            if preferred_archetype:
                chosen_archetype = canonical_writer_archetype(preferred_archetype)
            elif at_id == "LOCAL_MATCHUP_PRIMER":
                chosen_archetype = "LOCAL_BEAT_REPORTER"
            else:
                allowed_writers = at_info.get("allowed_writers", [])
                if not allowed_writers:
                    continue
                min_count = min(writer_assignment_counts[w] for w in allowed_writers)
                eligible_candidates = [w for w in allowed_writers if writer_assignment_counts[w] == min_count]
                chosen_archetype = random.choice(eligible_candidates)

            writer_assignment_counts[chosen_archetype] += 1

            # Fetch agent record
            if chosen_archetype == "LOCAL_BEAT_REPORTER":
                target_team_id = slot_target["team_id"] if slot_target else None
                agent_rec = self._get_distinct_beat_reporter(used_beat_reporter_ids, season, team_id=target_team_id)
                if agent_rec:
                    used_beat_reporter_ids.add(agent_rec[0])
            else:
                agent_rec = self.get_agent_record(chosen_archetype)

            commissioned_slate.append({
                "slot": slot_name,
                "article_type_id": at_id,
                "article_type_name": at_info.get("name", at_id),
                "archetype": chosen_archetype,
                "agent_id": agent_rec[0],
                "handle": agent_rec[3],
                "display_name": agent_rec[4] or agent_rec[0],
                "agent_record": agent_rec,
                "target": slot_target,
            })

        return commissioned_slate

    def _trade_grades_target(self, season: int, week: int):
        """roster_moves.trade_grades_target for the edition's new executed trades; None without any (or without
        step 3's tables)."""
        from engines import front_office as fo
        try:
            with psycopg.connect(self.db.db_conn_info) as conn, conn.cursor() as cur:
                trades = fetch_trades(cur, season, ctx=(season, week, True))
                if not trade_grades_due(trades, week):
                    return None
                trades = new_trades(trades, week)
                cur.execute("SELECT abbreviation, id FROM teams WHERE abbreviation IS NOT NULL;")
                ids = dict(cur.fetchall())
                gms = {}
                for abbr in {x for t in trades for x in (t["team_a"], t["team_b"])}:
                    gm = fo.get_gm(cur, ids[abbr], season)
                    if gm:
                        gms[abbr] = gm
                return trade_grades_target(trades, _team_names(cur), ids, gms)
        except Exception as e:
            print(f"⚠️  Trade grades unavailable: {e}")
            return None

    def _resolve_slot_targets(self, season: int, week: int, raw_slots: list) -> list:
        """Chooses each targeted slot's subject; falls back to writer-chosen subjects if league data is unavailable."""
        try:
            snapshot = load_league_snapshot(self.db.db_conn_info, season, week)
            return resolve_slot_targets(raw_slots, snapshot)
        except Exception as e:
            print(f"⚠️ Slot targeting unavailable ({e}); writers will choose their own subjects.")
            return [None] * len(raw_slots)

    def dispatch_single_archetype(self, archetype: str, brief: dict, season: int, week: int, live: bool = False, model: str = DEFAULT_WRITER_MODEL, save_to_db: bool = False, article_type: str = None):
        """Dispatches a single specific agent archetype for targeted testing and generation."""
        arch_upper = archetype.upper().strip()
        print(f"\n🎯 --- DISPATCHING TARGETED AGENT ({arch_upper}, Season {season}, Week {week}) ---")

        agent = self.get_agent_record(arch_upper)

        if article_type:
            content_type = "ARTICLE"
        else:
            content_type = "ARTICLE" if arch_upper in ("BARNWELL", "SANDO", "JOYNER", "ROSENTHAL", "CHADIHA", "LOCAL_BEAT_REPORTER", "THE_ATHLETIC") else "TWEET"
        compiled = self.compile_agent_prompt(
            agent[0], agent[1], agent[2], agent[3], agent[4], agent[5], brief, season, week, content_type, article_type=article_type
        )
        return self._execute_agent(compiled, season, week, agent[5], live=live, model=model, save_to_db=save_to_db)

    def plan_weekly_national(self, brief: dict, season: int, week: int,
                             article_count: int = None) -> list[ArticleJob]:
        """Commission the Editorial Matrix and compile each article's prompt.

        Returns the week's national jobs in commission order (Hero, Slots 1–8, Standalone),
        each with `feed_id` still None (reserved by the caller when live and saving)."""
        commissioned = self.commission_weekly_editorial_slate(season, week, target_articles=article_count)
        jobs = []
        for item in commissioned:
            agent = item["agent_record"]
            target = item.get("target")
            # Targeted slots are filed under their subject team; otherwise under the writer's assigned team
            subject_team_id = target["team_id"] if target else agent[5]
            p = self.compile_agent_prompt(
                agent[0], agent[1], agent[2], agent[3], agent[4], subject_team_id,
                brief, season, week, "ARTICLE", article_type=item["article_type_id"], slot_target=target
            )
            writer_name = agent[4] or agent[0]
            jobs.append(ArticleJob(
                desk="national",
                slot=item.get("slot"),
                label=f"{item['article_type_name']} by {writer_name}",
                prompt=p,
                team_id=subject_team_id,
                article_type=item["article_type_id"],
            ))
        return jobs

    def plan_weekly_fantasy(self, season: int, week: int) -> list[ArticleJob]:
        """Commission the Mu Fantasy slate and compile each article's prompt.

        Returns [] in weeks 19–23 (no fantasy slate; the page keeps the Week 18 slate)."""
        phase = fantasy_phase(week)
        if phase is None:
            return []
        slate = self.commission_fantasy_slate(season, week)
        brief = {
            "desk": "Mu Fantasy",
            "season": season,
            "publication_week": week,
            "fantasy_phase": phase,
            "this_week": fantasy_week_label(week) if week > 1 else "preseason draft prep",
            "results_available_through_week": week - 1,
            "scoring": "full PPR",
        }
        jobs = []
        for item in slate:
            agent = item["agent_record"]
            p = self.compile_agent_prompt(
                agent[0], agent[1], agent[2], agent[3], agent[4], None, brief, season, week, "ARTICLE",
                article_type=item["article_type_id"], desk_note=item["desk_note"],
            )
            jobs.append(ArticleJob(
                desk="fantasy",
                slot=item["slot"],
                label=f"{item['article_type_name']} by {item['display_name']}",
                prompt=p,
                team_id=None,
                article_type=item["article_type_id"],
            ))
        return jobs

    def dispatch_weekly_national(
        self,
        brief: dict,
        season: int,
        week: int,
        article_count: int = None,
        live: bool = False,
        model: str = DEFAULT_WRITER_MODEL,
        save_to_db: bool = False,
        max_workers: int = 5
    ):
        """Runs the global weekly wakeup logic with article-first editorial commissioning.

        Commissions the full 10-slot Editorial Matrix (docs/EDITORIAL_MATRIX.md) by default.
        article_count truncates the slate and is intended for tests/debugging only."""
        print(f"\n🌍 --- INITIATING WEEKLY NATIONAL WAKEUP (Season {season}, Week {week}) ---")
        print(f"-> Target Article Volume: {article_count if article_count is not None else 'Full Editorial Matrix'}")
        print(f"-> Concurrency Level: {max_workers} worker threads")

        # 1. Commission the Editorial Matrix slate (Hero, Slots 1–8, Standalone) and compile prompts
        jobs = self.plan_weekly_national(brief, season, week, article_count=article_count)
        print(f"\n📰 --- COMMISSIONED EDITORIAL DESK ({len(jobs)} Articles Planned) ---")
        for idx, job in enumerate(jobs, 1):
            print(f"   [{idx}] [{job.slot}] {job.label}")

        # Agent Wire posts (reactions, shares, replies) are written after the slates by
        # newsroom/social_publish.run_social_week, called from newsroom/weekly_run.py.

        print(f"\n-> Dispatching: {len(jobs)} Commissioned Editorial Matrix Articles.")

        # Reserve this week's news_feed ids in slot order so the ids are deterministic
        # (plan U1): the block is taken only when the run is live and actually saving.
        if live and save_to_db and jobs:
            with psycopg.connect(self.db.db_conn_info) as conn, conn.cursor() as cur:
                ids = reserve_feed_ids(cur, len(jobs))
                for job, fid in zip(jobs, ids):
                    job.feed_id = fid
                conn.commit()

        return run_article_jobs(
            self, jobs, season=season, week=week, live=live, model=model,
            save_to_db=save_to_db, max_workers=max_workers,
        )


    def commission_fantasy_slate(self, season: int, week: int) -> list[dict]:
        """Fantasy desk: the week's FANTASY_* slots (newsroom/fantasy_desk.py) with a writer for each.
        Writers are spread across each type's allowed_writers (fewest assignments this week first)."""
        counts = collections.defaultdict(int)
        slate = []
        for item in fantasy_slate(week):
            at_info = self.article_types_data.get(item["article_type"])
            if not at_info or not at_info.get("allowed_writers"):
                print(f"⚠️ Fantasy slot {item['slot']}: article type {item['article_type']} is not configured; skipped.")
                continue
            allowed = at_info["allowed_writers"]
            fewest = min(counts[w] for w in allowed)
            archetype = canonical_writer_archetype(random.choice([w for w in allowed if counts[w] == fewest]))
            counts[archetype] += 1
            agent_rec = self.get_agent_record(archetype)
            slate.append({
                "slot": item["slot"],
                "article_type_id": item["article_type"],
                "article_type_name": at_info.get("name", item["article_type"]),
                "archetype": archetype,
                "agent_id": agent_rec[0],
                "display_name": agent_rec[4] or agent_rec[0],
                "agent_record": agent_rec,
                "desk_note": item.get("note") or None,
            })
        return slate

    def dispatch_weekly_fantasy(
        self,
        season: int,
        week: int,
        live: bool = False,
        model: str = DEFAULT_WRITER_MODEL,
        save_to_db: bool = False,
        max_workers: int = 5,
    ) -> list:
        """Writes the week's Mu Fantasy slate (docs/done/FANTASY_EDITORIAL_MATRIX.md). No slate in Weeks 19–23."""
        jobs = self.plan_weekly_fantasy(season, week)
        if not jobs:
            print(f"[Fantasy] Week {week}: offseason, no fantasy slate (the page keeps the Week 18 slate).")
            return []
        phase = fantasy_phase(week)
        print(f"\n🏈 --- FANTASY DESK (Season {season}, Week {week}: {phase}, {len(jobs)} articles) ---")
        for idx, job in enumerate(jobs, 1):
            print(f"   [{idx}] [{job.slot}] {job.label}")

        # Reserve this week's fantasy news_feed ids in slot order so the ids are
        # deterministic (plan U1): taken only when the run is live and actually saving.
        if live and save_to_db and jobs:
            with psycopg.connect(self.db.db_conn_info) as conn, conn.cursor() as cur:
                ids = reserve_feed_ids(cur, len(jobs))
                for job, fid in zip(jobs, ids):
                    job.feed_id = fid
                conn.commit()

        return run_article_jobs(
            self, jobs, season=season, week=week, live=live, model=model,
            save_to_db=save_to_db, max_workers=max_workers,
        )

    def dispatch_team_local(
        self,
        team_id: int,
        brief: dict,
        season: int,
        week: int,
        live: bool = False,
        model: str | None = None,
        save_to_db: bool = False,
        max_workers: int = 5
    ):
        """Runs the on-demand local wakeup when a team page or Team Hub is viewed: the local beat portfolio, then
        the team's Agent Wire posts (newsroom/social_publish.run_team_social), which also share the new articles.

        `model=None` (the default) means each half keeps its own default: articles use the writer default
        (`DEFAULT_WRITER_MODEL`) and Agent Wire Local follows `social_publish.load_config()` /
        `SOCIAL_MODEL`, both `glm-5.3-flash` on OpenCode Go since D3 (JR 2026-11-13, "move everything to GLM
        for now"; `docs/reference/OPEN_DECISIONS.md`), with `SOCIAL_MODEL` still winning when it is set. That
        stays a pass-through rather than a default here: a Go model named in THIS signature's default silently
        moved every live Agent Wire Local run to OpenCode Go, past `SOCIAL_MODEL` (AUDIT R6 F3, reverted)."""
        print(f"\n📍 --- INITIATING LOCAL TEAM WAKEUP (Team {team_id}, Week {week}) ---")
        print(f"-> Concurrency Level: {max_workers} worker threads")

        # Press conference first (PRESS_CONFERENCE_PLAN §2.2): an AI team whose presser for its last game is
        # missing or FAILED runs it inline, so the beat coverage can quote the transcript. A user team's presser
        # that is still open is left alone; server.api.maybe_start_team_wakeup holds the wakeup for it.
        try:
            from newsroom import press_room
            status = press_room.ensure_team_presser(self.db.db_conn_info, team_id, season, week - 1)
            print(f"-> Presser for Week {week - 1}: {status}")
        except Exception as e:
            print(f"⚠️  Could not ensure the presser for team {team_id}, Week {week - 1}: {e}")

        with psycopg.connect(self.db.db_conn_info) as conn:
            with conn.cursor() as cur:
                # 1. Wake up ALL Beat Reporters for this team
                cur.execute("""
                    SELECT agent_id, archetype, persistent_memory, handle, display_name, assigned_team_id 
                    FROM agent_memories 
                    WHERE assigned_team_id = %s AND archetype = 'LOCAL_BEAT_REPORTER';
                """, (team_id,))
                local_beats = cur.fetchall()

                # 2. Inputs for the local beat portfolio: last week's result, this week's game, and what exists
                cur.execute("""
                    SELECT 1 FROM games
                    WHERE season = %s AND week = %s AND status = 'COMPLETED' AND %s IN (home_team_id, away_team_id)
                    LIMIT 1;
                """, (season, week - 1, team_id))
                played_last_week = cur.fetchone() is not None
                cur.execute("""
                    SELECT g.id, t.name, o.id, o.name
                    FROM games g
                    JOIN teams t ON t.id = %s
                    JOIN teams o ON o.id = CASE WHEN g.home_team_id = %s THEN g.away_team_id ELSE g.home_team_id END
                    WHERE g.season = %s AND g.week = %s AND g.status <> 'BYE' AND %s IN (g.home_team_id, g.away_team_id)
                    LIMIT 1;
                """, (team_id, team_id, season, week, team_id))
                this_week_game = cur.fetchone()
                cur.execute("""
                    SELECT DISTINCT article_type FROM news_feed
                    WHERE season = %s AND week = %s AND team_id = %s AND content_type = 'ARTICLE'
                      AND article_type LIKE 'LOCAL\\_%%';
                """, (season, week, team_id))
                existing_local_types = {r[0] for r in cur.fetchall()}

        print(f"-> Waking up {len(local_beats)} Beat Reporters.")

        # Full local beat portfolio every wakeup, dealt across the team's reporters (newsroom/local_portfolio.py):
        # postgame report (if they played last week), matchup primer (if they play this week), player spotlight,
        # and season progress report (Week 6+), skipping types the team already has this week.
        portfolio = plan_local_portfolio(
            len(local_beats), week, played_last_week, this_week_game is not None, existing_local_types
        )
        print(f"-> Local beat portfolio: {[t for _, t in portfolio] or 'nothing new to write'}")
        primer_target = None
        if this_week_game:
            game_id, team_name, opp_id, opp_name = this_week_game
            primer_target = {
                "team_id": team_id, "team_name": team_name, "game_id": game_id,
                "opponent_team_id": opp_id, "opponent_name": opp_name,
                "note": f"Preview the {team_name}' Week {week} game against the {opp_name} from the {team_name} beat.",
            }
        article_tasks = []
        for idx, (reporter_idx, assigned_local_type) in enumerate(portfolio):
            b = local_beats[reporter_idx]
            local_slot = f"Local Beat {idx + 1}"
            p = self.compile_agent_prompt(
                b[0], b[1], b[2], b[3], b[4], b[5],
                brief, season, week, "ARTICLE", article_type=assigned_local_type,
                slot_target=primer_target if assigned_local_type == LOCAL_PRIMER else None,
            )
            article_tasks.append((p, team_id, assigned_local_type, b[4] or b[0], local_slot, assigned_local_type, b[0]))

        # Saved local articles, with their reporter, for the Agent Wire shares below
        written = []

        # Helper executor for articles
        def _run_article_job(task):
            prompt, t_id, art_type, writer_name, slot_name, at_id, agent_id = task
            print(f"🚀 [LOCAL WORKER] Starting [{slot_name}]: {art_type} by {writer_name}")
            res = self._execute_agent(
                prompt, season, week, t_id, live=live, model=model or DEFAULT_WRITER_MODEL,
                save_to_db=save_to_db, slot=slot_name, article_type=at_id
            )
            print(f"✅ [LOCAL WORKER] Completed [{slot_name}]: {art_type} by {writer_name}")
            if res and res.get("article_id"):
                written.append(({"id": res["article_id"], "headline": res.get("headline"), "excerpt": res.get("excerpt"),
                                 "article_type": at_id, "slot": slot_name}, agent_id))
            return res

        # Execute Articles (in Parallel if max_workers > 1)
        if max_workers > 1 and len(article_tasks) > 1:
            print(f"\n⚡ Executing {len(article_tasks)} Local Beat Articles in Parallel ({max_workers} workers)...")
            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                futures = [executor.submit(_run_article_job, t) for t in article_tasks]
                for f in as_completed(futures):
                    try:
                        f.result()
                    except Exception as exc:
                        print(f"❌ Local Beat article exception: {exc}")
        else:
            for t in article_tasks:
                _run_article_job(t)

        # Agent Wire: beat notes, fan reactions and previews, pundits by popularity, and shares of the new articles
        if live and save_to_db:
            try:
                from newsroom.social_publish import run_team_social
                run_team_social(self.db.db_conn_info, season, week, team_id, local_articles=written,
                                model=model, max_workers=max_workers, tagger=self.entity_tagger)
            except Exception as exc:
                print(f"❌ Agent Wire team posts failed: {exc}")
        else:
            print("-> Agent Wire team posts are only written on live, saved wakeups (newsroom/social_publish.py).")
