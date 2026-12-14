"""
GM trade proposal engine (docs/done/team_management/03_GM_AGENTS_PLAN.md §2.4-2.5, Phases 4 and 7; PROJECT_SPEC §2.17).

Each week the trade window is open (1 <= week <= TRADE_DEADLINE_WEEK in season; the offseason window in
Phase 7) the engine: expires stale proposals, recomputes direction (at checkpoints) and needs, raises injury
triggers, works out the week's budget, searches two-team deals, checks legality and both GMs' acceptance, picks
the best, writes the rationale (template, or Gemini through engines/gm_rationale.py) and stores the proposals.
JR approves on #debug, makes the trade by hand in Madden and confirms; nothing here touches Madden (D7).

  python3 -m engines.gm_trade_engine [--season 2036] [--week 4] [--dry-run] [--replace] [--no-llm]
  python3 -m engines.gm_trade_engine --simulate-season [--talk-stall 0.60] [--approval 0.6] [--seasons 2000]

A deal with no user-controlled team on either side goes through engines/gm_talks.py (a short CPU-to-CPU talk): an
agreement is stored APPROVED with `talks:` and `auto_approved`, a breakdown STALLED. Advisory proposals (a user
team on one side) are stored PROPOSED for JR, exactly as before. Team control comes from the franchise registry
when it has an entry for this database (front_office.controlled_team_ids, §2.10); gm_team_settings is the fallback.

Callers. In season, `pipeline.weekly_capture.step_gm` runs the week's proposals after the engines. In the
offseason, `pipeline.league_office.run` runs the stage each stop closes out (M-3299: OFFSEASON_START -> 1 ...
PRESEASON -> 5), because that driver is the one that runs at every offseason stop.
"""
import argparse
import hashlib
import itertools
import json
import math
import os
import random

from engines import trade_value as tv
from engines.gm_direction import (SLOTS, TRADE_DEADLINE_WEEK, TRADE_POS_WEIGHT, position_group, slot_ovrs,
                                  starter_slots)
from engines.transactions_engine import OFFSEASON_ROSTER_LIMIT, ROSTER_LIMIT

# Budget (JR, 2026-10-20)
IN_SEASON_TARGET = 30                    # the LIVE in-season target: JR, 2026-12-05 (was 20, 1.5x M-3766), with the
                                         # 2025 trade shapes below. A tuning database draws IN_SEASON_TUNE_TARGET
                                         # instead, selected by `is_tuning_cur` in `in_season_target` (JR,
                                         # 2026-12-12, M-4718 N1: 30 overshot A4.in_season's 3-25 gate once picks
                                         # had value, ART-0012).
IN_SEASON_TUNE_TARGET = 20               # TUNING ONLY (JR, 2026-12-12, M-4718 N1). The A4.in_season gate allows
                                         # 3-25 executed a season and a three-season mean of 5-21. Once 3a6f68d0
                                         # gave picks value, a first season at target 30 executed 26-33 on four
                                         # seeds; 20 keeps every measured seed inside 3-25 (max 23) with the mean
                                         # under 21 (ART-0012). The live franchise keeps IN_SEASON_TARGET 30.
TALK_STALL = 0.60                        # share of CPU-to-CPU talks that break down. Measured, not assumed:
                                         # P3-08's re-run of the 2036 weeks 4-8 replay (2026-11-12, deterministic
                                         # once the books and rosters load in identity order, a9ba5a1e/d6ce55fd)
                                         # had 15 STALLED of 25 talks (0.60), identical with the LLM on and with
                                         # --no-llm; JR set the constant from that share. The pre-fix layout read
                                         # 64.0% (16 of 25) and P1-25's post-build replay 65.4%. The old 0.25
                                         # under-predicted breakdowns and over-predicted executions.
MAX_NEW_PER_WEEK = 6                     # IN-SEASON ONLY (M-3766; the offseason's own caps are below)
MAX_OPEN = 9                             # IN-SEASON ONLY (a week's engine; the offseason's own cap is below)
# Offseason pacing is TUNING-ONLY (JR, 2026-12-11, M-4632 F1). M-4574 aimed the offseason at the real 45-84
# band (median 74, docs/reference/TUNING_ACCEPTANCE_THRESHOLDS.md §0.1, A4.offseason), but the same engine runs on
# the live franchise (`pipeline/league_office.py` runs the stage on every write, `madden_mu2026` included), so a
# tuning database (`madden_tune_*`, `is_tuning_cur`) gets the tuned values and the live league keeps the parent's
# exactly: target 15-20, 6 new / 9 open a stage, one pass, and a same-stage rerun opens no more than the stage
# budget leaves (n - made_this_week, the parent's subtraction).
OFFSEASON_LIVE_RANGE = (15, 20)          # the live franchise's target (the parent's 15-20)
OFFSEASON_TUNE_RANGE = (95, 110)         # a tuning database's PACING target, not the observable. The real
                                         # offseasons run 45-84 (median 74, decision_targets.json), but the engine's
                                         # talk layer stalls about two thirds of its talks, an APPROVED deal stays in
                                         # `b["open"]` until its stop writes it (the books are re-read only after a
                                         # write), and a team therefore opens 17-25 team-stages a season (at most 5 a
                                         # stage), so an internal target of 95-110 lands the walk at 55-67 executed
                                         # by the moved method (A4 §5.8; builder-214, 2026-12-12, M-4695). Was
                                         # 55-70, which measured 39-53 (mean 45.8, 5 of 9 seeds at 45+).
OFFSEASON_LIVE_MAX_NEW = MAX_NEW_PER_WEEK
OFFSEASON_LIVE_MAX_OPEN = MAX_OPEN
OFFSEASON_TUNE_MAX_NEW = 12              # new proposals a tuning pass may open (the search's own yield is ~5)
OFFSEASON_TUNE_MAX_OPEN = 24             # concurrent open offseason proposals, tuning databases only
OFFSEASON_PASSES = 6                     # TUNING ONLY: engine runs per offseason stage. One Madden stop stands for
                                         # months of the real offseason and one search run explores only one seeded
                                         # order, so extra passes find different legal deals. Measured 2026-12-11
                                         # (M-4632 F4) on fresh 2029 clones with the 1/passes split working: one
                                         # pass 25 proposals / 9 executed, six passes 104 / 18 (the 86 extra are
                                         # stalls) - so 6 is the measured-best tuning count. The live path always
                                         # runs one pass (`offseason_passes(False)`), whatever this says
                                         # (docs/reference/A4_OFFSEASON_GENERATION.md §5.4).
DEADLINE_WEIGHT = 3                      # the last two weeks before the deadline weigh 3x
PRIOR_EXEC = (3, 2)                      # Beta(3, 2): p_exec starts at 0.6
TUNE_DB_PREFIX = "madden_tune_"          # the same prefix pipeline.watch_save.is_tuning_db uses
# Legality (sub-plan §1.1). The game's own active-roster limit is 65 (transactions_engine.ROSTER_LIMIT, the number
# the roster API reports and signings use; JR 2026-11-13, P8-16 F2), not the old 53: a franchise carrying 65 active
# players made every net-incoming trade illegal ('roster: X 66 > 53').
# The offseason ceiling is the same mod's other number: `Mu Base` installs M27-Pre80Cut65SalaryCapADD40Pr3yVer1-1
# (pre-80, cut-65), so through the offseason and on draft day (including GM stage 5 at PRESEASON) a team may carry
# 80 (transactions_engine.OFFSEASON_ROSTER_LIMIT, JR D5, M-3307 / M-3461); in season the 65 limit binds again (roster_max).
ROSTER_MIN, ROSTER_MAX_IN_SEASON, ROSTER_MAX_OFFSEASON = 46, ROSTER_LIMIT, OFFSEASON_ROSTER_LIMIT
TRADE_DEAD_MONEY = "cut_penalty"         # C4: the sending team takes a cap penalty (the PENALTY column)
CAP_MARGIN, CAP_MARGIN_DERIVED = 1_000_000, 3_000_000
RESCAN_HEADROOM = 3_000_000
FAIRNESS_SHARE, FAIRNESS_FLOOR = 0.25, 4_000_000
MIN_SLOT_GROUPS = {"QB": 1, "K": 1, "P": 1}
# Pick depth (JR, 2026-10-22, week 8: SF and PHI kept bleeding Day-3 picks over a series of trades). A team that
# isn't a strong contender never has more than MAX_PICKS_OUT of its own picks in one draft traded away (executed
# trades and open proposals); every own pick already gone from a draft makes its remaining picks there dearer.
MAX_PICKS_OUT = 2
MAX_PICKS_OUT_SEASON = 4                 # own picks sent in one season's trades, every draft together
STRONG_CONTEND_D = 1.5                   # direction score D of a CONTEND team exempt from MAX_PICKS_OUT
PICK_SCARCITY = 0.35                     # owner's pick value x (1 + 0.35 x own picks gone from that draft)
# Starter depth (JR, 2026-10-22, Teddy Higgins): in season a team never sends a starter without a healthy player
# left to take his slot, and never its last healthy player at a Madden position the group's slots can't cover.
MIN_HEALTHY_POS = {"C": 1}
# Division rivals (JR, 2026-10-20: "very unlikely they're getting traded in division", proposal #1; the rivalry x
# contention matrix is JR, 2026-11-09, UNILATERAL_TRADE_ENGINE_PLAN D2/D3). An elite player never moves inside his
# division (a hard legality block); anything else sent to a rival costs the sender a share of its league value on top
# of what he gives up, scaled by both teams' contention status, so in-division and contender-to-contender deals stay
# rare and dear while a rebuilding team across the conference is nearly untaxed.
ELITE_OVR = 88                           # 215 of ~1,700 rostered players (13%, ~6-7 a team): the Pro Bowl tier
DIV_CONTEND_MAX_OVR = 84                 # in-season division block when both teams are in the race (CONTEND/HUNT)
DIVISION_TAX = 0.50                      # division baseline (at least one side is OUT)
DIV_HUNT_TAX = 0.65                      # same division, both in the race (at least one HUNT, neither OUT)
DIV_CONTEND_TAX = 0.75                   # same division, both CONTEND
CONFERENCE_TAX = 0.10                    # same conference baseline (seller is OUT, receiver is CONTEND/HUNT)
CONF_OUT_TAX = 0.05                      # same conference, receiver is OUT (not a playoff threat)
CONF_HUNT_TAX = 0.25                     # same conference, both in the race (at least one HUNT)
CONF_CONTEND_TAX = 0.40                  # same conference, both CONTEND
INTERCONF_CONTEND_TAX = 0.05             # different conference, both CONTEND (0.0 otherwise)
# Acceptance
THETA = 1_500_000                        # theta_T = $1.5M x (1 - aggressiveness) (offseason, draft day)
THETA_SHAPED = 300_000                   # in season, where the price ladder sets the price
URGENT_OVERPAY = 2_000_000               # a CONTEND team with an urgent need accepts down to -$2M x risk
# Offseason acceptance widening (JR, 2026-12-12, M-4679; tuning databases only, OFFSEASON window only). θ_T is both
# the initiator's bar and the base of the receiver's floor, so this one scale widens both. 1.0 is the parent bar;
# the live league and the in-season and DRAFT_DAY windows always read 1.0 (the gate fails closed).
OFFSEASON_TUNE_THETA_SCALE = 0.0
SOFTMAX_TEMP = 1_000_000
OPTION_K = 3                             # opening options the unilateral search leaves for gm_talks (FIRM + anchors)
ANCHOR_ASSET_PENALTY = 250_000           # an anchor package's extra asset costs this much in the chooser's ranking
# Search
MAX_ASSETS = 3
TOP_CANDIDATES = 8
TOP_TARGETS = 6
TRADE_NEED_MIN_WEIGHT = 0.5              # K and P needs are left to the CPU's signings
BUYER_FACTOR = {"CONTEND": 1.5, "RETOOL": 1.0, "REBUILD": 0.6}
# Legality-aware construction (JR, 2026-12-11, M-4657; docs/reference/A4_OFFSEASON_GENERATION.md §5). In the
# offseason the search builds each package inside the gates instead of enumerating every combination and refusing
# ~98% of them (93% of the lottery's refusals were the buyer's cap): the return package is salary- and value-matched
# to the target, and only packages whose post-deal cap both sides, fairness band, roster/slot counts and own-pick
# depth already hold are kept. These are generator internals, not tuning constants: none is declared in
# engines/tuning/tuning_ledger.py's DECLARED (checked 2026-12-11).
CONSTRUCT_SALARY_POOL = 10               # return players kept by outgoing salary (cap_hit - dead money)
CONSTRUCT_VALUE_POOL = 6                 # return players kept by league value, deduped with the salary pool
CONSTRUCT_COMBOS = 3                     # players enumerated in the return package (MAX_ASSETS - the core)
PER_CORE_KEEP = 4                        # constructed packages kept per (initiator, counterpart, core)
SELL_AGE = 28
# In-season trade shapes (JR, 2026-10-20, from Spotrac's 2025 in-season trades: 22, ~18 of them one player for
# one or two Day-3 picks; player-for-player rare and like-for-like; two deadline-day blockbusters for elite
# prime-age players; no multi-player packages, no starting QBs).
SHAPE_MIX = {"RENTAL": 80, "SWAP": 15, "BLOCKBUSTER": 5}
BLOCKBUSTER_WEEKS = (TRADE_DEADLINE_WEEK - 1, TRADE_DEADLINE_WEEK)
MAX_BLOCKBUSTERS = 2
BLOCKBUSTER_OVR, BLOCKBUSTER_MAX_AGE = 88, 28
BLOCKBUSTER_YOUNG_AGE = 25               # the at-most-one player a blockbuster buyer adds
LATE_ROUNDS = (5, 6, 7)                  # sweeteners and pick swaps
SWAP_OVR_GAP = 4
ADJACENT_GROUPS = {"EDGE": {"DT", "LB"}, "DT": {"EDGE"}, "LB": {"EDGE", "S"}, "CB": {"S"}, "S": {"CB", "LB"},
                   "OT": {"IOL"}, "IOL": {"OT"}, "WR": {"TE"}, "TE": {"WR"}, "RB": set(), "QB": set()}
VETERAN_YEARS_LEFT = 2                   # targets favour veterans with 1-2 contract years left
VETERAN_WEIGHT = 1.5
# Injury trigger (§2.5)
INJURY_TRIGGER_WEEKS = 4
INJURY_CLEAR_WEEKS = 2
INJURY_FIRST_P = 0.35
INJURY_EXTRA_P = 0.5
RUMOR_SHARE = 0.4
OFFSEASON_WEEK = 24                      # league week of every offseason / draft-day proposal
# The offseason window runs post-Super Bowl through the preseason over these stages; the draft stage weighs 3x.
OFFSEASON_STAGES = ("post-Super Bowl", "re-signing", "free agency", "draft", "preseason")
POST_CUTDOWN_GM_STAGE = len(OFFSEASON_STAGES)   # 5: LEAGUE_STAGE_GM_STAGE puts CUTDOWN and PRESEASON in it; kept for callers/tests
DRAFT_STAGE = 4
DRAFT_DAY_PICKS = 32                     # draft-day proposals: only while the GM agents make the Round 1 picks
DRAFT_DAY_MAX_P = 0.5
DRAFT_DAY_SHARE = 0.5                    # draft day gets half the draft stage's expected trades
DRAFT_DAY_PREMIUM = 1.35                 # a team trading up covets the player on the board at that pick; when step 4's
                                         # team boards exist, run_draft_day gets a per-buyer premium from them instead
                                         # (engines/draft_room.draft_day_premiums)
ROUND_TRADE_TARGET = 5                   # Rounds 2-7: executed trades a round, about 30 a draft (06 plan §4); its own
ROUND_MAX_PROPOSALS = 8                  # budget, outside the offseason's 15-20 (counts_for_pacing false)
ROUND_PREMIUM_FLOOR = 1.6                # a round buyer's least premium (JR, 2026-10-27; the top of the board range)
NEXT_YEAR_MIN_ROUND = 4                  # round trades may pay with next year's picks from this round on (Q2)
ROUND_THETA_SHARE = 0.1                  # a round trade's θ_T: 10% of the moved pick's league value x (1 - aggr.); the
                                         # flat THETA ($1.5M) is most of a Round 3-7 pick's whole value


# ------------------------------------------------------------------ window ----
def trades_open(week, window="IN_SEASON"):
    if window == "IN_SEASON":
        return 1 <= week <= TRADE_DEADLINE_WEEK
    return window in ("OFFSEASON", "DRAFT_DAY")


def window_for(week):
    """The trade window for league_state's week: in season through the deadline, closed from the deadline to the
    Super Bowl, the offseason from week 24 (the draft is DRAFT_DAY, run_draft_day)."""
    if 1 <= week <= TRADE_DEADLINE_WEEK:
        return "IN_SEASON"
    if week >= OFFSEASON_WEEK:
        return "OFFSEASON"
    return None


SUPER_BOWL_WEEK = 23


def league_window(cur):
    """(season, engine week, window) for league_state. An offseason save load pins league_state at week 24
    (`engines.season_state.record_offseason_stop`), and the Super Bowl load leaves week 23 with its game COMPLETED:
    both are the offseason (engine week 24), and so is any week 24+ before the Season scan starts the next season.
    Otherwise window_for(week) (None = closed)."""
    cur.execute("SELECT current_season, current_week FROM league_state WHERE id = 1")
    season, week = cur.fetchone()
    if week >= OFFSEASON_WEEK:
        return season, week, "OFFSEASON"
    if week == SUPER_BOWL_WEEK:
        cur.execute("SELECT 1 FROM games WHERE season = %s AND week = %s AND status = 'COMPLETED' LIMIT 1",
                    (season, SUPER_BOWL_WEEK))
        if cur.fetchone():
            return season, OFFSEASON_WEEK, "OFFSEASON"
    return season, week, window_for(week)


def value_season(season, window):
    """The season whose contracts and cap a trade changes: the next one in the offseason (Madden's cap year has
    turned over), else this one."""
    return season + 1 if window in ("OFFSEASON", "DRAFT_DAY") else season


def next_stage(current):
    """The offseason stage after `current` (None = none run yet); None after the last one."""
    n = (current or 0) + 1
    return n if n <= len(OFFSEASON_STAGES) else None


# The league office's stage -> the GM agents' stage it closes out (M-3299). The office stops at eight points;
# the three free-agency stops all belong to GM stage 3, and the stop after the draft (UDFA) and the two preseason
# stops close out stages 4 and 5. Reading the stage off the office's own name, not off the league week, keeps the
# two calendars from drifting apart: it is the office that knows which Madden stop a write belongs to.
LEAGUE_STAGE_GM_STAGE = {"OFFSEASON_START": 1, "RESIGN": 2, "FREE_AGENCY": 3, "COMBINE": 3, "PRO_DAY": 3,
                         "DRAFT": 4, "UDFA": 4, "CUTDOWN": 5, "PRESEASON": 5}


def run_stage_passes(cur, season, stage, llm=None, talk_llm=None, log=print, dry_run=False, replace=False,
                     request_signals=None):
    """One offseason stage's engine passes, one report each.

    A tuning database runs `OFFSEASON_PASSES` searches a stage — each pass takes a different seeded order and finds
    different legal, accepted deals — and the live franchise always runs one, the parent's behaviour (M-4632
    F1/F4). The league office's stage loop was the only caller that honoured this, so the manual next-stage paths
    (the #debug button's `pipeline.weekly_capture.step_gm(next_stage=True)` and the CLI's `--next-stage`) gave a
    tuning stage one of its six passes and then marked the stage done (audit-cp M-4656 N-1); they call this too.
    `replace` clears this stage's open proposals on pass 1 only, never between passes; a stored pass's proposals
    are in `b["hashes"]` next pass, so a repeated deal is never offered twice."""
    passes = offseason_passes(is_tuning_cur(cur))
    return [run_week(cur, season, OFFSEASON_WEEK, dry_run=dry_run, replace=replace and pass_no == 1, llm=llm,
                     log=log, stage=stage, request_signals=request_signals, talk_llm=talk_llm, pass_no=pass_no)
            for pass_no in range(1, passes + 1)]


def run_league_office_stage(cur, league_stage, llm=None, talk_llm=None, log=print):
    """Run the offseason stage the league office's `league_stage` closes out; returns [(stage, report)] (empty
    when the stage has none, the league isn't in the offseason, or that stage already ran).

    The league office is the only driver that runs at every offseason stop (pipeline/league_office.py, and the
    season loop's ingest through pipeline/watch_save.py), so it is where the GM agents' stage belongs; M-3299
    found `step_gm` reachable only from a weekly/playoff run, which the offseason never makes, so no stage ran at
    all for three seasons. Idempotent: `gm_offseason_state` records each stage, and a stop that already ran one
    runs nothing. A stage the office never stopped at is caught up here (the loop advances one at a time).
    The caller owns the transaction and must commit; a failure is the caller's to report, never a stage to lose.
    """
    stage_due = LEAGUE_STAGE_GM_STAGE.get(league_stage)
    if not stage_due:
        return []
    season, _week, window = league_window(cur)
    if window != "OFFSEASON":
        log(f"  GM offseason stage skipped: the league isn't in the offseason ({league_stage})")
        return []
    done = read_stage(cur, season) or 0
    out = []
    while done < stage_due:
        n = done + 1
        reps = run_stage_passes(cur, season, n, llm=llm, talk_llm=talk_llm, log=log)
        proposals = sum(len(r["proposals"]) for r in reps)
        agreed = sum(len((r.get("talks") or {}).get("agreed") or ()) for r in reps)
        stalled = sum(len((r.get("talks") or {}).get("stalled") or ()) for r in reps)
        expired = sum(len(r["expired"]) for r in reps)
        log(f"  GM offseason stage {n} ({OFFSEASON_STAGES[n - 1]}): {proposals} new proposals, "
            f"{agreed} talks agreed, {stalled} stalled, {expired} expired over {len(reps)} passes")
        out.append((n, {"proposals": [p for r in reps for p in r["proposals"]], "passes": reps}))
        done = n
    return out


def read_stage(cur, season):
    cur.execute("SELECT to_regclass('gm_offseason_state') IS NOT NULL")
    if not cur.fetchone()[0]:
        return None
    cur.execute("SELECT stage FROM gm_offseason_state WHERE season = %s", (season,))
    r = cur.fetchone()
    return r[0] if r else None


def write_stage(cur, season, stage, proposals):
    cur.execute("""INSERT INTO gm_offseason_state (season, stage, stage_run_at, proposals)
                   VALUES (%s, %s, now(), %s) ON CONFLICT (season) DO UPDATE SET stage = EXCLUDED.stage,
                   stage_run_at = now(), proposals = EXCLUDED.proposals""", (season, stage, proposals))


def roster_max(window, stage=None):
    """The active-roster ceiling for a deal: ROSTER_MAX_IN_SEASON (65) in season; in the offseason and on draft day
    ROSTER_MAX_OFFSEASON (80, the pre-80 cut-65 mod: M-3307), including GM stage 5 which runs at PRESEASON
    (M-3456/M-3461)."""
    if window == "IN_SEASON":
        return ROSTER_MAX_IN_SEASON
    return ROSTER_MAX_OFFSEASON


def flag_value(p, key):
    """An int stored as flag 'key:<n>' (offseason stage, draft-day pick), else None."""
    for f in p.get("flags") or []:
        if f.startswith(key + ":") and f[len(key) + 1:].isdigit():
            return int(f[len(key) + 1:])
    return None


def expire_stale(open_props, week, window="IN_SEASON", stage=None, pick=None, round_no=None):
    """[(proposal_id, reason)] for PROPOSED/APPROVED proposals the league has moved past: their week is gone, the
    deadline passed, a later offseason stage started, a later pick is on the clock (draft day) or a later round
    started (round_no: Round 1's proposals carry no round flag). JR may still confirm an expired one he already made
    at the console. An approved CPU deal (flag `auto_approved`) is left alone: the league office retries it next
    write and expires it itself on the second refusal (TRADE_NEGOTIATIONS_PLAN §2.5), so expiring it here would
    lose the retry."""
    out = []
    for p in open_props:
        if p["status"] not in ("PROPOSED", "APPROVED"):
            continue
        why = stale_reason(p, week, window, stage, pick, round_no)
        if why is None:
            continue
        if "auto_approved" in (p.get("flags") or []) and window is not None \
                and p.get("trade_window", "IN_SEASON") == window:
            continue                 # its window is still open: the league office retries, and record_written
            #                          expires it on the second refusal. Past the window it expires here, or a
            #                          leftover deal would be written after the deadline.
        out.append((p["id"], why))
    return out


def stale_reason(p, week, window="IN_SEASON", stage=None, pick=None, round_no=None):
    """Why the league has moved past this proposal, or None. The one rule `expire_stale` and the league office's
    `step_engine_trades` share, so an approved CPU deal can't be written past its own window."""
    pw = p.get("trade_window", "IN_SEASON")
    if pw == "OFFSEASON" and stage is not None and (flag_value(p, "stage") or 0) < stage:
        return f"offseason stage {flag_value(p, 'stage')} is over"
    if pw == "DRAFT_DAY" and round_no is not None and (flag_value(p, "round") or 1) < round_no:
        return f"Round {flag_value(p, 'round') or 1} was simmed"
    if pw == "DRAFT_DAY" and (pick is not None and (flag_value(p, "pick") or 0) < pick or
                              window == "OFFSEASON" and (stage or 0) > DRAFT_STAGE):
        return "the pick was made"
    if pw in ("OFFSEASON", "DRAFT_DAY") and window == "IN_SEASON":
        return "the offseason is over"
    if pw == "IN_SEASON" and not trades_open(week, "IN_SEASON"):
        return "trade deadline passed"
    if p.get("expires_week") is not None and week > p["expires_week"]:
        return f"expired after week {p['expires_week']}"
    return None


# ------------------------------------------------------------------ budget ----
# In-season weekly shape (2025: 13 of 22 trades in the final 8 days, 8 on deadline day): weeks 1-6 weigh 1, the
# week before the deadline 3, deadline week 6, so weeks 7-8 carry 9/15 = 60% of the target.
IN_SEASON_SHAPE = {TRADE_DEADLINE_WEEK - 1: 3, TRADE_DEADLINE_WEEK: 6}
IN_SEASON_MAX_NEW = {TRADE_DEADLINE_WEEK - 1: 12, TRADE_DEADLINE_WEEK: 21}   # other weeks: MAX_NEW_PER_WEEK
IN_SEASON_MAX_OPEN = 24


def week_shape(week):
    return IN_SEASON_SHAPE.get(week, 1)


def max_new(week):
    return IN_SEASON_MAX_NEW.get(week, MAX_NEW_PER_WEEK)


def scaled_target(target, first_week):
    """The season target scaled to the weeks the engine runs (sub-plan §7 Q2: 2036 starts at week 4)."""
    full = sum(week_shape(w) for w in range(1, TRADE_DEADLINE_WEEK + 1))
    left = sum(week_shape(w) for w in range(max(1, first_week), TRADE_DEADLINE_WEEK + 1))
    return target * left / full


def p_exec(executed, decided):
    a, b = PRIOR_EXEC
    return (a + executed) / (a + b + decided)


def poisson(rng, lam):
    if lam <= 0:
        return 0
    k, p, l = 0, 1.0, math.exp(-lam)
    while True:
        p *= rng.random()
        if p <= l:
            return k
        k += 1


def run_budget(cur, season, week, window, stage, executed, decided, open_count, first_week=1, pass_no=1,
               tuning=None):
    """This run's budget and its open cap, read from the database's own gate (M-4632 F1/F4).

    In season: `weekly_budget` and `MAX_OPEN`, unchanged. In the offseason: `offseason_budget` with the passes and
    caps the connection is entitled to — one pass, 6 new and 9 open live (the parent), `OFFSEASON_PASSES` and the
    tuned caps on a tuning database. `passes` is read here, at call time, from the constant the caller actually
    runs at (F4: binding it at import meant `run_week` never exercised the 1/passes split)."""
    if window == "IN_SEASON":
        tuning = is_tuning_cur(cur) if tuning is None else tuning
        return weekly_budget(season, week, executed, decided, open_count, first_week,
                             target=in_season_target(tuning)), MAX_OPEN
    tuning = is_tuning_cur(cur) if tuning is None else tuning
    bud = offseason_budget(season, stage, executed, decided, open_count, pass_no=pass_no,
                           passes=offseason_passes(tuning), tuning=tuning)
    return bud, offseason_caps(tuning)[1]


def new_proposals(budget_n, made_this_week, window, tuning=False):
    """How many new proposals this run may open. In season, and on the live offseason (the parent's rule), what
    this week/stage already made is subtracted, so a same-stage rerun opens only the budget's remainder (never a
    second full stage); a tuning database paces per pass instead (`offseason_budget` divides the stage's
    expectation), and its repeated deals are filtered by deal_hash."""
    return max(0, budget_n - (made_this_week if window == "IN_SEASON" or not tuning else 0))


def weekly_budget(season, week, executed, decided, open_count, first_week=1, target=None):
    """{n, e_w, p_exec, target}: this week's new proposals. e_w = (target - executed) x shape_w / remaining shape;
    n ~ Poisson(e_w / p_exec), seeded random.Random(f"{season}:{week}"), capped at max_new(week) (6; 12 and 21 in
    the two deadline weeks) and by IN_SEASON_MAX_OPEN open proposals. `target` is resolved at call time (the live
    IN_SEASON_TARGET unless the caller passes the tuning value `in_season_target` returned), so a constant change
    is never bound at import."""
    tgt = scaled_target(IN_SEASON_TARGET if target is None else target, first_week)
    remaining = sum(week_shape(w) for w in range(week, TRADE_DEADLINE_WEEK + 1))
    e_w = max(0.0, tgt - executed) * week_shape(week) / remaining if remaining else 0.0
    pe = p_exec(executed, decided)
    rng = random.Random(f"{season}:{week}")
    n = poisson(rng, e_w / pe if pe else 0)
    n = max(0, min(n, max_new(week), IN_SEASON_MAX_OPEN - open_count))
    return {"n": n, "e_w": round(e_w, 3), "p_exec": round(pe, 3), "target": round(tgt, 2), "executed": executed}


def is_tuning_cur(cur):
    """True when the connection is open on a tuning database (`madden_tune_*`), the only place the offseason
    tuning constants apply (JR, 2026-12-11, M-4632 F1). Fails closed: an unreadable name is the live path."""
    try:
        name = cur.connection.info.dbname
    except Exception:          # noqa: BLE001 - a test double or a closing connection is the live path
        return False
    return str(name or "").lower().startswith(TUNE_DB_PREFIX)


def in_season_target(tuning=False):
    """The in-season trade target for this connection: the tuned value on a tuning database, JR's live 30
    otherwise (M-4718 N1). The same `is_tuning_cur` gate every tuned constant reads."""
    return IN_SEASON_TUNE_TARGET if tuning else IN_SEASON_TARGET


def offseason_caps(tuning=False):
    """(new a pass, concurrent open) for the offseason: the tuned caps on a tuning database, the parent's live."""
    return (OFFSEASON_TUNE_MAX_NEW, OFFSEASON_TUNE_MAX_OPEN) if tuning else (OFFSEASON_LIVE_MAX_NEW,
                                                                           OFFSEASON_LIVE_MAX_OPEN)


def offseason_passes(tuning=False):
    """Engine runs a stage makes: the tuned count on a tuning database, one (the parent) live."""
    return OFFSEASON_PASSES if tuning else 1


def offseason_target(season, tuning=False):
    lo, hi = OFFSEASON_TUNE_RANGE if tuning else OFFSEASON_LIVE_RANGE
    return random.Random(f"offseason:{season}").randint(lo, hi)


def offseason_shape(stage):
    return DEADLINE_WEIGHT if stage == DRAFT_STAGE else 1


def offseason_budget(season, stage, executed, decided, open_count, target=None, stages=len(OFFSEASON_STAGES),
                     passes=None, pass_no=1, tuning=False):
    """The offseason uses the same pacing over its own stages (1..5, the draft stage weighted 3x); its target is
    drawn from `OFFSEASON_TUNE_RANGE` per offseason on a tuning database (`OFFSEASON_LIVE_RANGE` live, the parent's 15-20)
    and draft-day trades count toward it.

    `passes` runs the engine opens per stage (one Madden stop stands for months of the real offseason, and one
    search run yields only a handful of proposals), so each pass expects its 1/`passes` share of the stage's
    expectation; `None` reads `offseason_passes(tuning)`, so the caller must pass the value it actually runs at
    call time (M-4632 F4: binding `OFFSEASON_PASSES` at import meant the 1/passes split was never exercised). The
    caps are the offseason's own (`offseason_caps`), never the in-season week's: `MAX_NEW_PER_WEEK`/`MAX_OPEN`
    keep pacing weeks 1-8 of a season exactly as M-3766 set them."""
    passes = offseason_passes(tuning) if passes is None else passes
    max_new, max_open = offseason_caps(tuning)
    target = target if target is not None else offseason_target(season, tuning=tuning)
    shape = offseason_shape
    remaining = sum(shape(s) for s in range(stage, stages + 1))
    e = max(0.0, target - executed) * shape(stage) / remaining if remaining else 0.0
    pe = p_exec(executed, decided)
    rng = random.Random(f"{season}:offseason:{stage}" + ("" if pass_no == 1 else f":{pass_no}"))
    # `e_w` stays the stage's own expectation (what the stage is worth over all its passes); the pass draws its
    # 1/passes share of it
    n = max(0, min(poisson(rng, e / (pe * max(1, passes)) if pe else 0), max_new, max_open - open_count))
    return {"n": n, "e_w": round(e, 3), "pass_e": round(e / max(1, passes), 3), "p_exec": round(pe, 3),
            "target": target, "executed": executed, "pass": pass_no, "passes": passes}


def simulate_season(approval=0.6, seasons=2000, first_week=1, seed=0, detail=False, talk_stall=TALK_STALL,
                    target=None):
    """Replay the in-season budget in the all-CPU era: every proposal is a CPU-to-CPU talk, which stalls with
    probability `talk_stall` (decided but not executed) and otherwise agrees and is executed with no step from JR
    (§2.6). A stall counts as decided, so the pacing raises the proposal count and the season total stays near the
    target. `approval` is kept for the old callers/CLI but no longer decides a CPU deal (an advisory proposal with a
    user team is not simulated). Every proposal is decided in its week and gets a shape from SHAPE_MIX (a
    blockbuster only in the two deadline weeks, at most MAX_BLOCKBUSTERS a season; a stalled talk executes nothing).
    Returns the mean executed count, or with detail {mean, by_week, by_shape} (means per season)."""
    talk_stall = max(0.0, min(1.0, talk_stall))
    rng = random.Random(seed)
    total = 0
    by_week = {w: 0 for w in range(first_week, TRADE_DEADLINE_WEEK + 1)}
    by_shape = {k: 0 for k in SHAPE_MIX}
    for s in range(seasons):
        executed = decided = blockbusters = 0
        for w in range(first_week, TRADE_DEADLINE_WEEK + 1):
            n = weekly_budget(10_000 + s, w, executed, decided, 0, first_week, target=target)["n"]
            for _ in range(n):
                decided += 1
                shapes = [k for k in SHAPE_MIX if k != "BLOCKBUSTER" or
                          (w in BLOCKBUSTER_WEEKS and blockbusters < MAX_BLOCKBUSTERS)]
                r = rng.random() * sum(SHAPE_MIX[k] for k in shapes)
                shape = shapes[-1]
                for k in shapes:
                    r -= SHAPE_MIX[k]
                    if r <= 0:
                        shape = k
                        break
                if rng.random() < talk_stall:
                    continue                                   # the talk broke down: decided, not executed
                executed += 1
                by_week[w] += 1
                by_shape[shape] += 1
                blockbusters += shape == "BLOCKBUSTER"
        total += executed
    if not detail:
        return total / seasons
    return {"mean": total / seasons, "by_week": {w: v / seasons for w, v in by_week.items()},
            "by_shape": {k: v / seasons for k, v in by_shape.items()}}


# ------------------------------------------------------------------- books ----
def apply_team_control(cur, books):
    """Overlay JR's team control from the franchise registry (plan §2.10, D8). When the registry has an entry for
    this database, `front_office.controlled_team_ids` is the source of truth and `gm_team_settings.user_controlled`
    is only the fallback (None: no entry, so the rows' values stand). Each team's `user_controlled` is set from the
    registry either way; `suggestions_on` still comes from gm_team_settings."""
    from engines import front_office                         # lazy: front_office imports the trade engine's helpers
    ids = front_office.controlled_team_ids(cur)
    if ids is not None:
        for tid, gm in books["gm"].items():
            gm["user_controlled"] = tid in ids
    return books


def _num(v):
    """A stat value as a plain number (a Decimal 10.0 becomes 10, 9.5 stays 9.5; None becomes 0)."""
    if v is None:
        return 0
    try:
        f = float(v)
    except (TypeError, ValueError):
        return v
    return int(f) if f.is_integer() else round(f, 1)


DEF_GROUPS = {"EDGE", "DT", "LB", "CB", "S"}


def load_season_stats(cur, season):
    """{player_id: stats} for the season (PROJECT_SPEC §2.17 fact sheet): one row per player that has a row in a
    season_stat_* category table, carrying only the columns a fact-sheet line needs (offense, defense, blocking,
    kicking, punting) plus games_played from season_stat_general. A player with no category row isn't included, so
    the sheet's performance can be null (never invented)."""
    out = {}

    def put(pid, vals):
        if pid is None:
            return
        out.setdefault(pid, {}).update(vals)

    cur.execute("""SELECT player_id, completions, pass_attempts, pass_yards, pass_tds, interceptions,
                          rush_attempts, rush_yards, rush_tds, receptions, rec_yards, rec_tds
                   FROM season_stats WHERE season = %s AND player_id IS NOT NULL""", (season,))
    for r in cur.fetchall():
        put(r[0], {"completions": r[1], "pass_attempts": r[2], "pass_yards": r[3], "pass_tds": r[4],
                   "interceptions": r[5], "rush_attempts": r[6], "rush_yards": r[7], "rush_tds": r[8],
                   "receptions": r[9], "rec_yards": r[10], "rec_tds": r[11]})
    cur.execute("SELECT player_id, tackles, sacks, ints FROM season_stat_defense WHERE season = %s", (season,))
    for pid, tackles, sacks, ints in cur.fetchall():
        put(pid, {"tackles": tackles, "sacks": sacks, "ints": ints})
    cur.execute("SELECT player_id, sacks_allowed FROM season_stat_blocking WHERE season = %s", (season,))
    for pid, sacks_allowed in cur.fetchall():
        put(pid, {"sacks_allowed": sacks_allowed})
    cur.execute("SELECT player_id, fgm, fga, fg_long, xpm, xpa FROM season_stat_kicking WHERE season = %s",
                (season,))
    for pid, fgm, fga, fg_long, xpm, xpa in cur.fetchall():
        put(pid, {"fgm": fgm, "fga": fga, "fg_long": fg_long, "xpm": xpm, "xpa": xpa})
    cur.execute("SELECT player_id, punts, average, inside_20 FROM season_stat_punting WHERE season = %s",
                (season,))
    for pid, punts, average, inside_20 in cur.fetchall():
        put(pid, {"punts": punts, "average": average, "inside_20": inside_20})
    cur.execute("SELECT player_id, games_played FROM season_stat_general WHERE season = %s", (season,))
    for pid, games in cur.fetchall():
        if pid in out:
            out[pid]["games"] = games
    return out


def load_team_form(cur, season, week):
    """{team_id: {"last3": ["W 24-17", ...], "streak": "W3"}} from COMPLETED games strictly before `week`, last3
    newest first and streak counted from the latest game back. Teams with no earlier game aren't included."""
    cur.execute("""SELECT week, home_team_id, away_team_id, home_score, away_score
                   FROM games WHERE season = %s AND status = 'COMPLETED' AND week < %s ORDER BY week, id""",
                (season, week))
    by_team = {}
    for _w, home, away, home_score, away_score in cur.fetchall():
        for tid, own, opp, in ((home, home_score, away_score), (away, away_score, home_score)):
            if tid is None:
                continue
            own, opp = own or 0, opp or 0
            result = "W" if own > opp else "L" if own < opp else "T"
            by_team.setdefault(tid, []).append((result, own, opp))
    out = {}
    for tid, games in by_team.items():
        results = [g[0] for g in games]
        streak = 1
        for result in reversed(results[:-1]):
            if result != results[-1]:
                break
            streak += 1
        out[tid] = {"last3": [f"{r} {o}-{p}" for r, o, p in games[-3:]][::-1],
                    "streak": f"{results[-1]}{streak}"}
    return out


def _game_line(group, s):
    """A compact one-game stat line for a position group (the season line's group map)."""
    n = _num
    if group == "QB":
        return f"{n(s.get('completions'))}/{n(s.get('pass_attempts'))}, {n(s.get('pass_yards'))} yds, " \
               f"{n(s.get('pass_tds'))} TD"
    if group == "RB":
        return (f"{n(s.get('rush_attempts'))} car, {n(s.get('rush_yards'))} yds, {n(s.get('rush_tds'))} TD")
    if group in ("WR", "TE"):
        return f"{n(s.get('receptions'))}-{n(s.get('rec_yards'))}-{n(s.get('rec_tds'))}"
    if group in DEF_GROUPS:
        return f"{n(s.get('tackles'))} tkl, {n(s.get('sacks'))} sacks, {n(s.get('ints'))} INT"
    return None


def _fill_recent(out, rows, meta, abbrs):
    for pid, games in rows.items():
        group, team = meta.get(pid, (None, None))
        lines = []
        for _key, stats, home, away in games[-3:]:
            base = _game_line(group, stats)
            if not base:
                continue
            at_home = home == team
            opp = away if at_home else home
            if opp is not None:
                base += f" {'vs' if at_home else '@'} {abbrs.get(opp, opp)}"
            lines.append(base)
        out[pid] = lines[::-1]


def recent_form(cur, player_ids, season, week):
    """{player_id: [line, ...]} for at most the last three COMPLETED games strictly before `week` (newest first),
    from player_stats for offense (QB/RB/WR/TE) and game_stat_defense for defense (EDGE/DT/LB/CB/S). OL, K and P
    carry no per-game line here ([]). Only the players in the deal are read."""
    from engines.gm_direction import position_group
    ids = [pid for pid in (player_ids or []) if pid is not None]
    out = {pid: [] for pid in ids}
    if not ids:
        return out
    cur.execute("SELECT player_id, position, team_id FROM player_seasons WHERE season = %s AND player_id = ANY(%s)",
                (season, list(ids)))
    meta = {pid: (position_group(pos), team_id) for pid, pos, team_id in cur.fetchall()}
    cur.execute("SELECT id, abbreviation FROM teams WHERE abbreviation IS NOT NULL")
    abbrs = dict(cur.fetchall())
    offense = [pid for pid in ids if meta.get(pid, (None,))[0] in ("QB", "RB", "WR", "TE")]
    defense = [pid for pid in ids if meta.get(pid, (None,))[0] in DEF_GROUPS]
    if offense:
        cur.execute("""SELECT ps.player_id, ps.completions, ps.pass_attempts, ps.pass_yards, ps.pass_tds,
                              ps.rush_attempts, ps.rush_yards, ps.rush_tds, ps.receptions, ps.rec_yards,
                              ps.rec_tds, g.week, g.home_team_id, g.away_team_id, g.id
                       FROM player_stats ps JOIN games g ON g.id = ps.game_id
                       WHERE ps.player_id = ANY(%s) AND g.season = %s AND g.status = 'COMPLETED' AND g.week < %s
                       ORDER BY g.week, g.id""", (offense, season, week))
        rows = {}
        for r in cur.fetchall():
            rows.setdefault(r[0], []).append(((r[11], r[14]), {"completions": r[1], "pass_attempts": r[2],
                                         "pass_yards": r[3], "pass_tds": r[4], "rush_attempts": r[5],
                                         "rush_yards": r[6], "rush_tds": r[7], "receptions": r[8],
                                         "rec_yards": r[9], "rec_tds": r[10]}, r[12], r[13]))
        _fill_recent(out, rows, meta, abbrs)
    if defense:
        cur.execute("""SELECT gs.player_id, gs.tackles, gs.sacks, gs.ints, g.week, g.home_team_id,
                              g.away_team_id, g.id
                       FROM game_stat_defense gs JOIN games g ON g.id = gs.game_id
                       WHERE gs.player_id = ANY(%s) AND g.season = %s AND g.status = 'COMPLETED' AND g.week < %s
                       ORDER BY g.week, g.id""", (defense, season, week))
        rows = {}
        for r in cur.fetchall():
            rows.setdefault(r[0], []).append(((r[4], r[7]), {"tackles": r[1], "sacks": r[2], "ints": r[3]},
                                             r[5], r[6]))
        _fill_recent(out, rows, meta, abbrs)
    return out


def read_open_negotiations(cur, season):
    """{player_id: {team_index, team}} for the live Madden contract negotiations this season (the
    player_negotiations rows pipeline/load_save.py writes from the reader's `open_negotiation`, M-4932). A
    database without the migration has none: the engine simply sees no flagged players."""
    cur.execute("SELECT to_regclass('player_negotiations') IS NOT NULL")
    row = cur.fetchone()
    if not row or not row[0]:
        return {}
    cur.execute("""SELECT pn.player_id, pn.team_index, t.abbreviation
                   FROM player_negotiations pn LEFT JOIN teams t ON t.id = pn.team_id
                   WHERE pn.season = %s""", (season,))
    return {r[0]: {"team_index": r[1], "team": r[2]} for r in cur.fetchall()}


def read_books(cur, season, week, window="IN_SEASON", stage=None):
    """Everything the engine needs, read-only."""
    from engines.gm_direction import read_injuries
    b = {"season": season, "week": week, "window": window, "stage": stage,
         "value_season": value_season(season, window),
         "tuning": is_tuning_cur(cur)}       # the construction dispatch's gate (M-4666 Q1); fails closed live
    # Identity order, not value order, is the contract: the search walks these dicts in insertion order
    # (`initiator_order`, the `for buyer in b["teams"]` loops, and the proj_wins sort that breaks ties by input
    # order), so the dealer a given seed picks must not depend on where the heap happens to keep a row. Ordering by
    # the primary key gives every clone of the same content one list (M-0962 F1).
    cur.execute("SELECT id, abbreviation, city, name, conference, division FROM teams "
                "WHERE abbreviation IS NOT NULL ORDER BY id")
    b["teams"] = {r[0]: {"abbr": r[1], "city": r[2], "name": r[3], "conference": r[4], "division": r[5]}
                  for r in cur.fetchall()}
    cur.execute("""SELECT g.team_id, g.id, g.gm_name, g.aggressiveness, g.risk_appetite, g.pick_affinity, g.youth_bias,
                          g.position_bias, g.voice, COALESCE(st.user_controlled, false), COALESCE(st.suggestions_on, true)
                   FROM gm_profiles g LEFT JOIN gm_team_settings st ON st.team_id = g.team_id
                   WHERE g.end_season IS NULL ORDER BY g.team_id""")
    gm_rows = cur.fetchall()
    from newsroom.personas import persona_tables_exist, seed_sliders, seed_traits
    sl_map, tr_map = {}, {}
    if persona_tables_exist(cur):
        try:
            with cur.connection.transaction():
                cur.execute("""
                    SELECT persona_id, temperament, sociability, confidence, openness, warmth, drive
                    FROM persona_sliders WHERE persona_type = 'gm'
                """)
                sl_map = {r[0]: {"temperament": r[1], "sociability": r[2], "confidence": r[3],
                                 "openness": r[4], "warmth": r[5], "drive": r[6]} for r in cur.fetchall()}
                cur.execute("""
                    SELECT persona_id, trait_id FROM persona_traits
                    WHERE persona_type = 'gm' AND active = TRUE ORDER BY id
                """)
                for pid, tid in cur.fetchall():
                    tr_map.setdefault(pid, []).append(tid)
        except Exception:
            sl_map, tr_map = {}, {}
    b["gm"] = {}
    for r in gm_rows:
        gid = str(r[1])
        sliders = sl_map.get(gid) or seed_sliders("gm", gid)
        traits = tr_map.get(gid) or seed_traits("gm", gid)
        b["gm"][r[0]] = {
            "gm_id": r[1], "gm_name": r[2], "aggressiveness": float(r[3]), "risk_appetite": float(r[4]),
            "pick_affinity": float(r[5]), "youth_bias": float(r[6]), "position_bias": r[7] or {},
            "voice": r[8], "user_controlled": r[9], "suggestions_on": r[10],
            "sliders": sliders, "traits": traits
        }
    # The GM speech card (§2.3; the columns are U1's 2027_02_13 migration). A separate read so the existing
    # gm_profiles row shape stays as callers (and tests with scripted cursors) expect it.
    cur.execute("SELECT team_id, voice_card, voice_card_source FROM gm_profiles WHERE end_season IS NULL")
    cards = {r[0]: {"voice_card": r[1], "voice_card_source": r[2]} for r in cur.fetchall()}
    for tid, gm in b["gm"].items():
        card = cards.get(tid) or {}
        gm["voice_card"] = card.get("voice_card")
        gm["voice_card_source"] = card.get("voice_card_source")
    apply_team_control(cur, b)                       # D8: the registry wins over gm_team_settings when it has one
    cur.execute("""SELECT team_id, direction, needs, surplus, urgent_need, direction_inputs, direction_score
                   FROM gm_team_seasons WHERE season = %s""", (season,))
    b["ts"] = {r[0]: {"direction": r[1], "needs": r[2] or [], "surplus": r[3] or [], "urgent_need": r[4],
                      "proj_wins": (r[5] or {}).get("proj_wins"),
                      "direction_score": float(r[6]) if r[6] is not None else None} for r in cur.fetchall()}
    b["cap"] = read_cap(cur, season, b["value_season"])
    # practice-squad players can't be traded and don't count toward the 53 (NFL rule): they stay out of the books
    b["players"] = {pid: p for pid, p in tv.read_players(cur, season).items() if not p.get("practice_squad")}
    for pid, talk in read_open_negotiations(cur, season).items():
        if pid in b["players"]:
            b["players"][pid]["open_negotiation"] = talk
    cur.execute("SELECT player_id, role FROM player_seasons WHERE season = %s AND released_week IS NULL", (season,))
    for pid, role in cur.fetchall():
        p = b["players"].get(pid)
        if p is not None:
            p["role"] = role
    # Madden heals the season's injuries over the offseason: the injury report only blocks in-season trades
    b["injuries"] = read_injuries(cur, season, week) if window == "IN_SEASON" else {}
    cur.execute("""SELECT a.player_id FROM gm_trade_assets a JOIN gm_trade_proposals p ON p.id = a.proposal_id
                   WHERE p.season = %s AND p.status = 'EXECUTED' AND a.asset_type = 'PLAYER'
                   UNION SELECT player_id FROM transactions WHERE season = %s AND type = 'TRADED'
                     AND player_id IS NOT NULL""", (season, season))
    b["acquired"] = {r[0] for r in cur.fetchall()}
    # Standard picks only: a 3-tuple key would let a comp pick in the same round stand in for the team's own.
    cur.execute("""SELECT draft_season, round, original_team_id, owner_team_id FROM draft_picks
                   WHERE NOT used AND draft_season > %s AND COALESCE(pick_suffix, '') = ''""", (season,))
    b["picks"] = {(r[0], r[1], r[2]): r[3] for r in cur.fetchall()}
    cur.execute("""SELECT a.from_team_id, a.pick_draft_season, a.pick_round, a.pick_original_team_id
                   FROM gm_trade_assets a JOIN gm_trade_proposals p ON p.id = a.proposal_id
                   WHERE p.season = %s AND p.status = 'EXECUTED' AND a.asset_type = 'PICK'
                     AND a.from_team_id = a.pick_original_team_id""", (season,))
    b["picks_sent"] = {}
    for tid, ds, rd, orig in cur.fetchall():
        b["picks_sent"].setdefault(tid, set()).add((ds, rd, orig))
    b["open"] = read_proposals(cur, season, ("PROPOSED", "APPROVED"))
    cur.execute("""SELECT count(*) FILTER (WHERE status = 'EXECUTED' AND counts_for_pacing),
                          count(*) FILTER (WHERE status IN ('EXECUTED', 'REJECTED', 'STALLED') AND counts_for_pacing),
                          min(week) FILTER (WHERE origin = 'ENGINE')
                   FROM gm_trade_proposals WHERE season = %s AND trade_window = ANY(%s)""",
                (season, ["IN_SEASON"] if window == "IN_SEASON" else ["OFFSEASON", "DRAFT_DAY"]))
    ex, dec, first = cur.fetchone()
    b["executed"], b["decided"], b["first_week"] = ex or 0, dec or 0, min(first or week, week)
    # this week's proposals already made (a re-run doesn't add more); one the re-check found illegal doesn't count
    cur.execute("""SELECT count(*) FROM gm_trade_proposals WHERE season = %s AND week = %s AND origin = 'ENGINE'
                   AND trade_window = %s AND (%s::text IS NULL OR %s = ANY(flags)) AND counts_for_pacing
                   AND NOT (status = 'EXPIRED' AND (COALESCE(status_reason, '') LIKE 'no longer legal%%'
                                                    OR COALESCE(status_reason, '') LIKE 'no longer accepted%%'
                                                    OR COALESCE(status_reason, '') LIKE 'rejected this week%%'))""",
                (season, week, window, None if stage is None else f"stage:{stage}",
                 None if stage is None else f"stage:{stage}"))
    b["made_this_week"] = cur.fetchone()[0]
    # JR, 2026-10-22 (#21 then #24, Otis Jones): a player in a proposal JR rejected this week (offseason: this
    # stage) isn't offered again until the week moves
    cur.execute("""SELECT DISTINCT a.player_id FROM gm_trade_assets a JOIN gm_trade_proposals p ON p.id = a.proposal_id
                   WHERE p.season = %s AND p.week = %s AND p.trade_window = %s AND p.status = 'REJECTED'
                   AND a.asset_type = 'PLAYER' AND (%s::text IS NULL OR %s = ANY(p.flags))""",
                (season, week, window, None if stage is None else f"stage:{stage}",
                 None if stage is None else f"stage:{stage}"))
    b["rejected_players"] = {r[0] for r in cur.fetchall()}
    cur.execute("SELECT deal_hash FROM gm_trade_proposals WHERE season = %s", (season,))
    b["hashes"] = {r[0] for r in cur.fetchall()}
    cur.execute("SELECT team_id, wins, losses FROM team_seasons WHERE season = %s", (season,))
    rows = cur.fetchall()
    b["records"] = {r[0]: f"{r[1] or 0}-{r[2] or 0}" for r in rows}
    b["wl"] = {r[0]: (r[1] or 0, r[2] or 0) for r in rows}
    cur.execute("""SELECT count(*) FROM gm_trade_proposals WHERE season = %s AND 'shape:BLOCKBUSTER' = ANY(flags)
                   AND (status IN ('PROPOSED', 'APPROVED', 'EXECUTED'))""", (season,))
    b["blockbusters"] = cur.fetchone()[0]
    cur.execute("""SELECT ct.team_id, c.coach_name FROM coach_tenures ct JOIN coaches c ON c.id = ct.coach_id
                   WHERE ct.start_season <= %s AND (ct.end_season IS NULL OR ct.end_season >= %s)
                   ORDER BY ct.start_season""", (season, season))
    b["coaches"] = {r[0]: r[1] for r in cur.fetchall()}
    b["season_stats"] = load_season_stats(cur, season)
    b["form"] = load_team_form(cur, season, week)
    return finish_books(b)


def read_cap(cur, season, cap_season):
    """{team_id: {cap_space, derived, projected}} for the season a trade changes. In the offseason the new year's
    row doesn't exist until the Season scan, so it is projected: this season's adjusted cap - the new year's
    ACTIVE cap hits (projected re-signing years included) - next season's rookie reserve; counted as derived."""
    cur.execute("""SELECT team_id, cap_space, (derived_at IS NOT NULL AND derived_at > scanned_at)
                   FROM team_cap_seasons WHERE season = %s""", (cap_season,))
    out = {r[0]: {"cap_space": r[1], "derived": bool(r[2]), "projected": False} for r in cur.fetchall()}
    if cap_season == season or out:
        return out
    cur.execute("""SELECT tc.team_id, COALESCE(tc.adjusted_cap, tc.cap) - COALESCE(h.hits, 0)
                          - COALESCE(tc.next_rookie_reserve, 0)
                   FROM team_cap_seasons tc
                   LEFT JOIN (SELECT c.team_id, sum(y.cap_hit) AS hits FROM player_contracts c
                              JOIN player_contract_years y ON y.contract_id = c.id AND y.year = %s
                              WHERE c.season = %s AND c.status = 'ACTIVE' GROUP BY c.team_id) h ON h.team_id = tc.team_id
                   WHERE tc.season = %s""", (cap_season, season, season))
    return {r[0]: {"cap_space": int(r[1]) if r[1] is not None else None, "derived": True, "projected": True}
            for r in cur.fetchall()}


def finish_books(b):
    """Derived parts of the books: rosters, injured sets, booked assets, team contexts."""
    b["roster"] = {}
    for p in b["players"].values():
        b["roster"].setdefault(p["team_id"], []).append(p["id"])
    inj = b.get("injuries") or {}
    b["injured"] = {pid for pid, i in inj.items() if i["is_ir"] or (i["weeks_remaining"] or 0) > 0}
    b["out"] = {pid for pid, i in inj.items() if i["is_ir"] or (i["weeks_remaining"] or 0) >= 3}
    b["ir"] = {pid for pid, i in inj.items() if i["is_ir"]}
    b.setdefault("acquired", set())
    b.setdefault("value_season", b["season"])
    b["booked_players"], b["booked_picks"] = set(), set()
    for p in b.get("open", []):
        for a in p["assets"]:
            if a["type"] == "PLAYER":
                b["booked_players"].add(a["player_id"])
            else:
                b["booked_picks"].add(tuple(a["pick"]))
    ranks = sorted(b["teams"], key=lambda t: (b.get("ts", {}).get(t, {}).get("proj_wins") or 8.5))
    b["slots"] = {t: i + 1 for i, t in enumerate(ranks)}
    b["ctx"] = {t: team_ctx(b, t) for t in b["teams"]}
    refresh_reservations(b)
    return b


def team_ctx(b, tid):
    players = [b["players"][p] for p in b["roster"].get(tid, [])]
    slots = starter_slots(players, b["out"])
    lines, rotation_lines, rotation_ids = {}, {}, set()
    for g, n in SLOTS.items():
        lines[g] = min((p["ovr"] or 0) for p in slots[g]) if len(slots[g]) == n else None
        depth = slots["_depth"][g]
        rotation_lines[g] = (depth[0]["ovr"] or 0) if depth else None
        rotation_ids |= {depth[0]["id"]} if depth else set()
    gm = b["gm"].get(tid, {})
    ts = b.get("ts", {}).get(tid, {})
    return {"team_id": tid, "direction": ts.get("direction") or "RETOOL", "needs": ts.get("needs") or [],
            "surplus": ts.get("surplus") or [], "urgent_need": ts.get("urgent_need"),
            "starter_ids": {p["id"] for g in SLOTS for p in slots[g]}, "lines": lines,
            "rotation_ids": rotation_ids, "rotation_lines": rotation_lines,
            "position_bias": gm.get("position_bias") or {}, "youth_bias": gm.get("youth_bias", 0.0),
            "pick_affinity": gm.get("pick_affinity", 1.0), "slots": b["slots"],
            "aggressiveness": gm.get("aggressiveness", 0.5), "risk_appetite": gm.get("risk_appetite", 0.5),
            "selling": b.get("window") == "IN_SEASON" and is_seller(b, tid)}


def losing(b, tid):
    w, l = (b.get("wl") or {}).get(tid, (0, 0))
    return l > w


def is_seller(b, tid):
    """In season a team sells when it has a losing record or is REBUILD (2025: sellers are losing teams)."""
    return losing(b, tid) or (b.get("ts", {}).get(tid, {}).get("direction") == "REBUILD")


def read_proposals(cur, season, statuses=None, ids=None):
    """Proposals with their assets: [{id, status, week, expires_week, trade_window, team_a_id, team_b_id, ...,
    assets: [{type, player_id | pick, from, to, contract_id, cap_hit_now}]}]."""
    where, args = ["p.season = %s"], [season]
    if statuses:
        where.append("p.status = ANY(%s)")
        args.append(list(statuses))
    if ids:
        where.append("p.id = ANY(%s)")
        args.append(list(ids))
    cur.execute(f"""SELECT p.id, p.status, p.week, p.expires_week, p.trade_window, p.team_a_id, p.team_b_id,
                           p.origin, p.trigger_kind, p.deal_hash, p.rumor_ok, p.flags, p.headline, p.rationale_a,
                           p.rationale_b, p.rationale_source, p.legality, p.value_a, p.value_b, p.league_value_a,
                           p.league_value_b, p.cap_space_before_a, p.cap_space_before_b, p.cap_space_after_a,
                           p.cap_space_after_b, p.dead_money_a, p.dead_money_b, p.roster_after_a, p.roster_after_b,
                           p.cap_derived_a, p.cap_derived_b, p.status_reason, p.executed_as, p.created_at,
                           p.approved_at, p.executed_at, p.season
                    FROM gm_trade_proposals p WHERE {' AND '.join(where)} ORDER BY p.id""", args)
    cols = ("id", "status", "week", "expires_week", "trade_window", "team_a_id", "team_b_id", "origin",
            "trigger_kind", "deal_hash", "rumor_ok", "flags", "headline", "rationale_a", "rationale_b",
            "rationale_source", "legality", "value_a", "value_b", "league_value_a", "league_value_b",
            "cap_space_before_a", "cap_space_before_b", "cap_space_after_a", "cap_space_after_b", "dead_money_a",
            "dead_money_b", "roster_after_a", "roster_after_b", "cap_derived_a", "cap_derived_b", "status_reason",
            "executed_as", "created_at", "approved_at", "executed_at", "season")
    props = [dict(zip(cols, r), assets=[]) for r in cur.fetchall()]
    by = {p["id"]: p for p in props}
    if by:
        cur.execute("""SELECT proposal_id, asset_type, player_id, contract_id, pick_draft_season, pick_round,
                              pick_original_team_id, from_team_id, to_team_id, cap_hit_now, value_from, value_to,
                              value_league
                       FROM gm_trade_assets WHERE proposal_id = ANY(%s) ORDER BY id""", (list(by),))
        for r in cur.fetchall():
            a = {"type": r[1], "from": r[7], "to": r[8], "cap_hit_now": r[9], "value_from": r[10], "value_to": r[11],
                 "value_league": r[12]}
            if r[1] == "PLAYER":
                a.update(player_id=r[2], contract_id=r[3])
            else:
                a["pick"] = (r[4], r[5], r[6])
            by[r[0]]["assets"].append(a)
    return props


# ------------------------------------------------------------------ values ----
class Valuer:
    """Cached asset values: value(asset, team) and league(asset)."""

    def __init__(self, books, fits):
        self.b, self.fits, self.cache = books, fits, {}

    def value(self, asset, tid):
        key = (asset_key(asset), tid)
        if key not in self.cache:
            season = self.b["season"]
            ctx = self.b["ctx"][tid]
            if asset["type"] == "PLAYER":
                p = dict(self.b["players"][asset["player_id"]])
                self.cache[key] = tv.player_value(p, ctx, self.fits, self.b["value_season"])["value"]
            else:
                ds, rd, orig = asset["pick"]
                v = tv.pick_value({"draft_season": ds, "round": rd, "original_team_id": orig}, ctx, self.fits, season)
                clock = self.b.get("on_clock")
                if clock and tuple(asset["pick"]) == clock[0] and tid != clock[1]:
                    v = round(v * (self.b.get("draft_premiums") or {}).get(tid, DRAFT_DAY_PREMIUM))
                if self.b["picks"].get(tuple(asset["pick"])) == tid:       # his own draft class is thinning
                    v = round(v * (1 + PICK_SCARCITY * len(own_picks_gone(self.b, tid, ds, booked=False))))
                self.cache[key] = v
        return self.cache[key]

    def dead(self, asset, tid):
        """The sender's dead money for a player, x its this-season discount."""
        if asset["type"] != "PLAYER":
            return 0
        d0 = tv.DISCOUNTS[self.b["ctx"][tid]["direction"]][0]
        return round(dead_money(self.b["players"][asset["player_id"]]) * d0)

    def rival(self, asset, sender, receiver):
        """What strengthening a rival costs the sender: DIVISION_TAX (or CONFERENCE_TAX) x the asset's league
        value (a negative-value contract dumped on a rival costs nothing extra)."""
        tax = rival_tax(self.b, sender, receiver)
        return round(tax * max(0, self.league(asset))) if tax else 0

    def league(self, asset):
        key = (asset_key(asset), None)
        if key not in self.cache:
            season = self.b["season"]
            if asset["type"] == "PLAYER":
                self.cache[key] = tv.league_value(self.b["players"][asset["player_id"]], self.fits,
                                                  self.b["value_season"])
            else:
                ds, rd, orig = asset["pick"]
                self.cache[key] = tv.pick_value({"draft_season": ds, "round": rd, "original_team_id": orig}, None,
                                                self.fits, season)
        return self.cache[key]


def asset_key(a):
    return ("P", a["player_id"]) if a["type"] == "PLAYER" else ("K",) + tuple(a["pick"])


def deal_hash(team_a, team_b, assets):
    parts = sorted(f"{asset_key(a)}:{a['from']}>{a['to']}" for a in assets)
    return hashlib.sha1(f"{min(team_a, team_b)}|{max(team_a, team_b)}|{'|'.join(parts)}".encode()).hexdigest()[:16]


def rivalry(b, t1, t2):
    """'division' | 'conference' | None for two teams (None when the teams table has no division data)."""
    a, c = b["teams"].get(t1, {}), b["teams"].get(t2, {})
    if a.get("division") and a.get("division") == c.get("division"):
        return "division"
    if a.get("conference") and a.get("conference") == c.get("conference"):
        return "conference"
    return None


def contender_status(b, tid):
    """'CONTEND' | 'HUNT' | 'OUT' for a team's competitive standing (UNILATERAL_TRADE_ENGINE_PLAN §2.1): CONTEND
    is the GM direction; HUNT is a RETOOL team still in the race (in season wins >= losses, in the offseason
    projected wins >= 8.5); OUT is REBUILD, or a RETOOL team that is losing."""
    ctx = (b.get("ctx") or {}).get(tid) or {}
    ts = (b.get("ts") or {}).get(tid) or {}
    direction = ctx.get("direction") or ts.get("direction") or "RETOOL"
    if direction == "CONTEND":
        return "CONTEND"
    if direction == "REBUILD":
        return "OUT"
    if b.get("window", "IN_SEASON") == "IN_SEASON":
        in_race = not losing(b, tid)
    else:
        in_race = (ts.get("proj_wins") or 8.5) >= 8.5
    return "HUNT" if in_race else "OUT"


def rival_tax(b, sender, receiver):
    """The share of the sent asset's league value a GM pays on top of what he gives up (UNILATERAL_TRADE_ENGINE_PLAN
    §2.1): 0% across conferences unless both are CONTEND (5%), 5% same conference to an OUT team, 10% from an OUT
    seller to a contender, 25% same conference with both in the race, 40% both CONTEND; division: 50% with an OUT
    team, 65% both in the race, 75% both CONTEND."""
    rel = rivalry(b, sender, receiver)
    s_stat = contender_status(b, sender)
    r_stat = contender_status(b, receiver)
    if rel == "division":
        if s_stat == "CONTEND" and r_stat == "CONTEND":
            return DIV_CONTEND_TAX
        if s_stat != "OUT" and r_stat != "OUT":
            return DIV_HUNT_TAX
        return DIVISION_TAX
    if rel == "conference":
        if r_stat == "OUT":
            return CONF_OUT_TAX
        if s_stat == "CONTEND" and r_stat == "CONTEND":
            return CONF_CONTEND_TAX
        if s_stat != "OUT" and r_stat != "OUT":
            return CONF_HUNT_TAX
        return CONFERENCE_TAX
    if s_stat == "CONTEND" and r_stat == "CONTEND":
        return INTERCONF_CONTEND_TAX
    return 0.0


def deltas(deal, valuer):
    """(Δ_A, Δ_B, league value A receives, league value B receives). The sender of a player also pays his dead
    money this season (C4), discounted like any this-season dollar for its direction."""
    a, b = deal["a"], deal["b"]
    da = db = la = lb = 0
    for x in deal["assets"]:
        if x["to"] == a:
            da += valuer.value(x, a)
            db -= valuer.value(x, b) + valuer.dead(x, b) + valuer.rival(x, b, a)
            la += valuer.league(x)
        else:
            db += valuer.value(x, b)
            da -= valuer.value(x, a) + valuer.dead(x, a) + valuer.rival(x, a, b)
            lb += valuer.league(x)
    return da, db, la, lb


# --------------------------------------------------------------- legality ----
def cap_hit_now(p, season):
    c = p.get("contract") or {}
    return ((c.get("years") or {}).get(season, (0, False))[0]) or 0


def dead_money(p):
    if TRADE_DEAD_MONEY != "cut_penalty":
        return 0
    return (p.get("contract") or {}).get("cut_penalty") or 0


def cap_effects(deal, b):
    """{team_id: {before, after, dead, derived, incoming, outgoing}} for this season."""
    out = {}
    season = b["value_season"]
    for t in (deal["a"], deal["b"]):
        cap = b["cap"].get(t) or {}
        before = cap.get("cap_space")
        inc = sum(cap_hit_now(b["players"][x["player_id"]], season) for x in deal["assets"]
                  if x["type"] == "PLAYER" and x["to"] == t)
        outg = sum(cap_hit_now(b["players"][x["player_id"]], season) for x in deal["assets"]
                   if x["type"] == "PLAYER" and x["from"] == t)
        dead = sum(dead_money(b["players"][x["player_id"]]) for x in deal["assets"]
                   if x["type"] == "PLAYER" and x["from"] == t)
        after = None if before is None else before - inc + outg - dead
        out[t] = {"before": before, "after": after, "dead": dead, "derived": bool(cap.get("derived")),
                  "projected": bool(cap.get("projected")),
                  "incoming": inc, "outgoing": outg}
    return out


def refresh_reservations(b):
    """Stage-scoped cap reservation (M-4705 F4): the net cap room every APPROVED-but-unwritten deal of the stage
    has already committed, per team. A deal approved earlier in the same stage fits on paper against the written
    books, but the books are not re-read until the stop writes the batch, so without this map four stage-1 deals
    each fit while together they take IND from $38.5M to -$39.8M (base 2029, seed g). Only a decrease reserves;
    room a pending deal would free is NOT spendable before the write (it can still expire), audit-cp M-4725.
    Tuning databases only — the same `is_tuning_cur` gate the pacing and construction use — and only in the
    offseason and draft-day windows, so the live path, the in-season digests and every parent run are unchanged.
    Recomputed by `finish_books` and after any approval or expiry, so it resets naturally at the next stage when
    the books are re-read from the written cap rows."""
    b["_reserved_by_pid"] = {}
    b["reserved_cap"] = {}
    if not b.get("tuning") or b.get("window") not in ("OFFSEASON", "DRAFT_DAY"):
        return b["reserved_cap"]
    tot = {}
    for p in b.get("open") or ():
        if p.get("status") != "APPROVED":
            continue
        ce = cap_effects({"a": p["team_a_id"], "b": p["team_b_id"], "assets": p["assets"]}, b)
        per = {}
        for t, e in ce.items():
            if e["before"] is not None and e["after"] is not None and e["after"] < e["before"]:
                per[t] = e["before"] - e["after"]
                tot[t] = tot.get(t, 0) + per[t]
        b["_reserved_by_pid"][p["id"]] = per
    b["reserved_cap"] = tot
    return tot


def reserved_for(b, tid, ignore=()):
    """The cap room this team has already committed to other approved, unwritten deals: `ignore` names the
    proposal being re-checked, whose own reservation must not count against it (audit-cp M-4725 case 3)."""
    r = (b.get("reserved_cap") or {}).get(tid, 0)
    for pid in ignore:
        r -= ((b.get("_reserved_by_pid") or {}).get(pid) or {}).get(tid, 0)
    return r


def release_reservation(b, pid):
    """Give one expired deal's reservation back at once (M-4735 T2). `recheck_open` tests the open deals in turn,
    so a deal that expires earlier in the same pass must stop counting against the next one: with $10M of room
    and two approved $6M deals, each alone excludes only its own reservation and both look illegal, when dropping
    one is enough. Same gate as `refresh_reservations` (tuning, offseason/draft day); a live or in-season re-check
    keeps the parent's bookkeeping exactly. A dry run releases in memory too, so its report matches a write."""
    if not b.get("tuning") or b.get("window") not in ("OFFSEASON", "DRAFT_DAY"):
        return
    per = b.setdefault("_reserved_by_pid", {}).pop(pid, None) or {}
    cap = b.setdefault("reserved_cap", {})
    for t, amt in per.items():
        cap[t] = cap.get(t, 0) - amt
        if cap[t] <= 0:
            cap.pop(t, None)


def roster_count(b, tid):
    """Players counting toward the roster limit: the team's players not on injured reserve (NFL rule; practice-squad
    players aren't in the books)."""
    ir = b.get("ir") or set()
    return sum(1 for pid in b["roster"].get(tid, []) if pid not in ir)


def roster_after(deal, b):
    """{team_id: roster count once the deal is done}; a player on injured reserve moves without counting."""
    ir = b.get("ir") or set()
    out = {}
    for t in (deal["a"], deal["b"]):
        n = roster_count(b, t)
        n += sum(1 for x in deal["assets"] if x["type"] == "PLAYER" and x["to"] == t and x["player_id"] not in ir)
        n -= sum(1 for x in deal["assets"] if x["type"] == "PLAYER" and x["from"] == t and x["player_id"] not in ir)
        out[t] = n
    return out


def check_legality(deal, b, valuer=None, ignore_booking=(), ignore_proposals=()):
    """{check: {ok, detail}} for cap, ntc, roster, slots, deadline, picks, booking, tradeable and fairness (fairness
    only with a valuer). ignore_booking: asset keys booked by this very proposal (a re-check). ignore_proposals:
    proposals whose own cap reservation must not count against this deal (a re-check of an approved deal)."""
    season, window = b["season"], b["window"]
    res = {}
    caps = cap_effects(deal, b)
    bad = []
    for t, c in caps.items():
        margin = CAP_MARGIN_DERIVED if c["derived"] else CAP_MARGIN
        if c["after"] is None:
            bad.append(f"{abbr(b, t)}: no cap row")
        else:
            avail = c["after"] - reserved_for(b, t, ignore_proposals)
            if avail < margin and c["after"] < (c["before"] or 0):
                bad.append(f"{abbr(b, t)}: ${avail / 1e6:.2f}M after (margin ${margin / 1e6:.0f}M)")
    res["cap"] = {"ok": not bad, "detail": "; ".join(bad) or "fits"}
    ntc = [b["players"][x["player_id"]]["name"] for x in deal["assets"] if x["type"] == "PLAYER"
           and (b["players"][x["player_id"]].get("contract") or {}).get("no_trade_clause")]
    res["ntc"] = {"ok": not ntc, "detail": ", ".join(ntc) or "none"}
    rost = roster_after(deal, b)
    bad, release = [], {}
    mx = roster_max(window, b.get("stage"))
    for t, n in rost.items():
        before = roster_count(b, t)
        if n > mx and n > before:
            if n == before + 1 and before <= mx:             # one over: he releases a depth player first (2025)
                cand = release_candidate(b, t, deal)
                release[t] = cand["name"] if cand else "a depth player"
            else:
                bad.append(f"{abbr(b, t)} {n} > {mx}")
        if n < ROSTER_MIN and n < before:
            bad.append(f"{abbr(b, t)} {n} < {ROSTER_MIN}")
    detail = "; ".join(bad) or ", ".join(f"{abbr(b, t)} {n}" for t, n in rost.items())
    if release and not bad:
        detail += "; " + "; ".join(f"{abbr(b, t)} releases {nm} first (roster at {mx})" for t, nm in release.items())
    res["roster"] = {"ok": not bad, "detail": detail, "release": {abbr(b, t): nm for t, nm in release.items()}}
    if any(x["type"] == "PLAYER" for x in deal["assets"]):
        bad = []
        for t in (deal["a"], deal["b"]):
            for g, need in MIN_SLOT_GROUPS.items():
                have = sum(1 for pid in b["roster"].get(t, []) if b["players"][pid]["group"] == g)
                have += sum(1 for x in deal["assets"] if x["type"] == "PLAYER" and x["to"] == t
                            and b["players"][x["player_id"]]["group"] == g)
                have -= sum(1 for x in deal["assets"] if x["type"] == "PLAYER" and x["from"] == t
                            and b["players"][x["player_id"]]["group"] == g)
                if have < need:
                    bad.append(f"{abbr(b, t)} no {g}")
        res["slots"] = {"ok": not bad, "detail": "; ".join(bad) or "ok"}
    else:
        # A deal that moves no players cannot open a hole at QB/K/P: the count is the team's existing
        # book, unchanged by the deal, and the rule would refuse a pick-only package over a hole it
        # did not make (audit-cp M-4514 F2: every pick-only draft-day package failed this, so the
        # tuning DRAFT_DAY channel stored 0 rows). The roster check's own `n < before` guard is the
        # same principle.
        res["slots"] = {"ok": True, "detail": "no players move"}
    if window == "IN_SEASON":
        res["depth"] = depth_check(deal, b)
    if window != "DRAFT_DAY":
        res["pick_depth"] = pick_depth_check(deal, b, ignore_booking)
    res["deadline"] = {"ok": trades_open(b["week"], window), "detail": f"week {b['week']} ({window})"}
    res["division"] = division_check(deal, b)
    if window == "IN_SEASON":
        sc = shape_check(deal, b)
        res["shape"] = {"ok": sc["ok"], "detail": sc["detail"]}
    bad = []
    for x in deal["assets"]:
        if x["type"] == "PICK":
            owner = b["picks"].get(tuple(x["pick"]))
            if owner != x["from"]:
                bad.append(f"{pick_label(b, x['pick'])} not owned by {abbr(b, x['from'])}")
    res["picks"] = {"ok": not bad, "detail": "; ".join(bad) or "owned"}
    booked = [asset_label(b, x) for x in deal["assets"] if asset_key(x) not in ignore_booking and (
        (x["type"] == "PLAYER" and x["player_id"] in b["booked_players"]) or
        (x["type"] == "PICK" and tuple(x["pick"]) in b["booked_picks"]))]
    res["booking"] = {"ok": not booked, "detail": ", ".join(booked) or "free"}
    bad = []
    for x in deal["assets"]:
        if x["type"] == "PLAYER":
            p = b["players"].get(x["player_id"])
            if p is None or p["team_id"] != x["from"]:
                bad.append(f"player {x['player_id']} not on {abbr(b, x['from'])}")
                continue
            ok, why = tv.tradeable(p, b["injured"], b["acquired"], b["value_season"],
                                 b["window"] == "IN_SEASON")
            if not ok and why != "no-trade clause":
                bad.append(f"{p['name']}: {why}")
    res["tradeable"] = {"ok": not bad, "detail": "; ".join(bad) or "ok"}
    if valuer is not None and window == "IN_SEASON" and res["shape"]["ok"] and classify_shape(deal, b)[0] != "SWAP":
        res["fairness"] = {"ok": True, "detail": "the price ladder sets the price"}
    elif valuer is not None:
        _, _, la, lb = deltas(deal, valuer)
        gap, limit = abs(la - lb), max(FAIRNESS_SHARE * max(abs(la), abs(lb)), FAIRNESS_FLOOR)
        res["fairness"] = {"ok": gap <= limit,
                           "detail": f"league value ${la / 1e6:.1f}M vs ${lb / 1e6:.1f}M (gap ${gap / 1e6:.1f}M, "
                                     f"limit ${limit / 1e6:.1f}M)"}
    return res


def healthy_after(deal, b, tid):
    """The team's healthy players (not out: IR or 3+ weeks) once the deal is done."""
    moving = {x["player_id"]: x for x in deal["assets"] if x["type"] == "PLAYER"}
    ids = [pid for pid in b["roster"].get(tid, []) if pid not in moving or moving[pid]["to"] == tid]
    ids += [pid for pid, x in moving.items() if x["to"] == tid and pid not in ids]
    return [b["players"][pid] for pid in ids if pid not in b["out"]]


def depth_check(deal, b):
    """{ok, detail}: each team keeps a healthy player for every starter slot it fills now (sending a starter needs
    a backup or a player back in his group), and a healthy player at each MIN_HEALTHY_POS position it has now."""
    bad = []
    for t in (deal["a"], deal["b"]):
        if not any(x["type"] == "PLAYER" and x["from"] == t for x in deal["assets"]):
            continue
        before = [b["players"][pid] for pid in b["roster"].get(t, []) if pid not in b["out"]]
        after = healthy_after(deal, b, t)
        for g, n in SLOTS.items():
            had = min(n, sum(1 for p in before if p["group"] == g))
            have = sum(1 for p in after if p["group"] == g)
            if have < had:
                bad.append(f"{abbr(b, t)} {have} healthy {g} for {had} starter slots")
        for pos, n in MIN_HEALTHY_POS.items():
            had = min(n, sum(1 for p in before if p.get("pos") == pos))
            if sum(1 for p in after if p.get("pos") == pos) < had:
                bad.append(f"{abbr(b, t)} no healthy {pos} left")
    return {"ok": not bad, "detail": "; ".join(bad) or "every starter slot covered"}


def strong_contender(b, tid):
    ts = b.get("ts", {}).get(tid, {})
    return ts.get("direction") == "CONTEND" and (ts.get("direction_score") or 0) >= STRONG_CONTEND_D


def own_picks_gone(b, tid, draft, exclude=(), booked=True):
    """The team's own picks in a draft it no longer owns, plus (booked) those in open proposals, not `exclude`."""
    gone = {k for k, o in b["picks"].items() if k[0] == draft and k[2] == tid and o != tid}
    if not booked:
        return gone
    gone |= {k for k in b["booked_picks"] if k[0] == draft and k[2] == tid and b["picks"].get(k) == tid
             and k not in exclude}
    return gone


def pick_depth_check(deal, b, ignore_booking=()):
    """{ok, detail}: a team that isn't a strong contender never ends with more than MAX_PICKS_OUT of its own picks
    in one draft traded away, nor sends more than MAX_PICKS_OUT_SEASON of its own picks in one season's trades
    (executed and open, every draft together)."""
    bad = []
    keys = {tuple(x["pick"]) for x in deal["assets"] if x["type"] == "PICK"}
    mine = {k[1:] for k in ignore_booking if k[0] == "K"}
    for t in (deal["a"], deal["b"]):
        sent = {tuple(x["pick"]) for x in deal["assets"] if x["type"] == "PICK" and x["from"] == t
                and x["pick"][2] == t}
        if not sent or strong_contender(b, t):
            continue
        for draft in sorted({k[0] for k in sent}):
            out = own_picks_gone(b, t, draft, keys | mine) | \
                {k for k in sent if k[0] == draft}
            if len(out) > MAX_PICKS_OUT:
                rounds = ", ".join(f"R{k[1]}" for k in sorted(out, key=lambda k: k[1]))
                bad.append(f"{abbr(b, t)} would have {len(out)} of its {draft} picks traded away ({rounds}; "
                           f"max {MAX_PICKS_OUT} unless a strong contender)")
        season_out = b.get("picks_sent", {}).get(t, set()) | sent | {
            k for k in b["booked_picks"] if k[2] == t and b["picks"].get(k) == t and k not in keys | mine}
        if len(season_out) > MAX_PICKS_OUT_SEASON:
            labels = ", ".join(f"{k[0]} R{k[1]}" for k in sorted(season_out))
            bad.append(f"{abbr(b, t)} would have sent {len(season_out)} of its own picks this season ({labels}; "
                       f"max {MAX_PICKS_OUT_SEASON} unless a strong contender)")
    return {"ok": not bad, "detail": "; ".join(bad) or "ok"}


def division_check(deal, b):
    """{ok, detail}: an elite player (OVR >= ELITE_OVR) never moves to a division rival, and in season neither does
    a starter (OVR >= DIV_CONTEND_MAX_OVR) between two division teams that are both in the race (CONTEND/HUNT, D3).
    Anything else between rivals passes with the actual rivalry x contention tax noted (acceptance pays it)."""
    rel = rivalry(b, deal["a"], deal["b"])
    if rel is None:
        return {"ok": True, "detail": "different conferences"}
    div = b["teams"].get(deal["a"], {}).get(rel)
    players = [b["players"][x["player_id"]] for x in deal["assets"]
               if x["type"] == "PLAYER" and x["player_id"] in b["players"]]
    if rel == "division":
        elite = [p for p in players if (p.get("ovr") or 0) >= ELITE_OVR]
        if elite:
            names = ", ".join(f"{p['name']} ({p['ovr']} OVR)" for p in elite)
            return {"ok": False, "detail": f"same division ({div}): {names} is elite (OVR {ELITE_OVR}+), and teams "
                                           f"don't trade elite players to a division rival"}
        if b.get("window") == "IN_SEASON" and contender_status(b, deal["a"]) != "OUT" \
                and contender_status(b, deal["b"]) != "OUT":
            starters = [p for p in players if (p.get("ovr") or 0) >= DIV_CONTEND_MAX_OVR]
            if starters:
                names = ", ".join(f"{p['name']} ({p['ovr']} OVR)" for p in starters)
                return {"ok": False, "detail": f"same division ({div}): {names} is a starter (OVR "
                                               f"{DIV_CONTEND_MAX_OVR}+) and both teams are in the race"}
        taxes = [rival_tax(b, x["from"], x["to"]) for x in deal["assets"]] or \
            [rival_tax(b, deal["a"], deal["b"])]
        return {"ok": True, "detail": f"same division ({div}): allowed, the sender pays a "
                                      f"{max(taxes):.0%} rival tax"}
    taxes = [rival_tax(b, x["from"], x["to"]) for x in deal["assets"]] or [rival_tax(b, deal["a"], deal["b"])]
    return {"ok": True, "detail": f"same conference ({div}): a {max(taxes):.0%} rival tax"}


# ------------------------------------------------------------ trade shapes ----
def years_left(p, season):
    c = p.get("contract") or {}
    return (c.get("end_season", season) - season + 1) if c else 0


def ladder(p, season, rival_step=0):
    """The in-season price in pick rounds for a player: (earliest, latest) round of the buyer's main pick, or None
    (88+: blockbuster only). Under 75 R6-R7, 75-79 R5-R6, 80-84 R4-R5, 85-87 R3 (R2 if 26 or younger with 2+
    years left); then at most one step: older (30+) or expiring = one round cheaper, young (26 or under) with 2+
    years left = one round dearer (never earlier than R3, but for the 85-87 exception). `rival_step` (0 or 1) lets a
    taxed seller counter one round earlier (UNILATERAL_TRADE_ENGINE_PLAN §2.2): it lowers `lo` by the step, never
    below R2 for an 80+ player or R3 otherwise, and never moves `hi`, so standard offers stay legal too."""
    ovr, age, yl = p.get("ovr") or 0, p.get("age") or 27, years_left(p, season)
    if ovr >= BLOCKBUSTER_OVR:
        return None
    young = age <= 26 and yl >= 2
    cheap = age >= 30 or yl <= 1
    if ovr >= 85:
        lo, hi = (2, 2) if young else ((3, 4) if cheap else (3, 3))
    else:
        lo, hi = (4, 5) if ovr >= 80 else (5, 6) if ovr >= 75 else (6, 7)
        if young:
            lo = max(3, lo - 1)
        elif cheap:
            hi = min(7, hi + 1)
    if rival_step > 0:
        lo = max(2 if ovr >= 80 else 3, lo - rival_step)
    return lo, hi


def rival_ladder_step(b, seller, buyer):
    """1 when a deal from `seller` to `buyer` pays at least the same-conference in-the-race tax
    (CONF_HUNT_TAX 25%), so the seller may counter one round earlier on the ladder, else 0."""
    return 1 if rival_tax(b, seller, buyer) >= CONF_HUNT_TAX else 0


def _sides(deal):
    out = {}
    for x in deal["assets"]:
        out.setdefault(x["from"], []).append(x)
    return out


def classify_shape(deal, b):
    """(shape, ok, detail) for an in-season deal: RENTAL (one player, optionally with one later pick back, for 1-2
    picks on the price ladder), SWAP (one player each, same or adjacent group, OVR within 4, at most one late
    pick), BLOCKBUSTER (an 88+ player 28 or under from a losing REBUILD/RETOOL team to a CONTEND team in the two
    deadline weeks, at most 2 a season, for 1-2 R1/R2 picks plus at most one player 25 or under). Anything else:
    (None, False, why). No R1/R2 pick outside a blockbuster (the ladder's 85-87 R2 aside), at most 2 assets a side
    (a blockbuster buyer 3), at most 1 player a side."""
    season = b["value_season"]
    sides = _sides(deal)
    teams = [deal["a"], deal["b"]]
    players = {t: [x for x in sides.get(t, []) if x["type"] == "PLAYER"] for t in teams}
    picks = {t: [x for x in sides.get(t, []) if x["type"] == "PICK"] for t in teams}
    rnd = lambda x: x["pick"][1]
    pl = lambda x: b["players"].get(x["player_id"], {})
    if any(len(players[t]) > 1 for t in teams):
        return None, False, "more than one player a side: in-season trades move one player"
    star_side = next((t for t in teams if players[t] and (pl(players[t][0]).get("ovr") or 0) >= BLOCKBUSTER_OVR),
                     None)
    if star_side is None and all(players[t] for t in teams):                   # SWAP
        p1, p2 = pl(players[teams[0]][0]), pl(players[teams[1]][0])
        allp = picks[teams[0]] + picks[teams[1]]
        if any((q.get("ovr") or 0) >= BLOCKBUSTER_OVR for q in (p1, p2)):
            return "SWAP", False, "an 88+ player only moves in a blockbuster"
        if p1.get("group") != p2.get("group") and p2.get("group") not in ADJACENT_GROUPS.get(p1.get("group"), ()):
            return "SWAP", False, f"swap of unlike positions ({p1.get('group')} for {p2.get('group')})"
        if abs((p1.get("ovr") or 0) - (p2.get("ovr") or 0)) > SWAP_OVR_GAP:
            return "SWAP", False, f"swap of unlike players ({p1.get('ovr')} vs {p2.get('ovr')} OVR)"
        if len(allp) > 1 or any(rnd(x) not in LATE_ROUNDS for x in allp):
            return "SWAP", False, "a swap adds at most one late (R5-R7) pick"
        return "SWAP", True, f"SWAP: {p1.get('pos')} {p1.get('ovr')} for {p2.get('pos')} {p2.get('ovr')}"
    seller = star_side or next((t for t in teams if players[t]), None)
    if seller is None:
        return None, False, "a pick-for-pick trade isn't an in-season shape"
    buyer = teams[1] if seller == teams[0] else teams[0]
    star = pl(players[seller][0])
    if (star.get("ovr") or 0) >= BLOCKBUSTER_OVR:                              # BLOCKBUSTER
        why = []
        if (star.get("age") or 99) > BLOCKBUSTER_MAX_AGE:
            why.append(f"an 88+ player over {BLOCKBUSTER_MAX_AGE} isn't traded in season")
        if b["week"] not in BLOCKBUSTER_WEEKS:
            why.append(f"blockbusters only in weeks {BLOCKBUSTER_WEEKS[0]}-{BLOCKBUSTER_WEEKS[1]}")
        if b.get("blockbusters", 0) >= MAX_BLOCKBUSTERS:
            why.append(f"already {MAX_BLOCKBUSTERS} blockbusters this season")
        if not (losing(b, seller) and b["ctx"][seller]["direction"] in ("REBUILD", "RETOOL")):
            why.append("the seller must be a losing REBUILD/RETOOL team")
        if b["ctx"][buyer]["direction"] != "CONTEND":
            why.append("the buyer must be a contender")
        if picks[seller]:
            why.append("the seller sends the star alone")
        bp, bpl = picks[buyer], players[buyer]
        if not (1 <= len(bp) <= 2 and all(rnd(x) <= 2 for x in bp) and any(rnd(x) == 1 for x in bp)):
            why.append("the price is one or two R1/R2 picks, at least one a first")
        if bpl and ((pl(bpl[0]).get("age") or 99) > BLOCKBUSTER_YOUNG_AGE or
                    (pl(bpl[0]).get("ovr") or 0) >= BLOCKBUSTER_OVR):
            why.append(f"the player added must be {BLOCKBUSTER_YOUNG_AGE} or younger (and under {BLOCKBUSTER_OVR})")
        if why:
            return "BLOCKBUSTER", False, "; ".join(why)
        return "BLOCKBUSTER", True, f"BLOCKBUSTER: {star.get('pos')} {star.get('ovr')} (age {star.get('age')})"
    # RENTAL
    if players[buyer]:
        return "RENTAL", False, "the buyer sends picks, not players"
    bp, back = picks[buyer], picks[seller]
    if not 1 <= len(bp) <= 2:
        return "RENTAL", False, "one or two picks for a player"
    if len(back) > 1:
        return "RENTAL", False, "at most one pick sent back"
    lad = ladder(star, season, rival_ladder_step(b, seller, buyer))
    main = min(rnd(x) for x in bp)
    if main < lad[0] or main > lad[1]:
        return "RENTAL", False, (f"price off the ladder: R{main} for a {star.get('ovr')} OVR "
                                 f"(R{lad[0]}{'' if lad[0] == lad[1] else f'-R{lad[1]}'})")
    if any(rnd(x) <= 2 for x in bp) and lad[0] > 2:
        return "RENTAL", False, "no R1/R2 pick outside a blockbuster"
    if len(bp) == 2 and max(rnd(x) for x in bp) <= main:
        return "RENTAL", False, "a second pick must be a later round"
    if back and (rnd(back[0]) <= max(rnd(x) for x in bp) or rnd(back[0]) not in LATE_ROUNDS):
        return "RENTAL", False, "the pick back must be a later, late-round pick"
    return "RENTAL", True, (f"RENTAL: {star.get('pos')} {star.get('ovr')} for R{main} "
                            f"(ladder R{lad[0]}{'' if lad[0] == lad[1] else f'-R{lad[1]}'})")


def shape_check(deal, b):
    shape, ok, detail = classify_shape(deal, b)
    return {"ok": ok, "detail": detail, "shape": shape}


def shaped_picks(b, tid, rounds):
    """A team's free picks in the given rounds, the nearest draft first, one per (round): [{type, pick, from}]."""
    best = {}
    for key, owner in sorted(b["picks"].items()):
        if owner == tid and key not in b["booked_picks"] and key[1] in rounds and key[0] <= b["season"] + 2:
            best.setdefault(key[1], key)
    return [{"type": "PICK", "pick": k, "from": tid} for _, k in sorted(best.items())]


def rental_packages(b, buyer, seller, target, include_overpay=False):
    """Every ladder-priced rental of `target`: the buyer's main pick in the ladder's rounds, optionally a second
    later pick, optionally a later late-round pick sent back. include_overpay: the buyer is willing to pay the
    rivalry/contender premium, so a taxed seller (rival_ladder_step) may also ask one round earlier; the stepped
    ladder's range still covers the standard rounds, so both standard and overpay packages are generated."""
    step = rival_ladder_step(b, seller, buyer) if include_overpay else 0
    lad = ladder(b["players"][target["player_id"]], b["value_season"], step)
    if lad is None:
        return []
    mains = shaped_picks(b, buyer, range(lad[0], lad[1] + 1))
    out = []
    for m in mains:
        seconds = [None] + shaped_picks(b, buyer, range(m["pick"][1] + 1, 8))
        for sec in seconds:
            give = [dict(m, to=seller)] + ([dict(sec, to=seller)] if sec else [])
            last = max(x["pick"][1] for x in give)
            backs = [None] + shaped_picks(b, seller, [r for r in LATE_ROUNDS if r > last])
            for bk in backs:
                assets = [target] + give + ([dict(bk, to=buyer)] if bk else [])
                out.append({"a": buyer, "b": seller, "assets": assets, "shape": "RENTAL"})
    return out


def swap_packages(b, valuer, buyer, seller, target):
    """Like-for-like swaps for `target`: one buyer player in the same or an adjacent group within 4 OVR (not his
    starting QB), alone or with one late pick either way."""
    t = b["players"][target["player_id"]]
    groups = {t["group"]} | ADJACENT_GROUPS.get(t["group"], set())
    bctx = b["ctx"][buyer]
    mine = [b["players"][pid] for pid in b["roster"].get(buyer, [])]
    cands = [q for q in mine if q["group"] in groups and abs((q["ovr"] or 0) - (t["ovr"] or 0)) <= SWAP_OVR_GAP
             and (q["ovr"] or 0) < BLOCKBUSTER_OVR and free_player(b, q["id"])
             and not (q["group"] == "QB" and q["id"] in bctx["starter_ids"])]
    cands.sort(key=lambda q: -abs(valuer.league({"type": "PLAYER", "player_id": q["id"]})))
    out = []
    for q in cands[:TOP_CANDIDATES]:
        x = {"type": "PLAYER", "player_id": q["id"], "from": buyer, "to": seller}
        out.append({"a": buyer, "b": seller, "assets": [target, x], "shape": "SWAP"})
        for pk in shaped_picks(b, buyer, LATE_ROUNDS)[:1]:
            out.append({"a": buyer, "b": seller, "assets": [target, x, dict(pk, to=seller)], "shape": "SWAP"})
        for pk in shaped_picks(b, seller, LATE_ROUNDS)[:1]:
            out.append({"a": buyer, "b": seller, "assets": [target, x, dict(pk, to=buyer)], "shape": "SWAP"})
    return out


def blockbuster_packages(b, buyer, seller, target):
    """1-2 R1/R2 picks (at least one a first), optionally with one buyer player 25 or under."""
    firsts = shaped_picks_all(b, buyer, (1,))
    seconds = shaped_picks_all(b, buyer, (2,))
    pairs = [[f] for f in firsts] + [list(c) for c in itertools.combinations(firsts, 2)] + \
            [[f, s2] for f in firsts for s2 in seconds]
    young = [b["players"][pid] for pid in b["roster"].get(buyer, [])
             if (b["players"][pid]["age"] or 99) <= BLOCKBUSTER_YOUNG_AGE and free_player(b, pid)
             and (b["players"][pid]["ovr"] or 0) < BLOCKBUSTER_OVR and b["players"][pid]["group"] not in ("K", "P")]
    young.sort(key=lambda q: -(q["ovr"] or 0))
    out = []
    for pr in pairs:
        give = [dict(x, to=seller) for x in pr]
        out.append({"a": buyer, "b": seller, "assets": [target] + give, "shape": "BLOCKBUSTER"})
        for q in young[:3]:
            out.append({"a": buyer, "b": seller, "shape": "BLOCKBUSTER", "assets": [target] + give + [
                {"type": "PLAYER", "player_id": q["id"], "from": buyer, "to": seller}]})
    return out


def shaped_picks_all(b, tid, rounds):
    """Every free pick of a team in these rounds (all tradeable drafts)."""
    return [{"type": "PICK", "pick": k, "from": tid} for k, o in sorted(b["picks"].items())
            if o == tid and k not in b["booked_picks"] and k[1] in rounds]


def target_weight(p, season):
    return VETERAN_WEIGHT if years_left(p, season) <= VETERAN_YEARS_LEFT else 1.0


def public_seller_value(b, valuer, asset, seller):
    """What an outside GM publicly estimates `asset` is worth to `seller`, using only facts both GMs can see
    (UNILATERAL_TRADE_ENGINE_PLAN §2.3): the neutral league value V_L, the seller's public role for the player
    (starter 1.0, rotation 0.65, deeper 0.35), a public selling discount (0.65 when the seller is shopping him in
    season, or is REBUILD in the offseason with the player 27+ or on 1 year left), the pick direction multiplier
    (REBUILD 1.2, CONTEND 0.8), the sender's public dead money (`cut_penalty`), and the rivalry x contention tax.
    It never reads the seller's private `valuer.value(asset, seller)`."""
    ctx = (b.get("ctx") or {}).get(seller) or {}
    s_dir = ctx.get("direction") or (b.get("ts") or {}).get(seller, {}).get("direction") or "RETOOL"
    league = valuer.league(asset)
    if asset["type"] == "PICK":
        v = league * (1.2 if s_dir == "REBUILD" else (0.8 if s_dir == "CONTEND" else 1.0))
    else:
        p = b["players"][asset["player_id"]]
        pid = p["id"]
        if pid in ctx.get("starter_ids", ()):
            role = 1.0
        elif pid in ctx.get("rotation_ids", ()):
            role = 0.65
        else:
            role = 0.35
        v = league * role
        selling = bool(ctx.get("selling"))
        if not selling and b.get("window", "IN_SEASON") != "IN_SEASON" and s_dir == "REBUILD":
            season = b.get("value_season", b["season"])
            selling = (p.get("age") or 0) >= 27 or years_left(p, season) <= 1
        if selling:
            v *= 0.65
    v += valuer.dead(asset, seller)
    buyer = asset.get("to")
    if buyer is not None:
        v += round(rival_tax(b, seller, buyer) * max(0, league))
    return round(v)


def public_buyer_value(b, valuer, asset, buyer):
    """What an outside GM publicly estimates `asset` is worth to `buyer` (UNILATERAL_TRADE_ENGINE_PLAN §2.3): the
    neutral league value V_L, x 1.25 when a player's group is one of the buyer's top needs (picks stay neutral)."""
    v = valuer.league(asset)
    if asset["type"] == "PLAYER":
        p = b["players"][asset["player_id"]]
        needs = [n["group"] for n in trade_needs((b.get("ctx") or {}).get(buyer) or {}, 3)]
        if p.get("group") in needs:
            v *= 1.25
    return round(v)


def persona_target_weight(b, tid, player, season, mode="BUY"):
    """How much GM `tid`'s personality wants this player (UNILATERAL_TRADE_ENGINE_PLAN §2.3): the veteran weight,
    the GM's position bias, and traits — OLD_SCHOOL +15% on the trench/backfield groups, ANALYTICS_BELIEVER +15% on
    QB/WR/CB/EDGE/OT, CAP_MIND +15% on a bargain (BUY: cap hit < 85% of market worth; SELL: cap hit above it), and
    DRAFTNIK +20% when selling for picks."""
    gm = (b.get("gm") or {}).get(tid) or {}
    w = target_weight(player, season)
    w *= float((gm.get("position_bias") or {}).get(player.get("group"), 1.0) or 1.0)
    traits = set(gm.get("traits") or ())
    g = player.get("group")
    if "OLD_SCHOOL" in traits and g in ("OT", "IOL", "DT", "EDGE", "RB", "LB"):
        w *= 1.15
    if "ANALYTICS_BELIEVER" in traits and g in ("QB", "WR", "CB", "EDGE", "OT"):
        w *= 1.15
    if "CAP_MIND" in traits:
        market = ((b.get("fits") or {}).get("market")) or tv.fit_market([])
        acc = player.get("accrued") if player.get("accrued") is not None else player.get("yoe")
        worth = tv.worth(player.get("ovr"), g, market, accrued=acc)
        hit = cap_hit_now(player, season)
        if mode == "BUY" and hit < 0.85 * worth:
            w *= 1.15
        elif mode == "SELL" and hit > worth:
            w *= 1.15
    if "DRAFTNIK" in traits and mode == "SELL":
        w *= 1.20
    return w


def shaped_buy_deals(b, valuer, buyer, groups=None, trigger="NEED"):
    """In-season deals for a buyer's top needs: targets on selling teams (losing or REBUILD) who'd start for the
    buyer, valued higher by the buyer than the public estimate of what their team would want (veterans with 1-2
    years left favoured; no starting QBs), each as rentals and swaps; in the deadline weeks a CONTEND buyer also
    looks at blockbuster targets. Unilateral: the buyer never reads the seller's private valuation."""
    ctx = b["ctx"][buyer]
    if ctx["direction"] == "REBUILD" or is_seller(b, buyer):
        return []
    groups = groups or [n["group"] for n in trade_needs(ctx)]
    season = b["value_season"]
    deals = []
    for g in groups:
        line = ctx["lines"].get(g)
        targets, stars = [], []
        for pid, p in b["players"].items():
            seller = p["team_id"]
            if p["group"] != g or seller == buyer or not eligible_team(b, seller) or not is_seller(b, seller):
                continue
            if line is not None and (p["ovr"] or 0) <= line:
                continue
            if g == "QB" and pid in b["ctx"][seller]["starter_ids"]:
                continue                                   # no starting QBs as targets
            if not free_player(b, pid):
                continue
            x = {"type": "PLAYER", "player_id": pid, "from": seller, "to": buyer}
            gain = valuer.value(x, buyer) - public_seller_value(b, valuer, x, seller)
            if gain <= 0:
                continue
            weight = persona_target_weight(b, buyer, p, season, "BUY")
            if (p["ovr"] or 0) >= BLOCKBUSTER_OVR:
                stars.append((gain, x))
            else:
                targets.append((gain * weight, x))
        targets.sort(key=lambda t: -t[0])
        for _, x in targets[:TOP_TARGETS]:
            deals += [dict(d, trigger=trigger) for d in rental_packages(b, buyer, x["from"], x, True)]
            deals += [dict(d, trigger=trigger) for d in swap_packages(b, valuer, buyer, x["from"], x)]
        if b["week"] in BLOCKBUSTER_WEEKS and ctx["direction"] == "CONTEND" and b.get("blockbusters", 0) < MAX_BLOCKBUSTERS:
            stars.sort(key=lambda t: -t[0])
            for _, x in stars[:2]:
                deals += [dict(d, trigger=trigger) for d in blockbuster_packages(b, buyer, x["from"], x)]
    return deals


def shaped_sell_deals(b, valuer, seller):
    """A selling team's veterans (27+, or 1-2 years left; no starting QB, under 88) offered as rentals to teams
    that need the group and would start them. Unilateral: the seller uses a public estimate of the buyer's value
    (neutral league value x 1.25 when the group is a top need), minus his own value, dead money and the rival tax."""
    if not is_seller(b, seller):
        return []
    season = b["value_season"]
    ctx = b["ctx"][seller]
    vets = [b["players"][pid] for pid in b["roster"].get(seller, [])
            if free_player(b, pid) and (b["players"][pid]["ovr"] or 0) < BLOCKBUSTER_OVR
            and ((b["players"][pid]["age"] or 0) >= 27 or years_left(b["players"][pid], season) <= VETERAN_YEARS_LEFT)
            and TRADE_POS_WEIGHT.get(b["players"][pid]["group"], 0) >= TRADE_NEED_MIN_WEIGHT
            and not (b["players"][pid]["group"] == "QB" and pid in ctx["starter_ids"])]
    scored = []
    for p in vets:
        weight = persona_target_weight(b, seller, p, season, "SELL")
        for buyer in b["teams"]:
            if buyer == seller or not eligible_team(b, buyer) or is_seller(b, buyer):
                continue
            bctx = b["ctx"][buyer]
            if p["group"] not in [n["group"] for n in trade_needs(bctx, 3)]:
                continue
            line = bctx["lines"].get(p["group"])
            if line is not None and (p["ovr"] or 0) <= line:
                continue
            x = {"type": "PLAYER", "player_id": p["id"], "from": seller, "to": buyer}
            gain = (public_buyer_value(b, valuer, x, buyer)
                    - (valuer.value(x, seller) + valuer.dead(x, seller) + valuer.rival(x, seller, buyer)))
            if gain > 0:
                scored.append((gain * weight, buyer, x))
    scored.sort(key=lambda t: -t[0])
    deals = []
    for _, buyer, x in scored[:TOP_TARGETS]:
        for d in rental_packages(b, buyer, seller, x, True):
            deals.append(dict(d, a=seller, b=buyer, trigger="SELL"))
    return deals


def choose_shaped(cands, rng):
    """Pick a shape first (SHAPE_MIX among the shapes that have candidates), then a deal within it (choose)."""
    by = {}
    for c in cands:
        by.setdefault(c["shape"], []).append(c)
    shapes = [k for k in SHAPE_MIX if k in by]
    if not shapes:
        return None
    r = rng.random() * sum(SHAPE_MIX[k] for k in shapes)
    pick = shapes[-1]
    for k in shapes:
        r -= SHAPE_MIX[k]
        if r <= 0:
            pick = k
            break
    return choose(by[pick], rng)


def release_candidate(b, tid, deal):
    """The depth player a team at the roster max would release to take one more: its lowest-rated non-starter,
    not in the deal, outside the rotation, and not in a group at its minimum (QB, K, P)."""
    ctx = b["ctx"][tid]
    moving = {x["player_id"] for x in deal["assets"] if x["type"] == "PLAYER"}
    pool = [b["players"][pid] for pid in b["roster"].get(tid, []) if pid not in moving
            and pid not in ctx["starter_ids"] and pid not in ctx.get("rotation_ids", ())
            and b["players"][pid]["group"] not in MIN_SLOT_GROUPS]
    return min(pool, key=lambda p: ((p["ovr"] or 0), -(p["age"] or 0)), default=None)


def release_flags(checks, b):
    return [f"release:{t}:{nm}" for t, nm in (checks.get("roster", {}).get("release") or {}).items()]


def proposal_flags(b, pick, window, stage):
    """The stored path's flags for a pick, minus `advisory:` and the LLM flags (written when the deal is stored):
    cap re-scan / projected cap, offseason stage, release, trade request and shape. Returns (flags, cap effects).
    A collected CPU pick carries these into its talk, which passes them on to the proposal it stores (V2.11 U8)."""
    caps = cap_effects(pick, b)
    flags = [f"{'projected_cap' if c['projected'] else 'rescan'}:{abbr(b, t)}" for t, c in caps.items()
             if c["derived"] and c["after"] is not None and c["after"] < RESCAN_HEADROOM]
    if window == "OFFSEASON":
        flags.append(f"stage:{stage}")
    flags += release_flags(pick.get("legality") or {}, b)
    if pick.get("request_id"):
        flags.append(f"trade_request:{pick['request_id']}")
    if pick.get("shape"):
        flags.append(f"shape:{pick['shape']}")
    return flags, caps


def legal(checks):
    return all(c["ok"] for c in checks.values())


# -------------------------------------------------------------- acceptance ----
def threshold(ctx, urgent=False, window="IN_SEASON", tuning=False):
    """theta_T. In season the ladder sets the price, so the bar is THETA_SHAPED (picks are small money).

    On a tuning database the OFFSEASON bar is scaled by `OFFSEASON_TUNE_THETA_SCALE` (JR's acceptance lever,
    2026-12-12, M-4679): the same θ_T is both the initiator's bar in `evaluate_initiator` and the base of the
    receiving GM's floor in `gm_negotiation.gm_floor`. The live league and the in-season and DRAFT_DAY windows
    are unchanged — the caller passes `tuning` only from books it read with `is_tuning_cur`."""
    if urgent and ctx["direction"] == "CONTEND":
        return -URGENT_OVERPAY * ctx["risk_appetite"]
    base = THETA_SHAPED if window == "IN_SEASON" else THETA
    if tuning and window == "OFFSEASON":
        base *= max(0.0, float(OFFSEASON_TUNE_THETA_SCALE))
    return base * (1 - ctx["aggressiveness"])


def accepts(deal, valuer, b):
    """(both, Δ_A, Δ_B): each GM's surplus must clear θ_T; a CONTEND team with an urgent need in a group it
    receives may overpay down to -$2M x risk_appetite."""
    da, db, _, _ = deltas(deal, valuer)
    res = []
    for t, d in ((deal["a"], da), (deal["b"], db)):
        ctx = b["ctx"][t]
        urgent = ctx.get("urgent_need") and any(
            x["type"] == "PLAYER" and x["to"] == t and b["players"][x["player_id"]]["group"] == ctx["urgent_need"].get("group")
            for x in deal["assets"])
        theta = (b["theta_round"] * (1 - ctx["aggressiveness"]) if b.get("theta_round") is not None
                 else threshold(ctx, bool(urgent), b.get("window", "IN_SEASON"), b.get("tuning")))
        res.append(d >= theta)
    return all(res), da, db


def initiator_accepts(deal, valuer, b):
    """(ok, Δ_A, Δ_B, V_L(A receives), V_L(B receives)): only the initiating GM (team a) must clear his own
    threshold for a unilateral opening offer (UNILATERAL_TRADE_ENGINE_PLAN §2.4). The receiver judges the offer in
    the talk, so this never reads his valuation. `accepts` stays the bilateral check."""
    da, db, la, lb = deltas(deal, valuer)
    a = deal["a"]
    ctx = b["ctx"][a]
    urgent = ctx.get("urgent_need") and any(
        x["type"] == "PLAYER" and x["to"] == a and b["players"][x["player_id"]]["group"] == ctx["urgent_need"].get("group")
        for x in deal["assets"])
    theta = (b["theta_round"] * (1 - ctx["aggressiveness"]) if b.get("theta_round") is not None
             else threshold(ctx, bool(urgent), b.get("window", "IN_SEASON"), b.get("tuning")))
    return da >= theta, da, db, la, lb


def choose(cands, rng):
    """The smallest package both GMs accept (fewest assets; JR, 2026-10-22: maximising min(Δ_A, Δ_B) padded every
    deal with picks the buyer barely values), then a seeded softmax over the joint surplus min(Δ_A, Δ_B) of the best
    of those."""
    if not cands:
        return None
    fewest = min(len(c["assets"]) for c in cands)
    cands = sorted((c for c in cands if len(c["assets"]) == fewest), key=lambda c: -c["joint"])[:5]
    top = cands[0]["joint"]
    ws = [math.exp((c["joint"] - top) / SOFTMAX_TEMP) for c in cands]
    r = rng.random() * sum(ws)
    for c, w in zip(cands, ws):
        r -= w
        if r <= 0:
            return c
    return cands[-1]


# ------------------------------------------------------- opening posture (§2.4) ----
def opening_posture(persona, urgent=False):
    """The GM's opening-anchor propensity α in [0.05, 0.90] (UNILATERAL_TRADE_ENGINE_PLAN §2.4): aggressiveness
    and the confidence/drive sliders raise it, warmth and the MEASURED/PEACEMAKER traits lower it, CAP_MIND and
    DRAFTNIK raise it, and an urgent need makes the GM open near fair value."""
    persona = persona or {}
    agg = float(persona.get("aggressiveness", 0.5) or 0.5)
    sl = persona.get("sliders") or {}
    conf = float(sl.get("confidence", 5) or 5)
    drive = float(sl.get("drive", 5) or 5)
    warmth = float(sl.get("warmth", 5) or 5)
    traits = set(persona.get("traits") or ())
    shift = (0.12 if "CAP_MIND" in traits else 0.0) + (0.08 if "DRAFTNIK" in traits else 0.0)
    if "MEASURED" in traits or "PEACEMAKER" in traits:
        shift -= 0.12
    if urgent:
        shift -= 0.20
    return max(0.05, min(0.90, 0.15 + 0.45 * agg + 0.04 * (conf - 5) + 0.03 * (drive - 5)
                         - 0.03 * (warmth - 5) + shift))


def _firm_key(c):
    """Firm-ranking score: closest to neutral league-value parity, with a light nudge to the initiator's surplus."""
    return -abs(c["la"] - c["lb"]) + 0.25 * c["da"]


def _anchor_key(c):
    """Anchor-ranking score: the initiator's own surplus, minus a small penalty per extra asset."""
    return c["da"] - ANCHOR_ASSET_PENALTY * len(c["assets"])


def _firm_pool(cands):
    fewest = min(len(c["assets"]) for c in cands)
    return sorted((c for c in cands if len(c["assets"]) == fewest), key=_firm_key, reverse=True)


def _anchor_pool(cands):
    return sorted(cands, key=_anchor_key, reverse=True)


def _softmax_pick(pool, score, rng, k=5):
    pool = pool[:k]
    top = score(pool[0])
    ws = [math.exp((score(c) - top) / SOFTMAX_TEMP) for c in pool]
    r = rng.random() * sum(ws)
    for c, w in zip(pool, ws):
        r -= w
        if r <= 0:
            return c
    return pool[-1]


def _opening_options(cands):
    """Up to OPTION_K candidates for gm_talks to open with: the best FIRM one first, then up to K-1 ANCHOR
    candidates that leave the initiator with more surplus. Each carries its `posture`."""
    firm = _firm_pool(cands)
    out, seen = [], set()
    if firm:
        out.append(dict(firm[0], posture="FIRM"))
        seen.add(firm[0]["hash"])
    firm_da = firm[0]["da"] if firm else None
    for c in _anchor_pool(cands):
        if len(out) >= OPTION_K:
            break
        if c["hash"] in seen or (firm_da is not None and c["da"] <= firm_da):
            continue
        out.append(dict(c, posture="ANCHOR"))
        seen.add(c["hash"])
    return out


def _choose_opening(cands, persona, rng, urgent=False):
    if not cands:
        return None
    want_anchor = rng.random() < opening_posture(persona, urgent)
    if want_anchor:
        pool = _anchor_pool(cands)
        pick = _softmax_pick(pool, _anchor_key, rng)
    else:
        pool = _firm_pool(cands) or _anchor_pool(cands)
        pick = _softmax_pick(pool, _firm_key, rng)
    pick = dict(pick)
    pick["opening_posture"] = "ANCHOR" if want_anchor else "FIRM"
    pick["opening_options"] = _opening_options(cands)
    return pick


def choose_opening(cands, persona, rng, urgent=False):
    """The initiating GM's unilateral opening offer (UNILATERAL_TRADE_ENGINE_PLAN §2.4): with probability
    opening_posture he opens with an ANCHOR (his highest-surplus package), otherwise with a FIRM near-parity
    package; a seeded softmax picks among the top five either way. The result carries `opening_posture` and up to
    OPTION_K `opening_options` for gm_talks."""
    return _choose_opening(cands, persona, rng, urgent)


def choose_shaped_opening(cands, persona, rng, urgent=False):
    """choose_opening over the in-season shaped candidates (each keeps its `shape`)."""
    return _choose_opening(cands, persona, rng, urgent)


# ------------------------------------------------------------------ search ----
def eligible_team(b, tid):
    gm = b["gm"].get(tid)
    return gm is not None and (not gm["user_controlled"] or gm["suggestions_on"])


def cpu_deal(b, deal):
    """Neither side is user-controlled: the deal goes through a CPU-to-CPU talk instead of being stored PROPOSED
    (§2.6). A deal with a user team on either side stays an advisory proposal for JR."""
    return not any(b["gm"].get(t, {}).get("user_controlled") for t in (deal["a"], deal["b"]))


def free_player(b, pid):
    p = b["players"].get(pid)
    return (p is not None and pid not in b["booked_players"]
            and tv.tradeable(p, b["injured"], b["acquired"], b["value_season"],
                                 b["window"] == "IN_SEASON")[0])


def package_assets(b, tid, exclude_groups=()):
    """A team's tradeable non-starters and owned picks: [{type, ...}] (from = tid, to filled later)."""
    ctx = b["ctx"][tid]
    out = []
    for pid in b["roster"].get(tid, []):
        p = b["players"][pid]
        if pid in ctx["starter_ids"] or p["group"] in exclude_groups or p["group"] in ("K", "P"):
            continue
        if free_player(b, pid):
            out.append({"type": "PLAYER", "player_id": pid, "from": tid})
    for key, owner in b["picks"].items():
        if owner == tid and key not in b["booked_picks"]:
            out.append({"type": "PICK", "pick": key, "from": tid})
    return out


def trade_needs(ctx, k=2):
    return [n for n in ctx["needs"] if TRADE_POS_WEIGHT.get(n["group"], 0) >= TRADE_NEED_MIN_WEIGHT][:k]


def buy_deals(b, valuer, buyer, groups=None, trigger="NEED"):
    """Deals where `buyer` gets a starter for one of its top needs from a team the buyer thinks would sell him
    cheaply. Unilateral: the buyer uses public_seller_value, never the seller's private valuation."""
    ctx = b["ctx"][buyer]
    groups = groups or [n["group"] for n in trade_needs(ctx)]
    season = b["value_season"]
    deals = []
    for g in groups:
        line = ctx["lines"].get(g)
        targets = []
        for pid, p in b["players"].items():
            if p["group"] != g or p["team_id"] == buyer or not eligible_team(b, p["team_id"]):
                continue
            if line is not None and (p["ovr"] or 0) <= line:
                continue
            if not free_player(b, pid):
                continue
            x = {"type": "PLAYER", "player_id": pid, "from": p["team_id"], "to": buyer}
            gain = valuer.value(x, buyer) - public_seller_value(b, valuer, x, p["team_id"])
            if gain > 0:
                targets.append((gain * persona_target_weight(b, buyer, p, season, "BUY"), x))
        targets.sort(key=lambda t: -t[0])
        for _, target in targets[:TOP_TARGETS]:
            # Legality-aware construction (A4 §5, M-4658), at JR's conservative scope (M-4666 Q1): a tuning
            # database only. A live franchise (or a database whose name can't be read) keeps `packages()` exactly.
            if b.get("window") == "OFFSEASON" and b.get("tuning"):
                deals += constructed_packages(b, valuer, buyer, target["from"], [target], trigger)
            else:
                deals += packages(b, valuer, buyer, target["from"], [target], trigger)
    return deals


def sell_deals(b, valuer, seller):
    """A REBUILD team's veterans (28+, starters) offered to teams that need the group and would start them.
    Unilateral: the seller uses public_buyer_value minus his own value, dead money and the rival tax."""
    deals = []
    ctx = b["ctx"][seller]
    season = b["value_season"]
    vets = [b["players"][pid] for pid in b["roster"].get(seller, []) if pid in ctx["starter_ids"]
            and (b["players"][pid]["age"] or 0) >= SELL_AGE and free_player(b, pid)
            and TRADE_POS_WEIGHT.get(b["players"][pid]["group"], 0) >= TRADE_NEED_MIN_WEIGHT]
    scored = []
    for p in vets:
        weight = persona_target_weight(b, seller, p, season, "SELL")
        for buyer in b["teams"]:
            if buyer == seller or not eligible_team(b, buyer):
                continue
            bctx = b["ctx"][buyer]
            if bctx["direction"] == "REBUILD" or p["group"] not in [n["group"] for n in trade_needs(bctx, 3)]:
                continue
            x = {"type": "PLAYER", "player_id": p["id"], "from": seller, "to": buyer}
            gain = (public_buyer_value(b, valuer, x, buyer)
                    - (valuer.value(x, seller) + valuer.dead(x, seller) + valuer.rival(x, seller, buyer)))
            if gain > 0:
                scored.append((gain * weight, buyer, x))
    scored.sort(key=lambda s: -s[0])
    for _, buyer, x in scored[:TOP_TARGETS]:
        # Legality-aware construction (A4 §5, M-4658), tuning-gated like the buy path (M-4666 Q1). The buyer is
        # the payer: construct from his side, ranking his assets by the seller's valuation, then relabel a/b so
        # the returned package records the seller as the initiator (audit-cp M-4664 F1: the old call made the
        # seller pay his own return package and the buyer nothing).
        if b.get("window") == "OFFSEASON" and b.get("tuning"):
            built = constructed_packages(b, valuer, buyer, seller, [x], "SELL", rank_tid=seller)
        else:
            built = packages(b, valuer, buyer, seller, [x], "SELL", initiator=seller)
        for d in built:
            d["a"], d["b"] = seller, buyer             # the seller initiated
            deals.append(d)
    return deals


def _candidate_pool(assets, key, n):
    """The initiator's own outgoing candidates: his picks (ranked by `key`) plus the top non-picks to fill the
    pool. Keeping the picks in stops a flat neutral pick chart from crowding every later round out of the pool,
    while the ranking is still neutral league value (never the other GM's private value)."""
    assets = sorted(assets, key=key)
    picks = [x for x in assets if x["type"] == "PICK"][:n]
    rest = [x for x in assets if x["type"] != "PICK"]
    return picks + rest[:max(0, n - len(picks))]


def packages(b, valuer, buyer, seller, core, trigger, extras=True, initiator=None):
    """Every package of up to MAX_ASSETS from the buyer's top candidates against the core, plus up to
    MAX_ASSETS - len(core) extras from the seller's non-starters. Unilateral (UNILATERAL_TRADE_ENGINE_PLAN §2.3):
    the initiator (the buyer when buying, the seller when selling) sorts the other team's assets by his own value
    and his own outgoing assets by neutral league value, never by the other team's private valuation."""
    init = initiator or buyer
    give = package_assets(b, buyer)
    for x in give:
        x["to"] = seller
    core_keys = {asset_key(x) for x in core}
    extra = [dict(x, to=buyer) for x in package_assets(b, seller) if asset_key(x) not in core_keys]
    if init == buyer:
        give = _candidate_pool(give, lambda x: -valuer.league(x), TOP_CANDIDATES)      # own sends, neutral
        extra.sort(key=lambda x: -valuer.value(x, init))                               # their assets, my value
        extra = extra[:TOP_CANDIDATES - 1] if extras else []
    else:
        give.sort(key=lambda x: -valuer.value(x, init))                                # their assets, my value
        give = give[:TOP_CANDIDATES]
        extra = _candidate_pool(extra, lambda x: -valuer.league(x), TOP_CANDIDATES - 1) if extras else []
    deals = []
    room = MAX_ASSETS - len(core)
    for k in range(1, MAX_ASSETS + 1):
        for g in itertools.combinations(give, k):
            for j in range(0, room + 1):
                for e in itertools.combinations(extra, j):
                    deals.append({"a": buyer, "b": seller, "assets": list(core) + list(e) + list(g),
                                  "trigger": trigger})
    return deals


# ------------------------------------------- offseason construction (A4 §5) ----
def _construction_hit(b, x):
    """A player asset's cap hit this season (0 for a pick), the same number `cap_effects` uses."""
    if x["type"] != "PLAYER":
        return 0
    return cap_hit_now(b["players"][x["player_id"]], b["value_season"])


def _construction_dead(b, x):
    if x["type"] != "PLAYER":
        return 0
    return dead_money(b["players"][x["player_id"]])


def _construction_margin(cap):
    return CAP_MARGIN_DERIVED if (cap or {}).get("derived") else CAP_MARGIN


def _construction_slots_ok(b, tid, sent, received):
    """check_legality's MIN_SLOT_GROUPS rule (QB/K/P), counted before the deal."""
    for g, need in MIN_SLOT_GROUPS.items():
        have = sum(1 for pid in b["roster"].get(tid, []) if b["players"][pid]["group"] == g)
        have += sum(1 for x in received if x["type"] == "PLAYER" and b["players"][x["player_id"]]["group"] == g)
        have -= sum(1 for x in sent if x["type"] == "PLAYER" and b["players"][x["player_id"]]["group"] == g)
        if have < need:
            return False
    return True


def _construction_pick_depth_ok(b, tid, sent):
    """check_legality's own-pick depth rules (MAX_PICKS_OUT a draft, MAX_PICKS_OUT_SEASON a season, strong
    contenders exempt) on the assets this team sends."""
    own = [tuple(x["pick"]) for x in sent if x["type"] == "PICK" and x["pick"][2] == tid]
    if not own or strong_contender(b, tid):
        return True
    for draft in {k[0] for k in own}:
        gone = own_picks_gone(b, tid, draft, exclude=set(own)) | {k for k in own if k[0] == draft}
        if len(gone) > MAX_PICKS_OUT:
            return False
    season_out = (b.get("picks_sent", {}).get(tid, set()) | set(own)
                  | {k for k in b["booked_picks"] if k[2] == tid and b["picks"].get(k) == tid})
    return len(season_out) <= MAX_PICKS_OUT_SEASON


def _construction_gap(b, valuer, initiator, counterpart, core, ret, extras):
    """The package's fairness gap in league-value dollars when it already fits every gate, else None.

    Direction-agnostic: it reads the assets' own from/to, so the same guard serves a buyer (the core is coming to
    him) and a seller (the core is leaving him). Each test is the one `check_legality` runs, with its own margins:
    post-deal cap room both sides, the fairness band, the roster ceiling/floor with the one-over-release clause,
    the QB/K/P slot minimums and the own-pick depth. It uses league values and the public cap only."""
    assets = list(core) + list(ret) + list(extras)
    rec_i = [x for x in assets if x["to"] == initiator]
    sent_i = [x for x in assets if x["from"] == initiator]
    rec_c = [x for x in assets if x["to"] == counterpart]
    sent_c = [x for x in assets if x["from"] == counterpart]
    cap_i, cap_c = b["cap"].get(initiator) or {}, b["cap"].get(counterpart) or {}
    if cap_i.get("cap_space") is None or cap_c.get("cap_space") is None:
        return None
    own_i = cap_i["cap_space"] - sum(_construction_hit(b, x) for x in rec_i) \
        + sum(_construction_hit(b, x) for x in sent_i) - sum(_construction_dead(b, x) for x in sent_i)
    own_c = cap_c["cap_space"] - sum(_construction_hit(b, x) for x in rec_c) \
        + sum(_construction_hit(b, x) for x in sent_c) - sum(_construction_dead(b, x) for x in sent_c)
    after_i = own_i - reserved_for(b, initiator)
    after_c = own_c - reserved_for(b, counterpart)
    if after_i < _construction_margin(cap_i) and own_i < cap_i["cap_space"]:
        return None
    if after_c < _construction_margin(cap_c) and own_c < cap_c["cap_space"]:
        return None
    la = sum(valuer.league(x) for x in rec_i)
    lb = sum(valuer.league(x) for x in rec_c)
    gap = abs(la - lb)
    if gap > max(FAIRNESS_SHARE * max(abs(la), abs(lb)), FAIRNESS_FLOOR):
        return None
    ir = b.get("ir") or set()
    n_i = sum(1 for x in rec_i if x["type"] == "PLAYER" and x["player_id"] not in ir) \
        - sum(1 for x in sent_i if x["type"] == "PLAYER" and x["player_id"] not in ir)
    before_i, before_c = roster_count(b, initiator), roster_count(b, counterpart)
    mx = roster_max(b["window"], b.get("stage"))
    for before, n in ((before_i, n_i), (before_c, -n_i)):
        after = before + n
        if after > mx and after > before and not (after == before + 1 and before <= mx):
            return None                    # over the ceiling; the one-over case releases a depth player first
        if after < ROSTER_MIN and after < before:
            return None
    if any(x["type"] == "PLAYER" for x in assets) and (
            not _construction_slots_ok(b, initiator, sent_i, rec_i)
            or not _construction_slots_ok(b, counterpart, sent_c, rec_c)):
        return None
    if not _construction_pick_depth_ok(b, initiator, sent_i) \
            or not _construction_pick_depth_ok(b, counterpart, sent_c):
        return None
    return gap


def _construction_best_asset(valuer, assets, target):
    """The asset whose league value is closest to `target` (None when there is none)."""
    best, best_d = None, None
    for x in assets:
        d = abs(target - valuer.league(x))
        if best_d is None or d < best_d:
            best, best_d = x, d
    return best


def constructed_packages(b, valuer, initiator, counterpart, core, trigger, rank_tid=None):
    """Packages for one (initiator, counterpart, core) triple that already fit the gates (A4 §5).

    Offseason only. The same unilateral contract as `packages`: the initiator's return assets come from the same
    `package_assets` pools, ranked by his own outgoing salary and neutral league value, never by the other GM's
    private valuation. At most CONSTRUCT_COMBOS players are enumerated, the single own pick (or one counterpart
    asset) that best closes the value gap is added, and only packages whose post-deal cap both sides, fairness
    band, roster/slot counts and own-pick depth already hold are kept — the best PER_CORE_KEEP by fairness gap.
    Downstream is untouched: `evaluate_initiator` (θ_T and the full `check_legality` again), `choose_opening` and
    `gm_talks` still decide, so talks still counter, stall and expire.

    `initiator` is the payer. A sale constructs from the buyer's side (`sell_deals` passes the buyer) and relabels
    a/b afterwards, so the return package really comes from the team receiving the veteran (M-4664 F1); `rank_tid`,
    when given, ranks those return players by that team's valuation (the seller's, as `packages` does), while the
    default keeps neutral league value for a buy."""
    core_keys = {asset_key(x) for x in core}
    ret_pool = package_assets(b, initiator)              # the initiator (payer) sends these
    for x in ret_pool:
        x["to"] = counterpart
    ex_pool = [dict(x, to=initiator) for x in package_assets(b, counterpart)
               if asset_key(x) not in core_keys]
    room = MAX_ASSETS - len(core)
    if room <= 0:
        return []
    players = [x for x in ret_pool if x["type"] == "PLAYER"]
    picks = [x for x in ret_pool if x["type"] == "PICK"]
    rank = (lambda x: valuer.value(x, rank_tid)) if rank_tid is not None else valuer.league
    by_salary = sorted(players, key=lambda x: -(_construction_hit(b, x) - _construction_dead(b, x)))[
        :CONSTRUCT_SALARY_POOL]
    by_value = sorted(players, key=lambda x: -rank(x))[:CONSTRUCT_VALUE_POOL]
    pool, seen = [], set()
    for x in by_salary + by_value:
        k = asset_key(x)
        if k not in seen:
            seen.add(k)
            pool.append(x)
    core_value = sum(valuer.league(x) for x in core)
    found, keys = [], set()
    for n in range(0, min(CONSTRUCT_COMBOS, room) + 1):
        for combo in itertools.combinations(pool, n):
            sent = list(combo)
            gap_to_core = core_value - sum(valuer.league(x) for x in sent)
            variants = [[]]
            if len(sent) + len(core) < MAX_ASSETS and picks and gap_to_core > 0:
                variants.append([min(picks, key=lambda x: abs(gap_to_core - valuer.league(x)))])
            for pk in variants:
                sentv = sent + pk
                if not sentv:
                    continue          # the payer must send something: one-sided is not a trade (M-4675 F1-R1)
                gap = core_value - sum(valuer.league(x) for x in sentv)
                cand_extras = [()]
                if ex_pool and len(sentv) + len(core) < MAX_ASSETS and gap < 0:
                    best = _construction_best_asset(valuer, ex_pool, -gap)
                    if best is not None and abs(gap + valuer.league(best)) < abs(gap):
                        cand_extras.append((best,))
                for ex in cand_extras:
                    g = _construction_gap(b, valuer, initiator, counterpart, core, sentv, ex)
                    if g is None:
                        continue
                    key = tuple(sorted((asset_key(x), x["from"], x["to"])
                                       for x in list(core) + sentv + list(ex)))
                    if key in keys:
                        continue
                    keys.add(key)
                    found.append((g, sentv + list(ex)))
    found.sort(key=lambda t: t[0])
    return [{"a": initiator, "b": counterpart, "assets": list(core) + retv, "trigger": trigger}
            for _, retv in found[:PER_CORE_KEEP]]


def rejected_players(deal, b):
    """Names of the deal's players JR rejected in a proposal this week."""
    return [b["players"][x["player_id"]]["name"] for x in deal["assets"]
            if x["type"] == "PLAYER" and x["player_id"] in b.get("rejected_players", ())]


def evaluate(deals, b, valuer):
    """Candidates that are legal (fairness included) and accepted by both GMs, with their numbers."""
    out = []
    for d in deals:
        h = deal_hash(d["a"], d["b"], d["assets"])
        if h in b["hashes"] or rejected_players(d, b):
            continue
        ok, da, db = accepts(d, valuer, b)
        if not ok:
            continue
        checks = check_legality(d, b, valuer)
        if not legal(checks):
            continue
        out.append(dict(d, hash=h, da=da, db=db, joint=min(da, db), legality=checks,
                        shape=d.get("shape") or (classify_shape(d, b)[0] if b.get("window") == "IN_SEASON" else None)))
    return out


def evaluate_initiator(deals, b, valuer):
    """Candidates legal (fairness included) and acceptable to the initiating GM alone, with their numbers
    (UNILATERAL_TRADE_ENGINE_PLAN §2.4). The receiver judges the offer in the talk, so a privately-overvalued
    player never blocks the initiator from making a legal opening offer."""
    out = []
    for d in deals:
        h = deal_hash(d["a"], d["b"], d["assets"])
        if h in b["hashes"] or rejected_players(d, b):
            continue
        ok, da, db, la, lb = initiator_accepts(d, valuer, b)
        if not ok:
            continue
        checks = check_legality(d, b, valuer)
        if not legal(checks):
            continue
        out.append(dict(d, hash=h, da=da, db=db, la=la, lb=lb, joint=min(da, db), legality=checks,
                        shape=d.get("shape") or (classify_shape(d, b)[0] if b.get("window") == "IN_SEASON" else None)))
    return out


# ---------------------------------------------------------------- triggers ----
def injury_triggers(b):
    """{team_id: urgent_need or None} for every team whose state changes. Fires for a CONTEND team's starter by
    slot (full lineup) in a group weighted >= 1.0 or at QB, on IR or out >= 4 weeks; clears when he's back under
    2 weeks or the slot is filled (his group is no longer a need)."""
    out = {}
    inj = b.get("injuries") or {}
    for tid in b["teams"]:
        ctx = b["ctx"][tid]
        cur = ctx.get("urgent_need")
        players = [b["players"][p] for p in b["roster"].get(tid, [])]
        full = starter_slots(players, ())
        fire = None
        if ctx["direction"] == "CONTEND":
            for g in SLOTS:
                if TRADE_POS_WEIGHT[g] < 1.0 and g != "QB":
                    continue
                for p in full[g]:
                    i = inj.get(p["id"])
                    if i and (i["is_ir"] or (i["weeks_remaining"] or 0) >= INJURY_TRIGGER_WEEKS):
                        cand = {"group": g, "player_id": p["id"], "weeks_remaining": i["weeks_remaining"],
                                "is_ir": i["is_ir"]}
                        if fire is None or TRADE_POS_WEIGHT[g] > TRADE_POS_WEIGHT[fire["group"]]:
                            fire = cand
        if fire:
            if cur != fire:
                out[tid] = fire
        elif cur:
            i = inj.get(cur.get("player_id"))
            back = not i or (not i["is_ir"] and (i["weeks_remaining"] or 0) < INJURY_CLEAR_WEEKS)
            filled = cur.get("group") not in [n["group"] for n in ctx["needs"]]
            if back or filled or ctx["direction"] != "CONTEND":
                out[tid] = None
    return out


def initiator_order(b, rng, exclude=()):
    """Initiators drawn (without replacement) with weight need score x aggressiveness x direction factor;
    urgent-need teams go first with probability 0.35 x (0.5 + aggressiveness) x premium."""
    first, pool = [], []
    for tid in b["teams"]:
        if tid in exclude or not eligible_team(b, tid):
            continue
        ctx = b["ctx"][tid]
        u = ctx.get("urgent_need")
        if u and rng.random() < INJURY_FIRST_P * (0.5 + ctx["aggressiveness"]) * TRADE_POS_WEIGHT.get(u["group"], 1):
            first.append(tid)
            continue
        need = sum(n["score"] for n in trade_needs(ctx))
        w = need * ctx["aggressiveness"] * BUYER_FACTOR.get(ctx["direction"], 1.0)
        if ctx["direction"] == "REBUILD":
            w = max(w, 5.0 * ctx["aggressiveness"])           # REBUILD teams also sell
        if w > 0:
            pool.append((w, tid))
    order = list(first)
    while pool:
        r = rng.random() * sum(w for w, _ in pool)
        for i, (w, t) in enumerate(pool):
            r -= w
            if r <= 0:
                order.append(t)
                pool.pop(i)
                break
        else:
            order.append(pool.pop()[1])
    return order, first


# ------------------------------------------------------------------- text ----
def abbr(b, tid):
    return b["teams"].get(tid, {}).get("abbr", str(tid))


def team_name(b, tid):
    t = b["teams"].get(tid, {})
    return f"{t.get('city', '')} {t.get('name', '')}".strip() or str(tid)


def pick_label(b, pick):
    ds, rd, orig = pick
    return f"{ds} R{rd} ({abbr(b, orig)})"


def asset_label(b, x):
    if x["type"] == "PICK":
        return pick_label(b, x["pick"])
    p = b["players"].get(x["player_id"]) or {}
    return f"{p.get('pos', '?')} {p.get('name', x['player_id'])} {p.get('ovr', '')}".strip()


def steps_text(b, deal):
    """The steps JR follows in Madden for an approved proposal (§2.7)."""
    a, bt = deal["a"], deal["b"]
    ua = b["gm"].get(a, {}).get("user_controlled")
    ub = b["gm"].get(bt, {}).get("user_controlled")
    send = [asset_label(b, x) for x in deal["assets"] if x["from"] == a]
    get = [asset_label(b, x) for x in deal["assets"] if x["from"] == bt]
    s1 = (f"Options > User Teams: you already control the {team_name(b, a)}." if ua else
          f"Options > User Teams: switch the {team_name(b, a)} to user control.")
    rel = (deal.get("legality") or {}).get("roster", {}).get("release") or {}
    pre = [f"The {next((team_name(b, t) for t in (a, bt) if abbr(b, t) == ab), ab)} are at the roster max: release "
           f"{nm} first." for ab, nm in rel.items()]
    steps = pre + [s1,
             f"Trade with the {team_name(b, bt)}. Send: {', '.join(send)}. Receive: {', '.join(get)}.",
             f"Submit the offer, then switch to the {team_name(b, bt)} to accept it" +
             ("." if ub else " (switch them to user control for this, or turn CPU trades on just for this trade)."),
             "If Madden refuses, click Couldn't make it.",
             "Switch any team you switched back to CPU (and CPU trades back off).",
             "Click Made it."]
    return steps


def template_rationale(b, deal):
    """Headline and each side's two sentences, from the deal's facts only."""
    from engines.gm_rationale import template
    return template(fact_sheet(b, deal))


def fact_sheet(b, deal):
    from engines.gm_rationale import build_fact_sheet
    return build_fact_sheet(b, deal)


# ------------------------------------------------------------------- store ----
def store(cur, b, deal, valuer, rationale, flags=(), origin="ENGINE", status="PROPOSED", trigger=None,
          executed_as=None):
    """Insert the proposal and its assets. Returns the id (None when the deal_hash exists)."""
    season, week, window = b["season"], b["week"], b["window"]
    caps = cap_effects(deal, b)
    rost = roster_after(deal, b)
    da, db, la, lb = deltas(deal, valuer) if valuer else (None, None, None, None)
    a, bt = deal["a"], deal["b"]
    h = deal.get("hash") or deal_hash(a, bt, deal["assets"])
    rumor = random.Random(f"rumor:{season}:{h}").random() < RUMOR_SHARE
    cur.execute("""INSERT INTO gm_trade_proposals (season, week, trade_window, trigger_kind, origin, expires_week,
                       team_a_id, team_b_id, value_a, value_b, league_value_a, league_value_b,
                       cap_space_before_a, cap_space_before_b, cap_space_after_a, cap_space_after_b,
                       dead_money_a, dead_money_b, roster_after_a, roster_after_b, cap_derived_a, cap_derived_b,
                       legality, rationale_a, rationale_b, headline, rationale_source, status, rumor_ok, flags,
                       deal_hash, executed_as, executed_at)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                           %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, CASE WHEN %s = 'EXECUTED' THEN now() END)
                   ON CONFLICT (season, deal_hash) DO NOTHING RETURNING id""",
                (season, week, window, trigger or deal.get("trigger", "NEED"), origin, week, a, bt, da, db, la, lb,
                 caps[a]["before"], caps[bt]["before"], caps[a]["after"], caps[bt]["after"], caps[a]["dead"],
                 caps[bt]["dead"], rost[a], rost[bt], caps[a]["derived"], caps[bt]["derived"],
                 json.dumps(deal.get("legality") or {}), rationale.get("rationale_a"), rationale.get("rationale_b"),
                 rationale.get("headline"), rationale.get("source", "TEMPLATE"), status, rumor, list(flags), h,
                 executed_as, status))
    row = cur.fetchone()
    if not row:
        return None
    pid = row[0]
    for x in deal["assets"]:
        p = b["players"].get(x.get("player_id")) if x["type"] == "PLAYER" else None
        pick = x.get("pick") or (None, None, None)
        cur.execute("""INSERT INTO gm_trade_assets (proposal_id, from_team_id, to_team_id, asset_type, player_id,
                           contract_id, pick_draft_season, pick_round, pick_original_team_id, cap_hit_now, value_from,
                           value_to, value_league)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                    (pid, x["from"], x["to"], x["type"], x.get("player_id"),
                     ((p or {}).get("contract") or {}).get("contract_id"), pick[0], pick[1], pick[2],
                     cap_hit_now(p, b["value_season"]) if p else None,
                     valuer.value(x, x["from"]) if valuer else None, valuer.value(x, x["to"]) if valuer else None,
                     valuer.league(x) if valuer else None))
    if status == "APPROVED":          # a pending approval reserves cap for the rest of the stage (M-4705 F4)
        b.setdefault("open", []).append(dict(id=pid, status=status, trade_window=window, team_a_id=a,
                                             team_b_id=bt, assets=list(deal["assets"])))
        refresh_reservations(b)
    return pid


def set_status(cur, pid, status, reason=None):
    cur.execute("UPDATE gm_trade_proposals SET status = %s, status_reason = %s WHERE id = %s", (status, reason, pid))


# --------------------------------------------------------------------- run ----
def request_shopping(b, request_signals):
    """{team_id: {player_id: request_id}} from the trade-requests plan's GM signals (PERSONALITY_ACTIVATION_PLAN.md
    §2.4): actionable signals for players still on the requesting team, never for a user-controlled team (JR's
    teams get the inbox card only). A signal needs `player_id` (the caller maps the persona to the player)."""
    out = {}
    for sig in request_signals or ():
        tid, pid = sig.get("team_id"), sig.get("player_id")
        if not sig.get("actionable") or sig.get("status") != "ACTIVE" or tid is None or pid is None:
            continue
        gm = b["gm"].get(tid)
        if gm is None or gm.get("user_controlled") or pid not in b["roster"].get(tid, []):
            continue
        out.setdefault(tid, {})[pid] = sig.get("request_id")
    return out


def request_deals(b, valuer, seller, requested):
    """Deals that shop the seller's requesting players (a request is a reason to listen to offers, not a discount):
    teams whose public need makes the player worth more to them than he costs the seller, through the usual
    packages, legality and acceptance. Unilateral: no other team's private valuation is read."""
    deals, scored = [], []
    season = b["value_season"]
    for pid in sorted(requested):
        if not free_player(b, pid):
            continue
        p = b["players"][pid]
        weight = persona_target_weight(b, seller, p, season, "SELL")
        for buyer in b["teams"]:
            if buyer == seller or not eligible_team(b, buyer):
                continue
            x = {"type": "PLAYER", "player_id": pid, "from": seller, "to": buyer}
            gain = (public_buyer_value(b, valuer, x, buyer)
                    - (valuer.value(x, seller) + valuer.dead(x, seller) + valuer.rival(x, seller, buyer)))
            if gain > 0:
                scored.append((gain * weight, buyer, x))
    scored.sort(key=lambda s: (-s[0], s[1], s[2]["player_id"]))
    for _, buyer, x in scored[:TOP_TARGETS]:
        for d in packages(b, valuer, buyer, seller, [x], "SELL", initiator=seller):
            d["a"], d["b"] = seller, buyer             # the seller initiated
            d["request_id"] = requested[x["player_id"]]
            deals.append(d)
    return deals


def run_week(cur, season, week, dry_run=False, replace=False, llm=None, log=print, window=None, stage=None,
             request_signals=None, talk_llm=None, pass_no=1):
    """One engine run. Returns a report dict; in a dry run nothing is written (the caller rolls back too). In the
    offseason (week 24) `stage` is the offseason stage 1-5 (OFFSEASON_STAGES; default 1), and `pass_no` is which of
    the stage's `OFFSEASON_PASSES` runs this is (default 1; it only changes the seeded order and the pass's share of
    the stage's pacing). request_signals: the
    trade-requests plan's GM signals (optional; None = today's search exactly): each requesting CPU team also shops
    its requesting player at his normal valuation (request_shopping / request_deals), flagged trade_request:<id>.
    Picks with no user-controlled team on either side are collected and handed to gm_talks.run_talks (which resumes
    carried OPEN kind='CPU' talks first); talk_llm writes the GMs' words (None: templates). `rep["talks"]` is that
    run's report. An advisory pick (a user team on one side) is stored PROPOSED as before."""
    from engines import gm_direction
    window = window or window_for(week)
    if window == "OFFSEASON":
        stage = stage or 1
    rep = {"season": season, "week": week, "window": window, "expired": [], "proposals": [], "budget": None,
           "triggers": {}, "rechecked": [], "talks": {}}
    if window is None:
        log(f"trade window closed (week {week}, deadline {TRADE_DEADLINE_WEEK})")
        if not dry_run:
            for pid, why in expire_stale(read_proposals(cur, season, ("PROPOSED", "APPROVED")), week):
                set_status(cur, pid, "EXPIRED", why)
                rep["expired"].append((pid, why))
            from engines import gm_talks
            gm_talks.stall_orphan_talks(cur, {"season": season}, window=None, log=log)
        return rep
    if replace and not dry_run:
        cur.execute("""DELETE FROM gm_trade_proposals WHERE season = %s AND week = %s AND origin = 'ENGINE'
                       AND status = 'PROPOSED' AND trade_window = %s
                       AND (%s::text IS NULL OR %s = ANY(flags))""",
                    (season, week, window, None if stage is None else f"stage:{stage}",
                     None if stage is None else f"stage:{stage}"))
        log(f"replaced: {cur.rowcount} of this week's PROPOSED proposals removed")
    # 1. expire stale
    open_props = read_proposals(cur, season, ("PROPOSED", "APPROVED"))
    for pid, why in expire_stale(open_props, week, window, stage):
        rep["expired"].append((pid, why))
        if not dry_run:
            set_status(cur, pid, "EXPIRED", why)
    # 2. direction + needs (written unless dry run; the books read what the run computed)
    dir_week = week if window == "IN_SEASON" else 24
    rows = gm_direction.compute(gm_direction.read_league(cur, season, min(dir_week, 23)), dir_week)
    if not dry_run:
        gm_direction.write(cur, season, dir_week, rows)
    b = read_books(cur, season, week, window, stage)
    for tid, r in rows.items():                          # a dry run never wrote them: use them in memory
        ts = b["ts"].setdefault(tid, {})
        ts.update(direction=r["direction"], needs=r["needs"], surplus=r["surplus"], proj_wins=r["inputs"]["proj_wins"],
                  direction_score=r["D"])
    expired_ids = {pid for pid, _ in rep["expired"]}
    b["open"] = [p for p in b["open"] if p["id"] not in expired_ids]
    b = finish_books(b)
    fits = tv.fits_from_db(cur, season)
    b["fits"] = fits                                 # persona_target_weight's CAP_MIND market worth
    valuer = Valuer(b, fits)
    # re-check what's still open
    rep["rechecked"] = recheck_open(cur, b, dry_run, valuer=valuer)
    if b.get("tuning"):
        # a re-check-expired deal gives its bookings and its cap reservation back before the search (M-4705 F4,
        # audit-cp M-4725 case 2); the live path keeps the parent's bookkeeping exactly (the digests pin it)
        gone = {pid for pid, _ in rep["rechecked"]}
        b["open"] = [p for p in b["open"] if p["id"] not in gone]
        b["booked_players"] = {a["player_id"] for p in b["open"] for a in p["assets"] if a["type"] == "PLAYER"}
        b["booked_picks"] = {tuple(a["pick"]) for p in b["open"] for a in p["assets"] if a["type"] == "PICK"}
        refresh_reservations(b)
    # 3. injury triggers
    trig = injury_triggers(b)
    rep["triggers"] = trig
    for tid, u in trig.items():
        b["ts"].setdefault(tid, {})["urgent_need"] = u
        b["ctx"][tid]["urgent_need"] = u
        if not dry_run:
            cur.execute("UPDATE gm_team_seasons SET urgent_need = %s WHERE team_id = %s AND season = %s",
                        (json.dumps(u) if u else None, tid, season))
    # 4. budget
    open_count = len(b["open"]) - (0 if b.get("tuning") else len(rep["rechecked"]))
    tuning = is_tuning_cur(cur)
    b["tuning"] = tuning          # the construction's dispatch gate, read at call time (M-4666 Q1)
    bud, open_cap = run_budget(cur, season, week, window, stage, b["executed"], b["decided"], open_count,
                               first_week=b["first_week"], pass_no=pass_no, tuning=tuning)
    if window != "IN_SEASON":
        bud["stage"] = f"{stage} {OFFSEASON_STAGES[stage - 1]}"
    # The live path (in season, and the parent's offseason) subtracts what this week/stage already made, so a
    # rerun opens only the remainder; a tuning database paces per pass instead and filters repeats by deal_hash
    # (F1/F4).
    n = new_proposals(bud["n"], b["made_this_week"], window, tuning)
    seed_salt = "" if window == "IN_SEASON" or pass_no == 1 else f":pass{pass_no}"
    rng = random.Random(f"{season}:{week}:{window}:search{seed_salt}")
    order, urgent_first = initiator_order(b, rng)
    if n == 0 and urgent_first and rng.random() < INJURY_EXTRA_P and open_count < open_cap:
        n, bud["injury_extra"] = 1, True
    caps = {"new": max_new(week) if window == "IN_SEASON" else offseason_caps(tuning)[0],
            "open": IN_SEASON_MAX_OPEN if window == "IN_SEASON" else open_cap}
    rep["budget"] = dict(bud, new=n, made_before=b["made_this_week"], tuning=tuning, caps=caps)
    log(f"budget: target {bud['target']} executed {bud['executed']} e_w {bud['e_w']} p_exec {bud['p_exec']} "
        f"-> {n} new (open {open_count}, cap {caps['new']}/pass, {caps['open']} open, tuning {tuning})")
    # 5-8. search, legality, acceptance, choice
    from engines import gm_talks
    # 9a. resume the carried CPU talks first (P1-17): their teams are already negotiating, so they cannot open a
    # second deal this week and the search below must not offer them one.
    talk_rng = random.Random(f"{season}:{week}:{window}:talks{seed_salt}")
    resumed = gm_talks.resume_talks(cur, b, valuer, talk_rng, talk_llm, log)
    used = set(resumed.get("teams") or ())
    if resumed["agreed"] or resumed["stalled"]:
        # a carried blockbuster that agreed (or stalled) is stored with its shape flag: count it against the cap
        cur.execute("""SELECT count(*) FROM gm_trade_proposals WHERE season = %s AND 'shape:BLOCKBUSTER' = ANY(flags)
                       AND (status IN ('PROPOSED', 'APPROVED', 'EXECUTED'))""", (season,))
        b["blockbusters"] = cur.fetchone()[0]
    collected = []                                       # CPU-to-CPU picks: gm_talks decides them after the search
    picked = 0                                           # every pick counts against the budget, stored or not
    requests = request_shopping(b, request_signals)
    rep["requests"] = {tid: sorted(p) for tid, p in requests.items()}
    for tid in order:
        if picked >= n:
            break
        if tid in used:
            continue
        ctx = b["ctx"][tid]
        u = ctx.get("urgent_need")
        shaped = window == "IN_SEASON"
        buy = shaped_buy_deals if shaped else buy_deals
        if tid in urgent_first and u:
            deals = buy(b, valuer, tid, [u["group"]], "INJURY")
        elif (is_seller(b, tid) if shaped else ctx["direction"] == "REBUILD") and rng.random() < 0.5:
            deals = (shaped_sell_deals if shaped else sell_deals)(b, valuer, tid)
        else:
            deals = buy(b, valuer, tid)
        if tid in requests:
            deals = deals + request_deals(b, valuer, tid, requests[tid])
        deals = [d for d in deals if d["b"] not in used and d["a"] not in used]
        cands = evaluate_initiator(deals, b, valuer)
        persona = b["gm"].get(tid) or {}
        pick = (choose_shaped_opening(cands, persona, rng, urgent=bool(u)) if shaped
                else choose_opening(cands, persona, rng, urgent=bool(u)))
        if not pick:
            continue
        picked += 1
        used.update((pick["a"], pick["b"]))
        carried, caps = proposal_flags(b, pick, window, stage)   # stored-path flags minus advisory: and LLM flags
        if pick.get("shape"):                                    # the blockbuster cap holds across the whole run,
            b["blockbusters"] = b.get("blockbusters", 0) + (pick["shape"] == "BLOCKBUSTER")   # talks included
        if cpu_deal(b, pick):                            # no user team: a talk decides it, nothing stored here
            pick["flags"] = list(carried)
            b["hashes"].add(pick["hash"])
            collected.append(pick)
            log(f"  {abbr(b, pick['a'])} <-> {abbr(b, pick['b'])}: both GMs are CPU; the talk decides it")
            continue
        flags = [f"advisory:{abbr(b, t)}" for t in (pick["a"], pick["b"]) if b["gm"].get(t, {}).get("user_controlled")]
        flags += carried
        rat = rationale_for(b, pick, llm)
        flags += llm_flags(rat)
        pid = None if dry_run else store(cur, b, pick, valuer, rat, flags)
        for x in pick["assets"]:                          # booked for the rest of this run
            if x["type"] == "PLAYER":
                b["booked_players"].add(x["player_id"])
            else:
                b["booked_picks"].add(tuple(x["pick"]))
        b["hashes"].add(pick["hash"])
        rep["proposals"].append({"id": pid, "deal": pick, "rationale": rat, "flags": flags,
                                 "steps": steps_text(b, pick), "caps": caps})
        print_proposal(b, pick, rat, caps, flags, log)
    # 9b. the collected CPU picks become new talks (the carried ones were resumed before the search). A dry run
    # writes into the caller's transaction, which the caller rolls back (nothing is committed).
    talks = gm_talks.run_talks(cur, b, valuer, collected, talk_rng, talk_llm, log)
    used.update(talks.get("teams") or ())
    rep["talks"] = {"talks": resumed["talks"] + talks["talks"], "agreed": resumed["agreed"] + talks["agreed"],
                    "stalled": resumed["stalled"] + talks["stalled"],
                    "teams": set(resumed["teams"]) | set(talks["teams"])}
    if window == "OFFSEASON" and not dry_run:
        write_stage(cur, season, stage, picked)
    rep["books"] = b
    return rep


def draft_day_p(season, executed, decided, open_count, tuning=False):
    """Chance that a Round 1 pick on the clock draws a trade-up proposal: DRAFT_DAY_SHARE of the draft stage's
    expected trades over the 32 picks, divided by the approval rate, capped at 0.5. `tuning` picks the target it
    paces against (the tuned band on a tuning database, the live 15-20 otherwise)."""
    bud = offseason_budget(season, DRAFT_STAGE, executed, decided, open_count, tuning=tuning)
    pe = bud["p_exec"] or 1
    return min(DRAFT_DAY_MAX_P, DRAFT_DAY_SHARE * bud["e_w"] / (pe * DRAFT_DAY_PICKS))


def draft_day_status(b, deal, auto_approve_cpu=False):
    """`(status, flags)` a draft-day proposal is stored with (M-4474 item 7, JR 2026-12-11).

    The live draft room is JR's: a deal with a user-controlled team on either side, or every deal when
    the tuning switch is off, is stored PROPOSED for him to confirm. A tuning league has no JR, and
    the engine's own rule for a deal with no user-controlled team on either side is that it is a
    CPU-to-CPU agreement — `cpu_deal` — so the tuning walk stores it APPROVED with `auto_approved`
    (the flag the league office's `step_engine_trades` writes and `decision_compare.trade_counts`
    counts in A4.offseason)."""
    if auto_approve_cpu and cpu_deal(b, deal):
        return "APPROVED", ["auto_approved", "tuning:draft-day"]
    return "PROPOSED", []


def run_draft_day(cur, season, pick, dry_run=False, llm=None, log=print, premiums=None,
                  auto_approve_cpu=False):
    """Draft-day trades (step 4 calls this for each of the first 32 picks, live): the pick on the clock may draw
    one pick-for-pick trade-up proposal from a team that values it more than its owner does. pick: {draft_season,
    round, original_team_id, overall_pick}. Earlier picks' open draft-day proposals expire. premiums: {buyer team_id:
    multiplier} from step 4's team boards (the buyer's grade for the best player left vs the slot); a team missing
    from it, or premiums=None, uses the flat DRAFT_DAY_PREMIUM. Returns a report.

    `auto_approve_cpu` is the tuning walk's switch (M-4474 item 7, JR 2026-12-11): a tuning league has no JR to
    confirm a proposal in the draft room, so a deal with **no user-controlled team on either side** follows the
    engine's own CPU rule (`cpu_deal`) and is stored APPROVED with `auto_approved`, exactly as an offseason
    CPU-to-CPU talk is. It is off by default, so the live draft room's advisory PROPOSED proposals are unchanged.
    """
    overall = pick["overall_pick"]
    rep = {"season": season, "pick": overall, "expired": [], "proposals": [], "p": None}
    open_props = read_proposals(cur, season, ("PROPOSED", "APPROVED"))
    if auto_approve_cpu:
        # A tuning walk runs the whole Round 1 at one stop: its own auto-approved proposals are this
        # write's deals (the league office executes them in the same ingest), so a later pick must not
        # expire them the way a later pick retires a proposal JR never answered.
        open_props = [p for p in open_props if "auto_approved" not in (p.get("flags") or [])]
    for pid, why in expire_stale(open_props, OFFSEASON_WEEK, "DRAFT_DAY", pick=overall):
        rep["expired"].append((pid, why))
        if not dry_run:
            set_status(cur, pid, "EXPIRED", why)
    if overall > DRAFT_DAY_PICKS:
        return rep
    b = read_books(cur, season, OFFSEASON_WEEK, "DRAFT_DAY")
    expired = {pid for pid, _ in rep["expired"]}
    b["open"] = [p for p in b["open"] if p["id"] not in expired]
    b = finish_books(b)
    key = (pick["draft_season"], pick["round"], pick["original_team_id"])
    owner = b["picks"].get(key)
    if owner is None or not eligible_team(b, owner):
        return rep
    b["slots"][pick["original_team_id"]] = overall - (pick["round"] - 1) * 32   # the real slot, not a projection
    b["on_clock"] = (key, owner)
    if premiums:
        b["draft_premiums"] = premiums
    tuning = is_tuning_cur(cur)
    p = draft_day_p(season, b["executed"], b["decided"], len(b["open"]), tuning=tuning)
    rep["p"] = round(p, 3)
    rng = random.Random(f"{season}:draft:{overall}")
    if rng.random() >= p or len(b["open"]) >= offseason_caps(tuning)[1]:
        return rep
    valuer = Valuer(b, tv.fits_from_db(cur, season))
    core = {"type": "PICK", "pick": key, "from": owner}
    deals = []
    for buyer in b["teams"]:
        if buyer == owner or not eligible_team(b, buyer):
            continue
        x = dict(core, to=buyer)
        if valuer.value(x, buyer) <= valuer.value(x, owner):
            continue
        deals += [d for d in packages(b, valuer, buyer, owner, [x], "DRAFT", extras=False)
                  if all(a["type"] == "PICK" for a in d["assets"])]
    cands = evaluate(deals, b, valuer)
    best = choose(cands, rng)
    if not best:
        return rep
    flags = [f"pick:{overall}"] + [f"advisory:{abbr(b, t)}" for t in (best["a"], best["b"])
                                   if b["gm"].get(t, {}).get("user_controlled")]
    status, extra = draft_day_status(b, best, auto_approve_cpu)
    flags += extra
    rat = rationale_for(b, best, llm)
    flags += llm_flags(rat)
    pid = None if dry_run else store(cur, b, best, valuer, rat, flags, trigger="DRAFT", status=status)
    rep["proposals"].append({"id": pid, "deal": best, "rationale": rat, "flags": flags, "steps": steps_text(b, best)})
    print_proposal(b, best, rat, cap_effects(best, b), flags, log)
    return rep


def round_pace(cur):
    """(executed, decided) over every Rounds 2-7 draft-day proposal so far: JR's approval rate for p_exec."""
    cur.execute("""SELECT count(*) FILTER (WHERE status = 'EXECUTED'),
                          count(*) FILTER (WHERE status IN ('EXECUTED', 'REJECTED'))
                   FROM gm_trade_proposals WHERE trade_window = 'DRAFT_DAY'
                     AND EXISTS (SELECT 1 FROM unnest(flags) f WHERE f LIKE 'round:%%')""")
    ex, dec = cur.fetchone()
    return ex or 0, dec or 0


def round_proposal_count(season, round_no, executed, decided):
    """How many proposals a round draws: Poisson(ROUND_TRADE_TARGET / p_exec), at most ROUND_MAX_PROPOSALS,
    seeded per (season, round) so a re-run proposes the same number."""
    pe = p_exec(executed, decided) or 1
    rng = random.Random(f"{season}:draft-round:{round_no}:n")
    return min(ROUND_MAX_PROPOSALS, poisson(rng, ROUND_TRADE_TARGET / pe))


def round_payment_ok(key, draft_season, round_no):
    """A pick a round trade may pay with: this draft's Round round_no or later, or next year's from
    NEXT_YEAR_MIN_ROUND."""
    ds, rd, _ = key
    return (ds == draft_season and rd >= round_no) or (ds == draft_season + 1 and rd >= NEXT_YEAR_MIN_ROUND)


def round_deals(b, valuer, cand, draft_season, round_no):
    """Pick-for-pick packages for one candidate {move, buyer, seller, seller_pick, buyer_pick}: the seller's pick
    for 1-3 of the buyer's payable picks (a trade-down always takes the buyer's pick in this round back). The
    initiator is team a: the buyer on a trade-up, the seller on a trade-down."""
    buyer, seller = cand["buyer"], cand["seller"]
    core = {"type": "PICK", "pick": cand["seller_pick"], "from": seller, "to": buyer}
    give = [{"type": "PICK", "pick": k, "from": buyer, "to": seller} for k, o in b["picks"].items()
            if o == buyer and k not in b["booked_picks"] and k != cand["seller_pick"]
            and round_payment_ok(k, draft_season, round_no)]
    must = [x for x in give if x["pick"] == cand.get("buyer_pick")] if cand["move"] == "DOWN" else []
    if cand["move"] == "DOWN" and not must:
        return []
    rest = sorted((x for x in give if x not in must), key=lambda x: -valuer.value(x, seller))[:TOP_CANDIDATES]
    a, bt = (buyer, seller) if cand["move"] == "UP" else (seller, buyer)
    deals = []
    for k in range(0 if must else 1, MAX_ASSETS + 1 - len(must)):
        for g in itertools.combinations(rest, k):
            deals.append({"a": a, "b": bt, "assets": [core] + must + list(g), "trigger": "DRAFT",
                          "draft_move": cand["move"], "draft_round": round_no})
    return deals


def run_draft_round(cur, season, draft_season, round_no, candidates, slots, dry_run=False, llm=None, log=print,
                    class_names=()):
    """Draft-day trades at the start of Round round_no (2-7; 06 plan): open proposals from earlier rounds expire,
    then up to round_proposal_count candidates (draft_room.round_candidates: {move UP | DOWN, buyer, seller,
    seller_pick, buyer_pick, overall, premium}, best first) each draw at most one pick-for-pick proposal, every
    team in at most one. slots: {original_team_id: slot in the round}, the real order. class_names: the class's
    prospect names, which no rationale may use. Proposals are flagged round:<n>, pick:<overall>, move:<UP|DOWN> and
    kept out of the offseason budget (counts_for_pacing false). Returns a report."""
    rep = {"season": season, "round": round_no, "expired": [], "proposals": [], "n": 0}
    for pid, why in expire_stale(read_proposals(cur, season, ("PROPOSED", "APPROVED")), OFFSEASON_WEEK, "DRAFT_DAY",
                                 round_no=round_no):
        rep["expired"].append((pid, why))
        if not dry_run:
            set_status(cur, pid, "EXPIRED", why)
    b = read_books(cur, season, OFFSEASON_WEEK, "DRAFT_DAY")
    expired = {pid for pid, _ in rep["expired"]}
    b["open"] = [p for p in b["open"] if p["id"] not in expired]
    b["picks"] = {k: o for k, o in b["picks"].items() if not (k[0] == draft_season and k[1] < round_no)}  # made
    b = finish_books(b)
    b["slots"].update(slots)
    if llm is not None:
        from engines.gm_rationale import league_names
        b["league_names"] = league_names(b)
        b["league_names"]["players"] |= {str(n).upper() for n in class_names if n}
    rep["n"] = n = round_proposal_count(season, round_no, *round_pace(cur))
    rng = random.Random(f"{season}:draft-round:{round_no}")
    fits = tv.fits_from_db(cur, season)
    busy = set()
    for cand in candidates:
        if len(rep["proposals"]) >= n:
            break
        buyer, seller = cand["buyer"], cand["seller"]
        if buyer == seller or busy & {buyer, seller} or not (eligible_team(b, buyer) and eligible_team(b, seller)):
            continue
        if b["picks"].get(tuple(cand["seller_pick"])) != seller or tuple(cand["seller_pick"]) in b["booked_picks"]:
            continue
        b["on_clock"] = (tuple(cand["seller_pick"]), seller)
        # a candidate's target won't last to its own pick, so it covets this one at least ROUND_PREMIUM_FLOOR (the
        # boards hold each team's top 100 only, and run dry after Round 2)
        b["draft_premiums"] = {buyer: max(cand.get("premium") or 0, ROUND_PREMIUM_FLOOR)}
        valuer = Valuer(b, fits)
        core = {"type": "PICK", "pick": tuple(cand["seller_pick"]), "from": seller}
        b["theta_round"] = ROUND_THETA_SHARE * valuer.league(core)
        if valuer.value(dict(core, to=buyer), buyer) <= valuer.value(dict(core, to=seller), seller):
            continue
        best = choose(evaluate(round_deals(b, valuer, dict(cand, seller_pick=tuple(cand["seller_pick"])),
                                           draft_season, round_no), b, valuer), rng)
        if not best:
            continue
        flags = [f"round:{round_no}", f"pick:{cand['overall']}", f"move:{cand['move']}"] + [
            f"advisory:{abbr(b, t)}" for t in (best["a"], best["b"]) if b["gm"].get(t, {}).get("user_controlled")]
        rat = rationale_for(b, best, llm)
        flags += llm_flags(rat)
        pid = None
        if not dry_run:
            pid = store(cur, b, best, valuer, rat, flags, trigger="DRAFT")
            if pid is not None:
                cur.execute("UPDATE gm_trade_proposals SET counts_for_pacing = false WHERE id = %s", (pid,))
        busy |= {buyer, seller}
        b["booked_picks"] |= {tuple(x["pick"]) for x in best["assets"]}
        b["hashes"].add(best["hash"])
        rep["proposals"].append({"id": pid, "deal": best, "rationale": rat, "flags": flags,
                                 "steps": steps_text(b, best)})
        print_proposal(b, best, rat, cap_effects(best, b), flags, log)
    b.pop("theta_round", None)
    return rep


def rewrite_rationale(cur, proposal_id, llm, log=print):
    """Write a stored proposal's headline and rationale again from its current fact sheet (the deal never
    changes). Replaces any old llm_rejected flags. Returns the new rationale dict."""
    cur.execute("SELECT season FROM gm_trade_proposals WHERE id = %s", (proposal_id,))
    row = cur.fetchone()
    if not row:
        raise SystemExit(f"no proposal {proposal_id}")
    p = read_proposals(cur, row[0], ids=[proposal_id])[0]
    b = read_books(cur, p["season"], p["week"], p["trade_window"])
    missing = [x["player_id"] for x in p["assets"] if x["type"] == "PLAYER" and x["player_id"] not in b["players"]]
    if missing:
        raise SystemExit(f"proposal {proposal_id}: players no longer on a roster: {missing}")
    deal = {"a": p["team_a_id"], "b": p["team_b_id"], "assets": p["assets"], "trigger": p["trigger_kind"]}
    rat = rationale_for(b, deal, llm)
    flags = [f for f in (p["flags"] or []) if not f.startswith("llm_rejected:")] + llm_flags(rat)
    cur.execute("""UPDATE gm_trade_proposals SET headline = %s, rationale_a = %s, rationale_b = %s,
                       rationale_source = %s, flags = %s WHERE id = %s""",
                (rat["headline"], rat["rationale_a"], rat["rationale_b"], rat.get("source", "TEMPLATE"), flags,
                 proposal_id))
    log(f"#{proposal_id} [{rat.get('source')}] {rat['headline']}\n  A: {rat['rationale_a']}\n  B: {rat['rationale_b']}"
        + (f"\n  rejected: {rat['rejected']}" if rat.get("rejected") else ""))
    return rat


def llm_flags(rat):
    """Why the LLM's rationale was thrown out (flag 'llm_rejected:<reason>'), so a too-strict check shows."""
    return [f"llm_rejected:{r}"[:120] for r in rat.get("rejected") or []]


def find_packages(b, valuer, player_id, buyers=None, per_team=3):
    """The trade finder (#debug, read-only): every package the engine's rules can build for one player from each
    other team (in season the RENTAL / SWAP / BLOCKBUSTER shapes, otherwise the open search), each judged like an
    engine proposal (both GMs' acceptance, every legality check). The engine's search filters (sellers losing or
    REBUILD, buyers not selling, need groups) don't apply here; they come back as notes. Returns
    {player, seller, window, notes, teams: [{team_id, viable: [deal...], best_miss, misses {reason: n}, notes}]},
    teams with viable deals first."""
    p = b["players"].get(player_id)
    if p is None:
        return {"error": f"player {player_id} isn't on a roster this season"}
    seller = p["team_id"]
    in_season = b["window"] == "IN_SEASON"
    notes = []
    ok, why = tv.tradeable(p, b["injured"], b["acquired"], b["value_season"], in_season)
    if not ok:
        notes.append(f"not tradeable: {why}")
    if player_id in b["booked_players"]:
        notes.append("already in an open proposal")
    if in_season and not is_seller(b, seller):
        notes.append(f"the {team_name(b, seller)} aren't sellers (winning record, not REBUILD): the engine wouldn't "
                     "shop him in season")
    if in_season and p["group"] == "QB" and player_id in b["ctx"][seller]["starter_ids"]:
        notes.append("a starting QB: the engine never targets one in season")
    out = []
    for buyer in b["teams"]:
        if buyer == seller or (buyers and buyer not in buyers):
            continue
        x = {"type": "PLAYER", "player_id": player_id, "from": seller, "to": buyer}
        if in_season:
            # The same call the weekly search makes (shaped_buy_deals / shaped_sell_deals): a taxed pair's seller
            # may ask a round earlier, and a diagnostic that hid that package would not show the engine's deals.
            deals = rental_packages(b, buyer, seller, x, True) + swap_packages(b, valuer, buyer, seller, x)
            if (p["ovr"] or 0) >= BLOCKBUSTER_OVR:
                deals += blockbuster_packages(b, buyer, seller, x)
        else:
            deals = [dict(d, shape=None) for d in packages(b, valuer, buyer, seller, [x], "FINDER")]
        viable, misses, best_miss = [], {}, None
        for d in deals:
            d = dict(d, a=buyer, b=seller)
            acc, da, db = accepts(d, valuer, b)
            checks = check_legality(d, b, valuer)
            failed = [k for k, c in checks.items() if not c["ok"]]
            if not acc:
                failed.append(f"{'buyer' if da < threshold(b['ctx'][buyer], False, b['window'], b.get('tuning')) else 'seller'} "
                              "declines")
            item = dict(d, da=da, db=db, joint=min(da, db), legality=checks, failed=failed,
                        shape=d.get("shape") or (classify_shape(d, b)[0] if in_season else None))
            if not failed:
                viable.append(item)
            else:
                for f in failed:
                    misses[f] = misses.get(f, 0) + 1
                if best_miss is None or item["joint"] > best_miss["joint"]:
                    best_miss = item
        viable.sort(key=lambda d: -d["joint"])
        tnotes = []
        if in_season and (is_seller(b, buyer) or b["ctx"][buyer]["direction"] == "REBUILD"):
            tnotes.append("selling this season: the engine wouldn't make them a buyer")
        out.append({"team_id": buyer, "viable": viable[:per_team], "n_viable": len(viable), "tried": len(deals),
                    "best_miss": None if viable else best_miss, "misses": misses, "notes": tnotes})
    out.sort(key=lambda t: (-(t["n_viable"] > 0), -(t["viable"][0]["joint"] if t["viable"] else
                                                   (t["best_miss"]["joint"] if t["best_miss"] else -1e12))))
    return {"player": p, "seller": seller, "window": b["window"], "notes": notes, "teams": out}


def recheck_open(cur, b, dry_run=False, log=None, valuer=None):
    """The weekly re-check of open (PROPOSED / APPROVED) proposals: any that fails a check now (the deadline aside)
    is EXPIRED with the failed checks as its status_reason; with a valuer, an ENGINE proposal no longer accepted is
    EXPIRED. A PROPOSED engine offer is the initiator's unilateral opening offer, so only the initiating GM (team a)
    must still stand behind it (UNILATERAL_TRADE_ENGINE_PLAN §2.4/D4); an APPROVED engine deal still needs both
    sides. Returns [(proposal_id, reason)].

    A DRAFT_DAY deal is not re-priced. It was accepted with the pick on the clock (`Valuer.value` multiplies it by
    the buyer's on-the-clock premium, which only `run_draft_day` sets), and the stage books that re-check it carry no
    clock, so re-pricing expired every approved draft-day deal before the league office could write it (M-4690 W1,
    HIGH). Legality and the rejected-player check still apply, and `stale_reason` still retires the deal once its
    pick is gone. The rule is not tuning-gated: the live draft room's proposals get the same protection.

    On a tuning offseason either party's bar carries the $2.5M slack a CPU GM may agree inside
    (`gm_talks.CPU_FLOOR_SLACK`, JR 2026-12-12, M-4692 ruling 2 / W7); a deal fallen more than $2.5M below the
    full bar still expires. Live and in-season re-check the full bar exactly, so their digests are unchanged.

    A negotiated deal (flag `talks:<id>`) is never retired on fairness: the counter paths leave the fairness band
    out on purpose and JR ruled that a counter-executed deal outside the band is legitimate (M-4692 ruling 3).
    The re-check passes no valuer to `check_legality`, so the band is simply not one of its gates; every other
    legality check still applies."""
    out = []
    window = b.get("window", "IN_SEASON")
    slack = 0
    if b.get("tuning") and window == "OFFSEASON":
        from engines import gm_talks
        slack = gm_talks.CPU_FLOOR_SLACK
    for p in list(b["open"]):
        deal = {"a": p["team_a_id"], "b": p["team_b_id"], "assets": p["assets"]}
        checks = check_legality(deal, b, None, ignore_booking={asset_key(x) for x in p["assets"]},
                                ignore_proposals={p["id"]})
        checks.pop("deadline", None)
        why = None
        rejected = rejected_players(deal, b) if p.get("origin", "ENGINE") == "ENGINE" else []
        if not legal(checks):
            why = "no longer legal: " + "; ".join(f"{k} {v['detail']}" for k, v in checks.items() if not v["ok"])
        elif rejected:
            why = f"rejected this week: {', '.join(rejected)} was in a proposal JR rejected"
        elif (valuer is not None and p.get("origin", "ENGINE") == "ENGINE"
              and p.get("trade_window", "IN_SEASON") != "DRAFT_DAY"):
            if p.get("status", "PROPOSED") == "PROPOSED":
                ok, da, db, _, _ = initiator_accepts(deal, valuer, b)
                if not ok:
                    why = (f"no longer accepted: {abbr(b, deal['a'])} surplus ${da / 1e6:+.2f}M "
                           "(below the GM's threshold)")
            else:
                ok, da, db = accepts(deal, valuer, b)
                if not ok:
                    who = [f"{abbr(b, t)} surplus ${d / 1e6:+.2f}M" for t, d in ((deal["a"], da), (deal["b"], db))
                           if d < threshold(b["ctx"][t], False, window, b.get("tuning")) - slack]
                    if who:         # a deal inside the tuning-offseason slack is kept (W7)
                        why = "no longer accepted: " + ", ".join(who) + " (below the GM's threshold)"
        if why:
            out.append((p["id"], why))
            if log:
                log(f"  #{p['id']} {why}")
            if not dry_run:
                set_status(cur, p["id"], "EXPIRED", why)
            # release this deal's reservation before the next one is tested (M-4735 T2): two approved deals that
            # no longer fit together must expire one, not both. Tuning only, and on a dry run too, so the report
            # matches a write.
            release_reservation(b, p["id"])
    return out


def rationale_for(b, deal, llm, timeout=None):
    from engines.gm_rationale import league_names, write_rationale
    if llm is not None and "league_names" not in b:
        b["league_names"] = league_names(b)
    return write_rationale(fact_sheet(b, deal), llm, b.get("league_names"), timeout=timeout)


def print_proposal(b, d, rat, caps, flags, log=print):
    log(f"\n  [{d.get('trigger')}] {abbr(b, d['a'])} <-> {abbr(b, d['b'])}: {rat.get('headline')}")
    for t in (d["a"], d["b"]):
        gets = [asset_label(b, x) for x in d["assets"] if x["to"] == t]
        c = caps[t]
        after = "?" if c["after"] is None else f"${c['after'] / 1e6:.2f}M"
        log(f"    {abbr(b, t)} gets {', '.join(gets)}; cap ${(c['before'] or 0) / 1e6:.2f}M -> {after}"
            f"{' (dead $%.2fM)' % (c['dead'] / 1e6) if c['dead'] else ''}")
    log(f"    surplus {abbr(b, d['a'])} ${d['da'] / 1e6:+.2f}M, {abbr(b, d['b'])} ${d['db'] / 1e6:+.2f}M; "
        f"{d['legality'].get('fairness', {}).get('detail', '')}")
    if flags:
        log(f"    flags: {', '.join(flags)}")
    log(f"    A: {rat.get('rationale_a')}")
    log(f"    B: {rat.get('rationale_b')}")
    if "auto_approved" in (flags or ()):
        # audit-cp M-4514 F2 NIT: a tuning CPU deal has no JR to press the console steps, and the
        # league office writes it in the same ingest, so the switch-to-user-control instructions are
        # wrong for it. The live draft room's PROPOSED proposals keep them.
        log("    auto-approved for the tuning league: the league office writes it, no console steps.")
        return
    for i, s in enumerate(steps_text(b, d), 1):
        log(f"    {i}. {s}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--season", type=int)
    ap.add_argument("--week", type=int)
    ap.add_argument("--dry-run", action="store_true", help="read-only: print the proposals, write nothing")
    ap.add_argument("--replace", action="store_true", help="remove this week's PROPOSED proposals first")
    ap.add_argument("--no-llm", action="store_true", help="policy and templates only (no model calls)")
    ap.add_argument("--stage", type=int, choices=range(1, len(OFFSEASON_STAGES) + 1),
                    help="offseason stage 1-5 (with --week 24): " + ", ".join(OFFSEASON_STAGES))
    ap.add_argument("--next-stage", action="store_true",
                    help="the offseason: run the stage after the last one run (stage 1 if none has)")
    ap.add_argument("--draft-pick", type=int, metavar="OVERALL",
                    help="draft day: the Round 1 pick on the clock (needs draft_picks.overall_pick set)")
    ap.add_argument("--rewrite-rationale", type=int, metavar="ID",
                    help="write proposal ID's headline and rationale again (Gemini, else the template)")
    ap.add_argument("--recheck-only", action="store_true",
                    help="only the weekly re-check of open proposals (illegal ones expire); nothing else is written")
    ap.add_argument("--simulate-season", action="store_true")
    ap.add_argument("--talk-stall", type=float, default=TALK_STALL,
                    help="share of CPU-to-CPU talks that break down (default %.2f, the measured 2036 weeks 4-8 "
                         "share; TUNING_LEDGER.md)" % TALK_STALL)
    ap.add_argument("--approval", type=float, default=0.6, help="kept for old callers; no CPU deal needs it")
    ap.add_argument("--seasons", type=int, default=2000)
    ap.add_argument("--first-week", type=int, default=1)
    ap.add_argument("--target", type=int, default=None,
                    help="in-season season target for --simulate-season (default: the live IN_SEASON_TARGET)")
    a = ap.parse_args(argv)
    if a.simulate_season:
        tgt = in_season_target(False) if a.target is None else a.target
        r = simulate_season(a.approval, a.seasons, a.first_week, detail=True, talk_stall=a.talk_stall, target=tgt)
        print(f"in-season target {tgt} (scaled {scaled_target(tgt, a.first_week):.1f} from "
              f"week {a.first_week}), talk stall {a.talk_stall:.2f}: mean executed {r['mean']:.2f} over "
              f"{a.seasons} seasons")
        print("  by week:  " + "  ".join(f"W{w} {v:.2f}" for w, v in r["by_week"].items()))
        print("  by shape: " + "  ".join(f"{k} {v:.2f}" for k, v in r["by_shape"].items()))
        return
    import psycopg
    from engines.gm_llm import flush, make_llm
    llm = None if (a.dry_run or a.no_llm or a.rewrite_rationale or a.recheck_only) else make_llm("gm_rationale")
    talk_llm = None                     # the CPU talks' words, made only for a week run (as weekly_capture does)
    dsn = os.environ.get("DATABASE_URL", "host=localhost dbname=madden user=postgres password=postgres")
    if a.recheck_only:
        with psycopg.connect(dsn) as conn:
            cur = conn.cursor()
            s, w, win = league_window(cur)
            season, week = a.season or s, a.week or w
            b = read_books(cur, season, week, win or "IN_SEASON")
            print(f"re-check: {len(b['open'])} open proposals (season {season}, week {week})")
            out = recheck_open(cur, b, a.dry_run, log=print, valuer=Valuer(b, tv.fits_from_db(cur, season)))
            print(f"{len(out)} expired (no longer legal or no longer accepted)")
            if a.dry_run:
                conn.rollback()
                print("dry run: nothing written")
            else:
                conn.commit()
        return
    if a.rewrite_rationale:
        llm = None if a.no_llm else make_llm("gm_rationale")
        with psycopg.connect(dsn) as conn:
            rewrite_rationale(conn.cursor(), a.rewrite_rationale, llm)
            if a.dry_run:
                conn.rollback()
                print("dry run: nothing written")
            else:
                conn.commit()
        flush(llm)
        return
    with psycopg.connect(dsn) as conn:
        cur = conn.cursor()
        s, w, win = league_window(cur)
        season, week = a.season or s, a.week or w
        stage = a.stage
        if a.next_stage:
            if (window_for(week) if a.week else win) != "OFFSEASON":
                raise SystemExit(f"--next-stage: the league isn't in the offseason (week {week})")
            stage = next_stage(read_stage(cur, season))
            if stage is None:
                raise SystemExit(f"--next-stage: all {len(OFFSEASON_STAGES)} offseason stages have run")
            print(f"offseason stage {stage}: {OFFSEASON_STAGES[stage - 1]}")
        elif stage is None and (window_for(week) if a.week else win) == "OFFSEASON":
            stage = read_stage(cur, season) or 1                 # re-run the current stage
        if a.draft_pick:
            cur.execute("""SELECT draft_season, round, original_team_id FROM draft_picks
                           WHERE draft_season = %s AND overall_pick = %s""", (season + 1, a.draft_pick))
            row = cur.fetchone()
            if not row:
                raise SystemExit(f"no draft_picks row with overall_pick {a.draft_pick} for {season + 1}")
            rep = run_draft_day(cur, season, {"draft_season": row[0], "round": row[1], "original_team_id": row[2],
                                              "overall_pick": a.draft_pick}, dry_run=a.dry_run, llm=llm)
            print(f"\npick {a.draft_pick}: p {rep['p']}, {len(rep['proposals'])} proposals, {len(rep['expired'])} expired")
        else:
            if not a.dry_run and not a.no_llm:
                talk_llm = make_llm("gm_talks")
            run_window = window_for(week) if a.week else win
            if run_window == "OFFSEASON" and stage is not None:
                # The manual path runs a stage's whole pass budget, as the league office's loop does (M-4656 N-1).
                reps = run_stage_passes(cur, season, stage, dry_run=a.dry_run, replace=a.replace, llm=llm,
                                        talk_llm=talk_llm)
                new = sum(len(r["proposals"]) for r in reps)
                expired = sum(len(r["expired"]) for r in reps)
                print(f"\noffseason stage {stage} ({OFFSEASON_STAGES[stage - 1]}): {new} proposals, {expired} expired "
                      f"over {len(reps)} pass{'es' if len(reps) != 1 else ''}")
            else:
                rep = run_week(cur, season, week, dry_run=a.dry_run, replace=a.replace, llm=llm, stage=stage,
                               talk_llm=talk_llm)
                print(f"\nweek {week}: {len(rep['proposals'])} proposals, {len(rep['expired'])} expired, "
                      f"{len(rep['rechecked'])} no longer legal")
        if a.dry_run:
            conn.rollback()
            print("dry run: nothing written")
        else:
            conn.commit()
    flush(llm)
    flush(talk_llm)


if __name__ == "__main__":
    main()
