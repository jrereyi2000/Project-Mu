"""Media voters (docs/done/OWNERS_SCOUTS_VOTERS_PLAN.md §2.5, D4-D5): a panel of 20 national-writer
personas casts seeded ballots for the six major awards and the All-Pro teams. No model calls.

  AWARDS, POINTS = (10, 5, 3, 2, 1), VOTER_ARCHETYPES (20 keys of newsroom/config/agent_personas.json)
  load_voters(path=None) -> [voter]            {key, traits, awards_view} from the persona file
  voter_weights(voter, award) -> {metric: w}   the award's neutral blend leaned by the voter's traits and views
  ballot(voter, cands, award, seed) -> [ids]   his top five; seed is the season
  tally(ballots) -> {award: [{id, points, first_place}]}   most points first; ties to more first-place votes
  all_pro_ballot(voter, cands_by_slot, seed) -> {slot: [ids up to the quota]}
  all_pro_tally(ballots, cands_by_slot) -> {"first": {slot: [{id, votes}]}, "second": {...}}
  store_results(cur, season, tallies, cands_by_award, ballots)   awards rows (winners) + award_ballots rows
  store_all_pro(cur, season, teams, cands_by_slot, ballots)      62 awards rows + award_ballots ('ALL_PRO:<slot>')
  compute_awards(cur, season) / compute_all_pro(cur, season)      pure ballot+tally computation, no writes
  run_awards(cur, season) / run_all_pro(cur, season)              candidates -> ballots -> tallies -> storage
  run_ballot_shadow(cur, season, scope)                          shadow only: ballots + award_ballot_shadows, never `awards`
  feature_mode(cur) -> 'off' | 'shadow' | 'active'               the switchboard's media_voters mode for the league
  decide_awards(cur, season, mode) / decide_all_pro(cur, season, mode)   the ballots' results when active, else None

Leans (review-only estimates): ANALYTICS_BELIEVER up-weights efficiency; OLD_SCHOOL wins and volume (production);
HISTORIAN adds the record-pace bonus; a view tagged AWARDS adds a lean toward winning teams. Each ballot adds seeded
noise (sha256(['ballot-v1', season, voter, award])) to every candidate's leaned score. The award_ballots table comes
from the owners/scouts/voters migration (2027_02_02, plan U6). The newsroom run (swarm_dispatcher, Week 19 All-Pro
and Week 22 awards storage) reads the `media_voters` switchboard mode through feature_mode: off (the default, and
whenever the switchboard can't be read) and shadow keep today's article path (the article's winners are parsed and
stored); active stores the panel's ballots and checks the article against them instead.

Shadow observability (P5 plan §2.3 item 1, D5 approved 2026-11-12): `run_ballot_shadow` runs the same ballots in
shadow only, outside article generation (pipeline/weekly_capture.step_media_voters at Week 19 and Week 22), writes
every voter's ballot to award_ballots and the consensus winners, their tally and the diff against the live `awards`
rows to award_ballot_shadows. It never writes `awards`: no DELETE, INSERT or UPDATE. `swarm_dispatcher` only reads
award_ballots when the feature is active, so a shadow ballot is invisible to the Draft Room, the articles and the
site. All-Pro rows carry one `award_key` per selection ('<level>:<slot>:<n>'), because a slot with quota > 1 shares
no key; `differs` is set membership in the slot's stored players (audit F1). `refresh_shadow_baselines` fills the
baseline columns on later ingests once the Week 19 article has stored `awards` (audit F5).
`compute_awards`/`compute_all_pro` are the pure half of `run_awards`/`run_all_pro`; the `awards` writes stay
in `store_results`/`store_all_pro`, behind the article path's active branch.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import random

from engines import award_candidates as ac
from newsroom.all_pro import ALL_SLOT_QUOTAS

AWARDS = ac.AWARDS
POINTS = (10, 5, 3, 2, 1)
BALLOT_VERSION = "ballot-v1"
NOISE = 0.35                     # sd of the per-candidate ballot noise, in metric z units
ALL_PRO_PREFIX = "ALL_PRO:"
AWARD_NAMES = {"MVP": "MVP", "OPOY": "OPOY", "DPOY": "DPOY", "OROY": "OROY", "DROY": "DROY", "COTY": "COTY"}
TEAM_LEVELS = ("First Team All-Pro", "Second Team All-Pro")
VOTER_ARCHETYPES = ("ESPN", "THE_ATHLETIC", "SCHEFTER", "SKIP_BAYLESS", "BARNWELL", "SANDO", "JOYNER", "ROSENTHAL",
                    "CHADIHA", "STEPHEN_A", "SIMMONS", "RAPOPORT", "SHANNON", "JJ_WATT", "COWHERD", "YATES",
                    "WINGO", "KIMES", "ORLOVSKY", "EISEN")
PERSONAS_PATH = Path(__file__).resolve().parent / "config" / "agent_personas.json"

LEAN_ANALYTICS = {"efficiency": 0.15, "production": -0.05}
LEAN_OLD_SCHOOL = {"wins": 0.15, "production": 0.05, "efficiency": -0.10}
LEAN_HISTORIAN = {"record_pace": 0.15}
LEAN_AWARDS_VIEW = {"wins": 0.05}


def load_voters(path=None, keys=VOTER_ARCHETYPES) -> list:
    data = json.loads(Path(path or PERSONAS_PATH).read_text()).get("archetypes", {})
    out = []
    for k in keys:
        a = data.get(k) or {}
        views = a.get("views") or []
        out.append({"key": k, "traits": list(a.get("traits") or []),
                    "awards_view": any("AWARDS" in (v.get("when") or []) for v in views if isinstance(v, dict))})
    return out


def voter_weights(voter, award, base=None) -> dict:
    w = dict(base if base is not None else ac.AWARD_WEIGHTS.get(award, {"production": 1.0}))
    traits = set(voter.get("traits") or [])
    leans = []
    if award != "COTY":
        if "ANALYTICS_BELIEVER" in traits:
            leans.append(LEAN_ANALYTICS)
        if "OLD_SCHOOL" in traits:
            leans.append(LEAN_OLD_SCHOOL)
        if "HISTORIAN" in traits:
            leans.append(LEAN_HISTORIAN)
    if voter.get("awards_view"):
        leans.append(LEAN_AWARDS_VIEW)
    for lean in leans:
        for k, v in lean.items():
            w[k] = max(0.0, w.get(k, 0.0) + v)
    return w


def _rng(season, voter_key, award):
    digest = hashlib.sha256(json.dumps([BALLOT_VERSION, season, voter_key, award]).encode()).hexdigest()
    return random.Random(int(digest[:16], 16))


def _scores(voter, cands, award, seed, base_weights=None, extra=None):
    w = voter_weights(voter, award, base_weights)
    total = sum(w.values()) or 1.0
    rng = _rng(seed, voter["key"], award)
    out = {}
    for c in sorted(cands, key=lambda c: c["id"]):
        s = sum(wt * c["metrics"].get(k, 0.0) for k, wt in w.items()) / total
        s += (extra(c) if extra else 0.0) + rng.gauss(0.0, NOISE)
        out[c["id"]] = s
    return out


def ballot(voter, cands, award, seed) -> list:
    """The voter's top five candidate ids for the award (fewer if fewer candidates)."""
    extra = None
    if award == "MVP":
        extra = lambda c: ac.MVP_POSITION.get(ac.position_group(c.get("position")), 0.0)
    scores = _scores(voter, cands, award, seed, extra=extra)
    return sorted(scores, key=lambda i: (-scores[i], i))[:len(POINTS)]


def tally(ballots) -> dict:
    """ballots: [{voter, award, ranking}] -> {award: [{id, points, first_place}]}, winner first (most points, then
    more first-place votes, then the lower id)."""
    acc = {}
    for b in ballots:
        per = acc.setdefault(b["award"], {})
        for place, cid in enumerate(b["ranking"][:len(POINTS)]):
            row = per.setdefault(cid, {"id": cid, "points": 0, "first_place": 0})
            row["points"] += POINTS[place]
            row["first_place"] += 1 if place == 0 else 0
    return {a: sorted(rows.values(), key=lambda r: (-r["points"], -r["first_place"], r["id"]))
            for a, rows in acc.items()}


# ------------------------------------------------------------------------------------------------ All-Pro ---

def all_pro_ballot(voter, cands_by_slot, seed) -> dict:
    """Every First-Team slot filled to its quota from that slot's candidates, leaned and noised; a player is named
    once on a ballot (at the first slot, in quota order, whose top picks include him)."""
    used, out = set(), {}
    for slot, quota in ALL_SLOT_QUOTAS.items():
        cands = cands_by_slot.get(slot) or []
        scores = _scores(voter, cands, ALL_PRO_PREFIX + slot, seed, base_weights=ac.SLOT_DEFAULT_WEIGHTS
                         if ac.SLOT_RATING_WEIGHT.get(slot, 0.1) < 0.7 else
                         {"production": 1.0 - ac.SLOT_RATING_WEIGHT[slot], "rating": ac.SLOT_RATING_WEIGHT[slot]})
        picks = [i for i in sorted(scores, key=lambda i: (-scores[i], i)) if i not in used][:quota]
        used.update(picks)
        out[slot] = picks
    return out


def all_pro_tally(ballots, cands_by_slot) -> dict:
    """ballots: [{voter, slots: {slot: [ids]}}]. Per slot, the most votes up to the quota make the First Team and the
    next up to the quota the Second Team; a player is placed once, at his best-voted slot; ties go to the higher
    base score. Slots short of voted players fill from the remaining candidates by base score (0 votes)."""
    votes = {}
    for b in ballots:
        for slot, ids in b["slots"].items():
            for i in ids:
                votes[(slot, i)] = votes.get((slot, i), 0) + 1
    base = {(slot, c["id"]): c["base_score"] for slot, cs in cands_by_slot.items() for c in cs}
    entries = sorted(votes, key=lambda e: (-votes[e], -base.get(e, 0.0), e[1], e[0]))
    first = {s: [] for s in ALL_SLOT_QUOTAS}
    second = {s: [] for s in ALL_SLOT_QUOTAS}
    placed = set()

    def place(slot, pid, n):
        if pid in placed or slot not in first:
            return
        for team in (first, second):
            if len(team[slot]) < ALL_SLOT_QUOTAS[slot]:
                team[slot].append({"id": pid, "votes": n})
                placed.add(pid)
                return

    for slot, pid in entries:
        place(slot, pid, votes[(slot, pid)])
    for slot in ALL_SLOT_QUOTAS:
        for c in sorted(cands_by_slot.get(slot) or [], key=lambda c: (-c["base_score"], c["id"])):
            if len(second[slot]) >= ALL_SLOT_QUOTAS[slot]:
                break
            place(slot, c["id"], 0)
    return {"first": first, "second": second}


# ------------------------------------------------------------------------------------------------ storage ---

def _store_ballot_rows(cur, season, rows):
    cur.executemany("""
        INSERT INTO award_ballots (season, award, voter, ranking, ballot_version)
        VALUES (%s, %s, %s, %s::jsonb, %s)
        ON CONFLICT (season, award, voter) DO UPDATE SET ranking = EXCLUDED.ranking,
            ballot_version = EXCLUDED.ballot_version, created_at = now()
    """, rows)


def store_results(cur, season, tallies, cands_by_award, ballots) -> int:
    """Replaces the season's six winners in `awards` (source default) and writes every ballot. Returns winners
    written."""
    cur.execute("DELETE FROM awards WHERE season = %s AND award_type IN ('MVP','OPOY','OROY','DPOY','DROY','COTY')",
                (season,))
    n = 0
    for award in AWARDS:
        rows = tallies.get(award) or []
        if not rows:
            continue
        win = rows[0]["id"]
        cand = next((c for c in cands_by_award.get(award) or [] if c["id"] == win), None)
        if cand is None:
            continue
        if award == "COTY":
            cur.execute("INSERT INTO awards (season, award_type, coach_id, coach_name, team_id) "
                        "VALUES (%s, 'COTY', %s, %s, %s)", (season, win, cand["name"], cand["team_id"]))
        else:
            cur.execute("INSERT INTO awards (season, award_type, player_id, player_name, team_id, position) "
                        "VALUES (%s, %s, %s, %s, %s, %s)",
                        (season, award, win, cand["name"], cand["team_id"], cand["position"]))
        n += 1
    _store_ballot_rows(cur, season, [(season, b["award"], b["voter"], json.dumps(b["ranking"]), BALLOT_VERSION)
                                     for b in ballots])
    return n


def store_all_pro(cur, season, teams, cands_by_slot, ballots) -> int:
    """Replaces the season's First and Second Team All-Pro rows (position = the slot) and writes every voter's
    ballot per slot (award 'ALL_PRO:<slot>'). Returns awards rows written."""
    names = {c["id"]: c for cs in cands_by_slot.values() for c in cs}
    cur.execute("DELETE FROM awards WHERE season = %s AND award_type IN ('First Team All-Pro', "
                "'Second Team All-Pro')", (season,))
    rows = []
    for level, team in zip(TEAM_LEVELS, (teams["first"], teams["second"])):
        for slot in ALL_SLOT_QUOTAS:
            for e in team.get(slot) or []:
                c = names.get(e["id"], {})
                rows.append((season, level, e["id"], c.get("team_id"), c.get("name"), slot))
    cur.executemany("INSERT INTO awards (season, award_type, player_id, team_id, player_name, position) "
                    "VALUES (%s, %s, %s, %s, %s, %s)", rows)
    _store_ballot_rows(cur, season, [(season, ALL_PRO_PREFIX + slot, b["voter"], json.dumps(ids), BALLOT_VERSION)
                                     for b in ballots for slot, ids in b["slots"].items()])
    return len(rows)


# --------------------------------------------------------------------------------------------- run helpers ---

def compute_awards(cur, season, voters=None) -> dict:
    """Candidates -> ballots -> tallies for the six awards, with no writes. Returns {tallies, candidates, ballots}."""
    voters = voters or load_voters()
    cands = {a: ac.candidates(cur, season, a) for a in AWARDS}
    ballots = [{"voter": v["key"], "award": a, "ranking": ballot(v, cands[a], a, season)}
               for a in AWARDS if cands[a] for v in voters]
    return {"tallies": tally(ballots), "candidates": cands, "ballots": ballots}


def compute_all_pro(cur, season, voters=None) -> dict:
    """Candidates -> ballots -> First/Second teams for All-Pro, with no writes. Returns {teams, candidates, ballots}."""
    voters = voters or load_voters()
    cands = ac.all_pro_candidates(cur, season)
    ballots = [{"voter": v["key"], "slots": all_pro_ballot(v, cands, season)} for v in voters]
    return {"teams": all_pro_tally(ballots, cands), "candidates": cands, "ballots": ballots}


def run_awards(cur, season, voters=None) -> dict:
    """Candidates -> ballots -> tallies -> storage for the six awards. Returns {tallies, candidates, ballots}."""
    res = compute_awards(cur, season, voters)
    store_results(cur, season, res["tallies"], res["candidates"], res["ballots"])
    return res


def run_all_pro(cur, season, voters=None) -> dict:
    """Candidates -> ballots -> teams -> storage for All-Pro. Returns {teams, candidates, ballots}."""
    res = compute_all_pro(cur, season, voters)
    store_all_pro(cur, season, res["teams"], res["candidates"], res["ballots"])
    return res


def results_facts(tallies, cands_by_award) -> dict:
    """The Week 22 article's facts: {award: {winner, team_id, position, points, first_place, top5: [...]}}."""
    out = {}
    for award, rows in tallies.items():
        names = {c["id"]: c for c in cands_by_award.get(award) or []}
        top = [{"name": names.get(r["id"], {}).get("name"), "points": r["points"], "first_place": r["first_place"]}
               for r in rows[:5]]
        if rows:
            w = names.get(rows[0]["id"], {})
            out[award] = {"winner": w.get("name"), "team_id": w.get("team_id"), "position": w.get("position"),
                          "points": rows[0]["points"], "first_place": rows[0]["first_place"], "top5": top}
    return out


def all_pro_facts(teams, cands_by_slot) -> dict:
    """The Week 19 article's facts: {level: {slot: [{name, team_id, votes}]}}."""
    names = {c["id"]: c for cs in cands_by_slot.values() for c in cs}
    return {level: {slot: [{"name": names.get(e["id"], {}).get("name"), "team_id": names.get(e["id"], {}).get(
        "team_id"), "votes": e["votes"]} for e in team.get(slot) or []] for slot in ALL_SLOT_QUOTAS}
            for level, team in zip(TEAM_LEVELS, (teams["first"], teams["second"]))}


# ------------------------------------------------------------------------------------------- switchboard ---
FEATURE = "media_voters"


def feature_mode(cur) -> str:
    """The switchboard's media_voters mode for this database's league (personality.features); 'off' when there is
    no league, no switchboard tables or any read error (inside a savepoint, so the caller's transaction survives)."""
    try:
        cur.execute("SAVEPOINT media_voters_mode")
    except Exception:  # noqa: BLE001
        return "off"
    try:
        from personality import features
        cur.execute("SELECT madden_league_id FROM league_state WHERE id = 1")
        row = cur.fetchone()
        mode = "off" if not row or row[0] is None else features.mode(cur, int(row[0]), FEATURE)
        cur.execute("RELEASE SAVEPOINT media_voters_mode")
        return mode if mode in ("off", "shadow", "active") else "off"
    except Exception:  # noqa: BLE001 - the article path stays today's
        try:
            cur.execute("ROLLBACK TO SAVEPOINT media_voters_mode")
            cur.execute("RELEASE SAVEPOINT media_voters_mode")
        except Exception:  # noqa: BLE001
            pass
        return "off"


def decide_awards(cur, season, mode, voters=None):
    """run_awards when media_voters is active (the ballots decide the six awards), else None (today's path)."""
    return run_awards(cur, season, voters) if mode == "active" else None


def decide_all_pro(cur, season, mode, voters=None):
    """run_all_pro when media_voters is active (the ballots decide the All-Pro teams), else None (today's path)."""
    return run_all_pro(cur, season, voters) if mode == "active" else None


# ------------------------------------------------------------------------ shadow (§2.3 item 1) ---
SCOPE_AWARDS, SCOPE_ALL_PRO = "AWARDS", "ALL_PRO"
SCOPES = (SCOPE_ALL_PRO, SCOPE_AWARDS)
SHADOW_TABLES = ("award_ballots", "award_ballot_shadows")

_SHADOW_UPSERT = """
    INSERT INTO award_ballot_shadows (season, scope, award_key, winner_id, winner_name, team_id, position, points,
        votes, baseline_winner_id, differs, tally, ballot_version)
    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s)
    ON CONFLICT (season, scope, award_key) DO UPDATE SET winner_id = EXCLUDED.winner_id,
        winner_name = EXCLUDED.winner_name, team_id = EXCLUDED.team_id, position = EXCLUDED.position,
        points = EXCLUDED.points, votes = EXCLUDED.votes, baseline_winner_id = EXCLUDED.baseline_winner_id,
        differs = EXCLUDED.differs, tally = EXCLUDED.tally, ballot_version = EXCLUDED.ballot_version,
        created_at = now()
"""


def _table_ready(cur, table) -> bool:
    cur.execute("SELECT to_regclass(%s) IS NOT NULL", (table,))
    row = cur.fetchone()
    return bool(row and row[0])


def baseline_winners(cur, season) -> dict:
    """The live `awards` rows for this season, read only (a shadow run never writes `awards`).

    {award_key: winner id as text} for the six awards ('MVP', ..., 'COTY'), and {level:slot: set(ids)} for the
    All-Pro teams, because a slot holds more than one selection: First Team WR takes three players, so comparing
    one shadow winner with one stored winner would depend on row order (audit F1)."""
    cur.execute("SELECT award_type, position, player_id, coach_id FROM awards WHERE season = %s", (season,))
    out = {}
    all_pro = {}
    for award_type, position, player_id, coach_id in cur.fetchall():
        if award_type in AWARDS:
            winner = player_id if player_id is not None else coach_id
            if winner is not None:
                out[award_type] = str(winner)
        elif award_type in TEAM_LEVELS and position and player_id is not None:
            all_pro.setdefault(f"{award_type}:{position}", set()).add(str(player_id))
    for key, ids in all_pro.items():
        out[key] = ids
    return out


def _differs(winner_id, baseline):
    """True/False against the stored winner, None when `awards` holds no row for it yet. A set baseline is an
    All-Pro slot: True when the shadow winner is not one of the slot's stored players."""
    if baseline is None:
        return None
    if isinstance(baseline, (set, frozenset, list, tuple)):
        return str(winner_id) not in {str(v) for v in baseline}
    return str(winner_id) != str(baseline)


def _award_shadow_rows(season, res, baseline) -> list:
    """One award_ballot_shadows row per award the ballots decided (award, winner, points, first-place votes, the
    full tally and the diff against `awards`)."""
    rows = []
    for award in AWARDS:
        tally_rows = res["tallies"].get(award) or []
        if not tally_rows:
            continue
        win = tally_rows[0]
        cand = next((c for c in res["candidates"].get(award) or [] if c["id"] == win["id"]), None)
        if cand is None:
            continue
        winner_id = str(win["id"])
        rows.append((season, SCOPE_AWARDS, award, winner_id, cand.get("name"), cand.get("team_id"),
                     cand.get("position"), win["points"], win["first_place"], baseline.get(award),
                     _differs(winner_id, baseline.get(award)), json.dumps(tally_rows), BALLOT_VERSION))
    return rows


def _all_pro_shadow_rows(season, res, baseline) -> list:
    """One award_ballot_shadows row per All-Pro selection: award_key 'First Team All-Pro:WR:2' (level, slot and
    the selection's rank within the slot's quota), the player, his votes, the slot's whole vote (First and Second
    Team) and the diff against `awards`. A slot with quota > 1 (WR, LB, EDGE, DI, CB, S) needs one key per
    selection: keying only '<level>:<slot>' collapsed every later pick onto the same primary key, so 62 winners
    became 46 (audit F1). `differs` is set membership in the baseline slot, never order-dependent."""
    names = {c["id"]: c for cs in res["candidates"].values() for c in cs}
    first, second = res["teams"]["first"], res["teams"]["second"]
    rows = []
    for level, team in zip(TEAM_LEVELS, (first, second)):
        for slot in ALL_SLOT_QUOTAS:
            picks = team.get(slot) or []
            slot_baseline = baseline.get(f"{level}:{slot}")
            base_ids = {str(v) for v in slot_baseline} if isinstance(slot_baseline, (set, frozenset, list, tuple)) \
                else ({str(slot_baseline)} if slot_baseline is not None else None)
            for n, e in enumerate(picks, start=1):
                key = f"{level}:{slot}:{n}"
                cand = names.get(e["id"], {})
                winner_id = str(e["id"])
                tally = {"slot": slot, "level": level, "n": n, "quota": int(ALL_SLOT_QUOTAS.get(slot) or len(picks)),
                         "first": first.get(slot) or [], "second": second.get(slot) or [],
                         "baseline": sorted(base_ids) if base_ids is not None else None}
                matched = winner_id if base_ids is not None and winner_id in base_ids else None
                rows.append((season, SCOPE_ALL_PRO, key, winner_id, cand.get("name"), cand.get("team_id"), slot,
                             None, e["votes"], matched, _differs(winner_id, base_ids),
                             json.dumps(tally), BALLOT_VERSION))
    return rows


def run_ballot_shadow(cur, season, scope, voters=None):
    """The ballot-only shadow path for `media_voters` (§2.3 item 1): compute the ballots and the consensus winners,
    write every voter's ballot to `award_ballots` and the winners, their tally and the diff against `awards` to
    `award_ballot_shadows`. `awards` is never written (no DELETE/INSERT/UPDATE): the active path stays the article's.

    Only in shadow: returns None when the switchboard reads anything else (active keeps today's path, off stays
    off) or when `award_ballots`/`award_ballot_shadows` aren't migrated. Idempotent per (season, scope): the rows
    replace that season's scope (one key per selection, so 62 All-Pro rows survive the primary key) and a replay
    records the same winners. Returns {scope, rows, ballots} or None."""
    if scope not in SCOPES:
        raise ValueError(f"scope must be one of {SCOPES}: {scope!r}")
    if feature_mode(cur) != "shadow":
        return None
    if not all(_table_ready(cur, t) for t in SHADOW_TABLES):
        return None
    baseline = baseline_winners(cur, season)
    if scope == SCOPE_ALL_PRO:
        res = compute_all_pro(cur, season, voters)
        ballot_rows = [(season, ALL_PRO_PREFIX + slot, b["voter"], json.dumps(ids), BALLOT_VERSION)
                       for b in res["ballots"] for slot, ids in b["slots"].items()]
        rows = _all_pro_shadow_rows(season, res, baseline)
    else:
        res = compute_awards(cur, season, voters)
        ballot_rows = [(season, b["award"], b["voter"], json.dumps(b["ranking"]), BALLOT_VERSION)
                       for b in res["ballots"]]
        rows = _award_shadow_rows(season, res, baseline)
    if not rows:                     # no candidates (no finished season): record nothing rather than a blank run
        return {"scope": scope, "rows": 0, "ballots": 0}
    _store_ballot_rows(cur, season, ballot_rows)
    # A replay replaces this (season, scope) cleanly: it also clears rows keyed by an older award_key shape (the
    # pre-F1 '<level>:<slot>' keys), so a season never carries both 46 stale selections and 62 real ones.
    cur.execute("DELETE FROM award_ballot_shadows WHERE season = %s AND scope = %s", (season, scope))
    cur.executemany(_SHADOW_UPSERT, rows)
    return {"scope": scope, "rows": len(rows), "ballots": len(ballot_rows)}


_REFRESH_KEYS = ("/* q:shadow_baselines */ SELECT scope, award_key, winner_id FROM award_ballot_shadows "
                 "WHERE season = %s AND differs IS NULL")


def refresh_shadow_baselines(cur, season, scope=None) -> int:
    """Fill `baseline_winner_id`/`differs` on this season's shadow rows once `awards` carries the baseline.

    The weekly run records the All-Pro shadow at Week 19 and the article that stores `awards` runs after it
    (Step 8), and `media_voters_due` then skips the (season, scope) for good, so without this the franchise's
    All-Pro rows kept `baseline_winner_id NULL, differs NULL` forever (audit F5). Called by `step_media_voters` on
    every ingest, this only touches rows that still have no diff and only reads `awards`. Returns rows updated."""
    if not all(_table_ready(cur, t) for t in SHADOW_TABLES):
        return 0
    baseline = baseline_winners(cur, season)
    sql = _REFRESH_KEYS + (" AND scope = %s" if scope else "") + " ORDER BY scope, award_key"
    cur.execute(sql, (season, scope) if scope else (season,))
    pending = cur.fetchall() or []
    updated = 0
    for row_scope, award_key, winner_id in pending:
        if str(row_scope) == SCOPE_AWARDS:
            base = baseline.get(award_key) if award_key in AWARDS else None
            matched = base if base is not None else None
        else:
            prefix = f"{str(award_key)}"
            slot_key = prefix.rsplit(':', 1)[0] if prefix.count(':') >= 2 else prefix
            slot_base = baseline.get(slot_key)
            base_ids = {str(v) for v in slot_base} if isinstance(slot_base, (set, frozenset, list, tuple)) else None
            matched = str(winner_id) if base_ids is not None and str(winner_id) in base_ids else None
            base = base_ids
        differs = _differs(winner_id, base)
        if differs is None:
            continue
        cur.execute("UPDATE award_ballot_shadows SET baseline_winner_id = %s, differs = %s "
                    "WHERE season = %s AND scope = %s AND award_key = %s",
                    (matched, differs, season, row_scope, award_key))
        updated += 1
    return updated
