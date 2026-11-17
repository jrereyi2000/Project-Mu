"""Counterpart memory: what a GM or a coach remembers of his earlier dealings with JR.

COUNTERPART_MEMORY_PLAN §2.1. Four pure readers over the tables the engine already writes:

- `gm_history(cur, season, week, user_team, gm_team)` — the pair's executed deals and failed talks this season, the
  last walk-away and the last leak, plus a short spoken summary (`lines`) the GM prompt can quote.
- `coach_press_history(cur, conference_id)` — the coach's own answers from his earlier CLOSED pressers this season
  (each with an `off_record` flag taken from the press turn), and the questions he explicitly refused
  (`NO_COMMENT`), never a question still open when a presser ends.
- `history_block(lines, heading)` — that summary as a prompt section.
- `history_sheet_keys(kind, history, sheet)` — the same facts made gate-legal for `validate_rationale` (a GM's
  earlier players on the sheet as `earlier: True`) and `press_facts.check_line` (a coach's quoted names on `names`,
  each quoted number on `numbers` as `["last_presser", "number_<n>", v]`, one row per distinct value, and the quotes
  themselves as `memory.quotes`, so the checker knows which number was a score and which a stat — audit-cp M-1538 F2).

Everything here is **read-only**: every statement is a SELECT, nothing is inserted, updated or committed, and a
database that lacks one of the optional tables (`gm_trade_negotiations`, `gm_trade_leaks`, `press_turns`, …) gets
empty lists instead of an error.
"""
from __future__ import annotations

import copy
import re

GM_LINE_LIMIT = 3          # how many spoken sentences the GM's memory may add to a prompt
COACH_PRESSERS = 3         # how far back a coach's own answers may reach

_ORDINALS = {1: "first", 2: "second", 3: "third", 4: "fourth", 5: "fifth", 6: "sixth", 7: "seventh"}
_PICK_RE = re.compile(r"(\d{4})\s*R(\d)\s*(?:\((\w+)\))?")

# Words that are capitalised at the start of a sentence but never part of a person's name. Kept local so this
# module stays free of the press modules' database imports.
_NOT_NAMES = {
    "the", "a", "an", "this", "that", "these", "those", "there", "here", "where", "when", "why", "how", "what",
    "who", "which", "we", "you", "they", "he", "she", "it", "i", "our", "your", "their", "his", "her", "its",
    "my", "and", "but", "so", "or", "if", "because", "as", "at", "by", "for", "from", "in", "into", "of", "on",
    "to", "with", "without", "about", "after", "before", "during", "over", "under", "again", "also", "then",
    "now", "still", "just", "only", "even", "very", "really", "much", "more", "most", "some", "any", "all",
    "every", "each", "both", "either", "neither", "another", "other", "same", "different", "first", "second",
    "third", "fourth", "last", "next", "previous", "one", "two", "three", "four", "five", "six", "seven",
    "eight", "nine", "ten", "good", "great", "bad", "tough", "right", "sure", "yeah", "yep", "nope", "okay",
    "ok", "alright", "thanks", "thank", "sorry", "please", "absolutely", "exactly", "definitely", "probably",
    "maybe", "obviously", "honestly", "unfortunately", "fortunately", "basically", "actually", "look", "listen",
    "well", "no", "yes", "god", "coach", "head", "coordinator", "assistant", "offensive", "defensive", "special",
    "teams", "team", "general", "manager", "owner", "president", "mr", "mrs", "ms", "dr", "monday", "tuesday",
    "wednesday", "thursday", "friday", "saturday", "sunday", "january", "february", "march", "april", "may",
    "june", "july", "august", "september", "october", "november", "december", "christmas", "thanksgiving",
    "eve", "year", "years", "day", "days", "week", "weeks", "month", "months", "new", "offense", "defense",
    "quarter", "half", "overtime", "red", "zone", "goal", "line", "field", "two-point", "point", "points",
    "play", "game", "season", "injury", "report", "depth", "chart",
}


def _has_table(cur, sql):
    """True when the table named by the literal `to_regclass` guard `sql` exists in this database."""
    cur.execute(sql)
    row = cur.fetchone()
    return bool(row and row[0])


_PROPOSALS = "SELECT to_regclass('gm_trade_proposals') IS NOT NULL"
_PROPOSAL_ASSETS = "SELECT to_regclass('gm_trade_assets') IS NOT NULL"
_NEGOTIATIONS = "SELECT to_regclass('gm_trade_negotiations') IS NOT NULL"
_LEAKS = "SELECT to_regclass('gm_trade_leaks') IS NOT NULL"
_CONFERENCES = "SELECT to_regclass('press_conferences') IS NOT NULL"
_PRESS_TURNS = "SELECT to_regclass('press_turns') IS NOT NULL"


# ------------------------------------------------------------------------------------------------ GM history ---
def gm_history(cur, season, week, user_team, gm_team):
    """What this GM remembers of the pair: past deals, failed talks, walk-aways and leaks.

    `{'deals': [...], 'stalls': [...], 'walk_aways': [...], 'leaks': [...], 'lines': [str, ...]}`. Deals are the
    newest 3 `EXECUTED` proposals of this season with `week < week`; stalls are the newest 2 `REJECTED`, `EXPIRED`
    or `STALLED` ones; each carries `week`, `status`, `outcome` (the abbreviation of the team on the other side of
    the deal from `gm_team`) and `assets` (`kind` player|pick, `name`, `from`, `to`). The last walk-away and the
    last leak come from `gm_trade_negotiations` / `gm_trade_leaks` for the pair, and both are bounded the way the
    deals are — a row from a later week or a later season is not a memory yet (`(season < s) OR (season = s AND
    week < w)`), so a talk in week 5 cannot remember the week-9 walk-away or quote the live talk's own leak
    (audit-cp M-1538 F4). `lines` is at most `GM_LINE_LIMIT` short sentences spoken by the GM, and every fact in
    them is one an entry carries.

    Read-only: only SELECTs, and a database without the optional tables returns empty lists.
    """
    out = {"deals": [], "stalls": [], "walk_aways": [], "leaks": [], "lines": []}
    if not _has_table(cur, _PROPOSALS):
        return out

    pair = (user_team, gm_team)
    has_assets = _has_table(cur, _PROPOSAL_ASSETS)

    cur.execute("""SELECT p.id, p.week, p.status, p.team_a_id, p.team_b_id
                   FROM gm_trade_proposals p
                   WHERE p.season = %s AND p.week < %s
                     AND ((p.team_a_id = %s AND p.team_b_id = %s) OR (p.team_a_id = %s AND p.team_b_id = %s))
                     AND p.status IN ('EXECUTED', 'REJECTED', 'EXPIRED', 'STALLED')
                   ORDER BY p.week DESC, p.id DESC""", (season, week, pair[0], pair[1], pair[1], pair[0]))
    rows = cur.fetchall()

    team_ids = {user_team, gm_team}
    for r in rows:
        team_ids |= {r[3], r[4]}
    abbrs = _abbrs(cur, team_ids)

    assets = _assets_for(cur, [r[0] for r in rows]) if has_assets else {}
    deals, stalls = [], []
    for pid, wk, status, a_id, b_id in rows:
        other_id = b_id if a_id == gm_team else a_id
        entry = {"week": wk, "status": status, "outcome": abbrs.get(other_id),
                 "assets": assets.get(pid, [])}
        (deals if status == "EXECUTED" else stalls).append(entry)
    out["deals"] = deals[:3]
    out["stalls"] = stalls[:2]

    if _has_table(cur, _NEGOTIATIONS):
        cur.execute("""SELECT n.season, n.week, n.user_team_id, n.gm_team_id
                       FROM gm_trade_negotiations n
                       WHERE n.status = 'WALKED_AWAY'
                         AND (n.season < %s OR (n.season = %s AND n.week < %s))
                         AND ((n.user_team_id = %s AND n.gm_team_id = %s)
                              OR (n.user_team_id = %s AND n.gm_team_id = %s))
                       ORDER BY n.season DESC, n.week DESC, n.id DESC LIMIT 1""",
                    (season, season, week, pair[0], pair[1], pair[1], pair[0]))
        for s, wk, u_id, g_id in cur.fetchall():
            # `speaker_walked` is True only when this GM's own team ran out of patience (g_id == gm_team). The
            # pair is read in both directions, so a WALKED_AWAY can be the OTHER club's GM walking away from this
            # one — the line must then say "You walked away from me", not "I" (audit-cp M-1550 N2).
            out["walk_aways"].append({"season": s, "week": wk, "outcome": abbrs.get(u_id if g_id == gm_team
                                                                                  else g_id),
                                       "speaker_walked": g_id == gm_team})

        if _has_table(cur, _LEAKS):
            cur.execute("""SELECT l.season, l.week, l.stage, l.leaker_team_id, l.detail
                           FROM gm_trade_leaks l
                           JOIN gm_trade_negotiations n ON n.id = l.negotiation_id
                           WHERE (l.season < %s OR (l.season = %s AND l.week < %s))
                             AND ((n.user_team_id = %s AND n.gm_team_id = %s)
                                  OR (n.user_team_id = %s AND n.gm_team_id = %s))
                           ORDER BY l.season DESC, l.week DESC, l.id DESC LIMIT 1""",
                        (season, season, week, pair[0], pair[1], pair[1], pair[0]))
            for s, wk, stage, leaker, detail in cur.fetchall():
                out["leaks"].append({"season": s, "week": wk, "stage": stage,
                                     "leaker": abbrs.get(leaker), "detail": detail or {}})

    out["lines"] = _gm_lines(out, season, abbrs.get(user_team), abbrs.get(gm_team))
    return out


def _abbrs(cur, ids):
    """{team_id: abbreviation} for the ids given (an empty map when there are none)."""
    ids = sorted({i for i in ids if i is not None})
    if not ids:
        return {}
    cur.execute("SELECT id, abbreviation FROM teams WHERE id = ANY(%s)", (ids,))
    return {r[0]: r[1] for r in cur.fetchall()}


def _assets_for(cur, proposal_ids):
    """{proposal_id: [{kind, name, from, to}]} for the proposals given, in the database's own asset order."""
    if not proposal_ids:
        return {}
    cur.execute("""SELECT a.proposal_id, a.asset_type, COALESCE(p.full_name, p.player_name),
                          fa.abbreviation, ta.abbreviation, a.pick_draft_season, a.pick_round, oa.abbreviation
                   FROM gm_trade_assets a
                   JOIN teams fa ON fa.id = a.from_team_id
                   JOIN teams ta ON ta.id = a.to_team_id
                   LEFT JOIN players p ON p.id = a.player_id
                   LEFT JOIN teams oa ON oa.id = a.pick_original_team_id
                   WHERE a.proposal_id = ANY(%s)
                   ORDER BY a.id""", (list(proposal_ids),))
    out = {}
    for pid, kind, player_name, from_abbr, to_abbr, draft_season, pick_round, orig_abbr in cur.fetchall():
        if kind == "PLAYER":
            name = player_name
            asset = {"kind": "player", "name": name, "from": from_abbr, "to": to_abbr}
        else:
            name = f"{draft_season} R{pick_round} ({orig_abbr})"
            asset = {"kind": "pick", "name": name, "from": from_abbr, "to": to_abbr}
        out.setdefault(pid, []).append(asset)
    return out


def _spoken(asset):
    """How the GM says an asset out loud: a player's full name, or 'a 2027 third' for a pick."""
    if asset.get("kind") == "player":
        return asset.get("name") or "a player"
    m = _PICK_RE.search(asset.get("name") or "")
    if not m:
        return "a draft pick"
    year, rnd = m.group(1), int(m.group(2))
    return f"a {year} {_ORDINALS.get(rnd, str(rnd))}"


def _spoken_list(assets):
    parts = [_spoken(a) for a in assets]
    if len(parts) <= 1:
        return parts[0] if parts else ""
    return ", ".join(parts[:-1]) + " and " + parts[-1]


def _week_phrase(entry, season):
    if entry.get("season") in (None, season):
        return f"week {entry['week']}"
    return f"week {entry['week']} of {entry['season']}"


def _gm_lines(history, season, user_abbr, gm_abbr):
    """At most `GM_LINE_LIMIT` sentences: the newest deal, the newest stall, then a walk-away and a leak.

    The stall names the player **JR wanted** — the one the GM would have sent (`from` the GM), not the one JR
    offered — and the walk-away is the GM's own: `WALKED_AWAY` is only the GM running out of patience (JR ending
    the talks is `CLOSED`), so it is "I walked away from you", never "you walked away" (audit-cp M-1538 F3).
    """
    lines = []
    if history["deals"]:
        e = history["deals"][0]
        sent = [a for a in e["assets"] if a.get("from") == user_abbr]
        got = [a for a in e["assets"] if a.get("to") == user_abbr]
        if sent and got:
            body = f"you sent {_spoken_list(sent)} for {_spoken_list(got)}"
        elif sent:
            body = f"you sent {_spoken_list(sent)}"
        elif got:
            body = f"I sent you {_spoken_list(got)}"
        else:
            body = "you and I made a deal"
        lines.append(f"Week {e['week']}: {body}; it went through.")
    if history["stalls"]:
        e = history["stalls"][0]
        wanted = [a for a in e["assets"] if a.get("kind") == "player" and a.get("from") == gm_abbr]
        if wanted:
            lines.append(f"Week {e['week']}: a package for {wanted[0]['name']} went nowhere.")
        else:
            lines.append(f"Week {e['week']}: the deal went nowhere.")
    if history["walk_aways"]:
        e = history["walk_aways"][0]
        if e.get("speaker_walked", True):
            lines.append(f"I walked away from you in {_week_phrase(e, season)}.")
        else:
            # the pair was read the other way round: the other club's GM walked away, so the speaker says "you"
            lines.append(f"You walked away from me in {_week_phrase(e, season)}.")
    if history["leaks"]:
        e = history["leaks"][0]
        lines.append(f"In {_week_phrase(e, season)}, word of your talks got out.")
    return lines[:GM_LINE_LIMIT]


# ---------------------------------------------------------------------------------------------- coach press ---
def coach_press_history(cur, conference_id):
    """The coach's own words from his earlier closed pressers this season.

    `{'quotes': [{'week': int, 'text': str, 'off_record': bool}], 'dodged': [str]}`: one quote per closed presser
    (his longest own `ANSWER`, including `USER`-controlled pressers, with `off_record` taken from the press turn's
    `on_record` flag), newest presser first, at most `COACH_PRESSERS` pressers; and up to two questions he
    explicitly refused (`SUBJECT` `NO_COMMENT`). Reporters' questions never become quotes, and questions left open
    when a presser ends are not marked dodged. Empty shapes when the conference row or the tables are missing.
    """
    out = {"quotes": [], "dodged": []}
    if conference_id is None or not _has_table(cur, _CONFERENCES):
        return out
    cur.execute("""SELECT season, week, team_id, subject_name FROM press_conferences WHERE id = %s""",
                (conference_id,))
    row = cur.fetchone()
    if not row:
        return out
    season, week, team_id, subject_name = row

    cur.execute("""SELECT id, week FROM press_conferences
                   WHERE team_id = %s AND season = %s AND week < %s AND id <> %s AND subject_name = %s
                     AND status = 'CLOSED'
                   ORDER BY week DESC, id DESC LIMIT %s""",
                (team_id, season, week, conference_id, subject_name, COACH_PRESSERS))
    pressers = cur.fetchall()
    if not pressers or not _has_table(cur, _PRESS_TURNS):
        return out

    for cid, wk in pressers:
        cur.execute("""SELECT seq, speaker, kind, text, on_record FROM press_turns
                       WHERE conference_id = %s ORDER BY seq""", (cid,))
        turns = [
            {
                "seq": r[0],
                "speaker": r[1],
                "kind": r[2],
                "text": r[3],
                "on_record": True if r[4] is None else bool(r[4]),
            }
            for r in cur.fetchall()
        ]
        answers = [t for t in turns if t["speaker"] == "SUBJECT" and t["kind"] == "ANSWER" and t["text"]]
        if answers:
            longest = max(answers, key=lambda t: len(t["text"] or ""))
            out["quotes"].append({
                "week": wk,
                "text": longest["text"].strip(),
                "off_record": not longest["on_record"],
            })
        if len(out["dodged"]) < 2:
            for question in _dodged_questions(turns):
                if len(out["dodged"]) >= 2:
                    break
                if question:
                    out["dodged"].append(question)
    return out


def _dodged_questions(turns):
    """The reporter questions a presser's turns show the coach explicitly refused (`NO_COMMENT`), in order."""
    out = []
    for i, t in enumerate(turns):
        if t["speaker"] != "REPORTER" or t["kind"] not in ("QUESTION", "FOLLOW_UP") or not t["text"]:
            continue
        refused = False
        for later in turns[i + 1:]:
            if later["speaker"] == "SUBJECT" and later["kind"] in ("ANSWER", "NO_COMMENT"):
                refused = later["kind"] == "NO_COMMENT"
                break
            if later["speaker"] == "REPORTER" and later["kind"] in ("QUESTION", "FOLLOW_UP"):
                break
        if refused:
            out.append(t["text"].strip())
    return out


# ---------------------------------------------------------------------------------------------- prompt block ---
def history_block(lines, heading):
    """The prompt section: `heading` on its own line, then one '- <line>' per line; '' when there is none."""
    lines = [str(line).strip() for line in (lines or []) if str(line or "").strip()]
    if not lines:
        return ""
    head = (heading or "").strip()
    body = "\n".join(f"- {line}" for line in lines)
    return f"{head}\n{body}" if head else body


# ---------------------------------------------------------------------------------------------- sheet keys ---
def history_sheet_keys(kind, history, sheet):
    """A new `sheet` whose keys make the history's facts gate-legal (the input is never mutated).

    `kind == "gm"`: every player an earlier deal or stall involved is appended to `assets` as
    `{"kind": "player", "name": ..., "earlier": True, "from": ..., "to": ...}`, so `validate_rationale`'s name
    check accepts a reply that names him. A name already on the sheet is not added twice; picks need no entry.
    `kind == "coach"`: every name mentioned in the quotes is merged into `names`, and each distinct number in them
    is appended to `numbers` as `["last_presser", "number_1", <value>]`, `["last_presser", "number_2", <value>]`,
    … — a unique subject per value, because `press_facts._CheckContext` keys `numbers` by `(stat, subject)`, so a
    single repeated `(stat, subject)` would keep only the last value. The quotes themselves also ride on the sheet
    as `memory = {"quotes": [{"text": ..., "week": ...}, ...]}`: a bare value is not enough for the checker to know
    what was remembered, so it reads each quote's own score pairs and `N <stat>` phrases and answers only a claim
    of that shape, only in a line that points back at the earlier presser, and never a record (audit-cp M-1538 F2).
    Each quote keeps its `week` so an explicit numeric callback ("in week N") is not answered by a quote said in
    another week (D32, JR 2026-11-16).
    """
    out = copy.deepcopy(sheet) if sheet is not None else {}
    if kind == "gm":
        assets = out.setdefault("assets", [])
        have = {str(a.get("name") or "").upper() for a in assets
                if isinstance(a, dict) and a.get("kind") == "player"}
        for category in ("deals", "stalls"):
            for entry in (history or {}).get(category) or []:
                for asset in entry.get("assets") or []:
                    if asset.get("kind") != "player":
                        continue
                    name = asset.get("name")
                    if not name or str(name).upper() in have:
                        continue
                    have.add(str(name).upper())
                    assets.append({"kind": "player", "name": name, "earlier": True,
                                   "from": asset.get("from"), "to": asset.get("to")})
    elif kind == "coach":
        names = out.setdefault("names", [])
        known = {str(n).strip() for n in names}
        numbers = out.setdefault("numbers", [])
        seen_values = []
        quotes = []
        for quote in (history or {}).get("quotes") or []:
            text = str(quote.get("text") or "")
            off_record = bool(quote.get("off_record"))
            if text.strip():
                # D32: keep the week the quote was said, so `press_facts` can refuse an explicit "in week N" that
                # names a different week; a fuzzy phrase ("last week") stays unverified. D30 + JR 2026-11-17
                # (M-1828): the quote also keeps its `off_record` flag, and nothing in an off-the-record remark is
                # gate-legal — no names, no numbers, no callback — because the coach may not repeat it in public.
                quotes.append({"text": text, "week": quote.get("week"), "off_record": off_record})
            if off_record:
                continue
            for name in _quote_names(text, out):
                if name not in known:
                    known.add(name)
                    names.append(name)
            for raw in re.findall(r"\d+(?:\.\d+)?", text):
                value = _number(raw)
                if value in seen_values:
                    continue
                seen_values.append(value)
                numbers.append(["last_presser", f"number_{len(seen_values)}", value])
        if quotes:
            memory = out.get("memory") if isinstance(out.get("memory"), dict) else {}
            out["memory"] = dict(memory, quotes=list(memory.get("quotes") or []) + quotes)
    return out


def _number(raw):
    value = float(raw)
    return int(value) if value.is_integer() else value


def _quote_names(text, sheet):
    """Runs of 2-3 capitalised words in a quote that are not a team, a place or a common capitalised word."""
    team_terms = set()
    for team in sheet.get("teams") or []:
        for value in (team.get("abbr"), team.get("name"), team.get("city")):
            if value:
                team_terms.add(str(value).lower())
    for name in sheet.get("names") or []:
        team_terms.add(str(name).lower())
    tokens = [(m.group(0), m.start(), m.end()) for m in re.finditer(r"[A-Za-z][A-Za-z'’.-]*", text)]
    runs, current = [], []
    for token in tokens:
        if current:
            gap = text[current[-1][2]:token[1]]
            if gap and not re.fullmatch(r"\s+", gap):
                runs.append(current)
                current = []
        if token[0][:1].isupper():
            current.append(token)
        else:
            if current:
                runs.append(current)
            current = []
    if current:
        runs.append(current)
    out = []
    for run in runs:
        for size in (3, 2):
            for i in range(0, max(0, len(run) - size + 1)):
                words = [w for w, _, _ in run[i:i + size]]
                if any(w.lower() in _NOT_NAMES for w in words):
                    continue
                phrase = " ".join(words)
                if phrase.lower() in team_terms:
                    continue
                if phrase not in out:
                    out.append(phrase)
    return out
