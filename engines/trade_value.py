"""
Trade value model (docs/done/team_management/03_GM_AGENTS_PLAN.md §2.3, Phase 3; PROJECT_SPEC §2.17).

Everything is in dollars of surplus, so players and picks compare directly. Pure: the fits take rows, the values
take dicts; read_* gather the rows from the DB (read-only) and the fits are recomputed every run.

  W(ovr, group)   market worth: ln(dollars) = a_group + b (ovr - 75), from this season's ACTIVE SCAN contracts of
                  players with 4+ years' experience (no rookie deals); dollars = APY (total_value / length) / the
                  cap in the season he signed (season - (length - years_remaining)) x this season's cap
                  (cap_adjust, engines/cap_history.cap_in), so prices keep up with the cap. A group with < 15 rows
                  uses the league intercept. x MARKET_PREMIUM: replacing a player costs more than the average deal.
  aging           mean same-player OVR change 2035 -> 2036 by age band and group, shrunk toward a generic curve;
                  dev trait adds +1/+2/+2 a year up to age 26 (Star / Superstar / X-Factor).
  player value    V_T = sum_y d_T[y] (W(ovr_y) u_T - cap_hit_y) through the contract's last season (projected
                  re-signing years count and are flagged); u_T 1.0 starter, 1 + 0.5 need share for a needed slot,
                  0.3 backup, x position_bias; youth_bias scales the worth term by 1 - 0.05 youth_bias (age - 28).
  pick value      expected OVR and rookie cap hit by overall pick from the 2036 draft, smoothed and monotone;
                  V = sum_k<4 d[k] (E[W(ovr_k)] u_k - ROOKIE_COST_WEIGHT hit_k) x pick_affinity x direction
                  (REBUILD 1.2, CONTEND 0.8). Calibration (JR reviews --report): Madden's rookie scale is so steep
                  that pure surplus would make the first picks the least valuable, so E[W] carries the outcome
                  spread (upside), u_k is the chance the pick starts, and rookie cost is weighted 0.25.

  drift           new deals' APY / cap in the signing season, by group and season (drift_rows, --drift).

  python3 -m engines.trade_value --report [--season S]
  python3 -m engines.trade_value --drift [--season S]
"""
import argparse
import math
import os
import statistics

from engines.cap_history import cap_in, league_caps
from engines.contracts_engine import CBA, minimum_salary

DISCOUNTS = {"CONTEND": (1.0, 0.55, 0.35, 0.25, 0.2), "RETOOL": (0.8, 0.75, 0.6, 0.5, 0.4),
             "REBUILD": (0.35, 0.8, 0.9, 0.9, 0.85)}
HORIZON = 5
SELLER_THIS_YEAR = 0.15               # a losing / rebuilding team in season: this year's games matter little
MIN_GROUP_ROWS = 15
OVR_PIVOT = 75
MARKET_PREMIUM = 1.20                 # JR, 2026-11-02 (CAP_RELATIVE_CONTRACTS_PLAN D2; 1.3 on the old cap-hit fit)
FALLBACK_W75 = 3_900_000              # fit_market with no rows: W(75), premium included ($3M x the old 1.3)
MINIMUM_ONLY_GROUPS = frozenset(("LS",))  # specialist positions priced flat at minimum_salary outside pooled fit_market
STARTER_U, BACKUP_U, NEED_U = 1.0, 0.3, 0.5
ROTATION_U = 0.65                     # the first player past a group's starter slots plays real snaps
YOUTH_PIVOT_AGE = 28
YOUTH_CLAMP = (0.7, 1.3)
DEV_BONUS = {"Star": 1, "Superstar": 2, "Superstar X-Factor": 2}
# Dev trait premium on worth (JR, 2026-10-20: "no way the Panthers trade their Superstar X-Factor 87 for an 80 Star").
# The owning team knows its player best and feels the full premium; other teams see the trait but discount the
# premium (DEV_VISIBILITY of it), so a team values its own Superstars above what the market offers. Hidden (a
# rookie whose trait isn't revealed yet) and blank count as Normal.
DEV_PREMIUM = {"Normal": 1.0, "Star": 1.1, "Superstar": 1.25, "Superstar X-Factor": 1.5}
DEV_VISIBILITY = 0.6
DEV_MAX_AGE = 26
AGE_BANDS = ((0, 23), (24, 26), (27, 29), (30, 31), (32, 33), (34, 99))
GENERIC_AGING = (1.5, 0.5, -0.3, -1.2, -2.2, -3.0)    # OVR a year by band, the prior the fit shrinks toward
AGING_SHRINK = 20                                       # pseudo-observations of the generic curve
# picks
DRAFT_PICKS = 256
COMP_DECAY = 0.015                                      # §2.3: V_comp(r, s) = V(r, 32) * e^-COMP_DECAY*s
PICK_YEARS = 4                                          # rookie deals are 4 years (2036 rookies: 177 of 188)
ROOKIE_ESCALATOR = 1.05                                 # rookie cap hits rise ~5% a year
ROOKIE_GROWTH = (2.5, 1.5, 1.5)                         # OVR a year in years 1-3: the 2036 OVR-by-experience table
                                                        # (67.8, 72.9, 75.1, 78.4) halved for survivor bias
PICK_SIGMA = (5.0, 1.5)                                 # outcome spread: sigma_k = 5 + 1.5 k OVR
STARTER_LINE, STARTER_SPREAD = 74.0, 4.0                # P(start) = Phi((ovr - 74)/4)
ROOKIE_COST_WEIGHT = 0.25
PICK_DIRECTION = {"REBUILD": 1.2, "CONTEND": 0.8}
SMOOTH_WINDOW = 4
# The stored prior draft class behind the pick curve fallback (M-4705 F1; audit brief ART-0009). It is the 2029
# class of the tuning base `madden_tune_audit_dd7a11a_base` (232 picks with `actual_pick`) run through
# fit_pick_curve, so it is the same shape the product fits when a real class exists. OVR is each rookie's season
# OVR (piecewise segments: overall pick, OVR) and the hit is his year-1 cap hit as a SHARE of that season's cap
# (anchors: overall pick, cap share), so the curve scales to any league's cap — the 2026 cap is about 0.85 of
# 2029's. It is used only while no draft class in the database has `actual_pick` rows yet: tuning databases
# (unchanged) and a live/fresh league before its first draft, the fresh canonical franchise's first live offseason
# (JR decision 2026-12-16, T-32). Once any actual_pick exists the fit uses the actual class as before, so a
# league with actual picks keeps exactly the curve it fitted before.
PRIOR_PICK_OVR = ((1, 75.09), (8, 74.54), (26, 73.81), (29, 73.56), (32, 72.96), (37, 72.78), (58, 72.22),
                  (59, 71.78), (60, 71.67), (61, 70.56), (62, 69.79), (75, 69.53), (104, 68.81), (124, 68.67),
                  (125, 67.56), (126, 67.11), (127, 67.08), (147, 67.0), (148, 66.78), (149, 66.61), (196, 66.33),
                  (197, 65.61), (199, 65.22), (200, 64.8), (224, 64.56), (227, 63.67), (228, 63.24), (230, 62.71),
                  (231, 62.0), (232, 61.78), (235, 61.0))
PRIOR_PICK_HIT_SHARE = ((1, 0.036751), (8, 0.030928), (16, 0.023579), (24, 0.018220), (32, 0.012996),
                        (48, 0.009389), (64, 0.006336), (80, 0.005214), (96, 0.004551), (112, 0.004192),
                        (128, 0.003911), (160, 0.003683), (192, 0.003628), (224, 0.003604), (256, 0.003581))


# -------------------------------------------------------------------- fits ----
def cap_adjust(rows, caps, season):
    """rows: [(group, ovr, total_value, length, years_remaining)] -> [(group, ovr, dollars)]: APY = total_value /
    length, signed in season - (length - years_remaining), dollars = APY x cap_in(season) / cap_in(signed). Drops
    rows with no length, no value, or length < years_remaining."""
    now = cap_in(season, caps)
    at = {}
    out = []
    for g, o, total, length, rem in rows:
        if not length or length <= 0 or not total or total <= 0 or rem is None or length < rem:
            continue
        signed = season - (length - rem)
        if signed not in at:
            at[signed] = cap_in(signed, caps)
        out.append((g, o, total / length * now / at[signed]))
    return out


def fit_market(rows):
    """rows: [(group, ovr, dollars)] (cap_adjust's output for the DB fit) -> {"b", "a_league", "a": {group: a}, "n": {group: rows}}. One slope, group
    intercepts (within-group regression); groups under MIN_GROUP_ROWS use the league intercept. Groups in
    MINIMUM_ONLY_GROUPS (LS) are excluded so they do not shift the pooled market slope or intercept."""
    rows = [(g, o, h) for g, o, h in rows
            if g and g not in MINIMUM_ONLY_GROUPS and o is not None and h and h > 0]
    if len(rows) < 2:                       # no data: a stub with W(75) = FALLBACK_W75 whatever the premium
        return {"b": 0.09, "a_league": math.log(FALLBACK_W75 / MARKET_PREMIUM), "a": {}, "n": {}}
    by = {}
    for g, o, h in rows:
        by.setdefault(g, []).append((o - OVR_PIVOT, math.log(h)))
    num = den = 0.0
    for pts in by.values():
        mx = sum(x for x, _ in pts) / len(pts)
        my = sum(y for _, y in pts) / len(pts)
        num += sum((x - mx) * (y - my) for x, y in pts)
        den += sum((x - mx) ** 2 for x, _ in pts)
    b = num / den if den else 0.09
    allx = [x for pts in by.values() for x, _ in pts]
    ally = [y for pts in by.values() for _, y in pts]
    a_league = sum(ally) / len(ally) - b * sum(allx) / len(allx)
    a = {}
    for g, pts in by.items():
        if len(pts) >= MIN_GROUP_ROWS:
            a[g] = sum(y for _, y in pts) / len(pts) - b * sum(x for x, _ in pts) / len(pts)
    return {"b": b, "a_league": a_league, "a": a, "n": {g: len(p) for g, p in by.items()}}


def worth(ovr, group, market, *, accrued=None, accrued_seasons=None, cap=None):
    """W(ovr, group): market worth in dollars for a season (x MARKET_PREMIUM). Groups in MINIMUM_ONLY_GROUPS (LS)
    are priced flat at minimum_salary(accrued, cap) with no premium and no OVR slope."""
    if group in MINIMUM_ONLY_GROUPS:
        use_cap = cap if cap is not None else (market or {}).get("cap")
        acc = accrued if accrued is not None else accrued_seasons
        return float(minimum_salary(0 if acc is None else acc, use_cap))
    a = market["a"].get(group, market["a_league"])
    return MARKET_PREMIUM * math.exp(a + market["b"] * ((ovr or 0) - OVR_PIVOT))


def age_band(age):
    for i, (lo, hi) in enumerate(AGE_BANDS):
        if lo <= (age or 0) <= hi:
            return i
    return len(AGE_BANDS) - 1


def fit_aging(pairs, shrink=AGING_SHRINK):
    """pairs: [(group, age_before, ovr_before, ovr_after)] -> {"generic": [...], group: [delta by band]}: each
    cell's mean shrunk toward the league band mean, itself shrunk toward GENERIC_AGING."""
    cells, league = {}, {}
    for g, age, o0, o1 in pairs:
        if o0 is None or o1 is None or age is None:
            continue
        band = age_band(age)
        cells.setdefault((g, band), []).append(o1 - o0)
        league.setdefault(band, []).append(o1 - o0)

    def shrunk(vals, prior):
        n = len(vals)
        return (sum(vals) + shrink * prior) / (n + shrink)

    generic = [shrunk(league.get(i, []), GENERIC_AGING[i]) for i in range(len(AGE_BANDS))]
    out = {"generic": generic}
    for g in {g for g, _ in cells}:
        out[g] = [shrunk(cells.get((g, i), []), generic[i]) for i in range(len(AGE_BANDS))]
    return out


def ovr_path(ovr, age, group, dev, aging, years=HORIZON):
    """Projected OVR for this season and the next years-1: aging by band, plus the dev bonus up to age 26."""
    curve = aging.get(group, aging["generic"])
    bonus = DEV_BONUS.get(dev or "Normal", 0)
    out, o, a = [], float(ovr or 0), age or 27
    for k in range(years):
        out.append(o)
        o += curve[age_band(a)] + (bonus if a <= DEV_MAX_AGE else 0)
        a += 1
    return out


def _smooth_monotone(values, increasing=False):
    """Centered moving average (window +-SMOOTH_WINDOW) then pool-adjacent-violators to a non-increasing (or
    non-decreasing) sequence."""
    n = len(values)
    sm = []
    for i in range(n):
        win = [v for v in values[max(0, i - SMOOTH_WINDOW): i + SMOOTH_WINDOW + 1] if v is not None]
        sm.append(sum(win) / len(win) if win else None)
    known = [(i, v) for i, v in enumerate(sm) if v is not None]
    if not known:
        return [0.0] * n
    filled = []
    for i in range(n):                       # nearest known value for any gap
        filled.append(min(known, key=lambda kv: abs(kv[0] - i))[1] if sm[i] is None else sm[i])
    sign = 1 if increasing else -1
    blocks = []                              # [sum, count]
    for v in filled:
        blocks.append([sign * v, 1])
        while len(blocks) > 1 and blocks[-2][0] / blocks[-2][1] > blocks[-1][0] / blocks[-1][1]:
            s, c = blocks.pop()
            blocks[-1][0] += s
            blocks[-1][1] += c
    out = []
    for s, c in blocks:
        out += [sign * s / c] * c
    return out


def _phi(z):
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def fit_pick_curve(draft_rows, market, picks=DRAFT_PICKS):
    """draft_rows: [(overall_pick, ovr, rookie_cap_hit_year1)] (ovr = the rookie's roster OVR, else the scouted
    one; hit may be None) -> {"ovr": [...], "hit": [...], "value": [...]} indexed pick-1, smoothed and monotone
    (OVR and hit non-increasing; the neutral value too). value = a RETOOL team's pick value, u from P(start)."""
    ovr = [None] * picks
    hit = [None] * picks
    for pick, o, h in draft_rows:
        if pick and 1 <= pick <= picks:
            if o is not None:
                ovr[pick - 1] = o if ovr[pick - 1] is None else (ovr[pick - 1] + o) / 2
            if h:
                hit[pick - 1] = h
    ovr_s = _smooth_monotone(ovr)
    hit_s = _smooth_monotone(hit)
    curve = {"ovr": ovr_s, "hit": hit_s}
    raw = [neutral_pick_value(i + 1, curve, market) for i in range(picks)]
    curve["value"] = _smooth_monotone(raw)
    return curve


def _piecewise(anchors, picks=DRAFT_PICKS):
    """Linear interpolation of [(overall_pick, value)] across picks 1..picks, flat before the first and after the
    last anchor."""
    out = []
    for x in range(1, picks + 1):
        lo = anchors[0]
        for a in anchors:
            if a[0] <= x:
                lo = a
            else:
                break
        hi = next((a for a in anchors if a[0] >= x), anchors[-1])
        t = 0.0 if hi[0] == lo[0] else (x - lo[0]) / (hi[0] - lo[0])
        out.append(lo[1] + (hi[1] - lo[1]) * t)
    return out


def _steps(anchors, picks=DRAFT_PICKS):
    """Step function of [(from_overall_pick, value)]: the value holds until the next segment starts."""
    out, v, i = [], anchors[0][1], 0
    for x in range(1, picks + 1):
        while i + 1 < len(anchors) and anchors[i + 1][0] <= x:
            i += 1
            v = anchors[i][1]
        out.append(v)
    return out


def prior_pick_curve(market, cap):
    """The stored prior pick curve (PRIOR_PICK_OVR / PRIOR_PICK_HIT_SHARE): what a pick of each overall slot is
    worth when the database has no draft class with actual picks, so the fit cannot learn one (M-4705 F1). `cap` is
    this season's league cap, which turns the stored hit share into dollars; `market` prices the pick as usual. The
    anchors are already non-increasing (they are the fitted 2029 curve), so the value is the only term that needs
    the fit's smoothing."""
    curve = {"ovr": _steps(PRIOR_PICK_OVR), "hit": [s * cap for s in _piecewise(PRIOR_PICK_HIT_SHARE)]}
    curve["value"] = _smooth_monotone([neutral_pick_value(i + 1, curve, market) for i in range(DRAFT_PICKS)])
    return curve


def pick_years(pick, curve, market, discounts, offset=0):
    """Per-year (worth term, cost term, discount) for a pick: E[W] with the outcome spread, x P(start)."""
    i = min(max(pick, 1), len(curve["ovr"])) - 1
    b = market["b"]
    out, o = [], curve["ovr"][i]
    for k in range(PICK_YEARS):
        sigma = PICK_SIGMA[0] + PICK_SIGMA[1] * k
        u = BACKUP_U + (STARTER_U - BACKUP_U) * _phi((o - STARTER_LINE) / STARTER_SPREAD)
        w = worth(o, None, market) * math.exp(b * b * sigma * sigma / 2) * u
        cost = curve["hit"][i] * ROOKIE_ESCALATOR ** k
        d = discounts[min(k + offset, len(discounts) - 1)]
        out.append((w, cost, d))
        if k < len(ROOKIE_GROWTH):
            o += ROOKIE_GROWTH[k]
    return out


def neutral_pick_value(pick, curve, market, offset=0):
    return sum(d * (w - ROOKIE_COST_WEIGHT * c) for w, c, d in pick_years(pick, curve, market, DISCOUNTS["RETOOL"],
                                                                           offset))


# ----------------------------------------------------------------- values ----
def tradeable(p, injured=(), acquired=(), season=None, rookie_year=False):
    """(ok, reason). Out: no group (the DEF row), no active contract, a contract that ends before `season` (an
    offseason trade: he's a free agent), a no-trade clause (C6), injured (C7: any injured player), acquired by
    trade this season (no flipping), and with rookie_year (an in-season trade) a player in his rookie season
    (years_of_experience 0; JR, 2026-10-20: teams essentially never trade a player in his rookie year)."""
    if not p.get("group"):
        return False, "no position group"
    if p.get("open_negotiation"):
        # A live Madden contract negotiation on another team (or any open talk left by a trade): Madden finishes it
        # on the advance and reverts Player.TeamIndex (M-4932). Not offered, accepted, or planned in a trade.
        return False, "open contract negotiation"
    c = p.get("contract")
    if not c:
        return False, "no active contract"
    if season is not None and c.get("end_season") is not None and c["end_season"] < season:
        return False, "contract expired"
    if c.get("no_trade_clause"):
        return False, "no-trade clause"
    if p["id"] in injured:
        return False, "injured"
    if p["id"] in acquired:
        return False, "acquired by trade this season"
    if rookie_year and p.get("yoe") == 0:
        return False, "rookie season"
    return True, None


def utility(p, ctx):
    """u_T(group): 1 + 0.5 x need share if he'd start in a slot T needs, 1.0 if he'd start, 0.65 as the group's
    rotation player (the first past the starter slots), 0.3 as a deeper backup; x position_bias. A team's own
    Superstar or X-Factor is never valued below rotation. ctx: {team_id, starter_ids, rotation_ids, lines {group:
    weakest starter OVR or None}, rotation_lines {group: first depth player's OVR or None}, needs, position_bias}."""
    g = p["group"]
    ovr = p.get("ovr") or 0
    if p.get("team_id") == ctx.get("team_id"):
        starts = p["id"] in ctx.get("starter_ids", ())
        rotates = p["id"] in ctx.get("rotation_ids", ()) or p.get("dev") in ("Superstar", "Superstar X-Factor")
    else:
        line = ctx.get("lines", {}).get(g)
        starts = line is None or ovr > line
        rline = ctx.get("rotation_lines", {}).get(g)
        rotates = rline is None or ovr > rline
    if starts:
        needs = ctx.get("needs") or []
        total = sum(n["score"] for n in needs)
        score = next((n["score"] for n in needs if n["group"] == g), 0)
        u = STARTER_U + (NEED_U * score / total if total and score else 0.0)
    elif rotates:
        u = ROTATION_U
    else:
        u = BACKUP_U
    return u * (ctx.get("position_bias") or {}).get(g, 1.0)


def dev_premium(p, own):
    """The dev trait's premium on worth: full for the owning team, DEV_VISIBILITY of it for everyone else (and the
    neutral league value)."""
    prem = DEV_PREMIUM.get(p.get("dev") or "Normal", 1.0)
    return prem if own else 1 + DEV_VISIBILITY * (prem - 1)


def youth_mult(age, youth_bias):
    m = 1 - 0.05 * (youth_bias or 0) * ((age or YOUTH_PIVOT_AGE) - YOUTH_PIVOT_AGE)
    return min(YOUTH_CLAMP[1], max(YOUTH_CLAMP[0], m))


def player_value(p, ctx, fits, season):
    """V_T in dollars and its parts. p: {id, team_id, group, ovr, age, dev, contract: {end_season, years: {year:
    (cap_hit, projected)}}}. ctx: utility()'s ctx + {direction, youth_bias}; ctx None = the neutral league value
    (RETOOL, u 1, no biases). Returns {value, u, years: [(year, worth, cap_hit, projected, discount)],
    projected: bool}."""
    neutral = ctx is None
    d = DISCOUNTS["RETOOL" if neutral else (ctx.get("direction") or "RETOOL")]
    if not neutral and ctx.get("selling"):
        d = (SELLER_THIS_YEAR,) + tuple(d[1:])
    u = 1.0 if neutral else utility(p, ctx)
    ym = 1.0 if neutral else youth_mult(p.get("age"), ctx.get("youth_bias"))
    ym *= dev_premium(p, own=not neutral and p.get("team_id") == ctx.get("team_id"))
    c = p.get("contract") or {}
    end = c.get("end_season", season)
    path = ovr_path(p.get("ovr"), p.get("age"), p["group"], p.get("dev"), fits["aging"])
    acc_base = (p["accrued"] if p.get("accrued") is not None
                else p["accrued_seasons"] if p.get("accrued_seasons") is not None
                else (p.get("yoe") or 0))
    use_cap = (ctx or {}).get("cap") or (fits.get("market") or {}).get("cap")
    total, rows, proj = 0.0, [], False
    for y in range(HORIZON):
        year = season + y
        if year > end:
            break                                            # he re-signs at market: no surplus after the deal
        hit, projected = (c.get("years") or {}).get(year, (0, False))
        w = worth(path[y], p["group"], fits["market"], accrued=acc_base + y, cap=use_cap) * u * ym
        total += d[y] * (w - (hit or 0))
        rows.append((year, round(w), hit or 0, bool(projected), d[y]))
        proj = proj or bool(projected)
    return {"value": round(total), "u": round(u, 3), "years": rows, "projected": proj}


def league_value(p, fits, season):
    return player_value(p, None, fits, season)["value"]


def projected_slot(team_id, ctx_ranks):
    """Next draft's slot (1-32) from the league's proj_wins ranks: {team_id: slot}; unknown = 16."""
    return (ctx_ranks or {}).get(team_id, 16)


def comp_slot_of(pick):
    """The compensatory slot index (1..N) of a pick, or None for a standard pick. A comp pick is recognized by an
    explicit `comp_slot`, a non-empty `pick_suffix` (its digits, defaulting to 1 when it has none), or a
    `slot_in_round`; `round` is the awarded round (3-7). Standard picks carry none of these."""
    for key in ("comp_slot", "slot_in_round"):
        v = pick.get(key)
        if v:
            # an overall slot in the round runs 33..64 for a 32-team league; a comp slot is 1..N after the 32
            # standard picks, so `V(r, 32) * exp(-0.015 * s)` is indexed from 1, not from the raw overall slot.
            n = int(v)
            return max(1, n - 32 if n > 32 else n)
    suffix = pick.get("pick_suffix")
    if suffix:
        digits = "".join(c for c in str(suffix) if c.isdigit())
        return max(1, int(digits)) if digits else 1
    return None


def pick_value(pick, ctx, fits, season):
    """A draft pick's value to team T. pick: {draft_season, round, original_team_id} for a standard pick; a
    compensatory pick also carries one of `pick_suffix` (non-empty), `comp_slot` or `slot_in_round` (see
    comp_slot_of). ctx: {direction, pick_affinity, slots {team_id: 1-32}} or None (neutral). Next year's pick
    uses the original team's projected slot; later drafts use the middle of the round with one more year of
    discount per year out. A comp pick in round r slot s values at the round's last standard pick (overall
    r*32) decayed e^-COMP_DECAY*s (§2.3), so it never exceeds that pick and decays with the slot."""
    out = pick["draft_season"] - season - 1
    direction = (ctx or {}).get("direction") or "RETOOL"
    d = DISCOUNTS["RETOOL" if ctx is None else direction]
    comp = comp_slot_of(pick)
    if comp:
        overall = pick["round"] * 32              # the round's last standard pick
        v = sum(dk * (w - ROOKIE_COST_WEIGHT * c)
                for w, c, dk in pick_years(overall, fits["pick"], fits["market"], d, out))
        v *= math.exp(-COMP_DECAY * comp)
    else:
        slot = projected_slot(pick["original_team_id"], (ctx or {}).get("slots")) if out == 0 else 16
        overall = (pick["round"] - 1) * 32 + slot
        v = sum(dk * (w - ROOKIE_COST_WEIGHT * c)
                for w, c, dk in pick_years(overall, fits["pick"], fits["market"], d, out))
    if ctx is not None:
        v *= (ctx.get("pick_affinity") or 1.0) * PICK_DIRECTION.get(direction, 1.0)
    return round(v)


# --------------------------------------------------------------------- DB ----
def read_fit_rows(cur, season, caps=None):
    """Rows for the three fits (read-only): market [(group, ovr, dollars)] on the cap-share basis (cap_adjust), aging
    pairs, draft rows. caps: league_caps(cur) when None."""
    from engines.gm_direction import position_group
    caps = league_caps(cur) if caps is None else caps
    cur.execute("""SELECT ps.position, ps.overall_rating, c.total_value, c.length, c.years_remaining
                   FROM player_contracts c
                   JOIN player_contract_years y ON y.contract_id = c.id AND y.year = c.season
                   JOIN player_seasons ps ON ps.player_id = c.player_id AND ps.season = c.season
                   WHERE c.season = %s AND c.status = 'ACTIVE' AND c.source = 'SCAN'
                     AND ps.years_of_experience >= 4 AND NOT y.projected""", (season,))
    market = cap_adjust([(position_group(pos), o, tv, ln, rem) for pos, o, tv, ln, rem in cur.fetchall()], caps,
                        season)
    cur.execute("""SELECT b.position, b.age, b.overall_rating, a.overall_rating
                   FROM player_seasons a JOIN player_seasons b ON b.player_id = a.player_id AND b.season = a.season - 1
                   WHERE a.season = %s""", (season,))
    aging = [(position_group(pos), age, o0, o1) for pos, age, o0, o1 in cur.fetchall()]
    cur.execute("""SELECT d.actual_pick, COALESCE(ps.overall_rating, d.ovr),
                          (SELECT y.cap_hit FROM player_contracts c JOIN player_contract_years y ON y.contract_id = c.id
                           WHERE c.player_id = d.player_id AND c.status = 'ACTIVE' AND y.year = d.draft_season
                           ORDER BY c.id DESC LIMIT 1)
                   FROM draft_prospects d
                   LEFT JOIN player_seasons ps ON ps.player_id = d.player_id AND ps.season = d.draft_season
                   WHERE d.draft_season = (SELECT max(draft_season) FROM draft_prospects
                                           WHERE draft_season <= %s AND actual_pick IS NOT NULL)
                     AND d.actual_pick IS NOT NULL""", (season,))
    draft = cur.fetchall()
    return market, aging, draft


def build_fits(market_rows, aging_pairs, draft_rows, prior=False, cap=None):
    """`prior=True` (only when `draft_rows` is empty) fits the stored prior pick curve instead of the all-zero one
    a new league's first offseason would get (M-4705 F1); `cap` is this season's league cap."""
    market = fit_market(market_rows)
    pick = fit_pick_curve(draft_rows, market)
    if prior and not draft_rows:
        pick = prior_pick_curve(market, cap_in(0, {}) if cap is None else cap)
    return {"market": market, "aging": fit_aging(aging_pairs), "pick": pick}


def _has_actual_pick_history(cur):
    """True when any `draft_prospects` row in the database carries `actual_pick` (read-only). Fails closed: an
    unreadable check counts as history present, keeping the parent curve rather than guessing (M-4705 F1, T-32)."""
    try:
        cur.execute("SELECT EXISTS (SELECT 1 FROM draft_prospects WHERE actual_pick IS NOT NULL)")
        row = cur.fetchone()
        return row is None or bool(row[0])
    except Exception:                     # noqa: BLE001 - an unreadable guard stays on the parent curve
        return True


def _prior_curve_wanted(cur, draft_rows):
    """The stored prior pick curve applies only while no draft class has actual_pick rows yet (M-4705 F1, T-32):
    the first live offseason of a fresh franchise has no draft history, so a flat zero curve would repeat the
    40-44 vs 45-84 trade-volume collapse. Tuning databases keep their exact previous rule: prior whenever no
    class in the fitted rows has actual picks (JR's Q2 ratification of tuning-only predates T-32). Live/fresh
    databases use it only when the database has no `actual_pick` history at all; once any actual_pick exists the
    fit uses the actual class as before. The tuning check is gm_trade_engine's own `is_tuning_cur`, imported here
    to keep trade_value below it."""
    if draft_rows:
        return False
    try:
        from engines.gm_trade_engine import is_tuning_cur
        if is_tuning_cur(cur):
            return True
    except Exception:                     # noqa: BLE001 - an unreadable gate falls through to the live guard
        pass
    return not _has_actual_pick_history(cur)


def fits_from_db(cur, season, prior=None):
    """The three fits from the DB. fits["market"] also carries "cap" (this season's league cap) and "basis"
    ("apy_cap_share"); hand-built markets have neither and nothing requires them. `prior=None` decides the pick
    curve fallback from the database itself (`_prior_curve_wanted`); True/False forces it (tests)."""
    caps = league_caps(cur)
    rows = read_fit_rows(cur, season, caps)
    cap = cap_in(season, caps)
    if prior is None:
        prior = _prior_curve_wanted(cur, rows[2])
    fits = build_fits(*rows, prior=prior, cap=cap)
    fits["market"]["cap"] = cap
    fits["market"]["basis"] = "apy_cap_share"
    return fits


def _percentile(values, q):
    """Linear-interpolated percentile of a non-empty list (as SQL percentile_cont)."""
    v = sorted(values)
    pos = (len(v) - 1) * q
    lo = math.floor(pos)
    hi = min(lo + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (pos - lo)


def _share_summary(season, group, shares):
    return {"season": season, "group": group, "n": len(shares), "median_share": statistics.median(shares),
            "p75_share": _percentile(shares, 0.75)}


def new_deal_shares(cur, through_season, caps):
    """[(season, group, share)] for new veteran deals (read-only): ACTIVE or SUPERSEDED contracts signed in their scan
    season (length = years_remaining), players with 4+ years, either source; one deal per player and season (the
    latest row: a re-scan supersedes the old rows and inserts the same deal again). share = APY / cap_in(season)."""
    from engines.gm_direction import position_group
    cur.execute("""SELECT DISTINCT ON (c.season, c.player_id) c.season, ps.position, c.total_value, c.length
                   FROM player_contracts c
                   JOIN player_seasons ps ON ps.player_id = c.player_id AND ps.season = c.season
                   WHERE c.season <= %s AND c.status IN ('ACTIVE', 'SUPERSEDED')
                     AND c.length = c.years_remaining AND c.length > 0 AND c.total_value > 0
                     AND ps.years_of_experience >= 4
                   ORDER BY c.season, c.player_id, c.id DESC""", (through_season,))
    out = []
    for season, pos, total, length in cur.fetchall():
        g = position_group(pos)
        if g and length and total:
            out.append((season, g, total / length / cap_in(season, caps)))
    return out


def drift_rows(cur, through_season, caps=None):
    """New deals by season (read-only): one dict per (season, group) {season, group, n, median_share, p75_share},
    share = (total_value / length) / cap_in(season, caps). Sorted by season, then group."""
    caps = league_caps(cur) if caps is None else caps
    by = {}
    for season, g, share in new_deal_shares(cur, through_season, caps):
        by.setdefault((season, g), []).append(share)
    return [_share_summary(s, g, v) for (s, g), v in sorted(by.items())]


def drift_report(cur, season, log=print):
    """A groups x seasons table of new deals' median APY / cap with the count, the league row first."""
    caps = league_caps(cur)
    deals = new_deal_shares(cur, season, caps)
    if not deals:
        log(f"No new veteran deals through {season}.")
        return []
    by = {}
    for s, g, share in deals:
        by.setdefault((s, g), []).append(share)
        by.setdefault((s, "LEAGUE"), []).append(share)
    seasons = sorted({s for s, _, _ in deals})
    groups = ["LEAGUE"] + sorted({g for _, g, _ in deals})
    log(f"New veteran deals (4+ years): APY / league cap in the signing season, median % (n). "
        f"{_caps_known(caps)}")
    log(f"  {'group':6}" + "".join(f"{s:>14}" for s in seasons))
    for g in groups:
        cells = []
        for s in seasons:
            v = by.get((s, g))
            cells.append(f"{statistics.median(v) * 100:.2f}% ({len(v)})" if v else "-")
        log(f"  {g:6}" + "".join(f"{c:>14}" for c in cells))
    return drift_rows(cur, season, caps)


def _caps_known(caps):
    growth = f"+{CBA['CAP_GROWTH']['mean'] * 100:.1f}%/yr"
    if not caps:
        return f"No caps known: every season uses the reference cap ${CBA['REFERENCE_CAP'] / 1e6:.1f}M."
    return (f"Caps known: {', '.join(str(s) for s in sorted(caps))}; other seasons estimated at {growth} from the "
            f"nearest known one.")


def basis_line(season, caps):
    """The report's first line: the market basis, this season's cap and which caps are known or estimated."""
    cap = cap_in(season, caps)
    growth = f"+{CBA['CAP_GROWTH']['mean'] * 100:.1f}%/yr"
    head = f"Market basis: APY / cap at signing, scaled to the {season} cap ${cap / 1e6:.1f}M"
    if not caps:
        return f"{head} (no caps known: the reference cap stands in for every season)"
    known = ", ".join(str(s) for s in sorted(caps))
    if season not in caps:
        return f"{head}, estimated (caps known: {known}; other seasons estimated at {growth} from the nearest known one)"
    if season == min(caps):
        return f"{head} (caps known: {known}; earlier seasons estimated at {growth})"
    return f"{head} (caps known: {known}; seasons before {min(caps)} and gaps estimated at {growth})"


def read_players(cur, season):
    """{player_id: player dict} for every rostered player with his ACTIVE contract (years with projected flags).
    practice_squad: on a team with no ACTIVE contract (the save's squad players have none; the transactions engine's
    rule, transactions_engine.fetch_league)."""
    from engines.gm_direction import position_group
    # Identity order (player_id), not value order: the dict's insertion order becomes each team's roster list, and
    # the search's roster walks (sell_deals, shaped_sell_deals, starter_slots' stable ovr sort) break ties by that
    # order, so every clone of the same content must return the same list (M-0962 F1).
    cur.execute("""SELECT ps.player_id, ps.team_id, ps.position, ps.overall_rating, ps.age, ps.dev_trait,
                          ps.years_of_experience, p.player_name, p.full_name
                   FROM player_seasons ps JOIN players p ON p.id = ps.player_id
                   WHERE ps.season = %s AND ps.released_week IS NULL AND ps.position <> 'DEF'
                     AND ps.team_id IS NOT NULL ORDER BY ps.player_id""", (season,))
    players = {}
    for pid, tid, pos, ovr, age, dev, yoe, name, full in cur.fetchall():
        players[pid] = {"id": pid, "team_id": tid, "pos": pos, "group": position_group(pos), "ovr": ovr, "age": age,
                        "dev": dev, "yoe": yoe, "name": full or name, "contract": None}
    cur.execute("""SELECT c.id, c.player_id, c.team_id, c.season, c.years_remaining, c.no_trade_clause, c.cut_penalty,
                          c.cut_savings, c.source, c.length, c.total_value, c.bonus, c.incentive
                   FROM player_contracts c WHERE c.season = %s AND c.status = 'ACTIVE'""", (season,))
    by_contract = {}
    for cid, pid, tid, s, rem, ntc, pen, sav, src, length, total, bonus, inc in cur.fetchall():
        if pid in players:
            c = {"contract_id": cid, "team_id": tid, "season": s, "years_remaining": rem,
                 "end_season": s + (rem or 1) - 1, "no_trade_clause": bool(ntc), "cut_penalty": pen,
                 "cut_savings": sav, "source": src, "length": length, "total_value": total, "bonus": bonus,
                 "incentive": inc, "years": {}}
            players[pid]["contract"] = c
            by_contract[cid] = c
    if by_contract:
        cur.execute("""SELECT contract_id, year, cap_hit, projected FROM player_contract_years
                       WHERE contract_id = ANY(%s)""", (list(by_contract),))
        for cid, year, hit, projected in cur.fetchall():
            by_contract[cid]["years"][year] = (hit, bool(projected))
    for p in players.values():
        p["practice_squad"] = p["contract"] is None
    for c in by_contract.values():               # a re-signing's projected years extend the deal
        proj = [y for y, (h, pr) in c["years"].items() if pr and h]
        if proj:
            c["end_season"] = max(c["end_season"], max(proj))
    return players


# ------------------------------------------------------------------ report ----
def report(cur, season, log=print, top=40):
    fits = fits_from_db(cur, season)
    m = fits["market"]
    log(basis_line(season, league_caps(cur)))
    log(f"Market fit: ln(dollars) = a + {m['b']:.4f} (ovr - 75); league W(75) ${worth(75, None, m) / 1e6:.2f}M, "
        f"W(85) ${worth(85, None, m) / 1e6:.2f}M, W(95) ${worth(95, None, m) / 1e6:.2f}M (x{MARKET_PREMIUM} premium)")
    for g in sorted(m["n"]):
        own = "own" if g in m["a"] else "league"
        log(f"  {g:5} n {m['n'][g]:4}  W(80) ${worth(80, g, m) / 1e6:6.2f}M  ({own} intercept)")
    log("Aging (OVR a year by band ≤23, 24-26, 27-29, 30-31, 32-33, 34+):")
    log("  generic " + " ".join(f"{v:+.2f}" for v in fits["aging"]["generic"]))
    players = read_players(cur, season)
    vals = []
    for p in players.values():
        if p["group"] and p["contract"]:
            v = player_value(p, None, fits, season)
            vals.append((v["value"], p, v))
    vals.sort(key=lambda x: -x[0])
    log(f"Top {top} players by league value V_L:")
    for v, p, d in vals[:top]:
        c = p["contract"]
        log(f"  ${v / 1e6:6.2f}M  {p['name']:24} {p['pos']:4} {p['ovr']} age {p['age']} {p['dev'] or '-':8} "
            f"through {c['end_season']}{' (projected)' if d['projected'] else ''}  "
            f"hit ${(c['years'].get(season, (0, 0))[0] or 0) / 1e6:.2f}M")
    log("Pick chart (neutral, next draft):")
    curve = fits["pick"]
    for pk in (1, 2, 5, 10, 16, 24, 32, 48, 64, 96, 128, 160, 192, 224):
        log(f"  pick {pk:3}: ${curve['value'][pk - 1] / 1e6:6.2f}M  (exp OVR {curve['ovr'][pk - 1]:.1f}, "
            f"rookie hit ${curve['hit'][pk - 1] / 1e6:.2f}M)")
    for r in range(1, 8):
        seg = curve["value"][(r - 1) * 32: r * 32]
        log(f"  round {r}: avg ${sum(seg) / len(seg) / 1e6:.2f}M")
    return fits


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--drift", action="store_true", help="new deals' APY / cap by group and season (read-only)")
    ap.add_argument("--season", type=int)
    a = ap.parse_args(argv)
    import psycopg
    dsn = os.environ.get("DATABASE_URL", "host=localhost dbname=madden user=postgres password=postgres")
    with psycopg.connect(dsn) as conn:
        conn.read_only = True                  # both reports only SELECT
        cur = conn.cursor()
        cur.execute("SELECT current_season FROM league_state WHERE id = 1")
        season = a.season or cur.fetchone()[0]
        if a.drift:
            drift_report(cur, season)
        if a.report or not a.drift:
            report(cur, season)
        conn.rollback()


if __name__ == "__main__":
    main()
