"""Franchise API for the #franchise page (/api/franchise; docs/done/V2_CORE_BUILD_PLAN.md §2.7, §2.7a).

JR runs his team from Mu_Network: he reads the depth chart, roster, cap sheet and medical report, previews and queues
roster moves, makes free-agent offers and extension proposals, evaluates trades, and launches the next game. Nothing
here writes the save or calls save_writer: every move JR makes is queued as a `franchise_pending_moves` row (status
PENDING) that the league office (pipeline/league_office.py) writes at its next run and marks WRITTEN or REFUSED.
Offers and proposals are stored in `contract_offers` (from_user true).

Conventions. Money in whole dollars; null = not recorded (shown as "—", never $0); errors are FastAPI
`{"detail": string}` (400 bad body, 403 not one of the active franchise's user teams, 404 unknown team / player,
409 an illegal or refused action). `season` / `week` are league_state's. The league year (`league_year`, the cap
season) is season + 1 from week 24 on (the offseason, transactions_engine.target_season), else season; contracts and
cap hits are read at the league year. One rule gates every team-scoped **mutation**: `PUT /{abbr}/depth-chart`, a queued
move, a free-agent offer, an extension proposal, a game launch, `GET /offers/{id}/policy` (a team's contract-policy
receipt), and the inbox/press operations and staff offer outside this module. The rule: 403 for a team that isn't in the
active franchise's `user_teams` (db/franchises.py), and an **empty** `user_teams` refuses **every** team — it means JR
controls no team in this franchise, never that he controls all 32 (JR, 2026-11-12; the rule is
`db.franchises.user_team_refusal`, and the 403 body says so in words). The page's reads stay public on purpose:
`/{abbr}/overview`, the depth-chart GET, roster, cap, medical, free agents, expiring contracts, picks and game center
answer 200 for every team, and `overview`'s `user_controlled` is `registry_team_is_user()`, so the Command Center can
show a non-user team with its badge and warning. The four store-nothing POSTs (`/{abbr}/depth-chart/staff`,
`/{abbr}/moves/preview`, `/{abbr}/contracts/{player_id}/restructure-preview`, `/{abbr}/trades/evaluate`) are
read-shaped previews and are not gated either. No read or preview was restricted to fit the write rule.

Shared shapes:
  QueuedMove   {move_id, kind, status: PENDING|WRITTEN|REFUSED|CANCELLED, created_at: ISO, player_id: int|null}
  MoveKind     RELEASE | PS_PROMOTE | PS_DEMOTE | IR_PLACE | IR_ACTIVATE | SIGN
  Contract     {length, years_left, through, total_value, guaranteed, contract_type}
  Utility      {utility, financial, opportunity, contention, scheme, persona}   (free_agency_engine.offer_utility)

§2.7a endpoints (the exact contract of Mu_Network/src/types/franchiseRoster.ts):
  GET  /{abbr}/depth-chart  -> {team, season, week, source: MADDEN|MU_COACH|JR, pending: QueuedMove|null,
                                slots: {<35 slots>: [{player_id, name, position, overall, injured}] best first, 0-6}}
       The chart shown: JR's newest PENDING DEPTH_CHART move (source JR, pending set), else the newest stored chart of
       the season up to this week (MADDEN, then JR, then MU_COACH), else the staff's chart (MU_COACH, not stored).
  PUT  /{abbr}/depth-chart  {slots: {<slot>: [player_id, ...<=6]}} (all 35) -> QueuedMove (DEPTH_CHART). Earlier
       PENDING DEPTH_CHART moves of the team become CANCELLED. Players must be on the team.
  POST /{abbr}/depth-chart/staff {} -> the depth-chart shape, source MU_COACH (depth_chart_engine.staff_depth_chart
       over the active roster, newest player_attributes ratings, the OC/DC schemes and this week's injuries);
       nothing is stored.
  GET  /{abbr}/roster -> {team, season, week, limits: {active: 65, practice_squad: 12}, active, practice_squad,
       injured_reserve}, each [{player_id, name, position, age, overall, injury, weeks_out, contract: Contract|null
       (null on the practice squad), cap_hit, ps_eligible, ir_eligible, pending_move: MoveKind|null}].
       active = an ACTIVE contract and not on IR; practice_squad = on the team without a contract (the save's squad
       players have none); injured_reserve = injuries.is_ir in the team's newest injury report.
  GET  /{abbr}/cap?years=5 -> {team, season (the league year), years: [{season, cap, committed, dead_money,
       rookie_reserve, room = cap - committed - dead_money - rookie_reserve, estimated}]}.
       cap: team_cap_seasons (adjusted cap, else cap), else projected with contracts_engine.next_cap (estimated);
       committed: the cap hits of the ACTIVE contracts in that year; dead_money: team_cap_seasons.cap_penalty where a
       row exists, else 0; rookie_reserve: 0 for the season in progress, next_rookie_reserve for next season, else
       the league-average slotted class (contracts_engine.rookie_contract, picks 1-224 / 32; estimated).
  POST /{abbr}/moves/preview {kind: MoveKind, payload: {player_id, post_june1?}} -> {kind, player_id, name, cap_hit,
       cap_savings (cap_hit - dead_money, may be negative), dead_money, dead_money_next_year (post-June 1 split,
       contracts_engine._dead_split), cap_room_before, cap_room_after, active_count_after,
       practice_squad_count_after, legal, reasons: [str]}.
       RELEASE: dead money by the contract's proration (pre- or post-June 1); illegal when it would leave the team
       over the cap and costs room. PS_DEMOTE: releases the contract (same dead money), needs a squad slot (12), PS
       eligibility (<= 2 accrued seasons, else one of 4 veteran slots) and a healthy player. PS_PROMOTE: a 1-year
       league-minimum deal for his accrued seasons (cap_savings = -that salary), needs an active spot (65) and the cap
       room. IR_PLACE: an injured active player out >= IR_MIN_WEEKS weeks; no cap change. IR_ACTIVATE: an IR player
       who is healthy and an active spot. A player with a move already PENDING is illegal.
  POST /{abbr}/moves  same body -> QueuedMove; 409 {detail: the reasons} when illegal. The payload stored is
       {player_id, post_june1, preview} (+ contract for PS_PROMOTE).
  GET  /{abbr}/medical -> {team, season, week, players: [{player_id, name, position, overall, injury, weeks_out
       (injuries.mu_weeks_out, else weeks_remaining, 0 when healthy), status: OUT|DOUBTFUL|QUESTIONABLE|HEALTHY,
       on_ir, ir_eligible, pending_move}]}. status: OUT on IR or 2+ weeks, DOUBTFUL 1 week, QUESTIONABLE injured with
       0 weeks, else HEALTHY. Injured players first (most weeks out first), then by overall.

Other endpoints (U15's Free Agency / Contract Room / Trade Machine shapes and U17's overview, game center
and launch; these are the contract):
  GET  /{abbr}/overview -> {team: {id, abbr, name}, season, week, league_year, user_controlled: bool (true only
       when the team is a user team; false for all 32 when the registry lists none),
       record: {wins, losses, ties}, cap: {cap, committed, dead_money, rookie_reserve, room, estimated} (league year),
       roster_counts: {active, practice_squad, injured_reserve, limits: {active, practice_squad}},
       next_game: NextGame|null, pending_moves: [QueuedMove + {payload}]}
       NextGame = {game_id, season, week, game_time, game_type, home: bool, opponent: {id, abbr, name}}
  GET  /free-agents?position&min_ovr&max_age&team&limit=100 -> {season, week, in_season: bool (week < 24),
       players: [{player_id, name, position, age|null, overall|null, dev_trait|null, scheme_fit: 0..1|null (against
       ?team's OC/DC schemes: 1.0 when his archetype suits the side's scheme, 0.5 otherwise; null without team),
       market_worth|null (per year: trade_value.worth W(ovr, group); null without a group or market fit),
       asking: {years, total_value, guaranteed}|null (transactions_engine.asking_price per year x
       free_agency_engine.ideal_years, guaranteed at the engine's target share: 35%, veterans 60%)}]}, best first.
  NegotiationResponse (offers and proposals) = {offer_id, status: ACCEPT|REJECT|COUNTER, utility, bar: float|null
       (free_agency_engine.accept_bar), parts: {financial, opportunity, contention, scheme, persona} (offer_utility's
       raw 0..1 scores; persona = the signed personality adjustment, 0 unless the contract policy is active),
       counter: {years, total_value, bonus, guaranteed}|null, note: str|null, policy_explanation?: PolicyExplanation
       (only while the contract policy is shadow or active for the franchise's universe)}.
       PolicyExplanation = {mode: shadow|active, applied: bool, base_utility, adjusted_utility, delta (signed, capped),
       raw_delta, cap_applied, terms: {ambition, attachment, home, grudge (<= 0)}, reasons: [str], policy_version,
       fingerprint}.
  Contract policy (docs/done/PERSONALITY_CONTRACT_POLICY_PLAN.md §2.5, U4). The server owns it: the mode and
       config come from engines/personality_contract_store.read_contract_activation for the universe registered to
       league_state.madden_league_id (persona_lifecycle_universes); no universe, or mode off (the default while the
       activation switchboard doesn't exist), is the original path with no extra reads or writes. Otherwise both
       submit routes load the player's view and context once (personality_contract_context.load_contract_context:
       the save-pgid alias, accrued-season career, career-earnings security through league year - 1; relationships
       stay unknown until that owner's intake is live), score through the shared engine, and in the same transaction
       as the contract_offers row record an immutable receipt (decision_id "offer:<offer_id>") and the factual
       CONTRACT_OFFER_SUBMITTED / CONTRACT_RESPONSE_RECORDED events. A body's optional expected_fingerprint that no
       longer matches the server's recomputation answers 409 {detail, result: the refreshed NegotiationResponse}
       and stores nothing. Client fields never set the policy. An accepted offer is not an executed contract.
  GET  /offers/{offer_id}/policy -> the immutable receipt {offer_id, decision_id, mode, policy_version, input_hash,
       persona_id, revision, snapshot, result}; 403 for an offer of a team that isn't one of the user teams, 404 when
       the offer or its receipt doesn't exist.
  POST /{abbr}/offers {player_id, years (1-5), total_value, bonus=0, guaranteed=0} -> NegotiationResponse. Scored
       with offer_utility (projected role from the roster, team record and direction; S_scheme stays the engine's
       neutral 0.5 because neither engine builder passes `scheme_fit`, and the team dict carries the report card's
       `facility_grades` without the `facility_score` composite, matching transactions_engine.plan_offers and the
       FA wave / street / UDFA paths, T-40 option A) and acceptance; stored in contract_offers (kind FREE_AGENT, from_user true, status ACCEPTED|REJECTED|COUNTERED,
       counter JSON). Not a signing: no move is queued. 409 when he isn't a free agent, the first-year cap hit doesn't
       fit the cap room, or the active roster is full.
  GET  /{abbr}/contracts/expiring -> {team, season, week, players: [{player_id, name, position, overall|null,
       age|null, contract: Contract|null, cap_hit|null, eligible, eligible_reason (contracts_engine.extension_eligible),
       options: {tag_value?, transition_tag_value? (contracts_engine.tag_value FRANCHISE_NONEXCL / TRANSITION, for a
       deal that expires at the league year), fifth_year_option?: {tier: 1..4, salary} (a 1st-round ROOKIE deal in
       contract year 3 or 4)}}]}: every active contract that expires at the league year or may be extended; expiring
       first, then by overall.
  POST /{abbr}/contracts/{player_id}/propose {years, total_value, bonus=0, guaranteed=0} -> NegotiationResponse.
       Scored with offer_utility/acceptance carrying team_context's facility_score and facility_grades, matching
       personality_contract_context.evaluate_voluntary_contract (T-40); S_scheme is the engine's neutral 0.5.
       409 when not extension-eligible. Stored in contract_offers (RESIGN for an expiring deal, else EXTENSION,
       from_user true); no move is queued.
  POST /{abbr}/contracts/{player_id}/restructure-preview {amount} -> {player_id, amount, max_amount (90% of this
       league year's base), cap_hit_before, cap_hit_after, cap_savings_now, added_dead_money_future (bonus proration
       moved into later seasons: dead money a later release would carry), by_year: [{season, cap_hit_before,
       cap_hit_after}] (league year to the end of the deal), legal, reasons: [str]} (contracts_engine.restructure;
       legal false with its refusal as the reason). Nothing stored.
  GET  /{abbr}/picks?seasons=3 -> {team, picks: [{season, round, original_team (abbr), overall_pick: int|null}]}: the
       unused draft_picks the team owns in the next N drafts (1-5).
  POST /{abbr}/trades/evaluate {other_team: abbr, send: {players: [id], picks: [{season, round, original_team}]},
       receive: {same}} -> {surplus_us, surplus_them (dollars, gm_negotiation surpluses), verdict:
       ACCEPT|REJECT|COUNTER (gm_negotiation.respond as a fresh negotiation, no hidden reserve; WALK_AWAY is sent as
       REJECT; ACCEPT turns REJECT when a side fails the cap check), counter: {send, receive}|null (from {abbr}'s
       side), cap_legal_us, cap_legal_them, cap_room_after_us|null, cap_room_after_them|null (contracts_engine: cap
       hits at the league year in and out, the sender's remaining bonus proration as dead money; legal when the room
       stays >= 0 or doesn't shrink), reasons: [str] (failed engine checks and cap), dialogue: str|null (the GM's
       template line)}. Nothing stored (trades are made on the Front Office Negotiate card).
  GET  /trade-talks?season&week -> {talks: PublishedTalk[]}: the published CPU trade-talk transcripts
       (gm_trade_negotiations with kind CPU and published_at set), newest first; season defaults to league_state's,
       week keeps the talks live in that league week. Open to every team (league news, not a user-team action).
  GET  /trade-talks/{id} -> PublishedTalk, 404 unless the talk is a published CPU transcript.
       PublishedTalk = {id, kind, season, weeks, status, proposal_id, teams: [{abbr, gm, role?}],
       turns: [{turn_no, week, team, action, posture, assets: [{from, to, label}], message}], final: {assets}}
       (gm_talks.talk_json(..., public=True)): never su, sg, options, choice_source or legality.
  GET  /{abbr}/game-center -> {team, season, week, record, next_game: NextGame|null, opponent: {id, abbr, name,
       record, ratings}|null, ratings: {team_ovr, off_ovr, def_ovr, pass_off_rank, rush_off_rank, pass_rush_rank,
       coverage_rank} (team_seasons)|null, ranks: {team: Ranks|null, opponent: Ranks|null}, matchups: [{unit, team_stat,
       team_value, team_rank, opponent_stat, opponent_value, opponent_rank, edge: team|opponent|even}]}.
       Ranks = {games, <stat>: {value (per game), rank (1 = best of the teams with games)}} for points_for,
       points_against, yards_for, yards_against, pass_yards_for, pass_yards_against, rush_yards_for,
       rush_yards_against, turnovers, takeaways (team_stats over the season's completed regular-season games).
       Matchups: pass offense v pass defense, rush offense v rush defense, scoring offense v scoring defense, each way.
  POST /{abbr}/game/launch {dry_run=false, season?, week?} -> pipeline/game_launch.launch: {pack, command, started,
       refused: reason|null, game}. 200 with `refused` set when it refuses (pending moves, Madden running, no game).
"""
import json
import os
from typing import Dict, List, Optional

import psycopg
from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from db.franchises import user_team_abbrs, user_team_refusal

from engines import cap_history
from engines import contracts_engine as ce
from engines import depth_chart_engine as dce
from engines import free_agency_engine as fae
from engines import personality_contract_context as pcc
from engines import personality_contract_store as pcs
from engines import transactions_engine as te
from engines.gm_direction import SLOTS, TRADE_DEADLINE_WEEK, position_group

CONN_INFO = os.environ.get("DATABASE_URL", "host=localhost dbname=madden user=postgres password=postgres")
ABBR_ALIASES = {"ARI": "AZ", "CRD": "AZ", "WSH": "WAS", "WTC": "WAS"}
MOVE_KINDS = ("RELEASE", "PS_PROMOTE", "PS_DEMOTE", "IR_PLACE", "IR_ACTIVATE", "SIGN")
IR_MIN_WEEKS = 4                 # NFL injured reserve: out at least four games
MAX_OFFER_YEARS = 5
CAP_SEED = "franchise_api"       # contracts_engine.next_cap seed for projected caps
FREE_AGENT_LIMIT = 100
SITUATIONAL_WITHIN = 4           # free_agency_engine's role rule: within 4 OVR of the weakest starter
POSITION_SLOT = {"OT": "LT", "G": "LG", "OG": "LG", "DE": "LE", "EDGE": "LE", "OLB": "LOLB", "ILB": "MLB", "LB": "MLB",
                 "S": "FS", "RB": "HB"}
RANK_STATS = (("points_for", True), ("points_against", False), ("yards_for", True), ("yards_against", False),
              ("pass_yards_for", True), ("pass_yards_against", False), ("rush_yards_for", True),
              ("rush_yards_against", False), ("turnovers", False), ("takeaways", True))
MATCHUPS = (("Pass offense v pass defense", "pass_yards_for", "pass_yards_against"),
            ("Rush offense v rush defense", "rush_yards_for", "rush_yards_against"),
            ("Scoring offense v scoring defense", "points_for", "points_against"))

router = APIRouter(prefix="/api/franchise")


# ------------------------------------------------------------------ bodies ----
class DepthChartIn(BaseModel):
    slots: Dict[str, List[int]]


class MovePayload(BaseModel):
    player_id: int
    post_june1: bool = False
    list: Optional[str] = None


class MoveIn(BaseModel):
    kind: str
    payload: MovePayload


class OfferIn(BaseModel):
    player_id: int
    years: int
    total_value: int
    bonus: int = 0
    guaranteed: int = 0
    expected_fingerprint: Optional[str] = None     # the policy_explanation.fingerprint the client last saw


class ProposeIn(BaseModel):
    years: int
    total_value: int
    bonus: int = 0
    guaranteed: int = 0
    expected_fingerprint: Optional[str] = None


class RestructureIn(BaseModel):
    amount: int


class PickIn(BaseModel):
    season: int
    round: int
    original_team: str


class TradeSide(BaseModel):
    players: List[int] = []
    picks: List[PickIn] = []


class TradeIn(BaseModel):
    other_team: str
    send: TradeSide = TradeSide()
    receive: TradeSide = TradeSide()


class LaunchIn(BaseModel):
    dry_run: bool = False
    season: Optional[int] = None
    week: Optional[int] = None


# ------------------------------------------------------------- connection ----
def _connect():
    return psycopg.connect(CONN_INFO)


def user_teams() -> List[str]:
    """The active franchise's user teams (db/franchises.py); [] when none are registered — which means NOBODY is
    JR's, never all 32 (JR, 2026-11-12; the one rule is db.franchises.user_team_abbrs)."""
    return user_team_abbrs()


def require_user_team(team: dict):
    """403 unless `team` is one of the active franchise's user teams. An empty registry refuses every team, with the
    honest "no user team is registered for this franchise" (db.franchises.user_team_refusal)."""
    refusal = user_team_refusal(team["abbr"], user_teams())
    if refusal:
        raise HTTPException(403, refusal)


# ---------------------------------------------------------------- readers ----
def _regclass(cur, table: str) -> bool:
    cur.execute("SELECT to_regclass(%s) IS NOT NULL", (table,))
    row = cur.fetchone()
    return bool(row and row[0])


def team_row(cur, abbr: str) -> dict:
    clean = (abbr or "").upper().strip()
    cur.execute("SELECT id, abbreviation, name FROM teams WHERE abbreviation IN (%s, %s)",
                (clean, ABBR_ALIASES.get(clean, clean)))
    row = cur.fetchone()
    if not row:
        raise HTTPException(404, f"Team '{abbr}' not found")
    return {"id": row[0], "abbr": row[1], "name": row[2]}


def league_state(cur) -> tuple:
    cur.execute("SELECT current_season, current_week FROM league_state WHERE id = 1")
    row = cur.fetchone()
    if not row:
        raise HTTPException(409, "league_state has no row")
    return int(row[0]), int(row[1])


CONTRACT_KEYS = ("id", "player_id", "team_id", "season", "length", "years_remaining", "total_value", "bonus", "status",
                 "contract_type", "guaranteed", "signed_season", "signed_week", "last_restructure_season",
                 "drafted_round")


def contract_rows(cur, season: int, player_ids) -> dict:
    """{player_id: ACTIVE player_contracts row with years {calendar year: cap hit}} (transactions_engine's shape)."""
    ids = list(player_ids)
    if not ids:
        return {}
    cur.execute(f"""SELECT {', '.join('c.' + k for k in CONTRACT_KEYS)} FROM player_contracts c
                    WHERE c.season = %s AND c.status = 'ACTIVE' AND c.player_id = ANY(%s)""", (season, ids))
    rows = {}
    for r in cur.fetchall():
        d = dict(zip(CONTRACT_KEYS, r), years={})
        rows[d["player_id"]] = d
    by_id = {d["id"]: d for d in rows.values()}
    if by_id:
        cur.execute("SELECT contract_id, year, cap_hit FROM player_contract_years WHERE contract_id = ANY(%s)",
                    (list(by_id),))
        for cid, year, hit in cur.fetchall():
            if cid in by_id:
                by_id[cid]["years"][year] = hit
    return rows


def injury_rows(cur, team_id: int, season: int, week: int) -> dict:
    """{player_id: {injury, weeks_out, on_ir}} from the team's newest injury report of the season up to `week`."""
    cur.execute("""SELECT player_id, injury_type, weeks_remaining, mu_weeks_out, is_ir FROM injuries
                   WHERE team_id = %s AND season = %s AND player_id IS NOT NULL
                     AND week = (SELECT max(week) FROM injuries WHERE team_id = %s AND season = %s AND week <= %s)""",
                (team_id, season, team_id, season, week))
    out = {}
    for pid, kind, remaining, mu_weeks, is_ir in cur.fetchall():
        weeks = mu_weeks if mu_weeks is not None else (remaining or 0)
        out[pid] = {"injury": kind, "weeks_out": int(weeks or 0), "on_ir": bool(is_ir)}
    return out


def roster_players(cur, team_id: int, season: int, week: int) -> list:
    """Every player on the team this season (not released): {player_id, name, position, age, overall, yoe,
    archetype, dev_trait, contract_row (ACTIVE contract or None), injury: {injury, weeks_out, on_ir} | None}."""
    cur.execute("""SELECT ps.player_id, COALESCE(p.full_name, p.player_name), ps.position, ps.age, ps.overall_rating,
                          ps.years_of_experience, ps.archetype, ps.dev_trait
                   FROM player_seasons ps JOIN players p ON p.id = ps.player_id
                   WHERE ps.season = %s AND ps.team_id = %s AND ps.released_week IS NULL
                     AND COALESCE(ps.position, '') <> 'DEF'""", (season, team_id))
    keys = ("player_id", "name", "position", "age", "overall", "yoe", "archetype", "dev_trait")
    players = [dict(zip(keys, r)) for r in cur.fetchall()]
    contracts = contract_rows(cur, season, [p["player_id"] for p in players])
    injuries = injury_rows(cur, team_id, season, week)
    for p in players:
        p["contract_row"] = contracts.get(p["player_id"])
        p["injury"] = injuries.get(p["player_id"])
    return players


MOVE_COLS = "id, kind, status, created_at, payload"


def pending_moves(cur, team_id: int) -> list:
    """The team's PENDING franchise_pending_moves rows: {move_id, kind, status, created_at, payload}."""
    cur.execute(f"SELECT {MOVE_COLS} FROM franchise_pending_moves WHERE team_id = %s AND status = 'PENDING' "
                "ORDER BY id", (team_id,))
    return [_move_row(r) for r in cur.fetchall()]


def _move_row(r) -> dict:
    payload = r[4]
    if isinstance(payload, str):
        payload = json.loads(payload)
    return {"move_id": r[0], "kind": r[1], "status": r[2], "created_at": r[3], "payload": payload or {}}


def insert_move(cur, team_id: int, kind: str, payload: dict) -> dict:
    """Queues one move (status PENDING); the league office writes it. Returns the QueuedMove."""
    cur.execute(f"""INSERT INTO franchise_pending_moves (team_id, kind, payload, status)
                    VALUES (%s, %s, %s::jsonb, 'PENDING') RETURNING {MOVE_COLS}""",
                (team_id, kind, json.dumps(payload)))
    return queued_move(_move_row(cur.fetchone()))


def cancel_pending(cur, team_id: int, kind: str):
    cur.execute("""UPDATE franchise_pending_moves SET status = 'CANCELLED', reason = 'replaced by a newer move'
                   WHERE team_id = %s AND kind = %s AND status = 'PENDING'""", (team_id, kind))


def cap_rows(cur, team_id: int, seasons) -> dict:
    """{season: {cap, cap_penalty, next_rookie_reserve}} from team_cap_seasons."""
    if not _regclass(cur, "team_cap_seasons"):
        return {}
    cur.execute("""SELECT season, COALESCE(adjusted_cap, cap), cap_penalty, next_rookie_reserve FROM team_cap_seasons
                   WHERE team_id = %s AND season = ANY(%s)""", (team_id, list(seasons)))
    return {r[0]: {"cap": r[1], "cap_penalty": r[2], "next_rookie_reserve": r[3]} for r in cur.fetchall()}


def stored_depth_chart(cur, team_id: int, season: int, week: int) -> tuple:
    """(source, {slot: [player_id]}) for the newest stored chart of the season up to `week` (MADDEN, then JR, then
    MU_COACH at that week), or (None, {})."""
    cur.execute("""SELECT week, source FROM depth_charts WHERE team_id = %s AND season = %s AND week <= %s
                   GROUP BY week, source""", (team_id, season, week))
    rows = cur.fetchall()
    if not rows:
        return None, {}
    order = {s: i for i, s in enumerate(("MADDEN", "JR", "MU_COACH"))}
    wk, source = sorted(rows, key=lambda r: (-r[0], order.get(r[1], 9)))[0]
    return source, dce.load(cur, team_id, season, wk, source)


def team_scheme(cur, team_id: int, season: int) -> dict:
    """{"offense": OC scheme, "defense": DC scheme} from coordinator_tenures; {} when unknown."""
    if not _regclass(cur, "coordinator_tenures"):
        return {}
    cur.execute("""SELECT ct.role, c.scheme FROM coordinator_tenures ct JOIN coordinators c ON c.id = ct.coordinator_id
                   WHERE ct.team_id = %s AND ct.start_season <= %s AND COALESCE(ct.end_season, 9999) >= %s
                   ORDER BY ct.start_season, ct.id""", (team_id, season, season))
    out = {}
    for role, scheme in cur.fetchall():
        if scheme:
            out["offense" if role == "OC" else "defense"] = scheme
    return out


def player_ratings(cur, player_ids, season: int) -> dict:
    """{player_id: {Rating: int}} from each player's newest player_attributes row up to `season`."""
    ids = list(player_ids)
    if not ids or not _regclass(cur, "player_attributes"):
        return {}
    cur.execute("""SELECT DISTINCT ON (player_id) player_id, ratings FROM player_attributes
                   WHERE player_id = ANY(%s) AND season <= %s ORDER BY player_id, season DESC, id DESC""",
                (ids, season))
    out = {}
    for pid, ratings in cur.fetchall():
        out[pid] = json.loads(ratings) if isinstance(ratings, str) else (ratings or {})
    return out


def free_agent_rows(cur, season: int, position=None, min_ovr=None, max_age=None, limit=FREE_AGENT_LIMIT) -> list:
    """Free agents (a player_seasons row this season with no team, or released): best overall first."""
    cur.execute("""SELECT ps.player_id, COALESCE(p.full_name, p.player_name), ps.position, ps.age, ps.overall_rating,
                          ps.years_of_experience, ps.archetype, ps.dev_trait
                   FROM player_seasons ps JOIN players p ON p.id = ps.player_id
                   WHERE ps.season = %s AND (ps.team_id IS NULL OR ps.released_week IS NOT NULL)
                     AND COALESCE(ps.position, '') <> 'DEF'
                     AND (%s::text IS NULL OR ps.position = %s)
                     AND (%s::int IS NULL OR ps.overall_rating >= %s)
                     AND (%s::int IS NULL OR ps.age <= %s)
                   ORDER BY ps.overall_rating DESC NULLS LAST, ps.player_id LIMIT %s""",
                (season, position, position, min_ovr, min_ovr, max_age, max_age, limit))
    keys = ("player_id", "name", "position", "age", "overall", "yoe", "archetype", "dev_trait")
    return [dict(zip(keys, r)) for r in cur.fetchall()]


def market_fit(cur, season: int):
    """trade_value's market fit (W(ovr, group)), or None when it can't be fitted."""
    try:
        from engines import trade_value as tv
        return tv.fits_from_db(cur, season)["market"]
    except Exception:
        return None


def team_context(cur, team_id: int, season: int) -> dict:
    """{wins, losses, popularity_index, direction, facility_score, facility_grades} for offer_utility's
    contention and facility terms."""
    cur.execute("SELECT wins, losses, popularity_index FROM team_seasons WHERE team_id = %s AND season = %s",
                (team_id, season))
    r = cur.fetchone()
    out = {"wins": (r[0] if r else 0) or 0, "losses": (r[1] if r else 0) or 0,
           "popularity_index": r[2] if r else None, "direction": None,
           # the NFLPA facility modifier (§2.2): read from the latest report card, None without one.
           # overall_score is the 0-1 composite (`report_card_engine.facility_score`), read as it stands:
           # dividing by 100 here read every card as an F- (audit M-1262 F1)
           "facility_score": None, "facility_grades": None}
    if _regclass(cur, "team_report_cards"):
        cols = ", ".join(te.CARD_GRADE_COLS)
        cur.execute(f"""SELECT overall_score, {cols} FROM team_report_cards
                        WHERE team_id = %s AND season <= %s ORDER BY season DESC LIMIT 1""",
                    (team_id, season))
        f = cur.fetchone()
        if f:
            out["facility_score"] = float(f[0]) if f[0] is not None else None
            out["facility_grades"] = dict(zip(te.CARD_GRADE_COLS, f[1:]))
    if _regclass(cur, "gm_team_seasons"):
        cur.execute("SELECT direction FROM gm_team_seasons WHERE team_id = %s AND season = %s", (team_id, season))
        d = cur.fetchone()
        out["direction"] = d[0] if d else None
    return out


def free_agent(cur, season: int, player_id: int) -> Optional[dict]:
    cur.execute("""SELECT ps.player_id, COALESCE(p.full_name, p.player_name), ps.position, ps.age, ps.overall_rating,
                          ps.years_of_experience, ps.archetype, ps.dev_trait,
                          (ps.team_id IS NULL OR ps.released_week IS NOT NULL), ps.released_week
                   FROM player_seasons ps JOIN players p ON p.id = ps.player_id
                   WHERE ps.season = %s AND ps.player_id = %s""", (season, player_id))
    r = cur.fetchone()
    if not r:
        return None
    keys = ("player_id", "name", "position", "age", "overall", "yoe", "archetype", "dev_trait",
            "is_free_agent", "released_week")
    return dict(zip(keys, r))


def _active_cycle(cur, season: int, week: int) -> tuple:
    """Return (cycle_season, cycle_stage, cycle_week, player_season) for waivers, limits, and SIGN preview.
    The league is in its offseason from week 24 on (`record_offseason_stop` pins league_state at (S, 24) on the
    first offseason save load, `engines.season_state` M-4257 F1), and a lagging league_state — week 23 with the
    Super Bowl COMPLETED, or a save set that skipped the Super Bowl load — is the offseason too. Whenever it is,
    league_office_runs holds the WRITTEN offseason runs for `season` and the latest one at or after the league's
    own week names the stage the office actually reached (LOW-F, LOW-G2, MED-1, NEW-F1a). player_season is
    season + 1 only in NEW_YEAR_STAGES (PRESEASON, CUTDOWN)."""
    stage = stage_for(week)
    if week <= te.OFFSEASON_START_WEEK and _regclass(cur, "league_office_runs"):
        cur.execute("""SELECT season, week, stage FROM league_office_runs
                       WHERE status = 'WRITTEN' ORDER BY id DESC LIMIT 1""")
        row = cur.fetchone()
        if row and row[0] == season and row[1] >= week and row[2] in te.OFFSEASON_STAGES:
            c_season, c_stage, c_week = int(row[0]), row[2], int(row[1])
            p_season = c_season + 1 if c_stage in te.NEW_YEAR_STAGES else c_season
            return c_season, c_stage, c_week, p_season
    p_season = season + 1 if stage in te.NEW_YEAR_STAGES else season
    return season, stage, week, p_season


def unwaived_pgids(cur, season: int, week: int) -> set:
    """Madden pgids currently on waivers (released since the last waiver run, scoped to this cycle)."""
    if not _regclass(cur, "league_office_runs"):
        return set()
    from pipeline import league_office as lo
    c_season, c_stage, c_week, _ = _active_cycle(cur, season, week)
    return set(lo.Deps().released_last_run(cur, season=c_season, stage=c_stage, week=c_week) or ())


def unwaived_lock_reason(p: dict, season: int, T: int, unwaived: bool = False) -> Optional[str]:
    """Return the waiver-lock message when an unwaived cut cannot be signed before waivers clear."""
    if not (unwaived or p.get("unwaived")):
        return None
    acc = accrued(p, season, T)
    rel_wk = p.get("released_week")
    if acc < te.PS_VESTED_ACCRUED or (rel_wk is not None and int(rel_wk) > TRADE_DEADLINE_WEEK):
        until = "week 1" if T != season else "waivers clear"
        return f"{p['name']} is on waivers until {until}"
    return None


def insert_offer(cur, season, stage, kind, player_id, team_id, years, total, bonus, guaranteed, utility, status,
                 counter, seed, week) -> int:
    """One offer from JR. `week` is the league week it was made in, which the REPORTER's move window reads (P5)."""
    cur.execute("""INSERT INTO contract_offers (season, stage, wave, kind, player_id, team_id, from_user, years,
                                                total_value, bonus, guaranteed, utility, status, counter, seed, week)
                   VALUES (%s, %s, NULL, %s, %s, %s, true, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s)
                   RETURNING id""",
                (season, stage, kind, player_id, team_id, years, total, bonus, guaranteed, utility, status,
                 json.dumps(counter) if counter else None, seed, week))
    return cur.fetchone()[0]


def season_games(cur, season: int) -> list:
    """[(game_id, week, home_id, away_id, home_score, away_score, status, game_time, game_type)] of the season."""
    cur.execute("""SELECT id, week, home_team_id, away_team_id, home_score, away_score, status, game_time, game_type
                   FROM games WHERE season = %s AND home_team_id IS NOT NULL AND away_team_id IS NOT NULL
                   ORDER BY week, id""", (season,))
    return cur.fetchall()


def team_names(cur) -> dict:
    cur.execute("SELECT id, abbreviation, name FROM teams")
    return {r[0]: {"id": r[0], "abbr": r[1], "name": r[2]} for r in cur.fetchall()}


def rank_rows(cur, season: int) -> list:
    """Per-team season averages over completed regular-season games with box scores:
    [(team_id, games, pts, pts_allowed, yds, yds_allowed, pass, pass_allowed, rush, rush_allowed, giveaways,
    takeaways)]."""
    cur.execute("""SELECT t.id, count(*), avg(ts.score), avg(opp.score), avg(ts.total_offense), avg(opp.total_offense),
                          avg(ts.passing_yards), avg(opp.passing_yards), avg(ts.rushing_yards), avg(opp.rushing_yards),
                          avg(ts.turnovers), avg(opp.turnovers)
                   FROM games g
                   JOIN teams t ON t.id IN (g.home_team_id, g.away_team_id)
                   JOIN teams o ON o.id = CASE WHEN t.id = g.home_team_id THEN g.away_team_id ELSE g.home_team_id END
                   JOIN team_stats ts ON ts.game_id = g.id AND ts.team_name = t.name
                   JOIN team_stats opp ON opp.game_id = g.id AND opp.team_name = o.name
                   WHERE g.season = %s AND g.status = 'COMPLETED' AND g.game_type = 'REGULAR_SEASON'
                   GROUP BY t.id""", (season,))
    return cur.fetchall()


def team_ratings(cur, team_id: int, season: int) -> Optional[dict]:
    cur.execute("""SELECT team_ovr, off_ovr, def_ovr, pass_off_rank, rush_off_rank, pass_rush_rank, coverage_rank
                   FROM team_seasons WHERE team_id = %s AND season = %s""", (team_id, season))
    r = cur.fetchone()
    keys = ("team_ovr", "off_ovr", "def_ovr", "pass_off_rank", "rush_off_rank", "pass_rush_rank", "coverage_rank")
    return dict(zip(keys, r)) if r else None


def trade_books(cur):
    """(books, valuer) from gm_negotiation (raises FrontOfficeError when the window is closed)."""
    from engines import gm_negotiation as gn
    return gn._books(cur)


def negotiate_trade(cur, b, valuer, user_id: int, other_id: int, assets: list) -> dict:
    """gm_negotiation.respond on JR's package as a fresh negotiation (no hidden reserve, the GM's full patience, no
    counters made): {engine_assets, response: {action, judge, counter?, reasons}, dialogue: the GM's template line}."""
    from engines import gm_negotiation as gn
    eng = gn._engine_assets(cur, b, user_id, other_id, assets)
    deal = {"a": user_id, "b": other_id, "assets": eng}
    gm = (b.get("gm") or {}).get(other_id) or {}
    r = gn.respond(b, valuer, deal, user_id, other_id, 0, gn.patience_for(gm.get("aggressiveness", 0.5)), 0)
    c = r.get("counter")
    try:
        dialogue = gn.template_message(b, r["action"], user_id, other_id, eng, c["assets"] if c else None,
                                       r["judge"]["mood"], r["reasons"])
    except Exception:
        dialogue = None
    return {"engine_assets": eng, "response": r, "dialogue": dialogue}


# --------------------------------------------------------------- shaping ----
def league_year(season: int, week: int) -> int:
    return te.target_season(season, week)


def stage_for(week: int) -> str:
    """The league office stage name for a league_state week (contracts_engine.OFFSEASON_STAGE_WEEKS)."""
    if week <= ce.REGULAR_SEASON_WEEKS:
        return "REGULAR_WEEK"
    if week < ce.OFFSEASON_STAGE_WEEKS["OFFSEASON_START"]:
        return "PLAYOFF_WEEK"
    past = [(w, s) for s, w in ce.OFFSEASON_STAGE_WEEKS.items() if w <= week]
    return max(past)[1]


def queued_move(m: dict) -> dict:
    created = m["created_at"]
    return {"move_id": m["move_id"], "kind": m["kind"], "status": m["status"],
            "created_at": created.isoformat() if hasattr(created, "isoformat") else created,
            "player_id": None if m["kind"] == "DEPTH_CHART" else (m.get("payload") or {}).get("player_id")}


def pending_by_player(moves: list) -> dict:
    """{player_id: MoveKind} of the PENDING roster moves (the newest wins)."""
    out = {}
    for m in moves:
        pid = (m.get("payload") or {}).get("player_id")
        if m["status"] == "PENDING" and m["kind"] in MOVE_KINDS and pid is not None:
            out[pid] = m["kind"]
    return out


def with_contract(p: dict, T: int) -> dict:
    """Adds contract (contracts_engine dict, current_year at T), start, year (index at T or None), cap_hit."""
    row = p.get("contract_row")
    if not row:
        return dict(p, contract=None, start=None, year=None, cap_hit=None)
    c, start = te.contract_from_db(row)
    y = T - start
    c = dict(c, current_year=max(0, min(y, c["length"] - 1)))
    inside = 0 <= y < c["length"]
    return dict(p, contract=c, start=start, year=y if inside else None, cap_hit=ce.cap_hit(c, y) if inside else 0)


def weeks_out(p: dict) -> int:
    return int((p.get("injury") or {}).get("weeks_out") or 0)


def is_injured(p: dict) -> bool:
    inj = p.get("injury")
    return bool(inj and (inj.get("injury") or inj.get("weeks_out") or inj.get("on_ir")))


def on_ir(p: dict) -> bool:
    return bool((p.get("injury") or {}).get("on_ir"))


def roster_status(p: dict) -> str:
    """ACTIVE | IR | PS."""
    if not p.get("contract_row"):
        return "PS"
    return "IR" if on_ir(p) else "ACTIVE"


def accrued(p: dict, season: int, T: int) -> int:
    return max(0, (p.get("yoe") or 0) + T - season)


def split_roster(players: list) -> dict:
    out = {"ACTIVE": [], "PS": [], "IR": []}
    for p in players:
        out[roster_status(p)].append(p)
    return out


def ps_veterans(ps: list, season: int, T: int) -> int:
    return sum(1 for p in ps if accrued(p, season, T) > te.PS_MAX_ACCRUED)


def ps_eligibility(p: dict, season: int, T: int, veterans: int) -> tuple:
    """(eligible, note) for a demotion to the practice squad."""
    a = accrued(p, season, T)
    if a <= te.PS_MAX_ACCRUED:
        return True, f"PS eligibility: {a} seasons accrued"
    if veterans < te.PS_VETERAN_SLOTS:
        return True, f"PS eligibility: veteran slot ({a} seasons accrued, {veterans}/{te.PS_VETERAN_SLOTS} used)"
    return False, f"PS eligibility: {a} seasons accrued and all {te.PS_VETERAN_SLOTS} veteran slots are used"


def ir_eligible(p: dict) -> bool:
    return roster_status(p) == "ACTIVE" and is_injured(p) and weeks_out(p) >= IR_MIN_WEEKS


def shape_contract(p: dict, T: int) -> Optional[dict]:
    c, row = p.get("contract"), p.get("contract_row")
    if not c:
        return None
    through = p["start"] + c["length"] - 1
    return {"length": c["length"], "years_left": max(0, through - T + 1), "through": through,
            "total_value": row.get("total_value"), "guaranteed": row.get("guaranteed"),
            "contract_type": c.get("contract_type") or "STANDARD"}


def shape_roster_player(p: dict, T: int, season: int, veterans: int, pending: dict) -> dict:
    status = roster_status(p)
    injured = is_injured(p)
    return {"player_id": p["player_id"], "name": p["name"], "position": p["position"], "age": p.get("age"),
            "overall": p.get("overall"), "injury": (p["injury"].get("injury") or "Injured") if injured else None,
            "weeks_out": weeks_out(p) if injured else None,
            "contract": None if status == "PS" else shape_contract(p, T),
            "cap_hit": None if status == "PS" else p.get("cap_hit"),
            "ps_eligible": status == "ACTIVE" and ps_eligibility(p, season, T, veterans)[0],
            "ir_eligible": ir_eligible(p), "pending_move": pending.get(p["player_id"])}


_RESERVE_CACHE = {}


def rookie_reserve_estimate(cap: int, season: int) -> int:
    """The league-average rookie class's first-year cap hits (slotted picks 1-224 / 32 teams)."""
    key = (int(cap), season)
    if key not in _RESERVE_CACHE:
        total = sum(ce.cap_hit(ce.rookie_contract(pick, season, cap), 0)
                    for pick in range(1, ce.CBA["DRAFT_PICKS"] + 1))
        _RESERVE_CACHE[key] = int(round(total / 32))
    return _RESERVE_CACHE[key]


def cap_years(players: list, caps: dict, season: int, T: int, years: int) -> list:
    """The cap sheet from the league year on (see the module docstring)."""
    out, prev = [], None
    for y in range(T, T + max(1, years)):
        row = caps.get(y) or {}
        estimated = not row.get("cap")
        if row.get("cap"):
            cap = int(row["cap"])
        else:
            base = {y - 1: prev} if prev is not None else {}
            cap = min(cap_history.cap_in(y, base), ce.CBA["MAX_SAVE_CAP"])
        committed = 0
        for p in players:
            c = p.get("contract")
            if c and p.get("start") is not None:
                committed += ce.cap_hit(c, y - p["start"])
        dead = int(row.get("cap_penalty") or 0)
        if y == season:
            reserve = 0
        elif y == season + 1 and (caps.get(season) or {}).get("next_rookie_reserve") is not None:
            reserve = int(caps[season]["next_rookie_reserve"])
        else:
            reserve = rookie_reserve_estimate(cap, y)
            estimated = True
        out.append({"season": y, "cap": cap, "committed": committed, "dead_money": dead, "rookie_reserve": reserve,
                    "room": cap - committed - dead - reserve, "estimated": estimated})
        prev = cap
    return out


def preview_move(kind: str, p: dict, roster: dict, room: Optional[int], season: int, T: int, post_june1: bool,
                 pending: dict, cap: Optional[int] = None, week: Optional[int] = None,
                 move_list: Optional[str] = None, unwaived: bool = False, stage: Optional[str] = None) -> dict:
    """The §2.7a MovePreview for one move (pure)."""
    status = roster_status(p)
    reasons, problems = [], []
    active_n, ps_n = len(roster["ACTIVE"]), len(roster["PS"])
    limit = te.roster_limit(stage)
    cap_hit = p.get("cap_hit") if status != "PS" else None
    dead = dead_next = 0
    savings = 0
    contract = None

    def bad(msg):
        problems.append(msg)
        reasons.append(msg)

    if kind not in MOVE_KINDS:
        raise HTTPException(400, f"kind must be one of {', '.join(MOVE_KINDS)}")
    if p["player_id"] in pending:
        bad(f"{pending[p['player_id']]} is already pending for him")

    if kind in ("RELEASE", "PS_DEMOTE") and p.get("contract") and p.get("year") is not None:
        dead, dead_next = ce._dead_split(p["contract"], p["year"], post_june1 and kind == "RELEASE")
        savings = (cap_hit or 0) - dead

    if kind == "RELEASE":
        if status == "ACTIVE":
            active_n -= 1
        elif status == "PS":
            ps_n -= 1
        if post_june1:
            reasons.append(f"post-June 1: ${dead_next:,} of dead money moves to {T + 1}")
    elif kind == "PS_DEMOTE":
        if status != "ACTIVE":
            bad("only an active-roster player can be moved to the practice squad")
        else:
            acc = accrued(p, season, T)
            waive = te.ps_demotion_waiver_subject(acc, T == season, week)
            active_n -= 1
            if waive:
                if acc >= te.PS_VESTED_ACCRUED:
                    reasons.append(
                        f"After trade deadline (week {TRADE_DEADLINE_WEEK}): vested veteran ({acc} seasons "
                        "accrued) goes through waivers and becomes a free agent if unclaimed"
                    )
                else:
                    ok, note = ps_eligibility(p, season, T, ps_veterans(roster["PS"], season, T))
                    if ok:
                        reasons.append(note)
                    else:
                        bad(note)
                    if T == season:
                        reasons.append("In-season demotion goes through waivers before practice squad eligibility")
                    else:
                        reasons.append("Cutdown demotion goes through waivers before practice squad eligibility")
                if is_injured(p):
                    bad("an injured player can't be moved to the practice squad")
            else:
                ps_n += 1
                ok, note = ps_eligibility(p, season, T, ps_veterans(roster["PS"], season, T))
                if ok:
                    reasons.append(note)
                else:
                    bad(note)
                if is_injured(p):
                    bad("an injured player can't be moved to the practice squad")
                if ps_n > te.PRACTICE_SQUAD_LIMIT:
                    bad(f"the practice squad is full ({te.PRACTICE_SQUAD_LIMIT})")
    elif kind == "PS_PROMOTE":
        if status != "PS":
            bad("only a practice-squad player can be promoted")
        else:
            active_n += 1
            ps_n -= 1
            salary = (te.prorated_minimum_salary(accrued(p, season, T), cap, week=week)
                      if T == season and week is not None
                      else ce.minimum_salary(accrued(p, season, T), cap))
            contract = te.make_contract(salary, 1, "MINIMUM", signed_season=T, bonus_share=0, guar_share=0)
            savings = -salary
            reasons.append(f"a 1-year minimum deal: ${salary:,}")
            if active_n > limit:
                bad(f"the active roster is full ({limit})")
    elif kind == "IR_PLACE":
        if status != "ACTIVE":
            bad("only an active-roster player can be placed on IR")
        elif not ir_eligible(p):
            bad(f"IR needs an injury that keeps him out {IR_MIN_WEEKS}+ weeks (out {weeks_out(p)})")
        else:
            active_n -= 1
    elif kind == "IR_ACTIVATE":
        if status != "IR":
            bad("he isn't on injured reserve")
        else:
            active_n += 1
            if weeks_out(p) > 0:
                bad(f"still injured: {weeks_out(p)} weeks out")
            if active_n > limit:
                bad(f"the active roster is full ({limit})")
    elif kind == "SIGN":
        lst = move_list or p.get("list") or "Roster"
        if lst != "PracticeSquad":
            bad("active-roster signings go through contract offers, not direct SIGN (use list=PracticeSquad)")
        elif p.get("is_free_agent") is False:
            bad(f"{p['name']} isn't a free agent")
        else:
            ps_n += 1
            ok, note = ps_eligibility(p, season, T, ps_veterans(roster["PS"], season, T))
            if ok:
                reasons.append(note)
            else:
                bad(note)
            if is_injured(p):
                bad("an injured player can't be moved to the practice squad")
            if ps_n > te.PRACTICE_SQUAD_LIMIT:
                bad(f"the practice squad is full ({te.PRACTICE_SQUAD_LIMIT})")
            lock_reason = unwaived_lock_reason(p, season, T, unwaived=unwaived)
            if lock_reason:
                bad(lock_reason)

    after = None if room is None else room + savings
    if after is not None and after < 0 and savings < 0:
        bad(f"would leave the team ${-after:,} over the cap")
    out = {"kind": kind, "player_id": p["player_id"], "name": p["name"], "cap_hit": cap_hit, "cap_savings": savings,
           "dead_money": dead, "dead_money_next_year": dead_next, "cap_room_before": room, "cap_room_after": after,
           "active_count_after": active_n, "practice_squad_count_after": ps_n, "legal": not problems, "reasons": reasons,
           "_problems": problems}
    if contract:
        out["_contract"] = contract
    return out


def chart_entries(chart: dict, by_id: dict) -> dict:
    """{slot: [DepthChartEntry]} for all 35 slots (unknown player ids dropped)."""
    out = {}
    for slot in dce.POSITION_SLOTS:
        entries = []
        for pid in (chart.get(slot) or [])[:dce.DEPTH]:
            p = by_id.get(pid)
            if p is None:
                continue
            entries.append({"player_id": pid, "name": p["name"], "position": p["position"],
                            "overall": p.get("overall"), "injured": is_injured(p) and (weeks_out(p) > 0 or on_ir(p))})
        out[slot] = entries
    return out


def staff_chart(players: list, scheme: dict, ratings: dict) -> dict:
    roster, injuries = [], {}
    for p in players:
        if roster_status(p) != "ACTIVE" and not on_ir(p):
            continue
        r = ratings.get(p["player_id"]) or {}
        roster.append({"player_id": p["player_id"], "position": p["position"], "archetype": p.get("archetype"),
                       "overall": p.get("overall"), "ratings": r, "age": p.get("age"), "stamina": r.get("Stamina")})
        injuries[p["player_id"]] = {"out": on_ir(p) or weeks_out(p) > 0, "weeks": weeks_out(p)}
    return dce.staff_depth_chart(roster, scheme, injuries)


def projected_depth(player: dict, teammates: list) -> int:
    """1 starter, 2 a role (within 4 OVR of the weakest starter), 3 depth (free_agency_engine's rule)."""
    group = position_group(player.get("position"))
    n = SLOTS.get(group)
    if not n:
        return 2
    ovrs = sorted(((t.get("overall") or 0) for t in teammates
                   if t["player_id"] != player["player_id"] and position_group(t.get("position")) == group),
                  reverse=True)
    if len(ovrs) < n:
        return 1
    line, ovr = ovrs[n - 1], player.get("overall") or 0
    if ovr > line:
        return 1
    return 2 if ovr >= line - SITUATIONAL_WITHIN else 3


def scheme_fit_value(player: dict, scheme: dict) -> float:
    pos = player.get("position") or ""
    slot = pos if pos in dce.POSITION_SLOTS else POSITION_SLOT.get(pos, pos)
    if slot not in dce.POSITION_SLOTS:
        return fae.NEUTRAL
    return 1.0 if dce.scheme_fit(player, slot, scheme) > 0 else fae.NEUTRAL


def fa_player(p: dict, season: int, T: int) -> dict:
    """free_agency_engine's player dict."""
    return {"id": p["player_id"], "group": position_group(p.get("position")), "ovr": p.get("overall"),
            "age": p.get("age"), "accrued_seasons": accrued(p, season, T), "dev": p.get("dev_trait")}


def offer_contract(years, total, bonus, guaranteed, ctype, signed_season) -> dict:
    """A contracts_engine dict for an offer: bonus prorated over min(years, 5), base even, guaranteed base = the
    guarantee beyond the bonus."""
    pro = ce._prorate(bonus, min(years, ce.CBA["PRORATION_MAX_YEARS"]))
    return {"length": years, "current_year": 0, "salary_by_year": ce._prorate(total - bonus, years),
            "bonus_by_year": pro + [0] * (years - len(pro)), "guaranteed": max(0, guaranteed - bonus),
            "contract_type": ctype, "signed_season": signed_season, "last_restructure_season": None,
            "drafted_round": None}


def check_terms(years, total, bonus, guaranteed):
    if not 1 <= years <= MAX_OFFER_YEARS:
        raise HTTPException(400, f"years must be 1-{MAX_OFFER_YEARS}")
    if total <= 0 or bonus < 0 or guaranteed < 0:
        raise HTTPException(400, "total_value must be positive; bonus and guaranteed can't be negative")
    if bonus > total or guaranteed > total:
        raise HTTPException(400, "bonus and guaranteed can't exceed total_value")


def win_loss(games: list, team_id: int) -> dict:
    w = l = t = 0
    for gid, wk, home, away, hs, as_, status, gtime, gtype in games:
        if status != "COMPLETED" or (gtype or "REGULAR_SEASON") != "REGULAR_SEASON" or team_id not in (home, away):
            continue
        mine, theirs = (hs, as_) if home == team_id else (as_, hs)
        mine, theirs = mine or 0, theirs or 0
        w, l, t = (w + 1, l, t) if mine > theirs else (w, l + 1, t) if mine < theirs else (w, l, t + 1)
    return {"wins": w, "losses": l, "ties": t}


def next_game(games: list, team_id: int, week: int, names: dict) -> Optional[dict]:
    for gid, wk, home, away, hs, as_, status, gtime, gtype in games:
        if wk >= week and status not in ("COMPLETED", "BYE") and team_id in (home, away):
            opp = away if home == team_id else home
            return {"game_id": gid, "season": None, "week": wk, "game_time": gtime, "game_type": gtype,
                    "home": home == team_id, "opponent": names.get(opp, {"id": opp, "abbr": None, "name": None})}
    return None


def ranks(rows: list) -> dict:
    """{team_id: Ranks} from rank_rows (rank 1 = best among teams with games)."""
    stats = {}
    for r in rows:
        tid, games = r[0], r[1]
        vals = [float(v) if v is not None else None for v in r[2:]]
        stats[tid] = {"games": int(games), "points_for": vals[0], "points_against": vals[1], "yards_for": vals[2],
                      "yards_against": vals[3], "pass_yards_for": vals[4], "pass_yards_against": vals[5],
                      "rush_yards_for": vals[6], "rush_yards_against": vals[7], "turnovers": vals[8],
                      "takeaways": vals[9]}
    out = {tid: {"games": s["games"]} for tid, s in stats.items()}
    for key, higher in RANK_STATS:
        have = [(tid, s[key]) for tid, s in stats.items() if s[key] is not None]
        have.sort(key=lambda x: -x[1] if higher else x[1])
        rank_of = {}
        for i, (tid, v) in enumerate(have):
            prev = have[i - 1] if i else None
            rank_of[tid] = rank_of[prev[0]] if prev and prev[1] == v else i + 1
        for tid, s in stats.items():
            out[tid][key] = {"value": None if s[key] is None else round(s[key], 1), "rank": rank_of.get(tid)}
    return out


def _edge(team_rank, opp_rank) -> str:
    """team | opponent | even: the better rank (1 = best) by more than 3 places wins the matchup."""
    if team_rank is None or opp_rank is None or abs(team_rank - opp_rank) <= 3:
        return "even"
    return "team" if team_rank < opp_rank else "opponent"


def matchups(mine: Optional[dict], theirs: Optional[dict]) -> list:
    """Each unit both ways: the team's offense v the opponent's defense, then the opponent's offense v the team's
    defense."""
    if not mine or not theirs:
        return []
    out = []
    for unit, off, dfn in MATCHUPS:
        for label, team_stat, opp_stat in ((unit, off, dfn), ("Opponent " + unit[0].lower() + unit[1:], dfn, off)):
            t, o = mine[team_stat], theirs[opp_stat]
            out.append({"unit": label, "team_stat": team_stat, "team_value": t["value"], "team_rank": t["rank"],
                        "opponent_stat": opp_stat, "opponent_value": o["value"], "opponent_rank": o["rank"],
                        "edge": _edge(t["rank"], o["rank"])})
    return out


# -------------------------------------------------------------- loaders ----
def _context(cur, abbr: str) -> dict:
    """Team, season, week, league year, the roster (with contracts at the league year) and pending moves."""
    team = team_row(cur, abbr)
    season, week = league_state(cur)
    T = league_year(season, week)
    players = [with_contract(p, T) for p in roster_players(cur, team["id"], season, week)]
    moves = pending_moves(cur, team["id"])
    return {"team": team, "season": season, "week": week, "T": T, "players": players,
            "roster": split_roster(players), "moves": moves, "pending": pending_by_player(moves)}


def _cap_now(cur, ctx: dict, years: int = 1) -> list:
    caps = cap_rows(cur, ctx["team"]["id"], range(ctx["season"], ctx["T"] + max(1, years)))
    return cap_years(ctx["players"], caps, ctx["season"], ctx["T"], years)


def _player(ctx: dict, player_id: int) -> dict:
    for p in ctx["players"]:
        if p["player_id"] == player_id:
            return p
    raise HTTPException(404, f"player {player_id} isn't on {ctx['team']['abbr']}'s roster")


def _depth_response(ctx: dict, source: str, chart: dict, pending=None) -> dict:
    by_id = {p["player_id"]: p for p in ctx["players"]}
    return {"team": ctx["team"]["abbr"], "season": ctx["season"], "week": ctx["week"], "source": source,
            "pending": pending, "slots": chart_entries(chart, by_id)}


def _staff(cur, ctx: dict) -> dict:
    scheme = team_scheme(cur, ctx["team"]["id"], ctx["season"])
    ratings = player_ratings(cur, [p["player_id"] for p in ctx["players"]], ctx["season"])
    return staff_chart(ctx["players"], scheme, ratings)


def _preview(cur, ctx: dict, body: MoveIn) -> dict:
    c_season, c_stage, c_week, fa_season = _active_cycle(cur, ctx["season"], ctx["week"])
    week, T = ctx["week"], ctx["T"]
    if body.kind == "SIGN":
        week = c_week
        T = te.target_season(c_season, c_week, stage=c_stage)
        p = free_agent(cur, fa_season, body.payload.player_id) or (
            free_agent(cur, ctx["season"], body.payload.player_id) if fa_season != ctx["season"] else None
        )
        if p is None:
            raise HTTPException(404, f"player {body.payload.player_id} has no season row")
        pgid = player_pgid(cur, p["player_id"])
        unwaived = bool(pgid is not None and pgid in unwaived_pgids(cur, ctx["season"], ctx["week"]))
    else:
        p = _player(ctx, body.payload.player_id)
        unwaived = False
    year0 = _cap_now(cur, ctx)[0]
    return preview_move(body.kind, p, ctx["roster"], year0["room"], ctx["season"], T, body.payload.post_june1,
                        ctx["pending"], year0["cap"], week=week, move_list=body.payload.list,
                        unwaived=unwaived, stage=c_stage)


def franchise_universe(cur) -> Optional[dict]:
    """The personality universe registered to league_state.madden_league_id, or None."""
    if not _regclass(cur, "persona_lifecycle_universes"):
        return None
    cur.execute("SELECT madden_league_id FROM league_state WHERE id = 1")
    row = cur.fetchone()
    if not row or row[0] is None:
        return None
    from personality import lifecycle_store
    return lifecycle_store.universe_for_league(cur, row[0])


def player_pgid(cur, player_id: int):
    cur.execute("SELECT madden_pgid FROM players WHERE id = %s", (player_id,))
    row = cur.fetchone()
    return None if not row else row[0]


def _security_provider(cur, through_season: int):
    def security(player_id, as_of):
        from engines import career_earnings as ear
        rows = [r for r in ear.read_contract_rows(cur, through_season) if r["player_id"] == player_id]
        ledger = ear.earned_shares(ear.deal_spans(rows), cap_history.league_caps(cur), through_season)
        return pcc.security_from_ledger(ledger.get(player_id), through_season,
                                        [f"player_contracts:<={through_season}:{player_id}"])
    return security


def policy_inputs(cur, ctx: dict, p: dict, current_team_id) -> Optional[dict]:
    """{view, context, policy, universe_id} for one negotiation, or None (no universe or mode off)."""
    universe = franchise_universe(cur)
    if universe is None:
        return None
    activation = pcs.read_contract_activation(cur, universe["universe_id"])
    cfg = activation["config"]
    if cfg["mode"] == "off":
        return None
    from personality import lifecycle as plc
    season, week, T = ctx["season"], ctx["week"], ctx["T"]
    as_of = {"season": season, "week": week, "stage": stage_for(week)}
    accrued_now = accrued(p, season, T)
    deps = {"current_team": lambda pid, a: current_team_id,
            "career": lambda pid, a: pcc.career_from_accrued(accrued_now, [f"player_seasons:{season}:{pid}"]),
            "security": _security_provider(cur, T - 1)}
    pgid = player_pgid(cur, p["player_id"])
    view, context = pcc.load_contract_context(
        cur, universe_id=universe["universe_id"], player_id=p["player_id"],
        alias_namespace=plc.pgid_namespace(universe), external_id="none" if pgid is None else pgid, as_of=as_of,
        team_ids=[ctx["team"]["id"]], batch_id=f"{_seed(ctx)}:{p['player_id']}", dependencies=deps)
    return {"view": view, "context": context, "policy": cfg, "universe_id": universe["universe_id"],
            "activation_source": activation["source"]}


def _score(cur, ctx, p, years, total, bonus, guaranteed, teammates, inputs=None, extra=None, *, kind=None):
    """(utility, decision, counter, depth, bar) for offer_utility / acceptance. inputs: policy_inputs(...) or None
    (the original path). extra, a dict, receives team, market, offer, player and the acceptance trace.

    Facility input parity (T-40, JR option A 2026-12-17): a FREE_AGENT offer matches the engine's FA wave /
    street / UDFA team dicts (`transactions_engine.plan_offers` / `market_needs`) with the eight
    `facility_grades` and NO `facility_score` composite, so base S_org stays contention-only as on the CPU path;
    a RESIGN / EXTENSION offer matches `personality_contract_context.evaluate_voluntary_contract` with both
    `facility_score` and `facility_grades`. S_scheme stays the engine's NEUTRAL (no `scheme_fit` key): neither
    engine builder supplies one (T-40 F3)."""
    T = ctx["T"]
    market = market_fit(cur, ctx["season"])
    tc = team_context(cur, ctx["team"]["id"], ctx["season"])
    player = fa_player(p, ctx["season"], T)
    depth = projected_depth(p, teammates)
    games = tc["wins"] + tc["losses"]
    team = {"team_id": ctx["team"]["id"], "win_pct": tc["wins"] / games if games else None,
            "popularity_index": tc["popularity_index"], "direction": tc["direction"],
            "facility_grades": tc.get("facility_grades"),
            "projected_depth": {p["player_id"]: depth}}
    if kind != "FREE_AGENT":
        team["facility_score"] = tc.get("facility_score")
    offer = {"team_id": ctx["team"]["id"], "player_id": p["player_id"], "years": years, "total_value": total,
             "bonus": bonus, "guaranteed": guaranteed, "projected_depth": depth}
    if market is None or not player["group"]:
        market_used = None
    else:
        market_used = market
    live = in_season(ctx["week"])
    if inputs is None:
        score = fae.offer_utility(offer, player, team, market_used)
        decision, counter = fae.acceptance({"offer": offer, "team": team, "market": market_used, "score": score},
                                           player, live)
    else:
        kw = {"contract_context": inputs["context"], "policy": inputs["policy"]}
        score = fae.offer_utility(offer, player, team, market_used, inputs["view"], **kw)
        trace = {}
        decision, counter = fae.acceptance({"offer": offer, "team": team, "market": market_used, "score": score},
                                           player, live, persona=inputs["view"], trace=trace, **kw)
        if extra is not None:
            extra.update(team=team, market=market_used, offer=offer, player=player, trace=trace)
    bar = fae.accept_bar(player, live)
    return score, decision, counter, depth, round(bar, 4)


STATUS = {"ACCEPT": "ACCEPTED", "REJECT": "REJECTED", "COUNTER": "COUNTERED"}


def in_season(week: int) -> bool:
    return week < ce.OFFSEASON_STAGE_WEEKS["OFFSEASON_START"]


def _seed(ctx: dict) -> str:
    return f"user:{ctx['team']['abbr']}:{ctx['season']}:{ctx['week']}"


# ------------------------------------------------------------- endpoints ----
@router.get("/{abbr}/overview")
def overview(abbr: str):
    with _connect() as conn, conn.cursor() as cur:
        ctx = _context(cur, abbr)
        tid = ctx["team"]["id"]
        games = season_games(cur, ctx["season"])
        names = team_names(cur)
        year0 = _cap_now(cur, ctx)[0]
        nxt = next_game(games, tid, ctx["week"], names)
        if nxt:
            nxt["season"] = ctx["season"]
        teams = user_teams()
        _, c_stage, _, _ = _active_cycle(cur, ctx["season"], ctx["week"])
        return {"team": ctx["team"], "season": ctx["season"], "week": ctx["week"], "league_year": ctx["T"],
                "user_controlled": not user_team_refusal(ctx["team"]["abbr"], teams),
                "record": win_loss(games, tid),
                "cap": {k: year0[k] for k in ("cap", "committed", "dead_money", "rookie_reserve", "room", "estimated")},
                "roster_counts": {"active": len(ctx["roster"]["ACTIVE"]), "practice_squad": len(ctx["roster"]["PS"]),
                                  "injured_reserve": len(ctx["roster"]["IR"]),
                                  "limits": {"active": te.roster_limit(c_stage),
                                             "practice_squad": te.PRACTICE_SQUAD_LIMIT}},
                "next_game": nxt,
                "pending_moves": [dict(queued_move(m), payload=m["payload"]) for m in ctx["moves"]]}


@router.get("/{abbr}/depth-chart")
def get_depth_chart(abbr: str):
    with _connect() as conn, conn.cursor() as cur:
        ctx = _context(cur, abbr)
        mine = [m for m in ctx["moves"] if m["kind"] == "DEPTH_CHART"]
        if mine:
            m = mine[-1]
            return _depth_response(ctx, "JR", (m["payload"] or {}).get("slots") or {}, queued_move(m))
        source, chart = stored_depth_chart(cur, ctx["team"]["id"], ctx["season"], ctx["week"])
        if source:
            return _depth_response(ctx, source, chart)
        return _depth_response(ctx, "MU_COACH", _staff(cur, ctx))


@router.put("/{abbr}/depth-chart")
def put_depth_chart(abbr: str, body: DepthChartIn):
    with _connect() as conn, conn.cursor() as cur:
        ctx = _context(cur, abbr)
        require_user_team(ctx["team"])
        unknown = sorted(set(body.slots) - set(dce.POSITION_SLOTS))
        if unknown:
            raise HTTPException(400, f"not depth chart slots: {', '.join(unknown)}")
        missing = [s for s in dce.POSITION_SLOTS if s not in body.slots]
        if missing:
            raise HTTPException(400, f"every slot must be sent; missing: {', '.join(missing)}")
        ids = {p["player_id"] for p in ctx["players"]}
        for slot, pids in body.slots.items():
            if len(pids) > dce.DEPTH:
                raise HTTPException(400, f"{slot}: {len(pids)} players, at most {dce.DEPTH}")
            if len(set(pids)) != len(pids):
                raise HTTPException(400, f"{slot}: a player appears twice")
            strangers = [pid for pid in pids if pid not in ids]
            if strangers:
                raise HTTPException(400, f"{slot}: not on {ctx['team']['abbr']}: {strangers}")
        cancel_pending(cur, ctx["team"]["id"], "DEPTH_CHART")
        move = insert_move(cur, ctx["team"]["id"], "DEPTH_CHART",
                           {"slots": {s: list(body.slots[s]) for s in dce.POSITION_SLOTS},
                            "season": ctx["season"], "week": ctx["week"]})
        conn.commit()
        return move


@router.post("/{abbr}/depth-chart/staff")
def staff_depth_chart(abbr: str, body: Optional[dict] = None):
    with _connect() as conn, conn.cursor() as cur:
        ctx = _context(cur, abbr)
        return _depth_response(ctx, "MU_COACH", _staff(cur, ctx))


@router.get("/{abbr}/roster")
def roster(abbr: str):
    with _connect() as conn, conn.cursor() as cur:
        ctx = _context(cur, abbr)
        s, T = ctx["season"], ctx["T"]
        vets = ps_veterans(ctx["roster"]["PS"], s, T)
        key = lambda p: (-(p.get("overall") or 0), p["name"] or "")
        shape = lambda lst: [shape_roster_player(p, T, s, vets, ctx["pending"]) for p in sorted(lst, key=key)]
        _, c_stage, _, _ = _active_cycle(cur, ctx["season"], ctx["week"])
        return {"team": ctx["team"]["abbr"], "season": s, "week": ctx["week"],
                "limits": {"active": te.roster_limit(c_stage), "practice_squad": te.PRACTICE_SQUAD_LIMIT},
                "active": shape(ctx["roster"]["ACTIVE"]), "practice_squad": shape(ctx["roster"]["PS"]),
                "injured_reserve": shape(ctx["roster"]["IR"])}


@router.get("/{abbr}/cap")
def cap(abbr: str, years: int = 5):
    if not 1 <= years <= 10:
        raise HTTPException(400, "years must be 1-10")
    with _connect() as conn, conn.cursor() as cur:
        ctx = _context(cur, abbr)
        return {"team": ctx["team"]["abbr"], "season": ctx["T"], "years": _cap_now(cur, ctx, years)}


@router.post("/{abbr}/moves/preview")
def moves_preview(abbr: str, body: MoveIn):
    with _connect() as conn, conn.cursor() as cur:
        ctx = _context(cur, abbr)
        out = _preview(cur, ctx, body)
        out.pop("_contract", None)
        out.pop("_problems", None)
        return out


@router.post("/{abbr}/moves")
def queue_move(abbr: str, body: MoveIn):
    with _connect() as conn, conn.cursor() as cur:
        ctx = _context(cur, abbr)
        require_user_team(ctx["team"])
        pv = _preview(cur, ctx, body)
        problems = pv.pop("_problems")
        if not pv["legal"]:
            raise HTTPException(409, "; ".join(problems))
        contract = pv.pop("_contract", None)
        payload = {"player_id": body.payload.player_id, "post_june1": body.payload.post_june1, "preview": pv}
        if body.payload.list:
            payload["list"] = body.payload.list
        if contract:
            payload["contract"] = contract
        move = insert_move(cur, ctx["team"]["id"], body.kind, payload)
        conn.commit()
        return move


@router.get("/{abbr}/medical")
def medical(abbr: str):
    with _connect() as conn, conn.cursor() as cur:
        ctx = _context(cur, abbr)
        players = []
        for p in ctx["players"]:
            injured, w, ir = is_injured(p), weeks_out(p), on_ir(p)
            status = ("OUT" if ir or w >= 2 else "DOUBTFUL" if w == 1 else "QUESTIONABLE") if injured else "HEALTHY"
            players.append({"player_id": p["player_id"], "name": p["name"], "position": p["position"],
                            "overall": p.get("overall"),
                            "injury": (p["injury"].get("injury") or "Injured") if injured else None,
                            "weeks_out": w if injured else 0, "status": status, "on_ir": ir,
                            "ir_eligible": ir_eligible(p), "pending_move": ctx["pending"].get(p["player_id"])})
        players.sort(key=lambda x: (x["status"] == "HEALTHY", -x["weeks_out"], -(x["overall"] or 0), x["name"] or ""))
        return {"team": ctx["team"]["abbr"], "season": ctx["season"], "week": ctx["week"], "players": players}


def _asking(p: dict, fp: dict, market) -> Optional[dict]:
    """{years, total_value, guaranteed}: his asking price (transactions_engine.asking_price) over his ideal term
    (free_agency_engine.ideal_years), guaranteed at the engine's target share (35%, veterans 60%)."""
    if p.get("age") is None and p.get("overall") is None:
        return None
    tvp = {"group": fp["group"], "ovr": fp["ovr"], "age": fp["age"], "dev": fp["dev"], "yoe": p.get("yoe")}
    per_year = te.asking_price(tvp, market, fp["accrued_seasons"]) if market is not None else \
        ce.minimum_salary(fp["accrued_seasons"])
    years = te.offer_years(p.get("age"), fp["group"])
    share = fae.GUAR_TARGET_VET if (p.get("age") or 27) >= fae.VET_AGE else fae.GUAR_TARGET
    total = int(per_year) * years
    return {"years": years, "total_value": total, "guaranteed": int(round(total * share))}


@router.get("/free-agents")
def free_agents(position: Optional[str] = None, min_ovr: Optional[int] = None, max_age: Optional[int] = None,
                team: Optional[str] = None, limit: int = FREE_AGENT_LIMIT):
    limit = max(1, min(int(limit), 500))
    with _connect() as conn, conn.cursor() as cur:
        season, week = league_state(cur)
        T = league_year(season, week)
        scheme = None
        if team:
            scheme = team_scheme(cur, team_row(cur, team)["id"], season)
        market = market_fit(cur, season)
        out = []
        for p in free_agent_rows(cur, season, position.upper() if position else None, min_ovr, max_age, limit):
            fp = fa_player(p, season, T)
            worth = None
            if market is not None and fp["group"]:
                from engines import trade_value as tv
                worth = int(round(tv.worth(fp["ovr"], fp["group"], market, accrued=fp["accrued_seasons"])))
            out.append({"player_id": p["player_id"], "name": p["name"], "position": p["position"],
                        "age": p.get("age"), "overall": p.get("overall"), "dev_trait": p.get("dev_trait"),
                        "scheme_fit": None if scheme is None else scheme_fit_value(p, scheme),
                        "market_worth": worth, "asking": _asking(p, fp, market)})
        return {"season": season, "week": week, "in_season": in_season(week), "players": out}


def explanation(score: dict) -> Optional[dict]:
    """The signed PolicyExplanation for the UI, or None on the original path."""
    pe = score.get("policy_explanation")
    if not pe:
        return None
    return {"mode": pe["mode"], "applied": pe["applied"], "base_utility": pe["base_utility"],
            "adjusted_utility": pe["adjusted_utility"], "delta": round(pe["capped_delta"], 4),
            "raw_delta": round(pe["raw_delta"], 4), "cap_applied": pe["cap_applied"],
            "terms": {k: round(v, 4) for k, v in pe["terms"].items()}, "reasons": list(pe["reasons"]),
            "policy_version": pe["policy_version"], "fingerprint": pe["fingerprint"]}


def negotiation(oid, decision: str, score: dict, bar, counter, note=None) -> dict:
    """The NegotiationResponse shape shared by offers and proposals (policy_explanation only when present)."""
    out = {"offer_id": oid, "status": decision, "utility": score["utility"], "bar": bar,
           "parts": {k: score[k] for k in ("financial", "opportunity", "contention", "scheme", "persona")},
           "counter": counter, "note": note}
    pe = explanation(score)
    if pe is not None:
        out["policy_explanation"] = pe
    return out


def stale_preview(expected: Optional[str], score: dict, decision, bar, counter):
    """409 with the refreshed result when the client's fingerprint no longer matches, else None."""
    pe = score.get("policy_explanation")
    if expected is None or pe is None or expected == pe["fingerprint"]:
        return None
    return JSONResponse(status_code=409, content={
        "detail": "the contract context changed since you saw this result: review the refreshed answer",
        "result": negotiation(None, decision, score, bar, counter, "Refreshed: nothing was stored.")})


def record_policy(cur, ctx, inputs, extra, oid, kind, terms, score, decision, counter, bar):
    """The immutable receipt and the factual events, in the offer's transaction."""
    pe = score["policy_explanation"]
    context = inputs["context"]
    snapshot = {"as_of": context["as_of"], "route": kind, "view": inputs["view"], "context": context,
                "policy": inputs["policy"], "activation_source": inputs["activation_source"],
                "offer": extra["offer"], "team": extra["team"], "player": extra["player"],
                "market_basis": None if extra["market"] is None else {k: extra["market"].get(k) for k in ("a_league", "b")},
                "components": {k: score[k] for k in ("financial", "opportunity", "contention", "scheme")},
                "policy_explanation": pe, "trace": extra["trace"], "bar": bar,
                "baseline": {"utility": score.get("base_utility"), "shadow": extra["trace"].get("shadow")},
                "adjusted": {"utility": pe["adjusted_utility"]}, "outcome": {"status": decision, "counter": counter}}
    receipt = {"universe_id": inputs["universe_id"], "decision_id": f"offer:{oid}", "season": ctx["season"],
               "week": ctx["week"], "stage": stage_for(ctx["week"]), "player_id": int(extra["player"]["id"]),
               "persona_id": inputs["view"].get("persona_id"), "revision": inputs["view"].get("revision"),
               "mode": inputs["policy"]["mode"], "policy_version": inputs["policy"]["version"], "snapshot": snapshot,
               "result": {"offer_id": oid, "kind": kind, "status": decision, "counter": counter,
                          "utility": score["utility"], "execution_id": None}}
    stored = pcs.record_contract_decision(cur, receipt)
    fact = {"team_id": ctx["team"]["id"], "gm_persona_id": None, "offer_id": oid, "terms": terms,
            "market_reference": snapshot["market_basis"], "execution_id": None}
    pcs.enqueue_contract_events(cur, stored, [dict(fact, kind="CONTRACT_OFFER_SUBMITTED", response=None),
                                              dict(fact, kind="CONTRACT_RESPONSE_RECORDED",
                                                   response={"status": decision, "counter": counter})])
    return stored


NOTES = {"ACCEPT": "He accepts. The deal is stored as an accepted offer; the league office writes it to the save.",
         "COUNTER": "He wants more: see his counter.",
         "REJECT": "He turns it down."}


@router.post("/{abbr}/offers")
def make_offer(abbr: str, body: OfferIn):
    check_terms(body.years, body.total_value, body.bonus, body.guaranteed)
    with _connect() as conn, conn.cursor() as cur:
        ctx = _context(cur, abbr)
        require_user_team(ctx["team"])
        c_season, c_stage, c_week, fa_season = _active_cycle(cur, ctx["season"], ctx["week"])
        c_T = te.target_season(c_season, c_week, stage=c_stage)
        p = free_agent(cur, fa_season, body.player_id) or (
            free_agent(cur, ctx["season"], body.player_id) if fa_season != ctx["season"] else None
        )
        if not p:
            raise HTTPException(404, f"player {body.player_id} has no season row")
        if not p["is_free_agent"]:
            raise HTTPException(409, f"{p['name']} isn't a free agent")
        pgid = player_pgid(cur, p["player_id"])
        unwaived = bool(pgid is not None and pgid in unwaived_pgids(cur, ctx["season"], ctx["week"]))
        lock_reason = unwaived_lock_reason(p, ctx["season"], c_T, unwaived=unwaived)
        if lock_reason:
            raise HTTPException(409, lock_reason)
        year0 = _cap_now(cur, ctx)[0]
        hit = ce.cap_hit(offer_contract(body.years, body.total_value, body.bonus, body.guaranteed, "STANDARD",
                                        ctx["T"]), 0)
        if hit > year0["room"]:
            raise HTTPException(409, f"a ${hit:,} first-year cap hit doesn't fit ${year0['room']:,} of cap room")
        limit = te.roster_limit(c_stage)
        if len(ctx["roster"]["ACTIVE"]) >= limit:
            raise HTTPException(409, f"the active roster is full ({limit})")
        teammates = ctx["roster"]["ACTIVE"] + ctx["roster"]["IR"]
        inputs = policy_inputs(cur, ctx, p, None)          # a free agent has no current team
        extra = {}
        score, decision, counter, depth, bar = _score(cur, ctx, p, body.years, body.total_value, body.bonus,
                                                      body.guaranteed, teammates, inputs, extra, kind="FREE_AGENT")
        stale = stale_preview(body.expected_fingerprint, score, decision, bar, counter)
        if stale is not None:
            return stale
        oid = insert_offer(cur, ctx["season"], stage_for(ctx["week"]), "FREE_AGENT", p["player_id"], ctx["team"]["id"],
                           body.years, body.total_value, body.bonus, body.guaranteed, score["utility"],
                           STATUS[decision], counter, _seed(ctx), week=ctx["week"])
        if inputs is not None:
            record_policy(cur, ctx, inputs, extra, oid, "FREE_AGENT", _terms(body), score, decision, counter, bar)
        conn.commit()
        return negotiation(oid, decision, score, bar, counter, NOTES[decision])


def _terms(body) -> dict:
    return {"years": body.years, "total_value": body.total_value, "bonus": body.bonus, "guaranteed": body.guaranteed}


def salaries_by_position(cur, season: int, T: int) -> dict:
    """{position: [cap hits at the league year]} across every ACTIVE contract (tag and option values)."""
    cur.execute("""SELECT ps.position, y.cap_hit FROM player_contracts c
                   JOIN player_contract_years y ON y.contract_id = c.id
                   JOIN player_seasons ps ON ps.player_id = c.player_id AND ps.season = c.season
                   WHERE c.season = %s AND c.status = 'ACTIVE' AND y.year = %s AND y.cap_hit > 0""", (season, T))
    out = {}
    for pos, hit in cur.fetchall():
        if pos:
            out.setdefault(pos, []).append(int(hit))
    return out


def contract_options(p: dict, T: int, salaries: dict) -> dict:
    """tag_value / transition_tag_value for an expiring deal (contracts_engine.tag_value, at least 120% of this
    year's hit); fifth_year_option {tier, salary} for a 1st-round rookie deal in year 3 or 4 (no Pro Bowl or snap
    data is read yet, so the tier is 4)."""
    c = p.get("contract")
    out = {}
    if not c or not salaries.get(p.get("position")):
        return out
    through = p["start"] + c["length"] - 1
    if through <= T:
        prior = p.get("cap_hit") or 0
        out["tag_value"] = ce.tag_value("FRANCHISE_NONEXCL", p["position"], salaries, prior, None)
        out["transition_tag_value"] = ce.tag_value("TRANSITION", p["position"], salaries, prior, None)
    if c.get("contract_type") == "ROOKIE" and c.get("drafted_round") == 1 and p.get("year") in (2, 3):
        opt = ce.fifth_year_option({"position": p["position"], "drafted_round": 1, "pro_bowls": p.get("pro_bowls"),
                                    "playtime": p.get("playtime")}, salaries)
        if opt.get("tier"):
            out["fifth_year_option"] = {"tier": opt["tier"], "salary": opt["salary"]}
    return out


def _eligibility(p: dict, ctx: dict) -> tuple:
    return ce.extension_eligible(p["contract"], {"rookie_season": ctx["season"] - (p.get("yoe") or 0)},
                                 ctx["season"], ctx["week"])


@router.get("/{abbr}/contracts/expiring")
def contracts_expiring(abbr: str):
    with _connect() as conn, conn.cursor() as cur:
        ctx = _context(cur, abbr)
        salaries = salaries_by_position(cur, ctx["season"], ctx["T"])
        rows = []
        for p in ctx["players"]:
            c = p.get("contract")
            if not c or roster_status(p) == "PS":
                continue
            ok, reason = _eligibility(p, ctx)
            expiring = p["start"] + c["length"] - 1 <= ctx["T"]
            if not (ok or expiring):
                continue
            rows.append({"player_id": p["player_id"], "name": p["name"], "position": p["position"],
                         "overall": p.get("overall"), "age": p.get("age"), "contract": shape_contract(p, ctx["T"]),
                         "cap_hit": p.get("cap_hit"), "eligible": ok, "eligible_reason": reason,
                         "options": contract_options(p, ctx["T"], salaries), "_expiring": expiring})
        rows.sort(key=lambda r: (not r["_expiring"], -(r["overall"] or 0), r["name"] or ""))
        for r in rows:
            r.pop("_expiring")
        return {"team": ctx["team"]["abbr"], "season": ctx["season"], "week": ctx["week"], "players": rows}


@router.post("/{abbr}/contracts/{player_id}/propose")
def propose(abbr: str, player_id: int, body: ProposeIn):
    check_terms(body.years, body.total_value, body.bonus, body.guaranteed)
    with _connect() as conn, conn.cursor() as cur:
        ctx = _context(cur, abbr)
        require_user_team(ctx["team"])
        p = _player(ctx, player_id)
        c = p.get("contract")
        if not c or roster_status(p) == "PS":
            raise HTTPException(409, f"{p['name']} has no contract to extend")
        ok, reason = _eligibility(p, ctx)
        if not ok:
            raise HTTPException(409, reason)
        kind = "RESIGN" if p["start"] + c["length"] - 1 <= ctx["T"] else "EXTENSION"
        teammates = ctx["roster"]["ACTIVE"] + ctx["roster"]["IR"]
        inputs = policy_inputs(cur, ctx, p, ctx["team"]["id"])
        extra = {}
        score, decision, counter, depth, bar = _score(cur, ctx, p, body.years, body.total_value, body.bonus,
                                                      body.guaranteed, teammates, inputs, extra, kind=kind)
        stale = stale_preview(body.expected_fingerprint, score, decision, bar, counter)
        if stale is not None:
            return stale
        oid = insert_offer(cur, ctx["season"], stage_for(ctx["week"]), kind, player_id, ctx["team"]["id"], body.years,
                           body.total_value, body.bonus, body.guaranteed, score["utility"], STATUS[decision], counter,
                           _seed(ctx), week=ctx["week"])
        if inputs is not None:
            record_policy(cur, ctx, inputs, extra, oid, kind, _terms(body), score, decision, counter, bar)
        conn.commit()
        return negotiation(oid, decision, score, bar, counter, f"{reason}. {NOTES[decision]}")


@router.get("/offers/{offer_id}/policy")
def offer_policy(offer_id: int):
    """The immutable contract-policy receipt of one offer (module docstring)."""
    with _connect() as conn, conn.cursor() as cur:
        cur.execute("""SELECT t.abbreviation FROM contract_offers o JOIN teams t ON t.id = o.team_id
                       WHERE o.id = %s""", (offer_id,))
        row = cur.fetchone()
        if not row:
            raise HTTPException(404, f"offer {offer_id} not found")
        require_user_team({"abbr": row[0]})
        universe = franchise_universe(cur)
        if universe is None or not _regclass(cur, "contract_policy_decisions"):
            raise HTTPException(404, f"offer {offer_id} has no contract-policy receipt")
        r = pcs.read_contract_decision(cur, universe["universe_id"], f"offer:{offer_id}")
        if r is None:
            raise HTTPException(404, f"offer {offer_id} has no contract-policy receipt")
        return {"offer_id": offer_id, **{k: r[k] for k in ("decision_id", "mode", "policy_version", "input_hash",
                                                           "persona_id", "revision", "snapshot", "result")}}


@router.post("/{abbr}/contracts/{player_id}/restructure-preview")
def restructure_preview(abbr: str, player_id: int, body: RestructureIn):
    with _connect() as conn, conn.cursor() as cur:
        ctx = _context(cur, abbr)
        p = _player(ctx, player_id)
        c = p.get("contract")
        if not c or roster_status(p) == "PS" or p.get("year") is None:
            raise HTTPException(409, f"{p['name']} has no contract year to restructure in {ctx['T']}")
        year = p["year"]
        base = c["salary_by_year"][year] if year < len(c["salary_by_year"]) else 0
        reasons = []
        try:
            new = ce.restructure(c, year, body.amount)
        except ValueError as e:
            new, reasons = c, [str(e)]
        seasons = range(ctx["T"], p["start"] + c["length"])
        by_year = [{"season": s, "cap_hit_before": ce.cap_hit(c, s - p["start"]),
                    "cap_hit_after": ce.cap_hit(new, s - p["start"])} for s in seasons]
        before, after = ce.cap_hit(c, year), ce.cap_hit(new, year)
        if c["length"] - year <= 1 and not reasons:
            reasons.append("final contract year: the converted money all counts this season (no savings)")
        return {"player_id": player_id, "amount": body.amount,
                "max_amount": int(ce.CBA["RESTRUCTURE_MAX_SHARE"] * base), "cap_hit_before": before,
                "cap_hit_after": after, "cap_savings_now": before - after,
                "added_dead_money_future": sum(new["bonus_by_year"][year + 1:]) - sum(c["bonus_by_year"][year + 1:]),
                "by_year": by_year, "legal": new is not c, "reasons": reasons}


def pick_rows(cur, team_id: int, season: int, seasons: int) -> list:
    """The team's unused picks in the next `seasons` drafts: [(draft_season, round, original abbr, overall_pick)]."""
    if not _regclass(cur, "draft_picks"):
        return []
    cur.execute("""SELECT d.draft_season, d.round, o.abbreviation, d.overall_pick FROM draft_picks d
                   JOIN teams o ON o.id = d.original_team_id
                   WHERE d.owner_team_id = %s AND NOT d.used AND d.draft_season > %s AND d.draft_season <= %s
                   ORDER BY d.draft_season, d.round, d.overall_pick NULLS LAST, o.abbreviation""",
                (team_id, season, season + seasons))
    return cur.fetchall()


@router.get("/{abbr}/picks")
def picks(abbr: str, seasons: int = 3):
    seasons = max(1, min(int(seasons), 5))
    with _connect() as conn, conn.cursor() as cur:
        team = team_row(cur, abbr)
        season, _ = league_state(cur)
        rows = pick_rows(cur, team["id"], season, seasons)
        return {"team": team["abbr"], "picks": [{"season": ds, "round": rd, "original_team": orig,
                                                  "overall_pick": overall} for ds, rd, orig, overall in rows]}


def trade_cap(ctx_by_team: dict, rows: dict, eng: list, T: int) -> dict:
    """{team_id: {abbr, cap_room_before, incoming, outgoing, dead_money, cap_room_after, ok}} from contracts_engine:
    cap hits at the league year; the sender keeps the remaining prorated bonus as dead money. ok: the room stays
    >= 0, or the trade doesn't shrink it."""
    out = {}
    for tid, info in ctx_by_team.items():
        inc = outg = dead = 0
        for x in eng:
            if x["type"] != "PLAYER" or x["player_id"] not in rows:
                continue
            c, start = te.contract_from_db(rows[x["player_id"]])
            y = T - start
            if not 0 <= y < c["length"]:
                continue
            hit = ce.cap_hit(c, y)
            if x["to"] == tid:
                inc += hit
            if x["from"] == tid:
                outg += hit
                dead += sum(c["bonus_by_year"][y:])
        before = info["room"]
        after = None if before is None else before - inc + outg - dead
        out[tid] = {"abbr": info["abbr"], "cap_room_before": before, "incoming": inc, "outgoing": outg,
                    "dead_money": dead, "cap_room_after": after,
                    "ok": after is None or after >= 0 or after >= before}
    return out


def trade_assets(body, us: str, them: str) -> list:
    """Front Office JSON assets (engines.front_office.to_engine_assets) from the send / receive sides."""
    out = []
    for side, frm, to in ((body.send, us, them), (body.receive, them, us)):
        for pid in side.players:
            out.append({"type": "PLAYER", "player_id": int(pid), "from": frm, "to": to})
        for pk in side.picks:
            out.append({"type": "PICK", "draft_season": int(pk.season), "round": int(pk.round),
                        "original_team": ABBR_ALIASES.get(pk.original_team.upper(), pk.original_team.upper()),
                        "from": frm, "to": to})
    return out


def trade_sides(eng: list, user_id: int, abbrs: dict) -> dict:
    """Engine assets -> {send: {players, picks}, receive: {players, picks}} from the user's side."""
    out = {"send": {"players": [], "picks": []}, "receive": {"players": [], "picks": []}}
    for x in eng:
        side = out["send" if x["from"] == user_id else "receive"]
        if x["type"] == "PLAYER":
            side["players"].append(x["player_id"])
        else:
            ds, rd, orig = x["pick"]
            side["picks"].append({"season": ds, "round": rd, "original_team": abbrs.get(orig, orig)})
    return out


@router.post("/{abbr}/trades/evaluate")
def trades_evaluate(abbr: str, body: TradeIn):
    from engines.front_office import FrontOfficeError
    with _connect() as conn, conn.cursor() as cur:
        ctx = _context(cur, abbr)
        other = team_row(cur, body.other_team)
        if other["id"] == ctx["team"]["id"]:
            raise HTTPException(400, "pick two different teams")
        assets = trade_assets(body, ctx["team"]["abbr"], other["abbr"])
        if not assets:
            raise HTTPException(400, "a trade needs at least one asset")
        try:
            b, valuer = trade_books(cur)
            res = negotiate_trade(cur, b, valuer, ctx["team"]["id"], other["id"], assets)
        except FrontOfficeError as e:
            raise HTTPException(e.status, e.message)
        eng, r = res["engine_assets"], res["response"]
        j = r["judge"]
        other_ctx = {"team": other, "season": ctx["season"], "week": ctx["week"], "T": ctx["T"],
                     "players": [with_contract(p, ctx["T"]) for p in
                                 roster_players(cur, other["id"], ctx["season"], ctx["week"])]}
        rooms = {ctx["team"]["id"]: {"abbr": ctx["team"]["abbr"], "room": _cap_now(cur, ctx)[0]["room"]},
                 other["id"]: {"abbr": other["abbr"], "room": _cap_now(cur, other_ctx)[0]["room"]}}
        rows = contract_rows(cur, ctx["season"], [x["player_id"] for x in eng if x["type"] == "PLAYER"])
        capinfo = trade_cap(rooms, rows, eng, ctx["T"])
        us, them = capinfo[ctx["team"]["id"]], capinfo[other["id"]]
        reasons = list(r.get("reasons") or [])
        for c in (us, them):
            if not c["ok"]:
                reasons.append(f"cap: {c['abbr']} would be ${-c['cap_room_after']:,} over the cap")
        verdict = {"ACCEPT": "ACCEPT", "COUNTER": "COUNTER"}.get(r["action"], "REJECT")
        if verdict == "ACCEPT" and not (us["ok"] and them["ok"]):
            verdict = "REJECT"
        abbrs = {ctx["team"]["id"]: ctx["team"]["abbr"], other["id"]: other["abbr"]}
        counter = r.get("counter") if verdict == "COUNTER" else None
        return {"surplus_us": j["su"], "surplus_them": j["sg"], "verdict": verdict,
                "counter": trade_sides(counter["assets"], ctx["team"]["id"], abbrs) if counter else None,
                "cap_legal_us": us["ok"], "cap_legal_them": them["ok"],
                "cap_room_after_us": us["cap_room_after"], "cap_room_after_them": them["cap_room_after"],
                "reasons": reasons, "dialogue": res.get("dialogue")}


# ----------------------------------------------------------- trade talks ----
def published_talk_ids(cur, season: Optional[int] = None, week: Optional[int] = None) -> list:
    """Ids of the published CPU talks (kind CPU, published_at set), newest first. season defaults to
    league_state's; week keeps the talks live in that league week (their span includes carried_weeks)."""
    if not _regclass(cur, "gm_trade_negotiations"):
        return []
    if season is None:
        season = league_state(cur)[0]
    sql = ("SELECT id FROM gm_trade_negotiations WHERE kind = 'CPU' AND published_at IS NOT NULL AND season = %s")
    params = [int(season)]
    if week is not None:
        sql += " AND %s BETWEEN week AND week + COALESCE(carried_weeks, 0)"
        params.append(int(week))
    sql += " ORDER BY published_at DESC, id DESC"
    try:
        cur.execute(sql, tuple(params))
        return [int(r[0]) for r in cur.fetchall()]
    except Exception:                    # pre-2027_01_22 talks table: nothing is published
        return []


@router.get("/trade-talks")
def trade_talks(season: Optional[int] = None, week: Optional[int] = None):
    from engines import gm_talks
    with _connect() as conn, conn.cursor() as cur:
        talks = []
        for nid in published_talk_ids(cur, season, week):
            try:
                talk = gm_talks.talk_json(cur, nid, public=True)
            except Exception:
                continue
            if talk:
                talks.append(talk)
        return {"talks": talks}


@router.get("/trade-talks/{talk_id}")
def trade_talk(talk_id: int):
    from engines import gm_talks
    with _connect() as conn, conn.cursor() as cur:
        if not _regclass(cur, "gm_trade_negotiations"):
            raise HTTPException(404, f"No published trade talk {talk_id}")
        try:
            cur.execute("SELECT kind, published_at FROM gm_trade_negotiations WHERE id = %s", (talk_id,))
            row = cur.fetchone()
        except Exception:
            row = None
        if not row or row[0] != "CPU" or row[1] is None:
            raise HTTPException(404, f"No published trade talk {talk_id}")
        try:
            talk = gm_talks.talk_json(cur, talk_id, public=True)
        except Exception:
            talk = None
        if not talk:
            raise HTTPException(404, f"No published trade talk {talk_id}")
        return talk


@router.get("/{abbr}/game-center")
def game_center(abbr: str):
    with _connect() as conn, conn.cursor() as cur:
        team = team_row(cur, abbr)
        season, week = league_state(cur)
        games = season_games(cur, season)
        names = team_names(cur)
        nxt = next_game(games, team["id"], week, names)
        if nxt:
            nxt["season"] = season
        table = ranks(rank_rows(cur, season))
        opp = None
        mine = table.get(team["id"])
        theirs = None
        if nxt and nxt["opponent"].get("id") is not None:
            oid = nxt["opponent"]["id"]
            theirs = table.get(oid)
            opp = dict(nxt["opponent"], record=win_loss(games, oid), ratings=team_ratings(cur, oid, season))
        return {"team": team["abbr"], "season": season, "week": week, "record": win_loss(games, team["id"]),
                "next_game": nxt, "opponent": opp, "ratings": team_ratings(cur, team["id"], season),
                "ranks": {"team": mine, "opponent": theirs}, "matchups": matchups(mine, theirs)}


@router.post("/{abbr}/game/launch")
def game_launch(abbr: str, body: Optional[LaunchIn] = None):
    from pipeline import game_launch as gl
    body = body or LaunchIn()
    with _connect() as conn, conn.cursor() as cur:
        team = team_row(cur, abbr)
        require_user_team(team)
        return gl.launch(team["abbr"], body.season, body.week, dry_run=body.dry_run, cur=cur)
