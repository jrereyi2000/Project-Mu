"""
Trade rationale writer (docs/done/team_management/03_GM_AGENTS_PLAN.md §2.8; PROJECT_SPEC §2.17).

build_fact_sheet() is everything a rationale may state: the assets (position, name, OVR, age, dev, cap hit,
years left), both teams' record, direction, needs, cap before and after, the GM and the head coach. template()
writes the headline and each side's two sentences from the sheet alone. write_rationale() asks the LLM (the
engines.gm_llm seam) for the same in each GM's voice and keeps it only when validate_rationale() finds no number,
dollar amount, player or team that isn't on the sheet; otherwise, or without a key, the template. The LLM never
chooses or changes a deal.
"""
import json
import re
import time

from engines import fallback_telemetry
from engines.gm_direction import SLOTS

GROUP_NAMES = {"QB": "quarterback", "RB": "running back", "WR": "receiver", "TE": "tight end", "OT": "tackle",
               "IOL": "interior line", "EDGE": "edge rusher", "DT": "defensive tackle", "LB": "linebacker",
               "CB": "cornerback", "S": "safety", "K": "kicker", "P": "punter"}
DEF_GROUPS = {"EDGE", "DT", "LB", "CB", "S"}


def money(v):
    if v is None:
        return "unknown"
    return f"${v / 1e6:.2f}M" if abs(v) >= 1e6 else f"${v / 1e3:.0f}K"


def _num(v):
    """A stat value as a JSON-safe number (a Decimal 10.0 becomes 10, 9.5 stays 9.5; None becomes 0)."""
    if v is None:
        return 0
    try:
        f = float(v)
    except (TypeError, ValueError):
        return v
    return int(f) if f.is_integer() else round(f, 1)


def stat_line(group, stats):
    """The season stat line for a position group (gm_trade_engine.load_season_stats' dict), or None: QB pass,
    RB rush+rec, WR/TE rec, OL sacks allowed, defense tackles/sacks/INTs, K kicking, P punting. No commas in the
    numbers, so validate_rationale's number check finds the same integers a writer quotes (2026-11-09)."""
    n = _num
    if group == "QB":
        return (f"{n(stats.get('completions'))}/{n(stats.get('pass_attempts'))}, {n(stats.get('pass_yards'))} yds, "
                f"{n(stats.get('pass_tds'))} TD, {n(stats.get('interceptions'))} INT")
    if group == "RB":
        return (f"{n(stats.get('rush_attempts'))} car, {n(stats.get('rush_yards'))} yds, "
                f"{n(stats.get('rush_tds'))} TD; {n(stats.get('receptions'))} rec, "
                f"{n(stats.get('rec_yards'))} yds, {n(stats.get('rec_tds'))} TD")
    if group in ("WR", "TE"):
        return (f"{n(stats.get('receptions'))} rec, {n(stats.get('rec_yards'))} yds, "
                f"{n(stats.get('rec_tds'))} TD")
    if group in ("OT", "IOL"):
        return f"{n(stats.get('sacks_allowed'))} sacks allowed"
    if group in DEF_GROUPS:
        return (f"{n(stats.get('tackles'))} tkl, {n(stats.get('sacks'))} sacks, {n(stats.get('ints'))} INT")
    if group == "K":
        return (f"{n(stats.get('fgm'))}/{n(stats.get('fga'))} FG, {n(stats.get('fg_long'))} long, "
                f"{n(stats.get('xpm'))}/{n(stats.get('xpa'))} XP")
    if group == "P":
        return f"{n(stats.get('punts'))} punts, {n(stats.get('average'))} avg, {n(stats.get('inside_20'))} in-20"
    return None


def contract_facts(c, season):
    """{apy, guaranteed, years_left, dead_money}: APY = total_value/length; guaranteed = the guaranteed bonus
    (player_contracts.bonus); dead_money = the cut penalty. None when there is no contract."""
    if not c:
        return None
    length, total = c.get("length"), c.get("total_value")
    apy = int(round(total / length)) if total is not None and length else None
    end = c.get("end_season") or season
    return {"apy": apy, "guaranteed": c.get("bonus"), "years_left": end - season + 1,
            "dead_money": c.get("cut_penalty") or 0}


def performance_facts(group, stats, recent, pid):
    """{season, games[, last3]}: None when the player has no stat row (never invent one); last3 only when the
    caller supplied a recent map."""
    if stats is None:
        return None
    out = {"season": stat_line(group, stats), "games": stats.get("games")}
    if recent is not None:
        out["last3"] = list(recent.get(pid) or [])
    return out


def conference_seed(b, tid):
    """The team's conference position by wins (1 = most wins), ties broken by fewer losses then team id; None when
    the team has no conference row."""
    conf = (b.get("teams", {}).get(tid) or {}).get("conference")
    if not conf:
        return None
    peers = [t for t, info in b.get("teams", {}).items() if info.get("conference") == conf]

    def won_lost(t):
        wl = (b.get("wl") or {}).get(t)
        if wl:
            return wl[0], wl[1]
        try:
            w, l = str((b.get("records") or {}).get(t) or "0-0").split("-")
            return int(w), int(l)
        except (ValueError, AttributeError):
            return 0, 0
    peers.sort(key=lambda t: (-won_lost(t)[0], won_lost(t)[1], str(t)))
    return peers.index(tid) + 1 if tid in peers else None


def build_fact_sheet(b, deal, recent=None):
    """The deal's facts as a plain dict (JSON-safe). recent: an optional {player_id: [line, ...]} last-three-game
    map (gm_trade_engine.recent_form); when None, no last3 is included. store() and rationale_for pass None."""
    from engines.gm_trade_engine import (abbr, cap_effects, cap_hit_now, pick_label, rivalry, rival_tax,
                                         team_name)
    season = b.get("value_season", b["season"])
    caps = cap_effects(deal, b)
    form = b.get("form") or {}
    season_stats = b.get("season_stats") or {}
    teams = {}
    for side, t in (("a", deal["a"]), ("b", deal["b"])):
        gm = b["gm"].get(t, {})
        ctx = b["ctx"].get(t, {})
        rec = b.get("records", {}).get(t)
        other = deal["b"] if side == "a" else deal["a"]
        f = form.get(t) or {}
        teams[side] = {"team_id": t, "abbr": abbr(b, t), "team": team_name(b, t),
                       "nickname": b["teams"].get(t, {}).get("name"), "record": rec,
                       "direction": ctx.get("direction"),
                       "needs": [GROUP_NAMES.get(n["group"], n["group"]) for n in (ctx.get("needs") or [])[:3]],
                       "cap_before": money(caps[t]["before"]), "cap_after": money(caps[t]["after"]),
                       "gm": gm.get("gm_name"), "voice": gm.get("voice"),
                       "coach": b.get("coaches", {}).get(t),
                       "urgent": (ctx.get("urgent_need") or {}).get("group"),
                       "stakes": {"record": rec, "last3": list(f.get("last3") or []), "streak": f.get("streak"),
                                  "seed": conference_seed(b, t)},
                       "rivalry": {"relation": rivalry(b, t, other),
                                   "tax": round(rival_tax(b, t, other), 2)}}
    assets = []
    for x in deal["assets"]:
        if x["type"] == "PLAYER":
            p = b["players"][x["player_id"]]
            c = p.get("contract") or {}
            assets.append({"kind": "player", "name": p.get("name"), "pos": p.get("pos"), "group": p.get("group"),
                           "ovr": p.get("ovr"), "age": p.get("age"), "dev": p.get("dev") or "Normal",
                           "cap_hit": money(cap_hit_now(p, season)),
                           "years_left": (c.get("end_season", season) - season + 1),
                           "from": abbr(b, x["from"]), "to": abbr(b, x["to"]),
                           "role": p.get("role"), "contract": contract_facts(c, season),
                           "performance": performance_facts(p.get("group"), season_stats.get(x["player_id"]),
                                                            recent, x["player_id"])})
        else:
            assets.append({"kind": "pick", "name": pick_label(b, x["pick"]), "from": abbr(b, x["from"]),
                           "to": abbr(b, x["to"])})
    out = {"season": season, "week": b["week"], "window": b["window"], "trigger": deal.get("trigger"),
           "teams": teams, "assets": assets}
    if deal.get("draft_move"):                  # a Rounds 2-7 draft-day trade (team a initiates: UP buys, DOWN sells)
        out["draft_move"], out["draft_round"] = deal["draft_move"], deal.get("draft_round")
    return out


def _gets(sheet, side):
    me = sheet["teams"][side]["abbr"]
    return [a for a in sheet["assets"] if a["to"] == me]


ORDINALS = {1: "first", 2: "second", 3: "third", 4: "fourth", 5: "fifth", 6: "sixth", 7: "seventh"}


def _describe(a):
    """'CB James Streets (76 OVR)', 'a 2038 first-round pick', 'a 2037 second-round pick (via NE)'."""
    if a["kind"] == "pick":
        m = re.match(r"(\d{4}) R(\d) \((\w+)\)", a["name"] or "")
        if not m:
            return f"the {a['name']} pick"
        year, rd, orig = m.group(1), int(m.group(2)), m.group(3)
        via = "" if orig == a.get("from") else f" (via {orig})"
        return f"a {year} {ORDINALS.get(rd, rd)}-round pick{via}"
    return f"{a['pos']} {a['name']} ({a['ovr']} OVR)"


def _join(items):
    items = list(items)
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1] if items else ""


def template(sheet):
    """{headline, rationale_a, rationale_b, source: TEMPLATE} from the sheet alone."""
    A, B = sheet["teams"]["a"], sheet["teams"]["b"]
    ga, gb = _gets(sheet, "a"), _gets(sheet, "b")
    star_a = next((a for a in ga if a["kind"] == "player"), ga[0] if ga else None)
    star_b = next((a for a in gb if a["kind"] == "player"), gb[0] if gb else None)
    down = sheet.get("trigger") == "DRAFT" and sheet.get("draft_move") == "DOWN"
    if sheet.get("trigger") == "DRAFT":
        head = f"{A['nickname']} trade {'down' if down else 'up'} with the {B['nickname']}"
    else:
        head = (f"{A['nickname']} acquire {star_a['name']} from the {B['nickname']}" if star_a and star_a["kind"] == "player"
                else f"{A['nickname']} and {B['nickname']} swap {len(sheet['assets'])} assets")
    need = GROUP_NAMES.get(star_a.get("group")) if star_a and star_a["kind"] == "player" else (
        A["needs"][0] if A["needs"] else None)
    why_a = {"INJURY": f"With an injury at {GROUP_NAMES.get(A['urgent'], 'a key spot')}, we needed an answer now",
             "DRAFT": ("Nobody left on our board was worth that pick to us, so we moved back and added picks" if down
                       else "We had a player we didn't think would last, so we moved up to get him"),
             "SELL": f"We're in a {(A['direction'] or 'retool').lower()} year and this return fits our timeline",
             }.get(sheet["trigger"], f"We came into the week needing help at {need}" if need else "This makes us better")
    ra = (f"{A['gm']}: {why_a}. {_describe(star_a) if star_a else 'This return'} fits what the {A['nickname']} "
          f"are building, and our cap goes from {A['cap_before']} to {A['cap_after']}.")
    rb = (f"{B['gm']}: We like what we get back: {_join(_describe(a) for a in gb) or 'this return'}. "
          f"It suits a {(B['direction'] or 'retool').lower()} plan, with our cap at {B['cap_after']} after the deal.")
    return {"headline": head, "rationale_a": ra, "rationale_b": rb, "source": "TEMPLATE"}


# ------------------------------------------------------------------ LLM ----
def prompt(sheet):
    """The rationale prompt: the fact sheet, each GM's voice, the hallucination rule, JSON out."""
    A, B = sheet["teams"]["a"], sheet["teams"]["b"]
    return (
        "You write for a simulated NFL league's front-office wire. Two general managers have agreed a trade in "
        "principle. Write a headline and each GM's own 2-3 sentence explanation, in his voice.\n"
        f"GM A: {A['gm']} of the {A['team']} (voice: {A['voice'] or 'plain'}).\n"
        f"GM B: {B['gm']} of the {B['team']} (voice: {B['voice'] or 'plain'}).\n"
        "FACT SHEET (JSON; the only facts you may state):\n"
        f"{json.dumps(sheet, indent=1, default=str)}\n"
        "years_left is how many seasons are left on each player's contract, this one included (1 = his last "
        "year); never call a contract expiring unless years_left is 1.\n"
        "Rules: invent untracked colour freely (front-office chatter, how long he has liked a player, what the "
        "building feels like). Never state a number, dollar amount, player, team, record or contract fact that "
        "isn't on the fact sheet. Don't call the trade final or completed: it still has to go through.\n"
        + ("This is a draft-day pick trade: never name a draft prospect (the fact sheet has none). draft_move UP "
           "means team A moves up for a player it doesn't expect to last; DOWN means team A moves back.\n"
           if sheet.get("trigger") == "DRAFT" else "") +
        'Answer with JSON only: {"headline": "...", "rationale_a": "...", "rationale_b": "..."}')


# Contract-status claims in words: allowed only when a player in the deal really is in his last year
EXPIRING_RE = re.compile(r"\b(expiring|final year|last year of (?:his|the|a) (?:deal|contract)|walk year|contract year|"
                         r"rental|pending free agen\w*|about to hit free agency)\b", re.I)
MONEY_RE = re.compile(r"\$\s?(\d+(?:\.\d+)?)\s?([MK])?", re.I)
NUM_RE = re.compile(r"(?<![\w.$])(\d+(?:\.\d+)?)(?![\w.]*\d)")


def _sheet_numbers(sheet):
    """(ints/floats allowed as plain numbers, money values in dollars) from the sheet."""
    nums, money_vals = set(), set()

    def walk(v):
        if isinstance(v, bool) or v is None:
            return
        if isinstance(v, (int, float)):
            nums.add(float(v))
        elif isinstance(v, str):
            for m in MONEY_RE.finditer(v):
                money_vals.add(_dollars(m))
            for n in re.findall(r"\d+(?:\.\d+)?", v):
                nums.add(float(n))
        elif isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, (list, tuple)):
            for x in v:
                walk(x)
    walk(sheet)
    return nums, money_vals


def _dollars(m):
    v = float(m.group(1))
    unit = (m.group(2) or "").upper()
    return v * (1e6 if unit == "M" else 1e3 if unit == "K" else 1)


def names_team(text, up, team):
    """Does text name this league team (upper case)? up: text upper-cased with punctuation as spaces. A team
    abbreviation (three letters or fewer) counts only written in capitals, so the words "was" and "no" aren't
    Washington and New Orleans."""
    if len(team) <= 3:
        return re.search(rf"(?<![A-Za-z0-9]){re.escape(team)}(?![A-Za-z0-9])", text) is not None
    return f" {team} " in up


def _expiring_on_sheet(sheet):
    """True when the sheet shows someone in his last contract year: a player asset with ``years_left`` <= 1, or the
    sheet's own ``years_left`` (a contract thread's facts, which carry no player assets) <= 1."""
    for a in sheet.get("assets") or []:
        if isinstance(a, dict) and a.get("kind") == "player" and (a.get("years_left") or 99) <= 1:
            return True
    years_left = sheet.get("years_left")
    return years_left is not None and years_left <= 1


def validate_rationale(text, sheet, league=None):
    """(ok, why). Rejects a dollar amount or number that isn't on the sheet, a league player or team that
    isn't in the deal (league: {"players": {NAME}, "teams": {NICKNAME / CITY / ABBR}}, upper case), and a
    contract-status word ("final year", "expiring") unless the sheet shows a last-year player either as a player
    asset's ``years_left`` or the sheet's own ``years_left`` (a contract thread). Invented colour without facts
    passes."""
    if not text or not text.strip():
        return False, "empty"
    nums, money_vals = _sheet_numbers(sheet)
    for m in MONEY_RE.finditer(text):
        d = _dollars(m)
        # A sheet may hold a dollar amount as a plain number (the inbox's contract facts do: 88000000),
        # not only as a "$88.0M" string; either form grounds the amount. Only plain numbers that are money-sized
        # count: with the 51k rounding tolerance, an age of 21 or an OVR of 78 would otherwise ground "$50K".
        if not any(abs(d - x) <= 0.051e6 for x in money_vals) \
                and not any(x >= 100_000 and abs(d - x) <= 0.051e6 for x in nums):
            return False, f"amount {m.group(0)} not on the sheet"
    m = EXPIRING_RE.search(text)
    if m and not _expiring_on_sheet(sheet):
        return False, f"'{m.group(0)}' but no player in the deal is in his last year"
    plain = MONEY_RE.sub(" ", text)
    for n in NUM_RE.findall(plain):
        if float(n) not in nums:
            return False, f"number {n} not on the sheet"
    up = " " + re.sub(r"[^A-Z0-9' ]", " ", text.upper()) + " "
    league = league or {}
    on_sheet_players = {(a.get("name") or "").upper() for a in sheet.get("assets") or []
                        if isinstance(a, dict) and a.get("kind") == "player"}
    for name in league.get("players", ()):
        if name and name not in on_sheet_players and f" {name} " in up:
            return False, f"player {name.title()} isn't in the deal"
    mine = set()
    full = []
    for t in sheet["teams"].values():
        mine |= {str(t.get("abbr") or "").upper(), str(t.get("nickname") or "").upper(),
                 str(t.get("team") or "").upper()}
        full.append(" " + str(t.get("team") or "").upper() + " ")
    for team in league.get("teams", ()):
        # a deal team's city ("New York" in "New York Jets") is the deal team, however many words it has
        if not team or team in mine or any(f" {team} " in f for f in full):
            continue
        if names_team(text, up, team):
            return False, f"team {team.title()} isn't in the deal"
    return True, None


def parse_answer(text):
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        d = json.loads(m.group(0) if m else text)
    except (ValueError, TypeError, AttributeError):
        return None
    if not all(isinstance(d.get(k), str) and d.get(k).strip() for k in ("headline", "rationale_a", "rationale_b")):
        return None
    return {k: d[k].strip() for k in ("headline", "rationale_a", "rationale_b")}


def write_rationale(sheet, llm=None, league=None, timeout=None):
    """The LLM's headline and rationale when it answers and every field validates; else the template. The
    result's source says which (rationale_source). `timeout` bounds the one call through `gm_talks.call_with_timeout`
    (seconds; None means no bound), so the inbox's AGREE turn is never hung on an unbudgeted model call
    (audit-cp M-1550 N1). A template return records one `[fallback]` line (engines.fallback_telemetry):
    `llm=None` (`_stall` and template-only paths) is `model_attempted: false`; a rejected/unanswered model reply
    is the visible failure signal."""
    from engines.gm_talks import call_with_timeout
    started = time.monotonic()
    got = parse_answer(call_with_timeout(llm, prompt(sheet), timeout)) if llm is not None else None
    if got:
        rejected = [(k, validate_rationale(got[k], sheet, league)[1]) for k in got
                    if not validate_rationale(got[k], sheet, league)[0]]
        if not rejected:
            return dict(got, source="LLM")
    else:
        rejected = []
    out = template(sheet)
    if got:
        out["rejected"] = [why for _k, why in rejected]
    reason = "no model" if llm is None else (
        "rejected: " + "; ".join(f"{k}: {why}" for k, why in rejected)[:160] if got else "no answer or timed out")
    fallback_telemetry.record("gm_rationale", reason=reason, placeholder_opening=False,
                              model_attempted=llm is not None, elapsed_s=time.monotonic() - started,
                              budget_s=timeout)
    return out


def league_names(b):
    """The validator's league: every rostered player's name and every team's nickname, city and abbreviation."""
    players = {(p.get("name") or "").upper() for p in b["players"].values() if p.get("name")}
    teams = set()
    for t in b["teams"].values():
        teams |= {str(t.get("abbr") or "").upper(), str(t.get("name") or "").upper(), str(t.get("city") or "").upper()}
    return {"players": players - {""}, "teams": teams - {""}}
