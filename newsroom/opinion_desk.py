"""Separate weekly opinion desk (JR D53, Option B hybrid; docs/in_progress/CPU_OPINION_FIRST_ADDENDUM.md §4/§7;
PROJECT_SPEC §7.7b).

One short structured call per active account per publication week from a frozen, as-of-week structured facts
packet: 1-2 typed takes (<=280 chars, first person), an optional pick, optional season calls at Weeks 1/9/trade
deadline, and an optional relationship ``about`` signal. Output is validated deterministically against the
exact facts packet that built the prompt (numbers, names, positions, statuses, transactions, records, T-13
quote provenance/voiced_safe), tagged with provenance in ``opinion_desk_cards`` / ``opinion_desk_takes``, and
written to the existing memory, picks, calls and relationship ledgers. Takes are private ledger opinions: they
are never article evidence and are never auto-posted to Agent Wire.

FEATURE FLAG OFF BY DEFAULT. ``enabled()`` reads ``newsroom/config/opinion_desk.json`` (``enabled: false``) and
the env override ``MU_OPINION_DESK_ENABLED=1`` (or ``0``); nothing in the weekly run calls the desk while it is
off, so the existing pipeline is byte-identical. Enable with ``MU_OPINION_DESK_ENABLED=1`` or the config flag
after audit + JR run approval. CLI dry run:
    python3 -m newsroom.opinion_desk --season 2026 --week 5 --dry-run
"""
import argparse
import concurrent.futures
import hashlib
import json
import math
import os
import re
import time

CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config", "opinion_desk.json")
PROMPT_VERSION = "opinion_desk_v1"
MAX_TAKE_CHARS = 280
DEFAULT_MODEL = "glm-5.3-flash"
TAKE_CONFIDENCE = ("low", "medium", "high")
PICK_CONFIDENCE = ("lock", "lean", "upset")
CALL_SUBJECT_TYPES = {
    "MVP": ("player",), "OPOY": ("player",), "DPOY": ("player",), "ROY": ("player",),
    "SUPER_BOWL": ("team",), "PLAYOFF_TEAM": ("team",), "MISSES_PLAYOFFS": ("team",),
    "DIVISION_WINNER": ("team",), "COACH_FIRED": ("coach", "team"),
}
SUBJECT_TYPES = ("player", "coach", "team", "game", "league")
TARGET_TYPES = ("player", "coach", "team")
POSITIONS = ("QB", "RB", "HB", "FB", "WR", "TE", "LT", "LG", "RG", "RT", "LE", "RE", "LEDG", "REDG", "DT", "NT",
             "MIKE", "SAM", "WILL", "MLB", "LOLB", "ROLB", "CB", "FS", "SS", "DB", "K", "P", "LS")
STATUS_WORDS = ("IR", "injured reserve", "OUT", "QUESTIONABLE", "DOUBTFUL", "day-to-day", "suspended", "PUP",
                "ruled out", "active", "waived", "released")
DONE_DEAL_WORDS = re.compile(r"\b(?:traded|acquired|acquires|trade completed|completed a trade|done deal|agreed to a trade|finali[sz]ed a trade|shipped|traded away)\b", re.I)
TRANSACTION_WORDS = {
    "signed": ("sign", "signed", "signing"), "signing": ("sign", "signed", "signing"),
    "released": ("releas",), "release": ("releas",), "cut": ("releas", "cut"),
    "waived": ("waiv",), "claimed": ("claim",), "acquired": ("acquir", "trade"), "traded": ("trad",),
    "trade": ("trad",), "trades": ("trad",), "fired": ("fire", "fired"), "hired": ("hir",),
    "extension": ("extend", "extension"), "restructured": ("restructur",), "contract": ("contract",),
}
FORBIDDEN_PATTERNS = (
    (re.compile(r"\bmadden\b", re.I), "mentions Madden"),
    (re.compile(r"\bovr\b", re.I), "mentions OVR"),
    (re.compile(r"\boverall\s*(?:rating|ratings|ovr)?\b", re.I), "mentions overall rating"),
    (re.compile(r"\b\d{2}\s*(?:ovr|overall|rating)\b", re.I), "mentions a rating number"),
    (re.compile(r"\bexcitement\s+index\b|\bpopularity\s+index\b|\bwatchability\b|\bmarket\s+gravity\b", re.I),
     "names an internal metric"),
    (re.compile(r"\b(?:TWI|POP)\s*=", re.I), "names an internal metric symbol"),
    (re.compile(r"§|Ω|†|→|≈|←|≥|≤"), "contains a symbol"),
)
COMMON_WORDS = frozenset("""
a an the and or but if so because when while as of to in on at for with from by into over under about after before
this that these those it its it's he him his she her they them their we us our you your i me my mine i'm i've
is are was were be been being do does did have has had will would can could should may might must not no yes
just also very really more most much many some any all every each other another one two three four five six seven
eight nine ten first second third last next new old good bad great best worst big small same different here there
then than now today tonight tomorrow week weeks day days sunday monday tuesday wednesday thursday friday saturday
football team teams player players coach coaches game games season seasons league nfl nfc afc east west north south
super bowl playoffs playoff wild card pro bowl mvp opoy dpoy roy rookie year years time times record records night
defense offence offense offensive defensive special unit units rookie rookies veteran veterans ball clock drive
quarter half overtime final win wins loss losses tie ties score scores point points touchdown touchdowns field
goal goals pick picks draft trade trades contract contracts injury injuries practice roster depth chart starter
starters backup backups division conference seed seeds streak upset lock lean hot take takes prediction predictions
officially report reports source sources breaking update live watch look guys guy man people fans fan beat writer
insider analyst desk show talking talk argues argument debate question answer truth fact facts numbers stat stats
honestly obviously personally realistically frankly truthfully seriously actually basically simply clearly however
still also plus maybe probably apparently unfortunately fortunately prediction hot unpopular popular opinion opinions
""".split())
NAME_VERBS = frozenset("said says told asked added tweeted posted wrote " .split())

# ------------------------------------------------------------------------------------------------ config ---


def load_config(path: str = CONFIG_PATH) -> dict:
    try:
        with open(path) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _truthy(raw) -> bool:
    return str(raw or "").strip().lower() in ("1", "true", "yes", "on")


def enabled(config: dict = None, env: str = None) -> bool:
    """Feature flag: default OFF (config ``enabled`` false); ``MU_OPINION_DESK_ENABLED`` wins when set."""
    cfg = config if config is not None else load_config()
    raw = os.environ.get("MU_OPINION_DESK_ENABLED") if env is None else env
    if raw not in (None, ""):
        return _truthy(raw)
    return bool(cfg.get("enabled"))


def merged_config(config: dict = None) -> dict:
    cfg = dict(load_config())
    if config:
        cfg.update(config)
    return cfg


# ------------------------------------------------------------------------------------------------ hashing ---

def canonical_json(obj) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)


def packet_hash(packet) -> str:
    return hashlib.sha256(canonical_json(packet).encode("utf-8")).hexdigest()


def _slug(value) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(value or "").lower()).strip("_") or "x"


def _tidy(name):
    try:
        from newsroom.social_desk import tidy_name
        return tidy_name(name)
    except Exception:
        return name


def _team_label(teams: dict, tid) -> str:
    t = (teams or {}).get(tid)
    if not t:
        return f"team {tid}"
    return f"{t.get('city', '')} {t.get('name', '')}".strip() or str(t.get("name") or tid)


# ------------------------------------------------------------------------------------------------- packet ---

def load_press_excerpts(cur, season: int, week: int) -> list:
    """Latest CLOSED press transcript per team strictly before publication ``week`` (savepoint-guarded; a missing
    press table means none). Only the transcript words and the coach/team identity are kept: coaches are
    transcript-only quote sources. Withheld (``on_record = false``) openings, questions and answers never enter
    the packet; an answer pairs only with its own on-record question (``reply_to`` when present, else the pending
    question), and a withheld turn breaks the pairing so a later answer never re-attaches to an earlier visible
    question."""
    try:
        cur.execute("SAVEPOINT opinion_desk_press")
    except Exception:
        return []
    try:
        cur.execute("""/* opinion_desk:press */
            SELECT DISTINCT ON (team_id) id, week, team_id, subject_type, subject_name
            FROM press_conferences
            WHERE season = %s AND week < %s AND status = 'CLOSED'
            ORDER BY team_id, week DESC, id DESC""", (season, week))
        confs = cur.fetchall()
        if not confs:
            cur.execute("RELEASE SAVEPOINT opinion_desk_press")
            return []
        ids = [r[0] for r in confs]
        cur.execute("""/* opinion_desk:press_turns */
            SELECT conference_id, id, reply_to, kind, text, on_record
            FROM press_turns WHERE conference_id = ANY(%s)
              AND kind IN ('OPENING','QUESTION','FOLLOW_UP','ANSWER','NO_COMMENT','CLOSING')
            ORDER BY conference_id, seq, id""", (ids,))
        turns = {}
        for cid, turn_id, reply_to, kind, text, on_record in cur.fetchall():
            turns.setdefault(cid, []).append((turn_id, reply_to, kind, (text or "").strip(), bool(on_record)))
        cur.execute("RELEASE SAVEPOINT opinion_desk_press")
    except Exception:
        try:
            cur.execute("ROLLBACK TO SAVEPOINT opinion_desk_press")
        except Exception:
            pass
        return []
    out = []
    for cid, w, tid, stype, subject in confs:
        exchanges, opening, pending_q = [], "", None
        questions = {}
        for turn_id, reply_to, kind, text, on_record in turns.get(cid, []):
            if not on_record:
                # A withheld opening/question/answer is never quoted and never leaves a question available for a
                # later answer to re-attach to.
                if kind in ("ANSWER", "NO_COMMENT"):
                    if reply_to is not None:
                        questions.pop(reply_to, None)
                    elif pending_q is not None:
                        questions.pop(pending_q[0], None)
                pending_q = None
                continue
            if kind == "OPENING":
                if text:
                    opening = text[:600]
            elif kind in ("QUESTION", "FOLLOW_UP"):
                if text:
                    pending_q = (turn_id, text[:300])
                    questions[turn_id] = text[:300]
                else:
                    pending_q = None
            elif kind in ("ANSWER", "NO_COMMENT", "CLOSING"):
                if kind in ("ANSWER", "NO_COMMENT"):
                    if reply_to is not None:
                        qtext = questions.pop(reply_to, "")
                    else:
                        qtext = pending_q[1] if pending_q is not None else ""
                        if pending_q is not None:
                            questions.pop(pending_q[0], None)
                    if kind == "ANSWER" and text:
                        exchanges.append({"question": qtext, "answer": text[:600]})
                pending_q = None
        if opening or exchanges:
            out.append({"fact_id": f"press:{cid}", "conference_id": cid, "team_id": tid, "week": w,
                        "subject_type": stype if stype in ("coach", "player") else "coach",
                        "subject": subject, "opening": opening, "exchanges": exchanges[:8]})
    return out


def packet_from_context(ctx: dict) -> dict:
    """Compact frozen as-of-week facts packet from a social_desk week context (no future weeks, no takes, no
    internal metrics/ratings). Deterministic for the same context."""
    from newsroom import social_desk as sd
    season, week = int(ctx["season"]), int(ctx["week"])
    recap_week = int(ctx.get("recap_week", week - 1))
    W = sd.Week(ctx)
    teams = ctx.get("teams") or {}
    coaches = []
    coach_by_team = {}
    for c in ctx.get("coaches") or []:
        if not isinstance(c, dict) or not c.get("name"):
            continue
        cid, tid = c.get("id"), c.get("team_id")
        fid = f"coach:{cid}" if cid is not None else f"coach:{_slug(c['name'])}"
        coaches.append({"fact_id": fid, "coach_id": cid, "name": c["name"], "team_id": tid})
        if tid is not None and tid not in coach_by_team:
            coach_by_team[tid] = c["name"]

    team_entries = []
    for tid in sorted(teams):
        t = teams[tid]
        full = _team_label(teams, tid)
        entry = {"fact_id": f"team:{tid}", "team_id": tid, "team": full, "full_name": full,
                 "city": t.get("city"), "nickname": t.get("name"), "abbr": t.get("abbr"),
                 "conference": t.get("conference"), "division": t.get("division"), "record": W.record(tid)}
        if tid in coach_by_team:
            entry["head_coach"] = coach_by_team[tid]
        team_entries.append(entry)

    players = []
    by_pid, by_pname = {}, {}

    def add_player(pid, name, position=None, team_id=None, **extra):
        name = _tidy(name) if isinstance(name, str) else name
        if not name:
            return None
        if pid is not None:
            key = ("id", pid)
            cur = by_pid.get(pid)
        else:
            key = ("name", _norm(name))
            cur = by_pname.get(_norm(name))
        if cur is None:
            cur = {"fact_id": f"player:{pid}" if pid is not None else f"player:{_slug(name)}",
                   "player_id": pid, "name": name, "position": position, "team_id": team_id,
                   "team": _team_label(teams, team_id) if team_id is not None else None}
            players.append(cur)
            if pid is not None:
                by_pid[pid] = cur
            by_pname[_norm(name)] = cur
        else:
            if cur.get("position") is None and position:
                cur["position"] = position
            if cur.get("team_id") is None and team_id is not None:
                cur["team_id"] = team_id
                cur["team"] = _team_label(teams, team_id)
            if cur.get("player_id") is None and pid is not None:
                cur["player_id"] = pid
                by_pid[pid] = cur
        for k, v in extra.items():
            if v is not None and k not in cur:
                cur[k] = v
        return cur

    recap_games = []
    for g in ctx.get("recap_games") or []:
        if g.get("status") != "COMPLETED" or g.get("week", recap_week) >= week:
            continue
        gf = W.game_facts(g)
        recap_games.append({
            "fact_id": f"game:{g['id']}", "game_id": g["id"], "week": g["week"], "game_type": g.get("game_type"),
            "away_team_id": g["away_team_id"], "home_team_id": g["home_team_id"],
            "away": _team_label(teams, g["away_team_id"]), "home": _team_label(teams, g["home_team_id"]),
            "away_score": g.get("away_score"), "home_score": g.get("home_score"),
            "result": gf.get("result"), "records_after_game": gf.get("records_after_game"),
            "top_performers": gf.get("top_performers"),
        })
    preview_games = []
    for g in ctx.get("preview_games") or []:
        if g.get("week") != week:
            continue
        pf = W.preview_facts(g)
        preview_games.append({
            "fact_id": f"game:{g['id']}", "game_id": g["id"], "week": g.get("week"),
            "game_type": g.get("game_type"), "kickoff": g.get("game_time"),
            "away_team_id": g["away_team_id"], "home_team_id": g["home_team_id"],
            "away": _team_label(teams, g["away_team_id"]), "home": _team_label(teams, g["home_team_id"]),
            "records": pf.get("records"), "last_game": pf.get("last_game"),
        })

    player_lines = []
    for l in ctx.get("player_lines") or []:
        if l.get("week") != recap_week:
            continue
        name = _tidy(l.get("name") or l.get("full_name") or l.get("short_name"))
        pid, tid, pos = l.get("player_id"), l.get("team_id"), l.get("position")
        entry = add_player(pid, name, pos, tid)
        line = sd.stat_line(l)
        item = {"fact_id": f"line:{l.get('game_id')}:{pid if pid is not None else _slug(name)}",
                "game_id": l.get("game_id"), "team_id": tid, "player_id": pid, "name": name,
                "position": pos, "line": line}
        stats = {}
        for key in ("completions", "pass_attempts", "pass_yards", "pass_tds", "interceptions",
                    "rush_attempts", "rush_yards", "rush_tds", "receptions", "rec_yards", "rec_tds"):
            if l.get(key):
                stats[key] = l.get(key)
        if stats:
            item["stats"] = stats
        player_lines.append(item)
        if entry is not None:
            entry.setdefault("lines", []).append(line)

    defense_lines = []
    for l in ctx.get("defense_lines") or []:
        name = _tidy(l.get("name") or l.get("short_name"))
        add_player(l.get("player_id"), name, l.get("position") or None, l.get("team_id"))
        defense_lines.append({"fact_id": f"dline:{l.get('game_id')}:{l.get('player_id') or _slug(name)}",
                              "game_id": l.get("game_id"), "team_id": l.get("team_id"),
                              "player_id": l.get("player_id"), "name": name, "position": l.get("position"),
                              "line": sd.defense_stat_line(l)})

    injuries = []
    for inj in ctx.get("injuries") or []:
        name = _tidy(inj.get("player_name"))
        entry = add_player(None, name, inj.get("position"), inj.get("team_id"))
        pid = entry.get("player_id") if entry else None
        item = {"fact_id": f"injury:{inj.get('team_id')}:{_slug(name)}", "team_id": inj.get("team_id"),
                "player_id": pid, "player_name": name, "position": inj.get("position"),
                "injury_type": inj.get("injury_type"), "duration": inj.get("duration"),
                "weeks_remaining": inj.get("weeks_remaining"), "is_ir": bool(inj.get("is_ir")),
                "is_starter": bool(inj.get("is_starter")), "is_key_injury": bool(inj.get("is_key_injury"))}
        injuries.append(item)

    moves = []
    for m in ctx.get("moves") or []:
        name = _tidy(m.get("player_name"))
        add_player(m.get("player_id"), name, m.get("position"), m.get("team_id"))
        moves.append({"fact_id": f"move:{m.get('id')}", "move_id": m.get("id"), "type": m.get("type"),
                      "week": m.get("week"), "team_id": m.get("team_id"), "player_id": m.get("player_id"),
                      "player_name": name, "position": m.get("position"), "line": m.get("line")})

    trades = []
    for t in ctx.get("trades") or []:
        trades.append({"fact_id": f"trade:{t.get('id')}", "trade_id": t.get("id"), "week": t.get("week"),
                       "teams": list(t.get("teams") or []), "line": t.get("line"),
                       "players": list(t.get("players") or []), "status": "executed",
                       "gm_said": t.get("gm_said") or {}})

    rumors = []
    for r in ctx.get("rumors") or []:
        rumors.append({"fact_id": f"rumor:{r.get('id')}", "rumor_id": r.get("id"), "week": r.get("week"),
                       "teams": list(r.get("teams") or []), "line": r.get("line"),
                       "outcome": r.get("outcome"), "status": "rumor", "named": list(r.get("named") or [])})

    statements = []
    for s in ctx.get("player_statements") or []:
        name = _tidy(s.get("name"))
        add_player(s.get("player_id"), name, s.get("position"), None)
        item = {"fact_id": f"statement:{s.get('player_id')}:{s.get('season')}:{s.get('tick')}",
                "player_id": s.get("player_id"), "name": name, "position": s.get("position"),
                "team": s.get("team"), "statement": s.get("statement"), "season": s.get("season"),
                "tick": s.get("tick")}
        for k in ("offered", "asked"):
            if s.get(k):
                item[k] = s[k]
        statements.append(item)

    topics = []
    try:
        topic_list = sd.league_topic_list(ctx, W)
    except Exception:
        topic_list = list(ctx.get("league_topics") or [])
    season_by_pid = {}
    for t in (getattr(W, "season_totals", None) or {}).values():
        if t.get("player_id") is not None:
            season_by_pid[t["player_id"]] = t
    for tp in topic_list or []:
        if not isinstance(tp, dict):
            continue
        subjects = []
        for s in tp.get("subjects") or []:
            if isinstance(s, dict) and s.get("type") == "player" and s.get("id") is not None:
                p = season_by_pid.get(s["id"])
                if p:
                    add_player(s["id"], p.get("name"), p.get("position"), p.get("team_id"))
            subjects.append(s)
        topics.append({"fact_id": f"topic:{tp.get('topic_id')}", "topic_id": tp.get("topic_id"),
                       "kind_hint": tp.get("kind_hint"), "label": tp.get("label"),
                       "subjects": subjects, "focus": list(tp.get("focus") or [])})

    for c in ctx.get("award_candidates") or []:
        if isinstance(c, dict) and c.get("id") is not None:
            add_player(c["id"], c.get("name"))

    press = []
    for p in ctx.get("press_excerpts") or []:
        item = dict(p)
        if item.get("team") is None and item.get("team_id") in teams:
            item["team"] = _team_label(teams, item["team_id"])
        press.append(item)

    packet = {
        "packet_version": 1,
        "season": season,
        "week": week,
        "recap_week": recap_week,
        "teams": team_entries,
        "coaches": coaches,
        "players": players,
        "recap_games": recap_games,
        "preview_games": preview_games,
        "standings": W.standings_lines(),
        "player_lines": player_lines,
        "defense_lines": defense_lines,
        "injuries": injuries,
        "moves": moves,
        "trades": trades,
        "rumors": rumors,
        "player_statements": statements,
        "topics": topics,
        "draft_movers": ctx.get("draft_movers") or {},
        "press": press,
    }
    packet["fact_ids"] = sorted(_collect_fact_ids(packet))
    return packet


def _collect_fact_ids(obj, out=None) -> set:
    if out is None:
        out = set()
    if isinstance(obj, dict):
        if isinstance(obj.get("fact_id"), str):
            out.add(obj["fact_id"])
        for v in obj.values():
            if isinstance(v, (dict, list)):
                _collect_fact_ids(v, out)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            if isinstance(v, (dict, list)):
                _collect_fact_ids(v, out)
    return out


def build_facts_packet(cur, season: int, week: int, ctx: dict = None) -> dict:
    """Load the publication week's as-of-week context (social_desk.load_week_context) and build the frozen
    packet. Press transcripts strictly before publication week are added from the press tables."""
    from newsroom import social_desk as sd
    if ctx is None:
        ctx = sd.load_week_context(cur, season, week)
    if "press_excerpts" not in ctx:
        ctx = dict(ctx)
        ctx["press_excerpts"] = load_press_excerpts(cur, season, week)
    return packet_from_context(ctx)


def account_facts_packet(base_packet: dict, account: dict) -> dict:
    """The exact facts packet one account's call sees: the week packet, plus a ``your_team`` slice for a
    team-assigned account. Deterministic; its hash is stored as provenance."""
    pkt = json.loads(canonical_json(base_packet))
    tid = account.get("team_id")
    if tid is not None:
        team = next((t for t in pkt.get("teams") or [] if t.get("team_id") == tid), None)
        if team:
            def _games(games):
                return [g for g in games or [] if tid in (g.get("away_team_id"), g.get("home_team_id"))]
            pkt["your_team"] = {
                "fact_id": team.get("fact_id"), "team_id": tid, "team": team.get("team"),
                "record": team.get("record"),
                "last_game": next(iter(_games(pkt.get("recap_games"))), None),
                "next_game": next(iter(_games(pkt.get("preview_games"))), None),
                "injuries": [i for i in pkt.get("injuries") or [] if i.get("team_id") == tid],
                "moves": [m for m in pkt.get("moves") or [] if m.get("team_id") == tid],
                "trades": [t for t in pkt.get("trades") or [] if tid in (t.get("teams") or [])],
                "rumors": [r for r in pkt.get("rumors") or [] if tid in (r.get("teams") or [])],
                "press": [p for p in pkt.get("press") or [] if p.get("team_id") == tid],
            }
            pkt["fact_ids"] = sorted(set(pkt.get("fact_ids") or []) | _collect_fact_ids(pkt["your_team"]))
    return pkt


# ------------------------------------------------------------------------------------ entity / fact indexes ---

def _norm(value) -> str:
    return " ".join(re.sub(r"[^a-z0-9']+", " ", str(value or "").lower()).split())


def _int_or_none(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def entities_from_packet(packet: dict) -> dict:
    """Entity aliases, ids, positions and fact ids derived only from the packet (for validation)."""
    ent = {"teams": {}, "coaches": {}, "players": {}, "games": {}, "alias_team": {}, "alias_coach": {},
           "alias_player": {}, "fact_ids": set(packet.get("fact_ids") or [])}
    ent["fact_ids"] |= _collect_fact_ids(packet)

    def alias(bucket, typ, key, name):
        n = _norm(name)
        if n and n not in bucket:
            bucket[n] = (typ, key)

    for t in packet.get("teams") or []:
        if not isinstance(t, dict):
            continue
        tid = _int_or_none(t.get("team_id", t.get("id")))
        if tid is None:
            continue
        rec = {"id": tid, "abbr": t.get("abbr"), "city": t.get("city"), "nickname": t.get("nickname") or t.get("name"),
               "full_name": t.get("full_name") or t.get("team"), "head_coach": t.get("head_coach")}
        ent["teams"][tid] = rec
        for n in (rec["abbr"], rec["city"], rec["nickname"], rec["full_name"], t.get("team")):
            alias(ent["alias_team"], "team", tid, n)
        if rec.get("head_coach"):
            # register a coach entry by name if no coach row exists yet
            if not any(_norm(c.get("name")) == _norm(rec["head_coach"]) for c in ent["coaches"].values()):
                ent["coaches"][f"name:{_norm(rec['head_coach'])}"] = {
                    "id": None, "name": rec["head_coach"], "team_id": tid}
                alias(ent["alias_coach"], "coach", f"name:{_norm(rec['head_coach'])}", rec["head_coach"])

    for c in packet.get("coaches") or []:
        if not isinstance(c, dict) or not c.get("name"):
            continue
        cid = _int_or_none(c.get("coach_id", c.get("id")))
        key = cid if cid is not None else f"name:{_norm(c['name'])}"
        rec = {"id": cid, "key": key, "name": c["name"], "team_id": _int_or_none(c.get("team_id"))}
        ent["coaches"][key] = rec
        alias(ent["alias_coach"], "coach", key, c["name"])
        n = _norm(c["name"]).split()
        if n:
            ent["alias_coach"].setdefault(n[-1], ("coach", key))

    for p in packet.get("players") or []:
        if not isinstance(p, dict) or not p.get("name"):
            continue
        pid = _int_or_none(p.get("player_id", p.get("id")))
        key = pid if pid is not None else f"name:{_norm(p['name'])}"
        rec = {"id": pid, "key": key, "name": p["name"], "position": p.get("position"),
               "team_id": _int_or_none(p.get("team_id"))}
        ent["players"][key] = rec
        alias(ent["alias_player"], "player", key, p["name"])
        parts = _norm(p["name"]).split()
        if parts:
            ent["alias_player"].setdefault(parts[-1], ("player", key))

    # Fallback walker for hand-built packets without top-level players/coaches lists.
    def walk(obj):
        if isinstance(obj, dict):
            if obj.get("player_name") and _norm(obj["player_name"]) not in ent["alias_player"]:
                pid = _int_or_none(obj.get("player_id"))
                key = pid if pid is not None else f"name:{_norm(obj['player_name'])}"
                ent["players"][key] = {"id": pid, "key": key, "name": _tidy(obj["player_name"]),
                                       "position": obj.get("position"),
                                       "team_id": _int_or_none(obj.get("team_id"))}
                alias(ent["alias_player"], "player", key, obj["player_name"])
            if obj.get("head_coach") and _norm(obj["head_coach"]) not in ent["alias_coach"]:
                key = f"name:{_norm(obj['head_coach'])}"
                ent["coaches"][key] = {"id": None, "key": key, "name": obj["head_coach"],
                                       "team_id": _int_or_none(obj.get("team_id"))}
                alias(ent["alias_coach"], "coach", key, obj["head_coach"])
            for v in obj.values():
                if isinstance(v, (dict, list)):
                    walk(v)
        elif isinstance(obj, list):
            for v in obj:
                if isinstance(v, (dict, list)):
                    walk(v)
    walk(packet)

    name_to_id = {}
    for tid, t in ent["teams"].items():
        for n in (t.get("full_name"), t.get("nickname"), t.get("city"), t.get("abbr")):
            if n:
                name_to_id[("team", _norm(n))] = tid
    for key, c in ent["coaches"].items():
        name_to_id[("coach", _norm(c["name"]))] = c.get("id")
    for key, p in ent["players"].items():
        name_to_id[("player", _norm(p["name"]))] = p.get("id")
    ent["name_to_id"] = name_to_id

    for g in (packet.get("recap_games") or []) + (packet.get("preview_games") or []):
        if isinstance(g, dict) and g.get("game_id") is not None:
            ent["games"][_int_or_none(g["game_id"])] = g
    return ent


def _lookup_entities(ent: dict, typ: str, name: str):
    n = _norm(name)
    if not n:
        return []
    bucket = ent.get("alias_" + typ) or {}
    hits = []
    if n in bucket and bucket[n][0] == typ:
        hits.append(bucket[n][1])
    for key, val in bucket.items():
        if val[0] == typ and (n == key or (len(key) > 3 and (key in n or n in key))):
            if val[1] not in hits:
                hits.append(val[1])
    return hits


def _resolve_entity(ent: dict, typ: str, eid, name):
    """(id, canonical_name, team_id, position) for a team/coach/player, or None. An explicit id must exist in the
    packet and, when a name is also given, agree with it."""
    name = str(name or "").strip()
    table = {"team": ent["teams"], "coach": ent["coaches"], "player": ent["players"]}[typ]
    if eid is not None:
        rec = table.get(eid)
        if not rec:
            # coach/player keys may be non-int; explicit id must map to an int id
            rec = next((r for r in table.values() if r.get("id") == eid), None)
        if not rec:
            return None
        canonical = rec.get("full_name") if typ == "team" else rec.get("name")
        if name and _norm(name) not in {_norm(canonical), _norm(rec.get("nickname")), _norm(rec.get("abbr")),
                                        _norm(rec.get("city"))}:
            # accept a last-name/short-name match only when the name resolves to the same record
            hits = _lookup_entities(ent, typ, name)
            if not hits or hits[0] != rec.get("key", rec.get("id")):
                return None
        rid = rec.get("id")
        return {"type": typ, "key": rec.get("key", rid), "id": rid, "name": canonical,
                "team_id": rec.get("team_id"), "position": rec.get("position")}
    if not name:
        return None
    hits = _lookup_entities(ent, typ, name)
    if len(hits) != 1:
        return None
    key = hits[0]
    rec = table.get(key)
    if not rec:
        return None
    rid = rec.get("id")
    canonical = rec.get("full_name") if typ == "team" else rec.get("name")
    return {"type": typ, "key": rec.get("key", rid), "id": rid, "name": canonical,
            "team_id": rec.get("team_id"), "position": rec.get("position")}


# -------------------------------------------------------------------------------------------------- prompts ---

def _output_contract(config: dict) -> str:
    max_takes = int(config.get("takes_per_account") or 2)
    return (
        "OUTPUT: return only a JSON object, in this shape:\n"
        '{"takes": [{"text": "first-person take <=280 chars", "subject_type": "team|player|coach|game|league", '
        '"subject_id": <packet id or null>, "subject_name": "name as in FACTS PACKET", "lean": -1|0|1, '
        '"confidence": "low|medium|high", "source_fact_ids": ["game:1"], "change_note": null, "supersedes": null}], '
        '"pick": {"game_id": <id>, "winner_team_id": <id>, "confidence": "lock|lean|upset", "score": "27-24" or null} '
        'or null, '
        '"calls": [{"call_type": "MVP|OPOY|DPOY|ROY|SUPER_BOWL|PLAYOFF_TEAM|MISSES_PLAYOFFS|DIVISION_WINNER|COACH_FIRED", '
        '"subject_type": "player|team|coach", "subject_id": <id>, "subject_name": "name", "detail": "short"}], '
        '"about": [{"type": "player|coach|team", "id": <id>, "lean": -1|0|1}]}\n'
        f"Write 1 or {max_takes} takes. Keep every number, name, position, status, record and transaction inside "
        "the FACTS PACKET. An optional pick must be on a game listed in preview_games. Calls stay empty unless "
        "SEASON CALL PHASE is active. about lists who a take leans on (lean 1 for, -1 against, 0 neither)."
    )


def build_opinion_prompt(account: dict, persona_block: str, memory_block: str, relationship_block: str,
                         facts_packet: dict, season_call_phase: str = None, config: dict = None) -> tuple:
    """(system_instruction, user_prompt) for one account's weekly opinion card. Pure: no DB calls."""
    cfg = merged_config(config)
    max_takes = int(cfg.get("takes_per_account") or 2)
    display = account.get("display_name") or account["agent_id"]
    handle = account.get("handle") or ""
    team = None
    if account.get("team_id") is not None:
        t = next((x for x in facts_packet.get("teams") or [] if x.get("team_id") == account.get("team_id")), None)
        team = (t or {}).get("team")
    system = "\n\n".join(x for x in (
        f"ROLE & PERSONA:\n{persona_block.strip()}" if persona_block else "",
        "IDENTITY:\n"
        f"You are {display} ({handle}) writing your private weekly opinion ledger for publication Week "
        f"{facts_packet.get('week')}. "
        + (f"Your team is the {team}. " if team else "")
        + ((account.get("persistent_memory") or "").strip() + "\n" if account.get("persistent_memory") else ""),
        "OPINION DESK RULES (MANDATORY):\n"
        f"- Write 1 or {max_takes} short takes (each at most 280 characters), first person, in your voice, each "
        "about one subject. These are private ledger opinions, not public posts and not article copy.\n"
        "- Use ONLY FACTS PACKET. Every number, score, record, rank, team, player, coach, position, injury/status, "
        "contract/transaction and quote in a take must be supported by FACTS PACKET. Hedged opinions and predictions "
        "with no invented specifics are welcome; never invent a number, name, coach quote, contract term, injury, "
        "done deal or future result.\n"
        "- Head-coach quotes are transcript-only: never put words in a head coach's mouth unless verbatim in a "
        "press transcript in FACTS PACKET. A rumor is talks, not a done deal; a trade/move is done only if FACTS "
        "PACKET says it was executed.\n"
        "- Never mention Madden, OVR, overall/ratings numbers, internal metrics (excitement index, popularity index, "
        "watchability, market gravity) or their symbols. No links or markdown.\n"
        "- Stay in character and consistent with your prior opinions; if you change your mind on a subject, say so "
        "plainly in change_note and set supersedes to the prior opinion.",
    ) if x)
    parts = []
    if memory_block.strip():
        parts.append("YOUR PRIOR OPINIONS & MEMORY (opinions, not evidence; facts come only from FACTS PACKET):\n"
                     + memory_block.strip())
    if relationship_block.strip():
        parts.append("YOUR BIASES (how you feel about people; let it colour a take, don't announce it):\n"
                     + relationship_block.strip())
    parts.append(f"SEASON CALL PHASE: {season_call_phase}" if season_call_phase else "SEASON CALL PHASE: none")
    parts.append(f"FACTS PACKET (frozen as of publication Week {facts_packet.get('week')}; only these facts are "
                 "supported; fact_id values may be cited in source_fact_ids):\n"
                 + json.dumps(facts_packet, ensure_ascii=False, sort_keys=True, indent=1, default=str))
    parts.append(_output_contract(cfg))
    parts.append("Write your JSON card now.")
    return system, "\n\n".join(parts)


# ------------------------------------------------------------------------------------------------ parsing ---

def parse_card_json(raw: str):
    """The JSON object in a model reply (fences and stray text allowed), or None. Does not require a `text` key."""
    t = (raw or "").strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t, flags=re.I).strip()
    if "{" not in t or "}" not in t:
        return None
    start, end = t.find("{"), t.rfind("}")
    try:
        obj = json.loads(t[start:end + 1])
    except (ValueError, TypeError):
        return None
    return obj if isinstance(obj, dict) else None


# ------------------------------------------------------------------------------------------------ validator ---

_NUM_RE = re.compile(r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)")
_COMPOUND_RE = re.compile(r"\b\d{1,3}-\d{1,3}(?:-\d{1,3})?\b")
_MONEY_RE = re.compile(r"\$\s?\d[\d,]*(?:\.\d+)?\s?(?:m|mil|million|k|thousand|b|billion)?\b", re.I)
_TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9'’.-]*")


def _num_key(value: str) -> str:
    s = str(value).replace(",", "")
    try:
        f = float(s)
    except ValueError:
        return s
    if f.is_integer():
        return str(int(f))
    return str(f).rstrip("0").rstrip(".")


def _tokens(text: str) -> list:
    return [_clean_token(t) for t in _TOKEN_RE.findall(text or "")]


def _clean_token(tok: str) -> str:
    return tok.lower().replace("’", "'").strip(".'")


def _sentence_split(text: str) -> list:
    return [s for s in re.split(r"(?<=[.!?])\s+|\n+", text or "") if s.strip()]


def _groundedness_evidence(packet: dict, ent: dict) -> str:
    """Groundedness-shaped evidence built only from the packet: head coaches, players and press transcripts."""
    chunks = []
    for p in packet.get("press") or []:
        if not isinstance(p, dict):
            continue
        ex = [{"question": x.get("question") or "", "answer": x.get("answer") or ""}
              for x in (p.get("exchanges") or []) if isinstance(x, dict) and x.get("answer")]
        if p.get("opening"):
            ex = [{"question": "", "answer": p["opening"]}] + ex
        if ex:
            chunks.append({"subject": p.get("subject") or p.get("head_coach") or "",
                           "team": p.get("team"), "exchanges": ex})
    if chunks:
        chunks = [{"press_conference": c} for c in chunks]
    for tid, t in ent["teams"].items():
        if t.get("head_coach"):
            chunks.append({"head_coach": t["head_coach"], "team": t.get("full_name"), "team_abbr": t.get("abbr")})
    for c in ent["coaches"].values():
        if c.get("name"):
            t = ent["teams"].get(c.get("team_id"))
            chunks.append({"head_coach": c["name"], "team": (t or {}).get("full_name") or (t or {}).get("abbr")})
    players = [{"name": p.get("name"), "position": p.get("position"), "team_abbr": p.get("team_abbr")}
               for p in ent["players"].values() if p.get("name")]
    for p in packet.get("players") or []:
        if isinstance(p, dict) and p.get("name") and not any(x["name"] == p["name"] for x in players):
            players.append({"name": p["name"], "position": p.get("position"), "team": p.get("team")})
    if players:
        chunks.append({"players": players})
    return json.dumps(chunks, ensure_ascii=False, default=str)


def _factual_view(obj):
    """Packet without id keys (``*_id``, ``id``, fact_id(s)): ids and fact-id strings are identifiers, never
    stat/number support for a take."""
    if isinstance(obj, dict):
        return {k: _factual_view(v) for k, v in obj.items()
                if k not in ("id", "fact_id", "fact_ids") and not str(k).endswith("_id")}
    if isinstance(obj, list):
        return [_factual_view(v) for v in obj]
    return obj


def _fact_values(obj, out: list):
    """Every factual string/scalar value in the packet (keys are not facts; id fields are removed upstream)."""
    if isinstance(obj, dict):
        for v in obj.values():
            _fact_values(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _fact_values(v, out)
    elif isinstance(obj, bool) or obj is None:
        return
    elif isinstance(obj, (int, float)):
        out.append(str(obj))
    elif isinstance(obj, str):
        out.append(obj)


def validation_context(packet: dict) -> dict:
    from newsroom.social_writer import allowed_money
    from newsroom import groundedness
    ent = entities_from_packet(packet)
    vals = []
    _fact_values(_factual_view(packet), vals)
    fact_text = "\n".join(vals)
    lower = fact_text.lower()
    tokens = {_clean_token(t) for t in _TOKEN_RE.findall(lower)}
    for typ in ("team", "coach", "player"):
        for key, val in (ent.get("alias_" + typ) or {}).items():
            tokens |= {_clean_token(t) for t in key.split() if t}
    for t in ent["teams"].values():
        for v in (t.get("city"), t.get("nickname"), t.get("full_name"), t.get("abbr")):
            if v:
                tokens |= {_clean_token(x) for x in str(v).split() if x}
    numbers = {_num_key(m) for m in _NUM_RE.findall(fact_text)}
    compounds = {m.group(0) for m in _COMPOUND_RE.finditer(fact_text)}
    evidence = _groundedness_evidence(packet, ent)
    qctx = groundedness.build_evidence_context(evidence)
    return {
        "packet": packet, "entities": ent, "packet_text": fact_text, "lower": lower, "tokens": tokens,
        "numbers": numbers, "compounds": compounds, "money": allowed_money(fact_text), "fact_ids": ent["fact_ids"],
        "evidence": evidence, "quote_ctx": qctx, "quotes_ev": evidence,
        "position_tokens": {p for p in POSITIONS if re.search(rf"\b{p}\b", fact_text)},
    }


def _mentions_known_entity(pkt_ctx: dict, text: str) -> bool:
    low = " " + _norm(text) + " "
    for typ in ("team", "coach", "player"):
        for key, val in (pkt_ctx["entities"].get("alias_" + typ) or {}).items():
            if key and f" {key} " in low:
                return True
    return False


def _entity_ids_in_text(pkt_ctx: dict, text: str, typ: str) -> set:
    out = set()
    low = " " + _norm(text) + " "
    for key, val in (pkt_ctx["entities"].get("alias_" + typ) or {}).items():
        if val[0] == typ and key and (f" {key} " in low or (len(key) > 3 and key in low)):
            out.add(val[1])
    return out


def _check_numbers(text: str, pkt_ctx: dict) -> list:
    issues = []
    # money first, then remove money spans so their digits are still checked numerically too
    for m in _MONEY_RE.finditer(text):
        from newsroom.social_writer import money_values
        vals = money_values(m.group(0))
        if any(v not in pkt_ctx["money"] for v in vals):
            issues.append({"kind": "unsupported_money", "detail": f"dollar figure not in facts packet: {m.group(0).strip()}"})
    without_money = _MONEY_RE.sub(" ", text)
    for m in _COMPOUND_RE.finditer(without_money):
        if m.group(0) not in pkt_ctx["compounds"]:
            issues.append({"kind": "unsupported_number", "detail": f"score/record not in facts packet: {m.group(0)}"})
    for m in _NUM_RE.finditer(without_money):
        tok = m.group(1)
        # skip the pieces of a compound already checked
        if any(m.start() >= cm.start() and m.end() <= cm.end() for cm in _COMPOUND_RE.finditer(without_money)):
            continue
        if _num_key(tok) not in pkt_ctx["numbers"]:
            issues.append({"kind": "unsupported_number", "detail": f"number not in facts packet: {tok}"})
    return issues


def _candidate_proper_names(text: str) -> list:
    out = []
    for sent in _sentence_split(text):
        toks = re.findall(r"[A-Za-z][A-Za-z0-9'’.-]*", sent)
        for i, raw in enumerate(toks):
            word = raw.strip(".'’-")
            if not word or len(word) < 2:
                continue
            at_start = i == 0
            if word.isupper() and len(word) >= 2 and word not in ("I", "A", "AM", "PM", "TV", "II", "III", "IV", "V"):
                out.append(word)
            elif word[0].isupper() and not at_start:
                out.append(word)
            elif word[0].isupper() and at_start and i + 1 < len(toks) and toks[i + 1][:1].isupper() \
                    and toks[i + 1].lower() not in COMMON_WORDS:
                # a multi-word proper name opening a sentence ("Patrick Mahomes ..."): check both words
                out.append(word)
    return out


def _name_supported(low: str, pkt_ctx: dict) -> bool:
    tokens = pkt_ctx["tokens"]
    if low in tokens:
        return True
    if low.endswith("'s") and low[:-2] in tokens:
        return True
    if low.endswith("s") and low[:-1] in tokens:
        return True
    if "-" in low and all(p in tokens or (p.endswith("s") and p[:-1] in tokens) for p in low.split("-") if p):
        return True
    return False


def _looks_name(word: str) -> bool:
    low = word.lower()
    if low in COMMON_WORDS or low in NAME_VERBS:
        return False
    return len(word) >= 3


def _check_names(text: str, pkt_ctx: dict, config: dict) -> list:
    issues = []
    stop = set(COMMON_WORDS) | {"nfl", "nfc", "afc", "mvp", "opoy", "dpoy", "roy", "ir", "pup", "ot", "fg", "td",
                                 "int", "ints", "xp", "qb", "rb", "hb", "wr", "te", "fb", "lt", "lg", "rg", "rt",
                                 "le", "re", "dt", "nt", "cb", "fs", "ss", "db", "ls", "k", "p", "mi", "la", "ny",
                                 "sf", "tb", "gb", "kc", "lv", "no", "ne", "jax", "hou", "ind", "ten", "den",
                                 "pit", "cin", "cle", "bal", "buf", "mia", "dal", "phi", "was", "nyg", "nyj",
                                 "atl", "car", "tb", "ari", "lar", "sea", "det", "min", "chi"}
    stop |= {p.lower() for p in POSITIONS}
    for word in _candidate_proper_names(text):
        low = _clean_token(word)
        if low in stop:
            continue
        if word.isupper() and len(word) <= 4 and low in stop:
            continue
        if not _name_supported(low, pkt_ctx):
            issues.append({"kind": "unsupported_name", "detail": f"name/team/term not in facts packet: {word}"})
    return issues


QUOTE_PROVENANCE = frozenset({
    "transcript", "invented_head_coach", "invented_named", "evidence_backed",
    "anonymous_texture", "unattributed",
})
_UNSUPPORTED_QUOTE_CHARS = frozenset(
    "\u201e\u201f\u00ab\u00bb\u2039\u203a\u201a\u201b\u300c\u300d\u300e\u300f\uff02\uff07"
    "\u2032\u2033\u2035\u2036\u0060\u00b4\u301d\u301e\u301f\ufe41\ufe42\uff62\uff63"
    "\u02b9\u02ba\u02bb\u02bc\u02bd"
)
_QUOTE_PAIRS = {'"': '"', "\u201c": "\u201d", "'": "'", "\u2018": "\u2019"}


def _unsupported_quote_mark(ch: str) -> bool:
    if ch in _UNSUPPORTED_QUOTE_CHARS:
        return True
    if ch in "\"'“”‘’":
        return False
    import unicodedata
    return unicodedata.category(ch) in ("Pi", "Pf")


def _parse_quote_spans(text: str):
    """Parse balanced supported quote marks (straight/curly single and double), across newlines.

    Returns ``(spans, error)``; unsupported, unbalanced, mismatched or nested marks fail closed.
    Straight/curly apostrophes inside words never open or close a span.
    """
    s = text or ""
    spans, state, i, n = [], None, 0, len(s)
    while i < n:
        ch = s[i]
        if _unsupported_quote_mark(ch):
            return [], "unsupported quote mark"
        prev = s[i - 1] if i > 0 else ""
        nxt = s[i + 1] if i + 1 < n else ""
        between_alnum = prev.isalnum() and nxt.isalnum()
        if state is None:
            if ch in ('"', "\u201c"):
                state = (i, ch, _QUOTE_PAIRS[ch])
            elif ch in ("'", "\u2018", "\u2019"):
                if ch in ("'", "\u2019", "\u2018") and (between_alnum or (prev.isalnum() and not nxt.isalnum())):
                    i += 1
                    continue
                if ch == "\u2019":
                    return [], "unbalanced closing quote"
                if not nxt or nxt.isspace():
                    return [], "unbalanced quote"
                state = (i, ch, _QUOTE_PAIRS[ch])
            elif ch == "\u201d":
                return [], "unbalanced closing quote"
        else:
            start, opener, closer = state
            if ch == closer:
                if closer in ("'", "\u2019") and between_alnum:
                    i += 1
                    continue
                inner = s[start + 1:i].strip()
                if not inner:
                    return [], "empty quote"
                spans.append({"start": start, "end": i + 1, "raw": s[start:i + 1], "text": inner})
                state = None
            elif ch in ('"', "\u201c", "\u201d"):
                return [], "mismatched or nested quote mark"
            elif ch in ("'", "\u2018", "\u2019"):
                if between_alnum:
                    i += 1
                    continue
                return [], "nested quote mark"
        i += 1
    if state is not None:
        return [], "unclosed quote"
    return spans, ""


def _quote_spans(text: str) -> list:
    """Every quoted span in ``text`` including short one-word/curly/newline quotes."""
    return _parse_quote_spans(text)[0]


def _resolve_head_coach_key(who, pkt_ctx: dict, groundedness):
    """Resolve a coach speaker (including role phrases like "our coach") to a transcript key."""
    ctx = pkt_ctx.get("quote_ctx") or {}
    coaches = ctx.get("head_coaches") or set()
    key = (who or {}).get("speaker_key") or ""
    name = (who or {}).get("speaker") or ""
    if key in coaches:
        return key, name or ctx.get("display", {}).get(key, "")
    if name or key:
        nkey = groundedness._norm(name or key)
        if nkey in coaches:
            return nkey, ctx.get("display", {}).get(nkey, name or nkey)
        if len(nkey.split()) == 1:
            matches = [p for p in coaches if nkey in p.split()]
        else:
            matches = [p for p in coaches if p.split()[-1] == nkey.split()[-1]]
        if len(matches) == 1:
            return matches[0], ctx.get("display", {}).get(matches[0], name or nkey)
    if (who or {}).get("speaker_kind") != "head_coach":
        return key, name
    cand = sorted(coaches)
    if len(cand) == 1:
        return cand[0], ctx.get("display", {}).get(cand[0], name)
    pkt = pkt_ctx.get("packet") or {}
    yt = pkt.get("your_team") or {}
    tid = yt.get("team_id")
    own = []
    for c in pkt.get("coaches") or []:
        if isinstance(c, dict) and tid is not None and c.get("team_id") == tid and c.get("name"):
            own.append(groundedness._norm(c["name"]))
    own = list(dict.fromkeys(own))
    if len(own) == 1 and (not coaches or own[0] in coaches):
        return own[0], ctx.get("display", {}).get(own[0], name)
    for p in (yt.get("press") or pkt.get("press") or []):
        if isinstance(p, dict) and p.get("subject_type") == "coach" and p.get("subject"):
            k = groundedness._norm(p["subject"])
            if k in coaches:
                return k, p["subject"]
    return key, name


def _transcript_matches(quote_text: str, speaker_key: str, pkt_ctx: dict, groundedness) -> bool:
    """Verbatim transcript match for one coach; an ellipsis may not drop a negation from the entry."""
    if not speaker_key:
        return False
    ctx = pkt_ctx.get("quote_ctx") or {}
    corpus = (ctx.get("transcript_by_speaker") or {}).get(speaker_key) or []
    segments = groundedness._quote_segments(quote_text)
    if not segments or not corpus:
        return False
    neg = getattr(groundedness, "_NEGATION_TOKENS", frozenset())
    quote_tokens = set(" ".join(segments).split())
    for entry in corpus:
        if not entry or not groundedness._matches_corpus(quote_text, [entry]):
            continue
        if len(segments) > 1 and (set(entry.split()) & neg) - quote_tokens:
            continue
        return True
    return False


def _previous_sentence_before(text: str, span_start: int) -> str:
    """The last complete sentence before ``span_start`` (or the sentence-in-progress prefix's prior one)."""
    prefix = (text or "")[:max(0, int(span_start))]
    parts, last = [], 0
    for m in re.finditer(r"(?<=[.!?])[\"'”’]?\s+|\n+", prefix):
        if m.start() > last:
            parts.append(prefix[last:m.start()])
        last = m.end()
    if last < len(prefix) and prefix[last:].strip():
        return parts[-1].strip() if parts else ""
    return parts[-1].strip() if parts else ""


def _explicit_quote_provenance(text: str, pkt_ctx: dict, spans: list, groundedness) -> list:
    """Attribute every quoted span with the groundedness helpers directly, bypassing its speech-length filter.
    The previous sentence is the real previous sentence, so pronoun attribution works on the first quote."""
    ctx = pkt_ctx.get("quote_ctx") or {}
    # Quote placeholders stay non-whitespace so sentence boundaries never merge across a blanked span.
    chars = list(text or "")
    for q in spans:
        for i in range(max(0, q["start"]), min(len(chars), q["end"])):
            if chars[i] != "\n":
                chars[i] = "x"
    masked = "".join(chars)
    out = []
    for idx, q in enumerate(spans):
        prev_sentence = _previous_sentence_before(text, q["start"])
        who = groundedness._resolve_speaker(text, masked, q, prev_sentence, ctx, ledger_index=None) or {}
        kind = who.get("speaker_kind")
        if kind == "named_person":
            ckey, cname = _resolve_head_coach_key(who, pkt_ctx, groundedness)
            if ckey and ckey != (who.get("speaker_key") or "") and ckey in (ctx.get("head_coaches") or set()):
                who = {**who, "speaker_key": ckey, "speaker": cname or who.get("speaker")}
                kind = "head_coach"
        segments = groundedness._quote_segments(q["text"])
        if kind == "head_coach":
            ckey, cname = _resolve_head_coach_key(who, pkt_ctx, groundedness)
            if ckey:
                who = {**who, "speaker_key": ckey, "speaker": cname or who.get("speaker")}
            ok = bool(segments) and _transcript_matches(q["text"], who.get("speaker_key") or "", pkt_ctx, groundedness)
            prov, voiced = ("transcript" if ok else "invented_head_coach"), bool(ok)
        elif kind == "named_person":
            ok = bool(segments) and groundedness._matches_speaker_evidence(q["text"], who, ctx)
            prov, voiced = ("evidence_backed" if ok else "invented_named"), bool(ok)
        elif kind in ("anonymous", "unnamed_role"):
            ok = bool(segments) and groundedness._matches_corpus(q["text"], ctx.get("generic_chunks") or [])
            prov, voiced = "anonymous_texture", bool(ok)
        elif kind == "unattributed":
            ok = bool(segments) and groundedness._matches_corpus(q["text"], [ctx.get("full_norm") or ""])
            prov, voiced = "unattributed", bool(ok)
        else:
            prov, voiced = "unknown", False
        out.append({"quote": q["text"], "speaker": who.get("speaker"), "speaker_kind": kind,
                    "provenance": prov, "voiced_safe": voiced})
    return out


def _normalize_quote_item(item, pkt_ctx: dict, groundedness):
    """Align analyzer coach provenance with resolved role keys and the no-dropped-negation transcript rule."""
    if not isinstance(item, dict):
        return item
    prov = item.get("provenance")
    kind = item.get("speaker_kind")
    quote_text = item.get("quote") or ""
    ctx = pkt_ctx.get("quote_ctx") or {}
    if prov == "transcript" and (kind == "head_coach" or groundedness._norm(item.get("speaker") or "")
                                 in (ctx.get("head_coaches") or set())):
        who = {"speaker_kind": "head_coach", "speaker": item.get("speaker"), "speaker_key": ""}
        ckey, _ = _resolve_head_coach_key(who, pkt_ctx, groundedness)
        if not _transcript_matches(quote_text, ckey, pkt_ctx, groundedness):
            return {**item, "provenance": "invented_head_coach", "voiced_safe": False}
        return item
    if prov == "invented_head_coach" and kind == "head_coach":
        who = {"speaker_kind": "head_coach", "speaker": item.get("speaker"), "speaker_key": ""}
        ckey, _ = _resolve_head_coach_key(who, pkt_ctx, groundedness)
        if ckey and _transcript_matches(quote_text, ckey, pkt_ctx, groundedness):
            return {**item, "provenance": "transcript", "voiced_safe": True}
    return item


def _quote_is_speech_like(text: str, span: dict, groundedness) -> bool:
    inner = span.get("text") or ""
    if groundedness._speech_like_content(inner):
        return True
    before = (text or "")[max(0, span.get("start", 0) - 180):span.get("start", 0)]
    after = (text or "")[span.get("end", 0):span.get("end", 0) + 120]
    try:
        return bool(groundedness._ledger_direct_context(before, after, inner))
    except Exception:
        return False


def _take_mentions_head_coach(text: str, pkt_ctx: dict) -> bool:
    ctx = pkt_ctx.get("quote_ctx") or {}
    low = " " + re.sub(r"[^a-z0-9' ]+", " ", (text or "").lower()) + " "
    for key in ctx.get("head_coaches") or set():
        for tok in str(key).split():
            if len(tok) >= 3 and f" {tok} " in low:
                return True
    return bool(re.search(r"\b(?:head\s+coach|our\s+coach|the\s+coach|coach)\b", text or "", re.I))


def _check_quotes(text: str, pkt_ctx: dict) -> tuple:
    """T-13 quote provenance: (issues, voiced_safe). Head-coach speech must be verbatim transcript (short,
    one-word, curly and newline quotes included; balanced supported marks required); invented named quotes are
    texture (voiced_safe False); unattributed speech-like quotes next to a head-coach mention are rejected;
    transcript/evidence-backed quotes are voiced_safe True. Attribution is checked explicitly for every quoted
    span independent of the analyzer's speech-length heuristic; a missing analyzer result, unknown provenance,
    unparsed quote marks or analyzer exception fails closed."""
    from newsroom import groundedness
    issues, voiced_safe = [], True

    spans, parse_error = _parse_quote_spans(text)
    if parse_error:
        return [{"kind": "quote_unparsed", "detail": f"quote marks could not be parsed: {parse_error}"}], False

    def _span_for(item):
        quote = str(item.get("quote") or "")[:300]
        for sp in spans:
            if sp.get("text") == quote or quote and quote in sp.get("text", ""):
                return sp
        return None

    def flag(item, span=None):
        nonlocal voiced_safe
        if not isinstance(item, dict):
            issues.append({"kind": "quote_check_failed", "detail": "quote analysis returned an invalid result"})
            voiced_safe = False
            return
        prov = item.get("provenance")
        if prov not in QUOTE_PROVENANCE:
            issues.append({"kind": "quote_provenance_unknown", "detail": "quote provenance is not recognized"})
            voiced_safe = False
        elif prov == "invented_head_coach":
            sp = span or _span_for(item)
            speech_like = _quote_is_speech_like(text, sp, groundedness) if sp is not None else \
                groundedness._speech_like_content(str(item.get("quote") or ""))
            if not speech_like:
                voiced_safe = False
                return
            issues.append({"kind": "head_coach_quote",
                           "detail": f"head-coach quote not in press transcript: "
                                     f"{str(item.get('quote', ''))[:120]}"})
            voiced_safe = False
        elif not item.get("voiced_safe"):
            voiced_safe = False

    try:
        quotes = groundedness.analyze_quotes(text, pkt_ctx["quotes_ev"], ctx=pkt_ctx["quote_ctx"])
        if not isinstance(quotes, list):
            raise TypeError("analyze_quotes did not return a list")
        id_issues = groundedness.analyze_identity(text, pkt_ctx["quote_ctx"]) or []
        rec_issues = groundedness.analyze_records(text, pkt_ctx["quote_ctx"]) or []
        extracted = groundedness.extract_quotes(text) or []
    except Exception:
        return [{"kind": "quote_check_failed",
                 "detail": "T-13 quote/identity/record analysis failed (fail closed)"}], False

    explicit = []
    if spans:
        try:
            explicit = _explicit_quote_provenance(text, pkt_ctx, spans, groundedness)
        except Exception:
            return [{"kind": "quote_check_failed",
                     "detail": "explicit quote attribution failed (fail closed)"}], False

    covered = set()
    aligned = (len(quotes) == len(extracted) and all(
        isinstance(q, dict) and isinstance(e, dict) and "start" in e and "end" in e
        for q, e in zip(quotes, extracted)))
    for idx, item in enumerate(quotes):
        item = _normalize_quote_item(item, pkt_ctx, groundedness)
        flag(item)
        if aligned:
            covered.add((extracted[idx]["start"], extracted[idx]["end"]))
    missing = [s for s in spans if (s["start"], s["end"]) not in covered]
    if missing:
        by_key = {(s["start"], s["end"]): item for s, item in zip(spans, explicit)}
        for span in missing:
            item = _normalize_quote_item(by_key.get((span["start"], span["end"]), {"provenance": "unknown"}),
                                         pkt_ctx, groundedness)
            flag(item, span)
    # A take that names/refers to a head coach cannot carry speech-like quotes that are neither that coach's
    # transcript nor clearly another named speaker's (even when attribution stayed unattributed).
    if explicit and _take_mentions_head_coach(text, pkt_ctx):
        coaches = (pkt_ctx.get("quote_ctx") or {}).get("head_coaches") or set()
        for span, info in zip(spans, explicit):
            if not _quote_is_speech_like(text, span, groundedness):
                continue
            prov = info.get("provenance")
            kind = info.get("speaker_kind")
            if prov == "transcript" and info.get("voiced_safe"):
                continue
            if kind == "named_person":
                skey = groundedness._norm(info.get("speaker") or "")
                toks = skey.split()
                is_alias = bool(skey) and (skey in coaches or any(
                    t in p.split() for p in coaches for t in toks if len(t) >= 3))
                if skey and not is_alias:
                    continue          # clearly another named speaker (legal texture, voiced_safe False)
            inner = span.get("text") or ""
            if any(i.get("kind") == "head_coach_quote" and inner[:120] in str(i.get("detail", ""))
                   for i in issues):
                continue
            issues.append({"kind": "head_coach_quote",
                           "detail": "speech-like quote near a head coach is not a transcript quote or another "
                                     f"speaker's: {inner[:120]}"})
            voiced_safe = False
    for issue in list(id_issues) + list(rec_issues):
        if isinstance(issue, dict) and str(issue.get("verdict", "")).upper() == "CONTRADICTED":
            issues.append({"kind": "groundedness_" + str(issue.get("category") or "issue"),
                           "detail": str(issue.get("claim") or "")[:200]})
    return issues, voiced_safe


def _check_status_and_transactions(text: str, pkt_ctx: dict) -> list:
    issues = []
    low = text.lower()
    p_low = pkt_ctx["lower"]
    # status words: any asserted status must appear in the packet
    for word in STATUS_WORDS:
        if re.search(rf"(?<![a-z]){re.escape(word.lower())}(?![a-z])", low):
            if word.lower() == "active":
                continue
            if word.lower() not in p_low and _norm(word) not in _norm(pkt_ctx["packet_text"]):
                issues.append({"kind": "unsupported_status", "detail": f"status not in facts packet: {word}"})
    # records claim: require the packet to mention records when a record is asserted
    if re.search(r"\b(?:broke|breaks|set|sets|new|all-time|franchise|nfl|single-season|league)\s+record\b|\brecord\s+(?:holder|book|for)\b", low):
        if "record" not in p_low:
            issues.append({"kind": "unsupported_record", "detail": "record claim without record facts in the packet"})
    # done-deal wording against a rumor (or with no executed trade/move)
    done = DONE_DEAL_WORDS.search(text)
    if done:
        rumor_teams, rumor_players, rumor_text = set(), set(), ""
        for r in pkt_ctx["packet"].get("rumors") or []:
            rumor_teams |= set(r.get("teams") or [])
            rumor_text += " " + (r.get("line") or "") + " " + " ".join(r.get("named") or [])
            rumor_players |= _entity_ids_in_text(pkt_ctx, r.get("line") or "", "player")
        mentioned_teams = _entity_ids_in_text(pkt_ctx, text, "team")
        mentioned_players = _entity_ids_in_text(pkt_ctx, text, "player")
        executed_teams, executed_players = set(), set()
        for t in pkt_ctx["packet"].get("trades") or []:
            executed_teams |= set(t.get("teams") or [])
            executed_players |= _entity_ids_in_text(pkt_ctx, t.get("line") or "", "player")
        for m in pkt_ctx["packet"].get("moves") or []:
            if m.get("team_id") is not None:
                executed_teams.add(m.get("team_id"))
            if m.get("player_id") is not None:
                executed_players.add(m.get("player_id"))
        if ((mentioned_teams & rumor_teams or mentioned_players & rumor_players)
                and not ((mentioned_teams & executed_teams) or (mentioned_players & executed_players))):
            issues.append({"kind": "rumor_as_done_deal", "detail": f"rumor worded as a done deal: {done.group(0)}"})
        elif not (mentioned_teams & executed_teams or mentioned_players & executed_players):
            issues.append({"kind": "unsupported_transaction", "detail": f"transaction not in facts packet: {done.group(0)}"})
    # other transaction words: require the packet to have at least one fact containing the stem
    for word, stems in TRANSACTION_WORDS.items():
        if word in ("traded", "acquired"):
            continue
        if re.search(rf"\b{re.escape(word)}\b", low):
            if not any(stem in p_low for stem in stems):
                issues.append({"kind": "unsupported_transaction", "detail": f"transaction word not in facts packet: {word}"})
    return issues


def _check_positions(text: str, pkt_ctx: dict) -> list:
    issues = []
    # every position token must exist in the packet
    for pos_tok in re.findall(r"\b(" + "|".join(POSITIONS) + r")\b", text):
        if pos_tok not in pkt_ctx["position_tokens"] and not re.search(rf"\b{pos_tok}\b", pkt_ctx["packet_text"]):
            issues.append({"kind": "unsupported_position", "detail": f"position not in facts packet: {pos_tok}"})
    # role/position adjacent to a known player name must match the packet's recorded position
    pos_alt = "|".join(POSITIONS)
    for p in pkt_ctx["entities"]["players"].values():
        name = p.get("name") or ""
        if not name:
            continue
        full_re = re.escape(name).replace(r"\ ", r"\s+")
        pats = [
            re.compile(rf"\b({pos_alt})\s+{full_re}\b", re.I),
            re.compile(rf"\b{full_re}\s*[,(]\s*(?:a\s+|an\s+|the\s+)?({pos_alt})\b", re.I),
            re.compile(rf"\b{full_re}\s+(?:is|was|plays|played|lined\s+up\s+as)\s+(?:a\s+|an\s+|the\s+)?({pos_alt})\b", re.I),
        ]
        for pat in pats:
            for m in pat.finditer(text):
                pos = m.group(1)
                if p.get("position") and pos.upper() != str(p["position"]).upper():
                    issues.append({"kind": "unsupported_position",
                                   "detail": f"{name} is a {p.get('position')}, not a {pos.upper()}"})
        for m in re.finditer(rf"\bcoach\s+{full_re}\b", text, re.I):
            if not any(_norm(c.get("name")) == _norm(name) for c in pkt_ctx["entities"]["coaches"].values()):
                issues.append({"kind": "unsupported_name", "detail": f"{name} is not a coach in the facts packet"})
    return issues


def _validate_pick(pick, pkt_ctx: dict, config: dict):
    if pick in (None, {}, False, "") or not config.get("pick_enabled", True):
        return None, []
    if not isinstance(pick, dict):
        return None, [{"kind": "invalid_pick", "detail": "pick must be an object or null"}]
    gid = _int_or_none(pick.get("game_id"))
    games = {int(g["game_id"]): g for g in pkt_ctx["packet"].get("preview_games") or [] if g.get("game_id") is not None}
    g = games.get(gid)
    if not g:
        return None, [{"kind": "invalid_pick", "detail": "pick game_id is not in preview_games"}]
    away, home = _int_or_none(g.get("away_team_id")), _int_or_none(g.get("home_team_id"))
    winner = _int_or_none(pick.get("winner_team_id"))
    if winner not in (away, home):
        # resolve winner by team name if ids not given
        w = _resolve_entity(pkt_ctx["entities"], "team", None, pick.get("winner") or pick.get("winner_name") or "")
        winner = w["id"] if w else None
    if winner not in (away, home):
        return None, [{"kind": "invalid_pick", "detail": "pick winner is not one of the two teams"}]
    conf = str(pick.get("confidence") or "lean").strip().lower()
    if conf not in PICK_CONFIDENCE:
        return None, [{"kind": "invalid_pick", "detail": f"pick confidence must be one of {PICK_CONFIDENCE}"}]
    score_raw = pick.get("score")
    winner_score = loser_score = None
    if score_raw not in (None, ""):
        m = re.fullmatch(r"\s*(\d{1,2})\s*[-–]\s*(\d{1,2})\s*", str(score_raw))
        if not m:
            return None, [{"kind": "invalid_pick", "detail": "pick score must be 'winner-loser' with 0-99 scores"}]
        hi, lo = int(m.group(1)), int(m.group(2))
        if hi <= lo:
            return None, [{"kind": "invalid_pick", "detail": "pick score must give the winner the higher score"}]
        winner_score, loser_score = hi, lo
    pick_type = "SCORE" if winner_score is not None else "WINNER"
    score_a = score_b = None
    if pick_type == "SCORE":
        score_a, score_b = (loser_score, winner_score) if winner == home else (winner_score, loser_score)
    return {
        "game_id": gid, "week": pkt_ctx["packet"].get("week"), "away_team_id": away, "home_team_id": home,
        "winner_team_id": winner, "winner_score": winner_score, "loser_score": loser_score,
        "score_a": score_a, "score_b": score_b, "confidence": conf, "label": conf, "pick_type": pick_type,
        "game": f"{g.get('away')} @ {g.get('home')}",
    }, []


def _nul_free(value) -> str:
    """Strip NUL bytes so one bad model string can never break a PostgreSQL write."""
    return str(value or "").replace("\x00", "")


def _content_checks(text: str, pkt_ctx: dict, config: dict):
    """Shared deterministic take-text checks: (issues, voiced_safe). Used for take text, change_note and call
    detail so no unchecked free-text field can persist rejected content."""
    issues = []
    if re.search(r"https?://|www\.|\*\*|^#+\s", text, re.I | re.M):
        issues.append({"kind": "format", "detail": "contains a link or markdown"})
    for pat, msg in FORBIDDEN_PATTERNS:
        if pat.search(text):
            issues.append({"kind": "forbidden_content", "detail": msg})
            break
    cliches = [p for p in (config.get("cliche_phrases") or []) if p and p.lower() in text.lower()]
    if cliches:
        issues.append({"kind": "cliche", "detail": f"stock phrase: {cliches[0]}"})
    issues += _check_numbers(text, pkt_ctx)
    issues += _check_names(text, pkt_ctx, config)
    issues += _check_positions(text, pkt_ctx)
    issues += _check_status_and_transactions(text, pkt_ctx)
    q_issues, voiced_safe = _check_quotes(text, pkt_ctx)
    issues += q_issues
    return issues, voiced_safe


def _validate_calls(calls, pkt_ctx: dict, account: dict, season_call_phase, config: dict):
    from newsroom.agent_memory import CALL_TYPES
    if calls is None or calls == []:
        return [], []
    if not season_call_phase:
        return [], []
    if not isinstance(calls, list):
        return [], [{"kind": "invalid_calls", "detail": "calls must be a list"}]
    role_caps = config.get("season_call_role_caps") or {"default": 1}
    role = account_role(account.get("archetype"))
    cap = role_caps.get(role)
    if cap is None:
        cap = role_caps.get(account.get("archetype"))
    if cap is None:
        cap = role_caps.get("default", 1)
    cap = max(0, int(cap))
    issues, out, seen = [], [], set()
    for c in calls:
        if not isinstance(c, dict):
            issues.append({"kind": "invalid_call", "detail": "call must be an object"})
            continue
        ctype = re.sub(r"[^A-Z_]", "", str(c.get("call_type") or "").upper().replace(" ", "_"))
        if ctype not in CALL_TYPES:
            issues.append({"kind": "invalid_call", "detail": f"unknown call_type: {c.get('call_type')}"})
            continue
        allowed_types = CALL_SUBJECT_TYPES.get(ctype) or ("player", "team", "coach")
        stype = str(c.get("subject_type") or "").strip().lower()
        if stype and stype not in allowed_types:
            issues.append({"kind": "invalid_call", "detail": f"{ctype} subject must be {allowed_types}"})
            continue
        cand_types = (stype,) if stype else allowed_types
        resolved = None
        for typ in cand_types:
            sid = _int_or_none(c.get("subject_id"))
            resolved = _resolve_entity(pkt_ctx["entities"], typ, sid,
                                       c.get("subject_name") or c.get("subject") or "")
            if resolved and resolved.get("id") is not None:
                break
            resolved = None
        if not resolved or resolved.get("id") is None:
            issues.append({"kind": "invalid_call", "detail": f"call subject not in facts packet: {c.get('subject') or c.get('subject_name')}"})
            continue
        key = (ctype, resolved["type"], resolved["id"])
        if key in seen:
            continue
        detail = _nul_free(c.get("detail") or "").strip()
        if detail:
            detail_issues, _voiced = _content_checks(detail, pkt_ctx, config)
            if detail_issues:
                for i in detail_issues:
                    issues.append({**i, "field": "calls"})
                continue
        seen.add(key)
        out.append({"call_type": ctype, "subject_type": resolved["type"], "subject_id": resolved["id"],
                    "subject_name": resolved["name"], "detail": detail[:200]})
    return out[:cap], issues


def _validate_about(about, pkt_ctx: dict):
    if not about:
        return []
    if not isinstance(about, list):
        return []
    out, seen = [], set()
    for item in about:
        if not isinstance(item, dict):
            continue
        typ = str(item.get("type") or "").strip().lower()
        if typ not in TARGET_TYPES:
            continue
        resolved = _resolve_entity(pkt_ctx["entities"], typ, _int_or_none(item.get("id")),
                                   item.get("name") or item.get("subject_name") or "")
        if not resolved or resolved.get("id") is None:
            continue
        lean = _int_or_none(item.get("lean"))
        if lean is None:
            try:
                lean = 1 if float(item.get("lean")) > 0 else -1 if float(item.get("lean")) < 0 else 0
            except (TypeError, ValueError):
                lean = 0
        lean = max(-1, min(1, lean))
        key = (typ, resolved["id"])
        if key in seen:
            continue
        seen.add(key)
        out.append({"type": typ, "id": resolved["id"], "name": resolved["name"], "lean": lean})
    return out


def account_role(archetype: str) -> str:
    arch = (archetype or "").upper()
    if arch == "DIE_HARD_FAN":
        return "fan"
    if arch == "BANDWAGON_FAN":
        return "bandwagon"
    if arch == "LOCAL_BEAT_REPORTER":
        return "beat"
    if arch in ("FANTASY_GURU", "BERRY", "YATES"):
        return "fantasy"
    if arch == "NFL_MEMES":
        return "meme"
    if arch == "DRAFT_SICKO":
        return "draft"
    if arch == "FORMER_PLAYER":
        return "former"
    if arch == "AGGREGATOR":
        return "aggregator"
    if arch == "STATS_DESK":
        return "stats"
    if arch in ("SCHEFTER_TWEET", "RAPOPORT"):
        return "insider"
    return "pundit"


def _validate_take(item, pkt_ctx: dict, config: dict, account: dict, prior_takes: list, corpus: list):
    issues = []
    if not isinstance(item, dict):
        return None, [{"kind": "invalid_take", "detail": "take must be an object"}], True
    text = _nul_free(item.get("text") or "").strip()
    voiced_safe = True
    field_issues = []
    if not text:
        return None, [{"kind": "empty_take", "detail": "take text is empty"}], True
    if len(text) > MAX_TAKE_CHARS:
        issues.append({"kind": "too_long", "detail": f"take is {len(text)} characters (max {MAX_TAKE_CHARS})"})
    content_issues, voiced_safe = _content_checks(text, pkt_ctx, config)
    issues += content_issues

    stype = str(item.get("subject_type") or "").strip().lower()
    if stype not in SUBJECT_TYPES:
        issues.append({"kind": "missing_subject", "detail": f"subject_type must be one of {SUBJECT_TYPES}"})
        return None, issues, voiced_safe
    sid = _int_or_none(item.get("subject_id"))
    sname = _nul_free(item.get("subject_name") or item.get("subject") or "").strip()
    team_id = None
    if stype != "league":
        resolved = _resolve_entity(pkt_ctx["entities"], stype, sid, sname)
        if not resolved:
            issues.append({"kind": "unsupported_subject", "detail": f"subject not in facts packet: {stype} {sid or sname}"})
            return None, issues, voiced_safe
        sid, sname = resolved.get("id"), resolved.get("name") or sname
        team_id = resolved.get("team_id")
        if stype == "team":
            team_id = sid
    else:
        sid, sname = None, "league"

    lean = item.get("lean", 0)
    if isinstance(lean, bool) or lean is None:
        lean = 0
    try:
        if isinstance(lean, float) and not float(lean).is_integer():
            raise ValueError
        lean = int(lean)
    except (TypeError, ValueError):
        issues.append({"kind": "invalid_lean", "detail": "lean must be -1, 0 or 1"})
        lean = 0
    if lean not in (-1, 0, 1):
        issues.append({"kind": "invalid_lean", "detail": "lean must be -1, 0 or 1"})
    conf = item.get("confidence")
    if conf is None or conf == "":
        conf = "medium"
    elif isinstance(conf, (int, float)) and not isinstance(conf, bool) and 0 <= conf <= 1:
        conf = "low" if conf < 0.4 else "medium" if conf < 0.7 else "high"
    else:
        conf = str(conf).strip().lower()
        if conf not in TAKE_CONFIDENCE:
            issues.append({"kind": "invalid_confidence", "detail": f"confidence must be one of {TAKE_CONFIDENCE}"})
            conf = "medium"
    facts = item.get("source_fact_ids")
    if facts is None:
        facts = []
    if not isinstance(facts, list):
        issues.append({"kind": "invalid_source_fact_ids", "detail": "source_fact_ids must be a list"})
        facts = []
    clean_facts = []
    for fid in facts:
        if not isinstance(fid, str) or fid not in pkt_ctx["fact_ids"]:
            issues.append({"kind": "unsupported_fact_id", "detail": f"source fact id not in facts packet: {fid}"})
        elif fid not in clean_facts:
            clean_facts.append(fid)
    change_note = _nul_free(item.get("change_note") or "").strip()[:300] or None
    if change_note:
        note_issues, _note_voiced = _content_checks(change_note, pkt_ctx, config)
        if note_issues:
            for i in note_issues:
                field_issues.append({**i, "field": "change_note"})
            change_note = None
    supersedes = _int_or_none(item.get("supersedes", item.get("supersedes_id")))
    if supersedes is not None and all(p.get("id") != supersedes for p in prior_takes or ()):
        issues.append({"kind": "invalid_supersedes", "detail": f"supersedes id not a prior take of yours: {supersedes}"})
        supersedes = None
    # change-of-mind rule: reversing a recent typed stance on the same subject needs a change note
    prior = None
    for p in prior_takes or ():
        if stype == "league":
            continue
        same = (p.get("subject_type") == stype and p.get("subject_id") is not None and sid is not None
                and p.get("subject_id") == sid) or (sname and _norm(p.get("subject_name")) == _norm(sname))
        if same:
            prior = p
            break
    if prior and lean and prior.get("lean") and lean * prior.get("lean") < 0:
        if not change_note and supersedes is None:
            issues.append({"kind": "unexplained_reversal",
                           "detail": f"reversed your Week {prior.get('week', '?')} take on {sname}; add change_note and supersedes"})
        else:
            supersedes = supersedes or prior.get("id")
    if re.search(r"^\s*[A-Za-z ]{2,12}:\s", text) and not re.match(r"^\s*(?:I|My|We|The|This|Nobody|Everyone)\b", text):
        issues.append({"kind": "format", "detail": "no label prefix in take text"})
    recent = [p.get("text") for p in (prior_takes or []) if p.get("text")]
    near_corpus = list(corpus or []) + recent
    if near_corpus:
        from newsroom.social_writer import too_similar
        if too_similar(text, near_corpus, threshold=float(config.get("similarity_threshold", 0.55))):
            issues.append({"kind": "too_similar", "detail": "too similar to another take this week or your recent takes"})
    if issues:
        return None, issues + field_issues, voiced_safe
    return {
        "text": text, "subject_type": stype, "subject_id": sid, "subject_name": sname, "lean": lean,
        "confidence": conf, "source_fact_ids": clean_facts, "voiced_safe": voiced_safe,
        "supersedes_id": supersedes, "change_note": change_note, "team_id": team_id,
        "player_id": sid if stype == "player" else None,
    }, field_issues, voiced_safe


def validate_card(raw, account: dict, packet: dict, prior_takes: list = None, corpus: list = None,
                  config: dict = None, season_call_phase: str = None, verifier=None,
                  pkt_ctx: dict = None) -> dict:
    """Deterministic validation of one model reply against its exact facts packet.

    Returns {"parsed", "card": normalized card dict, "issues": [...], "validation_status": ...,
    "voiced_safe": bool}. Only validated takes/pick/calls/about appear in ``card``; invalid text is never
    included. ``verifier`` is an optional bounded LLM verifier callable take -> (ok, reason), off by default.
    """
    cfg = merged_config(config)
    ctx = pkt_ctx or validation_context(packet)
    issues = []
    obj = parse_card_json(raw)
    if obj is None:
        return {"parsed": False, "card": None, "validation_status": "rejected",
                "issues": [{"kind": "invalid_json", "detail": "reply was not a JSON object"}], "voiced_safe": False,
                "warnings": []}
    max_takes = max(1, int(cfg.get("takes_per_account") or 2))
    raw_takes = obj.get("takes")
    if raw_takes is None:
        raw_takes = []
    if not isinstance(raw_takes, list):
        issues.append({"kind": "invalid_takes", "detail": "takes must be a list"})
        raw_takes = []
    if len(raw_takes) > max_takes:
        issues.append({"kind": "too_many_takes", "detail": f"wrote {len(raw_takes)} takes; max {max_takes}"})
    takes = []
    warnings = []
    any_unsafe = False
    for idx, item in enumerate(raw_takes[:max_takes]):
        take, t_issues, _voiced = _validate_take(item, ctx, cfg, account, prior_takes or [], list(corpus or []))
        if not _voiced:
            any_unsafe = True
        for i in t_issues:
            issues.append({**i, "take_index": idx})
        if take is not None and verifier is not None:
            try:
                ok, reason = verifier(take)
            except Exception:
                ok, reason = True, ""          # optional verifier fails open; deterministic check already passed
            if not ok:
                issues.append({"kind": "llm_verifier_rejected", "take_index": idx,
                               "detail": str(reason or "verifier rejected take")[:200]})
                take = None
        if take is not None:
            takes.append(take)
    if not takes:
        if not raw_takes:
            issues.append({"kind": "no_takes", "detail": "write at least one take"})
        elif not any(i.get("take_index") is None and i.get("kind") in ("invalid_json",) for i in issues):
            issues.append({"kind": "no_valid_takes", "detail": "no take passed validation"})
    pick, pick_issues = _validate_pick(obj.get("pick"), ctx, cfg)
    for i in pick_issues:
        issues.append({**i, "field": "pick"})
    calls, call_issues = _validate_calls(obj.get("calls"), ctx, account, season_call_phase, cfg)
    for i in call_issues:
        issues.append({**i, "field": "calls"})
    about = _validate_about(obj.get("about"), ctx)
    for n, take in enumerate(takes, 1):
        take["ordinal"] = n
    card = {
        "agent_id": account["agent_id"], "person_key": account.get("person_key") or account["agent_id"],
        "season": int(packet.get("season")), "week": int(packet.get("week")),
        "takes": takes, "pick": pick, "calls": calls, "about": about,
    }
    status = "validated" if (takes or pick or calls or about) else "empty"
    voiced_safe = (all(t.get("voiced_safe", True) for t in takes) and not any_unsafe) \
        if (takes or any_unsafe) else True
    return {"parsed": True, "card": card, "issues": issues, "validation_status": status,
            "voiced_safe": voiced_safe, "warnings": warnings}


# -------------------------------------------------------------------------------------------- LLM helpers ---

def _default_llm_fn(model: str, cfg: dict, client=None, provider=None):
    """Callable (prompt, label) -> text on the Go/Ollama seam (generate_text, source opinion_desk). The client
    is the Go SDK client; a caller injecting a fake client supplies `llm_fn` instead."""
    from engines.llm_provider import generate_text
    from newsroom import agent_memory

    def call(prompt: str, label: str = "") -> str:
        resolved = provider or agent_memory.model_provider(model=model, label="opinion_desk", source="opinion_desk")
        return generate_text(
            prompt=prompt, source="opinion_desk", label=label or "opinion_desk", model=model,
            provider=resolved, thinking_level=cfg.get("thinking_level"), temperature=cfg.get("temperature", 0.3),
            client=client,
        )
    return call


def _verifier_fn(llm_fn, packet: dict, account: dict, cfg: dict):
    """Optional bounded per-take verifier (only built when config llm_verifier is true; default off)."""
    def verify(take: dict):
        prompt = (
            "You verify one short opinion take against its frozen facts packet. Reject only a claim that contradicts "
            "the packet, invents a number/name/quote/injury/transaction, words a rumor as done, or names Madden/OVR/"
            "internal metrics. Opinions and predictions with no unsupported specifics pass.\n"
            f"TAKE: {take.get('text')}\nFACTS PACKET: {json.dumps(packet, ensure_ascii=False, sort_keys=True, default=str)}\n"
            'Return only JSON: {"ok": true|false, "reason": "short"}'
        )
        raw = llm_fn(prompt, f"opinion_desk verify {account.get('agent_id')}")
        obj = parse_card_json(raw)
        if not isinstance(obj, dict) or "ok" not in obj:
            return True, ""
        return bool(obj.get("ok")), str(obj.get("reason") or "")[:200]
    return verify


# ------------------------------------------------------------------------------------------- orchestration ---

def roster_cap(accounts: list, config: dict = None) -> list:
    """Accounts the run covers: all active accounts by default (configuration can cap or filter). Deterministic."""
    cfg = merged_config(config)
    ids = cfg.get("account_ids")
    out = list(accounts)
    if isinstance(ids, list):
        wanted = {str(x) for x in ids}
        out = [a for a in out if a.get("agent_id") in wanted]
    cap = cfg.get("max_accounts")
    if cap not in (None, "", 0):
        try:
            out = out[:max(0, int(cap))]
        except (TypeError, ValueError):
            pass
    return out


def apply_call_diversity(records: list, config: dict = None) -> int:
    """Cross-account season-call diversity: per (call_type, subject_type, subject_id), at most
    max(1, ceil(n_calling_accounts * season_call_diversity_share)) calls in the week. Returns dropped calls;
    mutates each record's card['calls']."""
    cfg = merged_config(config)
    share = cfg.get("season_call_diversity_share")
    if share is None or not records:
        return 0
    try:
        share = float(share)
    except (TypeError, ValueError):
        return 0
    callers = [r for r in records if (r.get("card") or {}).get("calls")]
    if not callers:
        return 0
    cap = max(1, int(math.ceil(len(callers) * share)))
    counts = {}
    dropped = 0
    for rec in callers:
        card = rec["card"]
        kept = []
        for call in card.get("calls") or []:
            key = (call.get("call_type"), call.get("subject_type"), call.get("subject_id"))
            if counts.get(key, 0) >= cap:
                dropped += 1
                continue
            counts[key] = counts.get(key, 0) + 1
            kept.append(call)
        card["calls"] = kept
    return dropped


def _feedback_prompt(prompt: str, issues: list) -> str:
    lines = []
    for issue in issues[:8]:
        detail = issue.get("detail") or issue.get("kind")
        idx = f" (take {issue['take_index'] + 1})" if issue.get("take_index") is not None else ""
        field = f" [{issue['field']}]" if issue.get("field") else ""
        lines.append(f"- {issue.get('kind')}{idx}{field}: {detail}")
    return (prompt + "\n\nYOUR PREVIOUS CARD WAS REJECTED BY THE FACTS VALIDATOR:\n" + "\n".join(lines) +
            "\nRegenerate the whole JSON card, fixing every flagged item. Use only FACTS PACKET.")


def _persist_issues(issues) -> list:
    """Only issue codes, take indices and field names may be persisted (never rejected text or reasons)."""
    out = []
    try:
        items = list(issues or [])
    except TypeError:
        return out
    for issue in items:
        if not isinstance(issue, dict):
            continue
        clean = {}
        kind = issue.get("kind")
        if isinstance(kind, str) and kind:
            clean["kind"] = kind[:64]
        idx = issue.get("take_index")
        if isinstance(idx, int) and not isinstance(idx, bool):
            clean["take_index"] = idx
        field = issue.get("field")
        if field in ("pick", "calls", "change_note"):
            clean["field"] = field
        if clean.get("kind") or "take_index" in clean or "field" in clean:
            out.append(clean)
    return out


def _persist_validation(validation) -> dict:
    """Persisted validation JSON keeps counts plus issue codes/indices only; detailed retry feedback stays
    transient."""
    if not isinstance(validation, dict):
        return {}
    clean = {}
    if "issues" in validation:
        clean["issues"] = _persist_issues(validation.get("issues"))
    for key in ("attempts", "takes", "calls", "about"):
        val = validation.get(key)
        if isinstance(val, int) and not isinstance(val, bool):
            clean[key] = val
    val = validation.get("pick")
    if isinstance(val, bool):
        clean["pick"] = val
    elif isinstance(val, int):
        clean["pick"] = bool(val)
    return clean


def run_cards(jobs: list, llm_fn, *, season: int, week: int, model: str = "", config: dict = None,
              season_call_phase: str = None, existing_cards=(), on_card=None, dry_run: bool = False) -> dict:
    """Pure orchestration of one publication week's account cards (no DB): parallel short calls, deterministic
    validation in account order, bounded regeneration with validator feedback, cross-account call diversity.
    jobs: [{"account", "system", "prompt", "packet", "packet_hash", "prior_takes"}]. Streams accepted records to
    ``on_card`` in account order when given. Returns {"records", "errors", "stats"}."""
    cfg = merged_config(config)
    max_attempts = max(1, int(cfg.get("max_attempts") or 1))
    workers = max(1, int(cfg.get("max_workers") or 1))
    existing = set(existing_cards or ())
    jobs = [j for j in jobs if j["account"]["agent_id"] not in existing]
    if dry_run:
        return {"records": [], "errors": [], "stats": {"accounts": len(jobs), "calls": 0, "dry_run": True}}
    if not jobs:
        return {"records": [], "errors": [], "stats": {"accounts": 0, "calls": 0}}
    accepted, errors = [], []
    corpus = []
    # Prior takes/corpus supplied by the caller are read from each job's `prior_takes`; weekly corpus is passed
    # through job["corpus"] (shared list) so retries and later accounts see newly accepted takes.
    if jobs and isinstance(jobs[0].get("corpus"), list):
        corpus = jobs[0]["corpus"]
    next_jobs = list(jobs)
    attempts_by_id = {}
    first_ctx_by_pid = {}

    def validate(job, raw):
        acct = job["account"]
        pkt = job.get("packet") if job.get("packet") is not None else job.get("packet_obj")
        verifier = _verifier_fn(llm_fn, pkt, acct, cfg) if cfg.get("llm_verifier") else None
        return validate_card(raw, acct, pkt, job.get("prior_takes") or [], corpus, cfg,
                             season_call_phase=season_call_phase, verifier=verifier)

    for attempt in range(1, max_attempts + 1):
        if not next_jobs:
            break
        prompts = [(_feedback_prompt(j["prompt"], j["previous_issues"]) if j.get("previous_issues")
                    else j["prompt"]) for j in next_jobs]
        raws = [None] * len(next_jobs)
        errs = [None] * len(next_jobs)

        def call_one(idx_job):
            idx, job = idx_job
            label = f"opinion_desk {job['account']['agent_id']}"
            try:
                return idx, llm_fn(prompts[idx], label), None
            except Exception as e:                           # provider error: fail-open for this account
                return idx, None, f"{type(e).__name__}: {e}"

        if workers <= 1 or len(next_jobs) == 1:
            results = [call_one((i, j)) for i, j in enumerate(next_jobs)]
        else:
            with concurrent.futures.ThreadPoolExecutor(max_workers=min(workers, len(next_jobs))) as ex:
                results = list(ex.map(call_one, list(enumerate(next_jobs))))
        for idx, raw, error in results:
            raws[idx], errs[idx] = raw, error
        retry = []
        for job, raw, error in zip(next_jobs, raws, errs):
            acct = job["account"]
            aid = acct["agent_id"]
            attempts_by_id[aid] = attempts_by_id.get(aid, 0) + 1
            if error is not None:
                errors.append({"agent_id": aid, "error": error, "attempts": attempts_by_id[aid]})
                continue
            res = validate(job, raw)
            issues = res.get("issues") or []
            if res.get("validation_status") == "rejected" and not res.get("parsed"):
                issues = issues or [{"kind": "invalid_json", "detail": "reply was not a JSON object"}]
            # any issue on a valid-take card means at least one take/pick/call was dropped: regenerate while attempts remain
            if issues and attempt < max_attempts:
                retry.append({**job, "previous_issues": issues})
                continue
            status = res.get("validation_status") or ("rejected" if not res.get("parsed") else "empty")
            card = res.get("card") or {
                "agent_id": aid, "person_key": acct.get("person_key") or aid, "season": season, "week": week,
                "takes": [], "pick": None, "calls": [], "about": []}
            # only normalized validated pieces are stored; raw rejected text is never stored
            if not res.get("parsed"):
                status = "rejected"
            elif not (card.get("takes") or card.get("pick") or card.get("calls") or card.get("about")):
                status = "empty"
            persisted_issues = _persist_issues(issues)
            record = {
                "agent_id": aid, "person_key": acct.get("person_key") or aid, "account": acct,
                "season": season, "week": week, "model": model or cfg.get("model"),
                "prompt_version": PROMPT_VERSION, "facts_packet_hash": job["packet_hash"],
                "card": card, "validation_status": status, "voiced_safe": bool(res.get("voiced_safe", True)),
                "issues": persisted_issues, "attempts": attempts_by_id[aid],
                "validation": _persist_validation({
                    "issues": persisted_issues, "attempts": attempts_by_id[aid],
                    "takes": len(card.get("takes") or []),
                    "pick": bool(card.get("pick")), "calls": len(card.get("calls") or []),
                    "about": len(card.get("about") or [])}),
            }
            accepted.append(record)
            for t in card.get("takes") or []:
                corpus.append(t["text"])
        next_jobs = retry
    dropped_calls = apply_call_diversity(accepted, cfg)
    if on_card is not None:
        for rec in accepted:
            on_card(rec)
    return {"records": accepted, "errors": errors, "stats": {
        "accounts": len(jobs), "calls": sum(attempts_by_id.values()), "diversity_dropped_calls": dropped_calls,
        "errors": len(errors), "accepted": len(accepted)}}


# ------------------------------------------------------------------------------------------------ DB layer ---

def _table_ready(cur) -> bool:
    try:
        cur.execute("SELECT to_regclass('public.opinion_desk_cards') IS NOT NULL AND "
                    "to_regclass('public.opinion_desk_takes') IS NOT NULL;")
        row = cur.fetchone()
        return bool(row and row[0])
    except Exception:
        return False


def load_desk_accounts(cur) -> list:
    cur.execute("""SELECT agent_id, archetype, assigned_team_id, handle, display_name, persistent_memory,
                          COALESCE(person_key, agent_id)
                   FROM agent_memories WHERE handle IS NOT NULL ORDER BY id""")
    out = []
    for r in cur.fetchall():
        out.append({"agent_id": r[0], "archetype": r[1], "team_id": r[2], "handle": r[3], "display_name": r[4],
                    "persistent_memory": r[5], "person_key": r[6] or r[0]})
    return out


def _load_prior_takes(cur, season: int, week: int, agent_ids: list) -> dict:
    out = {aid: [] for aid in agent_ids}
    try:
        cur.execute("""SELECT id, agent_id, subject_type, subject_id, subject_name, lean, text, week
                       FROM opinion_desk_takes
                       WHERE season = %s AND week < %s AND agent_id = ANY(%s)
                       ORDER BY agent_id, week DESC, id DESC""", (season, week, list(agent_ids)))
        for r in cur.fetchall():
            if len(out.get(r[1], [])) < 15:
                out[r[1]].append({"id": r[0], "subject_type": r[2], "subject_id": r[3], "subject_name": r[4],
                                  "lean": int(r[5] or 0), "text": r[6], "week": r[7]})
    except Exception:
        pass
    return out


def _load_week_corpus(cur, season: int, week: int) -> list:
    try:
        cur.execute("""SELECT text FROM agent_memory_entries
                       WHERE season = %s AND week = %s AND kind = 'TAKE' ORDER BY id""", (season, week))
        return [r[0] for r in cur.fetchall() if r and r[0]]
    except Exception:
        return []


def store_card(cur, record: dict, config: dict = None) -> dict:
    """Write one validated card's normalized pieces to the ledgers. Never writes article/post rows and never
    stores rejected text. Returns counts."""
    from newsroom import relationships
    cfg = merged_config(config)
    card = record.get("card") or {}
    aid = record["agent_id"]
    person = record.get("person_key") or aid
    season, week = int(record["season"]), int(record["week"])
    validation = _persist_validation(record.get("validation") or {})
    # Defense in depth: only a validated card's normalized pieces are ever written; rejected/empty cards store
    # provenance with no text/pick/call/about.
    validated = record.get("validation_status", "validated") == "validated"
    cur.execute("""INSERT INTO opinion_desk_cards
                   (agent_id, person_key, archetype, season, week, model, prompt_version, facts_packet_hash,
                    validation_status, voiced_safe, validation)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)
                   ON CONFLICT (agent_id, season, week) DO NOTHING RETURNING id""",
                (aid, person, record.get("archetype") or (record.get("account") or {}).get("archetype")
                 or (card.get("account") or {}).get("archetype"), season, week, record.get("model"),
                 record.get("prompt_version", PROMPT_VERSION), record.get("facts_packet_hash"),
                 record.get("validation_status", "validated"), bool(record.get("voiced_safe", True)),
                 json.dumps(validation, ensure_ascii=False, default=str)))
    row = cur.fetchone()
    if not row:
        return {"card_id": None, "takes": 0, "picks": 0, "calls": 0, "about": 0}
    card_id = row[0] if isinstance(row, (tuple, list)) else row
    counts = {"card_id": card_id, "takes": 0, "picks": 0, "calls": 0, "about": 0}
    takes = []
    if validated:
        for t in card.get("takes") or []:
            if not isinstance(t, dict) or not isinstance(t.get("text"), str):
                continue
            text = _nul_free(t["text"]).strip()
            if not text or len(text) > MAX_TAKE_CHARS:
                continue
            takes.append({**t, "text": text, "subject_name": _nul_free(t.get("subject_name") or "").strip() or None,
                          "change_note": _nul_free(t.get("change_note") or "").strip()[:300] or None})
    first_text = takes[0]["text"] if takes else ""
    for n, take in enumerate(takes, 1):
        cur.execute("""INSERT INTO agent_memory_entries (agent_id, season, week, kind, text, team_id, player_id)
                       VALUES (%s, %s, %s, 'TAKE', %s, %s, %s) RETURNING id""",
                    (aid, season, week, take["text"], take.get("team_id"), take.get("player_id")))
        mrow = cur.fetchone()
        mid = mrow[0] if isinstance(mrow, (tuple, list)) else mrow
        cur.execute("""INSERT INTO opinion_desk_takes
                       (card_id, agent_id, person_key, season, week, ordinal, memory_entry_id, text,
                        subject_type, subject_id, subject_name, lean, confidence, source_fact_ids, source,
                        facts_packet_hash, model, prompt_version, validation_status, voiced_safe,
                        supersedes_id, change_note)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, 'FACTS_PACKET',
                               %s, %s, %s, 'validated', %s, %s, %s)""",
                    (card_id, aid, person, season, week, take.get("ordinal") or n, mid, take["text"],
                     take.get("subject_type"), take.get("subject_id"), take.get("subject_name"), take.get("lean", 0),
                     take.get("confidence"), json.dumps(take.get("source_fact_ids") or []),
                     record.get("facts_packet_hash"), record.get("model"), record.get("prompt_version", PROMPT_VERSION),
                     bool(take.get("voiced_safe", True)), take.get("supersedes_id"), take.get("change_note")))
        counts["takes"] += 1
    pick = card.get("pick") if validated else None
    if isinstance(pick, dict) and pick.get("game_id") and pick.get("winner_team_id") is not None:
        cur.execute("""INSERT INTO agent_predictions
                       (agent_id, season, week, article_id, game_id, label, team_a_id, score_a, team_b_id, score_b,
                        pick_type, winner_team_id)
                       VALUES (%s, %s, %s, NULL, %s, %s, %s, %s, %s, %s, %s, %s)""",
                    (aid, season, week, pick["game_id"], pick.get("label") or pick.get("confidence") or "lean",
                     pick.get("away_team_id"), pick.get("score_a"), pick.get("home_team_id"), pick.get("score_b"),
                     pick.get("pick_type") or ("SCORE" if pick.get("score_a") is not None else "WINNER"),
                     pick["winner_team_id"]))
        counts["picks"] += 1
    for call in (card.get("calls") or []) if validated else []:
        if not call.get("call_type") or call.get("subject_id") is None:
            continue
        cur.execute("""INSERT INTO agent_season_calls
                       (agent_id, person_key, season, made_week, article_id, call_type, subject_type, subject_id, detail)
                       VALUES (%s, %s, %s, %s, NULL, %s, %s, %s, %s)""",
                    (aid, person, season, week, call["call_type"], call.get("subject_type"), call["subject_id"],
                     _nul_free(call.get("detail") or "")[:200] or None))
        counts["calls"] += 1
    about = []
    for item in (card.get("about") or []) if validated else []:
        it = dict(item)
        if first_text and not it.get("text"):
            it["text"] = first_text[:200]
        about.append(it)
    if about:
        relationships.apply_take(cur, person, season, week, about,
                                 max_subjects=cfg.get("relationship_max_subjects"),
                                 weekly_delta_cap=cfg.get("relationship_weekly_delta_cap"), ignore_zero=True)
        counts["about"] = len(about)
    return counts


def run_opinion_desk_week(conn_info: str, season: int, week: int, model: str = None, dry_run: bool = False,
                           client=None, llm_fn=None, config: dict = None, log=print, facts_packet: dict = None,
                           accounts: list = None, base_ctx: dict = None, existing_cards=None,
                           prior_takes: dict = None, corpus: list = None) -> dict:
    """Run one publication week's opinion desk. Feature flag off -> returns {"status": "disabled"} without
    touching the database or calling a model. Takes are stored privately only; Agent Wire posting is untouched."""
    cfg = merged_config(config)
    if not enabled(config=cfg):
        return {"status": "disabled", "season": season, "week": week}
    import psycopg
    from newsroom import media_guard
    model = model or os.environ.get("OPINION_DESK_MODEL") or cfg.get("model") or DEFAULT_MODEL
    from newsroom import social_desk as sd
    call_windows = {int(x) for x in (cfg.get("season_call_weeks") or sd.SEASON_CALL_WEEKS.keys())}
    season_call_phase = (sd.SEASON_CALL_WEEKS.get(int(week)) or "season call") if int(week) in call_windows else None
    started = time.monotonic()
    conn_kwargs = media_guard.db_connect_kwargs() if hasattr(media_guard, "db_connect_kwargs") else {}
    with psycopg.connect(conn_info, **conn_kwargs) as conn, conn.cursor() as cur:
        if not _table_ready(cur):
            return {"status": "no_schema", "season": season, "week": week,
                    "error": "opinion_desk_cards/opinion_desk_takes missing (apply 2027_03_11_opinion_desk.sql)"}
        acct_rows = accounts if accounts is not None else load_desk_accounts(cur)
        acct_rows = roster_cap(acct_rows, cfg)
        if existing_cards is None:
            cur.execute("SELECT agent_id FROM opinion_desk_cards WHERE season = %s AND week = %s", (season, week))
            existing_cards = {r[0] for r in cur.fetchall()}
        if facts_packet is None:
            base_packet = build_facts_packet(cur, season, week, ctx=base_ctx)
        else:
            base_packet = facts_packet
        ids = [a["agent_id"] for a in acct_rows]
        priors = prior_takes if prior_takes is not None else _load_prior_takes(cur, season, week, ids)
        week_corpus = list(corpus) if corpus is not None else _load_week_corpus(cur, season, week)
        # build prompts/context (reads only)
        try:
            from newsroom.personas import build_persona_block, load_personas, render_persona
            personas = load_personas()
        except Exception:
            personas, build_persona_block, render_persona = {}, None, None
        try:
            from newsroom import agent_memory, relationships
        except Exception:
            agent_memory = relationships = None
        jobs = []
        for acct in acct_rows:
            aid = acct["agent_id"]
            if aid in existing_cards:
                continue
            acct_packet = account_facts_packet(base_packet, acct)
            phash = packet_hash(acct_packet)
            persona_block = ""
            if build_persona_block is not None:
                try:
                    persona_block = build_persona_block(
                        cur, personas.get(acct.get("archetype"), ""), agent_id=aid, season=season, week=week,
                        fmt="POST", team_id=acct.get("team_id"), relationships=False) or ""
                except Exception:
                    try:
                        persona_block = render_persona(personas.get(acct.get("archetype"), ""), "POST",
                                                       seed=f"{aid}:{season}:{week}:POST:None") or ""
                    except Exception:
                        persona_block = ""
            memory_block = ""
            if agent_memory is not None:
                try:
                    memory_block = agent_memory.build_memory_block(cur, aid, season, week, acct.get("team_id")) or ""
                except Exception:
                    memory_block = ""
            bias_block = ""
            if relationships is not None:
                try:
                    bias_block = relationships.relationship_block(cur, acct.get("person_key") or aid, [], limit=4) or ""
                except Exception:
                    bias_block = ""
            system, prompt = build_opinion_prompt(acct, persona_block, memory_block, bias_block, acct_packet,
                                                  season_call_phase=season_call_phase, config=cfg)
            jobs.append({"account": acct, "system": system, "prompt": prompt, "packet_obj": acct_packet,
                         "packet": acct_packet, "packet_hash": phash,
                         "prior_takes": (priors or {}).get(aid, []), "corpus": week_corpus})
        if dry_run:
            try:
                conn.rollback()      # a dry run never commits incidental read-path writes (e.g. game script cache)
            except Exception:
                pass
            return {"status": "dry_run", "season": season, "week": week, "accounts": len(acct_rows),
                    "planned": len(jobs), "existing": len(existing_cards), "skip_existing": len(existing_cards),
                    "facts_packet_hash": packet_hash(base_packet), "season_call_phase": season_call_phase}
        if llm_fn is None:
            if client is None:
                try:
                    provider = None
                    from newsroom import agent_memory as _am
                    provider = _am.model_provider(model=model, label="opinion_desk", source="opinion_desk")
                    client = media_guard.model_client(provider, label="opinion_desk")
                except Exception:
                    client = None
            llm_fn = _default_llm_fn(model, cfg, client=client)
        # include system instruction as system message? _default_llm_fn uses generate_text with prompt only; prepend
        # system to prompt so the single text call sees both (system prompt is part of the prompt text).
        for job in jobs:
            job["prompt"] = job["system"] + "\n\n" + job["prompt"]
        result = run_cards(jobs, llm_fn, season=season, week=week, model=model, config=cfg,
                           season_call_phase=season_call_phase, existing_cards=existing_cards,
                           dry_run=False)
        counts = {"cards": 0, "takes": 0, "picks": 0, "calls": 0, "about": 0}
        store_errors = []
        for rec in result["records"]:
            cur.execute("SAVEPOINT opinion_desk_card")
            try:
                c = store_card(cur, rec, cfg)
            except Exception as exc:  # one bad card/string never loses the whole week
                cur.execute("ROLLBACK TO SAVEPOINT opinion_desk_card")
                cur.execute("RELEASE SAVEPOINT opinion_desk_card")
                store_errors.append({"agent_id": rec.get("agent_id"),
                                     "error": f"{type(exc).__name__}: {str(exc)[:200]}"})
                continue
            cur.execute("RELEASE SAVEPOINT opinion_desk_card")
            if c.get("card_id") is not None:
                counts["cards"] += 1
                counts["takes"] += c.get("takes", 0)
                counts["picks"] += c.get("picks", 0)
                counts["calls"] += c.get("calls", 0)
                counts["about"] += c.get("about", 0)
        conn.commit()
    all_errors = list(result["errors"]) + store_errors
    out = {"status": "published", "season": season, "week": week, "model": model,
           "accounts": len(acct_rows), "planned": len(jobs), "skipped_existing": len(existing_cards),
           "facts_packet_hash": packet_hash(base_packet), "season_call_phase": season_call_phase,
           "public_posts": 0, "seconds": round(time.monotonic() - started, 2),
           **counts, "errors": all_errors, "stats": result["stats"]}
    if log:
        log(f"[Opinion Desk] Season {season} Week {week}: {counts['cards']} cards, {counts['takes']} takes, "
            f"{counts['picks']} picks, {counts['calls']} calls, {counts['about']} about "
            f"({len(all_errors)} error(s)); private ledger only, 0 public posts.")
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run the separate weekly opinion desk (feature flag off by default).")
    parser.add_argument("--season", type=int, required=True)
    parser.add_argument("--week", type=int, required=True)
    parser.add_argument("--model", default=None)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--dsn", default=None)
    args = parser.parse_args(argv)
    conn_info = args.dsn or os.environ.get("DATABASE_URL") or "host=localhost dbname=madden user=postgres password=postgres"
    res = run_opinion_desk_week(conn_info, args.season, args.week, model=args.model, dry_run=args.dry_run)
    print(json.dumps(res, ensure_ascii=False, default=str))
    return 0 if res.get("status") in ("published", "dry_run", "disabled") else 1


if __name__ == "__main__":
    raise SystemExit(main())
