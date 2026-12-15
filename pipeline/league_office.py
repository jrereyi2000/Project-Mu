"""
League office stage loop (docs/done/V2_CORE_BUILD_PLAN.md §2.6, U13; docs/done/LEAGUE_OFFICE_PLAN.md §3.3;
progression contract: docs/in_progress/PROGRESSION_PLAN.md §5.3a-§5.3b).

After JR advances Madden to a stage, saves and closes the franchise, the league office plans Project Mu's moves for that
stage, composes them with the progression engine's prepared document into ONE pipeline/save_reader/save_writer.mjs
edits document, writes it to a temp copy of the save, reads the copy back and only then replaces the save:

  python3 -m pipeline.league_office --snapshot captures/<run>/save.json --save <CAREER-file>
                                    [--stage auto|<STAGE>] [--wave N] [--seed S] [--dry-run] [--dsn ...]
                                    [--confirm-franchise-closed]
  python3 -m pipeline.league_office --recover <run_id> [--save <CAREER-file>] [--dsn ...]
  python3 -m pipeline.league_office setup --save <CAREER-file> --out <new-file> [--dsn ...]

Stages (detect_stage). Regular season and playoffs come from season.week_type. The offseason (season.stage OffSeason)
is Madden's 8 stops, one Advance each (docs/reference/MADDEN_OFFSEASON_WALKTHROUGH.md, an all-user manual franchise),
keyed on (week_index, CurrentOffseasonStage = season.offseason_stage):
  (0, 1) Staff          OFFSEASON_START       (1, 1) Re-sign     RESIGN
  (2, 1) FA prep        FREE_AGENCY wave 1    (3, 2) Free agency FREE_AGENCY wave 2
  (5, 4) Combine        COMBINE (+ FA wave 3) (7, 6) Pro day     PRO_DAY
  (11, 9) Draft         DRAFT                 (15, 10) Recap     UDFA
Without an offseason stage number the week index alone decides; a week index or stage number that is none of the 8
stops (the skipped numbers are internal to Madden) is a StageError (pass --stage). Stage 10+ / week 15+ is UDFA.
season.stage PreSeason is PRESEASON before week PRESEASON_CUTDOWN_WEEK and CUTDOWN from it (an estimate until a save at
the last preseason week exists). League-state weeks are contracts_engine.OFFSEASON_STAGE_WEEKS (OFFSEASON_START 24,
RESIGN 25, FREE_AGENCY 26 for both waves, DRAFT 29, UDFA 30, CUTDOWN 31, PRESEASON 32) plus COMBINE 27 and PRO_DAY 28.

Seasons. `season` is league_state's season: the snapshot's calendar year, except at PRESEASON / CUTDOWN, where the
save has already rolled into the new year and the offseason's season is the year before. The league year moves count
against is transactions_engine.target_season (season + 1 in the offseason). Madden's contracts roll into the new league
year at FA prep, so a contract written at OFFSEASON_START or RESIGN for the coming league year keeps the deal's
current-year terms as year 0 and puts the new years after it; from FREE_AGENCY on, and in season, year 0 is the league
year itself. Written contracts always start at CurrentYear 0. Progression years (§5.3a): the weekly checkpoint gets
(season, league week); OFFSEASON_START prepares target application year S = season + 1 (it reconciles development
earned in `season`); setup bootstraps application year `season` in season and at OFFSEASON_START, else season + 1.

Every stage plans, in this order (eligibility is decided as the plan goes: a player takes part in one of release /
sign / trade per write and the first claim stands; a second, different contract for the same player is refused; a
players-edit field already planned with a different value is a CompositionError, never last-writer-wins):

Before the numbered items, an offseason stop runs the GM agents' matching trade stage (M-3299,
`plan_gm_offseason_stage`, engines/gm_trade_engine.run_league_office_stage): OFFSEASON_START -> stage 1
(post-Super Bowl), RESIGN -> 2, FREE_AGENCY and COMBINE -> 3, DRAFT and UDFA -> 4, CUTDOWN and PRESEASON -> 5.
`gm_offseason_state` makes it idempotent per stage, and the `auto_approved` CPU deals it approves are planned by
this same write (item 1). This driver is the only one that runs at every offseason stop, so it is where the
stage belongs; the weekly `step_gm` never sees an offseason run. Optional: a failure is a warning.
  1. JR's PENDING franchise_pending_moves (marked WRITTEN, or REFUSED with the reason, after the write), then the
     engine's APPROVED CPU deals with flag auto_approved (TRADE_NEGOTIATIONS_PLAN §2.5): their player legs are
     planned at PRIORITY_ENGINE_TRADE (below JR, above the stage's moves) and their picks are left to
     record_written (Mu's books only). A player claimed already refuses the whole deal for this write (retried
     next write, expired on the second refusal through front_office.could_not_make).
  2. contract_offers JR's targets ACCEPTED (from_user): FREE_AGENT / UDFA -> a Roster signing, RESIGN / EXTENSION /
     TENDER -> the player's contract rewritten.
  3. drift_check.diff write-back: a player Madden signed is released, one Madden cut is signed back with Project Mu's
     contract, one Madden traded is traded back, contracts and depth charts Project Mu stored are restored, sliders
     go back to 0. Rating drift is written back only at stages without progression (in REGULAR_WEEK, PLAYOFF_WEEK and
     OFFSEASON_START the progression engine owns every rating it writes; the entries are counted, not written).
  4. The stage:
     REGULAR_WEEK / PLAYOFF_WEEK  injuries (Project Mu's duration: the previous mu_weeks_out minus the weeks since,
         or a seeded draw in Madden's MinInjuryDuration..MaxInjuryDuration; written to both fields and to
         injuries.mu_weeks_out), IR placement at IR_MIN_WEEKS+ weeks out, activation only when healthy (including
         players Madden left on IR after they healed; a player JR moved on or off IR is left to JR's move), waiver
         claims for the players released by the last WRITTEN run (transactions_engine.waivers; a claim can't be
         written in the write that releases him), in-season practice squad (transactions_engine.plan_practice_squad at
         MAX_ACTIVE=63 excluding IR and PRACTICE_SQUAD_LIMIT=12 via Roster <-> PracticeSquad `lists`), in-season
         street free agents (`step_street_fa`), then roster legality: every team down to MAX_ACTIVE active players
         (ROSTER_LIMIT 65 minus ROSTER_BUFFER 2: room for one injury replacement so Madden never has a reason to sign or
         cut on its own) by releasing the lowest-OVR healthy non-starters with no other edit planned (ties: the biggest
         cut savings first), and coach depth charts (depth_chart_engine) for every team except one that queued its own
         (a PENDING DEPTH_CHART move) or a user team with a stored JR chart.
     Retirements, one decision per offseason (docs/done/RETIREMENT_WINDOW_PLAN.md): the decision stage is the
         first offseason stop (normally OFFSEASON_START) with no WRITTEN decision run for the season
         (Deps.retirement_window_inputs). There every player Madden retired is recorded in retirement_decisions and
         Project Mu keeps (un-retires) him when deps.retirement_decision says so: always with the free-agent flip
         (FreeAgent/32), authorized by retirement_edits.plan_retirement_edits when a proven authority
         ($MU_RETIREMENT_AUTHORITY, Deps.retirement_authority) covers the stage. At every later stop through
         CUTDOWN step_retirement_window (before re-signings, free agency, the draft and cut-down) restores native
         retirements the decision didn't make, and a kept player Madden retired again (once a season), through the
         same planner and the same flip; without an authority they are recorded and reported only. The next run's
         step_restore_retirees signs a restored free agent back to his old team with his stored contract. Players
         who vanished since the previous run are reported (rostered ones recorded). Every run's summary carries
         "retirement_window" with the roster image the save holds after the write.
     OFFSEASON_START  contracts for the practice-squad players Madden promoted (a 1-year minimum for the coming
         league year, contracts_engine.minimum_salary).
     RESIGN  transactions_engine.resign_decisions (CONTRACT / TAG / EXTENSION / OPTION rewrite the contract; LET_GO
         is left to Madden's FA prep).
     FREE_AGENCY (waves 1-2), COMBINE (wave 3)  cpu_offers for the wave, free_agency_engine.run_wave,
         signings_from_decisions (offers' statuses updated after the write).
     COMBINE  after the stage's own work, step_combine_tryouts plans and records the coming class's combine position
         tryouts (POSITION_TRYOUTS_PLAN §2.4-§2.5, D4): scouting_tryouts.plan + record(apply=True), and merges each
         moved prospect's Position and PlayerType (pipeline.save_tryouts.edits_for) into this write's players edits,
         logging one line per tryout or "no combine tryouts"; a class whose tryout events already exist is skipped
         (idempotent); a dry run prints the plan and writes nothing; a refused tryout edit (illegal archetype) is
         reported in the summary and logged, never written.
     PRO_DAY  only the every-stage items.
     DRAFT  every pick from the owner's team board (scout_team_boards, newest step), JR's own picks from the war room
         (scout_draft_picks JR_TEAM), else Madden's board order; each drafted prospect signed with
         contracts_engine.rookie_contract.
     UDFA  free_agency_engine.udfa_market over the undrafted rookies.
     CUTDOWN  practice_squad demotions (PS_DEMOTE; non-vested emit waiver Releases), then transactions_engine.cutdown
         to ROSTER_LIMIT, then practice_squad (PS_PROMOTE, RELEASE, SIGN; non-vested unreleased cuts excluded until
         they clear week-1 waivers).
     PRESEASON / CUTDOWN also set coach depth charts (no roster trimming at PRESEASON). Every offseason stage after
     OFFSEASON_START signs a kept retiree back to his old team when his stored contract runs into the league year.
     The coaching staff write (COACH_SAVE_WRITES_PLAN §2.6) runs at OFFSEASON_START and at every later offseason stop
     while the save still differs (catch-up; plan_staff_edits returns nothing once it matches): Mu's HC/OC/DC for the
     coming league year become the `"staff"` block, and an assign carries the portrait pack's queued Portrait /
     Portrait_Force_Silhouette fields. A seat whose hiring cycle is unfinished, or whose coach has no profile row, is
     skipped and reported as a warning. After a successful write the report's new PresentationIds are stored on
     coach_madden_profiles.presentation_id (with written_at) and a notice lists what was applied.
  5. Cap fields (spike R6: Madden doesn't recompute them): each signed or re-contracted player's PLYR_CAPSALARY (the
     written contract's current-year SalaryYear + BonusYear, $10,000 units) and, on each affected team's Team row,
     TEAM_SALARY (the sum of current-year base salaries) and SalCapCapRoom / SalCapSpendingMoney /
     SalCapNextYearCapRoom moved by the cap-hit change in $10,000 units (CAP_ROOM_UNIT; their stored unit is not
     confirmed, so they are adjusted from the save's stored value rather than recomputed). A release frees cap hit -
     dead money (all remaining bonus accelerates, load_save's rule); a trade moves the full cap hit. The stored
     values come from `league_setup.mjs state`.
  6. Progression (REGULAR_WEEK / PLAYOFF_WEEK: progression.in_season_checkpoint(cur, season, week, snapshot=...,
     source_fingerprint=<sha256 of the input save bytes>); OFFSEASON_START: progression_checkpoint.
     prepare_offseason_pass(cur, snapshot, season + 1, source_fingerprint=...)). Required: a missing hook, a wrong
     signature or an envelope that isn't {document, event_ids, source_fingerprint, edits_hash} with a matching
     fingerprint and hash is a ProgressionIntegrationError, never a skip. The engine sees the snapshot without the
     players this write releases (the writer refuses players edits for a released player), so eligibility is fixed
     before its proposals are frozen. Its document already holds permanent base + weekly form overlay, OVR / grades /
     PlayerType, morale 50, XP / skill points 0 and the progression-setting safeguards (sliders, dev-trait regression
     and breakout scenarios off); the league office adds no form or morale of its own. compose() merges it with the
     moves above into one document; a player field or record field both set with different values, or a progression
     edit of a released player, is a CompositionError. `prepared` is kept unchanged; the combined document has its
     own hash.

Writing and the receipt protocol (run; §5.3a steps 1-5). The input save's sha256 is the source fingerprint. The
league_office_runs row (status PLANNED) is inserted and committed first; after planning, the operation record goes into
its summary JSONB under "operation" (operation_id, phase, save path, input / candidate / output sha256, combined hash,
the unchanged prepared envelope, and what record_written needs) and edits holds the combined document; that is
COMMITTED with the PREPARED progression events (phase PREPARED) before anything is written. The document then goes to
`node save_writer.mjs <save> <edits> --out <temp copy>` (whole-document plan, write and read-back), the copy is read
with pc_save_reader.mjs and checked again (verify_read_back); on any failure the run is FAILED, nothing is awarded and
nothing is acknowledged. Otherwise the candidate's sha256 is committed (phase CANDIDATE_VERIFIED), the save is replaced
atomically from the copy under the franchise-closed guard, the output file's sha256 is checked against the candidate's
and committed (phase REPLACED), the output save is read, progression_checkpoint.acknowledge_pass(cur, prepared,
output_snapshot, output_fingerprint=output_sha256, writer_verified=True) runs, record_written stores the plan's DB side
(every trade this write carried is executed once through front_office._execute, its proposal set EXECUTED, and a CPU
deal's transcript published with gm_talks.publish_talk) and the run becomes WRITTEN (phase ACKNOWLEDGED) in one
commit. If anything after the replacement fails, the run is left PLANNED for --recover. --recover <run_id> never recalculates, re-rolls or advances: it reads the stored
operation, hashes the save as it is now and (a) when that equals the recorded candidate / output sha256 the
replacement happened: it reads that save and acknowledges the ORIGINAL prepared envelope with the observed output
fingerprint, then records and commits; (b) when it equals the input sha256 the save was never replaced: the run is
marked FAILED and nothing is awarded; (c) anything else is refused (RecoveryError) and nothing changes. A run already
WRITTEN is reported and left alone. --dry-run writes no save, prints the plan with the engine's public proposal reports
(progression_checkpoint.explain_prepared) and the GM offseason stage it planned, rolls the preparation back (the
GM stage's own rows with it), never acknowledges, and keeps one DRY_RUN row.

Madden may sit at its main menu with the franchise closed, which can't be told apart from a loaded franchise, so
while Madden27.exe runs the write needs --confirm-franchise-closed (or LEAGUE_OFFICE_FRANCHISE_CLOSED=1, for the
watcher); with Madden not running it writes.

Writer limits handled here: a Roster signing takes a free PlayerContract row or, when none is free, fills an empty
one (P1-08), so a signing no longer needs a release in the same write and `free_contract_rows_left` is informational;
practice-squad promote / demote moves go through `lists` (`Plan.change_list`); a kept retiree is
un-retired as a free agent (ContractStatus FreeAgent, TeamIndex 32) and signed back in a later write.

Setup (one time, before the franchise's first league office run): league_setup.mjs makes every team a real user team,
turns fill roster off, CoachFiring OFF, the career clock off and sets every player's ConfidenceRating to 50, writing a
NEW save (--out) and reading it back. The league office then reads the new save, checks every player is at
ConfidenceRating 50 and that no player_form row exists for the year (form is known-neutral), and calls
progression_checkpoint.bootstrap_pass(cur, snapshot, application_season, source_fingerprint=<sha256 of the new save>,
form_neutral=True) and commits. A failure rolls back and deletes the new save. bootstrap_pass is never called for any
other ingest.
"""
import argparse
import copy
import hashlib
import inspect
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict

from engines import cap_history
from engines import contracts_engine as ce
from engines import transactions_engine as te
from engines.draft_order import COMP_SOURCES as DRAFT_COMP_SOURCES, has_pick_suffix
from engines.nfl_history.link import DRAFT_YEAR_BASE
from pipeline import load_save as ls
from pipeline import retirement_window as rw
from pipeline.retirement_edits import plan_retirement_edits
from pipeline.snapshot_players import players_by_pgid, superseded_retired_rows

log = logging.getLogger("league_office")

SAVE_READER_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "save_reader")
WRITER = os.path.join(SAVE_READER_DIR, "save_writer.mjs")
READER = os.path.join(SAVE_READER_DIR, "pc_save_reader.mjs")
SETUP = os.path.join(SAVE_READER_DIR, "league_setup.mjs")

# ------------------------------------------------------------------ stages ----
REGULAR_WEEK, PLAYOFF_WEEK = "REGULAR_WEEK", "PLAYOFF_WEEK"
OFFSEASON_START, RESIGN, FREE_AGENCY = "OFFSEASON_START", "RESIGN", "FREE_AGENCY"
COMBINE, PRO_DAY, DRAFT, UDFA = "COMBINE", "PRO_DAY", "DRAFT", "UDFA"
CUTDOWN, PRESEASON = "CUTDOWN", "PRESEASON"
STAGES = (REGULAR_WEEK, PLAYOFF_WEEK, OFFSEASON_START, RESIGN, FREE_AGENCY, COMBINE, PRO_DAY, DRAFT, UDFA, CUTDOWN,
          PRESEASON)
IN_SEASON = (REGULAR_WEEK, PLAYOFF_WEEK)
NEW_YEAR_STAGES = (PRESEASON, CUTDOWN)          # the snapshot's calendar year is already the new season
PRE_ROLLOVER = IN_SEASON + (OFFSEASON_START, RESIGN)   # the save's contract year is still `season`
FA_WAVES = 3
# Madden's 8 offseason stops (docs/reference/MADDEN_OFFSEASON_WALKTHROUGH.md):
# (week_index, CurrentOffseasonStage, stage, free-agency wave, Madden's name).
OFFSEASON_STOPS = (
    (0, 1, OFFSEASON_START, None, "Staff"),
    (1, 1, RESIGN, None, "Re-sign"),
    (2, 1, FREE_AGENCY, 1, "FA prep"),
    (3, 2, FREE_AGENCY, 2, "Free agency"),
    (5, 4, COMBINE, 3, "Combine"),
    (7, 6, PRO_DAY, None, "Pro day"),
    (11, 9, DRAFT, None, "Draft"),
    (15, 10, UDFA, None, "Recap / UDFA"),
)
UDFA_FROM_STAGE, UDFA_FROM_WEEK = 10, 15
FA_STAGES = (FREE_AGENCY, COMBINE)             # stages that run a free-agency wave
PROGRESSION_STAGES = IN_SEASON + (OFFSEASON_START,)
# The coaching staff write (COACH_SAVE_WRITES_PLAN §2.6): the save's "staff" block is planned at the first offseason
# stop and again at every later offseason stop until the save matches Mu (catch-up: plan_staff_edits returns an empty
# list once it does). Madden's preseason stops (CUTDOWN, PRESEASON) are the new league year and are not catch-up
# stages; the hiring cycle has finished long before them.
STAFF_STAGES = (OFFSEASON_START, RESIGN, FREE_AGENCY, COMBINE, PRO_DAY, DRAFT, UDFA)
STAFF_POSITION = {"hc": "HeadCoach", "oc": "OffensiveCoordinator", "dc": "DefensiveCoordinator"}
STAFF_KIND = {"HeadCoach": "HC", "OffensiveCoordinator": "OC", "DefensiveCoordinator": "DC"}
MADDEN_MONEY_UNIT = 10_000                     # Coach.ContractSalary is in $10,000 units (Spike A)
PRESEASON_CUTDOWN_WEEK = 3                     # estimate: the last preseason week
STAGE_WEEKS = dict(ce.OFFSEASON_STAGE_WEEKS, COMBINE=ce.OFFSEASON_STAGE_WEEKS["FREE_AGENCY"] + 1,
                   PRO_DAY=ce.OFFSEASON_STAGE_WEEKS["FREE_AGENCY"] + 2)
PRO_BOWL_WEEK = 22                             # load_save stores playoffs as 19/20/21/23; the Pro Bowl sits between

# ------------------------------------------------------------- roster rules ----
ROSTER_LIMIT = te.ROSTER_LIMIT                 # 65 (roster-size mod, D5)
ROSTER_BUFFER = te.ROSTER_BUFFER               # keep room for injury replacements: Madden never needs to act
MAX_ACTIVE = te.MAX_ACTIVE                     # 63 active (non-IR) players a team, in season
IR_MIN_WEEKS = 4                               # IR placement needs 4+ weeks out (franchise_api's IR_MIN_WEEKS)
HEALTHY = ("Uninjured", None)
MIRROR_CATCH_UP = "CATCH_UP"     # engines.nfl_mirror.real_state.CATCH_UP, kept local to avoid a module-load cycle

# Un-retire rule (keep_retired): Madden's retirements are kept unless the player is still good enough to play.
UNRETIRE_MAX_AGE, UNRETIRE_MIN_OVR = 32, 75    # under 33 with OVR 75+: always kept
UNRETIRE_LATE_AGE, UNRETIRE_LATE_OVR, UNRETIRE_LATE_P = 34, 85, 0.5   # 33-34 with OVR 85+: kept half the time

# Cap fields on the Team row (spike R6).
CAP_ROOM_UNIT = 1                              # stored room change per $10,000 of cap hit (unit unconfirmed)
TEAM_SALARY_RANGE = (0, 1_048_575)
CAP_ROOM_RANGE = (-40_000, 484_287)
CAPSALARY_RANGE = (0, 32_766)
DEFAULT_CONTRACT_SLOTS = 7

# Player fields a sign / trade / list move sets (save_writer.mjs MOVE_FIELDS); a players edit of a moved player drops
# them.
MOVE_FIELDS = {
    "sign": ("TeamIndex", "ContractStatus", "Contract", "Mindset", "WeeksWithTeam"),
    "trade": ("TeamIndex", "ContractStatus", "Contract", "PrevTeamIndex", "WeeksWithTeam", "PLYR_ISCAPTAIN",
              "TradeStatus"),
    "list": ("TeamIndex", "ContractStatus", "Contract", "Mindset", "WeeksWithTeam"),
    "retire": ("TeamIndex", "ContractStatus", "Contract", "PrevTeamIndex", "PLYR_ISCAPTAIN", "IsInjuredReserve",
               "TradeStatus", "WeeksWithTeam"),
}
FREE_AGENT_TEAM = ls.FREE_AGENT_TEAM_INDEX
FRANCHISE_CLOSED_ENV = "LEAGUE_OFFICE_FRANCHISE_CLOSED"

# Claim order (informational: the first claim on a player stands) and depth-chart precedence (JR > JR_STORED >
# MU_COACH > DRIFT). ENGINE_TRADE sits below JR's pending moves and above every engine/stage move: an agreed CPU
# deal neither jumps JR's queue nor loses to the stage's own moves (TRADE_NEGOTIATIONS_PLAN §2.5).
PRIORITY_JR, PRIORITY_ENGINE_TRADE, PRIORITY_OFFER, PRIORITY_DRIFT, PRIORITY_STAGE = 0, 1, 2, 3, 4
# The NFL mirror replaces the engine-trades step, so its moves claim at the same priority (NFL_WEEKLY_MIRROR_PLAN §2.9).
PRIORITY_MIRROR = PRIORITY_ENGINE_TRADE

PREPARED_KEYS = ("document", "event_ids", "source_fingerprint", "edits_hash")
PHASES = ("PREPARED", "CANDIDATE_VERIFIED", "REPLACED", "ACKNOWLEDGED", "FAILED")


class StageError(Exception):
    pass


class FranchiseOpenError(Exception):
    pass


class ProgressionIntegrationError(Exception):
    """The progression engine's U13 interface is missing or returned something else (never a silent skip)."""


class CompositionError(Exception):
    """Two edits for the same player / record field disagree, or a released player would get a players edit."""


class RecoveryError(Exception):
    pass


def canonical_hash(value):
    """sha256 of canonical JSON (progression_checkpoint.fingerprint's rule)."""
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def file_sha256(path):
    """sha256 of a file's bytes (the save fingerprints of §5.3a are of actual save bytes)."""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ------------------------------------------------------------ pure helpers ----
def _u01(*parts):
    h = hashlib.sha256(":".join(str(p) for p in parts).encode()).digest()
    return int.from_bytes(h[:8], "big") / 2 ** 64


def _clamp(v, lo_hi):
    return max(lo_hi[0], min(lo_hi[1], int(v)))


def detect_stage(snapshot):
    """The league office stage of a reader snapshot (season.stage / week_type / week_index / offseason_stage)."""
    return stage_and_wave(snapshot)[0]


def stage_and_wave(snapshot):
    """(stage, free-agency wave or None)."""
    s = snapshot.get("season") or {}
    stage = str(s.get("stage") or "").replace("_", "").lower()
    wtype = str(s.get("week_type") or "")
    week = s.get("week_index")
    if stage == "preseason" or (not stage and wtype.lower() == "preseason"):
        return (CUTDOWN if (week or 0) >= PRESEASON_CUTDOWN_WEEK else PRESEASON), None
    if stage == "offseason":
        number = s.get("offseason_stage")
        if isinstance(number, int) and number >= 1:
            if number >= UDFA_FROM_STAGE:
                return UDFA, None
            stops = [r for r in OFFSEASON_STOPS if r[1] == number]
            if number == 1:
                stops = [r for r in stops if r[0] == (week or 0)]
            if len(stops) != 1:
                raise StageError(f"offseason stage {number} week {week} is not one of Madden's 8 offseason stops "
                                 "(pass --stage)")
            return stops[0][2], stops[0][3]
        if week is None:
            raise StageError("offseason save without a week index or offseason stage")
        if week >= UDFA_FROM_WEEK:
            return UDFA, None
        stop = next((r for r in OFFSEASON_STOPS if r[0] == week), None)
        if stop is None:
            raise StageError(f"offseason week {week} is not one of Madden's 8 offseason stops (pass --stage)")
        return stop[2], stop[3]
    if wtype in ls.PLAYOFF_WEEKS or wtype.lower() == "probowl":
        return PLAYOFF_WEEK, None
    if wtype == "RegularSeason" or stage == "nflseason":
        return REGULAR_WEEK, None
    raise StageError(f"unknown stage: stage {s.get('stage')!r}, week type {wtype!r}, week {week!r}")


def league_season(snapshot, stage):
    """league_state's season for this stage (the year before the snapshot's at PRESEASON / CUTDOWN)."""
    year = snapshot["season"]["calendar_year"]
    return year - 1 if stage in NEW_YEAR_STAGES else year


def league_week(snapshot, stage):
    """The league_state week number of the stage (games numbering in season, STAGE_WEEKS in the offseason)."""
    if stage in IN_SEASON:
        wk = ls.current_week(snapshot)
        return wk if wk is not None else PRO_BOWL_WEEK
    return STAGE_WEEKS[stage]


def target_season(season, stage, week):
    """The league year a move counts against (delegates to transactions_engine.target_season by week; COMBINE and
    PRO_DAY are also in transactions_engine.OFFSEASON_STAGES)."""
    return te.target_season(season, week=week)


def save_year(season, stage):
    """The league year the save's contracts are in (CurrentYear): `season` until RESIGN, the next one from FAPREP."""
    return season if stage in PRE_ROLLOVER else season + 1


def offseason_target_season(season):
    """The application year S prepare_offseason_pass takes at OFFSEASON_START: the season after `season` (the one whose
    development it reconciles)."""
    return season + 1


def setup_application_season(stage, season):
    """The application year a setup bootstraps progression at: `season` in season and at OFFSEASON_START (its
    offseason pass is still to come), else season + 1 (later offseason stops and the preseason are already the next
    year's; a setup after OFFSEASON_START has no offseason pass that year)."""
    return season if stage in PROGRESSION_STAGES else season + 1


def keep_retired(player, season, seed):
    """(mu_keep, reason) for a player Madden retired (documented rule above; seeded)."""
    age, ovr = player.get("age") or 99, player.get("overall") or 0
    if age <= UNRETIRE_MAX_AGE and ovr >= UNRETIRE_MIN_OVR:
        return True, f"kept: age {age} < {UNRETIRE_MAX_AGE + 1} with OVR {ovr} >= {UNRETIRE_MIN_OVR}"
    if age <= UNRETIRE_LATE_AGE and ovr >= UNRETIRE_LATE_OVR:
        keep = _u01(seed, "retire", season, player.get("pgid")) < UNRETIRE_LATE_P
        return keep, f"{'kept' if keep else 'retired'}: age {age}, OVR {ovr} (seeded {UNRETIRE_LATE_P:.0%} chance)"
    return False, f"retired: age {age}, OVR {ovr}"


def injury_weeks(injury, prev, week, seed, pgid):
    """Project Mu's weeks out for an injured player: the previous mu_weeks_out minus the weeks since (same injury),
    else a seeded draw in Madden's MinInjuryDuration..MaxInjuryDuration."""
    if prev and prev.get("mu_weeks_out") is not None and prev.get("type") in (None, injury.get("type")):
        return max(0, int(prev["mu_weeks_out"]) - max(0, week - int(prev["week"])))
    lo = max(0, int(injury.get("min_weeks") or 0))
    hi = max(lo, int(injury.get("max_weeks") or lo))
    return lo + int(_u01(seed, "injury", week, pgid, injury.get("type")) * (hi - lo + 1))


def offer_contract(offer, signed_season, contract_type="STANDARD"):
    """A contracts_engine dict from a contract_offers row: the bonus prorated over min(years, 5), base split evenly."""
    years = max(1, int(offer.get("years") or 1))
    total = int(offer.get("total_value") or 0)
    bonus = min(total, int(offer.get("bonus") or 0))
    pro = ce._prorate(bonus, min(years, ce.CBA["PRORATION_MAX_YEARS"]))
    return {"length": years, "current_year": 0, "salary_by_year": ce._prorate(total - bonus, years),
            "bonus_by_year": pro + [0] * (years - len(pro)), "guaranteed": int(offer.get("guaranteed") or 0),
            "contract_type": contract_type, "signed_season": signed_season, "last_restructure_season": None,
            "drafted_round": None}


def contract_block(new, old=None, offset=0, slots=DEFAULT_CONTRACT_SLOTS, bonus_slots=None):
    """The writer's contract block ({Length, CurrentYear 0, SalaryYearN, BonusYearN}, $10,000 units) for a contract
    dict `new` that starts `offset` league years after the save's current contract year; with offset 1 the old
    snapshot contract's current-year terms come first. Slots past Length are zeroed; years past `slots` are dropped.
    The save's two families need not have the same field count (Madden's PlayerContract has more SalaryYear fields
    than BonusYear ones) and the writer refuses a field the schema lacks, so each is trimmed to its own count
    (`bonus_slots`; M-0196). Returns (block, dropped_years, dropped_bonus_years), the last counting only years with money."""
    bonus_slots = slots if bonus_slots is None else bonus_slots
    m = ce.to_madden(dict(new, current_year=0))
    sal = [m.get(f"SalaryYear{i}", 0) for i in range(new["length"])]
    bon = [m.get(f"BonusYear{i}", 0) for i in range(new["length"])]
    if offset > 0:
        cy = (old or {}).get("current_year") or 0
        o_sal, o_bon = (old or {}).get("salary_by_year") or [], (old or {}).get("bonus_by_year") or []
        pre_s = [o_sal[cy + i] if old and cy + i < len(o_sal) else 0 for i in range(offset)]
        pre_b = [o_bon[cy + i] if old and cy + i < len(o_bon) else 0 for i in range(offset)]
        sal, bon = pre_s + sal, pre_b + bon
    dropped = max(0, len(sal) - slots)
    # Count only the dropped years that carry money: a zero-bonus tail loses nothing (M-0225).
    bonus_dropped = sum(1 for b in bon[bonus_slots:] if b)
    sal, bon = sal[:slots], bon[:bonus_slots]
    block = {"Length": len(sal), "CurrentYear": 0}
    for i in range(slots):
        block[f"SalaryYear{i}"] = sal[i] if i < len(sal) else 0
    for i in range(bonus_slots):
        block[f"BonusYear{i}"] = bon[i] if i < len(bon) else 0
    return block, dropped, bonus_dropped


def block_hit(block, year):
    """Cap hit (units) of a writer contract block's year index."""
    if not block or year < 0 or year >= block.get("Length", 0):
        return 0
    return int(block.get(f"SalaryYear{year}", 0)) + int(block.get(f"BonusYear{year}", 0))


def snapshot_block(c):
    """A snapshot contract (units) as a writer block (CurrentYear kept), or None."""
    if not c or not c.get("length"):
        return None
    out = {"Length": c["length"], "CurrentYear": c.get("current_year") or 0}
    for i, v in enumerate(c.get("salary_by_year") or []):
        out[f"SalaryYear{i}"] = v or 0
    for i, v in enumerate(c.get("bonus_by_year") or []):
        out[f"BonusYear{i}"] = v or 0
    return out


def cap_change(block):
    """(this year's hit, next year's hit, this year's base) of a block at its CurrentYear, in units."""
    if not block:
        return 0, 0, 0
    cy = block.get("CurrentYear", 0)
    base = int(block.get(f"SalaryYear{cy}", 0)) if cy < block.get("Length", 0) else 0
    return block_hit(block, cy), block_hit(block, cy + 1), base


def release_cap(block):
    """(this year's room freed, next year's room freed, base removed) when a contract is released: cap hit minus
    dead money (every remaining bonus year accelerates), next year's whole hit."""
    if not block:
        return 0, 0, 0
    cy, n = block.get("CurrentYear", 0), block.get("Length", 0)
    dead = sum(int(block.get(f"BonusYear{i}", 0)) for i in range(cy, n))
    hit, nxt, base = cap_change(block)
    return hit - dead, nxt, base


def choose_picks(slots, boards, jr_picks, fallback):
    """Every pick of the draft: JR's war-room pick for that slot when he made one, else the owner's best available
    board player, else the best available in Madden's board order. slots: [{overall_pick, team_id}] in order; boards:
    {team_id: [pgid, ...] best first}; jr_picks: {overall_pick: pgid}; fallback: [pgid, ...]. Returns
    [{overall_pick, team_id, pgid, source: JR|BOARD|FALLBACK}]."""
    taken, out = set(), []
    for s in sorted(slots, key=lambda x: x["overall_pick"]):
        n, team = s["overall_pick"], s["team_id"]
        pick, source = jr_picks.get(n), "JR"
        if pick is None or pick in taken:
            pick = next((g for g in boards.get(team, []) if g not in taken), None)
            source = "BOARD"
        if pick is None:
            pick = next((g for g in fallback if g not in taken), None)
            source = "FALLBACK"
        if pick is None:
            break
        taken.add(pick)
        out.append({"overall_pick": n, "team_id": team, "pgid": pick, "source": source})
    return out


def _name_key(first, last=None):
    s = f"{first} {last}" if last is not None else str(first or "")
    return re.sub(r"[^a-z]", "", s.lower())


# --------------------------------------------------------------- the plan ----
class Plan:
    """Collects moves for one write and turns them into the save_writer document (see the module docstring)."""

    def __init__(self, snapshot, stage, season, week, wave, seed, teams, pgid_by_pid, state=None, db_identities=None):
        self.snapshot, self.stage, self.season, self.week, self.wave, self.seed = (
            snapshot, stage, season, week, wave, seed)
        self.calendar = snapshot["season"]["calendar_year"]
        self.target = target_season(season, stage, week)
        self.offset = self.target - save_year(season, stage)
        self.teams = dict(teams)                                    # team_index -> team_id
        self.team_index = {v: k for k, v in self.teams.items()}     # team_id -> team_index
        self.pgid_by_pid = dict(pgid_by_pid)
        self.pid_by_pgid = {g: p for p, g in self.pgid_by_pid.items()}
        ambiguous = []
        self.players = players_by_pgid(snapshot, on_ambiguous="skip", conflicts=ambiguous)
        # Pre-step snapshot identities (step_redraft mutates self.players statuses/teams for step_udfa).
        self._initial_identities = {
            g: {
                "first_name": p.get("first_name"),
                "last_name": p.get("last_name"),
                "status": p.get("status"),
                "age": p.get("age"),
            }
            for g, p in self.players.items()
        }
        self.superseded_retired = superseded_retired_rows(snapshot)
        self.superseded_retired_pgids = {g for g, _, _ in self.superseded_retired}
        self.db_identities = dict(db_identities or {})
        self.mismatched_pgids = {}
        self.state = state
        self.league_cap_dollars = league_cap(state, snapshot)
        contract0 = next((p["contract"] for p in self.players.values()
                          if p.get("contract") and p["contract"].get("salary_by_year")), None) or {}
        self.slots = len(contract0.get("salary_by_year") or []) or DEFAULT_CONTRACT_SLOTS
        # The schema's bonus family can be shorter than its salary family, and the writer refuses a field it does
        # not have; the old snapshot carries the real counts (pc_save_reader numberedFields; M-0196).
        self.bonus_slots = len(contract0.get("bonus_by_year") or []) or DEFAULT_CONTRACT_SLOTS
        # current view: pgid -> (status, team_index); IR view: pgid -> bool
        self.view = {g: (p.get("status"), p.get("team_index")) for g, p in self.players.items()}
        self.ir = {g: bool((p.get("injury") or {}).get("injured_reserve")) for g, p in self.players.items()}
        self.tagged_pgids = {
            t["franchise_tagged_pgid"]
            for t in (snapshot.get("teams") or [])
            if t.get("franchise_tagged_pgid") is not None
        }
        self.locked_pgids = {
            g
            for t in (snapshot.get("teams") or [])
            for g in (t.get("locked_pgids") or ())
            if g is not None
        }
        # Live Madden contract negotiations (reader_version 12): Madden finishes the open talk on the week advance
        # and sets Player.TeamIndex back to the old team while the Roster lists stay moved (M-4932). A player with
        # one is not traded, released or retired by this plan.
        self.negotiation_by_pgid = {
            g: p.get("open_negotiation") for g, p in self.players.items() if p.get("open_negotiation")
        }
        self.negotiating_pgids = set(self.negotiation_by_pgid)
        self.edits = {}            # pgid -> {"set": {field: value}, "contract": block or None}
        self.release, self.trades, self.signs, self.retires = [], [], [], []
        self.list_changes = []     # same-team Roster/PracticeSquad changes (audit-5 U18 R3)
        self.trade_lists = {}      # pgid -> {"list", "contract"} for a trade that also changes the player's list (R4)
        self.records = []
        self.depth = {}            # team_index -> {"slots": {...}, "source", "priority"}
        self.claimed = {}          # pgid -> (move, team_index, priority)
        # pgids whose one release + one sign (to another team) is a declared switch, which the save writer accepts
        # (NFL_WEEKLY_MIRROR_PLAN U11); every other double move is still refused.
        self.switches = set()
        # pgids whose injury fields the mirror decided this week: step_injuries leaves them alone (D12)
        self.mirror_players = set()
        self.contracts_written = {}  # pgid -> block
        self.free_rows = int((state or {}).get("spare_contract_rows") or 0)
        self.results = {}          # tag -> (ok, reason)
        self.deferred, self.warnings, self.errors = [], [], []
        self.counts = Counter()
        self.cap = defaultdict(lambda: [0, 0, 0])   # team_index -> [room, next-year room, base salary] change (units)
        # the part of self.cap a trade that record_written executes in the DB contributes: trade_moves already
        # moves those cap rows, so _apply_db must not move them a second time
        self.trade_cap_db = defaultdict(lambda: [0, 0, 0])
        self.db = {"pending": [], "engine_trades": [], "charts": [], "injuries": [], "retirements": [], "offers": [],
                   "written_offer_ids": [], "salary_cap": None}
        # the save's "staff" block (COACH_SAVE_WRITES_PLAN §2.6) and what planning it reported
        self.staff = []
        self.staff_info = {"report": [], "skipped": [], "portraits": []}
        # what a retirement edit writes for a player whose view stays ("Retired", None) this write (the roster image
        # stores what the save holds after the write; RETIREMENT_WINDOW_PLAN §2.2)
        self.image_overrides = {}
        self.retirement_window = None   # summary["retirement_window"] minus roster_image (decision or window role)
        self.waiver_run = False
        self.waived_pgids = set()
        self.redraft = None
        for _pgid, kind, _count, msg in ambiguous:
            if kind == "live":
                self.errors.append(msg)
            else:
                self.warn(msg)
        if db_identities:
            from pipeline.load_save import same_player_identity
            for pid, g in list(self.pgid_by_pid.items()):
                snap_p = self.players.get(g)
                db_info = db_identities.get(pid)
                if snap_p is not None and db_info is not None and not same_player_identity(db_info, snap_p):
                    snap_name = f"{snap_p.get('first_name', '')} {snap_p.get('last_name', '')}".strip()
                    db_name = db_info.get("full_name") or db_info.get("player_name") or f"pid {pid}"
                    self.mismatched_pgids[g] = (pid, db_name, snap_name)
                    del self.pgid_by_pid[pid]
                    if self.pid_by_pgid.get(g) == pid:
                        del self.pid_by_pgid[g]
                    self.warn(f"pgid {g}: snapshot identity {snap_name!r} ({snap_p.get('status')}) "
                              f"disagrees with DB player {pid} ({db_name!r}); skipping edits")

    # -- lookups
    def pgid(self, player_id):
        return self.pgid_by_pid.get(player_id)

    def pid(self, pgid):
        return self.pid_by_pgid.get(pgid)

    def retiree_pid(self, ret_p):
        """Find a superseded `Retired` snapshot row's unlinked DB player_id with compatible draft facts."""
        if not self.db_identities:
            return None
        ret_pgid = ret_p.get("pgid")
        mismatched_pid = self.mismatched_pgids.get(ret_pgid, (None,))[0] if ret_pgid is not None else None
        d_round, d_pick, d_team = ls.draft_values(ret_p, self.teams)
        snap_pos = ls.position(ret_p["position"]) if ret_p.get("position") else None
        yd = ret_p.get("year_drafted")
        snap_draft_year = (
            (yd if yd > 1900 else DRAFT_YEAR_BASE + yd)
            if isinstance(yd, int) and not isinstance(yd, bool)
            else None
        )
        has_draft_pick = d_round is not None and d_pick is not None
        viable = []
        draft_matched = []
        for pid, info in self.db_identities.items():
            # Never return a player linked to another pgid.
            if pid in self.pgid_by_pid:
                continue
            db_pgid = info.get("madden_pgid")
            if db_pgid is not None and not (db_pgid == ret_pgid and mismatched_pid == pid):
                continue
            if not ls.same_player_identity(info, ret_p, self.teams):
                continue
            if info.get("position") and snap_pos and ls.position(info["position"]) != snap_pos:
                continue
            db_round, db_pick, db_team = info.get("draft_round"), info.get("draft_pick"), info.get("draft_team_id")
            if d_round is not None or d_pick is not None:
                if db_round != d_round or db_pick != d_pick:
                    continue
                if db_team is not None and d_team is not None and db_team != d_team:
                    continue
            elif db_round is not None or db_pick is not None:
                continue
            entry_gap = (
                abs(int(info["entry_season"]) - snap_draft_year)
                if snap_draft_year is not None and info.get("entry_season") is not None
                else None
            )
            if has_draft_pick:
                draft_matched.append((pid, db_team, entry_gap))
            if entry_gap is not None and entry_gap > 1:
                continue
            viable.append(pid)
        if len(viable) == 1:
            return viable[0]
        if not viable and len(draft_matched) == 1:
            pid, db_team, entry_gap = draft_matched[0]
            if db_team is not None and d_team is not None and db_team == d_team:
                return pid
            if (db_team is None or d_team is None) and entry_gap is not None and entry_gap <= 2:
                return pid
        return None

    def expected_identities(self):
        """Expected identity map (`{pgid: {name, status, age}}`) for save_writer F4 guard."""
        out = {}
        for g, snap_p in self.players.items():
            base = self._initial_identities.get(g) or snap_p
            pid = self.pid(g)
            db_info = self.db_identities.get(pid) if pid is not None else None
            name = (db_info.get("full_name") or db_info.get("player_name")) if db_info else None
            if not name:
                name = f"{base.get('first_name') or ''} {base.get('last_name') or ''}".strip()
            exp = {}
            if name:
                exp["name"] = name
            if base.get("status"):
                exp["status"] = base["status"]
            if base.get("age") is not None:
                exp["age"] = base["age"]
            if exp:
                out[g] = exp
        return out

    def name(self, pgid):
        p = self.players.get(pgid) or {}
        return f"{p.get('first_name', '')} {p.get('last_name', '')}".strip() or f"pgid {pgid}"

    def warn(self, msg):
        log.warning(msg)
        self.warnings.append(msg)

    def note(self, tag, ok, reason=""):
        if tag is not None:
            self.results[tag] = (ok, reason)
        return ok

    def defer(self, what, pgid, reason, tag=None):
        self.deferred.append({"move": what, "pgid": pgid, "name": self.name(pgid) if pgid is not None else None,
                              "reason": reason})
        self.counts["deferred"] += 1
        return self.note(tag, False, reason)

    def step(self, name, fn, *args, **kwargs):
        """Runs one planning step; an exception becomes a plan error (the run then writes nothing). Composition and
        progression-interface errors are raised."""
        try:
            return fn(*args, **kwargs)
        except (CompositionError, ProgressionIntegrationError):
            raise
        except Exception as e:     # noqa: BLE001 - every step's failure is reported, not raised mid-plan
            log.exception("step %s failed", name)
            self.errors.append(f"{name}: {type(e).__name__}: {e}")
            return None

    # -- claims
    def _claim(self, pgid, move, team_index, priority, tag):
        have = self.claimed.get(pgid)
        if have:
            if have[0] == move and have[1] == team_index:
                return self.note(tag, True, f"same {move} already planned")
            # The one declared double move the writer accepts: one release, then one sign of the same player to a
            # different team (save_writer.mjs moveConflicts; U11). A same-team promotion stays refused, and both legs
            # must be the same owner's (same priority): a mirror sign may not ride a release JR already planned
            # (audit-4 U6 F2).
            if (have[0] == "release" and move == "sign" and team_index is not None
                    and team_index != have[1] and have[2] == priority):
                self.switches.add(pgid)
                self.claimed[pgid] = (move, team_index, priority)
                return self.note(tag, True, f"switch: released from team {have[1]}, signed by team {team_index}")
            return self.note(tag, False, f"{self.name(pgid)} already has a {have[0]} this write")
        self.claimed[pgid] = (move, team_index, priority)
        return True

    def roster_status(self, pgid):
        return self.view.get(pgid, (None, None))

    def negotiation_reason(self, pgid):
        """Why a player in a live Madden contract negotiation cannot move, or None."""
        talk = self.negotiation_by_pgid.get(pgid)
        if not talk:
            return None
        team = talk.get("team_index")
        where = f" with team {team}" if team is not None else ""
        return f"{self.name(pgid)} has an open contract negotiation{where}"

    # -- moves
    def release_player(self, pgid, priority, reason, tag=None, expect_team=None):
        if pgid in self.mismatched_pgids:
            return self.note(tag, False, f"pgid {pgid} snapshot identity disagrees with DB player")
        if pgid not in self.players:
            return self.note(tag, False, f"pgid {pgid} not in the save")
        why = self.negotiation_reason(pgid)
        if why:
            return self.note(tag, False, why)
        if pgid in self.claimed and self.claimed[pgid][0] == "release":
            # Only the same owner may treat its own earlier release as done; another owner's release must not
            # validate this move (audit-4 U6 F2).
            if self.claimed[pgid][2] == priority:
                return self.note(tag, True, "already released this write")
            return self.note(tag, False, f"{self.name(pgid)} already has a release this write")
        status, team = self.roster_status(pgid)
        if status not in ("Signed", "PracticeSquad") or team is None or team >= FREE_AGENT_TEAM:
            return self.note(tag, False, f"{self.name(pgid)} is {status}, not on a roster")
        if expect_team is not None and team != expect_team:
            return self.note(tag, False, f"{self.name(pgid)} is on team {team}, not {expect_team}")
        if pgid in self.edits:
            # The writer refuses a players edit of a released player; this write already planned one for him.
            self.warn(f"{self.name(pgid)}: not released ({reason}): an edit for him is already planned this write")
            return self.note(tag, False, f"{self.name(pgid)} already has a players edit planned this write")
        if not self._claim(pgid, "release", team, priority, tag):
            return False
        self.release.append(pgid)
        block = snapshot_block(self.players[pgid].get("contract")) if status == "Signed" else None
        if status == "Signed" and block:
            self.free_rows += 1
            room, nxt, base = release_cap(block)
            self._cap(team, room, nxt, -base)
        self.view[pgid] = ("FreeAgent", FREE_AGENT_TEAM)
        self.ir[pgid] = False
        self.counts["release"] += 1
        return self.note(tag, True, reason)

    def retire_player(self, pgid, priority, reason, tag=None):
        """Retires an active player (Signed, PracticeSquad, FreeAgent, Expiring) via save_writer's 'retire' block."""
        if pgid in self.mismatched_pgids:
            return self.note(tag, False, f"pgid {pgid} snapshot identity disagrees with DB player")
        if pgid not in self.players:
            return self.note(tag, False, f"pgid {pgid} not in the save")
        why = self.negotiation_reason(pgid)
        if why:
            return self.note(tag, False, why)
        status, team = self.roster_status(pgid)
        if status not in ("Signed", "PracticeSquad", "FreeAgent", "Expiring"):
            return self.note(tag, False, f"{self.name(pgid)} is {status}, cannot retire")
        if status in ("Signed", "PracticeSquad", "Expiring") and (team is None or team >= FREE_AGENT_TEAM):
            return self.note(tag, False, f"{self.name(pgid)} is {status} on team {team}, not a rostered player")
        if pgid in self.tagged_pgids:
            why = f"{self.name(pgid)} is franchise-tagged, cannot retire"
            self.warn(f"{self.name(pgid)}: not retired ({reason}): {why}")
            return self.note(tag, False, why)
        if pgid in self.locked_pgids:
            why = f"{self.name(pgid)} is locked in a depth chart, cannot retire"
            self.warn(f"{self.name(pgid)}: not retired ({reason}): {why}")
            return self.note(tag, False, why)
        if pgid in self.edits:
            edit = self.edits[pgid]
            clash = [k for k in MOVE_FIELDS["retire"] if k in (edit.get("set") or {})]
            if clash or edit.get("contract"):
                parts = []
                if clash:
                    parts.append(f"sets {', '.join(clash)}")
                if edit.get("contract"):
                    parts.append("has a contract edit")
                why = f"{self.name(pgid)} has conflicting players edit ({'; '.join(parts)})"
                self.warn(f"{self.name(pgid)}: not retired ({reason}): {why}")
                return self.note(tag, False, why)
        if not self._claim(pgid, "retire", team, priority, tag):
            return False
        self.retires.append(pgid)
        block = snapshot_block(self.players[pgid].get("contract")) if status == "Signed" else None
        if status == "Signed" and block:
            self.free_rows += 1
            room, nxt, base = release_cap(block)
            self._cap(team, room, nxt, -base)
        self.view[pgid] = ("Retired", FREE_AGENT_TEAM)
        self.ir[pgid] = False
        self.counts["retired_by_mu"] += 1
        return self.note(tag, True, reason)

    def _deal_block(self, pgid, contract, block=None, offset=None):
        """The writer's contract block for a new Roster deal (`block` when the caller built one, else `contract`)."""
        if block is not None or not contract:
            return block
        block, dropped, bonus_dropped = contract_block(
            contract, None, self.offset if offset is None else offset, self.slots, self.bonus_slots)
        if dropped:
            self.warn(f"{self.name(pgid)}: {dropped} contract years past the save's {self.slots} slots dropped")
        if bonus_dropped:
            self.warn(f"{self.name(pgid)}: {bonus_dropped} bonus years past the save's {self.bonus_slots} "
                      f"BonusYear fields are left unset")
        return block

    def sign_player(self, pgid, team_index, lst, contract, priority, reason, tag=None, offset=None, block=None):
        """Queues a signing (resolved in finalize, after every release freed its contract row). `contract` is a
        contracts_engine dict for the league year (`offset` defaults to the stage's), `block` a ready writer block."""
        if pgid in self.mismatched_pgids:
            return self.note(tag, False, f"pgid {pgid} snapshot identity disagrees with DB player")
        if pgid not in self.players:
            return self.note(tag, False, f"pgid {pgid} not in the save")
        if team_index is None or not 0 <= team_index < FREE_AGENT_TEAM:
            return self.note(tag, False, f"no team for {self.name(pgid)}")
        status, _ = self.roster_status(pgid)
        if status == "Draft" and self.stage != UDFA:
            return self.note(tag, False, f"{self.name(pgid)} is Draft in stage {self.stage}, refusing sign")
        if status not in ("FreeAgent", "Draft"):
            return self.note(tag, False, f"{self.name(pgid)} is {status}, not a free agent or draft prospect")
        if lst not in ("Roster", "PracticeSquad"):
            return self.note(tag, False, f"list must be Roster or PracticeSquad, not {lst}")
        if lst == "Roster":
            block = self._deal_block(pgid, contract, block, offset)
            if block is None:
                return self.note(tag, False, f"a Roster signing of {self.name(pgid)} needs a contract")
        if not self._claim(pgid, "sign", team_index, priority, tag):
            return False
        self.signs.append({"pgid": pgid, "team_index": team_index, "list": lst,
                           "block": block if lst == "Roster" else None, "priority": priority, "reason": reason,
                           "tag": tag, "switch": pgid in self.switches})
        self.view[pgid] = ("Signed" if lst == "Roster" else "PracticeSquad", team_index)
        return True

    def change_list(self, pgid, lst, contract, priority, reason, tag=None, offset=None, block=None, expect_team=None):
        """Moves a rostered player between his own team's Roster and PracticeSquad (audit-5 U18 R3).

        The player keeps his team: a promotion to Roster gets a new deal (`contract`/`block`, resolved in finalize like
        a signing), a demotion to PracticeSquad leaves his old deal unreferenced (the dead money a release charges) and
        writes the contract reference away. Nothing goes through free agency.
        """
        if pgid in self.mismatched_pgids:
            return self.note(tag, False, f"pgid {pgid} snapshot identity disagrees with DB player")
        if pgid not in self.players:
            return self.note(tag, False, f"pgid {pgid} not in the save")
        status, team = self.roster_status(pgid)
        if status not in ("Signed", "PracticeSquad") or team is None or team >= FREE_AGENT_TEAM:
            return self.note(tag, False, f"{self.name(pgid)} is {status}, not on a roster")
        if expect_team is not None and team != expect_team:
            return self.note(tag, False, f"{self.name(pgid)} is on team {team}, not {expect_team}")
        if lst not in ("Roster", "PracticeSquad"):
            return self.note(tag, False, f"list must be Roster or PracticeSquad, not {lst}")
        current = "Roster" if status == "Signed" else "PracticeSquad"
        if lst == current:
            return self.note(tag, True, f"already on {lst}")
        if lst == "PracticeSquad" and self.on_ir(pgid):
            return self.note(tag, False, f"{self.name(pgid)} is on injured reserve")
        if lst == "Roster":
            block = self._deal_block(pgid, contract, block, offset)
            if block is None:
                return self.note(tag, False, f"a Roster promotion of {self.name(pgid)} needs a contract")
        if not self._claim(pgid, "list", team, priority, tag):
            return False
        if lst == "PracticeSquad":
            old = snapshot_block(self.players[pgid].get("contract")) if status == "Signed" else None
            if old:
                room, nxt, base = release_cap(old)
                self._cap(team, room, nxt, -base)
        self.list_changes.append({"pgid": pgid, "team_index": team, "list": lst,
                                  "block": block if lst == "Roster" else None, "priority": priority,
                                  "reason": reason, "tag": tag})
        self.view[pgid] = ("Signed" if lst == "Roster" else "PracticeSquad", team)
        self.counts["list_to_roster" if lst == "Roster" else "list_to_practice_squad"] += 1
        return self.note(tag, True, reason)

    def trade_player(self, pgid, to_index, priority, reason, tag=None, db_executed=False, lst=None, contract=None,
                     block=None):
        """Moves a player to another team's roster. `lst` (when the trade also changes his list, audit-5 U18 R4) is the
        destination list; a promotion needs a new deal (`contract`/`block`), a demotion leaves the old deal
        unreferenced. Without it his current list travels with him."""
        if pgid in self.mismatched_pgids:
            return self.note(tag, False, f"pgid {pgid} snapshot identity disagrees with DB player")
        if pgid not in self.players:
            return self.note(tag, False, f"pgid {pgid} not in the save")
        why = self.negotiation_reason(pgid)
        if why:
            return self.note(tag, False, why)
        status, team = self.roster_status(pgid)
        if status not in ("Signed", "PracticeSquad") or team is None or team >= FREE_AGENT_TEAM:
            return self.note(tag, False, f"{self.name(pgid)} is {status}, not on a roster")
        if team == to_index:
            return self.note(tag, True, "already on that team")
        if not 0 <= to_index < FREE_AGENT_TEAM:
            return self.note(tag, False, f"no team {to_index}")
        current = "Roster" if status == "Signed" else "PracticeSquad"
        if lst is not None and lst not in ("Roster", "PracticeSquad"):
            return self.note(tag, False, f"list must be Roster or PracticeSquad, not {lst}")
        if lst is not None and lst == current:
            lst = None
        if lst == "PracticeSquad" and self.on_ir(pgid):
            return self.note(tag, False, f"{self.name(pgid)} is on injured reserve")
        if lst == "Roster":
            block = self._deal_block(pgid, contract, block)
            if block is None:
                return self.note(tag, False, f"a Roster promotion of {self.name(pgid)} needs a contract")
        if not self._claim(pgid, "trade", to_index, priority, tag):
            return False
        if lst == "Roster":           # practice squad to active: a new deal, like a signing
            hit, nxt, base = cap_change(block)
            self._cap(to_index, -hit, -nxt, base)
            self.contracts_written[pgid] = block
            self.trade_lists[pgid] = {"list": "Roster", "contract": block}
        elif lst == "PracticeSquad":  # active to practice squad: the old deal is left unreferenced, like a release
            old = snapshot_block(self.players[pgid].get("contract"))
            if old:
                room, nxt, base = release_cap(old)
                self._cap(team, room, nxt, -base)
            self.trade_lists[pgid] = {"list": "PracticeSquad", "contract": None}
        elif status == "Signed":
            hit, nxt, base = cap_change(snapshot_block(self.players[pgid].get("contract")))
            self._cap(team, hit, nxt, -base)
            self._cap(to_index, -hit, -nxt, base)
            if db_executed:                      # trade_moves will move these cap rows itself
                for idx, delta in ((team, (hit, nxt, -base)), (to_index, (-hit, -nxt, base))):
                    for i, v in enumerate(delta):
                        self.trade_cap_db[idx][i] += v
        self.trades.append((team, to_index, pgid))
        # Canonical status, never the native list name: a Roster promotion is Signed (audit-5 N1). The mirror's real
        # chart filter and every other Signed reader trust `view`, so writing the literal "Roster" here left a promoted
        # starter off the same write's chart even though the writer puts him on the active list.
        self.view[pgid] = ("Signed" if lst == "Roster" else "PracticeSquad" if lst == "PracticeSquad" else status,
                           to_index)
        self.counts["trade"] += 1
        return self.note(tag, True, reason)

    def set_fields(self, pgid, fields, tag=None):
        """Player fields. A field already planned with a different value is a CompositionError (steps decide
        eligibility first; nothing is overwritten)."""
        if pgid in self.mismatched_pgids:
            return self.note(tag, False, f"pgid {pgid} snapshot identity disagrees with DB player")
        if pgid not in self.players:
            return self.note(tag, False, f"pgid {pgid} not in the save")
        if pgid in self.claimed and self.claimed[pgid][0] == "release":
            raise CompositionError(f"{self.name(pgid)} (pgid {pgid}) is released this write: no players edit allowed")
        e = self.edits.setdefault(pgid, {"set": {}, "contract": None})
        for k, v in fields.items():
            if k in e["set"] and e["set"][k] != v:
                raise CompositionError(f"pgid {pgid} {k}: planned {e['set'][k]!r} and {v!r} in the same write")
        e["set"].update(fields)
        return self.note(tag, True)

    def set_contract(self, pgid, priority, reason, tag=None, contract=None, block=None, offset=None):
        """Rewrites a rostered player's own contract record (players edit "contract" block)."""
        if pgid in self.mismatched_pgids:
            return self.note(tag, False, f"pgid {pgid} snapshot identity disagrees with DB player")
        if pgid not in self.players:
            return self.note(tag, False, f"pgid {pgid} not in the save")
        status, team = self.roster_status(pgid)
        old = self.players[pgid].get("contract")
        if status != "Signed" or not old:
            return self.note(tag, False, f"{self.name(pgid)} has no contract record ({status})")
        if pgid in self.claimed and self.claimed[pgid][0] in ("release", "sign", "retire"):
            return self.note(tag, False, f"{self.name(pgid)} already has a {self.claimed[pgid][0]} this write")
        have = self.edits.get(pgid)
        if have and have.get("contract") is not None:
            return self.note(tag, False, f"{self.name(pgid)}: a contract change is already planned this write")
        if block is None:
            block, dropped, bonus_dropped = contract_block(
                contract, old, self.offset if offset is None else offset, self.slots, self.bonus_slots)
            if dropped:
                self.warn(f"{self.name(pgid)}: {dropped} contract years past the save's {self.slots} slots dropped")
            if bonus_dropped:
                self.warn(f"{self.name(pgid)}: {bonus_dropped} bonus years past the save's {self.bonus_slots} "
                          f"BonusYear fields are left unset")
        if block == snapshot_block(old):
            return self.note(tag, True, "contract already as planned")
        h0, n0, b0 = cap_change(snapshot_block(old))
        h1, n1, b1 = cap_change(block)
        self._cap(team, h0 - h1, n0 - n1, b1 - b0)
        e = self.edits.setdefault(pgid, {"set": {}, "contract": None})
        e["contract"] = block
        self.contracts_written[pgid] = block
        self.counts["contract"] += 1
        return self.note(tag, True, reason)

    def depth_chart(self, team_index, slots_pgids, source, priority, tag=None):
        """A team's chart for this write; the first one of a source at least as strong stands (JR > JR_STORED >
        MU_COACH > DRIFT, step_coach_charts replaces a DRIFT chart)."""
        have = self.depth.get(team_index)
        if have and have["priority"] <= priority:
            return self.note(tag, False, f"team {team_index} already has a {have['source']} depth chart this write")
        self.depth[team_index] = {"slots": slots_pgids, "source": source, "priority": priority}
        return self.note(tag, True)

    def add_records(self, records):
        self.records.extend(r for r in records or [] if r)

    # -- cap
    def _cap(self, team_index, room, nxt, salary):
        if team_index is None or team_index >= FREE_AGENT_TEAM:
            return
        self.cap[team_index][0] += room
        self.cap[team_index][1] += nxt
        self.cap[team_index][2] += salary

    # -- views
    def rosters(self):
        """{team_index: [pgid, ...]} on each Roster after the planned moves (queued signings included)."""
        out = defaultdict(list)
        for g, (status, team) in self.view.items():
            if status == "Signed" and team is not None and team < FREE_AGENT_TEAM:
                out[team].append(g)
        return out

    def on_ir(self, pgid):
        e = self.edits.get(pgid)
        if e and "IsInjuredReserve" in e["set"]:
            return bool(e["set"]["IsInjuredReserve"])
        return self.ir.get(pgid, False)

    def live_roster_count(self, team_index):
        """Current Roster count (Signed players including IR) for `team_index` after planned moves."""
        return len(self.rosters().get(team_index, []))

    def active_roster_count(self, team_index):
        """What the save writer counts as ActiveRosterSize for `team_index` after planned moves: every player on the
        team's Roster list — Signed and Expiring (an expiring deal stays on the Roster until free agency) — minus IR.
        `rosters()` stays Signed-only: step_legality, practice squad and cutdown use it to choose cuts, and Expiring
        players must not become cut candidates."""
        return sum(1 for g, (st, t) in self.view.items()
                   if t == team_index and st in ("Signed", "Expiring") and not self.on_ir(g))

    # -- the document
    def finalize(self):
        """(edits document, summary). Resolves the queued signings against the free contract rows."""
        sign_out = []
        for s in self.signs:
            g = s["pgid"]
            if s["list"] == "Roster":
                # P1-08: the writer fills an empty PlayerContract row when no released row is free, so a signing no
                # longer waits on a matching release; free_rows is informational (rows the writer can reuse first).
                if self.free_rows > 0:
                    self.free_rows -= 1
                hit, nxt, base = cap_change(s["block"])
                self._cap(s["team_index"], -hit, -nxt, base)
                self.contracts_written[g] = s["block"]
                sign_out.append({"pgid": g, "team_index": s["team_index"], "list": "Roster", "contract": s["block"]})
                self.counts["sign_roster"] += 1
            else:
                sign_out.append({"pgid": g, "team_index": s["team_index"], "list": "PracticeSquad"})
                self.counts["sign_practice_squad"] += 1
            if s.get("switch"):
                sign_out[-1]["switch"] = True
            if self.stage == UDFA and (self.players.get(g) or {}).get("status") == "Draft":
                sign_out[-1]["allow_draft"] = True
            self.note(s["tag"], True, s["reason"])
        # Same-team list changes resolve like signings: a promotion takes a new deal (a free row first, an empty one
        # otherwise), a demotion already freed its old row's cap room when it was planned.
        list_out = []
        for c in self.list_changes:
            g = c["pgid"]
            if c["list"] == "Roster":
                if self.free_rows > 0:
                    self.free_rows -= 1
                hit, nxt, base = cap_change(c["block"])
                self._cap(c["team_index"], -hit, -nxt, base)
                self.contracts_written[g] = c["block"]
                list_out.append({"pgid": g, "team_index": c["team_index"], "list": "Roster", "contract": c["block"]})
            else:
                list_out.append({"pgid": g, "team_index": c["team_index"], "list": "PracticeSquad"})
            self.note(c["tag"], True, c["reason"])
        # A declared switch is the one release whose players edit may still ride the same write: the writer applies
        # the release first and the signing after the fields (save_writer.mjs; a switch is not a real departure).
        released = set(self.release) - set(self.switches)
        moved = {g: m for g, (m, _, _) in self.claimed.items()}
        players = []
        for g, e in sorted(self.edits.items()):
            if g in released:
                raise CompositionError(f"pgid {g}: a players edit is planned for a released player")
            st = dict(e["set"])
            clash = [k for k in MOVE_FIELDS.get(moved.get(g), ()) if k in st]
            if clash:
                raise CompositionError(f"pgid {g}: the {moved[g]} move sets {', '.join(clash)}, also in a players edit")
            block = e.get("contract")
            if block is not None and moved.get(g) == "retire":
                raise CompositionError(f"pgid {g}: a contract edit is planned for a retired player")
            if g in self.contracts_written:
                st["PLYR_CAPSALARY"] = _clamp(block_hit(self.contracts_written[g], 0), CAPSALARY_RANGE)
            entry = {"pgid": g, "set": st}
            if block is not None and moved.get(g) != "sign":
                entry["contract"] = block
            if st or "contract" in entry:
                players.append(entry)
        for s in sign_out:     # a signed player's cap salary rides on a players edit too
            if s["list"] == "Roster" and not any(p["pgid"] == s["pgid"] for p in players):
                players.append({"pgid": s["pgid"],
                                "set": {"PLYR_CAPSALARY": _clamp(block_hit(s["contract"], 0), CAPSALARY_RANGE)}})
        # A promotion (same-team list change or in a trade) writes a new deal, so its cap salary rides along too.
        promoted = [(c["pgid"], c["block"]) for c in self.list_changes if c["list"] == "Roster"]
        promoted += [(g, d["contract"]) for g, d in self.trade_lists.items() if d["list"] == "Roster"]
        for g, block in promoted:
            if block is not None and not any(p["pgid"] == g for p in players):
                players.append({"pgid": g,
                                "set": {"PLYR_CAPSALARY": _clamp(block_hit(block, 0), CAPSALARY_RANGE)}})
        doc = {}
        if players:
            doc["players"] = players
        records = list(self.records) + self._cap_records()
        if records:
            doc["records"] = records
        if self.release:
            doc["release"] = list(self.release)
        if self.retires:
            doc["retire"] = list(self.retires)
        if sign_out:
            doc["sign"] = sign_out
            resolved_pids = sorted({pid for pid in (self.pid(s["pgid"]) for s in sign_out) if pid is not None})
            if resolved_pids:
                self.db["resolved_offer_players"] = resolved_pids
        if list_out:
            doc["lists"] = list_out
        trades = defaultdict(list)
        for frm, to, g in self.trades:
            trades[(frm, to)].append(g)
        if trades:
            entries = []
            for (f, t), gs in sorted(trades.items()):
                entry = {"from_team_index": f, "to_team_index": t, "pgids": gs, "picks": []}
                lists = [{"pgid": g, "list": self.trade_lists[g]["list"],
                          "contract": self.trade_lists[g]["contract"]}
                         for g in gs if g in self.trade_lists]
                if lists:
                    entry["lists"] = lists
                entries.append(entry)
            doc["trade"] = entries
        if self.redraft:
            doc["redraft"] = self.redraft
        if sign_out or list_out or trades or self.redraft:
            doc["activeRosterMax"] = te.roster_limit(self.stage)
        charts = self._charts()
        if charts:
            doc["depthCharts"] = charts
        if self.staff:
            doc["staff"] = list(self.staff)
        summary = dict(self.counts)
        info = self.staff_info or {}
        if self.staff or info.get("skipped") or info.get("portraits"):
            summary["staff"] = {
                "planned": len(self.staff),
                "released": sum(1 for a in self.staff if a.get("action") == "release"),
                "assigned": sum(1 for a in self.staff if a.get("action") == "assign"),
                "created": sum(1 for a in self.staff if a.get("action") == "create"),
                "portraits": len(info.get("portraits") or []),
                "skipped": len(info.get("skipped") or []),
                "skipped_detail": info.get("skipped") or [],
            }
        summary.update({"stage": self.stage, "wave": self.wave, "season": self.season, "week": self.week,
                        "target_season": self.target, "players_edited": len(players), "records": len(records),
                        "depth_charts": len(charts), "deferred": len(self.deferred), "warnings": len(self.warnings),
                        "errors": len(self.errors), "free_contract_rows_left": self.free_rows,
                        "written_offer_ids": list(self.db["written_offer_ids"]),
                        "mismatched_pgids": len(self.mismatched_pgids)})
        if self.db.get("salary_cap"):
            summary["salary_cap"] = dict(self.db["salary_cap"])
        return doc, summary

    def _charts(self):
        rosters = self.rosters()
        out = []
        for team, d in sorted(self.depth.items()):
            on = set(rosters.get(team, []))
            slots = {}
            for slot, pgids in d["slots"].items():
                keep, seen = [], set()
                for g in pgids:
                    if g in on and g not in seen:
                        keep.append(g)
                        seen.add(g)
                slots[slot] = keep[:6]
            if any(slots.values()):
                out.append({"team_index": team, "slots": slots})
        return out

    def _cap_records(self):
        cap = {t: v for t, v in self.cap.items() if any(v)}
        if not cap:
            return []
        if not self.state or not self.state.get("team_table_id"):
            self.warn("no league state from the save: team cap fields not written")
            return []
        rows = {t["team_index"]: t for t in self.state.get("teams") or []}
        out = []
        for team, (room, nxt, salary) in sorted(cap.items()):
            t = rows.get(team)
            if not t or (room == 0 and nxt == 0 and salary == 0):
                continue
            st = {}
            if t.get("TEAM_SALARY") is not None and salary:
                st["TEAM_SALARY"] = _clamp(t["TEAM_SALARY"] + salary, TEAM_SALARY_RANGE)
            for key, delta in (("SalCapCapRoom", room), ("SalCapSpendingMoney", room), ("SalCapNextYearCapRoom", nxt)):
                if t.get(key) is not None and delta:
                    st[key] = _clamp(t[key] + delta * CAP_ROOM_UNIT, CAP_ROOM_RANGE)
            if st:
                out.append({"table": "Team", "tableId": self.state["team_table_id"], "row": t["row"], "set": st})
        self.counts["teams_cap_written"] = len(out)
        return out


# ------------------------------------------------------- dependencies (DB) ----
class Deps:
    """Everything plan_stage and run read or call outside this module; tests pass fakes for any of them."""

    # -- identity
    def team_ids(self, cur, snapshot):
        return ls.team_ids(cur, snapshot)

    def pgid_map(self, cur):
        cur.execute("SELECT id, madden_pgid FROM players WHERE madden_pgid IS NOT NULL")
        return {int(p): int(g) for p, g in cur.fetchall()}

    def db_player_identities(self, cur):
        cur.execute(
            "SELECT p.id, p.player_name, p.full_name, p.madden_pgid, p.draft_round, p.draft_pick, "
            "p.draft_team_id, p.retired_season, "
            "(SELECT ps.position FROM player_seasons ps WHERE ps.player_id = p.id ORDER BY ps.season DESC LIMIT 1), "
            "(SELECT MAX(ps.season - ps.years_of_experience) FROM player_seasons ps "
            "WHERE ps.player_id = p.id AND ps.years_of_experience IS NOT NULL) "
            "FROM players p"
        )
        return {
            int(r[0]): {
                "player_name": r[1],
                "full_name": r[2],
                "madden_pgid": r[3],
                "draft_round": r[4],
                "draft_pick": r[5],
                "draft_team_id": r[6],
                "retired_season": r[7],
                "position": r[8],
                "entry_season": r[9],
            }
            for r in cur.fetchall()
        }

    # -- the NFL weekly mirror (NFL_WEEKLY_MIRROR_PLAN §2.9). Defaults plan nothing, so every plan without the mirror
    #    (every test fake, every ordinary run) is unchanged. default_deps installs the real adapter.
    def mirror_week(self, cur, snapshot, season, stage, week):
        return None

    def mirror_restore(self, cur, season, stage, week):
        return None

    def chart_override(self, team_index):
        return None

    def bind_mirror(self, mirror, plan):
        pass

    def user_team_ids(self, cur):
        try:
            from db.franchises import active_entry
            _, entry = active_entry()
            abbrs = [a.upper() for a in ((entry or {}).get("user_teams") or [])]
        except Exception:      # noqa: BLE001 - no registry: no user teams
            return set()
        if not abbrs:
            return set()
        cur.execute("SELECT id FROM teams WHERE upper(abbreviation) = ANY(%s)", (abbrs,))
        return {r[0] for r in cur.fetchall()}

    # -- JR's side
    def pending_moves(self, cur):
        cur.execute("SELECT id, team_id, kind, payload FROM franchise_pending_moves WHERE status = 'PENDING' "
                    "ORDER BY id")
        out = []
        for i, t, k, p in cur.fetchall():
            out.append({"id": i, "team_id": t, "kind": k, "payload": json.loads(p) if isinstance(p, str) else (p or {})})
        return out

    def engine_trades(self, cur, season):
        """APPROVED CPU deals this write should make: `season = the plan's season`, `status = 'APPROVED'` and
        `'auto_approved' = ANY(flags)` (TRADE_NEGOTIATIONS_PLAN §2.5). Each carries `refusals`, how many WRITTEN
        runs already refused it (the second refusal expires it). Empty without the GM migration."""
        cur.execute("SELECT to_regclass('gm_trade_proposals') IS NOT NULL")
        if not cur.fetchone()[0]:
            return []
        from engines import gm_trade_engine as ge
        refused = self.engine_trade_refusals(cur, season)
        out = []
        for p in ge.read_proposals(cur, season, statuses=["APPROVED"]):
            if "auto_approved" in (p.get("flags") or []):
                out.append(dict(p, refusals=refused.get(p["id"], 0)))
        return out

    def engine_trade_refusals(self, cur, season):
        """{proposal_id: refusals} from the WRITTEN runs' `engine_trades_failed_ids` (a CPU deal retried next write)."""
        cur.execute("SELECT summary FROM league_office_runs WHERE status = 'WRITTEN' AND season = %s", (season,))
        out = Counter()
        for (s,) in cur.fetchall():
            s = json.loads(s) if isinstance(s, str) else (s or {})
            for pid in s.get("engine_trades_failed_ids") or []:
                out[int(pid)] += 1
        return dict(out)

    def accepted_offers(self, cur, season):
        cur.execute("SELECT summary FROM league_office_runs WHERE status = 'WRITTEN'")
        done = set()
        for (s,) in cur.fetchall():
            s = json.loads(s) if isinstance(s, str) else (s or {})
            done.update(s.get("written_offer_ids") or [])
        cur.execute("""SELECT id, kind, player_id, team_id, years, total_value, bonus, guaranteed FROM contract_offers
                       WHERE status = 'ACCEPTED' AND from_user AND season >= %s ORDER BY id""", (season,))
        keys = ("id", "kind", "player_id", "team_id", "years", "total_value", "bonus", "guaranteed")
        return [dict(zip(keys, r)) for r in cur.fetchall() if r[0] not in done]

    # -- cap
    def league_caps(self, cur):
        return cap_history.league_caps(cur)

    def sync_team_caps(self, cur, season, cap_dollars):
        cur.execute("""UPDATE team_cap_seasons
                       SET cap = %s,
                           adjusted_cap = %s + COALESCE(rollover, 0) + (COALESCE(adjusted_cap, cap) - cap - COALESCE(rollover, 0)),
                           cap_space = (%s + COALESCE(rollover, 0) + (COALESCE(adjusted_cap, cap) - cap - COALESCE(rollover, 0))) - COALESCE(total_spend, 0)
                       WHERE season = %s""", (cap_dollars, cap_dollars, cap_dollars, season))

    # -- drift
    def drift(self, snapshot, cur, season, week):
        from pipeline import drift_check
        return drift_check.diff(snapshot, cur, season, week)

    def stored_contracts(self, cur, season):
        """{player_id: (contract dict, first season, team_id)} from player_contracts (ACTIVE, else RELEASED)."""
        out = {}
        for pid, row in te.fetch_contracts(cur, season).items():
            c, start = te.contract_from_db(row)
            out[pid] = (c, start, row.get("team_id"), row.get("status"))
        return out

    # -- engines
    def resign_decisions(self, cur, season, seed):
        return te.resign_decisions(cur, season, seed)

    def cpu_offers(self, cur, season, stage, wave, seed):
        return te.cpu_offers(cur, season, stage, wave, seed)

    def free_agent_pool(self, cur, season, target):
        return te.free_agents(te.fetch_league(cur, season, target))

    def run_wave(self, players, offers, wave, seed):
        from engines import free_agency_engine as fae
        return fae.run_wave(players, offers, wave, seed)

    def signings_from_decisions(self, decisions, offers):
        return te.signings_from_decisions(decisions, offers)

    def market_needs(self, cur, season, target, week=None, *, limit=None, active_only=None):
        return te.market_needs(te.fetch_league(cur, season, target, week=week),
                               limit=limit, active_only=active_only)

    def udfa_market(self, prospects, needs, seed):
        from engines import free_agency_engine as fae
        return fae.udfa_market(prospects, needs, seed)

    def street_market(self, players, needs, seed):
        from engines import free_agency_engine as fae
        return fae.street_market(players, needs, seed)

    def store_offers(self, cur, offers, season, seed, week=None):
        return te.store_offers(cur, offers, season, seed, week=week)

    def cutdown(self, cur, season, seed, limit=ROSTER_LIMIT):
        return te.cutdown(cur, season, seed, limit)

    def practice_squad(self, cur, season, seed, week=None, limit=None):
        return te.practice_squad(cur, season, seed, week=week, limit=limit)

    def waivers(self, cur, season, week, released, seed):
        return te.waivers(cur, season, week, released, seed)

    # -- progression (PROGRESSION_PLAN §5.3a; the engine prepares and acknowledges, the league office commits)
    def progression_weekly(self, cur, season, week, snapshot, source_fingerprint):
        """progression.in_season_checkpoint: required, never optional."""
        from engines import progression
        hook = getattr(progression, "in_season_checkpoint", None)
        if hook is None:
            raise ProgressionIntegrationError("engines.progression has no in_season_checkpoint: the managed league "
                                              "can't run a week without it")
        return hook(cur, season, week, snapshot=snapshot, source_fingerprint=source_fingerprint)

    def progression_offseason(self, cur, snapshot, target_season, source_fingerprint, *, replace_prepared=False):
        from engines import progression_checkpoint as pc
        if replace_prepared:
            return pc.prepare_offseason_pass(cur, snapshot, target_season, source_fingerprint=source_fingerprint,
                                             replace_prepared=True)
        return pc.prepare_offseason_pass(cur, snapshot, target_season, source_fingerprint=source_fingerprint)

    def progression_explain(self, cur, prepared):
        """Public proposal reports (§5.3b) for dry-run logs; read-only."""
        from engines import progression_checkpoint as pc
        return pc.explain_prepared(cur, prepared, audience="public")

    def progression_acknowledge(self, cur, prepared, output_snapshot, output_fingerprint):
        """Only after the whole-document writer read-back passed and the output file is known to be the save."""
        from engines import progression_checkpoint as pc
        return pc.acknowledge_pass(cur, prepared, output_snapshot, output_fingerprint=output_fingerprint,
                                   writer_verified=True)

    def progression_bootstrap(self, cur, snapshot, season, source_fingerprint):
        """Setup only: the explicit neutral bootstrap (never for an arbitrary ingest)."""
        from engines import progression_checkpoint as pc
        return pc.bootstrap_pass(cur, snapshot, season, source_fingerprint=source_fingerprint, form_neutral=True)

    def applied_form_rows(self, cur, season):
        """player_form rows already stored for `season` (setup refuses: form isn't known-neutral then)."""
        cur.execute("SELECT count(*) FROM player_form WHERE season = %s", (season,))
        return int(cur.fetchone()[0])

    def rating_edits(self, rows, snapshot, pgid_by_player):
        from engines import progression_save
        return progression_save.rating_edits(rows, snapshot, pgid_by_player)

    def slider_edits(self, snapshot):
        from engines import progression_save
        return progression_save.slider_edits(snapshot)

    def staff_depth_chart(self, roster, scheme, injuries, score_adjustments=None):
        from engines import depth_chart_engine as dce
        return dce.staff_depth_chart(roster, scheme, injuries, score_adjustments=score_adjustments)

    def chart_adjustments(self, cur, team_id, season, week, roster=None, scheme=None, injuries=None):
        """Opportunity score adjustments for a CPU staff chart: none here (PersonalityDeps passes them when the
        switchboard's development_opportunity feature is active)."""
        return None

    def retirement_decision(self, cur, player, season, seed):
        """(mu_keep, reason) for a player Madden retired: today's seeded age/OVR rule (PersonalityDeps asks the
        retirement policy by switchboard mode)."""
        return keep_retired(player, season, seed)

    def active_retirement_min_age(self):
        """Minimum review age for active-retirement eligibility (None when off)."""
        return 24

    def active_retirement_decision(self, cur, player, season, seed):
        """(mu_retire, reason) for a native-active player (PersonalityDeps asks the active-retirement policy by
        switchboard mode)."""
        return False, "native active; retire-active off"

    def team_schemes(self, cur, season):
        cur.execute("SELECT to_regclass('coordinator_tenures') IS NOT NULL")
        if not cur.fetchone()[0]:
            return {}
        cur.execute("""SELECT ct.team_id, ct.role, c.scheme FROM coordinator_tenures ct
                       JOIN coordinators c ON c.id = ct.coordinator_id
                       WHERE ct.start_season <= %s AND COALESCE(ct.end_season, 9999) >= %s
                       ORDER BY ct.start_season, ct.id""", (season, season))
        out = defaultdict(dict)
        for team, role, scheme in cur.fetchall():
            if scheme:
                out[team]["offense" if role == "OC" else "defense"] = scheme
        return dict(out)

    def jr_charts(self, cur, season):
        """{team_id: {slot: [player_id, ...]}}: each team's newest stored JR chart of the season."""
        cur.execute("""SELECT team_id, week, position_slot, depth, player_id FROM depth_charts
                       WHERE season = %s AND source = 'JR' ORDER BY team_id, week, position_slot, depth""", (season,))
        rows = cur.fetchall()
        newest = {}
        for team, wk, *_ in rows:
            newest[team] = max(newest.get(team, wk), wk)
        out = defaultdict(dict)
        for team, wk, slot, _, pid in rows:
            if wk == newest[team] and pid is not None:
                out[team].setdefault(slot, []).append(pid)
        return dict(out)

    def previous_injuries(self, cur, season, week):
        """{player_id: {week, mu_weeks_out, type}}: each player's newest injuries row before `week` with a
        Project Mu duration."""
        cur.execute("""SELECT DISTINCT ON (player_id) player_id, week, mu_weeks_out, injury_type FROM injuries
                       WHERE season = %s AND week < %s AND mu_weeks_out IS NOT NULL AND player_id IS NOT NULL
                       ORDER BY player_id, week DESC""", (season, week))
        return {pid: {"week": wk, "mu_weeks_out": mu, "type": None} for pid, wk, mu, _ in cur.fetchall()}

    def released_last_run(self, cur, season=None, stage=None, week=None):
        """pgids released across every WRITTEN run since the last waiver run (including any releases that waiver
        run itself made after its waiver step), scoped to the current `(season, stage)` cycle (LOW-D):
        - `NEW_YEAR_STAGES` (`PRESEASON` / `CUTDOWN` of `season`): top WRITTEN run must be in `NEW_YEAR_STAGES`
          for the same `season`; walks only `NEW_YEAR_STAGES` of `season`.
        - `IN_SEASON` (`REGULAR_WEEK` / `PLAYOFF_WEEK` of `season`): top WRITTEN run must be `IN_SEASON` of
          `season`, or (at `REGULAR_WEEK` with `week <= 2`) `NEW_YEAR_STAGES` of `season - 1`; walks `IN_SEASON`
          of `season` plus `NEW_YEAR_STAGES` of `season - 1`.
        - Other stages (offseason `OFFSEASON_START..UDFA`) or cross-season gaps return `[]`.
        When called without `season` and `stage` (standalone probe/tests), uses the newest WRITTEN run's cycle."""
        cur.execute("""SELECT id, season, week, stage, edits, summary
                       FROM league_office_runs
                       WHERE status = 'WRITTEN'
                       ORDER BY id DESC""")
        rows = cur.fetchall()
        if not rows:
            return []
        top_season, top_stage = rows[0][1], rows[0][3]
        if season is None and stage is None:
            cur_season, cur_stage, cur_week = top_season, top_stage, week
        else:
            cur_season, cur_stage, cur_week = season, stage, week
        if cur_stage not in IN_SEASON and cur_stage not in NEW_YEAR_STAGES:
            return []
        if cur_stage in IN_SEASON:
            top_ok = (top_stage in IN_SEASON and top_season == cur_season) or (
                cur_stage == REGULAR_WEEK
                and cur_week is not None
                and int(cur_week) <= 2
                and top_stage in NEW_YEAR_STAGES
                and top_season == cur_season - 1
            )
        else:
            top_ok = top_stage in NEW_YEAR_STAGES and top_season == cur_season
        if not top_ok:
            return []

        def _json(val):
            return json.loads(val) if isinstance(val, str) else (val or {})

        parsed = [(rid, s, wk, st, _json(ed), _json(sm)) for rid, s, wk, st, ed, sm in rows]
        earliest_for_week = {}
        for rid, s, wk, st, _, sm in reversed(parsed):
            if st in IN_SEASON and not sm.get("mirror"):
                earliest_for_week.setdefault((s, st, wk), rid)

        def _is_waiver_run(rid, s, wk, st, sm):
            if "waiver_run" in sm:
                return bool(sm["waiver_run"])
            return st in IN_SEASON and not sm.get("mirror") and earliest_for_week.get((s, st, wk)) == rid

        runs_to_collect = []
        for rid, s, wk, st, ed, sm in parsed:
            if cur_stage in IN_SEASON:
                in_cycle = (st in IN_SEASON and s == cur_season) or (
                    st in NEW_YEAR_STAGES and s == cur_season - 1
                )
            else:
                in_cycle = st in NEW_YEAR_STAGES and s == cur_season
            if not in_cycle:
                break
            runs_to_collect.append(ed)
            if _is_waiver_run(rid, s, wk, st, sm):
                break

        out = []
        for ed in reversed(runs_to_collect):
            switches = {s["pgid"] for s in (ed.get("sign") or []) if s.get("switch")}
            for g in ed.get("release") or []:
                if g not in switches:
                    out.append(g)
        return list(dict.fromkeys(out))

    def released_weeks(self, cur, season):
        """{pgid: released_week} for players with a recorded release week in `season`."""
        cur.execute("""SELECT p.madden_pgid, ps.released_week
                       FROM player_seasons ps JOIN players p ON p.id = ps.player_id
                       WHERE ps.season = %s AND ps.released_week IS NOT NULL AND p.madden_pgid IS NOT NULL""",
                    (season,))
        return {int(g): int(wk) for g, wk in cur.fetchall()}

    def ps_without_contract(self, cur, season):
        """player ids Project Mu has on a team with no ACTIVE contract (its practice-squad players)."""
        cur.execute("""SELECT ps.player_id FROM player_seasons ps WHERE ps.season = %s AND ps.team_id IS NOT NULL
                       AND ps.released_week IS NULL AND NOT EXISTS (SELECT 1 FROM player_contracts c
                       WHERE c.player_id = ps.player_id AND c.season = %s AND c.status = 'ACTIVE')""", (season, season))
        return {r[0] for r in cur.fetchall()}

    def kept_retirees(self, cur, season):
        cur.execute("SELECT player_id FROM retirement_decisions WHERE season = %s AND madden_retired AND mu_keep",
                    (season,))
        return {r[0] for r in cur.fetchall()}

    def retirement_window_inputs(self, cur, season):
        """What the retirement window needs for `season`, from WRITTEN league office runs only (RETIREMENT_WINDOW_PLAN
        §2.2): {"decision": {run_id, stop, decided} of the season's decision run or None (this stop is then the
        decision stage), "decided": the decision set plus every player a window run restored (keep True, so a
        second re-retirement counts against MAX_WINDOW_RESTORES), "window_restores": {pgid: restores this season},
        "prior_image" / "prior_stop" / "prior_run_id": the newest WRITTEN run's roster image (any season)}."""
        cur.execute("""SELECT id, summary->'retirement_window'->>'role', summary->'retirement_window'->>'stop',
                              summary->'retirement_window'->'decided', summary->'retirement_window'->'restored'
                       FROM league_office_runs WHERE status = 'WRITTEN' AND season = %s
                       AND summary->'retirement_window'->>'role' IN ('decision', 'window') ORDER BY id""", (season,))
        decision, restores, restored_info = None, Counter(), {}
        for run_id, role, stop, decided, restored in cur.fetchall():
            decided = json.loads(decided) if isinstance(decided, str) else decided
            restored = json.loads(restored) if isinstance(restored, str) else restored
            if role == "decision" and decision is None:
                decision = {"run_id": run_id, "stop": stop, "decided": dict(decided or {})}
            elif role == "window" and decision is not None:
                for r in restored or ():
                    key = str(r.get("pgid"))
                    restores[key] += 1
                    restored_info[key] = {"player_id": r.get("player_id"), "keep": True,
                                          "reason": f"window:restored:{stop}"}
        cur.execute("""SELECT id, summary->'retirement_window'->>'stop', summary->'retirement_window'->'roster_image'
                       FROM league_office_runs WHERE status = 'WRITTEN'
                       AND summary->'retirement_window'->'roster_image' IS NOT NULL ORDER BY id DESC LIMIT 1""")
        row = cur.fetchone()
        image = (json.loads(row[2]) if isinstance(row[2], str) else row[2]) if row else None
        decided = dict(restored_info)
        decided.update((decision or {}).get("decided") or {})
        return {"decision": decision, "decided": decided, "window_restores": dict(restores),
                "prior_image": image, "prior_stop": row[1] if row else None, "prior_run_id": row[0] if row else None}

    def retirement_authority(self):
        """The JR-approved retirement authority proof ($MU_RETIREMENT_AUTHORITY), or None (default deny). A broken
        proof file raises retirement_window.WindowError."""
        return rw.proof_from_env()

    def player_names(self, cur, player_ids):
        """{player_id: "First Last"} for the retirement window's vanished players (absent from the snapshot)."""
        if not player_ids:
            return {}
        cur.execute("SELECT id, COALESCE(full_name, player_name) FROM players WHERE id = ANY(%s)", (list(player_ids),))
        return {i: name for i, name in cur.fetchall()}

    def draft_inputs(self, cur, season):
        """The coming draft: slots [{overall_pick, team_id}], boards {team_id: [(name, position), ...]}, JR's picks
        {overall_pick: (name, position)}, and the class's comp schedule (per-round comp counts, index 0 = round 1:
        contracts_engine.rookie_contract's `comp_schedule`). The schedule counts the class's draft_picks rows
        carrying a pick_suffix or a COMP/JC2A source; no comp rows gives seven zeros, today's exact behaviour."""
        ds = season + 1
        cur.execute("""SELECT overall_pick, owner_team_id FROM draft_picks WHERE draft_season = %s
                       AND overall_pick IS NOT NULL ORDER BY overall_pick""", (ds,))
        slots = [{"overall_pick": n, "team_id": t} for n, t in cur.fetchall()]
        comp_schedule = [0] * 7
        if has_pick_suffix(cur):             # no comp rows (and no suffix column) before the comp migration
            cur.execute("""SELECT round, count(*) FROM draft_picks WHERE draft_season = %s
                           AND (COALESCE(pick_suffix, '') <> '' OR upper(COALESCE(source, '')) = ANY(%s))
                           GROUP BY round""", (ds, list(DRAFT_COMP_SOURCES)))
            for rnd, count in cur.fetchall():
                if 1 <= int(rnd) <= 7:
                    comp_schedule[int(rnd) - 1] = int(count)
        cur.execute("SELECT max(step) FROM scout_team_boards WHERE draft_season = %s", (ds,))
        step = cur.fetchone()[0]
        boards = defaultdict(list)
        if step is not None:
            cur.execute("""SELECT b.team_id, d.full_name, d.position FROM scout_team_boards b
                           JOIN scout_prospects sp ON sp.draft_season = b.draft_season AND sp.prospect_key = b.prospect_key
                           JOIN draft_prospects d ON d.id = sp.prospect_id
                           WHERE b.draft_season = %s AND b.step = %s ORDER BY b.team_id, b.team_rank""", (ds, step))
            for team, name, pos in cur.fetchall():
                boards[team].append((name, pos))
        cur.execute("""SELECT p.overall_pick, d.full_name, d.position FROM scout_draft_picks p
                       JOIN scout_prospects sp ON sp.draft_season = p.draft_season AND sp.prospect_key = p.prospect_key
                       JOIN draft_prospects d ON d.id = sp.prospect_id
                       WHERE p.draft_season = %s AND p.choice_source = 'JR_TEAM'""", (ds,))
        jr = {n: (name, pos) for n, name, pos in cur.fetchall()}
        return slots, dict(boards), jr, comp_schedule

    # -- the save
    def league_state(self, save_path):
        res = subprocess.run(["node", SETUP, "state", save_path], capture_output=True, text=True, timeout=600)
        if res.returncode != 0:
            raise RuntimeError(f"league_setup.mjs state failed: {res.stderr.strip()[-500:]}")
        return json.loads(res.stdout)

    def run_setup(self, save, out_path):
        """league_setup.mjs setup: (ok, stdout, stderr)."""
        res = subprocess.run(["node", SETUP, "setup", save, "--out", out_path], capture_output=True, text=True,
                             timeout=1800)
        return res.returncode == 0, res.stdout, res.stderr.strip()

    def write_save(self, save_path, edits_path, out_path):
        """(ok, report text) from save_writer.mjs (plan, write to out_path, read back)."""
        res = subprocess.run(["node", WRITER, save_path, edits_path, "--out", out_path], capture_output=True,
                             text=True, timeout=1800)
        return res.returncode == 0, (res.stderr or res.stdout).strip()

    def read_snapshot(self, save_path):
        res = subprocess.run(["node", READER, save_path], capture_output=True, text=True, timeout=1800)
        if res.returncode != 0:
            raise RuntimeError(f"pc_save_reader.mjs failed: {res.stderr.strip()[-500:]}")
        return json.loads(res.stdout)

    def madden_running(self):
        from pipeline.gpu_queue.process_check import is_madden_running
        return is_madden_running()


# -------------------------------------------------------------- the steps ----
def default_deps(cur):
    """The personality switchboard's deps for this league (pipeline/league_office_personality.py), with the NFL
    weekly mirror's adapter installed (NFL_WEEKLY_MIRROR_PLAN §2.9)."""
    from pipeline import league_office_mirror as lom
    from pipeline import league_office_personality as lop
    return lom.install(lop.default_deps(cur))


def _payload_pgids(plan, ids):
    out = []
    for pid in ids or []:
        g = plan.pgid(pid)
        if g is None:
            raise ValueError(f"player {pid} has no madden_pgid")
        out.append(g)
    return out


def _released_last_run(deps, cur, season=None, stage=None, week=None):
    fn = deps.released_last_run
    params = inspect.signature(fn).parameters
    has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    kw = {}
    if season is not None and ("season" in params or has_varkw):
        kw["season"] = season
    if stage is not None and ("stage" in params or has_varkw):
        kw["stage"] = stage
    if week is not None and ("week" in params or has_varkw):
        kw["week"] = week
    return fn(cur, **kw) or []


def _released_weeks(deps, cur, season):
    fn = getattr(deps, "released_weeks", None)
    if fn is None:
        return {}
    return fn(cur, season) or {}


def _unwaived_lock_reason(plan, g, unwaived, rel_weeks):
    """Return the waiver-lock reason if `g` is an unwaived non-vested or post-deadline cut, else None."""
    if g not in unwaived:
        return None
    snap_p = plan.players.get(g) or {}
    acc = max(0, (snap_p.get("years_pro") or 0) + (plan.target - plan.season))
    rel_wk = rel_weeks.get(g)
    if acc < te.PS_VESTED_ACCRUED or (rel_wk is not None and int(rel_wk) > te.TRADE_DEADLINE_WEEK):
        until = "week 1" if plan.stage in NEW_YEAR_STAGES else "waivers clear"
        return f"{plan.name(g)} is on waivers until {until}"
    return None


def step_pending(plan, moves, unwaived_pgids=(), released_weeks=None):
    """JR's queued moves (priority 0). Each move's result goes to plan.db['pending'] after finalize."""
    unwaived = set(unwaived_pgids or ())
    rel_weeks = released_weeks or {}
    for m in moves:
        tag = ("pending", m["id"])
        plan.db["pending"].append({"id": m["id"], "tag": tag, "kind": m["kind"], "team_id": m["team_id"],
                                   "payload": m["payload"]})
        k, p = m["kind"], m["payload"] or {}
        team = plan.team_index.get(m["team_id"])
        if team is None:
            plan.note(tag, False, f"team {m['team_id']} not in the save")
            continue
        try:
            if k == "DEPTH_CHART":
                slots = {s: _payload_pgids(plan, ids) for s, ids in (p.get("slots") or {}).items()}
                plan.depth_chart(team, slots, "JR", PRIORITY_JR, tag)
                continue
            g = plan.pgid(p.get("player_id"))
            if g is None and k != "TRADE":
                plan.note(tag, False, f"player {p.get('player_id')} has no madden_pgid")
                continue
            if k == "RELEASE":
                plan.release_player(g, PRIORITY_JR, "JR's release", tag, expect_team=team)
            elif k == "SIGN":
                lst = p.get("list") or "Roster"
                lock_reason = _unwaived_lock_reason(plan, g, unwaived, rel_weeks)
                if lock_reason:
                    plan.note(tag, False, lock_reason)
                    continue
                c = p.get("contract") or (offer_contract(p, plan.target) if p.get("years") else None)
                plan.sign_player(g, team, lst, c, PRIORITY_JR, "JR's signing", tag)
            elif k == "TRADE":
                step_pending_trade(plan, team, p, tag)
            elif k in ("IR_PLACE", "IR_ACTIVATE"):
                status, on = plan.roster_status(g)
                if status != "Signed" or on != team:
                    plan.note(tag, False, f"{plan.name(g)} is not on the team's active roster")
                else:
                    plan.set_fields(g, {"IsInjuredReserve": k == "IR_PLACE"}, tag)
                    plan.counts["ir_place" if k == "IR_PLACE" else "ir_activate"] += 1
            elif k in ("EXTENSION", "TAG", "OPTION"):
                if not p.get("contract"):
                    plan.note(tag, False, "no contract in the move")
                else:
                    plan.set_contract(g, PRIORITY_JR, f"JR's {k.lower()}", tag, contract=p["contract"])
            elif k == "RESTRUCTURE":
                old = (plan.players.get(g) or {}).get("contract")
                if not old:
                    plan.note(tag, False, "no contract to restructure")
                    continue
                c = ce.from_snapshot(old)
                new = ce.restructure(c, c["current_year"], int(p.get("amount") or 0))
                block = snapshot_block({"length": new["length"], "current_year": new["current_year"],
                                        "salary_by_year": [int(round(v / ce.MONEY_UNIT)) for v in new["salary_by_year"]],
                                        "bonus_by_year": [int(round(v / ce.MONEY_UNIT)) for v in new["bonus_by_year"]]})
                plan.set_contract(g, PRIORITY_JR, "JR's restructure", tag, block=block)
            elif k == "PS_PROMOTE":
                c = p.get("contract") or (offer_contract(p, plan.target) if p.get("years") else None)
                plan.change_list(g, "Roster", c, PRIORITY_JR, "JR's practice-squad promotion", tag, expect_team=team)
            elif k == "PS_DEMOTE":
                status, on_team = plan.roster_status(g)
                if status in ("Signed", "PracticeSquad") and on_team == team and plan.on_ir(g):
                    plan.note(tag, False, f"{plan.name(g)} is on injured reserve")
                    continue
                snap_p = plan.players.get(g) or {}
                acc = max(0, (snap_p.get("years_pro") or 0) + (plan.target - plan.season))
                waive = te.ps_demotion_waiver_subject(acc, plan.stage in IN_SEASON, plan.week)
                ps_full = sum(1 for st, ti in plan.view.values()
                              if st == "PracticeSquad" and ti == team) >= te.PRACTICE_SQUAD_LIMIT
                if status in ("Signed", "PracticeSquad") and on_team == team and ps_full and not waive:
                    plan.note(tag, False, f"the practice squad is full ({te.PRACTICE_SQUAD_LIMIT})")
                elif waive:
                    plan.release_player(g, PRIORITY_JR, "JR's practice-squad demotion (waivers)", tag,
                                        expect_team=team)
                else:
                    plan.change_list(g, "PracticeSquad", None, PRIORITY_JR, "JR's practice-squad demotion", tag,
                                     expect_team=team)
            else:
                plan.note(tag, False, f"unknown move kind {k}")
        except (ValueError, KeyError, TypeError) as e:
            plan.note(tag, False, f"bad payload: {e}")


def step_pending_trade(plan, team, p, tag):
    """A TRADE payload: {other_team_id, send: {players, picks}, receive: {players, picks}} (or {to_team_id,
    players}). The player legs go into the save; the picks are moved in Mu's books only by record_written
    (trade_moves), because the save's DraftPick rows have no mapping yet (TRADE_NEGOTIATIONS_PLAN §2.5, Q1)."""
    other = plan.team_index.get(p.get("other_team_id") or p.get("to_team_id"))
    send = p.get("send") or {"players": p.get("players") or [], "picks": p.get("picks") or []}
    recv = p.get("receive") or {"players": [], "picks": []}
    if other is None:
        plan.note(tag, False, "no other team in the trade")
        return
    out_g, in_g = _payload_pgids(plan, send.get("players")), _payload_pgids(plan, recv.get("players"))
    bad = [g for g in out_g if plan.roster_status(g)[1] != team] + [g for g in in_g if plan.roster_status(g)[1] != other]
    if bad:
        plan.note(tag, False, f"not on the trading teams: {', '.join(plan.name(g) for g in bad)}")
        return
    db_executed = p.get("proposal_id") is not None
    ok = all([plan.trade_player(g, other, PRIORITY_JR, "JR's trade", db_executed=db_executed) for g in out_g]
             + [plan.trade_player(g, team, PRIORITY_JR, "JR's trade", db_executed=db_executed) for g in in_g])
    if send.get("picks") or recv.get("picks"):
        if p.get("proposal_id") is not None:
            plan.warn(f"trade #{p['proposal_id']}: picks moved in Mu's books only (record_written)")
        else:
            plan.warn("JR's trade: picks not moved (no proposal_id, and the save's DraftPick rows have no mapping)")
    plan.note(tag, ok, "JR's trade" if ok else "part of the trade could not be planned")


def step_engine_trades(plan, proposals):
    """An APPROVED CPU deal (flag `auto_approved`): its player legs go into the save at PRIORITY_ENGINE_TRADE and its
    picks are left to record_written (Mu's books only). A player already claimed this write refuses the WHOLE trade
    (the proposal stays APPROVED and is retried next write; a second refusal expires it, record_written)."""
    from engines import gm_trade_engine as ge
    window = ge.window_for(plan.week)
    for p in proposals or []:
        pid = p["id"]
        tag = ("trade", pid)
        rec = {"id": pid, "tag": tag, "flags": list(p.get("flags") or []),
               "refusals": int(p.get("refusals") or 0), "status": None, "reason": None}
        plan.db["engine_trades"].append(rec)
        # The deadline and the season/stage are checked here too: an auto-approved deal the league office refused
        # once used to be retried and written in a later week, past the deadline.
        # `plan.stage` is the office's stage NAME ("OFFSEASON_START", "RESIGN", …) and `stale_reason` compares ints
        # (the deal's own `stage:<n>` flag against the GM stage), so the name is mapped exactly as the hook maps it.
        # Passing the name raised TypeError on every APPROVED offseason deal — a plan error, so the run rolled back
        # and every stop that approved a deal lost its re-signings, FA wave, UDFA and cut-down writes (audit-c1 F1).
        # A stop with no GM stage in the map passes None: only the week/window rules apply to it.
        stage = ge.LEAGUE_STAGE_GM_STAGE.get(plan.stage) if window == "OFFSEASON" else None
        # every offseason proposal is stored at engine week OFFSEASON_WEEK (24) with expires_week 24; the stage rule
        # (above) is what retires it, so the offseason is judged at the engine's own week, not the office's 25-32
        why = ge.stale_reason(p, ge.OFFSEASON_WEEK if window == "OFFSEASON" else plan.week, window, stage)
        if why:
            rec["status"], rec["reason"] = "EXPIRED", why
            plan.note(tag, False, f"trade #{pid}: {why}")
            continue
        legs = [a for a in p.get("assets") or [] if a.get("type") == "PLAYER"]
        targets, bad = {}, None
        for a in legs:                       # every leg is checked first, so a refusal leaves nothing planned
            g, to_index = plan.pgid(a.get("player_id")), plan.team_index.get(a.get("to"))
            if g is None:
                bad = f"player {a.get('player_id')} has no madden_pgid"
                break
            if to_index is None:
                bad = f"team {a.get('to')} not in the save"
                break
            if g in plan.claimed:
                bad = f"{plan.name(g)} already has a {plan.claimed[g][0]} this write"
                break
            status, on = plan.roster_status(g)
            if status not in ("Signed", "PracticeSquad") or on is None or on >= FREE_AGENT_TEAM:
                bad = f"{plan.name(g)} is {status}, not on a roster"
                break
            from_index = plan.team_index.get(a.get("from"))
            if from_index is not None and on != from_index:
                bad = f"{plan.name(g)} is not on {a.get('from')} any more"     # step_pending_trade checks this too
                break
            targets[g] = to_index
        # audit-c1 F1 (M-5028): in the offseason no step absorbs an overflowing trade (step_legality only runs in
        # season), and save_writer refuses the whole document. Count the roster the way the writer does (Signed +
        # Expiring minus IR) and refuse the whole deal when a receiving team would pass te.roster_limit(stage).
        # Deals are judged in id order, cumulatively: plan.view already carries earlier deals' moves, and a refused
        # deal plans nothing. A team already over the limit may still take a deal that keeps it level or lowers it.
        if bad is None and plan.stage not in IN_SEASON:
            limit = te.roster_limit(plan.stage)
            delta = {}
            for a in legs:
                g = plan.pgid(a.get("player_id"))
                if g is None or plan.on_ir(g):
                    continue
                fr, to = plan.team_index.get(a.get("from")), plan.team_index.get(a.get("to"))
                if fr is not None:
                    delta[fr] = delta.get(fr, 0) - 1
                if to is not None:
                    delta[to] = delta.get(to, 0) + 1
            short = {t.get("team_index"): t.get("short_name")
                     for t in ((getattr(plan, "snapshot", None) or {}).get("teams") or [])}
            over = []
            for ti, d in sorted(delta.items()):
                if d <= 0:
                    continue
                after = plan.active_roster_count(ti) + d
                if after > limit:
                    over.append(f"{short.get(ti) or ti} {after} > {limit}")
            if over:
                bad = "roster limit: " + "; ".join(over)
        if bad is None:
            for g, to_index in targets.items():
                if not plan.trade_player(g, to_index, PRIORITY_ENGINE_TRADE, f"trade #{pid}", tag=tag,
                                         db_executed=True):
                    bad = plan.results.get(tag, (False, "could not be planned"))[1]
                    break
        plan.note(tag, bad is None, f"trade #{pid}" if bad is None else bad)


def step_nfl_mirror(plan, mirror):
    """One mirrored NFL week (NFL_WEEKLY_MIRROR_PLAN §2.9): created players, then the roster ops, then the injury and
    heal fields and IR flags, then the practice-squad fills, and finally the injury-switch record.

    Every move claims at PRIORITY_MIRROR with the tag `mirror:<kind>:<gsis_id>`, so first-claim-stands protects JR's
    pending moves and the drift, and `plan.results` records what was refused. The release + sign pair of one player to
    another team is a declared switch; `Plan._claim` refuses every other double move (U11). Each move's own outcome
    is recorded under its tag in the durable operation record, so the ledger can mark a refused move REFUSED instead
    of WRITTEN (audit-4 U6 F3), and a created player's CREATED link is kept only after his signing is accepted (F2).
    """
    record = plan.db.setdefault("mirror", {}) if isinstance(plan.db, dict) else {}
    transactions = []
    outcomes = record.setdefault("outcomes", {}) if isinstance(record, dict) else {}
    pid_by_pgid = plan.pid_by_pgid

    def reason_of(tag, fallback):
        return (plan.results.get(tag) or (False, fallback))[1] or fallback

    def move_row(kind, gsis_id, pgid, from_index=None, to_index=None, name=None, position=None):
        player = plan.players.get(pgid) or {}
        return {"kind": kind, "gsis_id": gsis_id, "player_id": pid_by_pgid.get(pgid),
                "player_name": name or f"{player.get('first_name', '')} {player.get('last_name', '')}".strip() or None,
                "position": position or player.get("position"),
                "from_team_id": plan.teams.get(from_index) if from_index is not None else None,
                "to_team_id": plan.teams.get(to_index) if to_index is not None else None}

    # 1. created players: the signing is claimed before the donor's fields are edited, and the CREATED link is kept
    #    only once the signing is accepted (audit-4 U6 F2)
    for c in mirror.creates or []:
        pgid = int(c["edit"]["pgid"])
        gsis = c.get("gsis_id")
        real = c.get("real")
        name = getattr(real, "name", None)
        tag = f"mirror:create:{gsis}"
        fields = dict(c["edit"].get("set") or {})
        if not fields:
            plan.warn(f"NFL mirror: created player {name or gsis} has no fields to write")
            outcomes[tag] = ["SKIPPED", "no fields to write"]
            continue
        status, _ = plan.roster_status(pgid)
        if status not in ("FreeAgent", "Draft"):
            outcomes[tag] = ["REFUSED", f"{plan.name(pgid)} is {status}, not a free agent or draft prospect"]
            continue
        conflict = _planned_field_conflict(plan, pgid, fields)
        if conflict is not None:
            outcomes[tag] = ["REFUSED", f"{plan.name(pgid)}: {conflict} is already planned differently this write"]
            continue
        reason = f"created from the real {name or gsis} (real week {mirror.real_week})"
        if not plan.sign_player(pgid, c["team_index"], c.get("list") or "Roster", c.get("contract"),
                                PRIORITY_MIRROR, reason, tag=tag):
            outcomes[tag] = ["REFUSED", reason_of(tag, "the signing was refused")]
            continue
        plan.set_fields(pgid, fields, tag=tag)
        outcomes[tag] = ["WRITTEN", None]
        transactions.append(move_row("SIGN", gsis, pgid, to_index=c["team_index"], name=name,
                                     position=c.get("position")))
        record.setdefault("links", []).append({"player_id": c.get("player_id"), "gsis_id": gsis,
                                               "method": "CREATED", "evidence": dict(c.get("evidence") or {})})

    # 2. the roster diff's own ops (trade / release / sign), in its order, then IR on and off
    for op in mirror.ops or []:
        kind, gsis = op.get("kind"), op.get("gsis_id")
        pgid = int(op["pgid"])
        tag = f"mirror:{kind}:{gsis}"
        reason = op.get("why") or f"real week {mirror.real_week}"
        before = plan.roster_status(pgid)
        if kind == "release":
            if plan.release_player(pgid, PRIORITY_MIRROR, reason, tag=tag):
                transactions.append(move_row("RELEASE", gsis, pgid, from_index=before[1]))
                outcomes[tag] = ["WRITTEN", None]
            else:
                outcomes[tag] = ["REFUSED", reason_of(tag, "the release was refused")]
        elif kind == "sign":
            if plan.sign_player(pgid, op.get("to_index"), op.get("list") or "Roster", op.get("contract"),
                                PRIORITY_MIRROR, reason, tag=tag):
                transactions.append(move_row("SIGN", gsis, pgid, to_index=op.get("to_index")))
                outcomes[tag] = ["WRITTEN", None]
            else:
                outcomes[tag] = ["REFUSED", reason_of(tag, "the signing was refused")]
        elif kind == "trade":
            ok = plan.trade_player(pgid, op.get("to_index"), PRIORITY_MIRROR, reason, tag=tag,
                                   lst=op.get("list"), contract=op.get("contract"))
            if ok and before[1] != op.get("to_index"):
                transactions.append(move_row("TRADE", gsis, pgid, from_index=before[1], to_index=op.get("to_index")))
                outcomes[tag] = ["WRITTEN", None]
            elif ok:
                outcomes[tag] = ["SKIPPED", "already on that team"]
            else:
                outcomes[tag] = ["REFUSED", reason_of(tag, "the trade was refused")]
        elif kind == "list":
            # Same team, other list: directly reconciled (audit-5 U18 R3). Not a transaction: he is not signed,
            # released or traded, and a RELEASED row would feed compensatory picks and relationship producers.
            ok = plan.change_list(pgid, op.get("list") or "Roster", op.get("contract"), PRIORITY_MIRROR, reason, tag=tag)
            outcomes[tag] = ["WRITTEN", None] if ok else ["REFUSED", reason_of(tag, "the list change was refused")]
        elif kind == "ir":
            ok = plan.set_fields(pgid, {"IsInjuredReserve": True}, tag=tag)
            outcomes[tag] = ["WRITTEN", None] if ok else ["REFUSED", reason_of(tag, "the IR move was refused")]
        elif kind == "activate":
            ok = plan.set_fields(pgid, {"IsInjuredReserve": False}, tag=tag)
            outcomes[tag] = ["WRITTEN", None] if ok else ["REFUSED", reason_of(tag, "the activation was refused")]
        else:
            plan.warn(f"NFL mirror: move kind {kind!r} not handled")
            outcomes[tag] = ["SKIPPED", f"move kind {kind!r} not handled"]

    # 3. injury and heal fields (S20: these ride the same write as an activation from step 2)
    for entry in mirror.injuries or []:
        pgid = int(entry["pgid"])
        tag = f"mirror:{entry['kind'].lower()}:{entry.get('gsis_id')}"
        fields = dict(entry.get("fields") or {})
        if not fields:
            outcomes[tag] = ["SKIPPED", "no injury fields to write"]
            continue
        if pgid in plan.release and pgid not in plan.switches:
            plan.warn(f"NFL mirror: {plan.name(pgid)} is released this write; injury fields not written")
            outcomes[tag] = ["SKIPPED", "released this write; injury fields not written"]
            continue
        ok = plan.set_fields(pgid, fields, tag=tag)
        outcomes[tag] = ["WRITTEN", None] if ok else ["REFUSED", reason_of(tag, "the injury edit was refused")]

    # 4. practice-squad fills (resolved at plan time from Deps.free_agent_pool's order, with this write's identities
    #    reserved; audit-5 U18 R1)
    for slot in mirror.ps_signs or []:
        pgid = slot.get("pgid")
        if pgid is None:        # an exhausted position is a recorded refusal, not a silently missing fill
            tag = slot.get("tag") or "mirror:ps:unfilled"
            reason = slot.get("refused") or "no free agent for the practice-squad slot"
            plan.warn(f"NFL mirror: {reason}")
            outcomes[tag] = ["REFUSED", reason]
            continue
        pgid = int(pgid)
        tag = slot.get("tag") or f"mirror:ps:{pgid}"
        if plan.sign_player(pgid, slot.get("team_index"), "PracticeSquad", None, PRIORITY_MIRROR,
                            slot.get("why") or "the real practice squad has a player the save lacks", tag=tag):
            plan.counts["mirror_ps"] += 1
            outcomes[tag] = ["WRITTEN", None]
        else:
            outcomes[tag] = ["REFUSED", reason_of(tag, "the practice-squad signing was refused")]

    # 5. the two Madden injury switches (off for the catch-up, back on at the first live week; S18/D3/D10)
    setting = mirror.setting
    if setting and setting.get("edit"):
        plan.add_records([setting["edit"]])
        plan.db["mirror_setting"] = {"state": setting["state"], "season": mirror.season, "week": mirror.week}
        outcomes["mirror:setting"] = ["WRITTEN", None]

    # 6. staff changes were written inside the plan; their own status is the outcome
    for i, move in enumerate(mirror.staff_moves or []):
        status = str(move.get("status") or "PLANNED").upper()
        outcomes[f"mirror:staff:{i}"] = (["WRITTEN", None] if status == "WRITTEN" or status == "PLANNED"
                                         else [status if status in ("SKIPPED", "REFUSED") else "SKIPPED",
                                               move.get("reason")])

    record["transactions"] = transactions
    plan.counts["mirror_moves"] = len(transactions)


def _planned_field_conflict(plan, pgid, fields):
    """The first field this write already plans with a different value, or None (the preflight before a creation
    edits its donor; `Plan.set_fields` would raise a CompositionError after the signing was accepted)."""
    existing = (plan.edits.get(pgid) or {}).get("set") or {}
    for key, value in fields.items():
        if key in existing and existing[key] != value:
            return key
    return None


def step_accepted_offers(plan, offers, unwaived_pgids=(), released_weeks=None):
    """contract_offers JR's targets accepted (from_user)."""
    unwaived = set(unwaived_pgids or ())
    rel_weeks = released_weeks or {}
    for o in offers:
        tag = ("offer", o["id"])
        g, team = plan.pgid(o["player_id"]), plan.team_index.get(o["team_id"])
        if g is None or team is None:
            plan.warn(f"offer {o['id']}: player or team not in the save")
            continue
        kind = o["kind"]
        if kind in ("FREE_AGENT", "UDFA"):
            lock_reason = _unwaived_lock_reason(plan, g, unwaived, rel_weeks)
            if lock_reason:
                plan.note(tag, False, lock_reason)
                plan.db["offers"].append({
                    "tag": tag, "id": o["id"], "user": True, "refuse_on_block": True,
                    "team_id": o["team_id"], "player_id": o["player_id"], "player_name": plan.name(g),
                })
                continue
            ok = plan.sign_player(g, team, "Roster", offer_contract(o, plan.target, "UDFA" if kind == "UDFA" else
                                  "STANDARD"), PRIORITY_OFFER, f"JR's accepted {kind.lower()} offer", tag)
        else:
            ok = plan.set_contract(g, PRIORITY_OFFER, f"JR's accepted {kind.lower()}", tag,
                                   contract=offer_contract(o, plan.target))
        plan.db["offers"].append({"tag": tag, "id": o["id"], "user": True})


def step_drift(plan, report, stored, kept_retirees=frozenset()):
    """Corrective edits for drift_check's report: Project Mu's version is written back."""
    if plan.stage != OFFSEASON_START and report.get("salary_cap"):
        entry = report["salary_cap"][0]
        plan.league_cap_dollars = entry["expected"]
        salary_table_id = (plan.state or {}).get("salary_info_table_id") or (plan.snapshot.get("salary_cap") or {}).get("table_id")
        if salary_table_id is not None:
            raw_target = entry["expected"] // ce.MONEY_UNIT - ce.SALARY_CAP_OFFSET_UNITS
            plan.add_records([{"table": "SalaryInfo", "tableId": salary_table_id, "row": 0,
                               "set": {"TeamSalaryCap": raw_target}}])
        room_delta = (entry["expected"] - entry["found"]) // ce.MONEY_UNIT
        for team_index in plan.teams:
            plan._cap(team_index, room_delta, room_delta, 0)
        plan.counts["drift_salary_cap"] += 1
    ids = plan.pid_by_pgid
    by_pid = {pid: g for g, pid in ids.items()}
    retired_pgids = {g for g, p in plan.players.items() if p.get("status") == "Retired"}
    missing = []
    for e in report.get("rosters") or []:
        g = e.get("pgid") or by_pid.get(e.get("player_id"))
        if g is None or g not in plan.players:
            missing.append(e.get("player_id"))
            continue
        if e.get("field") == "player" or g in retired_pgids:
            continue                         # unknown to Project Mu, or a retirement (handled by its own step)
        exp, found = e.get("expected"), e.get("found")
        exp_i = plan.team_index.get(exp) if exp is not None else None
        found_i = plan.team_index.get(found) if found is not None else None
        if exp is None and found is not None:
            if plan.stage not in IN_SEASON and (plan.players[g].get("years_pro") or 0) == 0:
                plan.counts["drift_rookies_kept"] += 1      # Madden's draft signings: not undone here
                continue
            plan.release_player(g, PRIORITY_DRIFT, "drift: Madden signed him")
        elif exp is not None and found is None:
            st = stored.get(e.get("player_id"))
            if st and st[1] + st[0]["length"] - 1 < plan.target:
                continue                     # his deal ended: an expiry, not a cut
            if st and st[3] == "ACTIVE":
                c, start = st[0], st[1]
                y = save_year(plan.season, plan.stage) - start
                if not 0 <= y < c["length"]:
                    continue
                rest = dict(c, length=c["length"] - y, current_year=0, salary_by_year=c["salary_by_year"][y:],
                            bonus_by_year=c["bonus_by_year"][y:])
                plan.sign_player(g, exp_i, "Roster", rest, PRIORITY_DRIFT, "drift: Madden released him", offset=0)
            else:
                plan.sign_player(g, exp_i, "PracticeSquad", None, PRIORITY_DRIFT, "drift: Madden released him")
        elif exp_i is not None and found_i is not None and exp_i != found_i:
            plan.trade_player(g, exp_i, PRIORITY_DRIFT, "drift: Madden traded him")
    if missing:
        plan.warn(f"drift: {len(missing)} rostered players Project Mu stores aren't in the save; not restored "
                  f"(first: {missing[:5]})")
    contract_pids = {e.get("player_id") for e in report.get("contracts") or [] if e.get("player_id") is not None}
    for pid in sorted(contract_pids):
        g = by_pid.get(pid)
        st = stored.get(pid)
        if g is None or not st or st[3] != "ACTIVE" or plan.roster_status(g)[0] != "Signed":
            continue
        c = st[0]
        cy = c["current_year"] + (save_year(plan.season, plan.stage) - plan.calendar)
        if not 0 <= cy < c["length"]:
            continue
        m = ce.to_madden(dict(c, current_year=cy))
        block = {"Length": m["Length"], "CurrentYear": cy}
        for i in range(plan.slots):
            block[f"SalaryYear{i}"] = m.get(f"SalaryYear{i}", 0)
        for i in range(plan.slots):
            block[f"BonusYear{i}"] = m.get(f"BonusYear{i}", 0)
        old = snapshot_block(plan.players[g].get("contract"))
        if old and all(old.get(k, 0) == v for k, v in block.items()):
            continue
        plan.set_contract(g, PRIORITY_DRIFT, "drift: contract restored", block=block)
    charts = defaultdict(dict)
    for e in report.get("depth_charts") or []:
        team = plan.team_index.get(e.get("team_id"))
        if team is None:
            continue
        charts[team][e["field"]] = [by_pid.get(p) for p in e.get("expected") or [] if by_pid.get(p) is not None]
    for team, slots in charts.items():
        plan.depth_chart(team, slots, "DRIFT", PRIORITY_DRIFT)
    rows = defaultdict(dict)
    for e in report.get("ratings") or []:
        if e.get("pgid") is None or not isinstance(e.get("expected"), (int, float)) or e.get("found") is None:
            continue
        rows[e["pgid"]][e["field"]] = int(e["expected"]) - int(e["found"])
    plan.counts["drift_entries"] = sum(len(v or []) for v in report.values() if isinstance(v, list))
    return [{"pgid": g, "ratings_diff": d} for g, d in rows.items()]


def step_injuries(plan, prev, seed):
    """Injury durations, IR placement and activation (REGULAR_WEEK / PLAYOFF_WEEK).

    A mirrored LIVE week leaves the players whose injury fields the mirror decided alone (D12): the mirror's field
    edit stands, and a second duration from Madden's own clock would be a conflicting value."""
    for g, p in plan.players.items():
        if g in plan.mirror_players:
            continue
        status, team = plan.roster_status(g)
        if status != "Signed" or team is None or team >= FREE_AGENT_TEAM:
            continue
        inj = p.get("injury") or {}
        injured = inj.get("status") not in HEALTHY
        on_ir = bool(inj.get("injured_reserve"))
        pid = plan.pid(g)
        jr_ir = "IsInjuredReserve" in (plan.edits.get(g) or {}).get("set", {})   # JR's IR move decides
        if injured:
            weeks = injury_weeks(inj, prev.get(pid), plan.week, seed, g)
            fields = {"MinInjuryDuration": weeks, "MaxInjuryDuration": weeks}
            if weeks >= IR_MIN_WEEKS and not on_ir and not jr_ir:
                fields["IsInjuredReserve"] = True
                plan.counts["ir_place"] += 1
            plan.set_fields(g, fields)
            plan.counts["injury_durations"] += 1
            if pid is not None:
                plan.db["injuries"].append({"player_id": pid, "mu_weeks_out": weeks})
        elif on_ir and not jr_ir:
            plan.set_fields(g, {"IsInjuredReserve": False})
            plan.counts["ir_activate"] += 1


def step_legality(plan, limit, protect=frozenset()):
    """Releases the lowest-OVR healthy non-starters with no other edit planned (ties: biggest cut savings) until each
    team has at most `limit` active (non-IR) players."""
    for team, pgids in sorted(plan.rosters().items()):
        active = [g for g in pgids if not plan.on_ir(g)]
        excess = len(active) - limit
        if excess <= 0:
            continue
        starters = set()
        chart = plan.depth.get(team)
        if chart:
            for ids in chart["slots"].values():
                starters.update(ids[:1])
        cands = []
        for g in active:
            p = plan.players[g]
            if (g in starters or g in protect or g in plan.claimed or g in plan.edits
                    or g in plan.negotiating_pgids
                    or (p.get("injury") or {}).get("status") not in HEALTHY):
                continue
            room, _, _ = release_cap(snapshot_block(p.get("contract")))
            cands.append((p.get("overall") or 0, -room, g))
        for _, _, g in sorted(cands)[:excess]:
            plan.release_player(g, PRIORITY_STAGE, f"roster legality (at most {limit} active)")
            plan.counts["legality_release"] += 1


def step_coach_charts(plan, deps, cur, user_teams, jr_charts, schemes):
    """Coach depth charts for every team without a chart this write (JR's stored chart for a user team)."""
    rosters = plan.rosters()
    for team_index, team_id in sorted(plan.teams.items()):
        if team_index in plan.depth and plan.depth[team_index]["source"] == "JR":
            continue
        if team_id in user_teams and team_id in jr_charts:
            slots = {s: [plan.pgid(p) for p in ids if plan.pgid(p) is not None] for s, ids in jr_charts[team_id].items()}
            plan.depth_chart(team_index, slots, "JR_STORED", PRIORITY_JR)
            continue
        roster, injuries = [], {}
        for g in rosters.get(team_index, []):
            p = plan.players[g]
            r = p.get("ratings") or {}
            fields = (plan.edits.get(g) or {}).get("set") or {}
            # F1: a created player's donor record was just renamed/moved; the engine must chart him at his
            # post-edit position and injury state, not the spare free agent's.
            roster.append({"player_id": g, "position": fields.get("Position", p.get("position")),
                           "archetype": p.get("archetype"),
                           "overall": p.get("overall"), "ratings": r, "age": p.get("age"), "stamina": r.get("Stamina")})
            inj = p.get("injury") or {}
            status = fields.get("InjuryStatus", inj.get("status"))
            ir = fields.get("IsInjuredReserve", plan.on_ir(g))
            out = bool(ir) or status not in HEALTHY
            injuries[g] = {"out": out, "weeks": 1 if out else 0}
        if not roster:
            continue
        scheme = schemes.get(team_id) or {}
        adjustments = deps.chart_adjustments(cur, team_id, plan.season, plan.week, roster, scheme, injuries)
        if adjustments is None:
            chart = deps.staff_depth_chart(roster, scheme, injuries)
        else:
            chart = deps.staff_depth_chart(roster, scheme, injuries, score_adjustments=adjustments)
        # A mirrored week's real chart (already built from the roster as this write's heals and activations leave it,
        # S20) goes in front of the engine's and the engine fills the rest (NFL_WEEKLY_MIRROR_PLAN §2.9).
        override = deps.chart_override(team_index) if hasattr(deps, "chart_override") else None
        if override:
            from engines.nfl_mirror import depth as mirror_depth
            chart = mirror_depth.merge(override, chart)
        # MU_COACH outranks drift's restored chart: it is this week's coach decision.
        have = plan.depth.get(team_index)
        if have and have["source"] == "DRIFT":
            del plan.depth[team_index]
        if plan.depth_chart(team_index, chart, "MU_COACH", PRIORITY_STAGE):
            plan.db["charts"].append({"team_index": team_index, "team_id": team_id, "source": "MU_COACH"})


def step_drift_ratings(plan, deps, rows):
    """Rating drift written back (stages without progression only), skipping players this write releases."""
    released = set(plan.release)
    rows = [r for r in rows if r["pgid"] not in released]
    for e in deps.rating_edits(rows, plan.snapshot, {}) or []:
        plan.set_fields(e["pgid"], e.get("set") or {})
    plan.counts["drift_ratings_written"] = len(rows)


def step_moves(plan, moves, priority, label):
    """transactions_engine move dicts -> writer moves."""
    skipped_for = set()
    for m in moves or []:
        kind = m.get("kind")
        if kind == "RELEASE" and m.get("for_player_id") in skipped_for:
            plan.warn(f"{label}: skipping make-room RELEASE for player {m.get('player_id')} "
                      f"(claim/signing for {m.get('for_player_id')} was skipped)")
            continue
        g = plan.pgid(m.get("player_id"))
        team = plan.team_index.get(m.get("team_id"))
        if g is None:
            plan.warn(f"{label}: player {m.get('player_id')} has no madden_pgid ({kind})")
            if kind in ("SIGN", "WAIVER_CLAIM") and m.get("player_id") is not None:
                skipped_for.add(m.get("player_id"))
            continue
        tag = ("move", label, m.get("player_id"))
        reason = m.get("reason") or label
        if kind == "RELEASE":
            ok = plan.release_player(g, priority, reason, tag=tag)
        elif kind in ("SIGN", "WAIVER_CLAIM"):
            lst = m.get("list") or "Roster"
            ok = plan.sign_player(g, team, lst, m.get("contract"), priority, reason, tag=tag)
            if not ok and m.get("player_id") is not None:
                skipped_for.add(m.get("player_id"))
        elif kind in ("CONTRACT", "EXTENSION", "TAG", "OPTION"):
            if m.get("contract"):
                ok = plan.set_contract(g, priority, reason, tag=tag, contract=m["contract"])
            else:
                plan.note(tag, False, "no contract in move")
                ok = False
        elif kind == "TRADE":
            ok = plan.trade_player(g, team, priority, reason, tag=tag)
        elif kind == "PS_PROMOTE":
            ok = plan.change_list(g, "Roster", m.get("contract"), priority, reason, tag=tag, expect_team=team)
        elif kind == "PS_DEMOTE":
            ok = plan.change_list(g, "PracticeSquad", None, priority, reason, tag=tag, expect_team=team)
        elif kind == "LET_GO":
            ok = True                          # Madden frees expiring deals at FAPREP
        else:
            plan.warn(f"{label}: move kind {kind} not handled")
            continue
        if ok:
            plan.counts[f"{label}:{kind}"] += 1
            if m.get("waiver_demotion"):
                plan.counts[f"{label}:waiver_demotion"] += 1
        else:
            _, why = plan.results.get(tag, (False, "refused"))
            plan.warn(f"{label}: {kind} for {plan.name(g)} refused ({why})")


def _planner_pending(plan):
    """The league office's own moves already claimed in this plan, shaped as plan_retirement_edits' `pending` (its
    overlap check then covers Mu's moves too)."""
    out = {"release": [], "sign": [], "trade": [], "players": []}
    for g, (move, _, _) in sorted(plan.claimed.items()):
        if move == "release":
            out["release"].append(g)
        elif move == "sign":
            out["sign"].append({"pgid": g})
        elif move == "trade":
            out["trade"].append({"pgids": [g]})
    out["players"] = [{"pgid": g} for g in sorted(plan.edits)]
    return out


def _schema_version(plan):
    return (plan.snapshot.get("meta") or {}).get("reader_version")


def _apply_free_agent_flip(plan, out):
    """Restores each player plan_retirement_edits allowed by the proven legacy sequence: `FreeAgent`/32 in this
    write, left `("Retired", None)` in the view so nothing signs or cuts him before the next run's sign-back
    (RETIREMENT_WINDOW_SIGNING_RESTORE_PLAN §2.2). Returns the restored pgids."""
    done = []
    for e in (out.get("edits") or {}).get("players") or ():
        g = e["pgid"]
        plan.set_fields(g, {"ContractStatus": "FreeAgent", "TeamIndex": FREE_AGENT_TEAM})
        plan.view[g] = ("Retired", None)   # signable / movable only in a later write
        plan.image_overrides[g] = ("FreeAgent", FREE_AGENT_TEAM)
        done.append(g)
    return done


RETIRE_ACTIVE_SIGNED_OVR_MIN = 75
RETIRE_ACTIVE_SIGNED_MAX_AGE = 35


class ActiveRetirementGuards:
    """Q-d / F9 / JR-5 eligibility and positional-floor guards shared by step_retirements and tools.retirement_replay."""

    def __init__(self, players, *, view=None, ir=None, tagged_pgids=(), locked_pgids=(), user_team_indexes=(),
                 superseded_retired_pgids=()):
        if isinstance(players, dict):
            self.players = dict(players)
            self.superseded_retired_pgids = frozenset(superseded_retired_pgids or ())
        else:
            self.players = players_by_pgid(players, on_ambiguous="skip")
            self.superseded_retired_pgids = frozenset(
                superseded_retired_pgids or (g for g, _, _ in superseded_retired_rows(players))
            )
        self.view = dict(view) if view is not None else {
            g: (p.get("status"), p.get("team_index")) for g, p in self.players.items()
        }
        self.ir = dict(ir) if ir is not None else {
            g: bool((p.get("injury") or {}).get("injured_reserve")) for g, p in self.players.items()
        }
        self.tagged_pgids = frozenset(int(g) for g in (tagged_pgids or ()) if g is not None)
        self.locked_pgids = frozenset(int(g) for g in (locked_pgids or ()) if g is not None)
        self.user_team_indexes = frozenset(int(ti) for ti in (user_team_indexes or ()) if ti is not None)
        self.roster_pos_counts = Counter()
        self.all_pos_counts = Counter()
        self._init_counts()

    def _init_counts(self):
        from engines.gm_direction import position_group
        for pg, (st, ti) in self.view.items():
            # JR-5: exclude IR players from positional floors
            if self.ir.get(pg):
                continue
            if ti is None or ti >= FREE_AGENT_TEAM or st not in ("Signed", "PracticeSquad", "Expiring"):
                continue
            grp = position_group(ls.position((self.players.get(pg) or {}).get("position")))
            if grp is None:
                continue
            self.all_pos_counts[(ti, grp)] += 1
            if st in ("Signed", "Expiring"):
                self.roster_pos_counts[(ti, grp)] += 1

    @classmethod
    def from_plan(cls, plan, *, user_team_indexes=()):
        return cls(
            plan.players,
            view=plan.view,
            ir=plan.ir,
            tagged_pgids=plan.tagged_pgids,
            locked_pgids=plan.locked_pgids,
            user_team_indexes=user_team_indexes,
            superseded_retired_pgids=getattr(plan, "superseded_retired_pgids", ()),
        )

    @classmethod
    def from_snapshot(cls, snapshot, *, user_team_indexes=()):
        teams = snapshot.get("teams") or ()
        tagged = {t["franchise_tagged_pgid"] for t in teams if t.get("franchise_tagged_pgid") is not None}
        locked = {g for t in teams for g in (t.get("locked_pgids") or ()) if g is not None}
        return cls(
            snapshot.get("players") or (),
            tagged_pgids=tagged,
            locked_pgids=locked,
            user_team_indexes=user_team_indexes,
        )

    def clone(self):
        copy = self.__class__.__new__(self.__class__)
        copy.players = self.players
        copy.view = dict(self.view)
        copy.ir = dict(self.ir)
        copy.tagged_pgids = self.tagged_pgids
        copy.locked_pgids = self.locked_pgids
        copy.user_team_indexes = self.user_team_indexes
        copy.superseded_retired_pgids = self.superseded_retired_pgids
        copy.roster_pos_counts = Counter(self.roster_pos_counts)
        copy.all_pos_counts = Counter(self.all_pos_counts)
        return copy

    def check(self, pgid, player=None, *, status=None, team=None, is_ir=None):
        from engines.gm_direction import SLOTS as RETIRE_ACTIVE_POSITION_FLOORS, position_group
        p = player if player is not None else (self.players.get(pgid) or {})
        if status is None or team is None:
            v_st, v_ti = self.view.get(pgid, (p.get("status"), p.get("team_index")))
            if status is None:
                status = v_st
            if team is None:
                team = v_ti
        if pgid in self.superseded_retired_pgids and (
            status == "Retired" or (player is not None and player.get("status") == "Retired")
        ):
            return "recycled_pgid"
        if is_ir is None:
            is_ir = self.ir.get(pgid, bool((p.get("injury") or {}).get("injured_reserve")))
        if pgid in self.tagged_pgids or pgid in self.locked_pgids:
            return "tagged_or_locked"
        rostered = status in ("Signed", "PracticeSquad", "Expiring") and team is not None and team < FREE_AGENT_TEAM
        if rostered and team in self.user_team_indexes:
            return "user_team"
        ovr = p.get("overall") if p.get("overall") is not None else p.get("overall_rating")
        age = p.get("age")
        # JR-C / JR-5: protect OVR >= 75 on Expiring players as well as Signed (age < 35)
        if (status in ("Signed", "Expiring") and not isinstance(ovr, bool)
                and isinstance(ovr, (int, float)) and ovr >= RETIRE_ACTIVE_SIGNED_OVR_MIN
                and not isinstance(age, bool) and isinstance(age, int) and age < RETIRE_ACTIVE_SIGNED_MAX_AGE):
            return "signed_ovr_75"
        grp = position_group(ls.position(p.get("position"))) if rostered else None
        floor = RETIRE_ACTIVE_POSITION_FLOORS.get(grp, 0) if grp else 0
        if rostered and floor > 0 and not is_ir:
            cur_cnt = (self.roster_pos_counts[(team, grp)]
                       if status in ("Signed", "Expiring") else self.all_pos_counts[(team, grp)])
            if cur_cnt <= floor:
                return "position_floor"
        return None

    def record_retire(self, pgid, player=None, *, status=None, team=None, is_ir=None):
        from engines.gm_direction import position_group
        p = player if player is not None else (self.players.get(pgid) or {})
        if status is None or team is None:
            v_st, v_ti = self.view.get(pgid, (p.get("status"), p.get("team_index")))
            if status is None:
                status = v_st
            if team is None:
                team = v_ti
        if is_ir is None:
            is_ir = self.ir.get(pgid, bool((p.get("injury") or {}).get("injured_reserve")))
        rostered = status in ("Signed", "PracticeSquad", "Expiring") and team is not None and team < FREE_AGENT_TEAM
        grp = position_group(ls.position(p.get("position"))) if rostered else None
        if rostered and grp is not None and not is_ir:
            self.all_pos_counts[(team, grp)] -= 1
            if status in ("Signed", "Expiring"):
                self.roster_pos_counts[(team, grp)] -= 1


def step_retirements(plan, seed, deps=None, cur=None, authority=None, prior_image=None, source_fingerprint=None):
    """The decision stage (RETIREMENT_WINDOW_PLAN §2.1): Madden's retirements recorded, and un-retired where
    deps.retirement_decision (today's keep_retired unless the switchboard's retirement feature says otherwise) keeps
    them. Without a proven authority covering this stage a keep is un-retired as a free agent (the legacy writer);
    with one it goes through plan_retirement_edits and keeps the previous run's status and team. Returns the
    decision record {"decided": {pgid: {player_id, keep, reason}}, "restored": [...], "blocked": [...]}."""
    decided, kept, rows = {}, [], {}
    for g, ret_p, live_p in sorted(getattr(plan, "superseded_retired", ()) or (), key=lambda x: x[0]):
        ret_pid = plan.retiree_pid(ret_p) if hasattr(plan, "retiree_pid") else None
        ret_name = f"{ret_p.get('first_name', '')} {ret_p.get('last_name', '')}".strip() or f"pgid {g}"
        live_name = f"{live_p.get('first_name', '')} {live_p.get('last_name', '')}".strip() or f"pgid {g}"
        reason = f"retired on recycled pgid {g} (now held by {live_name}, {live_p.get('status')}); no save edit"
        decided[str(g)] = {"player_id": ret_pid, "keep": False, "reason": reason, "recycled_pgid": True}
        plan.warn(f"{ret_name}: {reason}")
        if ret_pid is not None:
            plan.db["retirements"].append({"player_id": ret_pid, "mu_keep": False, "reason": reason})
            plan.counts["retired_by_madden"] += 1
            plan.counts["retired_recycled_pgid"] += 1
    for g, p in sorted(plan.players.items()):
        if p.get("status") != "Retired":
            continue
        keep, reason = (keep_retired(p, plan.season, seed) if deps is None
                        else deps.retirement_decision(cur, p, plan.season, seed))
        pid = plan.pid(g)
        decided[str(g)] = {"player_id": pid, "keep": bool(keep), "reason": reason}
        if pid is None:
            plan.warn(f"{plan.name(g)}: retired but not in players (no madden_pgid); not recorded")
            continue
        rows[g] = {"player_id": pid, "mu_keep": keep, "reason": reason}
        plan.db["retirements"].append(rows[g])
        plan.counts["retired_by_madden"] += 1
        if keep:
            kept.append(g)
    restored, blocked = [], []
    auth = rw.authority_for_run(authority, source_save_hash=source_fingerprint, schema_version=_schema_version(plan))
    if kept and auth and plan.stage in auth["stages"]:
        snap = rw.planner_snapshot(list(plan.players.values()), source_save_hash=source_fingerprint,
                                   stage=plan.stage, schema_version=_schema_version(plan),
                                   prior_image=prior_image or {}, pending=_planner_pending(plan))
        reqs = [{"decision_id": f"decision:{plan.season}:{g}", "pgid": g, "action": rw.KEEP_ACTION,
                 "state": rw.DEFAULT_CAREER_STATE} for g in kept]
        out = plan_retirement_edits(snap, reqs, auth)
        for g in _apply_free_agent_flip(plan, out):
            plan.counts["unretired"] += 1
            restored.append({"pgid": g, "player_id": plan.pid(g), "kind": "DECIDED_KEEP",
                             "restore": "free_agent",
                             "set": {"status": "FreeAgent", "team_index": FREE_AGENT_TEAM}})
        for c in out["conflicts"]:
            g = c["pgid"]
            blocked.append({"pgid": g, "player_id": plan.pid(g), "kind": "DECIDED_KEEP", "reasons": c["reasons"]})
            rows[g].update(mu_keep=False, reason=f"window:blocked:{plan.stage}:{c['reasons'][0]}")
            plan.warn(f"{plan.name(g)}: kept by the retirement decision but not restored ({', '.join(c['reasons'])})")
    else:
        for g in kept:
            plan.set_fields(g, {"ContractStatus": "FreeAgent", "TeamIndex": FREE_AGENT_TEAM})
            plan.view[g] = ("Retired", None)   # signable only in a later write
            plan.image_overrides[g] = ("FreeAgent", FREE_AGENT_TEAM)
            plan.counts["unretired"] += 1
    active_retired = []
    skipped_active = Counter()
    if deps is not None and hasattr(deps, "active_retirement_decision"):
        min_age_fn = getattr(deps, "active_retirement_min_age", None)
        min_age = min_age_fn() if min_age_fn is not None else 24
        if min_age is not None:
            user_fn = getattr(deps, "user_team_ids", None)
            user_ids = (user_fn(cur) or set()) if user_fn is not None else set()
            user_idx = frozenset(i for i, t in plan.teams.items() if t in user_ids)
            guards = ActiveRetirementGuards.from_plan(plan, user_team_indexes=user_idx)
            bind_guards = getattr(deps, "bind_active_guards", None)
            note_blocked = getattr(deps, "record_active_guard_blocked", None)
            if callable(bind_guards):
                bind_guards(guards.clone())
            try:
                for g, p in sorted(plan.players.items()):
                    status, team = plan.roster_status(g)
                    if status not in ("Signed", "PracticeSquad", "FreeAgent", "Expiring"):
                        continue
                    age = p.get("age")
                    if isinstance(age, bool) or not isinstance(age, int) or age < min_age:
                        continue
                    # NF-2: ask the policy first; apply guards only to retire picks
                    retire, reason = deps.active_retirement_decision(cur, p, plan.season, seed)
                    if not retire:
                        continue
                    is_ir = plan.on_ir(g)
                    block_reason = guards.check(g, p, status=status, team=team, is_ir=is_ir)
                    if block_reason is not None:
                        skipped_active[block_reason] += 1
                        if callable(note_blocked):
                            note_blocked(p, block_reason)
                        continue
                    if plan.retire_player(g, PRIORITY_STAGE, reason, tag=f"retire-active:{g}"):
                        guards.record_retire(g, p, status=status, team=team, is_ir=is_ir)
                        pid = plan.pid(g)
                        if pid is None:
                            plan.warn(f"{plan.name(g)}: retired by active policy but not in players (no madden_pgid); not recorded")
                        else:
                            plan.db["retirements"].append({
                                "player_id": pid,
                                "mu_keep": False,
                                "madden_retired": False,
                                "reason": reason,
                            })
                        decided[str(g)] = {"player_id": pid, "keep": False, "reason": reason}
                        active_retired.append({"pgid": g, "player_id": pid, "status": status, "reason": reason})
            finally:
                if callable(bind_guards):
                    bind_guards(None)
    out_rec = {"decided": decided, "restored": restored, "blocked": blocked, "active_retired": active_retired}
    if skipped_active:
        out_rec["active_skipped"] = dict(skipped_active)
    return out_rec


def step_retirement_window(plan, deps, cur, source_fingerprint, inputs, authority):
    """A later offseason stop (RETIREMENT_WINDOW_PLAN §2.3-2.5): native retirements the decision stage didn't decide
    (and keeps Madden retired again, once) are restored through the default-deny planner with the run's authority;
    without one they are recorded and reported only. Players who vanished since the previous run are recorded
    (rostered) and reported. Returns the window record (classify's report plus restored / blocked)."""
    user_ids = deps.user_team_ids(cur) or set()
    user_idx = frozenset(i for i, t in plan.teams.items() if t in user_ids)
    report = rw.classify(list(plan.players.values()), stage=plan.stage, wave=plan.wave, season=plan.season,
                         decided=inputs.get("decided") or {}, prior_image=inputs.get("prior_image"),
                         prior_stop=inputs.get("prior_stop"), window_restores=inputs.get("window_restores") or {},
                         user_team_indexes=user_idx)
    schema = _schema_version(plan)
    auth = rw.authority_for_run(authority, source_save_hash=source_fingerprint, schema_version=schema)
    snap = rw.planner_snapshot(list(plan.players.values()), source_save_hash=source_fingerprint, stage=plan.stage,
                               schema_version=schema, prior_image=inputs.get("prior_image") or {},
                               pending=_planner_pending(plan))
    out = plan_retirement_edits(snap, rw.restore_requests(report), auth)
    by_pgid = {r["pgid"]: r for r in report["restore"]}
    stage = plan.stage
    restored, blocked = [], []

    def record(g, keep, reason, player_id=None):
        pid = player_id if player_id is not None else plan.pid(g)
        if pid is None:
            plan.warn(f"retirement window: pgid {g} not in players (no madden_pgid); not recorded")
            return
        plan.db["retirements"].append({"player_id": pid, "mu_keep": keep, "reason": reason})

    for g in _apply_free_agent_flip(plan, out):
        plan.counts["window_restored"] += 1
        plan.counts["window_free_agent"] += 1
        restored.append(dict(by_pgid.get(g, {"pgid": g}), player_id=plan.pid(g), name=plan.name(g),
                             restore="free_agent"))
        record(g, True, f"window:restored:{stage}")
        if plan.stage == "CUTDOWN":
            plan.warn(f"{plan.name(g)}: restore_at_last_stop (this free agent is signed at the week-1 advance, "
                      "after the free-agent purge; he may not survive)")
    for c in out["conflicts"]:
        g = c["pgid"]
        blocked.append(dict(by_pgid.get(g, {"pgid": g}), player_id=plan.pid(g), name=plan.name(g),
                            reasons=c["reasons"]))
        record(g, False, f"window:blocked:{stage}:{c['reasons'][0]}")
        plan.warn(f"retirement window {report['stop']}: {plan.name(g)} retired by Madden, not restored "
                  f"({', '.join(c['reasons'])})")
    for c in report["conflicts"]:
        c["name"] = plan.name(c["pgid"])
        reason = "re_retired_again" if c["kind"] == "RE_RETIRED_AGAIN" else c["kind"].lower()
        record(c["pgid"], False, f"window:conflict:{stage}:{reason}")
        plan.warn(f"retirement window {report['stop']}: {c['name']} {c['kind']} ({c['reason']}); left retired")
    vanished = report["vanished"]
    pids = {v["pgid"]: plan.pid(v["pgid"]) for v in vanished}
    names = (deps.player_names(cur, [p for p in pids.values() if p is not None]) or {}) if vanished else {}
    for v in vanished:
        pid = pids[v["pgid"]]
        v["player_id"], v["name"] = pid, names.get(pid) or f"pgid {v['pgid']}"
        if v["kind"] == "VANISHED_ROSTERED":
            record(v["pgid"], False, f"window:vanished:{stage}", pid)
            plan.warn(f"retirement window {report['stop']}: {v['name']} (team {v['last']['team_index']}) vanished "
                      "since the previous run (retired and purged in one advance): unrecoverable")
    plan.counts["window_blocked"] += len(blocked)
    plan.counts["window_conflicts"] += len(report["conflicts"])
    plan.counts["window_vanished_rostered"] += sum(1 for v in vanished if v["kind"] == "VANISHED_ROSTERED")
    prior_decided = {str(k): v for k, v in (inputs.get("decided") or {}).items()}
    for g, ret_p, live_p in sorted(getattr(plan, "superseded_retired", ()) or (), key=lambda x: x[0]):
        d = prior_decided.get(str(g))
        if d is not None and d.get("keep") is False:
            continue
        ret_pid = plan.retiree_pid(ret_p) if hasattr(plan, "retiree_pid") else None
        ret_name = f"{ret_p.get('first_name', '')} {ret_p.get('last_name', '')}".strip() or f"pgid {g}"
        live_name = f"{live_p.get('first_name', '')} {live_p.get('last_name', '')}".strip() or f"pgid {g}"
        reason = f"retired on recycled pgid {g} (now held by {live_name}, {live_p.get('status')}); no save restore"
        plan.warn(f"retirement window {report['stop']}: {ret_name}: {reason}")
        plan.counts["window_recycled_pgid"] += 1
        if ret_pid is not None:
            record(g, False, f"window:recycled_pgid:{stage}", player_id=ret_pid)
    return dict(report, role="window", restored=restored, blocked=blocked)


def step_restore_retirees(plan, kept, stored):
    """Signs a kept retiree (now a free agent) back to his old team when his stored contract runs into the league
    year (RETIREMENT_WINDOW_SIGNING_RESTORE_PLAN §2.2). No stored contract leaves him a free agent and warns."""
    superseded = getattr(plan, "superseded_retired_pgids", ()) or ()
    for pid in sorted(kept):
        g = plan.pgid(pid)
        if g is None:
            continue
        if g in superseded or g in plan.mismatched_pgids:
            plan.warn(f"restore retiree pid {pid} (pgid {g}): pgid recycled or mismatched; no save edit")
            continue
        if plan.roster_status(g)[0] != "FreeAgent":
            continue
        st = stored.get(pid)
        y = plan.target - st[1] if st else None
        if not st or st[2] not in plan.team_index or not 0 <= y < st[0]["length"]:
            plan.warn(f"{plan.name(g)}: no_restorable_contract (kept retiree has no stored contract running into "
                      f"{plan.target}; left a free agent)")
            continue
        c, start, team_id = st[0], st[1], st[2]
        rest = dict(c, length=c["length"] - y, current_year=0, salary_by_year=c["salary_by_year"][y:],
                    bonus_by_year=c["bonus_by_year"][y:])
        if plan.sign_player(g, plan.team_index[team_id], "Roster", rest, PRIORITY_STAGE,
                            "kept retiree back to his team"):
            plan.counts["restored_retirees"] += 1


def step_promoted_ps(plan, ps_ids):
    """Contracts for the practice-squad players Madden signed to the active roster at the offseason start."""
    cap = getattr(plan, "league_cap_dollars", None) or league_cap(getattr(plan, "state", None), getattr(plan, "snapshot", None))
    for pid in sorted(ps_ids):
        g = plan.pgid(pid)
        if g is None or plan.roster_status(g)[0] != "Signed" or not (plan.players[g].get("contract")):
            continue
        accrued = max(0, (plan.players[g].get("years_pro") or 0) + 1)
        salary = ce.minimum_salary(accrued, cap)
        c = te.make_contract(salary, 1, "MINIMUM", plan.target, bonus_share=0.0, guar_share=0.0)
        if plan.set_contract(g, PRIORITY_STAGE, "practice-squad player Madden promoted: 1-year minimum", contract=c):
            plan.counts["ps_promoted_contracts"] += 1


def league_cap_units(state, snapshot=None) -> int | None:
    """The decoded $10,000-unit salary cap from the save state or snapshot, or None if unknown."""
    if state and state.get("salary_cap") is not None:
        return int(state["salary_cap"])
    if snapshot and isinstance(snapshot.get("salary_cap"), dict):
        sc = snapshot["salary_cap"].get("team_salary_cap")
        if sc is not None:
            return int(sc)
    return None


def league_cap(state, snapshot=None):
    """The league cap in dollars: SalaryInfo.TeamSalaryCap ($10,000 units) when known, else the reference cap."""
    units = league_cap_units(state, snapshot)
    return units * ce.MONEY_UNIT if units is not None else ce.CBA["REFERENCE_CAP"]


def step_salary_cap(plan, deps, cur):
    """Annual salary cap rollover at OFFSEASON_START: computes next_cap, writes SalaryInfo.TeamSalaryCap,
    and shifts team cap rooms."""
    caps = deps.league_caps(cur) if hasattr(deps, "league_caps") else {}
    prev_cap = caps.get(plan.season) or plan.league_cap_dollars
    league_id = (plan.snapshot.get("franchise") or {}).get("league_id")
    seed_str = ce.cap_seed(league_id)
    target_cap = ce.next_cap(prev_cap, plan.target, seed_str)
    plan.league_cap_dollars = target_cap

    salary_table_id = (plan.state or {}).get("salary_info_table_id") or (plan.snapshot.get("salary_cap") or {}).get("table_id")
    target_units = target_cap // ce.MONEY_UNIT
    save_units = league_cap_units(plan.state, plan.snapshot)
    if salary_table_id is not None and save_units is not None and target_units != save_units:
        plan.add_records([{"table": "SalaryInfo", "tableId": salary_table_id, "row": 0,
                           "set": {"TeamSalaryCap": target_units - ce.SALARY_CAP_OFFSET_UNITS}}])
        delta = target_units - save_units
        for team_index in plan.teams:
            plan._cap(team_index, delta, delta, 0)
        plan.counts["salary_cap_updated"] = 1

    plan.db["salary_cap"] = {
        "season": plan.target,
        "prev_cap": prev_cap,
        "cap": target_cap,
        "madden_cap": save_units * ce.MONEY_UNIT if save_units is not None else None,
        "growth_pct": round((target_cap - prev_cap) / prev_cap * 100, 2) if prev_cap else 0.0,
        "seed": seed_str,
    }


def _staff_table(cur, name):
    """True when a coach-write table is in the database (the migrations may not be applied)."""
    cur.execute(f"SELECT to_regclass('{name}') IS NOT NULL")
    row = cur.fetchone()
    return bool(row and row[0])


def _staff_contract_block(cur, team_id, staff_kind, person_id):
    """The active staff_contracts row in the writer's field names, or None when there is no live deal to copy.
    The same rule engines.coach_save_sync applies to its own assign edits."""
    if team_id is None or person_id is None or not _staff_table(cur, "staff_contracts"):
        return None
    cur.execute("""SELECT total_years, annual_salary, remaining_years FROM staff_contracts
                   WHERE team_id = %s AND person_kind = %s AND person_id = %s AND remaining_years > 0
                   ORDER BY signed_season DESC, id DESC""", (team_id, staff_kind, person_id))
    row = cur.fetchone()
    if not row:
        return None
    total, salary, remaining = row
    if not remaining:
        return None
    return {"ContractLength": int(total or 0),
            "ContractSalary": max(0, int(round((salary or 0) / MADDEN_MONEY_UNIT))),
            "ContractYearsRemaining": int(remaining or 0)}


def _portrait_updates(cur, plan, snapshot, staff):
    """Assigns that push the portrait pack's queued field updates onto the save (COACH_SAVE_WRITES_PLAN §2.8).

    tools/coach_portrait_pack.py leaves `portrait_id` and `portrait_status = 'PACKED'` (later 'INSTALLED') on the
    profiles it packed; the next league office write puts that id on the save record as `Portrait = <id>` with
    `Portrait_Force_Silhouette = false`. An assign already planned for the same coach gets the set merged into it;
    a coach whose seat is already right gets an assign of his own (an assign is a write of the Coach record, and the
    writer needs the seat and contract it already holds). Returns (assign actions added, what was reported).
    Only an INSTALLED profile reaches the save: a portrait ID whose texture is not in the user's game yet draws
    who-knows-what, and Portrait 0 drew nothing at all, so the silhouette is the safe state until JR installs the pack
    (audit B10, 2026-11-10; plan D5)."""
    if not _staff_table(cur, "coach_madden_profiles"):
        return [], [], []
    cur.execute("""SELECT person_kind, person_id,
                          NULLIF(TRIM(COALESCE(first_name, '') || ' ' || COALESCE(last_name, '')), ''),
                          presentation_id, portrait_id
                     FROM coach_madden_profiles
                    WHERE portrait_id IS NOT NULL AND portrait_id > 0
                      AND portrait_status = 'INSTALLED'
                    ORDER BY presentation_id""")
    profiles = [dict(zip(("person_kind", "person_id", "person", "presentation_id", "portrait_id"), row))
                for row in cur.fetchall()]
    if not profiles:
        return [], [], []
    save_coaches = {c.get("pgid"): c for c in snapshot.get("coaches") or []}
    seats = {}
    for seat in snapshot.get("staff") or []:
        for key, position in STAFF_POSITION.items():
            if seat.get(key) is not None:
                seats[seat[key]] = (seat.get("team_index"), position)
    by_pgid = {a["pgid"]: a for a in staff if a.get("action") == "assign"}
    added, portrait_report, skipped = [], [], []
    for p in profiles:
        pgid, portrait_id = p["presentation_id"], int(p["portrait_id"])
        coach = save_coaches.get(pgid)
        if coach is None:
            continue                     # not in this save yet: a create carries the profile's portrait
        if coach.get("portrait") == portrait_id:
            continue                     # the record already carries the packed portrait
        extra = {"Portrait": portrait_id, "Portrait_Force_Silhouette": False}
        have = by_pgid.get(pgid)
        if have is not None:             # a seat change is planned for him: ride the set on that assign
            have["set"] = {**(have.get("set") or {}), **extra}
            portrait_report.append(dict(p, action="assign"))
            continue
        seat = seats.get(pgid)
        if seat is None:
            skipped.append({"person": p.get("person") or f"pgid {pgid}",
                            "reason": "packed portrait but not in a seat, so no assign to carry it"})
            continue
        team_index, position = seat
        contract = _staff_contract_block(cur, plan.teams.get(team_index), STAFF_KIND[position], p["person_id"])
        if not contract or contract["ContractLength"] < 1:
            skipped.append({"person": p.get("person") or f"pgid {pgid}",
                            "reason": "packed portrait but no live staff contract to assign"})
            continue
        action = {"action": "assign", "pgid": pgid, "team_index": team_index, "position": position,
                  "contract": contract, "set": extra}
        added.append(action)
        portrait_report.append(dict(p, action="assign"))
    return added, portrait_report, skipped


def step_staff(plan, cur, snapshot):
    """Plan the save's "staff" block for the league year (COACH_SAVE_WRITES_PLAN §2.6): engines.coach_save_sync's
    release / assign / create actions, plus the portrait pack's queued Portrait field updates (§2.8). Skipped seats
    (an unfinished hiring cycle, a wanted coach with no profile row) are reported as warnings, never swallowed."""
    if not snapshot.get("staff"):
        return                        # a snapshot without staff seats (older reader) plans nothing
    from engines import coach_save_sync
    result = coach_save_sync.plan_staff_edits(cur, snapshot, plan.target)
    staff = list(result.get("staff") or [])
    portraits, portrait_report, portrait_skipped = _portrait_updates(cur, plan, snapshot, staff)
    staff.extend(portraits)
    plan.staff = staff
    plan.staff_info = {"report": list(result.get("report") or []) + portrait_report,
                       "skipped": list(result.get("skipped") or []) + portrait_skipped,
                       "portraits": portrait_report}
    plan.db["staff"] = {**plan.staff_info, "target_season": plan.target}
    for skip in result.get("skipped") or []:
        who = skip.get("team") or skip.get("team_index")
        role = skip.get("role") or "/".join(skip.get("roles") or []) or ""
        person = skip.get("person")
        plan.warn(f"staff write skipped {who}{f' {role}' if role else ''}"
                  f"{f' {person}' if person else ''}: {skip.get('reason')}")
    for skip in portrait_skipped:
        plan.warn(f"staff portrait skipped {skip['person']}: {skip['reason']}")


def _tryout_edit_needed(snapshot, pgid, fields):
    """True when the save snapshot's player differs on Position or PlayerType from the tryout edit (F4/F6)."""
    players = (snapshot or {}).get("players") or []
    player = next((p for p in players if p.get("pgid") == pgid), None)
    if player is None:
        return True
    if "Position" in fields and player.get("position") != fields["Position"]:
        return True
    if "PlayerType" in fields and player.get("archetype") != fields["PlayerType"]:
        return True
    return False


def _merge_tryout_edits(plan, tryout_edits, names, refused):
    """Merge the writable tryout edits into this write's players edits via Plan.set_fields (or the stand-in
    `plan.edits` for minimal callers). Returns (accepted_pgids, player_types, save_edits); a refused merge is
    appended to `refused` and its prospect is NOT accepted (F4: a refused move must not change the board)."""
    from pipeline import save_tryouts
    accepted_pgids, player_types = [], {}
    save_edits = 0
    setter = getattr(plan, "set_fields", None)
    for pgid, fields in save_tryouts.writable_edits(tryout_edits):
        if callable(setter):
            tag = f"combine_tryout:{pgid}"
            if not setter(pgid, fields, tag=tag):
                results = getattr(plan, "results", None) or {}
                reason = (results.get(tag) or (False, "not applied"))[1]
                refused.append({"pgid": pgid, "name": names.get(str(pgid)), "to_position": fields.get("Position"),
                                "archetype": fields.get("PlayerType"), "reason": reason})
                log.warning("tryout save edit refused: %s: %s", names.get(str(pgid)) or pgid, reason)
                continue
        else:
            # Minimal plan stand-ins (tests, scratch callers): the same writers-edit shape and disagreement guard
            edits = getattr(plan, "edits", None)
            if edits is None:
                edits = {}
                plan.edits = edits
            entry = edits.get(pgid) or {"set": {}, "contract": None}
            for k, v in fields.items():
                if k in entry["set"] and entry["set"][k] != v:
                    raise CompositionError(
                        f"pgid {pgid} {k}: planned {entry['set'][k]!r} and {v!r} in the same write")
            entry["set"].update(fields)
            edits[pgid] = entry
        accepted_pgids.append(pgid)
        player_types[str(pgid)] = fields.get("PlayerType")
        save_edits += 1
    return accepted_pgids, player_types, save_edits


def step_combine_tryouts(plan, cur, dry_run=False):
    """Combine position tryouts (POSITION_TRYOUTS_PLAN §2.4-§2.5; PROJECT_SPEC §3.3g, §2.21a): after the COMBINE
    stage's own work, plan the coming class's tryouts, merge each moved prospect's Position and PlayerType
    (pipeline.save_tryouts.edits_for, keyed by pgid) into the stage's single save_writer document, and record them
    (the COMBINE scout_events rows, the draft_prospects position/OVR move and the board re-rank). The save edits are
    built before anything is recorded: only a move whose edit is accepted is written to the board, so a refused
    move changes neither the DB nor the save (F4). Idempotent: when the class's tryout events already exist, every
    stored tryout is compared with the save snapshot and its Position/PlayerType edit is carried when they differ
    (a retry after a refused write, F4; a reverted save, D7/F6), and a reverted board is re-applied from the stored
    events; a save that already matches adds no edits and no second event. A class with no candidates logs
    \"no combine tryouts\" and writes nothing; a dry run prints the plan and writes nothing. A field already
    planned for the same player with a different value raises CompositionError (Plan.set_fields' guard)."""
    from pipeline import save_tryouts
    from pipeline import scouting_tryouts
    draft_season = plan.season + 1
    if not scouting_tryouts.tables_installed(cur):
        log.warning("combine tryouts skipped: the scouting migration isn't applied")
        plan.db["combine_tryouts"] = {"draft_season": draft_season, "candidates": 0, "written": 0,
                                      "skipped": "scouting migration absent"}
        return plan.db["combine_tryouts"]
    stored = scouting_tryouts.stored_tryouts(cur, draft_season)
    if stored:
        rows = scouting_tryouts._read_rows(cur, draft_season)
        moves = scouting_tryouts.moves_from_stored(cur, draft_season, stored, rows)
        reapplied = scouting_tryouts.reapply_stored(cur, draft_season, rows, moves, log=log.info)
        tryout_edits = save_tryouts.edits_for(moves, rows=rows, log_fn=log.warning)
        refused = list(tryout_edits.refused)
        names = {str(m.get("pgid")): m.get("name") for m in moves if m.get("pgid") is not None}
        snapshot = getattr(plan, "snapshot", None)
        if snapshot is not None:
            todo = [e for e in tryout_edits if _tryout_edit_needed(snapshot, e["pgid"], e.get("set") or {})]
        else:
            todo = []                      # a minimal stand-in plan has no snapshot: no save edits to compare
        _accepted, _types, save_edits = _merge_tryout_edits(plan, todo, names, refused)
        step = stored[0].get("step") or scouting_tryouts.combine_step(draft_season)
        summary = {"draft_season": draft_season, "candidates": len(moves), "written": 0, "moved": 0, "step": step,
                   "save_edits": save_edits, "refused": refused, "skipped_existing": True}
        if reapplied:
            summary["reapplied"] = reapplied
        plan.db["combine_tryouts"] = summary
        log.info("combine tryouts: class %s already has %d tryout event(s); re-applied %d board move(s), "
                 "%d save edit(s)", draft_season, len(stored), reapplied, save_edits)
        return summary
    result = scouting_tryouts.plan(cur, draft_season)
    candidates = list(result.get("candidates") or ())
    if not candidates:
        log.info("combine tryouts: no combine tryouts for class %s", draft_season)
        plan.db["combine_tryouts"] = {"draft_season": draft_season, "candidates": 0, "written": 0}
        return plan.db["combine_tryouts"]
    if dry_run:
        for candidate in candidates:
            log.info("combine tryout plan: %s %s -> %s (OVR %s -> %s)",
                     candidate.get("name") or candidate.get("prospect_key"), candidate.get("from_position"),
                     candidate.get("to_position"), candidate.get("ovr_before"), candidate.get("ovr_after"))
        plan.db["combine_tryouts"] = {"draft_season": draft_season, "candidates": len(candidates), "written": 0,
                                      "dry_run": True}
        return plan.db["combine_tryouts"]
    # The save edit values come from the same helper the CLI's `apply --save` uses. Build them first: refused
    # moves are reported only and must not change the board either (F4).
    tryout_edits = save_tryouts.edits_for(candidates, rows=result.get("rows"), log_fn=log.warning)
    refused = list(tryout_edits.refused)
    names, by_pgid = {}, {}
    for candidate in candidates:
        if isinstance(candidate, dict) and candidate.get("pgid") is not None:
            pgid = candidate.get("pgid")
            if isinstance(pgid, str) and pgid.isdigit():
                pgid = int(pgid)
            names[str(pgid)] = candidate.get("name")
            by_pgid.setdefault(pgid, candidate)
    accepted_pgids, player_types, save_edits = _merge_tryout_edits(plan, tryout_edits, names, refused)
    accepted = set(accepted_pgids)
    writable_candidates = [c for c in candidates
                           if isinstance(c, dict) and c.get("pgid") is not None
                           and (int(c["pgid"]) if isinstance(c.get("pgid"), str) and c["pgid"].isdigit()
                                else c.get("pgid")) in accepted]
    if writable_candidates:
        rep = scouting_tryouts.record(cur, draft_season, result["step"], writable_candidates, apply=True,
                                      log=log.info, player_types=player_types)
    else:
        rep = {"written": 0, "skipped_existing": 0, "moved": 0, "step": result["step"]}
    plan.db["combine_tryouts"] = {"draft_season": draft_season, "candidates": len(candidates),
                                  "written": rep.get("written", 0), "moved": rep.get("moved", 0),
                                  "step": result.get("step"), "save_edits": save_edits,
                                  "refused": refused}
    return plan.db["combine_tryouts"]

def step_draft(plan, slots, boards, jr, seed, comp_schedule=None):
    """Plan every pick from the team boards (JR's from the war room) without writing signings at DRAFT (M-3557).
    Madden sims the draft at DRAFT -> UDFA, and `step_redraft` at UDFA overrides Madden's picks with
    these planned picks before UDFA runs. `comp_schedule` is the class's per-round comp-pick counts (index 0 = round 1;
    contracts_engine.round_for_overall_pick's shape), so a compensatory pick's `drafted_round` lands in its awarded
    round (3-7)."""
    prospects = {g: p for g, p in plan.players.items() if p.get("status") == "Draft"}
    by_name = defaultdict(list)
    for g, p in prospects.items():
        by_name[_name_key(p.get("first_name"), p.get("last_name"))].append(g)

    def find(name, pos):
        hits = by_name.get(_name_key(name), [])
        if len(hits) > 1 and pos:
            hits = [g for g in hits if ls.position(prospects[g].get("position")) == pos] or hits
        return hits[0] if hits else None

    board_pgids = {t: [g for g in (find(n, ps) for n, ps in rows) if g is not None] for t, rows in boards.items()}
    jr_pgids = {n: find(*v) for n, v in jr.items() if find(*v) is not None}
    order = {d["pgid"]: (d.get("initial_draft_rank") if d.get("initial_draft_rank") is not None else 10 ** 6)
             for d in plan.snapshot.get("draft_class") or []}
    fallback = sorted(prospects, key=lambda g: (order.get(g, 10 ** 6), -(prospects[g].get("overall") or 0), g))
    picks = choose_picks(slots, board_pgids, jr_pgids, fallback)
    cap = getattr(plan, "league_cap_dollars", None) or league_cap(getattr(plan, "state", None), getattr(plan, "snapshot", None))
    planned = []
    comps = list(comp_schedule or ()) + [0] * 7
    for pk in picks:
        team = plan.team_index.get(pk["team_id"])
        c = ce.rookie_contract(min(max(1, pk["overall_pick"]), ce.CBA["DRAFT_PICKS"]), plan.target, cap,
                               comp_schedule=comp_schedule)
        rnd = c["drafted_round"]
        prior_picks = 32 * (rnd - 1) + sum(comps[:rnd - 1])
        pick_in_round = max(1, int(pk["overall_pick"]) - prior_picks)
        block = plan._deal_block(pk["pgid"], c, None, None) if hasattr(plan, "_deal_block") else None
        planned.append({
            "pgid": pk["pgid"],
            "team_id": pk["team_id"],
            "team_index": team,
            "overall_pick": pk["overall_pick"],
            "round": rnd,
            "pick_in_round": pick_in_round,
            "source": pk["source"],
            "contract": c,
            "block": block,
        })
        plan.counts[f"draft_{pk['source'].lower()}"] += 1
    if isinstance(getattr(plan, "db", None), dict):
        plan.db["draft_plan"] = planned
        plan.db["draft_class_pgids"] = sorted(prospects.keys())
    return planned


def step_redraft(plan, cur):
    """At UDFA, override Madden's simulated draft with the picks planned at DRAFT (M-3557, M-3566)."""
    cur.execute(
        """SELECT summary->'draft_plan', summary->'draft_class_pgids'
           FROM league_office_runs
           WHERE season = %s AND stage = %s AND summary ? 'draft_plan'
           ORDER BY id DESC LIMIT 1""",
        (plan.season, DRAFT),
    )
    row = cur.fetchone()
    if not row or not row[0]:
        plan.warn(f"step_redraft: no stored draft_plan for season {plan.season}")
        return None
    draft_plan = row[0]
    class_pgids = set(row[1] or ())
    mu_by_pgid = {int(pk["pgid"]): pk for pk in draft_plan if pk.get("pgid") is not None}

    # F2: PLYR_DRAFTPICK is pick-within-round (1..32+comp), not overall_pick. Derive from overall_pick order per
    # round when an older stored draft_plan lacks pick_in_round.
    in_round_by_overall = {}
    round_seq = defaultdict(int)
    for pk in sorted(draft_plan, key=lambda x: int(x.get("overall_pick") or 0)):
        rnd = int(pk["round"])
        round_seq[rnd] += 1
        in_round_by_overall[int(pk.get("overall_pick") or 0)] = round_seq[rnd]

    reassign, sign, release = [], [], []
    for pk in draft_plan:
        g = int(pk["pgid"])
        team_idx = pk.get("team_index")
        if team_idx is None:
            team_idx = plan.team_index.get(pk.get("team_id"))
        if team_idx is None or g not in plan.players:
            continue
        block = pk.get("block") or plan._deal_block(g, pk.get("contract"), None, None)
        pick_in_round = pk.get("pick_in_round")
        if pick_in_round is None:
            pick_in_round = in_round_by_overall.get(int(pk.get("overall_pick") or 0), 1)
        entry = {
            "pgid": g,
            "team_index": int(team_idx),
            "draft_round": int(pk["round"]),
            "draft_pick": int(pick_in_round),
            "contract": block,
        }
        status, _ = plan.roster_status(g)
        if status in ("Draft", "FreeAgent"):
            sign.append(entry)
        else:
            reassign.append(entry)

    # Any Madden-drafted player from the class who was not in Mu's draft plan is released to the UDFA pool.
    # Not added to plan.claimed so step_udfa can sign him in the same write (release+sign compose cleanly;
    # save_writer.mjs verifies the final signed state via verifySign and the cleared draft fields via verifyRedraft).
    for g, p in plan.players.items():
        if g in mu_by_pgid:
            continue
        in_class = g in class_pgids or (
            p.get("status") == "Signed" and (p.get("years_pro") or 0) == 0
            and p.get("draft_round") is not None and 1 <= int(p["draft_round"]) <= 7
        )
        if in_class and plan.roster_status(g)[0] not in ("Draft", "FreeAgent"):
            release.append(g)

    if not reassign and not sign and not release:
        return None

    plan.redraft = {"reassign": reassign, "sign": sign, "release": release}
    plan.counts["redraft_reassign"] = len(reassign)
    plan.counts["redraft_sign"] = len(sign)
    plan.counts["redraft_release"] = len(release)

    # Update in-memory plan state so step_udfa sees post-redraft rosters and free agents.
    roster_by_team = {
        t["team_index"]: list(t["roster"])
        for t in (plan.snapshot.get("teams") or [])
        if t.get("team_index") is not None and isinstance(t.get("roster"), list)
    }
    def _drop_from_all_rosters(pg):
        for rlist in roster_by_team.values():
            while pg in rlist:
                rlist.remove(pg)

    for g in release:
        _drop_from_all_rosters(g)
        plan.view[g] = ("FreeAgent", FREE_AGENT_TEAM)
        if g in plan.players:
            plan.players[g]["status"] = "FreeAgent"
            plan.players[g]["team_index"] = FREE_AGENT_TEAM
    for entry in reassign + sign:
        g, tidx = entry["pgid"], entry["team_index"]
        _drop_from_all_rosters(g)
        if tidx in roster_by_team:
            roster_by_team[tidx].append(g)
        plan.view[g] = ("Signed", tidx)
        if g in plan.players:
            plan.players[g]["status"] = "Signed"
            plan.players[g]["team_index"] = tidx
    for t in (plan.snapshot.get("teams") or []):
        tidx = t.get("team_index")
        if tidx in roster_by_team:
            t["roster"] = roster_by_team[tidx]
    return plan.redraft


def step_post_draft_trim(plan, cur):
    """Trim active rosters back to the stage limit after the draft overwrite (audit-c1 F1, M-4999/M-5000).

    `step_redraft` can leave a team over the offseason 80 limit when Mu's traded-for picks exceed the picks Madden
    simulated (MIA 77 - 7 + 12 = 82 in 2027). Counts come from the save snapshot as `step_redraft` leaves it (the DB
    roster does not hold the newly assigned rookies yet); the DB players rank the cuts exactly like `plan_cutdown`
    (starters and each team's best active K/P/LS protected, then lowest on-field value and highest cut savings).
    Never cuts a just-redrafted pgid (`redraft.reassign/sign`), leaves IR players out of the active count, skips
    open-negotiation players, and raises a planning error naming the team when no legal trim reaches the limit."""
    limit = te.roster_limit(plan.stage)
    teams = {t.get("team_index"): t for t in (plan.snapshot.get("teams") or [])
             if t.get("team_index") is not None and t["team_index"] < FREE_AGENT_TEAM}
    active_by_team = {}
    for ti, t in teams.items():
        roster = t.get("roster") if isinstance(t.get("roster"), list) else []
        active_by_team[ti] = [g for g in roster
                              if plan.roster_status(g) == ("Signed", ti) and not plan.on_ir(g)]
    over = {ti: len(gs) - limit for ti, gs in active_by_team.items() if len(gs) > limit}
    if not over:
        return []
    redrafted = {e["pgid"] for e in ((plan.redraft or {}).get("reassign") or []) + ((plan.redraft or {}).get("sign") or [])}
    league = te.fetch_league(cur, plan.season, plan.target)
    ros = te.rosters(league)
    ctxs = te.contexts(league, ros)
    fits, T = league["fits"], league["target"]
    idx_to_tid = {v: k for k, v in plan.team_index.items()}
    trims = []
    for ti, excess in sorted(over.items()):
        tid = idx_to_tid.get(ti)
        roster = (ros.get(tid) or {}).get("roster") or []
        ctx = ctxs.get(tid) or {}
        keep = te.protected_ids(roster, ctx, False) if ctx else set()
        active = set(active_by_team[ti])
        ranked = []
        for p in roster:
            g = plan.pgid(p["id"])
            if (g is None or g not in active or g in redrafted or g in keep or p["id"] in keep
                    or plan.on_ir(g) or plan.negotiation_reason(g)):
                continue
            y = te.contract_year(p, T)
            sav = ce.cut_savings(p["contract"], y) if y is not None else 0
            ranked.append((te.field_value(p, ctx, fits), -sav, p["id"], p, g))
        ranked.sort(key=lambda r: r[:3])
        cut = 0
        for val, neg_sav, pid, p, g in ranked:
            if cut >= excess:
                break
            ok = plan.release_player(g, PRIORITY_STAGE, "post-draft roster limit",
                                     tag=("move", "post_draft_trim", pid))
            if not ok:
                continue
            cut += 1
            trims.append({"team_index": ti, "pgid": g, "player_id": pid,
                          "value": round(val, 3), "cut_savings": -neg_sav, "name": plan.name(g)})
        if cut < excess:
            short = (teams.get(ti) or {}).get("short_name") or str(ti)
            raise ValueError(f"post-draft roster limit: {short} has {len(active_by_team[ti])} active, "
                             f"could trim only {cut} of {excess} needed to reach {limit}")
        plan.counts["post_draft_release"] += cut
    plan.db["post_draft_trim"] = trims
    return trims


def plan_gm_offseason_stage(cur, league_stage, dry_run=False):
    """Run the GM agents' offseason trade stage this league-office stage closes out (M-3299); [] when none.

    The stage driver is where the offseason's GM stage belongs: `pipeline.weekly_capture.step_gm` is reachable
    only from a weekly/playoff run, and the offseason ingests are none of those, so between 2026 and 2028 not one
    stage ran (`gm_offseason_state` was empty and every proposal sat at weeks 1-8). The engine call writes
    proposals (and, between CPU teams, the APPROVED `auto_approved` deals this same write then plans at
    PRIORITY_ENGINE_TRADE, league_office.Deps.engine_trades). Optional, as the weekly step is: a failure logs a
    warning and the stage is planned without it. A stop with no GM stage (`LEAGUE_STAGE_GM_STAGE`) returns []
    before an LLM client is built for it. A dry run calls it too: the stage's rows are written into the run's own
    transaction and go with the dry-run rollback, so the dry run shows the deals the write would plan and the
    office still commits no row of it; it builds no LLM client (the engine's own `--dry-run` rule), so the deals are
    the same and their words are the template.
    """
    try:
        from engines import gm_llm
        from engines import gm_trade_engine as ge
        if not ge.LEAGUE_STAGE_GM_STAGE.get(league_stage):
            return []          # in season or any other stop: no GM stage, so no LLM client is built for one either
        llm = None if dry_run else gm_llm.make_llm("gm_rationale")
        talk_llm = None if dry_run else gm_llm.make_llm("gm_talks")
        try:
            ran = ge.run_league_office_stage(cur, league_stage, llm=llm, talk_llm=talk_llm, log=log.info)
        finally:
            gm_llm.flush(llm)
            gm_llm.flush(talk_llm)
        return ran
    except Exception as e:      # noqa: BLE001 - the GM stage is optional; the stage itself never fails on it
        log.warning("GM offseason stage skipped (%s: %s)", type(e).__name__, e)
        try:
            cur.connection.rollback()       # an aborted statement; the stage is planned from scratch
        except Exception:                   # noqa: BLE001
            pass
        return []


def _apply_market_decisions(plan, deps, cur, decisions, kind, seed, contract_type, reason, count_key):
    """Store street/UDFA decisions in contract_offers (assigning concrete offer_index values), queue Roster
    signings for ACCEPTed offers, and record ACCEPTED/COUNTERED/REJECTED/REFUSED + offer_sweep for record_written."""
    offers, indexed = te.materialize_market_offers(decisions, plan.stage, kind)
    if not indexed:
        return
    if hasattr(deps, "store_offers"):
        deps.store_offers(cur, offers, plan.season, seed, week=plan.week)
    decided_pids = set()
    for d in indexed:
        o = offers[d["offer_index"]]
        oid = o.get("offer_id")
        pid = d.get("player_id")
        if pid is not None:
            decided_pids.add(pid)
        st = d.get("status")
        if st in ("REJECT", "COUNTER"):
            if oid is not None:
                plan.db["offers"].append({
                    "tag": None, "id": oid,
                    "status": "REJECTED" if st == "REJECT" else "COUNTERED",
                    "utility": d.get("utility"),
                    "counter": d.get("counter") if st == "COUNTER" else None,
                })
            continue
        if st != "ACCEPT":
            continue
        g = plan.pgid(pid)
        if g is None:
            msg = f"{reason}: player {pid} has no madden_pgid"
            plan.warn(msg)
            if oid is not None:
                plan.db["offers"].append({
                    "tag": None, "id": oid, "status": "REFUSED", "reason": msg,
                    "utility": d.get("utility"), "counter": None,
                })
            continue
        tag = ("cpu_offer", oid) if oid is not None else (kind.lower(), pid)
        ok = plan.sign_player(g, plan.team_index.get(d.get("team_id")), "Roster",
                              offer_contract(o, plan.target, contract_type), PRIORITY_STAGE, reason, tag)
        if oid is not None:
            plan.db["offers"].append({
                "tag": tag, "id": oid, "status": "ACCEPTED",
                "utility": d.get("utility"), "counter": None,
            })
        if ok:
            plan.counts[count_key] += 1
    if decided_pids:
        sweep = plan.db.setdefault("offer_sweep", {"stage": plan.stage, "wave": None, "decided": []})
        sweep["decided"] = sorted(set(sweep.get("decided") or ()) | decided_pids)


def _sync_practice_squad_league(league, plan, unwaived_pgids=()):
    """Overlay `plan`'s in-flight roster, IR, contract, and claim state onto `league` so practice-squad
    planning sees moves and IR changes already planned earlier in this write, mark any DB player absent from
    `plan.players` as off-roster (`GONE`), and keep non-vested released players who have not cleared waivers
    out of the PS signing pool (`ps_locked`)."""
    if (plan.stage in IN_SEASON or plan.stage == CUTDOWN) and plan.week is not None:
        league["week"] = plan.week
    unwaived = set(unwaived_pgids or ())
    by_pid = league["players"]
    seen_pids = set()
    for g, p_snap in plan.players.items():
        pid = plan.pid(g)
        if pid is None or pid not in by_pid:
            continue
        seen_pids.add(pid)
        lp = by_pid[pid]
        status, team_idx = plan.roster_status(g)
        if status == "Signed" and team_idx is not None and team_idx < FREE_AGENT_TEAM:
            lp["status"] = "ROSTER"
            lp["team_id"] = plan.teams.get(team_idx)
        elif status == "PracticeSquad" and team_idx is not None and team_idx < FREE_AGENT_TEAM:
            lp["status"] = "PS"
            lp["team_id"] = plan.teams.get(team_idx)
            lp["contract"], lp["contract_start"] = None, None
        elif status == "FreeAgent":
            lp["status"] = "FA"
            lp["team_id"] = None
        else:
            lp["status"] = status
            lp["team_id"] = None
        lp["ir"] = bool(plan.on_ir(g))
        lp["injured"] = (p_snap.get("injury") or {}).get("status") not in HEALTHY
        if g in plan.claimed or g in plan.edits:
            lp["ps_locked"] = True
        elif (lp["status"] == "FA" and g in unwaived
              and (te.accrued(lp, league) < te.PS_VESTED_ACCRUED
                   or (lp.get("released_week") is not None
                       and int(lp["released_week"]) > te.TRADE_DEADLINE_WEEK))):
            lp["ps_locked"] = True
        if g in plan.contracts_written and lp["status"] == "ROSTER":
            blk = plan.contracts_written[g]
            length = max(1, int(blk.get("Length") or 1))
            cy = int(blk.get("CurrentYear") or 0)
            lp["contract"] = {
                "length": length,
                "current_year": cy,
                "salary_by_year": [int(blk.get(f"SalaryYear{i}", 0)) * ce.MONEY_UNIT for i in range(length)],
                "bonus_by_year": [int(blk.get(f"BonusYear{i}", 0)) * ce.MONEY_UNIT for i in range(length)],
                "guaranteed": 0,
                "contract_type": (lp.get("contract") or {}).get("contract_type") or "STANDARD",
            }
            lp["contract_start"] = plan.target - cy
    for pid, lp in by_pid.items():
        if pid not in seen_pids:
            lp["status"] = "GONE"
            lp["team_id"] = None
            lp["contract"], lp["contract_start"] = None, None
    return league


def _week_already_written(cur, season, stage, week):
    """True when (season, stage, week) already has a WRITTEN league_office_runs row (L2 replay guard)."""
    cur.execute("""SELECT 1 FROM league_office_runs
                   WHERE season = %s AND stage = %s AND week = %s AND status = 'WRITTEN' LIMIT 1""",
                (season, stage, week))
    return cur.fetchone() is not None


def _offseason_start_needs_retry(cur, season, stage):
    """True when `stage` is a later offseason stop and OFFSEASON_START failed without a WRITTEN run or any prior
    retry (WRITTEN or FAILED) for `season`."""
    if stage == OFFSEASON_START or stage not in te.OFFSEASON_STAGES:
        return False
    cur.execute(
        """SELECT EXISTS (SELECT 1 FROM league_office_runs
                          WHERE season = %s AND stage = 'OFFSEASON_START' AND status = 'FAILED')
                  AND NOT EXISTS (SELECT 1 FROM league_office_runs
                                  WHERE season = %s
                                    AND ((stage = 'OFFSEASON_START' AND status = 'WRITTEN')
                                         OR summary->>'retried_offseason_start' = 'true'))""",
        (season, season),
    )
    row = cur.fetchone()
    return bool(row and row[0])


def _offseason_start_retry_exhausted(cur, season, stage):
    """True when OFFSEASON_START failed, a retry already ran (and failed), and no WRITTEN OFFSEASON_START exists."""
    if stage == OFFSEASON_START or stage not in te.OFFSEASON_STAGES:
        return False
    cur.execute(
        """SELECT EXISTS (SELECT 1 FROM league_office_runs
                          WHERE season = %s AND stage = 'OFFSEASON_START' AND status = 'FAILED')
                  AND EXISTS (SELECT 1 FROM league_office_runs
                              WHERE season = %s AND summary->>'retried_offseason_start' = 'true')
                  AND NOT EXISTS (SELECT 1 FROM league_office_runs
                                  WHERE season = %s AND status = 'WRITTEN'
                                    AND (stage = 'OFFSEASON_START'
                                         OR summary->>'retried_offseason_start' = 'true'))""",
        (season, season, season),
    )
    row = cur.fetchone()
    return bool(row and row[0])


def step_practice_squad(plan, deps, cur, seed, *, phases=("PS_DEMOTE", "PS_PROMOTE", "RELEASE", "SIGN")):
    """Practice-squad promotions, demotions, limit releases, and fills (CUTDOWN and IN_SEASON).
    Idempotent per (season, stage, week): skips once a WRITTEN run exists for the week (matching step_street_fa).
    In-season uses MAX_ACTIVE (63 active non-IR); offseason uses ROSTER_LIMIT (65). Enforces
    PRACTICE_SQUAD_LIMIT (12) against both the save's pre-list-change slot count (save_writer.mjs plans `sign`
    before `lists`) and live post-move counts. Non-default `deps.practice_squad` overrides filter returned moves
    by `phases` without the `_sync_practice_squad_league` overlay and remain subject to the `plan`-level guards."""
    if _week_already_written(cur, plan.season, plan.stage, plan.week):
        return
    in_season = plan.stage in IN_SEASON
    limit = MAX_ACTIVE if in_season else ROSTER_LIMIT
    phase_set = set(phases)
    ps_fn = getattr(deps, "practice_squad", None)
    is_default = getattr(ps_fn, "__func__", ps_fn) is Deps.practice_squad
    pass_week = plan.week if (in_season or plan.stage == CUTDOWN) else None
    if is_default:
        unwaived = set(_released_last_run(deps, cur, plan.season, plan.stage, plan.week)) - set(plan.waived_pgids)
        league = te.fetch_league(cur, plan.season, plan.target, week=plan.week if in_season else None)
        _sync_practice_squad_league(league, plan, unwaived_pgids=unwaived)
        moves = te.plan_practice_squad(league, seed, limit=limit, phases=phases, week=pass_week)
    else:
        params = inspect.signature(deps.practice_squad).parameters
        has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        kw = {}
        if in_season and ("week" in params or has_varkw):
            kw["week"] = plan.week
        if "limit" in params or has_varkw:
            kw["limit"] = limit
        if "phases" in params or has_varkw:
            kw["phases"] = phases
        raw = deps.practice_squad(cur, plan.season, seed, **kw) or []
        moves = [m for m in raw if m.get("kind") in phase_set]
    if not moves:
        return
    save_ps = Counter(
        p.get("team_index") for p in plan.players.values()
        if p.get("status") == "PracticeSquad" and p.get("team_index") is not None
        and p.get("team_index") < FREE_AGENT_TEAM
    )
    ps_signs = Counter(s["team_index"] for s in plan.signs if s["list"] == "PracticeSquad")
    ps_promotes = Counter(c["team_index"] for c in plan.list_changes if c["list"] == "Roster")
    ps_demotes = Counter(c["team_index"] for c in plan.list_changes if c["list"] == "PracticeSquad")
    live_ps = Counter(
        team for status, team in plan.view.values()
        if status == "PracticeSquad" and team is not None and team < FREE_AGENT_TEAM
    )
    mismatched_pids = {pid for pid, _, _ in plan.mismatched_pgids.values()}
    for m in moves:
        if m.get("player_id") in mismatched_pids:
            continue
        kind = m.get("kind")
        g = plan.pgid(m.get("player_id"))
        team = plan.team_index.get(m.get("team_id"))
        if g is None or team is None:
            step_moves(plan, [m], PRIORITY_STAGE, "practice_squad")
            continue
        before = plan.roster_status(g)
        if kind == "PS_DEMOTE":
            if plan.on_ir(g):
                continue
            if (save_ps[team] + ps_signs[team] - ps_promotes[team] + ps_demotes[team] >= te.PRACTICE_SQUAD_LIMIT
                    or live_ps[team] >= te.PRACTICE_SQUAD_LIMIT):
                continue
            step_moves(plan, [m], PRIORITY_STAGE, "practice_squad")
            if before != ("PracticeSquad", team) and plan.roster_status(g) == ("PracticeSquad", team):
                ps_demotes[team] += 1
                live_ps[team] += 1
        elif kind == "PS_PROMOTE":
            live_active = sum(1 for pg in plan.rosters().get(team, []) if not plan.on_ir(pg))
            if live_active >= limit:
                continue
            step_moves(plan, [m], PRIORITY_STAGE, "practice_squad")
            if before == ("PracticeSquad", team) and plan.roster_status(g) == ("Signed", team):
                ps_promotes[team] += 1
                live_ps[team] -= 1
        elif kind == "RELEASE" and (m.get("list") or "Roster") == "PracticeSquad":
            step_moves(plan, [m], PRIORITY_STAGE, "practice_squad")
            if before == ("PracticeSquad", team) and plan.roster_status(g)[0] == "FreeAgent":
                live_ps[team] = max(0, live_ps[team] - 1)
        elif kind == "SIGN" and (m.get("list") or "Roster") == "PracticeSquad":
            if (save_ps[team] + ps_signs[team] >= te.PRACTICE_SQUAD_LIMIT
                    or save_ps[team] + ps_signs[team] - ps_promotes[team] + ps_demotes[team]
                    >= te.PRACTICE_SQUAD_LIMIT
                    or live_ps[team] >= te.PRACTICE_SQUAD_LIMIT):
                continue
            step_moves(plan, [m], PRIORITY_STAGE, "practice_squad")
            if before[0] != "PracticeSquad" and plan.roster_status(g) == ("PracticeSquad", team):
                ps_signs[team] += 1
                live_ps[team] += 1
        else:
            step_moves(plan, [m], PRIORITY_STAGE, "practice_squad")


def step_cutdown(plan, deps, cur, seed, limit=ROSTER_LIMIT):
    """Trim active rosters to `limit`, overlaying `plan`'s in-flight moves when using the default cutdown engine
    so prior PS_DEMOTE / waiver-demotion moves in the same write are respected."""
    cut_fn = getattr(deps, "cutdown", None)
    is_default = getattr(cut_fn, "__func__", cut_fn) is Deps.cutdown
    if is_default:
        league = te.fetch_league(cur, plan.season, plan.target)
        _sync_practice_squad_league(league, plan)
        moves = te.plan_cutdown(league, limit=limit)
    else:
        moves = deps.cutdown(cur, plan.season, seed, limit)
    step_moves(plan, moves, PRIORITY_STAGE, "cutdown")


def step_udfa(plan, deps, cur, seed):
    from engines.gm_direction import position_group
    prospects = []
    for g, p in plan.players.items():
        undrafted = p.get("status") == "Draft" or (p.get("status") == "FreeAgent" and (p.get("years_pro") or 0) == 0)
        pid = plan.pid(g)
        if not undrafted or pid is None:
            continue
        prospects.append({"id": pid, "player_id": pid, "group": position_group(ls.position(p.get("position"))),
                          "ovr": p.get("overall"), "age": p.get("age"), "pos": ls.position(p.get("position"))})
    if not prospects:
        return
    limit = te.roster_limit(plan.stage)
    mn_params = inspect.signature(deps.market_needs).parameters
    if "limit" in mn_params or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in mn_params.values()):
        raw_needs = deps.market_needs(cur, plan.season, plan.target, limit=limit) or {}
    else:
        raw_needs = deps.market_needs(cur, plan.season, plan.target) or {}
    if not raw_needs:
        return
    rosters_now = plan.rosters()
    team_roster_len = {
        t["team_index"]: len(t["roster"])
        for t in (plan.snapshot.get("teams") or [])
        if t.get("team_index") is not None and isinstance(t.get("roster"), list)
    }
    initial_signed = Counter(
        p.get("team_index")
        for p in plan.players.values()
        if p.get("status") == "Signed" and p.get("team_index") is not None and p.get("team_index") < FREE_AGENT_TEAM
    )
    needs = {}
    for tid, ctx in raw_needs.items():
        c = dict(ctx)
        team_idx = plan.team_index.get(tid)
        if team_idx is not None and "roster_spots" in c:
            signed_now = len(rosters_now.get(team_idx, []))
            if team_idx in team_roster_len:
                live_roster = team_roster_len[team_idx] + (signed_now - initial_signed[team_idx])
            else:
                live_roster = signed_now
            c["roster_spots"] = min(int(c["roster_spots"]), max(0, limit - live_roster))
        needs[tid] = c
    if all(ctx.get("roster_spots", 1) <= 0 for ctx in needs.values()):
        return
    decisions = deps.udfa_market(prospects, needs, seed) or []
    _apply_market_decisions(plan, deps, cur, decisions, "UDFA", seed, "UDFA",
                            "undrafted free agent", "udfa_signings")


def step_street_fa(plan, deps, cur, seed):
    """In-season street free agency: fill open active-list spots (post-injuries, post-waivers) and store offers.
    Idempotent per (season, stage, week): skips once a WRITTEN run exists for the week, and expires stale prior-attempt
    CPU offers for that week that have no matching signing before storing a new batch (M-3358 H1)."""
    if _week_already_written(cur, plan.season, plan.stage, plan.week):
        return
    cur.execute("""UPDATE contract_offers o
                   SET status = 'EXPIRED'
                   WHERE o.season = %s
                     AND o.stage = %s
                     AND o.week IS NOT DISTINCT FROM %s
                     AND o.from_user = false
                     AND (
                         o.status = 'OPEN'
                         OR (
                             o.status IN ('ACCEPTED', 'COUNTERED')
                             AND NOT EXISTS (
                                 SELECT 1 FROM player_contracts pc
                                 WHERE pc.player_id = o.player_id
                                   AND pc.season = o.season
                                   AND pc.team_id = o.team_id
                                   AND pc.status = 'ACTIVE'
                             )
                             AND NOT EXISTS (
                                 SELECT 1 FROM player_seasons ps
                                 WHERE ps.player_id = o.player_id
                                   AND ps.season = o.season
                                   AND ps.team_id = o.team_id
                                   AND ps.released_week IS NULL
                             )
                         )
                     )""",
                (plan.season, plan.stage, plan.week))
    mn_params = inspect.signature(deps.market_needs).parameters
    if plan.stage in IN_SEASON and ("week" in mn_params or any(
            param.kind == inspect.Parameter.VAR_KEYWORD for param in mn_params.values())):
        raw_needs = deps.market_needs(cur, plan.season, plan.target, week=plan.week) or {}
    else:
        raw_needs = deps.market_needs(cur, plan.season, plan.target) or {}
    if not raw_needs:
        return
    rosters_now = plan.rosters()
    needs = {}
    for tid, ctx in raw_needs.items():
        c = dict(ctx)
        team_idx = plan.team_index.get(tid)
        if team_idx is not None and "roster_spots" in c:
            init_active = sum(
                1 for p in plan.players.values()
                if p.get("status") == "Signed" and p.get("team_index") == team_idx
                and not (p.get("injury") or {}).get("injured_reserve")
            )
            live_active = sum(1 for g in rosters_now.get(team_idx, []) if not plan.on_ir(g))
            delta = init_active - live_active
            if delta > 0:
                new_spots = int(c["roster_spots"]) + delta
                if init_active >= MAX_ACTIVE - 15:
                    new_spots = min(new_spots, max(0, MAX_ACTIVE - live_active))
                c["roster_spots"] = max(0, new_spots)
            elif delta < 0:
                c["roster_spots"] = max(0, int(c["roster_spots"]) + delta)
            elif plan.stage in IN_SEASON and init_active >= MAX_ACTIVE - 15:
                c["roster_spots"] = min(max(0, int(c["roster_spots"])), max(0, MAX_ACTIVE - live_active))
        needs[tid] = c
    if all(ctx.get("roster_spots", 1) <= 0 for ctx in needs.values()):
        return
    mismatched_pids = {pid for pid, _, _ in plan.mismatched_pgids.values()}
    pool = []
    for p in deps.free_agent_pool(cur, plan.season, plan.target) or []:
        if p.get("id") in mismatched_pids:
            continue
        g = plan.pgid(p.get("id"))
        if g is not None and (plan.roster_status(g)[0] != "FreeAgent" or g in plan.claimed):
            continue
        pool.append(dict(p, accrued_seasons=p.get("accrued_seasons", p.get("yoe") or 0)))
    if not pool:
        return
    decisions = deps.street_market(pool, needs, seed) or []
    if plan.stage in IN_SEASON:
        sm_fn = getattr(deps, "street_market", None)
        sm_func = getattr(sm_fn, "__func__", sm_fn)
        from pipeline import league_office_personality as lop
        is_default_sm = sm_func in (Deps.street_market, lop.PersonalityDeps.street_market)
        decisions = te.scale_street_decisions(
            decisions, pool, needs, week=plan.week,
            default_cap=league_cap(plan.state, plan.snapshot),
            only_unscaled_min=not is_default_sm,
        )
    _apply_market_decisions(plan, deps, cur, decisions, "FREE_AGENT", seed, "STANDARD",
                            "street free agent", "street_signings")


def step_free_agency(plan, deps, cur, seed):
    wave = plan.wave or 1
    offers = deps.cpu_offers(cur, plan.season, FREE_AGENCY, wave, seed) or []
    pool = deps.free_agent_pool(cur, plan.season, plan.target) or []
    decisions = deps.run_wave(pool, offers, wave, seed) or []
    dec_by_offer, dec_by_player = {}, {}
    for d in decisions:
        o = offers[d["offer_index"]] if d.get("offer_index") is not None else (d.get("offer") or {})
        oid = o.get("offer_id")
        if oid is not None:
            dec_by_offer[oid] = d
        if d.get("player_id") is not None:
            dec_by_player[d["player_id"]] = d
        if oid is not None and d.get("status") in ("REJECT", "COUNTER"):
            plan.db["offers"].append({
                "tag": None, "id": oid,
                "status": "REJECTED" if d["status"] == "REJECT" else "COUNTERED",
                "utility": d.get("utility"),
                "counter": d.get("counter") if d["status"] == "COUNTER" else None,
            })
    for m in deps.signings_from_decisions(decisions, offers) or []:
        oid = m.get("offer_id")
        dec = dec_by_offer.get(oid) or dec_by_player.get(m.get("player_id")) or {}
        g = plan.pgid(m.get("player_id"))
        if g is None:
            msg = f"free agency: player {m.get('player_id')} has no madden_pgid"
            plan.warn(msg)
            if oid is not None:
                plan.db["offers"].append({
                    "tag": None, "id": oid, "status": "REFUSED", "reason": msg,
                    "utility": dec.get("utility"), "counter": None,
                })
            continue
        tag = ("cpu_offer", oid)
        ok = plan.sign_player(g, plan.team_index.get(m.get("team_id")), "Roster", m.get("contract"), PRIORITY_STAGE,
                              "free agency", tag)
        if oid is not None:
            plan.db["offers"].append({
                "tag": tag, "id": oid, "status": "ACCEPTED",
                "utility": dec.get("utility"), "counter": None,
            })
        if ok:
            plan.counts["fa_signings"] += 1
    plan.db["offer_sweep"] = {
        "stage": FREE_AGENCY,
        "wave": wave,
        "decided": sorted(dec_by_player),
    }


# ------------------------------------------------------------ progression ----
def check_prepared(prepared, source_fingerprint):
    """The engine's envelope, checked as §5.3a fixes it; returned unchanged."""
    if not isinstance(prepared, dict) or any(k not in prepared for k in PREPARED_KEYS):
        raise ProgressionIntegrationError(f"progression returned {type(prepared).__name__} without "
                                          f"{', '.join(PREPARED_KEYS)} (the U13 envelope)")
    doc = prepared["document"]
    if not isinstance(doc, dict) or set(doc) - {"players", "records"}:
        raise ProgressionIntegrationError("progression document must hold only players / records")
    if not isinstance(prepared["event_ids"], list):
        raise ProgressionIntegrationError("progression event_ids must be a list")
    if prepared["source_fingerprint"] != source_fingerprint:
        raise ProgressionIntegrationError("progression prepared a different input save (source fingerprint)")
    if canonical_hash(doc) != prepared["edits_hash"]:
        raise ProgressionIntegrationError("progression edits_hash doesn't match its document")
    return prepared


def eligible_snapshot(snapshot, released):
    """The snapshot the engine prepares from: without the players this write releases (the writer refuses their
    players edits), so their proposals are never frozen."""
    if not released:
        return snapshot
    out = dict(snapshot)
    out["players"] = [p for p in snapshot.get("players") or [] if p.get("pgid") not in released]
    return out


def bootstrap_untracked_players(cur, snapshot, stage, season, source_fingerprint):
    """Seed progression state for players Mu has never tracked before a progression stage plans (JR, 2026-11-10).

    The ingest hook (`watch_save.bootstrap_new_players`) does this for watched saves; this runs the same rule
    inside the league office so a plain `pipeline.load_save --commit` (or any other caller) is healed at the
    next plan too. Same gates: only a managed database that already holds state (the setup pass owns the
    first bootstrap), neutral form, `setup_application_season`, and a player with events but no state is left
    for `prepare_pass` to refuse. Returns the number seeded. A failure is a named WARN and the plan proceeds
    (the next plan retries); a state that really is missing still fails `prepare_pass`, the honest failure.
    The call runs in a savepoint so the plan's own transaction survives the error.
    """
    from engines import progression as pg
    from engines import progression_checkpoint as pc
    from engines import progression_state as state
    if not pg.managed_progression_state(cur):
        return 0
    cur.execute("SELECT count(*) FROM progression_player_state")
    if not cur.fetchone()[0]:
        return 0
    application_season = setup_application_season(stage, season)
    try:
        with state._savepoint(cur):
            rows, no_ratings = pc.bootstrap_untracked(cur, snapshot, application_season,
                                                      source_fingerprint=source_fingerprint)
    except Exception as e:      # noqa: BLE001 - a missing heal must not fail the plan
        log.warning("progression newcomer bootstrap failed: %s (the next plan retries)", e)
        return 0
    if no_ratings:
        log.warning("progression newcomer bootstrap skipped %s players with no ratings in the save: %s",
                    len(no_ratings), no_ratings[:5])
    if rows:
        log.info("progression: neutral bootstrap for %s never-tracked players (application season %s)",
                 len(rows), application_season)
    return len(rows)


def prepare_progression(cur, deps, snapshot, stage, season, week, source_fingerprint, released,
                        retry_offseason=False, retired=()):
    """(prepared envelope unchanged, info) for a progression stage, else (None, None). Errors are raised.

    `retired` is accepted for its callers but no longer withholds anybody: a retired player is still a row in
    this save, and withholding him left his authoritative season behind forever (M-4306 F2). Only `released`
    removes a player, because save_writer refuses a players edit of a player the same write releases.
    """
    if stage not in PROGRESSION_STAGES and not retry_offseason:
        return None, None
    if not source_fingerprint:
        raise ProgressionIntegrationError("progression needs the input save's sha256 (source_fingerprint)")
    bootstrap_untracked_players(cur, snapshot, OFFSEASON_START if retry_offseason else stage, season,
                                source_fingerprint)
    # Only the players this write RELEASES are withheld: release.mjs refuses a players edit of a released player.
    # A retired player's row is still in the save (status Retired, team 32) and the writer accepts rating edits for
    # him, so he must stay in the reconcile or his authoritative season never advances — Mu retired 158 players at
    # the 2026 OFFSEASON_START and left every one of them at 2026, and one who was signed again refused the whole
    # 2028 WEEK 1 plan (M-4306 F2).
    snap = eligible_snapshot(snapshot, set(released))
    try:
        if stage in IN_SEASON:
            info = {"kind": "WEEKLY", "season": season, "week": week}
            prepared = deps.progression_weekly(cur, season, week, snap, source_fingerprint)
        else:
            target = offseason_target_season(season)
            info = {"kind": "OFFSEASON", "earned_season": season, "target_season": target}
            if retry_offseason:
                params = inspect.signature(deps.progression_offseason).parameters
                if "replace_prepared" in params or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
                    prepared = deps.progression_offseason(cur, snap, target, source_fingerprint,
                                                          replace_prepared=True)
                else:
                    prepared = deps.progression_offseason(cur, snap, target, source_fingerprint)
            else:
                prepared = deps.progression_offseason(cur, snap, target, source_fingerprint)
    except TypeError as e:
        raise ProgressionIntegrationError(f"progression interface mismatch: {e}") from e
    check_prepared(prepared, source_fingerprint)
    info.update(events=len(prepared["event_ids"]), players=len(prepared["document"].get("players") or []),
                records=len(prepared["document"].get("records") or []), edits_hash=prepared["edits_hash"],
                released_excluded=len(released))
    if prepared.get("aligned"):
        info["aligned"] = len(prepared["aligned"])
        info["aligned_players"] = [{"player_id": a.get("player_id"), "pgid": a.get("pgid"), "name": a.get("name")}
                                   for a in prepared["aligned"]]
    if prepared.get("stale_skipped"):
        info["stale_skipped"] = prepared["stale_skipped"]
    if prepared.get("ahead_skipped"):
        info["ahead_skipped"] = prepared["ahead_skipped"]
    if prepared.get("caught_up"):
        info["caught_up"] = prepared["caught_up"]
    return prepared, info


def _attach_expected_identities(doc, expected_identities):
    """Attach F4 expected identities to `players` edits and `doc['expect']` for all pgid-keyed edits."""
    if not expected_identities:
        return doc
    expect_map = {}
    for e in doc.get("players") or []:
        g = e.get("pgid")
        if g in expected_identities:
            exp = dict(expected_identities[g])
            if "expect" not in e:
                e["expect"] = exp
            expect_map[str(g)] = dict(e["expect"])
    pgids = set()
    for g in doc.get("release") or []:
        pgids.add(g)
    for g in doc.get("retire") or []:
        pgids.add(g)
    for s in doc.get("sign") or []:
        if isinstance(s, dict) and s.get("pgid") is not None:
            pgids.add(s["pgid"])
    for t in doc.get("trade") or []:
        for g in (t or {}).get("pgids") or []:
            pgids.add(g)
    for l in doc.get("lists") or []:
        if isinstance(l, dict) and l.get("pgid") is not None:
            pgids.add(l["pgid"])
    redraft = doc.get("redraft") or {}
    for entry in (redraft.get("reassign") or []) + (redraft.get("sign") or []) + (redraft.get("release") or []):
        g = entry.get("pgid") if isinstance(entry, dict) else entry
        if g is not None:
            pgids.add(g)
    for g in sorted(pgids):
        if g in expected_identities:
            expect_map[str(g)] = dict(expected_identities[g])
    if expect_map:
        doc["expect"] = expect_map
    return doc


def compose(edits, progression_doc, released=(), moved=None, mismatched=(), expected_identities=None):
    """The ONE save_writer document: the league office's moves plus the progression document. A player or record
    field set by both with different values, or a progression players edit of a released player (or of a move's own
    field), is a CompositionError. Neither input is changed."""
    if not progression_doc:
        return _attach_expected_identities(copy.deepcopy(edits), expected_identities)
    released, moved, mismatched = set(released or ()), dict(moved or {}), set(mismatched or ())
    out = copy.deepcopy(edits)
    players = {e["pgid"]: e for e in out.get("players") or []}
    for e in progression_doc.get("players") or []:
        g = e["pgid"]
        if g in mismatched:
            continue
        if g in released:
            raise CompositionError(f"pgid {g}: progression edit for a player this write releases")
        clash = [k for k in MOVE_FIELDS.get(moved.get(g), ()) if k in (e.get("set") or {})]
        if clash:
            raise CompositionError(f"pgid {g}: progression sets {', '.join(clash)}, which the {moved[g]} move sets")
        have = players.setdefault(g, {"pgid": g, "set": {}})
        for k, v in (e.get("set") or {}).items():
            if k in have["set"] and have["set"][k] != v:
                raise CompositionError(f"pgid {g} {k}: league office {have['set'][k]!r}, progression {v!r}")
            have["set"][k] = v
    if players:
        out["players"] = [players[g] for g in sorted(players)]
    records, index = [], {}
    for r in list(out.get("records") or []) + list(progression_doc.get("records") or []):
        key = (r.get("table"), r.get("tableId"), r.get("row"))
        if key not in index:
            index[key] = len(records)
            records.append({**r, "set": dict(r.get("set") or {})})
            continue
        have = records[index[key]]["set"]
        for k, v in (r.get("set") or {}).items():
            if k in have and have[k] != v:
                raise CompositionError(f"record {key} {k}: {have[k]!r} and {v!r} in the same write")
            have[k] = v
    if records:
        out["records"] = records
    return _attach_expected_identities(out, expected_identities)


# ------------------------------------------------------------- plan_stage ----
def plan_stage(cur, snapshot, stage, seed, deps=None, wave=None, state=None, source_fingerprint=None, dry_run=False):
    """Plans one stage: {"stage", "wave", "season", "week", "edits" (the ONE combined save_writer document),
    "edits_hash" (its canonical hash), "league_edits" (the league office's own part), "prepared" (the progression
    envelope, unchanged, or None), "progression" (what it was asked), "summary", "drift", "deferred", "warnings",
    "errors", "db" (what run() records after a successful write), ...}. Progression and composition errors raise.
    Without deps, the personality switchboard picks them (pipeline/league_office_personality.default_deps)."""
    deps = deps or default_deps(cur)
    if stage not in STAGES:
        raise StageError(f"unknown stage {stage}")
    if stage in FA_STAGES and wave is None:
        try:
            wave = stage_and_wave(snapshot)[1]
        except StageError:
            wave = None
        wave = wave or (FA_WAVES if stage == COMBINE else 1)
    season, week = league_season(snapshot, stage), league_week(snapshot, stage)
    retry_offseason_start = _offseason_start_needs_retry(cur, season, stage)
    retry_exhausted = False if retry_offseason_start else _offseason_start_retry_exhausted(cur, season, stage)
    calendar = snapshot["season"]["calendar_year"]
    begin = getattr(deps, "begin_stage", None)
    if begin is not None:
        begin(stage, season, week, wave if stage in FA_STAGES else None, seed)
    teams = deps.team_ids(cur, snapshot)
    plan = Plan(snapshot, stage, season, week, wave if stage in FA_STAGES else None, seed, teams,
                deps.pgid_map(cur), state,
                db_identities=deps.db_player_identities(cur) if hasattr(deps, "db_player_identities") else None)
    if retry_exhausted:
        plan.warn("OFFSEASON_START retry exhausted; skipping progression/cap/staff retry for this season")
    if state is None:
        plan.warn("no league state from the save: team cap fields and spare contract rows unknown")

    # 1-2. JR, then this week's auto-approved CPU deals (they lose to JR's claims, beat the stage's)
    def _unwaived_context():
        unwaived = set(_released_last_run(deps, cur, season, stage, week)) - set(plan.waived_pgids)
        rel_wks = _released_weeks(deps, cur, season) if unwaived else {}
        return unwaived, rel_wks

    def _run_pending():
        moves = deps.pending_moves(cur)
        needs_lock = any(m.get("kind") == "SIGN" for m in (moves or []))
        unwaived, rel_wks = _unwaived_context() if needs_lock else (set(), {})
        step_pending(plan, moves, unwaived_pgids=unwaived, released_weeks=rel_wks)

    plan.step("pending moves", _run_pending)
    # A mirrored NFL week replaces the engine-trades step with the whole week (NFL_WEEKLY_MIRROR_PLAN §2.9). The box
    # tells a failed mirror step (a fetch failure: a plan error, so the run writes nothing) from "not a mirrored week".
    mirror_box = {}
    mirror_week = getattr(deps, "mirror_week", None)
    if mirror_week is not None:
        def _mirror():
            mirror_box["mirror"] = mirror_week(cur, snapshot, season, stage, week)
            return mirror_box["mirror"]
        mirror = plan.step("nfl mirror", _mirror)
        if mirror is not None:
            plan.mirror_players = set(mirror.injury_players or ())
            plan.db["mirror"] = mirror.record()
            bind = getattr(deps, "bind_mirror", None)
            if bind is not None:
                bind(mirror, plan)
            plan.step("nfl mirror moves", step_nfl_mirror, plan, mirror)
    else:
        mirror = None
    mirror_failed = mirror_week is not None and "mirror" not in mirror_box   # a fetch failure: a plan error
    if not mirror_failed and mirror is None:
        plan.step("engine trades", lambda: step_engine_trades(plan, deps.engine_trades(cur, season)))
        # D10: the first run with no mirrored week (a LIVE one restores through its own week, see step_nfl_mirror)
        # turns the save's two injury switches back on if the mirror left them off.
        restore = getattr(deps, "mirror_restore", None)
        if restore is not None:
            rec = plan.step("mirror injuries restore", restore, cur, season, stage, week)
            if rec:
                plan.add_records([rec["edit"]])
                plan.db["mirror_setting"] = {"state": rec["state"], "season": season, "week": week}
    def _run_accepted_offers():
        offers = deps.accepted_offers(cur, season)
        needs_lock = any(o.get("kind") in ("FREE_AGENT", "UDFA") for o in (offers or []))
        unwaived, rel_wks = _unwaived_context() if needs_lock else (set(), {})
        step_accepted_offers(plan, offers, unwaived_pgids=unwaived, released_weeks=rel_wks)

    plan.step("accepted offers", _run_accepted_offers)
    # 3. drift
    stored = plan.step("stored contracts", deps.stored_contracts, cur, calendar) or {}
    drift = plan.step("drift check", deps.drift, snapshot, cur, calendar, week if stage in IN_SEASON else None) or {}
    rating_rows = plan.step("drift write-back", step_drift, plan, drift, stored) or []
    if drift.get("settings"):
        plan.step("drift sliders", lambda: plan.add_records(deps.slider_edits(snapshot)))

    # 4. the stage
    if stage in IN_SEASON:
        prev = plan.step("previous injuries", deps.previous_injuries, cur, calendar, week) or {}
        # The mirror owns injuries in a catch-up week; a LIVE mirrored week leaves Madden's own injuries to this
        # step (it skips the mirror's own players). Waivers never run in a mirrored week (§2.9).
        if mirror is None or mirror.mode != MIRROR_CATCH_UP:
            plan.step("injuries", step_injuries, plan, prev, seed)
        released = plan.step("last run's releases",
                             lambda: _released_last_run(deps, cur, season, stage, week)) or []
        rel_pids = [plan.pid(g) for g in released if plan.pid(g) is not None
                    and plan.roster_status(g)[0] == "FreeAgent"]
        if mirror is None and not _week_already_written(cur, season, stage, week):
            plan.waiver_run = True
            err_before = len(plan.errors)
            if rel_pids:
                plan.step("waivers", lambda: step_moves(plan, deps.waivers(cur, season, week, rel_pids, seed),
                                                        PRIORITY_STAGE, "waivers"))
            if len(plan.errors) == err_before:
                plan.waived_pgids.update(g for g in released if plan.pid(g) is not None)
        if mirror is None:
            plan.step("practice squad", step_practice_squad, plan, deps, cur, seed,
                      phases=("PS_DEMOTE", "PS_PROMOTE", "RELEASE"))
            plan.step("street free agents", step_street_fa, plan, deps, cur, seed)
            plan.step("practice squad fill", step_practice_squad, plan, deps, cur, seed, phases=("SIGN",))
    else:
        if stage == OFFSEASON_START or retry_offseason_start:
            plan.step("salary cap", step_salary_cap, plan, deps, cur)
        # one retirement decision per offseason (RETIREMENT_WINDOW_PLAN §2.1): the first stop with no WRITTEN
        # decision run for the season decides; every later stop runs the window before any signing or cut
        window_in = plan.step("retirement window inputs", deps.retirement_window_inputs, cur, season)
        if window_in is not None:
            authority = plan.step("retirement authority", deps.retirement_authority)
            if window_in.get("decision") is None:
                rec = plan.step("retirements", step_retirements, plan, seed, deps, cur, authority,
                                window_in.get("prior_image"), source_fingerprint)
                if rec is not None:
                    plan.retirement_window = dict(rec, role="decision")
            else:
                rec = plan.step("retirement window", step_retirement_window, plan, deps, cur, source_fingerprint,
                                window_in, authority)
                if rec is not None:
                    plan.retirement_window = dict(rec, decision_run_id=window_in["decision"].get("run_id"),
                                                  decision_stop=window_in["decision"].get("stop"))
        if stage == OFFSEASON_START or retry_offseason_start:
            plan.step("promoted practice squads",
                      lambda: step_promoted_ps(plan, deps.ps_without_contract(cur, calendar)))
        if stage != OFFSEASON_START:
            kept = plan.step("kept retirees", deps.kept_retirees, cur, season) or set()
            if kept:
                plan.step("restore retirees", step_restore_retirees, plan, kept, stored)
    if stage == RESIGN:
        plan.step("re-signings", lambda: step_moves(plan, deps.resign_decisions(cur, season, seed), PRIORITY_STAGE,
                                                    "resign"))
    elif stage in FA_STAGES:
        plan.step("free agency", step_free_agency, plan, deps, cur, seed)
    elif stage == DRAFT:
        def _draft():
            got = deps.draft_inputs(cur, season)
            # a deps fake (tests) may still give only the three original values: then the class has no comp schedule
            slots, boards, jr = got[0], got[1], got[2]
            comp_schedule = got[3] if len(got) > 3 else None
            if not slots:
                plan.warn("no draft order (draft_picks.overall_pick) for the coming draft: no picks planned")
                return
            step_draft(plan, slots, boards, jr, seed, comp_schedule)
        plan.step("draft", _draft)
    elif stage == UDFA:
        plan.step("redraft", step_redraft, plan, cur)
        plan.step("post-draft roster limit", step_post_draft_trim, plan, cur)
        plan.step("undrafted free agents", step_udfa, plan, deps, cur, seed)
    elif stage == PRESEASON:
        plan.step("preseason roster limit", step_cutdown, plan, deps, cur, seed, limit=te.OFFSEASON_ROSTER_LIMIT)
    elif stage == CUTDOWN:
        plan.step("practice squad demotions", step_practice_squad, plan, deps, cur, seed, phases=("PS_DEMOTE",))
        plan.step("cut-down", step_cutdown, plan, deps, cur, seed)
        plan.step("practice squad", step_practice_squad, plan, deps, cur, seed,
                  phases=("PS_PROMOTE", "RELEASE", "SIGN"))
    # Combine position tryouts: once per class at the COMBINE stop, after the stage's own work (D4, POSITION_TRYOUTS_PLAN
    # §2.4-§2.5). Idempotent through the class's own COMBINE tryout events; a dry run prints the plan and writes nothing.
    if stage == COMBINE:
        plan.step("combine tryouts", step_combine_tryouts, plan, cur, dry_run)
    # The coaching staff write: the first offseason stop and every later one while the save still differs
    # (COACH_SAVE_WRITES_PLAN §2.6; plan_staff_edits returns an empty list once the save matches Mu).
    if stage in STAFF_STAGES or (mirror is not None and mirror.staff_changed and stage == REGULAR_WEEK):
        plan.step("staff", step_staff, plan, cur, snapshot)

    # 5. rosters and depth charts
    if stage in IN_SEASON or stage in NEW_YEAR_STAGES:
        user_teams = plan.step("user teams", deps.user_team_ids, cur) or set()
        jr_charts = plan.step("JR charts", deps.jr_charts, cur, calendar) or {}
        schemes = plan.step("schemes", deps.team_schemes, cur, calendar) or {}
        plan.step("coach depth charts", step_coach_charts, plan, deps, cur, user_teams, jr_charts, schemes)
        if stage in IN_SEASON:
            plan.step("roster legality", step_legality, plan, MAX_ACTIVE)
    if rating_rows and (stage in PROGRESSION_STAGES or retry_offseason_start):
        plan.counts["drift_ratings_left_to_progression"] = len(rating_rows)
    elif rating_rows:
        plan.step("drift ratings", step_drift_ratings, plan, deps, rating_rows)

    # 6. progression, prepared against the players this write keeps (eligibility fixed first), then one document
    league_edits, summary = plan.finalize()
    released = set(plan.release)
    prepared, prog_info = prepare_progression(cur, deps, snapshot, stage, season, week, source_fingerprint, released,
                                              retry_offseason=retry_offseason_start, retired=set(plan.retires))
    moved = {g: m for g, (m, _, _) in plan.claimed.items() if m in MOVE_FIELDS}
    edits = compose(league_edits, prepared["document"] if prepared else None, released, moved,
                    mismatched=plan.mismatched_pgids, expected_identities=plan.expected_identities())
    for p in plan.db["pending"]:
        ok, reason = plan.results.get(p["tag"], (False, "not planned"))
        p["status"], p["reason"] = ("WRITTEN" if ok else "REFUSED"), (None if ok else reason)
    for o in plan.db["offers"]:
        ok, reason = plan.results.get(o["tag"], (False, "not planned")) if o.get("tag") else (True, None)
        if o.get("user"):
            if ok:
                plan.db["written_offer_ids"].append(o["id"])
            elif o.get("refuse_on_block"):
                o["status"] = "REFUSED"
                o["reason"] = reason
            else:
                o["skip"] = True                   # JR's offer is already ACCEPTED; leave it if refused
        elif not ok:
            o["status"] = "REFUSED"
            o["reason"] = reason
    summary["written_offer_ids"] = sorted(set(plan.db["written_offer_ids"]))
    summary["pending_written"] = sum(1 for p in plan.db["pending"] if p["status"] == "WRITTEN")
    summary["pending_refused"] = sum(1 for p in plan.db["pending"] if p["status"] == "REFUSED")
    for t in plan.db["engine_trades"]:
        if t.get("status") == "EXPIRED":           # past its window: expired below, never retried
            continue
        ok, reason = plan.results.get(t["tag"], (False, "not planned"))
        t["status"], t["reason"] = ("WRITTEN" if ok else "REFUSED"), (None if ok else reason)
    summary["engine_trades"] = len(plan.db["engine_trades"])
    summary["engine_trades_written"] = sum(1 for t in plan.db["engine_trades"] if t["status"] == "WRITTEN")
    summary["engine_trades_failed"] = sum(1 for t in plan.db["engine_trades"] if t["status"] == "REFUSED")
    summary["engine_trades_failed_ids"] = [t["id"] for t in plan.db["engine_trades"] if t["status"] == "REFUSED"]
    summary["engine_trades_expired"] = [t["id"] for t in plan.db["engine_trades"] if t["status"] == "EXPIRED"]
    summary["drift"] = {k: len(v) for k, v in drift.items() if isinstance(v, list)}
    summary["drift_ratings_left_to_progression"] = plan.counts.get("drift_ratings_left_to_progression", 0)
    summary["progression"] = prog_info
    summary["players_edited"] = len(edits.get("players") or [])
    summary["records"] = len(edits.get("records") or [])
    if plan.db.get("salary_cap"):
        summary["salary_cap"] = dict(plan.db["salary_cap"])
    report = getattr(deps, "personality_report", None)
    if report is not None:
        summary["personality"] = report()
    summary["retirement_window"] = retirement_window_summary(plan)
    summary["waiver_run"] = bool(plan.waiver_run)
    if retry_offseason_start:
        summary["retried_offseason_start"] = True
    if plan.db.get("mirror"):
        summary["mirror"] = dict(plan.db["mirror"])
    if plan.db.get("draft_plan") is not None:
        summary["draft_plan"] = plan.db["draft_plan"]
        summary["draft_class_pgids"] = plan.db.get("draft_class_pgids") or []
    if plan.db.get("combine_tryouts") is not None:
        summary["combine_tryouts"] = plan.db["combine_tryouts"]
    if plan.db.get("post_draft_trim") is not None:
        summary["post_draft_trim"] = plan.db["post_draft_trim"]
    return {"stage": stage, "wave": plan.wave, "season": season, "week": week, "calendar_year": calendar,
            "seed": seed, "edits": edits, "edits_hash": canonical_hash(edits), "league_edits": league_edits,
            "prepared": prepared, "progression": prog_info, "summary": summary, "drift": drift,
            "deferred": plan.deferred, "warnings": plan.warnings, "errors": plan.errors, "db": plan.db,
            "team_ids": plan.teams, "pid_by_pgid": plan.pid_by_pgid, "cap": plan.cap,
            "trade_cap_db": plan.trade_cap_db}


def retirement_window_summary(plan):
    """summary["retirement_window"] (RETIREMENT_WINDOW_PLAN §2.2): every run stores the roster image the save holds
    after its write ({pgid: [status, team_index]}, the next run's baseline); offseason runs add the decision record
    (role "decision") or the window record (role "window"); other runs have role "image"."""
    view = dict(plan.view)
    view.update(plan.image_overrides)
    out = {"version": rw.WINDOW_VERSION, "role": "image", "season": plan.season,
           "stop": rw.stop_name(plan.stage, plan.wave)}
    if plan.retirement_window:
        out.update(plan.retirement_window)
    out["roster_image"] = rw.roster_image(view)
    return out


def report_summary(summary):
    """The run summary as printed in the run report: the roster image is left out (it stays in league_office_runs)."""
    rwin = summary.get("retirement_window")
    if not isinstance(rwin, dict) or "roster_image" not in rwin:
        return summary
    return dict(summary, retirement_window={k: v for k, v in rwin.items() if k != "roster_image"})


# -------------------------------------------------------------- read-back ----
def verify_read_back(edits, snapshot):
    """Independent check of a written copy's snapshot against the document: released players are free agents,
    signed and traded players on their new teams, player fields as written. Returns mismatches."""
    players = players_by_pgid(snapshot, on_ambiguous="skip")
    bad = []
    for g in edits.get("release") or []:
        p = players.get(g)
        if not p or p.get("status") != "FreeAgent" or p.get("team_index") != FREE_AGENT_TEAM:
            bad.append(f"pgid {g}: released but {p and (p.get('status'), p.get('team_index'))}")
    for g in edits.get("retire") or []:
        p = players.get(g)
        if not p or p.get("status") != "Retired" or p.get("team_index") != FREE_AGENT_TEAM:
            bad.append(f"pgid {g}: retired but {p and (p.get('status'), p.get('team_index'))}")
    for s in edits.get("sign") or []:
        p = players.get(s["pgid"])
        want = "Signed" if s["list"] == "Roster" else "PracticeSquad"
        if not p or p.get("status") != want or p.get("team_index") != s["team_index"]:
            bad.append(f"pgid {s['pgid']}: signed to {s['team_index']} but {p and (p.get('status'), p.get('team_index'))}")
    for t in edits.get("trade") or []:
        for g in t["pgids"]:
            p = players.get(g)
            if not p or p.get("team_index") != t["to_team_index"]:
                bad.append(f"pgid {g}: traded to {t['to_team_index']} but on {p and p.get('team_index')}")
    checked = {"IsInjuredReserve": ("injury", "injured_reserve"), "MinInjuryDuration": ("injury", "min_weeks"),
               "MaxInjuryDuration": ("injury", "max_weeks"), "ConfidenceRating": (None, "confidence"),
               "ContractStatus": (None, "status"), "TeamIndex": (None, "team_index"),
               "Position": (None, "position"), "PlayerType": (None, "archetype"),
               "PLYR_CAPSALARY": (None, "cap_salary")}
    for e in edits.get("players") or []:
        p = players.get(e["pgid"])
        if p is None:
            bad.append(f"pgid {e['pgid']}: not in the written save")
            continue
        for k, v in (e.get("set") or {}).items():
            if k.endswith("Rating") and k[:-6] in (p.get("ratings") or {}):
                got = p["ratings"][k[:-6]]
            elif k in checked:
                grp, key = checked[k]
                got = (p.get(grp) or {}).get(key) if grp else p.get(key)
            else:
                continue
            if got != v:
                bad.append(f"pgid {e['pgid']} {k}: wrote {v}, read {got}")
    for r in edits.get("records") or []:
        if r.get("table") == "SalaryInfo" and r.get("row") == 0 and "TeamSalaryCap" in (r.get("set") or {}):
            written_raw = r["set"]["TeamSalaryCap"]
            sc = snapshot.get("salary_cap")
            if sc:
                raw_got = sc.get("raw_team_salary_cap")
                if raw_got != written_raw:
                    bad.append(f"SalaryInfo row 0 raw_team_salary_cap: wrote {written_raw}, read {raw_got}")
                expected_units = written_raw + ce.SALARY_CAP_OFFSET_UNITS
                units_got = sc.get("team_salary_cap")
                if units_got != expected_units:
                    bad.append(f"SalaryInfo row 0 team_salary_cap: expected {expected_units}, read {units_got}")
    return bad


# -------------------------------------------------------------------- run ----
def franchise_closed_confirmed(flag):
    return bool(flag) or os.environ.get(FRANCHISE_CLOSED_ENV, "").strip().lower() in ("1", "true", "yes")


def default_seed(snapshot, stage, wave):
    s = snapshot.get("season") or {}
    league = (snapshot.get("franchise") or {}).get("league_id")
    return f"league_office:{league}:{s.get('calendar_year')}:{stage}:{wave or 0}:{s.get('week_index')}"


def _insert_run(cur, plan_or_meta, save_name, status, edits=None, summary=None, drift=None, error=None):
    cur.execute("""INSERT INTO league_office_runs (season, week, stage, save_name, status, edits, summary, drift, error,
                                                  finished_at)
                   VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s::jsonb, %s,
                           CASE WHEN %s = 'PLANNED' THEN NULL ELSE now() END) RETURNING id""",
                (plan_or_meta["season"], plan_or_meta["week"], plan_or_meta["stage"], save_name, status,
                 json.dumps(edits or {}), json.dumps(summary, default=str) if summary is not None else None,
                 json.dumps(drift, default=str) if drift is not None else None, error, status))
    return cur.fetchone()[0]


def _finish_run(cur, run_id, status, edits=None, summary=None, drift=None, error=None):
    cur.execute("""UPDATE league_office_runs SET status = %s, edits = COALESCE(%s::jsonb, edits),
                   summary = COALESCE(%s::jsonb, summary), drift = COALESCE(%s::jsonb, drift), error = %s,
                   finished_at = now() WHERE id = %s""",
                (status, json.dumps(edits) if edits is not None else None,
                 json.dumps(summary, default=str) if summary is not None else None,
                 json.dumps(drift, default=str) if drift is not None else None, error, run_id))


def writer_staff_report(text):
    """The staff summary save_writer.mjs prints (`staff: N released, ... {json}`), parsed; None when the write carried
    no staff block. Its `presentation_ids` are the new Coach.PresentationIds Mu stores (COACH_SAVE_WRITES_PLAN §2.6)."""
    for line in (text or "").splitlines():
        line = line.strip()
        if not line.startswith("staff: "):
            continue
        found = re.search(r"(\{.*\})\s*$", line)
        if not found:
            continue
        try:
            return json.loads(found.group(1))
        except ValueError:
            continue
    return None


def _affected_rows(cur):
    """How many rows the last UPDATE changed (`cur.rowcount`). A fake cursor that has no rowcount changed the one
    row its statement named; psycopg answers 0 for an UPDATE that matched nothing."""
    n = getattr(cur, "rowcount", None)
    return 1 if n is None else max(n, 0)


def record_staff_presentation_ids(cur, staff, cleared=None):
    """Store the ids staff.mjs gave the created coaches back on coach_madden_profiles: presentation_id and
    written_at for each profile the writer names. Returns how many profiles it actually updated — `cur.rowcount`,
    so a key naming no profile is not counted (M-4278 NIT).

    A new id can collide with a profile still holding one: `staff.mjs` allocates `max(live PresentationId) + 1`, so
    a profile keeps an id no live save coach has after a staff write rolled back following the save write, a coach
    deleted in the save, or a save restored to an earlier point. The new id is fresh by construction, so that holder
    is stale: it is cleared first and each clear is appended to `cleared` (dicts of key, presentation_id,
    person_kind, person_id). Keeping the stale link instead — the guard M-4271 added — pointed it at the record the
    save had just created for a different person and left the created coach unlinked, so the next run recreated him
    or moved the new record into the holder's seat (M-4280 NEW-G1). The `coach_madden_profiles_pid` unique index
    never sees the collision, so a write that already reached the save cannot abort on it."""
    ids = (staff or {}).get("presentation_ids") or []
    if not ids or not _staff_table(cur, "coach_madden_profiles"):
        return 0
    written = 0
    for entry in ids:
        key, pid = entry.get("key"), entry.get("presentation_id")
        if not isinstance(key, str) or not isinstance(pid, int):
            continue
        kind, _, ident = key.partition("-")
        if not ident.isdigit():
            continue
        person_kind = "COORD" if kind == "coord" else "COACH"
        person_id = int(ident)
        cur.execute("SELECT person_kind, person_id FROM coach_madden_profiles WHERE presentation_id = %s", (pid,))
        holder = cur.fetchone()
        if holder is not None and (holder[0], holder[1]) != (person_kind, person_id):
            cur.execute("""UPDATE coach_madden_profiles SET presentation_id = NULL
                           WHERE presentation_id = %s AND (person_kind, person_id) <> (%s, %s)""",
                        (pid, person_kind, person_id))
            if cleared is not None and _affected_rows(cur):
                cleared.append({"key": key, "presentation_id": pid,
                                "person_kind": holder[0], "person_id": holder[1]})
        cur.execute("""UPDATE coach_madden_profiles SET presentation_id = %s, written_at = now()
                       WHERE person_kind = %s AND person_id = %s""", (pid, person_kind, person_id))
        written += _affected_rows(cur)
    return written


def _emit_refused_offer_notices(cur, plan, offers):
    """Emit one inbox notice per JR accepted offer marked REFUSED by step_accepted_offers. A notice that fails
    never fails a save already written."""
    refused = [o for o in offers if o.get("user") and o.get("status") == "REFUSED"]
    if not refused:
        return
    from engines.inbox import actors, store
    from engines.inbox.kinds import league_office as league_office_kind
    if not store.installed(cur):
        return
    cur.execute("SAVEPOINT refused_offer_notices")
    try:
        season, week, stage = plan["season"], plan["week"], plan.get("stage")
        offseason_stage = stage if stage not in IN_SEASON else None
        tick = store.tick_of(week, offseason_stage)
        stage_upper = str(offseason_stage).upper() if offseason_stage else None
        if tick is not None and season is not None:
            # STAGE_WEEKS puts CUTDOWN=31 before PRESEASON=32, but real stop order is PRESEASON -> CUTDOWN -> week 1.
            if stage_upper == "CUTDOWN":
                expires_season, expires_week = int(season) + 1, 1
            elif stage_upper == "PRESEASON":
                expires_season, expires_week = int(season), store.TICKS_PER_SEASON
            elif tick >= store.TICKS_PER_SEASON:
                expires_season, expires_week = int(season) + 1, 1
            else:
                expires_season, expires_week = int(season), tick + 1
        else:
            expires_season, expires_week = None, None
        for o in refused:
            tid, pid, pname = o.get("team_id"), o.get("player_id"), o.get("player_name")
            if tid is None or pid is None:
                cur.execute("SELECT team_id, player_id FROM contract_offers WHERE id = %s", (o["id"],))
                row = cur.fetchone()
                if not row:
                    continue
                tid, pid = row[0], row[1]
            if not pname:
                cur.execute("SELECT COALESCE(full_name, player_name) FROM players WHERE id = %s", (pid,))
                prow = cur.fetchone()
                pname = prow[0] if prow and prow[0] else f"Player {pid}"
            cur.execute("SELECT abbreviation FROM teams WHERE id = %s", (tid,))
            trow = cur.fetchone()
            abbr = trow[0] if trow else None
            actor = actors.actor_for(cur, abbr, "GM") if abbr else None
            reason = o.get("reason") or "the signing was refused"
            thread_id = store.create_thread(cur, {
                "team_id": tid,
                "kind": league_office_kind.KIND,
                "actor_role": actor.role if actor is not None else "TEAM",
                "actor_id": str(actor.persona_id) if actor is not None else "TEAM",
                "counterpart_type": league_office_kind.COUNTERPART_TYPE,
                "counterpart_id": league_office_kind.COUNTERPART_ID,
                "counterpart_name": league_office_kind.COUNTERPART_NAME,
                "subject": f"Offer refused: {pname}"[:255],
                "status": "OPEN",
                "started_by": "SYSTEM",
                "source_ref": f"offer_refused:{o['id']}",
                "link_table": "contract_offers",
                "link_id": o["id"],
                "state": {"offer_id": o["id"], "player_id": pid, "reason": reason},
                "season": season,
                "week": week,
                "offseason_stage": offseason_stage,
                "expires_season": expires_season,
                "expires_week": expires_week,
            }, enforce_cap=False)
            if thread_id is not None:
                facts = {"offer_id": o["id"], "player_id": pid, "player": pname, "reason": reason}
                body = league_office_kind.template("OFFER_REFUSED", facts)
                store.add_message(
                    cur, thread_id, "SYSTEM", body, "TEMPLATE",
                    options=[dict(league_office_kind.ACKNOWLEDGE)],
                    facts=facts,
                    at={"season": season, "week": week, "offseason_stage": offseason_stage},
                )
        cur.execute("RELEASE SAVEPOINT refused_offer_notices")
    except Exception as e:      # noqa: BLE001 - a notice never fails a save already written
        cur.execute("ROLLBACK TO SAVEPOINT refused_offer_notices")
        cur.execute("RELEASE SAVEPOINT refused_offer_notices")
        log.warning("refused offer notice skipped: %s", e)


def notify_staff_written(plan):
    """Phone notices after a staff write: what the write applied to the save (COACH_SAVE_WRITES_PLAN §2.6). A notice
    that fails never fails a save already written."""
    staff = (plan.get("db") or {}).get("staff") or {}
    report = staff.get("report") or []
    if not report:
        return

    def line(r):
        who = r.get("person") or f"pgid {r.get('pgid')}"
        label = " ".join(x for x in (r.get("team"), r.get("role")) if x)
        return f"{label}: {who}" if label else who

    try:
        from pipeline.notify import notify
        fired = [r for r in report if r.get("action") == "release"]
        hired = [r for r in report if r.get("action") in ("assign", "create")]
        if fired:
            notify(f"Mu's {staff.get('target_season')} staff write released these coaches in Madden: "
                   f"{'; '.join(line(r) for r in fired)}.", title="Mu: coaches fired", tags=("door",))
        if hired:
            who = "; ".join(f"{line(r)} ({r.get('action')})" for r in hired)
            notify(f"Mu's {staff.get('target_season')} staff write applied these coaches in Madden: {who}.",
                   title="Mu: coaches hired", tags=("handshake",))
    except Exception as e:      # noqa: BLE001 - a notice never fails a save already written
        log.warning("staff notice skipped: %s", e)


def record_written(cur, plan, run_id, deps=None):
    """What a successful write makes true in the database: pending moves' statuses, the trades this write made
    (players in the save, picks in Mu's books, proposals EXECUTED, CPU transcripts published), depth charts stored
    (MU_COACH, JR), injuries.mu_weeks_out, retirement_decisions, offer statuses."""
    from engines import depth_chart_engine as dce
    db, season, week = plan["db"], plan["calendar_year"], plan["week"]
    for p in db["pending"]:
        cur.execute("UPDATE franchise_pending_moves SET status = %s, reason = %s, written_run = %s WHERE id = %s",
                    (p["status"], p["reason"], run_id, p["id"]))
    pid_by_pgid = plan["pid_by_pgid"]
    charts = {c["team_index"]: c for c in plan["edits"].get("depthCharts") or []}
    sources = {c["team_index"]: c for c in db["charts"]}
    for p in db["pending"]:
        if p["kind"] == "DEPTH_CHART" and p["status"] == "WRITTEN":
            ti = next((i for i, t in plan["team_ids"].items() if t == p["team_id"]), None)
            sources[ti] = {"team_index": ti, "team_id": p["team_id"], "source": "JR"}
    for ti, c in sources.items():
        if ti not in charts:
            continue
        chart = {slot: [pid_by_pgid[g] for g in gs if g in pid_by_pgid] for slot, gs in charts[ti]["slots"].items()}
        dce.store(cur, c["team_id"], season, week, chart, c["source"])
    for i in db["injuries"]:
        cur.execute("UPDATE injuries SET mu_weeks_out = %s WHERE season = %s AND week = %s AND player_id = %s",
                    (i["mu_weeks_out"], season, week, i["player_id"]))
    for r in db["retirements"]:
        cur.execute("""INSERT INTO retirement_decisions (season, player_id, madden_retired, mu_keep, reason)
                       VALUES (%s, %s, %s, %s, %s) ON CONFLICT (season, player_id) DO UPDATE
                       SET madden_retired = EXCLUDED.madden_retired, mu_keep = EXCLUDED.mu_keep,
                           reason = EXCLUDED.reason""",
                    (plan["season"], r["player_id"], bool(r.get("madden_retired", True)), r["mu_keep"], r["reason"]))
    for o in db["offers"]:
        if o.get("skip") or not o.get("status"):
            continue
        cur.execute("""UPDATE contract_offers
                       SET status = %s,
                           utility = COALESCE(%s, utility),
                           counter = COALESCE(%s::jsonb, counter),
                           reason = %s
                       WHERE id = %s""",
                    (o["status"], o.get("utility"),
                     json.dumps(o["counter"]) if o.get("counter") is not None else None,
                     o.get("reason"), o["id"]))
    _emit_refused_offer_notices(cur, plan, db["offers"])
    sweep = db.get("offer_sweep")
    resolved = list(db.get("resolved_offer_players") or ())
    if sweep or resolved:
        decided = sorted(set((sweep or {}).get("decided") or ()) | set(resolved))
        sweep_stage = (sweep or {}).get("stage")
        sweep_wave = (sweep or {}).get("wave")
        cur.execute("""UPDATE contract_offers o
                       SET status = 'EXPIRED'
                       WHERE o.season = %s
                         AND o.from_user = false
                         AND o.status = 'OPEN'
                         AND (
                             o.player_id = ANY(%s::int[])
                             OR (%s::smallint IS NOT NULL AND o.stage = %s::text AND o.wave <= %s::smallint)
                             OR EXISTS (
                                 SELECT 1 FROM contract_offers x
                                 WHERE x.season = o.season
                                   AND x.stage = o.stage
                                   AND x.wave IS NOT DISTINCT FROM o.wave
                                   AND x.player_id = o.player_id
                                   AND x.status <> 'OPEN'
                             )
                         )""",
                    (plan["season"], decided, sweep_wave, sweep_stage, sweep_wave))
    edits = plan.get("edits") or {}
    stage = plan.get("stage")
    switch_pgids = {s["pgid"] for s in (edits.get("sign") or []) if s.get("switch")}
    released_pids = sorted({
        pid_by_pgid[g] for g in (edits.get("release") or [])
        if g not in switch_pgids and g in pid_by_pgid
    })
    if released_pids:
        if stage in IN_SEASON or (stage is None and week is not None and 1 <= week <= 23):
            rel_week = week
        elif stage in NEW_YEAR_STAGES or (stage is None and week is not None and week >= 31):
            rel_week = 0
        else:
            rel_week = 24
        cur.execute("UPDATE player_seasons SET released_week = %s WHERE season = %s AND player_id = ANY(%s::int[])",
                    (rel_week, season, released_pids))
        cur.execute("""UPDATE player_contracts SET status = 'RELEASED'
                       WHERE season = %s AND player_id = ANY(%s::int[]) AND status = 'ACTIVE'""",
                    (season, released_pids))
    in_year_sign = (stage in IN_SEASON or stage in NEW_YEAR_STAGES
                    or (stage is None and week is not None and (1 <= week <= 23 or week >= 31)))
    for s in edits.get("sign") or []:
        pid = pid_by_pgid.get(s["pgid"])
        to_team_id = plan["team_ids"].get(s.get("team_index"))
        if pid is None:
            continue
        if in_year_sign and to_team_id is not None:
            cur.execute("""UPDATE player_seasons SET team_id = %s, released_week = NULL
                           WHERE season = %s AND player_id = %s""", (to_team_id, season, pid))
        else:
            cur.execute("UPDATE player_seasons SET released_week = NULL WHERE season = %s AND player_id = %s",
                        (season, pid))
        cur.execute("""UPDATE player_contracts SET status = 'SUPERSEDED'
                       WHERE season = %s AND player_id = %s AND status = 'RELEASED'""", (season, pid))
    redraft = edits.get("redraft") or {}
    for entry in (redraft.get("reassign") or []) + (redraft.get("sign") or []):
        pid = pid_by_pgid.get(entry.get("pgid"))
        if pid is not None:
            d_team = plan["team_ids"].get(entry.get("team_index"))
            cur.execute(
                "UPDATE players SET draft_round = %s, draft_pick = %s, draft_team_id = %s WHERE id = %s",
                (entry.get("draft_round"), entry.get("draft_pick"), d_team, pid),
            )
    for raw_g in redraft.get("release") or []:
        g = raw_g.get("pgid") if isinstance(raw_g, dict) else raw_g
        pid = pid_by_pgid.get(g)
        if pid is not None:
            cur.execute(
                "UPDATE players SET draft_round = NULL, draft_pick = NULL, draft_team_id = NULL WHERE id = %s",
                (pid,),
            )
    _record_trades(cur, plan, run_id)
    cleared = []
    recorded = record_staff_presentation_ids(cur, (db.get("staff") or {}).get("written"), cleared)
    if recorded or cleared:
        summary = plan.get("summary")
        if summary is not None:         # --recover's record has no summary; the warning below still reports
            staff_summary = summary.setdefault("staff", {})
            staff_summary["presentation_ids_recorded"] = recorded
            if cleared:
                staff_summary["presentation_ids_cleared"] = cleared
    for c in cleared:
        msg = (f"staff write: cleared presentation id {c['presentation_id']} from the stale profile "
               f"{c['person_kind']} {c['person_id']} so {c['key']} can take it")
        log.warning(msg)
        if plan.get("warnings") is not None:
            plan["warnings"].append(msg)
            # The recorded summary's count is the plan-time one; a clear is a warning this run really made, so the
            # count reflects the list (M-4286 NIT-3).
            summary = plan.get("summary")
            if summary is not None:
                summary["warnings"] = len(plan["warnings"])
    _record_mirror(cur, plan, run_id)
    _apply_db(cur, plan, deps)


MIRROR_TXN_TYPES = {"SIGN": "SIGNED", "RELEASE": "RELEASED", "TRADE": "TRADED"}
LINK_METHODS = ("EXACT", "ESPN", "ALIAS", "FUZZY", "OVERRIDE", "CREATED")


def _record_mirror(cur, plan, run_id):
    """The NFL mirror's side effects of a successful write (NFL_WEEKLY_MIRROR_PLAN §2.9): the week row WRITTEN with
    its run, one `transactions` row per applied SIGN / RELEASE / TRADE, the links of this week's new identities, and
    the injury-switch state it left the save in.

    The move rows take the outcomes `step_nfl_mirror` recorded (audit-4 U6 F3): a refused move stays REFUSED, a
    skipped one SKIPPED, and only an applied move is WRITTEN; the week's counts and report describe those applied
    results. A CHART move is written when `step_coach_charts` actually stored a MU_COACH chart for its team."""
    mirror = (plan.get("db") or {}).get("mirror")
    setting = (plan.get("db") or {}).get("mirror_setting")
    if not mirror and not setting:
        return
    from engines.nfl_mirror import store as mirror_store
    if mirror:
        season, week = int(mirror["season"]), int(mirror["week"])
        outcomes = mirror.get("outcomes") if "moves" in mirror else None
        if outcomes is None:        # an operation recorded before the per-move outcomes: keep the old marking
            mirror_store.mark_written(cur, season, week, run_id)
        else:
            outcomes = dict(outcomes)
            _mirror_chart_outcomes(plan, mirror, outcomes)
            counts, report = _mirror_applied(mirror, outcomes)
            mirror_store.mark_written(cur, season, week, run_id, outcomes=outcomes, counts=counts, report=report)
        _record_mirror_transactions(cur, mirror)
        _record_mirror_links(cur, mirror, mirror_store)
    if setting:
        mirror_store.set_injuries_state(cur, setting["state"])


def _mirror_chart_outcomes(plan, mirror, outcomes):
    """Fill each CHART move's outcome from whether `step_coach_charts` stored a MU_COACH chart for its team."""
    charts = {int(c["team_index"]) for c in (plan.get("db") or {}).get("charts") or []
              if c.get("source") == "MU_COACH"}
    by_team_id = {team_id: int(index) for index, team_id in (plan.get("team_ids") or {}).items()}
    for move in mirror.get("moves") or []:
        if move.get("kind") != "CHART":
            continue
        tag = (move.get("detail") or {}).get("tag")
        if not tag or tag in outcomes:
            continue
        if by_team_id.get(move.get("to_team_id")) in charts:
            outcomes[tag] = ["WRITTEN", None]
        else:
            outcomes[tag] = ["SKIPPED", "no MU_COACH chart was written for this team"]


def _mirror_applied(mirror, outcomes):
    """(counts, report) for the week row, from the move outcomes: only applied moves are counted by kind."""
    counts = {}
    refused = skipped = 0
    for move in mirror.get("moves") or []:
        tag = (move.get("detail") or {}).get("tag")
        outcome = outcomes.get(tag) or [move.get("status") or "SKIPPED"]
        if isinstance(outcome, (list, tuple)):
            status = str(outcome[0] if outcome else "SKIPPED")
        elif isinstance(outcome, dict):
            status = str(outcome.get("status") or "")
        else:
            status = str(outcome or "")
        status = status.upper()
        if status == "WRITTEN":
            kind = str(move.get("kind") or "").lower()
            counts[kind] = counts.get(kind, 0) + 1
        elif status == "REFUSED":
            refused += 1
        else:
            skipped += 1
    counts = {k: v for k, v in sorted(counts.items())}
    roster_moves = sum(counts.get(k, 0) for k in
                       ("release", "sign", "trade", "ps", "ir", "activate", "create"))
    parts = [f"NFL mirror week {mirror.get('real_week')} ({mirror.get('mode')}): "
             f"{roster_moves} roster moves written",
             ", ".join(f"{v} {k}" for k, v in sorted(counts.items())) or "none"]
    review = mirror.get("review") or []
    candidates = sum(1 for r in review if r.get("status") == "candidate")
    ambiguous = sum(1 for r in review if r.get("status") == "ambiguous")
    if candidates or ambiguous:
        parts.append(f"review: {candidates} cross-position candidate(s), {ambiguous} ambiguous name(s)")
    staff_written = counts.get("staff", 0)
    if staff_written:
        parts.append(f"{staff_written} staff change(s)")
    if counts.get("setting"):
        parts.append("injury switches")
    if refused or skipped:
        parts.append(f"{refused} refused, {skipped} skipped")
    return counts, "; ".join(parts)


def _record_mirror_links(cur, mirror, mirror_store):
    """Persist this week's links with the method that decided them (audit-4 U6 F4): a CREATED link through
    `store.add_created_link`, an ordinary/override one as the linker recorded it.

    Each link rides its own SAVEPOINT (audit-5 U18 R2): a tolerated failure (a conflicting link, or a person the
    evidence cannot add) rolls back that one row only, so the acknowledgement transaction stays usable and a later
    statement never meets `InFailedSqlTransaction`."""
    for index, link in enumerate(mirror.get("links") or []):
        if link.get("player_id") is None or not link.get("gsis_id"):
            continue
        method = str(link.get("method") or "CREATED").upper()
        evidence = dict(link.get("evidence") or {})
        savepoint = f"nfl_mirror_link_{index}"
        cur.execute(f"SAVEPOINT {savepoint}")
        try:
            if method == "CREATED":
                mirror_store.add_created_link(cur, link["player_id"], link["gsis_id"], evidence)
            else:
                _record_link(cur, link["player_id"], link["gsis_id"], method, link.get("score"), evidence)
        except Exception as e:      # noqa: BLE001 - a link already known must not fail a written save
            cur.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
            cur.execute(f"RELEASE SAVEPOINT {savepoint}")
            log.warning("NFL mirror: link %s -> %s (%s) not stored (%s)",
                        link.get("gsis_id"), link["player_id"], method, e)
        else:
            cur.execute(f"RELEASE SAVEPOINT {savepoint}")


def _record_link(cur, player_id, gsis_id, method, score, evidence):
    """One ordinary `nfl_player_links` row (method EXACT / ESPN / ALIAS / FUZZY / OVERRIDE), idempotently.

    `nfl_player_links.gsis_id` references `nfl_players`, while the mirror's linker can accept a current newcomer the
    2025 history load does not have. The evidence's `person` identity adds that minimal row first, with the same
    `ON CONFLICT (gsis_id) DO NOTHING` shape as `store.add_created_link`; an existing historical person is never
    changed or deleted. A gsis or player already linked elsewhere is the existing ValueError path (audit-5 U18 R2)."""
    if method not in LINK_METHODS or method == "CREATED":
        raise ValueError(f"unknown link method {method!r}")
    cur.execute("SELECT player_id, gsis_id FROM nfl_player_links WHERE player_id = %s OR gsis_id = %s",
                (int(player_id), gsis_id))
    existing = cur.fetchall() or []
    if existing:
        if all(int(p) == int(player_id) and g == gsis_id for p, g in existing):
            return False
        raise ValueError(f"player {player_id} or {gsis_id} is already linked: {existing}")
    evidence = dict(evidence or {})
    person = evidence.get("person")
    if not isinstance(person, dict):
        person = evidence
    from engines.nfl_mirror import store as mirror_store
    mirror_store.ensure_person(cur, gsis_id, person)
    from psycopg.types.json import Jsonb
    cur.execute("""INSERT INTO nfl_player_links (player_id, gsis_id, method, score, evidence)
                   VALUES (%s, %s, %s, %s, %s)""",
                (int(player_id), gsis_id, method, score, Jsonb(evidence)))
    return True


def _record_mirror_transactions(cur, mirror):
    """One `transactions` row per mirrored SIGN / RELEASE / TRADE (the plan's row key and 'NFL mirror' raw text)."""
    season, week = int(mirror["season"]), int(mirror["week"])
    txn_date = f"{season} SEASON - WEEK {week}"
    for m in mirror.get("transactions") or []:
        kind = m.get("kind")
        if kind not in MIRROR_TXN_TYPES:
            continue
        gsis = m.get("gsis_id") or f"pgid{m.get('pgid')}"
        cur.execute("""INSERT INTO transactions (season, week, txn_date, type, player_id, player_name, position,
                           from_team_id, to_team_id, raw_text, row_key, seq, parse_ok, applied)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'NFL mirror', %s, 1, true, true)
                       ON CONFLICT (season, txn_date, row_key, seq) DO NOTHING""",
                    (season, week, txn_date, MIRROR_TXN_TYPES[kind], m.get("player_id"), m.get("player_name"),
                     m.get("position"), m.get("from_team_id"), m.get("to_team_id"),
                     f"mirror:{season}:{week}:{gsis}:{kind}"))


def _record_trades(cur, plan, run_id):
    """Every trade tag this write carried is executed in the database ONCE (TRADE_NEGOTIATIONS_PLAN §2.5): JR's
    TRADE pending moves that carry a `proposal_id`, and the engine's auto-approved deals (`("trade", pid)`). The
    save already got the player legs; front_office._execute moves the players, contracts, cap rows and picks in
    Mu's books and marks the proposal EXECUTED. An already-EXECUTED proposal is not executed again. A CPU deal
    whose flags carry `talks:<nid>` has its transcript published. A deal refused a second time (a player claimed
    each write) is expired through front_office.could_not_make. An old JR payload with no proposal_id is left to
    today's behaviour (nothing to execute)."""
    from engines import front_office as fo
    from engines import gm_talks
    db = plan.get("db") or {}
    talks = defaultdict(list)
    ids = []
    for p in db.get("pending") or []:
        payload = p.get("payload") or {}
        if p.get("kind") == "TRADE" and p.get("status") == "WRITTEN" and payload.get("proposal_id") is not None:
            ids.append(int(payload["proposal_id"]))
    for t in db.get("engine_trades") or []:
        if t.get("status") != "WRITTEN":
            continue
        ids.append(int(t["id"]))
        for f in t.get("flags") or []:
            nid = f.split(":", 1)[1] if isinstance(f, str) and f.startswith("talks:") else ""
            if nid.isdigit():
                talks[int(t["id"])].append(int(nid))
    for pid in dict.fromkeys(ids):
        try:
            proposal = fo._proposal(cur, pid)
        except Exception as e:      # noqa: BLE001 - a vanished proposal must not fail a save already written
            log.warning("trade #%s: not executed (%s)", pid, e)
            continue
        if proposal.get("status") != "EXECUTED":
            try:
                fo._execute(cur, proposal, "PROPOSED")
            except Exception as e:      # noqa: BLE001 - the save is already replaced; --recover must not wedge on it
                log.warning("trade #%s: not executed (%s)", pid, e)
                continue
            cur.execute("UPDATE gm_trade_proposals SET status = 'EXECUTED', "
                        "executed_at = COALESCE(executed_at, now()) WHERE id = %s", (pid,))
        for nid in talks.get(pid, []):
            gm_talks.publish_talk(cur, nid)
    for t in db.get("engine_trades") or []:
        expired = t.get("status") == "EXPIRED"
        if expired or (t.get("status") == "REFUSED" and int(t.get("refusals") or 0) >= 1):
            why = (t.get("reason") or "its trade window closed") if expired else \
                "the league office couldn't make it"
            try:
                fo.could_not_make(cur, t["id"], why)
            except Exception as e:      # noqa: BLE001 - already expired / gone: the retry is over either way
                log.warning("trade #%s: could not be expired (%s)", t["id"], e)


def _apply_db(cur, plan, deps=None):
    """Post-write database synchronization: syncs team_cap_seasons with new salary cap and move deltas."""
    if deps is None:
        deps = Deps()
    db = plan.db if hasattr(plan, "db") else (plan.get("db") or {})
    info = db.get("salary_cap")
    if not info:
        return
    season = info.get("season")
    cap_dollars = info.get("cap")
    if season is None or cap_dollars is None:
        return
    deps.sync_team_caps(cur, season, cap_dollars)

    cap_deltas = plan.cap if hasattr(plan, "cap") else (plan.get("cap") or {})
    teams = plan.teams if hasattr(plan, "teams") else (plan.get("team_ids") or {})
    teams_map = {int(k): v for k, v in teams.items()}
    # trades record_written executes move their own team_cap_seasons rows (trade_moves); leave their room out here
    trade_cap = plan.trade_cap_db if hasattr(plan, "trade_cap_db") else (plan.get("trade_cap_db") or {})
    trade_room = {int(k): v[0] for k, v in trade_cap.items()}

    madden_cap = info.get("madden_cap")
    if madden_cap is not None:
        cap_delta_units = (cap_dollars // ce.MONEY_UNIT) - (madden_cap // ce.MONEY_UNIT)
    else:
        cap_delta_units = 0

    for team_idx, deltas in cap_deltas.items():
        team_id = teams_map.get(int(team_idx))
        if team_id is None:
            continue
        room_units = deltas[0] - trade_room.get(int(team_idx), 0)
        move_room = room_units - cap_delta_units
        if move_room == 0:
            continue
        delta_dollars = move_room * ce.MONEY_UNIT
        cur.execute("""
            UPDATE team_cap_seasons
            SET cap_space = cap_space + %s,
                total_spend = total_spend - %s
            WHERE team_id = %s AND season = %s
        """, (delta_dollars, delta_dollars, team_id, season))


def replace_save(src, dest):
    """Atomically replaces `dest` with `src` (copy next to dest, then os.replace)."""
    tmp = dest + ".mu-league-office"
    shutil.copyfile(src, tmp)
    os.replace(tmp, dest)


def record_clone_sha(save_path, report=None, *, job="league-office", expect_before=None):
    """Re-record a CAREER-TUNE-* clone's sha after this run's verified write (JR D36, M-2160 F1).

    The clone's own sha256 is the pilot's guard (MADDEN_PILOT.md §5.9): a pilot job refuses a clone
    another writer changed. The league office IS Mu's own writer, so once the replacement has been
    read back and its sha256 checked it records what it left, and the next `advance` reads
    `unchanged` instead of being refused. Only the clone class is recorded — the managed
    `CAREER-MU*` saves are driven in place and are not guarded. A registry that cannot be read
    (M-2160 F3) is reported on the report and in the log and never fails a write that already
    happened: the next pilot run then refuses, naming the file.

    `expect_before` is the sha the office read from the clone before its write (`input_sha`, or the
    operation's `input_sha256` in `--recover`). The record is only written when the registry still
    names it: a foreign change that landed before the office ran is not blessed as Mu's, and the
    report carries `save_sha_foreign_change` (the sha the office expected and the one it found)
    while the next pilot run still refuses that change (audit-10 M-2214 N1)."""
    name = os.path.basename(str(save_path))
    if not name.upper().startswith("CAREER-TUNE-"):
        return None
    try:
        from tools.madden_pilot import jobs as pilot_jobs
    except Exception as e:          # noqa: BLE001 - the save is written; the record is not
        log.warning("the clone-sha registry was not updated for %s: %s", name, e)
        if report is not None:
            report["save_sha_error"] = str(e)
        return None
    try:
        sha = pilot_jobs.record_save_sha(name, save_path, status="ok", job=job,
                                         expect_before=expect_before)
    except pilot_jobs.SaveShaForeignChange as e:
        # The write happened; the record is refused, because the clone it started from is not the
        # one the last run left. The registry keeps the old record, so the next job still refuses.
        log.warning("the clone-sha registry was not updated for %s: %s", name, e)
        if report is not None:
            report["save_sha_error"] = str(e)
            report["save_sha_foreign_change"] = {"expected": e.expected, "found": e.found}
        return None
    except Exception as e:          # noqa: BLE001 - the save is written; the record is not
        log.warning("the clone-sha registry was not updated for %s: %s", name, e)
        if report is not None:
            report["save_sha_error"] = str(e)
        return None
    if report is not None and sha:
        report["save_sha256"] = sha
        report["save_sha_job"] = job
    return sha


# --------------------------------------------------- the operation record ----
def plan_record(plan):
    """What record_written needs, as JSON (stored with the operation so --recover can finish the run)."""
    return {"db": plan["db"], "stage": plan.get("stage"), "season": plan["season"], "week": plan["week"],
            "calendar_year": plan["calendar_year"], "wave": plan.get("wave"),
            "team_ids": {str(k): v for k, v in plan["team_ids"].items()},
            "pid_by_pgid": {str(k): v for k, v in plan["pid_by_pgid"].items()},
            "cap": {str(k): v for k, v in (plan.get("cap") or {}).items()},
            "trade_cap_db": {str(k): v for k, v in (plan.get("trade_cap_db") or {}).items()}}


def plan_from_record(record, edits):
    """record_written's plan dict back from a stored operation record."""
    return {"db": record["db"], "stage": record.get("stage"), "season": record["season"], "week": record["week"],
            "calendar_year": record["calendar_year"], "edits": edits,
            "team_ids": {int(k): v for k, v in record["team_ids"].items()},
            "pid_by_pgid": {int(k): v for k, v in record["pid_by_pgid"].items()},
            "cap": {int(k): v for k, v in (record.get("cap") or {}).items()},
            "trade_cap_db": {int(k): v for k, v in (record.get("trade_cap_db") or {}).items()}}


def new_operation(plan, run_id, save_path, input_sha256):
    """The durable operation record (§5.3a step 2): identity, fingerprints, the unchanged prepared envelope and the
    combined document's hash. The combined document itself is the run's edits column."""
    ident = canonical_hash({"run_id": run_id, "save": os.path.abspath(save_path), "stage": plan["stage"],
                            "season": plan["season"], "week": plan["week"], "input_sha256": input_sha256,
                            "combined_hash": plan["edits_hash"],
                            "progression_hash": (plan["prepared"] or {}).get("edits_hash")})
    return {"operation_id": ident, "run_id": run_id, "phase": "PREPARED", "save_path": os.path.abspath(save_path),
            "candidate_path": None, "edits_path": None, "input_sha256": input_sha256, "candidate_sha256": None,
            "output_sha256": None, "combined_hash": plan["edits_hash"], "prepared": plan["prepared"],
            "progression": plan["progression"], "record": plan_record(plan), "acknowledged_events": None}


def _store_operation(cur, run_id, op, summary, edits=None):
    cur.execute("UPDATE league_office_runs SET edits = COALESCE(%s::jsonb, edits), summary = %s::jsonb WHERE id = %s",
                (json.dumps(edits) if edits is not None else None,
                 json.dumps(dict(summary, operation=op), default=str), run_id))


def _load_run(cur, run_id):
    cur.execute("SELECT id, status, stage, save_name, edits, summary FROM league_office_runs WHERE id = %s",
                (run_id,))
    row = cur.fetchone()
    if not row:
        raise RecoveryError(f"no league_office_runs row {run_id}")
    load = lambda v: json.loads(v) if isinstance(v, str) else (v or {})    # noqa: E731
    return {"id": row[0], "status": row[1], "stage": row[2], "save_name": row[3], "edits": load(row[4]),
            "summary": load(row[5])}


# -------------------------------------------------------------------- run ----
def _conninfo(cur):
    """A DSN the annual articles can open for themselves. psycopg's `info.dsn` leaves the password out (it is
    redacted), so on a password-authenticated port the articles' own connection failed and they never published.
    The pipeline's configured DSN is used when it carries a password and targets the same database."""
    try:
        dsn = cur.connection.info.dsn
    except Exception:      # noqa: BLE001 - a fake cursor in tests
        return ls.DSN
    try:
        from psycopg.conninfo import conninfo_to_dict
        mine = conninfo_to_dict(dsn)
        configured = getattr(ls, "DSN", "") or ""
        theirs = conninfo_to_dict(configured) if configured else {}
        if configured and not mine.get("password") and theirs.get("password") \
                and theirs.get("dbname") == mine.get("dbname"):
            return configured
    except Exception:      # noqa: BLE001 - an unparsable DSN: use the connection's own
        pass
    return dsn


def _run_season(cur, run_id):
    """The season a run belongs to (None when the row or column is unreadable)."""
    try:
        cur.execute("SELECT season FROM league_office_runs WHERE id = %s", (run_id,))
        row = cur.fetchone()
        return row[0] if row else None
    except Exception:      # noqa: BLE001 - a fake cursor in tests
        return None


def _user_team_ids(cur):
    try:
        return Deps().user_team_ids(cur)
    except Exception:      # noqa: BLE001
        return set()


def _annual_summary(name, got):
    """The small, JSON-safe part of a producer's report (never a built article's text)."""
    if not isinstance(got, dict):
        return {"status": "ok"}
    keep = ("status", "season", "draft_season", "teams", "upgraded", "orders", "qfas", "awards", "draft_picks",
            "filed", "rolled", "fired", "payroll", "article_id", "articles_written")
    return {k: got[k] for k in keep if k in got} | {"status": got.get("status", "ok")}


def annual_offseason_steps(cur, stage, season, wave, out=print):
    """The league office's once-a-season DB producers and articles, run AFTER a WRITTEN FREE_AGENCY write (wave 1).

    Order: comp picks (before the draft, so lock_order sees them), staff contracts (payroll is current before the
    ledger), report cards + owner cash ledgers + CPU facility upgrades, then the two annual articles. Every step is
    optional and warning-only: a failure is recorded in the summary and never fails the write. Each runs in its own
    savepoint and is committed before the next, so the articles (which open their own connection) see the rows.
    Returns {step: summary} or None when this stage isn't an annual one.

    Comp picks re-run on EVERY free-agency wave (JR, 2026-11-09): `award_and_persist` deletes and re-inserts the
    season's QFA / award / comp-pick rows, so the last wave's signings are the ones the ledger counts — gating it on
    wave 1 missed wave 2 and the combine wave. Staff contracts, report cards and their articles still run once,
    after free agency's first wave."""
    annual_stage = stage in FA_STAGES
    if not annual_stage:
        return None
    first_wave = stage == FREE_AGENCY and (wave or 1) == 1
    conn = cur.connection
    results = {}

    def optional(name, fn):
        save = f"annual_{name.replace('-', '_')}"
        try:
            cur.execute(f"SAVEPOINT {save}")
            got = fn()
            cur.execute(f"RELEASE SAVEPOINT {save}")
            conn.commit()
            results[name] = _annual_summary(name, got)
            return got
        except Exception as e:      # noqa: BLE001 - an annual step never fails the write
            try:
                cur.execute(f"ROLLBACK TO SAVEPOINT {save}")
                cur.execute(f"RELEASE SAVEPOINT {save}")
            except Exception:       # noqa: BLE001
                pass
            log.exception("annual step %s failed", name)
            results[name] = {"status": "FAILED", "error": f"{type(e).__name__}: {e}"}
            return None

    from engines import compensatory_picks_run, report_card_run, staff_contracts_run
    optional("compensatory_picks", lambda: compensatory_picks_run.award_and_persist(cur, season, season + 1))
    if first_wave:
        optional("staff_contracts", lambda: staff_contracts_run.annual(cur, season))
        optional("report_cards", lambda: report_card_run.annual(cur, season, user_team_ids=_user_team_ids(cur)))
    dsn = _conninfo(cur)

    def comp_article():
        from newsroom import compensatory_picks_article
        # force: the article re-runs on every free-agency wave, so wave 2 and 3 must replace wave 1's row rather
        # than answering SKIPPED_EXISTING.
        return compensatory_picks_article.run(season + 1, season=season, publish=True, conn_info=dsn, force=True)

    def card_article():
        from newsroom import report_card_article
        return report_card_article.run(season, publish=True, conn_info=dsn)

    optional("compensatory_picks_article", comp_article)
    if first_wave:
        optional("report_card_article", card_article)
    out(json.dumps({"annual_steps": results}, indent=1, default=str))
    return results


def run(cur, snapshot, save_path, stage="auto", dry_run=False, confirm_franchise_closed=False, seed=None,
        deps=None, wave=None, out=print):
    """Plans and writes one stage; returns the league_office_runs id. See the module docstring for the rules and
    the receipt protocol. Without deps, the personality switchboard picks them (default_deps); the frozen mode
    snapshot goes into the operation record so --recover reuses it."""
    deps = deps or default_deps(cur)
    conn = cur.connection
    if stage in (None, "auto"):
        stage, detected_wave = stage_and_wave(snapshot)
        wave = wave if wave is not None else detected_wave
    seed = seed or default_seed(snapshot, stage, wave)
    save_name = os.path.basename(save_path)
    meta = {"season": league_season(snapshot, stage), "week": league_week(snapshot, stage), "stage": stage}
    confirmed = franchise_closed_confirmed(confirm_franchise_closed)
    if not dry_run and not confirmed and deps.madden_running():
        msg = ("Madden27.exe is running and the franchise may be loaded: save and quit to the main menu, then pass "
               f"--confirm-franchise-closed (or {FRANCHISE_CLOSED_ENV}=1)")
        _insert_run(cur, meta, save_name, "FAILED", error=msg)
        conn.commit()
        raise FranchiseOpenError(msg)
    input_sha = file_sha256(save_path)
    try:
        state = deps.league_state(save_path)
    except Exception as e:      # noqa: BLE001 - planned without it, with a warning
        log.warning("league state unavailable: %s", e)
        state = None
    run_id = None
    if not dry_run:
        run_id = _insert_run(cur, meta, save_name, "PLANNED")
        conn.commit()
    bind = getattr(deps, "bind_run", None)
    if bind is not None:
        bind(run_id)
    gm_stages = plan_gm_offseason_stage(cur, stage, dry_run)   # a dry run plans too; its rows roll back below
    retrying_offseason_start = _offseason_start_needs_retry(cur, meta["season"], stage)
    try:
        plan = plan_stage(cur, snapshot, stage, seed, deps=deps, wave=wave, state=state, source_fingerprint=input_sha,
                          dry_run=dry_run)
    except Exception as e:
        conn.rollback()                          # nothing prepared survives
        if run_id is not None:
            fail_summary = {"retried_offseason_start": True} if retrying_offseason_start else None
            _finish_run(cur, run_id, "FAILED", summary=fail_summary,
                        error=f"planning failed: {type(e).__name__}: {e}")
            conn.commit()
        raise
    report = {"stage": plan["stage"], "wave": plan["wave"], "season": plan["season"], "week": plan["week"],
              "summary": report_summary(plan["summary"]), "deferred": plan["deferred"], "warnings": plan["warnings"],
              "errors": plan["errors"], "input_sha256": input_sha, "combined_hash": plan["edits_hash"],
              "progression_edits_hash": (plan["prepared"] or {}).get("edits_hash")}
    if gm_stages:
        plan["summary"]["gm_stages"] = [n for n, _ in gm_stages]
    if dry_run:
        proposals = None
        if plan["prepared"] is not None:
            try:
                proposals = deps.progression_explain(cur, plan["prepared"])
            except Exception as e:      # noqa: BLE001 - reports are a log, not the plan
                plan["warnings"].append(f"proposal reports unavailable: {e}")
        conn.rollback()                      # prepared events, offers, claims: all rolled back; nothing acknowledged
        run_id = _insert_run(cur, meta, save_name, "DRY_RUN", plan["edits"], plan["summary"], plan["drift"],
                             "; ".join(plan["errors"]) or None)
        conn.commit()
        out(json.dumps(dict(report, run_id=run_id, edits=plan["edits"], progression_proposals=proposals),
                       indent=1, default=str))
        return run_id
    if plan["errors"]:
        conn.rollback()
        _finish_run(cur, run_id, "FAILED", plan["edits"], plan["summary"], plan["drift"],
                    "planning errors, nothing written: " + "; ".join(plan["errors"]))
        conn.commit()
        out(json.dumps(dict(report, run_id=run_id, status="FAILED"), indent=1, default=str))
        return run_id
    # step 2: PREPARED operation (events + unchanged envelope + combined document) committed before any write
    op = new_operation(plan, run_id, save_path, input_sha)
    op["personality_modes"] = getattr(deps, "modes_snapshot", None)
    _store_operation(cur, run_id, op, plan["summary"], plan["edits"])
    conn.commit()

    def fail(error):
        conn.rollback()
        op["phase"] = "FAILED"
        _store_operation(cur, run_id, op, plan["summary"])
        _finish_run(cur, run_id, "FAILED", error=error)
        conn.commit()
        out(json.dumps(dict(report, run_id=run_id, status="FAILED", error=error), indent=1, default=str))
        return run_id

    if not plan["edits"]:
        if plan["prepared"] is not None and plan["prepared"]["event_ids"]:
            return fail("progression events prepared but the document is empty: nothing can be verified")
        record_written(cur, plan, run_id, deps)
        op["phase"] = "ACKNOWLEDGED"
        _store_operation(cur, run_id, op, plan["summary"])
        _finish_run(cur, run_id, "WRITTEN")
        conn.commit()
        notify_staff_written(plan)
        if getattr(deps, "annual_steps", False):
            report["annual_steps"] = annual_offseason_steps(cur, plan["stage"], plan["season"], plan["wave"], out)
        out(json.dumps(dict(report, run_id=run_id, status="WRITTEN", replaced=False), indent=1, default=str))
        return run_id
    with tempfile.TemporaryDirectory(prefix="mu-league-office-") as tmp:
        edits_path = os.path.join(tmp, "edits.json")
        copy_path = os.path.join(tmp, save_name)
        with open(edits_path, "w") as fh:
            json.dump(plan["edits"], fh)
        # step 3: candidate copy, whole-document writer read-back, then our own read-back
        ok, text = deps.write_save(save_path, edits_path, copy_path)
        if not ok:
            return fail(f"save_writer refused or read-back failed: {text[-2000:]}")
        # The writer's staff report carries the new Coach.PresentationIds; the operation record (and so --recover)
        # keeps them, and record_written stores them on coach_madden_profiles.
        staff_report = writer_staff_report(text)
        if staff_report is not None:
            plan["db"].setdefault("staff", {})["written"] = staff_report
        try:
            bad = verify_read_back(plan["edits"], deps.read_snapshot(copy_path))
        except Exception as e:      # noqa: BLE001
            bad = [f"reading the written copy failed: {e}"]
        if bad:
            return fail("read-back of the written copy failed: " + "; ".join(bad[:20]))
        if file_sha256(save_path) != input_sha:
            return fail("the save changed while the league office ran (input sha256 differs); not replaced")
        op.update(phase="CANDIDATE_VERIFIED", candidate_path=copy_path, edits_path=edits_path,
                  candidate_sha256=file_sha256(copy_path))
        _store_operation(cur, run_id, op, plan["summary"])
        conn.commit()
        if not confirmed and deps.madden_running():
            return fail("Madden27.exe started during the run; the save was not replaced (pass "
                        "--confirm-franchise-closed once the franchise is closed)")
        # step 4: replace, fingerprint the output, acknowledge the unchanged envelope, commit
        replace_save(copy_path, save_path)
    try:
        output_sha = file_sha256(save_path)
        if output_sha != op["candidate_sha256"]:
            raise RecoveryError(f"the replaced save's sha256 {output_sha} is not the verified candidate's")
        op.update(phase="REPLACED", output_sha256=output_sha)
        _store_operation(cur, run_id, op, plan["summary"])
        conn.commit()
        # a TUNE clone's guard follows this write (D36) — but only when the clone it started from
        # is the one the last run left (audit-10 M-2214 N1)
        record_clone_sha(save_path, report, expect_before=input_sha)
        acknowledged = _acknowledge(cur, deps, op, save_path, output_sha)
        record_written(cur, plan, run_id, deps)
        op.update(phase="ACKNOWLEDGED", acknowledged_events=acknowledged)
        _store_operation(cur, run_id, op, plan["summary"])
        _finish_run(cur, run_id, "WRITTEN")
        conn.commit()
        notify_staff_written(plan)
    except Exception as e:
        conn.rollback()
        msg = (f"the save was replaced but acknowledging / recording failed ({type(e).__name__}: {e}); run "
               f"`python3 -m pipeline.league_office --recover {run_id}`")
        log.error(msg)
        out(json.dumps(dict(report, run_id=run_id, status="NEEDS_RECOVERY", error=msg), indent=1, default=str))
        raise RecoveryError(msg) from e
    if getattr(deps, "annual_steps", False):
        report["annual_steps"] = annual_offseason_steps(cur, plan["stage"], plan["season"], plan["wave"], out)
    out(json.dumps(dict(report, run_id=run_id, status="WRITTEN", replaced=True, output_sha256=output_sha,
                        acknowledged_events=acknowledged), indent=1, default=str))
    return run_id


def _acknowledge(cur, deps, op, save_path, output_sha):
    """Reads the output save and acknowledges the ORIGINAL prepared envelope (None when no progression ran).
    Returns the number of acknowledged events."""
    prepared = op.get("prepared")
    if prepared is None:
        return 0
    if canonical_hash(prepared["document"]) != prepared["edits_hash"]:
        raise RecoveryError("the stored progression envelope no longer matches its edits_hash")
    output_snapshot = deps.read_snapshot(save_path)
    events = deps.progression_acknowledge(cur, prepared, output_snapshot, output_sha)
    return len(events or [])


def recover(cur, run_id, save_path=None, deps=None, out=print):
    """Finishes a run whose save replacement may have happened without the acknowledgement / commit (§5.3a step 5).
    Never recalculates, re-rolls or advances: only the stored operation and the save's observed sha256 are used.
    Without deps, they are rebuilt from the operation's stored personality mode snapshot, never the switchboard."""
    conn = cur.connection
    row = _load_run(cur, run_id)
    op = (row["summary"] or {}).get("operation")
    if deps is None:
        from pipeline import league_office_personality as lop
        deps = lop.deps_for(cur, (op or {}).get("personality_modes"))
        # deps_for builds a plain Deps or a PersonalityDeps and neither carries the flag the writers set, so the
        # annual producers below never ran on a real --recover (M-0148 B5).
        deps.annual_steps = True
    if row["status"] == "WRITTEN":
        out(json.dumps({"run_id": run_id, "status": "WRITTEN", "note": "already acknowledged; nothing to do"}))
        return "ALREADY_WRITTEN"
    if not op:
        raise RecoveryError(f"run {run_id} has no stored operation record ({row['status']})")
    if row["status"] != "PLANNED" or op.get("phase") not in ("PREPARED", "CANDIDATE_VERIFIED", "REPLACED"):
        raise RecoveryError(f"run {run_id} is {row['status']} (phase {op.get('phase')}): nothing to recover")
    path = save_path or op["save_path"]
    current = file_sha256(path)
    summary = {k: v for k, v in row["summary"].items() if k != "operation"}
    replaced_sha = op.get("output_sha256") or op.get("candidate_sha256")
    if replaced_sha and current == replaced_sha:
        acknowledged = _acknowledge(cur, deps, op, path, current)
        # the replacement this run finished (D36); the clone it started from is the operation's input
        record_clone_sha(path, job="league-office-recover", expect_before=op["input_sha256"])
        record_plan = plan_from_record(op["record"], row["edits"])
        record_written(cur, record_plan, run_id, deps)
        op.update(phase="ACKNOWLEDGED", output_sha256=current, acknowledged_events=acknowledged, recovered=True)
        _store_operation(cur, run_id, op, summary)
        _finish_run(cur, run_id, "WRITTEN")
        conn.commit()
        notify_staff_written(record_plan)
        # A recovered write still owes the season's annual producers (B5, chunk 9): a wave-1 run that ended
        # NEEDS_RECOVERY skipped staff contracts, report cards and both articles, and nothing retried them. Every
        # step is idempotent, so re-running them fills in what the crashed run never reached.
        if getattr(deps, "annual_steps", False):
            season = _run_season(cur, run_id)
            if season is not None:
                # The run's own free-agency wave, not a hard-coded wave 1: recovering a wave-2 run must re-run its
                # comp picks and must not repeat wave-1's once-a-season steps (M-0148 B5).
                wave = (op.get("record") or {}).get("wave") or 1
                annual_offseason_steps(cur, row["stage"], season, wave, out)
        out(json.dumps({"run_id": run_id, "status": "WRITTEN", "recovered": True, "output_sha256": current,
                        "acknowledged_events": acknowledged}))
        return "ACKNOWLEDGED"
    if current == op["input_sha256"]:
        op["phase"] = "FAILED"
        _store_operation(cur, run_id, op, summary)
        _finish_run(cur, run_id, "FAILED", error="recovery: the save was never replaced; nothing awarded")
        conn.commit()
        out(json.dumps({"run_id": run_id, "status": "FAILED", "note": "the save was never replaced"}))
        return "NOT_REPLACED"
    raise RecoveryError(f"{path} has sha256 {current}, neither the input ({op['input_sha256']}) nor the verified "
                        f"output ({replaced_sha}); refusing to acknowledge")


# ------------------------------------------------------------------ setup ----
def setup(save, out_path, cur=None, deps=None):
    """The one-time franchise setup: league_setup.mjs writes a NEW neutral save (all 32 teams real users, fill
    roster off, CoachFiring OFF, career clock off, every player ConfidenceRating 50), then progression's explicit
    neutral bootstrap on that save (bootstrap_pass, form_neutral=True) is committed. Never writes `save`;
    `out_path` must not exist and is removed again if the bootstrap fails. Returns the setup report."""
    deps = deps or Deps()
    if os.path.exists(out_path):
        raise FileExistsError(f"{out_path} exists")
    ok, stdout, stderr = deps.run_setup(save, out_path)
    if not ok:
        raise RuntimeError(stderr)
    if stderr:
        print(stderr, file=sys.stderr)
    report = json.loads(stdout) if stdout else {}
    if cur is None:
        return report
    conn = cur.connection
    try:
        snapshot = deps.read_snapshot(out_path)
        off = [p.get("pgid") for p in snapshot.get("players") or []
               if (p.get("pgid") or 0) > 0 and p.get("confidence") != 50]
        if off:
            raise RuntimeError(f"{len(off)} players are not at ConfidenceRating 50 in the new save (first: {off[:5]})")
        stage = detect_stage(snapshot)
        season = setup_application_season(stage, league_season(snapshot, stage))
        if deps.applied_form_rows(cur, season):
            raise RuntimeError(f"player_form already has rows for {season}: form isn't known-neutral; setup is for a "
                               "franchise Project Mu hasn't written yet")
        if not deps.pgid_map(cur):
            raise RuntimeError("no players with a madden_pgid: load the save (pipeline.load_save) before setup")
        sha = file_sha256(out_path)
        states = deps.progression_bootstrap(cur, snapshot, season, sha)
        conn.commit()
    except Exception:
        conn.rollback()
        try:
            os.remove(out_path)
        except OSError:
            pass
        raise
    report.update(progression_bootstrap={"application_season": season, "stage": stage, "source_sha256": sha,
                                         "players_bootstrapped": len(states or [])})
    return report


# -------------------------------------------------------------------- CLI ----
def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "setup":
        sp = argparse.ArgumentParser(prog="python3 -m pipeline.league_office setup",
                                     description="One-time franchise setup: every team a real user team, fill roster "
                                                 "off, CoachFiring OFF, career clock off, every player ConfidenceRating "
                                                 "50 (league_setup.mjs), then progression's neutral bootstrap on the "
                                                 "new save.")
        sp.add_argument("--save", required=True, help="CAREER save to read (never written)")
        sp.add_argument("--out", required=True, help="new save to write (must not exist)")
        sp.add_argument("--dsn", default=ls.DSN, help="database (default: DATABASE_URL or the local madden database)")
        a = sp.parse_args(argv[1:])
        if os.path.exists(a.out):
            print(f"SETUP FAILED: {a.out} exists", file=sys.stderr)
            return 1
        try:
            import psycopg
            with psycopg.connect(a.dsn) as conn:
                report = setup(a.save, a.out, conn.cursor())
        except (RuntimeError, FileExistsError) as e:
            print(f"SETUP FAILED: {e}", file=sys.stderr)
            return 1
        print(json.dumps(report.get("progression_bootstrap"), default=str))
        return 0
    ap = argparse.ArgumentParser(
        prog="python3 -m pipeline.league_office",
        description="League office stage loop: plans Project Mu's moves for the save's stage, composes them with the "
                    "progression engine's prepared document into one save_writer document, writes a temp copy, reads "
                    "it back, replaces the save and acknowledges the progression receipt.",
        epilog="subcommand: python3 -m pipeline.league_office setup --save <CAREER-file> --out <new-file> "
               f"(one-time franchise setup and progression bootstrap). Stages: {', '.join(STAGES)}.")
    ap.add_argument("--snapshot", help="JSON written by pipeline/save_reader/pc_save_reader.mjs (required unless "
                                       "--recover)")
    ap.add_argument("--save", help="the CAREER save the snapshot was read from (required unless --recover)")
    ap.add_argument("--stage", default="auto", help="auto (default: from the snapshot) or a stage name")
    ap.add_argument("--wave", type=int, choices=range(1, FA_WAVES + 1), help="free-agency wave (default: from the save)")
    ap.add_argument("--seed", help="default: league id, year, stage, wave and week")
    ap.add_argument("--dry-run", action="store_true",
                    help="print the plan and progression proposals; no save, nothing acknowledged, one DRY_RUN row")
    ap.add_argument("--recover", type=int, metavar="RUN_ID",
                    help="finish a run whose save was replaced but not acknowledged (never re-plans)")
    ap.add_argument("--dsn", default=ls.DSN, help="database (default: DATABASE_URL or the local madden database)")
    ap.add_argument("--confirm-franchise-closed", action="store_true",
                    help=f"Madden is running but the franchise is closed (also {FRANCHISE_CLOSED_ENV}=1)")
    a = ap.parse_args(argv)
    if a.recover is None and (not a.snapshot or not a.save):
        ap.error("--snapshot and --save are required (or --recover RUN_ID)")
    stage = a.stage.upper() if a.stage.lower() != "auto" else "auto"
    if stage != "auto" and stage not in STAGES:
        ap.error(f"--stage must be auto or one of {', '.join(STAGES)}")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    import psycopg
    if a.recover is not None:
        with psycopg.connect(a.dsn) as conn:
            try:
                recover(conn.cursor(), a.recover, a.save)
            except RecoveryError as e:
                print(f"RECOVERY REFUSED: {e}", file=sys.stderr)
                return 1
        return 0
    with open(a.snapshot) as fh:
        snapshot = json.load(fh)
    reports = []                     # the report(s) run() prints; its own status is the run's outcome

    def _report(line):
        print(line)
        try:
            rep = json.loads(line)
        except ValueError:
            return
        if isinstance(rep, dict):
            reports.append(rep)

    with psycopg.connect(a.dsn) as conn:
        cur = conn.cursor()
        try:
            run(cur, snapshot, a.save, stage, a.dry_run, a.confirm_franchise_closed, a.seed, wave=a.wave,
                out=_report)
        except (FranchiseOpenError, StageError, ls.LoadError, ProgressionIntegrationError, CompositionError,
                RecoveryError) as e:
            print(f"LEAGUE OFFICE STOPPED: {e}", file=sys.stderr)
            return 1
    # A FAILED plan or write is a failed run: run() records `status: "FAILED"` and returns normally, so the
    # exit code used to be 0 and a caller that only checked it read a failed run as a written one (audit
    # M-3253 HIGH-4). A dry run prints no status and stays 0; NEEDS_RECOVERY raises and is 1 above.
    return 1 if reports and reports[-1].get("status") == "FAILED" else 0


if __name__ == "__main__":
    sys.exit(main())
