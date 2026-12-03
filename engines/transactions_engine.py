"""
Transactions engine: the team side of every transaction for all 32 teams (docs/done/V2_CORE_BUILD_PLAN.md
§2.4, U11; docs/done/LEAGUE_OFFICE_PLAN.md §4.4-§4.6, §4.11).

Re-signings, extensions, tags, tenders and 5th-year options; CPU free-agent offers; cut-down; waivers; the practice
squad; rookie deals. Each public function reads the league with the small fetch_* functions, decides with a pure
plan_* function over plain dicts, and returns move dicts that pipeline/league_office.py turns into writer edits:

  {"kind": "SIGN"|"RELEASE"|"CONTRACT"|"EXTENSION"|"TAG"|"OPTION"|"PS_PROMOTE"|"PS_DEMOTE"|"WAIVER_CLAIM"|"LET_GO",
   "player_id", "team_id", "reason", ...details}

`contract` (where a move carries one) is a contracts_engine contract dict, whole dollars, current_year 0 in the
league year the move counts against. cpu_offers returns offer dicts (run_wave's shape) instead and stores them in
contract_offers; waivers stores every claim in waiver_claims.

League year. `season` is league_state's season. Offseason work (weeks 24+, the stages of `OFFSEASON_STAGES` /
`contracts_engine.OFFSEASON_STAGE_WEEKS`, including `COMBINE` and `PRO_DAY`) counts against the next league year, T = season + 1; in-season work against
T = season. The DB keeps contracts by scan season with cap hits per calendar year, so a contract's year index at T is
T - its first season, and a contract that ends in `season` is expiring at the offseason stages.

Values (engines/trade_value.py): V_T = player_value(...) with a hypothetical deal at the asking price; asking price
= W(ovr, group) x age factor (1.0 to age 29, -6% a year after, floor 0.6) x the dev premium the market sees,
floored at the league minimum for his accrued seasons; years = free_agency_engine.ideal_years(age). Team direction
enters through trade_value's discounts, needs through utility(); GM persona inputs are neutral (D4: no position
bias, youth_bias 0). Cut-down, practice squad and waiver ranking use the one-season on-field value W x u x dev,
rounded to $10,000, so near-equal players tie and the cap decides.

Randomness: sha256 of the seed string only (no global random state), so a seed always gives the same moves.
Every threshold below is an estimate unless a comment says otherwise.

Player consent (docs/done/PERSONALITY_CONTRACT_POLICY_PLAN.md §2.4, U3). plan_resign / resign_decisions take
keyword-only contract_inputs {player_id: {view, context, policy}} and an optional `decisions` list. Off and shadow
keep every move, draw and test-market lottery exactly (shadow records the adjusted alternative in `decisions`). In
active mode, for that player only:
  re-sign    the unrestricted re-sign offer (asking price, ideal years, the usual bonus/guarantee shares) is put to
             him through free_agency_engine's shared utility and acceptance, replacing the independent test-market
             lottery (Q3). ACCEPT -> CONTRACT; COUNTER -> CONTRACT at his counter only when the team still values
             the deal and it fits the room, else LET_GO with the reason; REJECT -> the legal franchise tag (the
             same tag rules; consent stays 'REJECT') or LET_GO.
  extension  extension_offer_terms (the new-money years only; the owed final year is not new benefit) is put to
             him. ACCEPT -> EXTENSION; COUNTER -> EXTENSION rebuilt from his counter only when the surplus test still
             passes; REJECT -> the original contract stands (and the 5th-year option check runs as usual).
Tenders (ERFA/RFA), tags, 5th-year options and rookie deals stay team instruments: no personality veto. Moves made
through consent carry `consent` (ACCEPT | COUNTER | REJECT).

Owner spending (docs/done/OWNERS_SCOUTS_VOTERS_PLAN.md §2.3, U5; switchboard `owner_spending`, passed in by
pipeline/league_office_personality.py). plan_offers / cpu_offers take keyword-only spending {team_id:
{cap_buffer_share, offers_per_wave, need_premium}} (engines/owner_policy.spending) for CPU teams with a reviewed
owner; a team without an entry uses CAP_BUFFER_SHARE, OFFERS_PER_WAVE and OFFER_NEED_PREMIUM, so spending=None is
today's offers exactly. Pricing, legality, the roster limit and the cap still bind; the re-sign stage is unchanged.
"""
import hashlib
import json

from engines import contracts_engine as ce
from engines import trade_value as tv
from engines.free_agency_engine import ideal_years, street_market, wave_tier
from engines.gm_direction import (SLOTS, TRADE_DEADLINE_WEEK, league_lines, positional_needs, position_group,
                                  slot_ovrs, starter_slots)

ROSTER_LIMIT = 65                       # active roster, the roster-size mod (JR, D5)
OFFSEASON_ROSTER_LIMIT = 80             # the same mod's other number: M27-Pre80Cut65SalaryCapADD40Pr3yVer1-1.fbmod
                                        # (the pack `Mu Base` installs) is pre-80, cut-65 - a team carries 80
                                        # through the offseason and is cut to 65 at the cut-down (JR, D5; M-3307)
ROSTER_BUFFER = 2                       # keep room for injury replacements in season
MAX_ACTIVE = ROSTER_LIMIT - ROSTER_BUFFER   # 63 active (non-IR) players a team, in season
PRACTICE_SQUAD_LIMIT = 12               # the save's PracticeSquad list holds 12 slots (LEAGUE_OFFICE_PLAN §4.6)
PS_MAX_ACCRUED = 2                      # NFL: 2 or fewer accrued seasons are practice-squad eligible
PS_VETERAN_SLOTS = 4                    # NFL 2024 allows 6 of 16 with any accrued seasons; scaled to 12 slots
PS_VESTED_ACCRUED = ce.CBA["RFA_ACCRUED"] + 1  # 4+ accrued seasons: vested veterans skip waivers before trade deadline
OFFSEASON_START_WEEK = ce.OFFSEASON_STAGE_WEEKS["OFFSEASON_START"]
RESIGN_WEEK = ce.OFFSEASON_STAGE_WEEKS["RESIGN"]
CUTDOWN_WEEK = ce.OFFSEASON_STAGE_WEEKS["CUTDOWN"]
OFFSEASON_STAGES = set(ce.OFFSEASON_STAGE_WEEKS) | {"COMBINE", "PRO_DAY"}
# The stages where the game's 80 binds: the offseason before the cut-down (including COMBINE, PRO_DAY, and
# PRESEASON, since PRESEASON no longer trims to 65: M-3456/M-3461). OFFSEASON_STAGES also holds CUTDOWN, where the
# roster is cut to 65. NEW_YEAR_STAGES are the stops whose loader writes player_seasons for calendar_year = season + 1.
PRE_CUTDOWN_STAGES = frozenset(OFFSEASON_STAGES - {"CUTDOWN"})
NEW_YEAR_STAGES = frozenset({"PRESEASON", "CUTDOWN"})

# asking price
ASK_AGE_PIVOT, ASK_AGE_STEP, ASK_AGE_FLOOR = 29, 0.06, 0.6
# re-signing
CAP_BUFFER_SHARE = 0.02                 # every signing leaves 2% of the cap free
TAG_MIN_OVR = 80                        # tag candidates: 80+ OVR
TEST_MARKET_P = 0.35                    # chance an 80+ unrestricted player wants to test the market (neutral persona)
TAG_KIND = "FRANCHISE_NONEXCL"
RFA_LEVELS = ((80, "RFA_FIRST"), (72, "RFA_SECOND"), (0, "RFA_ROFR"))
EXTEND_MIN_SURPLUS = 0.15               # extension surplus must reach 15% of the new money
EXTEND_MAX_AGE = 30                     # no early extensions for players past 30 in the league year
RESIGN_BONUS_SHARE, RESIGN_GUAR_SHARE, RESIGN_GUAR_SHARE_VET = 0.25, 0.40, 0.60
# free agency
OFFERS_PER_WAVE = 4                     # a team's offers per wave, at most (never more than its roster spots)
OFFER_NEED_PREMIUM = 0.10               # top need pays up to +10% over the asking price
OFFER_NOISE = 0.05                      # seeded +-5% on each offer
SITUATIONAL_WITHIN = 4                  # within 4 OVR of the weakest starter = a role (free_agency_engine's rule)
VET_AGE = 30


# ---------------------------------------------------------------- helpers ----
def _u01(*parts):
    h = hashlib.sha256(":".join(str(p) for p in parts).encode()).hexdigest()
    return int(h[:15], 16) / float(16 ** 15)


def _noise(width, *parts):
    return (2 * _u01(*parts) - 1) * width


def roster_limit(stage=None):
    """The active-roster limit for a stage (M-3307): OFFSEASON_ROSTER_LIMIT (80) before the cut-down, ROSTER_LIMIT
    (65) from the cut-down on and in season. A caller with no stage is in season and gets 65, the number every
    caller used before M-3307."""
    return OFFSEASON_ROSTER_LIMIT if stage in PRE_CUTDOWN_STAGES else ROSTER_LIMIT


def target_season(season, week=None, stage=None):
    """The league year a move counts against: season + 1 in the offseason (week 24+ or an offseason stage, and when
    neither is given), else season."""
    if stage is not None:
        return season + 1 if stage in OFFSEASON_STAGES else season
    if week is None:
        return season + 1
    return season + 1 if week >= OFFSEASON_START_WEEK else season


def accrued(p, league):
    """Accrued seasons in the league year: years_of_experience counts seasons before `season`."""
    return max(0, (p.get("yoe") or 0) + league["target"] - league["season"])


def contract_year(p, season):
    """Index of `season` in the player's contract (0-based), or None outside it."""
    c = p.get("contract")
    if not c or p.get("contract_start") is None:
        return None
    y = season - p["contract_start"]
    return y if 0 <= y < c["length"] else None


def end_season(p):
    c = p.get("contract")
    if not c or p.get("contract_start") is None:
        return None
    return p["contract_start"] + c["length"] - 1


def hit_at(p, season):
    y = contract_year(p, season)
    return 0 if y is None else ce.cap_hit(p["contract"], y)


def make_contract(aav, years, ctype="STANDARD", signed_season=None, bonus_share=RESIGN_BONUS_SHARE,
                  guar_share=RESIGN_GUAR_SHARE, drafted_round=None):
    """A flat contracts_engine dict: total = aav x years, the bonus prorated over min(years, 5), base split evenly,
    guaranteed = guar_share of the base."""
    years = max(1, int(years))
    total = int(round(aav * years))
    bonus = int(round(total * bonus_share))
    pro = ce._prorate(bonus, min(years, ce.CBA["PRORATION_MAX_YEARS"]))
    bon = pro + [0] * (years - len(pro))
    sal = ce._prorate(total - bonus, years)
    return {"length": years, "current_year": 0, "salary_by_year": sal, "bonus_by_year": bon,
            "guaranteed": int(round((total - bonus) * guar_share)), "contract_type": ctype,
            "signed_season": signed_season, "last_restructure_season": None, "drafted_round": drafted_round}


def contract_from_db(row):
    """A player_contracts row (with its {calendar year: cap hit} years) -> (contract dict, first season). bonus is
    the total signing bonus, prorated evenly; base = cap hit - proration (or the even split when a year is
    missing)."""
    length = max(1, int(row.get("length") or row.get("years_remaining") or 1))
    rem = int(row.get("years_remaining") or length)
    end = row["season"] + rem - 1
    start = end - length + 1
    bonus = int(row.get("bonus") or 0)
    pro = ce._prorate(bonus, min(length, ce.CBA["PRORATION_MAX_YEARS"]))
    bon = pro + [0] * (length - len(pro))
    total = int(row.get("total_value") or 0)
    years = row.get("years") or {}
    sal = []
    for i in range(length):
        hit = years.get(start + i)
        sal.append(max(0, int(hit) - bon[i]) if hit is not None else max(0, (total - bonus) // length))
    c = {"length": length, "current_year": max(0, row["season"] - start), "salary_by_year": sal,
         "bonus_by_year": bon, "guaranteed": int(row.get("guaranteed") or 0),
         "contract_type": row.get("contract_type") or "STANDARD", "signed_season": row.get("signed_season"),
         "last_restructure_season": row.get("last_restructure_season"), "drafted_round": row.get("drafted_round")}
    if row.get("signed_week") is not None:
        c["signed_week"] = row["signed_week"]
    return c, start


def _tv_player(p, years, end, accrued_seasons=None):
    return {"id": p["id"], "team_id": p.get("team_id"), "group": p["group"], "ovr": p.get("ovr"),
            "age": p.get("age"), "dev": p.get("dev"), "yoe": p.get("yoe"), "accrued": accrued_seasons,
            "contract": {"end_season": end, "years": years}}


def offer_years(age, group=None):
    """Ideal contract term, capping minimum-only specialist groups (LS) at 1-2 years (1 year from age 35,
    2 years under 35) instead of 4-year veteran deals."""
    yrs = ideal_years(age)
    if group in tv.MINIMUM_ONLY_GROUPS:
        return 1 if (age or 27) >= 35 else min(2, yrs)
    return yrs


def asking_price(p, market, accrued_seasons=None, cap=None):
    """Season asking price: W(ovr, group) x age factor x the market's view of the dev premium, floored at the
    league minimum. Minimum-only specialist groups (LS) ask exact minimum_salary(acc, cap)."""
    acc = accrued_seasons if accrued_seasons is not None else (p.get("yoe") or 0)
    use_cap = cap if cap is not None else (market or {}).get("cap")
    floor = ce.minimum_salary(acc, use_cap)
    if not p.get("group") or p["group"] in tv.MINIMUM_ONLY_GROUPS:
        return floor
    age = p.get("age") or 27
    age_f = max(ASK_AGE_FLOOR, 1 - ASK_AGE_STEP * max(0, age - ASK_AGE_PIVOT))
    w = tv.worth(p.get("ovr"), p["group"], market, accrued=acc, cap=cap) * age_f * tv.dev_premium(p, own=False)
    return int(round(max(floor, w)))


def deal_value(p, ctx, fits, start, hits, accrued_seasons=None):
    """V_T of a deal paying hits[k] in season start + k (0 hits = he isn't paid that year but plays)."""
    if not p.get("group"):
        return 0
    years = {start + k: (h, False) for k, h in enumerate(hits)}
    return tv.player_value(_tv_player(p, years, start + len(hits) - 1, accrued_seasons=accrued_seasons),
                           ctx, fits, start)["value"]


def current_value(p, ctx, fits, season, accrued_seasons=None):
    """V_T of his current contract from `season` on (0 without a contract year there)."""
    if not p.get("group") or contract_year(p, season) is None:
        return 0
    end = end_season(p)
    hits = [hit_at(p, s) for s in range(season, end + 1)]
    return deal_value(p, ctx, fits, season, hits, accrued_seasons=accrued_seasons)


def field_value(p, ctx, fits, accrued_seasons=None):
    """One season's on-field value to the team: W(ovr, group) x u_T x youth x dev premium, rounded to $10,000."""
    if not p.get("group"):
        return 0
    u = tv.utility(p, ctx) if ctx else 1.0
    own = bool(ctx) and p.get("team_id") == ctx.get("team_id")
    ym = (tv.youth_mult(p.get("age"), ctx.get("youth_bias")) if ctx else 1.0) * tv.dev_premium(p, own)
    acc = accrued_seasons if accrued_seasons is not None else (
        p.get("accrued") if p.get("accrued") is not None else (p.get("yoe") or 0))
    cap = ctx.get("cap") if ctx else (fits.get("market") or {}).get("cap")
    w = tv.worth(p.get("ovr"), p["group"], fits["market"], accrued=acc, cap=cap) * u * ym
    return int(round(w / ce.MONEY_UNIT)) * ce.MONEY_UNIT


# ----------------------------------------------------------- league state ----
def rosters(league):
    """{team_id: {"roster": [...], "ps": [...]}} for every team (players sorted by id)."""
    out = {t: {"roster": [], "ps": []} for t in league["teams"]}
    for p in sorted(league["players"].values(), key=lambda p: p["id"]):
        if p.get("status") in ("ROSTER", "PS") and p.get("team_id") in out:
            out[p["team_id"]]["roster" if p["status"] == "ROSTER" else "ps"].append(p)
    return out


def payroll(league, team_id, roster=None):
    roster = roster if roster is not None else rosters(league)[team_id]["roster"]
    return sum(hit_at(p, league["target"]) for p in roster)


def cap_of(league, team_id):
    return int(league["cap"].get(team_id) or ce.CBA["REFERENCE_CAP"])


def win_pct(team):
    w, l = team.get("wins") or 0, team.get("losses") or 0
    return w / (w + l) if w + l else 0.5


def waiver_order(league, seed):
    """Team ids, worst record first (priority 1); ties broken by a seeded draw (the NFL uses strength of
    schedule)."""
    teams = league["teams"]
    return sorted(teams, key=lambda t: (win_pct(teams[t]), _u01(seed, "waiver_order", t), t))


def contexts(league, ros=None, expiring=None):
    """{team_id: ctx} for trade_value.utility / player_value, plus starter_ovr {group: weakest starter OVR},
    needs_map {group: score}, cap_room, roster_count. Needs come from gm_direction.positional_needs against the
    league lines (expiring starters count as half-gaps); direction from gm_team_seasons, else RETOOL; GM persona
    neutral (D4)."""
    ros = ros or rosters(league)
    if expiring is None:
        expiring = {p["id"] for p in league["players"].values()
                    if p.get("status") == "ROSTER" and end_season(p) is not None and end_season(p) < league["target"]}
    slots = {t: starter_slots([p for p in r["roster"] if p.get("group")], ()) for t, r in ros.items()}
    lines = league_lines({t: slot_ovrs(s) for t, s in slots.items()}) if slots else {}
    out = {}
    for t, r in ros.items():
        s = slots[t]
        team = league["teams"][t]
        direction = team.get("direction") or "RETOOL"
        needs, _ = positional_needs([p for p in r["roster"] if p.get("group")], (), expiring, lines, direction)
        lns, rlines, rot = {}, {}, set()
        starter_ovr = {}
        for g, n in SLOTS.items():
            lns[g] = min((p.get("ovr") or 0) for p in s[g]) if len(s[g]) == n else None
            starter_ovr[g] = lns[g] if lns[g] is not None else 0
            depth = s["_depth"][g]
            rlines[g] = (depth[0].get("ovr") or 0) if depth else None
            if depth:
                rot.add(depth[0]["id"])
        out[t] = {"team_id": t, "direction": direction, "needs": needs, "needs_map": {n["group"]: n["score"]
                                                                                      for n in needs},
                  "starter_ids": {p["id"] for g in SLOTS for p in s[g]}, "rotation_ids": rot, "lines": lns,
                  "rotation_lines": rlines, "starter_ovr": starter_ovr, "position_bias": {}, "youth_bias": 0.0,
                  "selling": False, "roster_count": len(r["roster"]),
                  "active_count": sum(1 for p in r["roster"] if not p.get("ir")),
                  "ps_count": len(r["ps"]),
                  "cap": cap_of(league, t), "cap_room": cap_of(league, t) - payroll(league, t, r["roster"]),
                  "win_pct": win_pct(team), "popularity_index": team.get("popularity_index"),
                  "facility_score": team.get("facility_score"),
                  "facility_grades": team.get("facility_grades")}
    return out


def projected_depth(p, ctx):
    """1 starter, 2 a role (within 4 OVR of the weakest starter), 3 depth; a group with an open slot starts him."""
    line = ctx["lines"].get(p.get("group"))
    ovr = p.get("ovr") or 0
    if line is None or ovr > line:
        return 1
    return 2 if ovr >= line - SITUATIONAL_WITHIN else 3


def salaries_by_group(league):
    """{group: [cap hits in the league year]} across every rostered contract (tags and 5th-year options)."""
    out = {}
    for p in league["players"].values():
        if p.get("status") == "ROSTER" and p.get("group"):
            h = hit_at(p, league["target"])
            if h:
                out.setdefault(p["group"], []).append(h)
    return out


def _outsider(p):
    """The player as another team sees him (trade_value.utility's outside view: starts if he beats the weakest
    starter)."""
    return dict(p, team_id=None)


def _move(kind, p, team_id, reason, **extra):
    m = {"kind": kind, "player_id": p["id"], "team_id": team_id, "reason": reason}
    m.update(extra)
    return m


# ------------------------------------------------------------- re-signing ----
def plan_resign(league, seed, *, contract_inputs=None, decisions=None):
    """Every team's re-sign stage: for each expiring contract (ends in `season`) CONTRACT (re-sign at the asking
    price, or an ERFA / RFA tender for 0-2 / 3 accrued seasons), TAG (an 80+ player who wants to test the market,
    one tag a team) or LET_GO; for each contract entering its final year EXTENSION when
    contracts_engine.extension_eligible allows it and the surplus is clear; for a 1st-round rookie deal entering
    year 4 without an extension, OPTION when the 5th year is worth its salary. Candidates go most valuable first;
    every signing must fit the cap room left (2% buffer). contract_inputs / decisions: module docstring."""
    S, T, fits = league["season"], league["target"], league["fits"]
    ros = rosters(league)
    ctxs = contexts(league, ros)
    sal_groups = salaries_by_group(league)
    moves = []
    for t in sorted(ros):
        ctx = ctxs[t]
        cap = ctx["cap"]
        room = ctx["cap_room"] - int(cap * CAP_BUFFER_SHARE)
        tag_used = False
        cands = []
        for p in ros[t]["roster"]:
            end = end_season(p)
            if end is None or not p.get("group"):
                continue
            if end == S:
                ask = asking_price(p, fits["market"], accrued(p, league), cap)
                yrs = offer_years((p.get("age") or 27) + 1, p.get("group"))
                v = deal_value(p, ctx, fits, T, [ask] * yrs, accrued_seasons=accrued(p, league))
                cands.append((v, p, "EXPIRING", ask, yrs))
            elif end == T:
                cands.append((current_value(p, ctx, fits, T, accrued_seasons=accrued(p, league)), p,
                              "FINAL_YEAR", None, None))
        cands.sort(key=lambda c: (-c[0], c[1]["id"]))
        for v, p, mode, ask, yrs in cands:
            inp = (contract_inputs or {}).get(p["id"])
            if mode == "EXPIRING":
                m, cost = _resign_one(league, ctx, p, v, ask, yrs, tag_used, room, sal_groups, seed, inp, decisions)
                if m["kind"] == "TAG":
                    tag_used = True
                room -= cost
                moves.append(m)
            else:
                m = _extend_or_option(league, ctx, p, sal_groups, inp, decisions, seed)
                if m:
                    moves.append(m)
    return moves


def _policy_mode(inp):
    return ((inp or {}).get("policy") or {}).get("mode", "off")


def _consent(league, ctx, p, terms, inp, seed, kind, decisions):
    """The player's answer to a voluntary team offer through the shared free-agency utility."""
    from engines.personality_contract_context import evaluate_voluntary_contract
    ev = evaluate_voluntary_contract(league, ctx, p, terms, contract_inputs=inp, seed=seed)
    if decisions is not None:
        decisions.append({"player_id": p["id"], "team_id": ctx["team_id"], "kind": kind, "mode": _policy_mode(inp),
                          "offer": ev["offer"], "status": ev["status"], "counter": ev["counter"],
                          "utility": ev["score"]["utility"], "bar": ev["bar"], "trace": ev["trace"],
                          "policy": ev["score"].get("policy_explanation")})
    return ev


def _resign_terms(ask, yrs, vet):
    c = make_contract(ask, yrs, "STANDARD", None, guar_share=RESIGN_GUAR_SHARE_VET if vet else RESIGN_GUAR_SHARE)
    return {"years": yrs, "total_value": int(round(ask * yrs)), "bonus": sum(c["bonus_by_year"]),
            "guaranteed": c["guaranteed"]}


def _contract_from_terms(terms, signed_season, ctype="STANDARD"):
    """A contracts_engine dict that reproduces offer terms (aav x years, bonus share, guaranteed money)."""
    total = max(1, int(terms["total_value"]))
    years = max(1, int(terms["years"]))
    bonus_share = (terms.get("bonus") or 0) / total
    base = total - int(round(total * bonus_share))
    guar_share = min(1.0, (terms.get("guaranteed") or 0) / base) if base > 0 else 0.0
    return make_contract(total / years, years, ctype, signed_season, bonus_share=bonus_share, guar_share=guar_share)


def extension_offer_terms(player, contract):
    """The incremental terms an extension offers: `contract` is the new-money part only (the years added after
    the owed final year), so salary he is already owed is never counted as new benefit. Returns offer_utility's
    offer terms {player_id, years, total_value, bonus, guaranteed, salary_by_year}."""
    return {"player_id": player["id"], "years": contract["length"],
            "total_value": int(sum(contract["salary_by_year"]) + sum(contract["bonus_by_year"])),
            "bonus": int(sum(contract["bonus_by_year"])), "guaranteed": int(contract["guaranteed"]),
            "salary_by_year": list(contract["salary_by_year"])}


def _resign_one(league, ctx, p, v, ask, yrs, tag_used, room, sal_groups, seed, inp=None, decisions=None):
    """(move, cap used in the league year) for one expiring player."""
    T, fits, cap, t = league["target"], league["fits"], ctx["cap"], ctx["team_id"]
    acc = accrued(p, league)
    if acc <= ce.CBA["RFA_ACCRUED"]:
        if acc <= ce.CBA["ERFA_MAX_ACCRUED"]:
            kind, ctype = "ERFA", "ERFA_TENDER"
        else:
            kind = next(k for lo, k in RFA_LEVELS if (p.get("ovr") or 0) >= lo)
            ctype = "RFA_TENDER"
        amount = ce.tender_value(kind, acc, cap)
        tv_ = deal_value(p, ctx, fits, T, [amount], accrued_seasons=acc)
        if tv_ > 0 and amount <= room:
            c = make_contract(amount, 1, ctype, T, bonus_share=0.0, guar_share=0.0)
            return _move("CONTRACT", p, t, f"{kind} tender", offer_kind="TENDER", tender=kind, contract=c,
                         value=tv_), amount
        return _move("LET_GO", p, t, f"not worth the {kind} tender" if tv_ <= 0 else "no cap room for the tender",
                     value=tv_), 0
    if v <= 0:
        return _move("LET_GO", p, t, "asking price above his value to the team", value=v, ask=ask), 0
    vet = (p.get("age") or 27) + 1 >= VET_AGE
    mode = _policy_mode(inp)
    if mode == "active":
        return _resign_by_consent(league, ctx, p, v, ask, yrs, tag_used, room, sal_groups, seed, inp, decisions, vet)
    if mode == "shadow":
        _consent(league, ctx, p, _resign_terms(ask, yrs, vet), inp, seed, "RESIGN", decisions)
    if (p.get("ovr") or 0) >= TAG_MIN_OVR and _u01(seed, "test_market", league["season"], p["id"]) < TEST_MARKET_P:
        prior = hit_at(p, league["season"])
        salary = ce.tag_value(TAG_KIND, p["group"], sal_groups, prior, [cap])
        v_tag = deal_value(p, ctx, fits, T, [salary], accrued_seasons=acc)
        if not tag_used and v_tag > 0 and salary <= room:
            c = make_contract(salary, 1, TAG_KIND, T, bonus_share=0.0, guar_share=1.0)
            return _move("TAG", p, t, "wants to test the market: tagged", tag=TAG_KIND, contract=c,
                         value=v_tag), salary
        return _move("LET_GO", p, t, "wants to test the market", value=v, ask=ask), 0
    c = make_contract(ask, yrs, "STANDARD", T, guar_share=RESIGN_GUAR_SHARE_VET if vet else RESIGN_GUAR_SHARE)
    cost = ce.cap_hit(c, 0)
    if cost > room:
        return _move("LET_GO", p, t, "no cap room to re-sign", value=v, ask=ask), 0
    return _move("CONTRACT", p, t, "re-signed", offer_kind="RESIGN", contract=c, value=v, ask=ask,
                 years=yrs, total_value=ask * yrs), cost


def _tag(league, ctx, p, room, sal_groups, reason, **extra):
    """(TAG move, salary) when the franchise tag is worth it and fits, else None."""
    T, fits, cap, t = league["target"], league["fits"], ctx["cap"], ctx["team_id"]
    prior = hit_at(p, league["season"])
    salary = ce.tag_value(TAG_KIND, p["group"], sal_groups, prior, [cap])
    v_tag = deal_value(p, ctx, fits, T, [salary], accrued_seasons=accrued(p, league))
    if v_tag > 0 and salary <= room:
        c = make_contract(salary, 1, TAG_KIND, T, bonus_share=0.0, guar_share=1.0)
        return _move("TAG", p, t, reason, tag=TAG_KIND, contract=c, value=v_tag, **extra), salary
    return None


def _resign_by_consent(league, ctx, p, v, ask, yrs, tag_used, room, sal_groups, seed, inp, decisions, vet):
    """Active mode: the re-sign offer goes to the player; no test-market lottery."""
    T, fits, t = league["target"], league["fits"], ctx["team_id"]
    terms = _resign_terms(ask, yrs, vet)
    ev = _consent(league, ctx, p, terms, inp, seed, "RESIGN", decisions)
    if ev["status"] == "ACCEPT":
        c = make_contract(ask, yrs, "STANDARD", T, guar_share=RESIGN_GUAR_SHARE_VET if vet else RESIGN_GUAR_SHARE)
        cost = ce.cap_hit(c, 0)
        if cost > room:
            return _move("LET_GO", p, t, "no cap room to re-sign", value=v, ask=ask, consent="ACCEPT"), 0
        return _move("CONTRACT", p, t, "re-signed", offer_kind="RESIGN", contract=c, value=v, ask=ask, years=yrs,
                     total_value=ask * yrs, consent="ACCEPT"), cost
    if ev["status"] == "COUNTER":
        k = ev["counter"]
        aav = k["total_value"] / max(1, k["years"])
        v_c = deal_value(p, ctx, fits, T, [int(round(aav))] * k["years"], accrued_seasons=accrued(p, league))
        c = _contract_from_terms(k, T)
        cost = ce.cap_hit(c, 0)
        if v_c <= 0:
            return _move("LET_GO", p, t, "his counter is above his value to the team", value=v_c, ask=ask,
                         counter=k, consent="COUNTER"), 0
        if cost > room:
            return _move("LET_GO", p, t, "no cap room for his counter", value=v_c, ask=ask, counter=k,
                         consent="COUNTER"), 0
        return _move("CONTRACT", p, t, "re-signed at his counter", offer_kind="RESIGN", contract=c, value=v_c,
                     ask=ask, years=k["years"], total_value=k["total_value"], consent="COUNTER"), cost
    if (p.get("ovr") or 0) >= TAG_MIN_OVR and not tag_used:
        tagged = _tag(league, ctx, p, room, sal_groups, "turned down the re-sign offer: tagged", consent="REJECT")
        if tagged:
            return tagged
    return _move("LET_GO", p, t, "turned down the re-sign offer", value=v, ask=ask, consent="REJECT"), 0


def _extend_or_option(league, ctx, p, sal_groups, inp=None, decisions=None, seed=None):
    """EXTENSION for an eligible starter with a clear surplus at his asking price, else OPTION for a 1st-round
    rookie deal entering year 4, else nothing (he plays out the deal). In active mode the player answers the
    extension (module docstring); a rejection leaves the original contract."""
    S, T, fits, t = league["season"], league["target"], league["fits"], ctx["team_id"]
    c = p["contract"]
    elig_c = dict(c, current_year=max(0, S - p["contract_start"]))
    ok, why = ce.extension_eligible(elig_c, p, S, RESIGN_WEEK)
    age_t = (p.get("age") or 27) + (T - S)
    this_hit = hit_at(p, T)
    if ok and p["id"] in ctx["starter_ids"] and age_t <= EXTEND_MAX_AGE:
        acc = accrued(p, league)
        ask = asking_price(p, fits["market"], acc, ctx["cap"])
        yrs = offer_years(age_t + 1, p.get("group"))
        marginal = (deal_value(p, ctx, fits, T, [this_hit] + [ask] * yrs, accrued_seasons=acc)
                    - deal_value(p, ctx, fits, T, [this_hit], accrued_seasons=acc))
        if marginal > EXTEND_MIN_SURPLUS * ask * yrs:
            y = T - p["contract_start"]
            new = make_contract(ask, yrs, "STANDARD", T)
            mode = _policy_mode(inp)
            consent = {}
            if mode in ("shadow", "active"):
                ev = _consent(league, ctx, p, extension_offer_terms(p, new), inp, seed, "EXTENSION", decisions)
                if mode == "active":
                    consent = {"consent": ev["status"]}
                    if ev["status"] == "COUNTER":
                        k = ev["counter"]
                        new = _contract_from_terms(k, T)
                        hits = [this_hit] + [ce.cap_hit(new, i) for i in range(new["length"])]
                        marginal = (deal_value(p, ctx, fits, T, hits, accrued_seasons=acc)
                                    - deal_value(p, ctx, fits, T, [this_hit], accrued_seasons=acc))
                        if marginal <= EXTEND_MIN_SURPLUS * k["total_value"]:
                            new = None
                        else:
                            ask, yrs = int(round(k["total_value"] / k["years"])), k["years"]
                    elif ev["status"] == "REJECT":
                        new = None
            if new is not None:
                out = {"length": 1 + new["length"], "current_year": 0,
                       "salary_by_year": [c["salary_by_year"][y]] + new["salary_by_year"],
                       "bonus_by_year": [c["bonus_by_year"][y]] + new["bonus_by_year"],
                       "guaranteed": new["guaranteed"], "contract_type": "STANDARD", "signed_season": T,
                       "last_restructure_season": None, "drafted_round": c.get("drafted_round")}
                return _move("EXTENSION", p, t, why, offer_kind="EXTENSION", contract=out, value=marginal, ask=ask,
                             years=yrs, total_value=ask * yrs, **consent)
    if (c.get("contract_type") == "ROOKIE" and c.get("drafted_round") == 1 and c["length"] == 4
            and T - p["contract_start"] == 3):
        opt = ce.fifth_year_option({"position": p["group"], "drafted_round": 1, "pro_bowls": p.get("pro_bowls") or 0,
                                    "playtime": p["id"] in ctx["starter_ids"]}, sal_groups)
        acc = accrued(p, league)
        marginal = (deal_value(p, ctx, fits, T, [this_hit, opt["salary"]], accrued_seasons=acc)
                    - deal_value(p, ctx, fits, T, [this_hit], accrued_seasons=acc))
        if opt["salary"] and marginal > 0:
            # from T: the rookie deal's year 4 plus the option year (fully guaranteed, as since the 2020 CBA)
            out = dict(c, length=2, current_year=0, salary_by_year=[c["salary_by_year"][3], opt["salary"]],
                       bonus_by_year=[c["bonus_by_year"][3], 0], contract_type="FIFTH_YEAR_OPTION",
                       guaranteed=opt["salary"])
            return _move("OPTION", p, t, f"5th-year option, tier {opt['tier']}", tier=opt["tier"],
                         salary=opt["salary"], contract=out, value=marginal)
    return None


# ------------------------------------------------------------ free agency ----
def free_agents(league):
    return [p for p in sorted(league["players"].values(), key=lambda p: p["id"])
            if p.get("status") == "FA" and p.get("group")]


def plan_offers(league, stage, wave, seed, *, spending=None):
    """CPU offers for one free-agency wave (or an in-season pass with wave None: 1-year deals). Each team with
    roster spots under `roster_limit(stage)` (80 in the offseason stages before the cut-down, 65 from it on:
    M-3307) and cap room makes at most min(OFFERS_PER_WAVE, spots) offers, one per group
    (need groups first, highest need first, to a free agent who would start or hold a role; then any other group, to
    one who would start), to the free agent with the best value at the offer price among those of wave tier <= wave;
    the offers' league-year cap hits together fit its room (2% buffer), so
    even if every offer is accepted the team stays under the cap and the limit. Offers carry `team` (offer_utility's
    team dict) and `market` (the trade-value fit) for free_agency_engine.run_wave. The team dict carries the report
    card's categories (`facility_grades`) but never the composite: the §2.2 personality facility sensitivities
    (P5-12) read the categories, and leaving `facility_score` out keeps the base S_org term - and so every decision
    with the contract policy off - exactly what it was. spending: the module docstring (a team's owner knobs
    replace the three constants for that team)."""
    T, fits = league["target"], league["fits"]
    ros = rosters(league)
    ctxs = contexts(league, ros)
    pool = [p for p in free_agents(league) if wave is None or wave_tier(p) <= wave]
    in_season = stage not in OFFSEASON_STAGES
    offer_kind = "UDFA" if stage == "UDFA" else "FREE_AGENT"
    limit = roster_limit(stage)                             # 80 before the cut-down, 65 from it on (M-3307)
    offers = []
    for t in sorted(ros):
        ctx = ctxs[t]
        spots = limit - ctx["roster_count"]
        knobs = (spending or {}).get(t) or {}
        buffer = knobs.get("cap_buffer_share", CAP_BUFFER_SHARE)
        premium = knobs.get("need_premium", OFFER_NEED_PREMIUM)
        room = ctx["cap_room"] - int(ctx["cap"] * buffer)
        left = min(int(knobs.get("offers_per_wave", OFFERS_PER_WAVE)), spots)
        if left <= 0 or room <= 0:
            continue
        total_need = sum(ctx["needs_map"].values()) or 1.0
        team = {"team_id": t, "win_pct": ctx["win_pct"], "direction": ctx["direction"],
                "popularity_index": ctx.get("popularity_index"), "projected_depth": {},
                "facility_grades": ctx.get("facility_grades")}
        taken = set()
        groups = [(n["group"], n["score"]) for n in ctx["needs"]]
        groups += [(g, 0.0) for g in SLOTS if g not in ctx["needs_map"]]
        for group, score in groups:
            if left <= 0:
                break
            best = None
            for p in pool:
                if p["group"] != group or p["id"] in taken:
                    continue
                depth = projected_depth(p, ctx)
                if depth > (2 if score > 0 else 1):
                    continue
                age = p.get("age") or 27
                ask = asking_price(p, fits["market"], accrued(p, league), ctx["cap"])
                mult = 1 + premium * score / total_need + _noise(OFFER_NOISE, seed, "offer", stage,
                                                                                    wave, t, p["id"])
                aav = int(round(ask * mult))
                yrs = 1 if in_season else offer_years(age + (T - league["season"]), p.get("group"))
                c = make_contract(aav, yrs, "STANDARD", T,
                                  guar_share=RESIGN_GUAR_SHARE_VET if age >= VET_AGE else RESIGN_GUAR_SHARE)
                hit = ce.cap_hit(c, 0)
                if hit > room:
                    continue
                v = deal_value(_outsider(p), ctx, fits, T, [ce.cap_hit(c, k) for k in range(yrs)],
                               accrued_seasons=accrued(p, league))
                if v <= 0:
                    continue
                if best is None or (v, -p["id"]) > (best[0], -best[1]["id"]):
                    best = (v, p, c, hit, depth, aav, yrs)
            if best is None:
                continue
            v, p, c, hit, depth, aav, yrs = best
            taken.add(p["id"])
            team["projected_depth"][p["id"]] = depth
            total = sum(c["salary_by_year"]) + sum(c["bonus_by_year"])
            offers.append({"team_id": t, "player_id": p["id"], "years": yrs, "total_value": total,
                           "bonus": sum(c["bonus_by_year"]), "guaranteed": c["guaranteed"],
                           "salary_by_year": c["salary_by_year"], "projected_depth": depth, "contract": c,
                           "kind": offer_kind, "stage": stage, "wave": wave, "value": v,
                           "team": team, "market": fits["market"]})
            room -= hit
            left -= 1
    return offers


def market_needs(league, *, limit=None, active_only=None):
    """The `needs` dict free_agency_engine.street_market / udfa_market take, with roster_spots under the
    active-list limit in season (MAX_ACTIVE, excluding IR) or ROSTER_LIMIT in the offseason (0 when the team
    can't afford a minimum deal) and the report card's categories (`facility_grades`, what the P5-12 personality
    facility sensitivities read; never the composite, so the base S_org term is unchanged)."""
    in_season = (league.get("target") == league.get("season")) if active_only is None else bool(active_only)
    spot_limit = (MAX_ACTIVE if in_season else ROSTER_LIMIT) if limit is None else int(limit)
    wk = league.get("week") if in_season else None
    out = {}
    for t, ctx in contexts(league).items():
        floor = prorated_minimum_salary(0, ctx["cap"], week=wk) if wk is not None else ce.minimum_salary(0, ctx["cap"])
        afford = ctx["cap_room"] >= floor
        count = ctx["active_count"] if in_season else ctx["roster_count"]
        out[t] = {"needs": dict(ctx["needs_map"]), "starter_ovr": dict(ctx["starter_ovr"]),
                  "roster_spots": max(0, spot_limit - count) if afford else 0,
                  "win_pct": ctx["win_pct"], "direction": ctx["direction"],
                  "popularity_index": ctx.get("popularity_index"), "facility_grades": ctx.get("facility_grades"),
                  "cap": ctx["cap"]}
    return out


def signings_from_decisions(decisions, offers):
    """free_agency_engine.run_wave decisions -> SIGN moves for the ACCEPTed offers (contract from the offer)."""
    out = []
    for d in decisions:
        if d.get("status") != "ACCEPT":
            continue
        o = offers[d["offer_index"]] if d.get("offer_index") is not None else d["offer"]
        out.append({"kind": "SIGN", "player_id": d["player_id"], "team_id": d["team_id"], "list": "Roster",
                    "reason": "free agency", "contract": o.get("contract"), "offer_id": o.get("offer_id")})
    return out


def protected_ids(roster, ctx, in_season=False):
    """Starter IDs plus each team's top active (non-IR) K, P, and LS so an IR specialist never leaves a team
    without an active specialist."""
    keep = set(ctx["starter_ids"])
    for g in ("K", "P", "LS"):
        active = [p for p in roster if p.get("group") == g and not (in_season and p.get("ir"))]
        if active:
            keep.add(max(active, key=lambda p: (p.get("ovr") or 0, -p["id"]))["id"])
    return keep


# --------------------------------------------------------------- cut-down ----
def plan_cutdown(league, limit=ROSTER_LIMIT):
    """RELEASE moves taking every team's active roster to `limit`: starters are kept; the rest go lowest on-field
    value first and, at equal value, highest cut savings (contracts_engine.cut_savings in the league year) first.
    The default is ROSTER_LIMIT (65) in every stage: the cut-down is what brings a team down from the offseason's
    80, so a roster over 65 is exactly what it is for, never a reason to refuse (M-3307)."""
    T, fits = league["target"], league["fits"]
    in_season = T == league.get("season")
    ros = rosters(league)
    ctxs = contexts(league, ros)
    moves = []
    for t in sorted(ros):
        roster, ctx = ros[t]["roster"], ctxs[t]
        excess = len(roster) - limit
        if excess <= 0:
            continue
        keep = protected_ids(roster, ctx, in_season)
        ranked = []
        for p in roster:
            if p["id"] in keep:
                continue
            y = contract_year(p, T)
            sav = ce.cut_savings(p["contract"], y) if y is not None else 0
            dead = ce.dead_money(p["contract"], y) if y is not None else 0
            ranked.append((field_value(p, ctx, fits), -sav, p["id"], p, sav, dead))
        ranked.sort(key=lambda r: r[:3])
        for val, _, _, p, sav, dead in ranked[:excess]:
            moves.append(_move("RELEASE", p, t, "cut-down", value=val, cut_savings=sav, dead_money=dead,
                               cap_hit=hit_at(p, T), list="Roster"))
    return moves


# ---------------------------------------------------------------- waivers ----
def _waiver_inherited_contract(p, T, in_season, week):
    """Claimed player's remaining contract: base salaries from T on (current year prorated in season), no signing
    bonus proration (stays with the releasing team)."""
    c = p.get("contract")
    y = contract_year(p, T)
    if c is None or y is None:
        return None
    sal = list(c["salary_by_year"][y:])
    if in_season and week is not None and sal:
        sal[0] = prorate_salary(sal[0], week)
    return dict(c, current_year=0, length=len(sal), salary_by_year=sal, bonus_by_year=[0] * len(sal), guaranteed=0)


def _waiver_exempt_vested(p, league, in_season, wk):
    """Vested veterans (>= PS_VESTED_ACCRUED) skip waivers when released at or before TRADE_DEADLINE_WEEK
    (including cutdown, released_week=0). Uses player_seasons.released_week when present, else falls back
    to the current week (in season) or CUTDOWN stage/week."""
    if accrued(p, league) < PS_VESTED_ACCRUED:
        return False
    rel_wk = p.get("released_week")
    if rel_wk is not None:
        return int(rel_wk) <= TRADE_DEADLINE_WEEK
    if in_season:
        return wk is not None and int(wk) <= TRADE_DEADLINE_WEEK
    raw_wk = league.get("week")
    return league.get("stage") == "CUTDOWN" or (raw_wk is not None and int(raw_wk) == CUTDOWN_WEEK)


def plan_waivers(league, released, seed, limit=None):
    """Claims for the released players, best first. Every other team, in waiver order (worst record first,
    priority 1), claims a player who would start or hold a role (or fills a need group), whose inherited contract is
    worth its cap hit to it (V_T > 0) and fits its cap room; a team at the limit claims only by releasing its
    lowest-value non-starter worth less than him (a paired RELEASE). Vested veterans (>= PS_VESTED_ACCRUED)
    released at cutdown or at/before TRADE_DEADLINE_WEEK (8) skip waivers (checked via `released_week <= 8`);
    after week 8 all released players pass through waivers. In season, claimed deals prorate year-0 base salary
    by remaining regular-season weeks (1/18 floor in postseason). When `limit` is None, in-season (`target == season`)
    uses `MAX_ACTIVE` (63, excluding IR) and offseason uses `ROSTER_LIMIT` (65)."""
    T, fits = league["target"], league["fits"]
    in_season = T == league.get("season")
    wk = league.get("week") if in_season else None
    limit = (MAX_ACTIVE if in_season else ROSTER_LIMIT) if limit is None else int(limit)
    gone = set(released)
    order = waiver_order(league, seed)
    prio = {t: i + 1 for i, t in enumerate(order)}
    ros = rosters(league)
    for t in ros:
        ros[t]["roster"] = [p for p in ros[t]["roster"] if p["id"] not in gone]
    ctxs = contexts(league, ros)
    keep_by_team = {t: protected_ids(ros[t]["roster"], ctxs[t], in_season) for t in ros}
    counts = {t: (sum(1 for r in ros[t]["roster"] if not r.get("ir")) if in_season else len(ros[t]["roster"]))
              for t in ros}
    rooms = {t: ctxs[t]["cap_room"] for t in ros}
    dropped = set()
    players = [league["players"][pid] for pid in dict.fromkeys(released) if pid in league["players"]]
    players = [p for p in players if p.get("group") and not _waiver_exempt_vested(p, league, in_season, wk)]
    players.sort(key=lambda p: (-field_value(p, None, fits, accrued_seasons=accrued(p, league)), p["id"]))
    former = {p["id"]: p.get("from_team_id", p.get("team_id")) for p in players}
    moves, claims = [], []
    for p in players:
        inherited = _waiver_inherited_contract(p, T, in_season, wk)
        if inherited is None:
            continue
        acc = accrued(p, league)
        hit = ce.cap_hit(inherited, 0)
        hits = [ce.cap_hit(inherited, k) for k in range(inherited["length"])]
        claimants = []
        for t in order:
            if t == former[p["id"]]:
                continue
            ctx = ctxs[t]
            q = _outsider(p)
            if projected_depth(q, ctx) > 2 and ctx["needs_map"].get(p["group"], 0) <= 0:
                continue
            if hit > rooms[t] or deal_value(q, ctx, fits, T, hits, accrued_seasons=acc) <= 0:
                continue
            drop = None
            if counts[t] >= limit:
                mine = field_value(q, ctx, fits, accrued_seasons=acc)
                keep = keep_by_team[t]
                pool = [(field_value(r, ctx, fits, accrued_seasons=accrued(r, league)), r["id"], r)
                        for r in ros[t]["roster"]
                        if r["id"] not in keep and r["id"] not in dropped
                        and not (in_season and r.get("ir"))]
                if not pool:
                    continue
                val, _, r = min(pool, key=lambda x: x[:2])
                if val >= mine:
                    continue
                drop = r
            claimants.append((t, drop))
        for i, (t, drop) in enumerate(claimants):
            claims.append({"player_id": p["id"], "team_id": t, "priority": prio[t], "awarded": i == 0})
        if not claimants:
            continue
        t, drop = claimants[0]
        moves.append(_move("WAIVER_CLAIM", p, t, "waiver claim", priority=prio[t], from_team_id=former[p["id"]],
                           claimants=[x[0] for x in claimants], contract=inherited))
        rooms[t] -= hit
        counts[t] += 1
        if drop is not None:
            dropped.add(drop["id"])
            counts[t] -= 1
            rooms[t] += ce.cut_savings(drop["contract"], contract_year(drop, T)) if contract_year(drop, T) is not None else 0
            moves.append(_move("RELEASE", drop, t, "roster room for a waiver claim", list="Roster",
                               for_player_id=p["id"]))
    return moves, claims


# ---------------------------------------------------------- practice squad ----
def ps_eligible(p, league):
    """'REGULAR' (<= 2 accrued seasons), 'VETERAN' (any accrued seasons: one of PS_VETERAN_SLOTS exceptions)."""
    return "REGULAR" if accrued(p, league) <= PS_MAX_ACCRUED else "VETERAN"


def ps_demotion_waiver_subject(accrued_seasons, in_season, week=None):
    """NFL PS demotion waiver rule: in-season, cutdown, and preseason (week >= CUTDOWN_WEEK or omitted
    non-in-season week) demotions go through waivers except vested veterans (>= PS_VESTED_ACCRUED) before/at
    TRADE_DEADLINE_WEEK (including cutdown and preseason); after the deadline everyone goes through waivers.
    Offseason stages (RESIGN..UDFA, weeks 24..30) do not route demotions through waivers."""
    if not in_season:
        if week is None or int(week) >= CUTDOWN_WEEK:
            return accrued_seasons < PS_VESTED_ACCRUED
        return False
    if accrued_seasons < PS_VESTED_ACCRUED:
        return True
    return week is None or int(week) > TRADE_DEADLINE_WEEK


def prorate_salary(amount, week=None):
    """Salary prorated by regular-season weeks remaining when `week` is in-season (1..23):
    `amount * max(1, REGULAR_SEASON_WEEKS - week + 1) / REGULAR_SEASON_WEEKS` (18 weeks; postseason keeps 1/18).
    Offseason (`week is None` or `week >= OFFSEASON_START_WEEK`) returns the full amount."""
    amt = int(amount or 0)
    if week is None or int(week) >= OFFSEASON_START_WEEK:
        return amt
    weeks_total = ce.REGULAR_SEASON_WEEKS
    weeks_left = min(weeks_total, max(1, weeks_total - int(week) + 1))
    return int(round(amt * weeks_left / weeks_total))


def prorated_minimum_salary(accrued_seasons, cap=None, week=None):
    """League minimum salary prorated by regular-season weeks remaining when `week` is given (1/18 postseason floor).
    Offseason / `week is None` returns the full minimum."""
    return prorate_salary(ce.minimum_salary(accrued_seasons, cap), week=week)


def scale_street_decisions(decisions, pool, needs, week=None, default_cap=None, only_unscaled_min=False):
    """Return copied street-FA decisions with 1-year minimum deals scaled to each team's cap and prorated by
    regular-season weeks remaining (postseason 1/18). When `only_unscaled_min` is True, leaves non-minimum custom
    mock offers untouched."""
    by_pid = {p.get("id", p.get("player_id")): p for p in (pool or [])}
    out = []
    for d in decisions or []:
        o = d.get("offer")
        if not isinstance(o, dict) or (o.get("years") or 1) != 1 or (o.get("bonus") or 0) != 0:
            out.append(d)
            continue
        p = by_pid.get(d.get("player_id"))
        acc = (p.get("accrued_seasons") if p and p.get("accrued_seasons") is not None
               else ((p.get("yoe") or 0) if p else 0))
        if only_unscaled_min and o.get("total_value") != ce.minimum_salary(acc):
            out.append(d)
            continue
        cap = (needs.get(d.get("team_id")) or {}).get("cap") or default_cap
        salary = prorated_minimum_salary(acc, cap=cap, week=week)
        out.append(dict(d, offer=dict(o, total_value=salary)))
    return out


def plan_practice_squad(league, seed, limit=None, *, phases=("PS_DEMOTE", "PS_PROMOTE", "RELEASE", "SIGN"), week=None):
    """Practice squad moves for every team, worst record first (signings compete for the same free agents):
    PS_DEMOTE eligible non-starters, lowest value first, while the active roster is over `limit` (in season and at
    cutdown, non-vested players and post-deadline vested veterans emit `RELEASE` on `list="Roster"` so they clear
    waivers first regardless of whether the squad is full, while pre-deadline/cutdown vested veterans go direct
    `PS_DEMOTE` only when the squad has room and veteran slots); PS_PROMOTE the best squad players who would start
    or hold a role, or fill a need group, into open active spots (a 1-year minimum deal, prorated in season when
    `week` is known, that fits the cap room); RELEASE (list PracticeSquad) squad players over PRACTICE_SQUAD_LIMIT
    or over the PS_VETERAN_SLOTS veteran exceptions, lowest value first; SIGN eligible free agents (list
    PracticeSquad, no contract: the save's squad players have no contract row) into the open slots, best value to
    the team first, a seeded tie-break.

    When `limit` is None, in-season (`target == season`) uses `MAX_ACTIVE` (63, excluding IR) and offseason uses
    `ROSTER_LIMIT` (65)."""
    T, fits = league["target"], league["fits"]
    in_season = T == league.get("season")
    wk = league.get("week") if week is None else week
    limit = (MAX_ACTIVE if in_season else ROSTER_LIMIT) if limit is None else int(limit)
    phase_set = set(phases)
    ros = rosters(league)
    ctxs = contexts(league, ros)
    pool = {p["id"]: p for p in free_agents(league) if not p.get("ps_locked")}
    moves = []
    for t in waiver_order(league, seed):
        ctx = ctxs[t]
        roster, ps = list(ros[t]["roster"]), list(ros[t]["ps"])
        room = ctx["cap_room"]
        vets = lambda: sum(1 for q in ps if ps_eligible(q, league) == "VETERAN")
        active_count = lambda: (sum(1 for q in roster if not q.get("ir")) if in_season else len(roster))
        # demotions
        if "PS_DEMOTE" in phase_set and active_count() > limit:
            keep = protected_ids(roster, ctx, in_season)
            cands = sorted(
                (p for p in roster
                 if p["id"] not in keep and not p.get("ir")
                 and not p.get("injured") and not p.get("ps_locked")),
                key=lambda p: (field_value(p, ctx, fits, accrued_seasons=accrued(p, league)), p["id"]),
            )
            for p in cands:
                if active_count() <= limit:
                    break
                kind = ps_eligible(p, league)
                acc = accrued(p, league)
                waive = ps_demotion_waiver_subject(acc, in_season, wk)
                if not waive and (len(ps) >= PRACTICE_SQUAD_LIMIT
                                  or (kind == "VETERAN" and vets() >= PS_VETERAN_SLOTS)):
                    continue
                sav = ce.cut_savings(p["contract"], contract_year(p, T)) if contract_year(p, T) is not None else 0
                roster.remove(p)
                room += sav
                if waive:
                    why = ("waived for practice squad demotion (vested veteran)"
                           if acc >= PS_VESTED_ACCRUED else "waived for practice squad demotion")
                    moves.append(_move("RELEASE", p, t, why, list="Roster", eligibility=kind, accrued=acc,
                                       waiver_demotion=True))
                else:
                    ps.append(p)
                    moves.append(_move("PS_DEMOTE", p, t, f"demoted ({kind.lower()} eligibility)",
                                       eligibility=kind, accrued=acc))
        # promotions
        if "PS_PROMOTE" in phase_set:
            for p in sorted((q for q in ps if not q.get("ps_locked")),
                            key=lambda p: (-field_value(p, ctx, fits), p["id"])):
                if active_count() >= limit:
                    break
                if projected_depth(p, ctx) > 2 and ctx["needs_map"].get(p.get("group"), 0) <= 0:
                    continue
                salary = (prorated_minimum_salary(accrued(p, league), ctx["cap"], week=wk)
                          if in_season and wk is not None
                          else ce.minimum_salary(accrued(p, league), ctx["cap"]))
                if salary > room:
                    continue
                c = make_contract(salary, 1, "MINIMUM", T, bonus_share=0.0, guar_share=0.0)
                ps.remove(p)
                roster.append(p)
                room -= salary
                moves.append(_move("PS_PROMOTE", p, t, "promoted to the active roster", contract=c))
        # releases: over the veteran exceptions, then over the limit
        if "RELEASE" in phase_set:
            for p in sorted((q for q in ps if not q.get("ps_locked")),
                            key=lambda p: (field_value(p, ctx, fits), p["id"])):
                if ps_eligible(p, league) == "VETERAN" and vets() > PS_VETERAN_SLOTS:
                    ps.remove(p)
                    moves.append(_move("RELEASE", p, t, "practice squad: over the veteran exceptions",
                                       list="PracticeSquad"))
            for p in sorted((q for q in ps if not q.get("ps_locked")),
                            key=lambda p: (field_value(p, ctx, fits), p["id"])):
                if len(ps) <= PRACTICE_SQUAD_LIMIT:
                    break
                ps.remove(p)
                moves.append(_move("RELEASE", p, t, "practice squad over its limit", list="PracticeSquad"))
        # signings
        if "SIGN" in phase_set:
            while len(ps) < PRACTICE_SQUAD_LIMIT:
                best = None
                for p in pool.values():
                    kind = ps_eligible(p, league)
                    if kind == "VETERAN" and vets() >= PS_VETERAN_SLOTS:
                        continue
                    key = (field_value(_outsider(p), ctx, fits), _u01(seed, "ps", t, p["id"]))
                    if best is None or key > best[0]:
                        best = (key, p, kind)
                if best is None:
                    break
                _, p, kind = best
                del pool[p["id"]]
                ps.append(p)
                moves.append(_move("SIGN", p, t, f"practice squad ({kind.lower()} eligibility)", list="PracticeSquad",
                                   contract=None, eligibility=kind, accrued=accrued(p, league)))
    return moves


# ----------------------------------------------------------- rookie deals ----
def league_cap(league):
    caps = sorted(v for v in league["cap"].values() if v)
    return caps[len(caps) // 2] if caps else ce.CBA["REFERENCE_CAP"]


def plan_rookies(league, prospects):
    """Drafted players -> the slotted rookie deal by overall pick (contracts_engine.rookie_contract at the league
    cap, signed in the league year). prospects: [{player_id, team_id, overall_pick}]. A pick past 224 (a
    compensatory pick) takes pick 224's slot. A player already on his team gets CONTRACT, else SIGN to the
    roster."""
    T = league["target"]
    cap = league_cap(league)
    moves = []
    for d in sorted(prospects, key=lambda d: d["overall_pick"]):
        if d.get("player_id") is None or d.get("team_id") is None:
            continue
        pick = min(max(1, int(d["overall_pick"])), ce.CBA["DRAFT_PICKS"])
        c = ce.rookie_contract(pick, T, cap)
        p = league["players"].get(d["player_id"]) or {}
        on_team = p.get("team_id") == d["team_id"] and p.get("status") in ("ROSTER", "PS")
        moves.append({"kind": "CONTRACT" if on_team else "SIGN", "player_id": d["player_id"],
                      "team_id": d["team_id"], "reason": f"rookie deal, pick {d['overall_pick']}",
                      "overall_pick": d["overall_pick"], "round": c["drafted_round"], "list": "Roster",
                      "contract": c})
    return moves


# --------------------------------------------------------------------- DB ----
def facility_scores(cur, season):
    """{team_id: S_facility in [0, 1]} from each team's latest report card, or {} without the table. Without it
    `free_agency_engine.offer_utility` fell back to S_org = S_contention for every team, making the NFLPA facility
    modifier inert in production. `team_report_cards.overall_score` is NUMERIC(4,3) and already holds the 0-1
    composite (`report_card_engine.facility_score`), so it is read as it stands: dividing by 100 here read every
    card as an F- (audit M-1262 F1)."""
    cur.execute("SELECT to_regclass('team_report_cards') IS NOT NULL")
    row = cur.fetchone()
    if not row or not row[0]:
        return {}
    cur.execute("""SELECT DISTINCT ON (team_id) team_id, overall_score FROM team_report_cards
                   WHERE season <= %s ORDER BY team_id, season DESC""", (season,))
    return {r[0]: (float(r[1]) if r[1] is not None else None) for r in cur.fetchall()}


CARD_GRADE_COLS = ("weight_room", "training_room", "locker_room", "food_nutrition", "team_travel",
                   "family_treatment", "head_coach", "ownership")


def facility_grades(cur, season):
    """{team_id: {category: letter grade}} from each team's latest report card, or {} without the table. The
    personality facility sensitivities (free_agency_engine.facility_sensitivity, §2.2/P5-12) need the categories,
    not only the composite: a veteran's family/travel weighting, the high-ego room penalty and the F-grade
    refusal cannot be evaluated from overall_score alone."""
    cur.execute("SELECT to_regclass('team_report_cards') IS NOT NULL")
    row = cur.fetchone()
    if not row or not row[0]:
        return {}
    cur.execute(f"""SELECT DISTINCT ON (team_id) team_id, {', '.join(CARD_GRADE_COLS)}
                    FROM team_report_cards WHERE season <= %s ORDER BY team_id, season DESC""", (season,))
    return {r[0]: dict(zip(CARD_GRADE_COLS, r[1:])) for r in cur.fetchall()}


def fetch_teams(cur, season):
    """{team_id: {team_id, abbr, wins, losses, popularity_index, direction, facility_score, facility_grades}} for
    every team with an abbreviation."""
    cur.execute("""SELECT t.id, t.abbreviation, s.wins, s.losses, s.popularity_index, g.direction
                   FROM teams t
                   LEFT JOIN team_seasons s ON s.team_id = t.id AND s.season = %s
                   LEFT JOIN gm_team_seasons g ON g.team_id = t.id AND g.season = %s
                   WHERE t.abbreviation IS NOT NULL ORDER BY t.id""", (season, season))
    out = {r[0]: {"team_id": r[0], "abbr": r[1], "wins": r[2] or 0, "losses": r[3] or 0,
                  "popularity_index": r[4], "direction": r[5]} for r in cur.fetchall()}
    scores = facility_scores(cur, season)
    grades = facility_grades(cur, season)
    for tid, team in out.items():
        team["facility_score"] = scores.get(tid)
        team["facility_grades"] = grades.get(tid)
    return out


def fetch_caps(cur, season, target):
    """{team_id: cap} for the league year: that year's team_cap_seasons row if it exists, else this season's
    (adjusted cap, else cap)."""
    cur.execute("""SELECT team_id, season, COALESCE(adjusted_cap, cap) FROM team_cap_seasons
                   WHERE season IN (%s, %s)""", (season, target))
    out = {}
    for tid, s, cap in sorted(cur.fetchall(), key=lambda r: r[1] == target):
        if cap is not None:
            out[tid] = int(cap)
    return out


def fetch_players(cur, season):
    """{player_id: player} for every player with a player_seasons row this season: team_id None when released or
    unsigned."""
    cur.execute("""SELECT ps.player_id, ps.team_id, ps.position, ps.overall_rating, ps.age, ps.dev_trait,
                          ps.years_of_experience, ps.released_week
                   FROM player_seasons ps WHERE ps.season = %s AND COALESCE(ps.position, '') <> 'DEF'""", (season,))
    out = {}
    for pid, tid, pos, ovr, age, dev, yoe, rel in cur.fetchall():
        out[pid] = {"id": pid, "team_id": tid if rel is None else None, "last_team_id": tid, "pos": pos,
                    "group": position_group(pos), "ovr": ovr, "age": age, "dev": dev, "yoe": yoe,
                    "rookie_season": season - (yoe or 0), "released": rel is not None, "released_week": rel}
    return out


def fetch_contracts(cur, season):
    """{player_id: contract row with years {calendar year: cap hit}}: the ACTIVE row, else the newest RELEASED one
    (a waived player's deal)."""
    cur.execute("""SELECT c.id, c.player_id, c.team_id, c.season, c.length, c.years_remaining, c.total_value, c.bonus,
                          c.status, c.contract_type, c.guaranteed, c.signed_season, c.signed_week,
                          c.last_restructure_season, c.drafted_round
                   FROM player_contracts c WHERE c.season = %s AND c.status IN ('ACTIVE', 'RELEASED')
                   ORDER BY (c.status = 'ACTIVE'), c.id""", (season,))
    keys = ("id", "player_id", "team_id", "season", "length", "years_remaining", "total_value", "bonus", "status",
            "contract_type", "guaranteed", "signed_season", "signed_week", "last_restructure_season", "drafted_round")
    rows = {}
    for r in cur.fetchall():
        d = dict(zip(keys, r), years={})
        rows[d["player_id"]] = d                    # ACTIVE sorts last and wins
    by_id = {d["id"]: d for d in rows.values()}
    if by_id:
        cur.execute("SELECT contract_id, year, cap_hit FROM player_contract_years WHERE contract_id = ANY(%s)",
                    (list(by_id),))
        for cid, year, hit in cur.fetchall():
            if cid in by_id:
                by_id[cid]["years"][year] = hit
    return rows


def fetch_prospects(cur, season):
    """This draft's picks (draft_season = season + 1): [{player_id, team_id, overall_pick}]."""
    cur.execute("""SELECT player_id, drafted_team_id, actual_pick FROM draft_prospects
                   WHERE draft_season = %s AND actual_pick IS NOT NULL ORDER BY actual_pick""", (season + 1,))
    return [{"player_id": r[0], "team_id": r[1], "overall_pick": r[2]} for r in cur.fetchall()]


def fetch_fits(cur, season):
    return tv.fits_from_db(cur, season)


def fetch_ir(cur, season, week=None):
    """{player_id} currently marked on IR (`injuries.is_ir = true`) for `(season, week)` (latest recorded week
    for `season` when `week` is None). Runs inside a savepoint so a minimal schema / fake cursor returns empty."""
    try:
        cur.execute("SAVEPOINT fetch_ir")
        cur.execute("SELECT to_regclass('injuries') IS NOT NULL")
        row = cur.fetchone()
        if not row or not row[0]:
            cur.execute("RELEASE SAVEPOINT fetch_ir")
            return set()
        if week is None:
            cur.execute("SELECT MAX(week) FROM injuries WHERE season = %s", (season,))
            wrow = cur.fetchone()
            week = wrow[0] if wrow else None
        if week is None:
            cur.execute("RELEASE SAVEPOINT fetch_ir")
            return set()
        cur.execute("""SELECT DISTINCT player_id FROM injuries
                       WHERE season = %s AND week = %s AND is_ir = true AND player_id IS NOT NULL""",
                    (season, week))
        out = {int(r[0]) for r in cur.fetchall() if r[0] is not None}
        cur.execute("RELEASE SAVEPOINT fetch_ir")
        return out
    except Exception:  # noqa: BLE001 - a fake cursor or DB without injuries has no IR exclusions
        try:
            cur.execute("ROLLBACK TO SAVEPOINT fetch_ir")
        except Exception:  # noqa: BLE001
            pass
        return set()


def build_league(season, target, teams, caps, players, contracts, fits, ir_ids=(), week=None):
    """The plain-dict league the plan_* functions take. Status: ROSTER (on a team with an ACTIVE contract), PS (on
    a team without one: the save's practice-squad players have no contract row), FA (no team)."""
    ir_set = set(ir_ids or ())
    out = {}
    for pid, p in players.items():
        p = dict(p)
        p["ir"] = pid in ir_set
        row = contracts.get(pid)
        if row:
            p["contract"], p["contract_start"] = contract_from_db(row)
        else:
            p["contract"], p["contract_start"] = None, None
        if p.get("team_id") is None:
            p["status"] = "FA"
            if p.get("released") and row:      # a waived player still carries his deal
                p["from_team_id"] = p.get("last_team_id") if p.get("last_team_id") is not None else row.get("team_id")
            else:
                p["contract"], p["contract_start"] = None, None
        elif row and row.get("status") == "ACTIVE":
            p["status"] = "ROSTER"
        else:
            p["status"] = "PS"
            p["contract"], p["contract_start"] = None, None
        out[pid] = p
    lg = {"season": season, "target": target, "teams": teams, "cap": caps, "players": out, "fits": fits}
    if week is not None:
        lg["week"] = week
    return lg


def fetch_league(cur, season, target=None, *, week=None):
    target = target_season(season) if target is None else target
    ir_ids = fetch_ir(cur, season, week=week) if target == season else ()
    return build_league(season, target, fetch_teams(cur, season), fetch_caps(cur, season, target),
                        fetch_players(cur, season), fetch_contracts(cur, season), fetch_fits(cur, season),
                        ir_ids=ir_ids, week=week)


def league_state_week(cur):
    """league_state's current week (the engine week: 24+ in the offseason), or None without it. A written offer and a
    trade's `league_office_runs.week` are read on the same clock, so the reporter's move window compares like with
    like. A failure rolls back to its own savepoint: on PostgreSQL a caught SQL error leaves the transaction aborted,
    and the offer insert right after it would fail."""
    try:
        cur.execute("SAVEPOINT offer_week")
        cur.execute("SELECT current_week FROM league_state WHERE id = 1")
        row = cur.fetchone()
        cur.execute("RELEASE SAVEPOINT offer_week")
    except Exception:  # noqa: BLE001 - a database without league_state stores the offer undated
        try:
            cur.execute("ROLLBACK TO SAVEPOINT offer_week")
        except Exception:  # noqa: BLE001 - no transaction (a fake cursor): nothing to roll back
            pass
        return None
    return int(row[0]) if row and row[0] is not None else None


def store_offers(cur, offers, season, seed, *, week=None):
    """INSERT each offer into contract_offers (OPEN, from_user false); sets offer["offer_id"]. The offer's `week` is
    the league's (or `week` when passed), so the REPORTER can decide whether it is recent enough to interview (P5)."""
    if week is None:
        week = league_state_week(cur)
    for o in offers:
        cur.execute("""INSERT INTO contract_offers (season, stage, wave, kind, player_id, team_id, from_user, years,
                                                    total_value, bonus, guaranteed, status, seed, week)
                       VALUES (%s, %s, %s, %s, %s, %s, false, %s, %s, %s, %s, 'OPEN', %s, %s) RETURNING id""",
                    (season, o["stage"], o.get("wave"), o["kind"], o["player_id"], o["team_id"], o["years"],
                     o["total_value"], o.get("bonus", 0), o.get("guaranteed", 0), seed, week))
        row = cur.fetchone()
        o["offer_id"] = row[0] if row else None
    return offers


def materialize_market_offers(decisions, stage, kind):
    """Turn street_market / udfa_market decisions (whose `_market` helper sets `offer_index: None`) into a
    concrete `offers` list for `store_offers` and copied decisions with non-None `offer_index` values."""
    offers, indexed = [], []
    for d in decisions or []:
        o = dict(d.get("offer") or {})
        o.setdefault("player_id", d.get("player_id"))
        o.setdefault("team_id", d.get("team_id"))
        o.setdefault("years", 1)
        o.setdefault("total_value", 0)
        o.setdefault("bonus", 0)
        o.setdefault("guaranteed", 0)
        o["stage"] = stage
        o["wave"] = None
        o["kind"] = kind
        idx = len(offers)
        offers.append(o)
        indexed.append(dict(d, offer_index=idx, offer=o))
    return offers, indexed


def _clear_unwritten_claims(cur, season, week):
    """Delete prior non-WRITTEN waiver_claims for `(season, week)` so a failed write + retry never duplicates rows."""
    try:
        cur.execute("SAVEPOINT clear_claims")
        cur.execute("SELECT to_regclass('league_office_runs') IS NOT NULL")
        row = cur.fetchone()
        if row and row[0]:
            cur.execute("""DELETE FROM waiver_claims
                           WHERE season = %s AND week = %s
                             AND NOT EXISTS (
                                 SELECT 1 FROM league_office_runs
                                 WHERE season = %s AND week = %s AND status = 'WRITTEN'
                             )""", (season, week, season, week))
        cur.execute("RELEASE SAVEPOINT clear_claims")
    except Exception:  # noqa: BLE001 - fake cursors without savepoints / league_office_runs skip cleanup
        try:
            cur.execute("ROLLBACK TO SAVEPOINT clear_claims")
        except Exception:  # noqa: BLE001
            pass


def store_claims(cur, claims, season, week):
    _clear_unwritten_claims(cur, season, week)
    for c in claims:
        cur.execute("""INSERT INTO waiver_claims (season, week, player_id, team_id, priority, awarded)
                       VALUES (%s, %s, %s, %s, %s, %s)""",
                    (season, week, c["player_id"], c["team_id"], c["priority"], c["awarded"]))


# ----------------------------------------------------------------- public ----
def resign_decisions(cur, season, seed, *, contract_inputs=None, decisions=None):
    """Re-sign stage moves for all 32 teams (CONTRACT, TAG, EXTENSION, OPTION, LET_GO). contract_inputs /
    decisions: the module docstring (default: unchanged behavior)."""
    return plan_resign(fetch_league(cur, season), seed, contract_inputs=contract_inputs, decisions=decisions)


def cpu_offers(cur, season, stage, wave, seed, *, spending=None):
    """CPU free-agent offers (run_wave's offer dicts with team and market), stored in contract_offers. spending:
    the owners' knobs per team (module docstring; None = today's constants)."""
    league = fetch_league(cur, season, target_season(season, stage=stage))
    return store_offers(cur, plan_offers(league, stage, wave, seed, spending=spending), season, seed)


def cutdown(cur, season, seed, limit=ROSTER_LIMIT):
    """RELEASE moves to bring every active roster to `limit`. Deterministic: the seed is accepted for the
    league office's uniform call shape."""
    return plan_cutdown(fetch_league(cur, season), limit)


def waivers(cur, season, week, released, seed):
    """WAIVER_CLAIM (and room-making RELEASE) moves for the released players; every claim stored in
    waiver_claims with its awarded flag."""
    league = fetch_league(cur, season, target_season(season, week), week=week)
    moves, claims = plan_waivers(league, released, seed)
    store_claims(cur, claims, season, week)
    return moves


def practice_squad(cur, season, seed, week=None, limit=None):
    """PS_DEMOTE / PS_PROMOTE / RELEASE / SIGN moves within PRACTICE_SQUAD_LIMIT (offseason unless an in-season
    week is given)."""
    target = target_season(season, week)
    if limit is None:
        limit = MAX_ACTIVE if target == season else ROSTER_LIMIT
    return plan_practice_squad(fetch_league(cur, season, target, week=week), seed, limit=limit, week=week)


def rookie_signings(cur, season):
    """Rookie-scale deals for this draft's picks."""
    league = fetch_league(cur, season)
    return plan_rookies(league, fetch_prospects(cur, season))


def street_offers(cur, season, stage, seed, *, week=None):
    """Run in-season street_market for `season` (`target=season`), store every decided offer in `contract_offers`
    with its status/utility/counter, and return `(offers, indexed_decisions)`."""
    league = fetch_league(cur, season, season, week=week)
    needs = market_needs(league)
    pool = [dict(p, accrued_seasons=p.get("accrued_seasons", p.get("yoe") or 0)) for p in free_agents(league)]
    if not pool or not any(n.get("roster_spots", 0) > 0 for n in needs.values()):
        return [], []
    decisions = street_market(pool, needs, seed)
    decisions = scale_street_decisions(decisions, pool, needs, week=week, default_cap=league_cap(league))
    offers, indexed = materialize_market_offers(decisions, stage, "FREE_AGENT")
    if offers:
        store_offers(cur, offers, season, seed, week=week)
        status_map = {"ACCEPT": "ACCEPTED", "COUNTER": "COUNTERED", "REJECT": "REJECTED"}
        for d in indexed:
            o = offers[d["offer_index"]]
            oid = o.get("offer_id")
            st = status_map.get(d.get("status"))
            if oid is None or st is None:
                continue
            counter = json.dumps(d["counter"]) if d.get("status") == "COUNTER" and d.get("counter") is not None else None
            cur.execute("""UPDATE contract_offers
                           SET status = %s,
                               utility = COALESCE(%s, utility),
                               counter = COALESCE(%s::jsonb, counter)
                           WHERE id = %s""",
                        (st, d.get("utility"), counter, oid))
    return offers, indexed
