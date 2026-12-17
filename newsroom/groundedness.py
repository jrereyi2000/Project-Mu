"""Grounded quote provenance and deterministic fact checks for writer output (T-13).

The editorial rule (JR, 2026-11-12; ``docs/reference/TRADEOFF_REGISTER.md`` T-13) allows invented quotes,
private reporting colour and scenes where canonical data leaves room, while scores, stats, records,
identities and chronology must not be contradicted. The write-time LLM fact gate
(``newsroom/fact_gate.py``) judges claims against the writer's evidence; this module adds the
deterministic half that does not need a model call:

* **Quote provenance.** Extract every quotation from the article with its speaker attribution, then
  classify it against the writer's evidence: ``transcript`` (verbatim in a head-coach press conference
  transcript), ``evidence_backed`` (verbatim in a tool result or the supplied brief), ``invented_named``
  (attributed to a named non-coach and not in the evidence — allowed texture under T-13, tagged not
  voiced-safe), ``anonymous_texture`` (an unnamed executive/scout/source — allowed texture), or
  ``unattributed``. A quotation attributed to a head coach is transcript-only: anything not verbatim
  from a press conference transcript is a hard ``CONTRADICTED`` finding.
* **Identity checks.** Present-tense role/team claims such as "Panthers head coach Mike Tomlin" or
  "quarterback Bryce Young" are checked against the identities the writer's tools returned. A role or
  team that contradicts the evidence is a finding; absence from the evidence is never a finding.
* **Record checks.** Explicit record claims ("the single-season receiving touchdown record of 30",
  "X holds the ... record") are checked against ``get_record_book`` rows in the evidence (the
  reconciled ``value``, never a stale ``book_value``). Record-season claims are checked the same way.
* **Voiced-media helper.** ``quote_manifest`` returns the evidence-backed quotations separately so a
  future voiced-media path can voice only verified words. The default write path still preserves the
  T-13 texture rule for non-coaches; the voiced editorial call is JR's and remains open.

Every function here is pure and offline. Nothing raises into the write path: a malformed evidence
blob is skipped, and an undecidable claim is left alone (fail-open, like the LLM gate's skip).
"""
from __future__ import annotations

import json
import os
import re

# --------------------------------------------------------------------------------------------- teams
# Display aliases used to recognise a team in prose. Ambiguous bare cities (New York, Los Angeles) are
# omitted; full names, nicknames and abbreviations remain.
_TEAM_ALIASES = {
    "ARI": ("Arizona Cardinals", "Cardinals", "Arizona", "AZ"),
    "ATL": ("Atlanta Falcons", "Falcons", "Atlanta"),
    "BAL": ("Baltimore Ravens", "Ravens", "Baltimore"),
    "BUF": ("Buffalo Bills", "Bills", "Buffalo"),
    "CAR": ("Carolina Panthers", "Panthers", "Carolina"),
    "CHI": ("Chicago Bears", "Bears", "Chicago"),
    "CIN": ("Cincinnati Bengals", "Bengals", "Cincinnati"),
    "CLE": ("Cleveland Browns", "Browns", "Cleveland"),
    "DAL": ("Dallas Cowboys", "Cowboys", "Dallas"),
    "DEN": ("Denver Broncos", "Broncos", "Denver"),
    "DET": ("Detroit Lions", "Lions", "Detroit"),
    "GB": ("Green Bay Packers", "Packers", "Green Bay"),
    "HOU": ("Houston Texans", "Texans", "Houston"),
    "IND": ("Indianapolis Colts", "Colts", "Indianapolis"),
    "JAX": ("Jacksonville Jaguars", "Jaguars", "Jacksonville", "JAC"),
    "KC": ("Kansas City Chiefs", "Chiefs", "Kansas City"),
    "LV": ("Las Vegas Raiders", "Raiders", "Las Vegas"),
    "LAC": ("Los Angeles Chargers", "Chargers"),
    "LAR": ("Los Angeles Rams", "Rams"),
    "MIA": ("Miami Dolphins", "Dolphins", "Miami"),
    "MIN": ("Minnesota Vikings", "Vikings", "Minnesota"),
    "NE": ("New England Patriots", "Patriots", "New England"),
    "NO": ("New Orleans Saints", "Saints", "New Orleans"),
    "NYG": ("New York Giants", "Giants"),
    "NYJ": ("New York Jets", "Jets"),
    "PHI": ("Philadelphia Eagles", "Eagles", "Philadelphia"),
    "PIT": ("Pittsburgh Steelers", "Steelers", "Pittsburgh"),
    "SF": ("San Francisco 49ers", "49ers", "San Francisco"),
    "SEA": ("Seattle Seahawks", "Seahawks", "Seattle"),
    "TB": ("Tampa Bay Buccaneers", "Buccaneers", "Bucs", "Tampa Bay"),
    "TEN": ("Tennessee Titans", "Titans", "Tennessee"),
    "WAS": ("Washington Commanders", "Commanders", "Washington", "WSH"),
}


def _plain(text: str) -> str:
    """Lower-case, punctuation-to-space normalisation for name/alias matching."""
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", (text or "").lower())).strip()


def _norm(text: str) -> str:
    """Quote/evidence normalisation: case, curly quotes, intra-word apostrophes, punctuation, spaces."""
    s = (text or "")
    s = (s.replace("\u2019", "'").replace("\u2018", "'")
         .replace("\u201c", '"').replace("\u201d", '"').replace("\u2014", " ").replace("\u2013", " "))
    s = s.lower()
    s = re.sub(r"(?<=[a-z])'(?=[a-z])", "", s)
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", s)).strip()


def _team_abbr(text: str):
    """Canonical team abbreviation for an evidence/prose team string, or None."""
    raw = (text or "").strip()
    if not raw:
        return None
    key = _plain(raw)
    for abbr, aliases in _TEAM_ALIASES.items():
        if key in {_plain(a) for a in aliases} or key == _plain(abbr):
            return abbr
    # A string such as "Carolina Panthers (CAR)" or "Panthers (4-2)": try the longest alias inside.
    pairs = []
    for abbr, aliases in _TEAM_ALIASES.items():
        for alias in aliases:
            pairs.append((_plain(alias), abbr))
    for alias_key, abbr in sorted(pairs, key=lambda item: len(item[0]), reverse=True):
        if alias_key and re.search(rf"(?:^| ){re.escape(alias_key)}(?: |$)", key):
            return abbr
    return None


_TEAM_DISPLAY = sorted({a for aliases in _TEAM_ALIASES.values() for a in aliases},
                       key=len, reverse=True)
_TEAM_ALT = "|".join(re.escape(a) for a in _TEAM_DISPLAY)
_TEAM_RE = re.compile(r"(?<![A-Za-z])(" + _TEAM_ALT + r")(?![A-Za-z])")

# --------------------------------------------------------------------------------------------- roles
_ROLES = (
    ("coach", ("head coach", "head-coaching", "coach", "HC")),
    ("qb", ("quarterback", "QB")),
    ("rb", ("running back", "halfback", "RB", "HB")),
    ("wr", ("wide receiver", "receiver", "WR")),
    ("te", ("tight end", "TE")),
    ("ol", ("offensive tackle", "left tackle", "right tackle", "left guard", "right guard",
            "offensive guard", "center", "offensive lineman", "OL", "OT", "OG")),
    ("dl", ("defensive end", "defensive tackle", "nose tackle", "edge rusher", "edge", "pass rusher",
            "DE", "DT", "NT", "DL", "LE", "RE", "LDE", "RDE", "LDT", "RDT")),
    ("lb", ("linebacker", "inside linebacker", "outside linebacker", "middle linebacker",
            "LB", "ILB", "OLB", "MLB", "MIKE", "SAM", "WILL")),
    ("db", ("cornerback", "slot corner", "nickel", "safety", "CB", "DB", "FS", "SS")),
    ("k", ("kicker", "placekicker", "K")),
    ("p", ("punter", "P")),
    ("ls", ("long snapper", "long-snapper", "LS")),
)
_ROLE_PHRASE_TO_KIND = {}
for _kind, _phrases in _ROLES:
    for _phrase in _phrases:
        _ROLE_PHRASE_TO_KIND[_phrase.lower()] = _kind
_ROLE_ALT = "|".join(re.escape(p) for _, phrases in _ROLES
                     for p in sorted(phrases, key=len, reverse=True))

_POSITION_KINDS = {
    "QB": {"qb"}, "RB": {"rb"}, "HB": {"rb"}, "FB": {"rb"}, "WR": {"wr"}, "TE": {"te"},
    "OT": {"ol"}, "OG": {"ol"}, "C": {"ol"}, "OL": {"ol"}, "T": {"ol"}, "G": {"ol"},
    "DE": {"dl"}, "DT": {"dl"}, "NT": {"dl"}, "DL": {"dl"}, "EDGE": {"dl"}, "LE": {"dl"},
    "RE": {"dl"}, "LDE": {"dl"}, "RDE": {"dl"}, "LDT": {"dl"}, "RDT": {"dl"}, "DI": {"dl"},
    "LB": {"lb"}, "ILB": {"lb"}, "OLB": {"lb"}, "MLB": {"lb"}, "MIKE": {"lb"}, "SAM": {"lb"},
    "WILL": {"lb"},
    "CB": {"db"}, "DB": {"db"}, "S": {"db"}, "FS": {"db"}, "SS": {"db"}, "SAF": {"db"}, "NB": {"db"},
    "K": {"k"}, "P": {"p"}, "LS": {"ls"},
}

# Capitalised words that open a phrase but never name a person.
_NAME_STOPWORDS = frozenset({
    "the", "a", "an", "this", "that", "these", "those", "there", "here", "he", "his", "she", "her",
    "they", "their", "them", "it", "its", "we", "our", "us", "you", "your", "i", "and", "but", "so",
    "or", "if", "when", "while", "after", "before", "then", "now", "still", "just", "only", "even",
    "also", "again", "once", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
    "ten", "first", "second", "third", "fourth", "last", "next", "previous", "good", "great", "bad",
    "new", "old", "coach", "head", "coordinator", "assistant", "offensive", "defensive", "special",
    "team", "teams", "general", "manager", "mr", "mrs", "ms", "dr", "monday", "tuesday", "wednesday",
    "thursday", "friday", "saturday", "sunday", "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december", "week", "season", "game",
    "quarter", "half", "overtime", "playoff", "playoffs", "wild", "card", "divisional", "conference",
    "super", "bowl", "pro", "all", "rookie", "veteran", "starter", "backup", "captain", "quarterback",
    "running", "wide", "receiver", "tight", "end", "linebacker", "cornerback", "safety", "kicker",
    "punter", "tackle", "guard", "center", "defense", "offense", "football", "league", "national",
    "american", "nfl", "afc", "nfc", "east", "west", "north", "south", "mvp", "opoy", "dpoy", "ap",
    "sources", "source", "reporters", "reporters", "executive", "executives", "scout", "scouts",
    "according", "said", "says", "told", "tells", "added", "adds", "noted", "notes", "wrote",
    "writes", "stated", "states", "explained", "explains", "asked", "asks", "answered", "answers",
})

_NAME_TOKEN = r"[A-Z][A-Za-z'\u2019.-]+"
_NAME_RE = r"[A-Z][A-Za-z'\u2019.-]+(?:\s+[A-Z][A-Za-z'\u2019.-]+){1,2}"


def _clean_name(raw: str, *, allow_single: bool = False):
    """A plausible person name from a capitalised run, or None."""
    tokens = [t for t in (raw or "").split() if t]
    while tokens and _plain(tokens[0]) in _NAME_STOPWORDS:
        tokens.pop(0)
    while tokens and _plain(tokens[-1]) in _NAME_STOPWORDS:
        tokens.pop()
    tokens = [t for t in tokens if _plain(t) not in _NAME_STOPWORDS]
    if not tokens or len(tokens) > 3:
        return None
    if len(tokens) == 1 and not allow_single:
        return None
    joined = " ".join(tokens)
    if _team_abbr(joined) and len(tokens) >= 1 and joined.lower() in {
            a.lower() for aliases in _TEAM_ALIASES.values() for a in aliases}:
        return None
    if any(t.lower() in {"cardinals", "falcons", "ravens", "bills", "panthers", "bears", "bengals",
                         "browns", "cowboys", "broncos", "lions", "packers", "texans", "colts",
                         "jaguars", "chiefs", "raiders", "chargers", "rams", "dolphins", "vikings",
                         "patriots", "saints", "giants", "jets", "eagles", "steelers", "49ers",
                         "seahawks", "buccaneers", "bucs", "titans", "commanders"} for t in tokens):
        return None
    return joined


def _names_in(text: str) -> list:
    """Capitalised person-name candidates in a snippet, full names before bare surnames."""
    full = []
    for m in re.finditer(_NAME_RE, text or ""):
        name = _clean_name(m.group(0))
        if name:
            full.append(name)
    if full:
        return list(dict.fromkeys(full))
    # single-token surnames too ("Tomlin said")
    single = []
    for m in re.finditer(rf"(?<![A-Za-z]){_NAME_TOKEN}(?![A-Za-z])", text or ""):
        name = _clean_name(m.group(0), allow_single=True)
        if name and re.fullmatch(r"[A-Z][A-Za-z'\u2019.-]{2,}", name):
            if name.lower() not in _NAME_STOPWORDS:
                single.append(name)
    return list(dict.fromkeys(single))

# --------------------------------------------------------------------------------------------- quotes
_QUOTE_RE = re.compile(
    r'"([^"\n]{2,600})"'
    r'|\u201c([^\u201d\n]{2,600})\u201d'
    r'|\u2018([^\u2019\n]{2,600})\u2019'
    r"|(?<![A-Za-z0-9])'([^'\n]{8,600})'(?![A-Za-z0-9])"
)

_REPORT_VERBS = (
    r"said|says|say|told|tells|tell|added|adds|noted|notes|explained|explains|asked|asks|replied|"
    r"replies|responded|responds|continued|continues|insisted|insists|acknowledged|acknowledges|"
    r"admitted|admits|conceded|concedes|claimed|claims|wrote|writes|stated|states|answered|answers|"
    r"announced|announces|shouted|shouts|yelled|yells|quipped|quips|warned|warns|smiled|smiles|"
    r"laughed|laughs|put\s+it"
)
_VERB_RE = re.compile(rf"\b(?:{_REPORT_VERBS})\b", re.I)

_ANON_RE = re.compile(
    r"\b(?:(?:an?|one|another|some|several|multiple|two|three|a\s+rival|a\s+league|a\s+team|"
    r"a\s+front[- ]office|a\s+high[- ]ranking|a\s+longtime|a\s+veteran|a\s+former|"
    r"one\s+NFC|one\s+AFC|an\s+NFC|an\s+AFC|one\s+rival)\s+"
    r"(?:(?:NFC|AFC|rival|league|team|front[- ]office|senior|high[- ]ranking|longtime|veteran|"
    r"former|unnamed|anonymous|starting|backup)\s+){0,3}"
    r"(?:executives?|scouts?|coach(?:es)?|officials?|sources?|evaluators?|personnel\s+directors?|"
    r"directors?|managers?|agents?|analysts?|GMs?|general\s+managers?|people|insiders?|aides?|"
    r"assistants?|coordinators?|players?|captains?|teammates?|staffers?|reps?|reporters?|"
    r"columnists?|starters?|veterans?|figures?|voices?)\b)"
    r"|\b(?:sources?|people\s+familiar|those\s+close\s+to|insiders?|anonymous)\b"
    r"|\b(?:executives?|scouts?|officials?|sources?|insiders?)\s+(?:said|say|told|tells)\b",
    re.I,
)

_GENERIC_ROLES = re.compile(
    r"\b(?:coordinator|assistant|players?|captain|teammates?|coaches?|executives?|scouts?|official|source|director|"
    r"general\s+manager|GM|agent|analyst|staffer|insider|aide|personnel\s+man|front[- ]office)\b",
    re.I,
)

_COACH_ROLE_RE = re.compile(
    r"\b(?:head\s+coach|head-coaching|HC|coach)\b|"
    r"\bCoach\s+[A-Z][A-Za-z'\u2019.-]+", re.I,
)
_NON_HEAD_COACH_BEFORE = re.compile(
    r"\b(?:a|an|some|one|another|assistant|defensive|offensive|position|quarterback|running|receiving|"
    r"linebacker|secondary|line|passing|run\s+game|special\s+teams|tight\s+ends?|wide\s+receivers?|"
    r"defensive\s+line|offensive\s+line|cornerbacks?|safeties|outside|inside)\s+$", re.I,
)


def _quote_is_speech(text: str) -> bool:
    words = re.findall(r"[A-Za-z0-9]+", text or "")
    return len(words) >= 2 and len((text or "").strip()) >= 8


def extract_quotes(article: str) -> list:
    """Every quoted span in ``article`` with absolute offsets (inner text untouched)."""
    out = []
    for m in _QUOTE_RE.finditer(article or ""):
        inner = next((g for g in m.groups() if g is not None), "")
        if not _quote_is_speech(inner):
            continue
        out.append({"start": m.start(), "end": m.end(), "raw": m.group(0), "text": inner.strip()})
    return out


def _masked_quotes(article: str, quotes: list) -> str:
    """Article with quoted spans blanked (newlines kept) so sentence boundaries never fall inside a quote.

    The closing sentence punctuation inside the quotation (``"...go."``) is preserved at its own
    position, so the sentence after the quote starts at the right place.
    """
    chars = list(article or "")
    for q in quotes:
        inner = article[q["start"] + 1:q["end"] - 1]
        terminal = ""
        terminal_pos = None
        for offset in range(len(inner) - 1, -1, -1):
            if inner[offset] in ".!?":
                terminal = inner[offset]
                terminal_pos = q["start"] + 1 + offset
                break
            if inner[offset].strip() and inner[offset] not in "\"'”’":
                break
        for i in range(q["start"], q["end"]):
            if i < len(chars) and chars[i] != "\n":
                chars[i] = " "
        if terminal and terminal_pos is not None:
            chars[terminal_pos] = terminal
    return "".join(chars)


def _sentence_span(masked: str, start: int, end: int) -> tuple:
    """(sentence_start, sentence_end) around a span, never crossing a paragraph or heading boundary."""
    para_start = masked.rfind("\n\n", 0, start)
    start_bound = para_start + 2 if para_start >= 0 else 0
    # A heading line is its own sentence.
    nl = masked.rfind("\n", 0, start)
    if nl >= start_bound and masked[nl + 1:nl + 2] == "#":
        start_bound = nl + 1
    bounds = list(re.finditer(r"(?<=[.!?])[\"'”’]?\s+|\n", masked[start_bound:]))
    sent_start = start_bound
    for b in bounds:
        abs_end = start_bound + b.end()
        if abs_end <= start:
            sent_start = abs_end
        else:
            break
    para_end = masked.find("\n\n", end)
    end_bound = para_end if para_end >= 0 else len(masked)
    sent_end = end_bound
    for b in bounds:
        abs_start = start_bound + b.start()
        abs_stop = start_bound + b.end()
        if abs_stop > end:
            # The separator after the sentence (or the closing punctuation carried from a quote)
            # begins at the quote's own end; keep the full closing quote in the sentence.
            sent_end = max(end, abs_start)
            break
    return sent_start, sent_end


_CLAUSE_BREAK = re.compile(r"[,;:.!?]|\b(?:and|but|so|while|although|though|because|when)\b", re.I)


def _attribution_window(sentence: str, rel_start: int, rel_end: int) -> str:
    before = re.sub(r"[\s,;:\u2014\u2013-]+$", "", sentence[:rel_start])
    after = re.sub(r"^[\s,;:\u2014\u2013-]+", "", sentence[rel_end:])
    before_clause = _CLAUSE_BREAK.split(before)[-1].strip()
    after_clause = _CLAUSE_BREAK.split(after)[0].strip()
    return f"{before_clause} {after_clause}".strip()


def _speaker_from_window(window: str) -> str:
    """A person name in an attribution window, from the subject next to a reporting verb."""
    if not window.strip():
        return ""
    for vm in _VERB_RE.finditer(window):
        left = window[:vm.start()]
        right = window[vm.end():]
        left_names = _names_in(left)
        if left_names:
            return left_names[-1]
        right_names = _names_in(right[:120])
        if right_names:
            return right_names[0]
    # "According to Mike Tomlin, ..." and "Mike Tomlin: ..." carry no reporting verb.
    m = re.search(rf"\baccording\s+to\s+(?:the\s+)?({_NAME_RE})", window, re.I)
    if m:
        name = _clean_name(m.group(1))
        if name:
            return name
    m = re.search(rf"({_NAME_RE})\s*:\s*$", window)
    if m:
        name = _clean_name(m.group(1))
        if name:
            return name
    return ""


def _coach_phrase(window: str) -> bool:
    if not window:
        return False
    for m in re.finditer(r"\bcoach\b|\bhead coach\b|\bHC\b|\bCoach\s+[A-Z][A-Za-z'\u2019.-]+", window):
        if m.group(0).lower() == "coach":
            prefix = window[max(0, m.start() - 30):m.start()]
            if _NON_HEAD_COACH_BEFORE.search(prefix):
                continue
        return True
    return False


# --------------------------------------------------------------------------------------------- evidence
def _json_spans(text: str) -> list:
    """Every balanced ``{...}`` object in the text as ``(start, end)``, string-aware (same shape as
    fact_gate.json_blobs)."""
    spans, start, depth, in_string, escape = [], None, 0, False, False
    for i, ch in enumerate(text or ""):
        if start is None:
            if ch == "{":
                start, depth, in_string, escape = i, 1, False, False
            continue
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                spans.append((start, i + 1))
                start = None
    return spans


def _json_objects(text: str) -> list:
    """Every balanced ``{...}`` object string in the text."""
    return [text[start:end] for start, end in _json_spans(text)]


def _number(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.replace(",", ""))
        except ValueError:
            return None
    return None


def _clean_head_coach_name(value: str) -> str:
    text = (value or "").strip()
    text = re.split(r"\s*\(", text, maxsplit=1)[0].strip()
    text = text.strip(" ,.;:-")
    return text if 2 <= len(text) <= 80 else ""


def _subject_from_header(left: str) -> str:
    """The coach name from a press-tool header left side ("CAR Marcus Whitfield" / "Carolina ...")."""
    text = (left or "").strip()
    key = _plain(text)
    pairs = []
    for abbr, aliases in _TEAM_ALIASES.items():
        for alias in aliases + (abbr,):
            pairs.append((_plain(alias), abbr))
    for alias_key, _abbr in sorted(pairs, key=lambda item: len(item[0]), reverse=True):
        if key == alias_key:
            return ""
        if key.startswith(alias_key + " "):
            words = text.split()
            alias_words = alias_key.split()
            if len(words) > len(alias_words):
                return " ".join(words[len(alias_words):]).strip()
    # Fallback: last two or three capitalised words.
    m = re.search(r"([A-Z][A-Za-z'\u2019.-]+(?:\s+[A-Z][A-Za-z'\u2019.-]+){1,2})$", text)
    return m.group(1).strip() if m else ""


def _empty_context() -> dict:
    return {
        "full_norm": "", "transcript_answers": [], "transcript_norms": [],
        "transcript_by_speaker": {}, "owned_chunks": {}, "generic_chunks": [],
        "head_coaches": set(), "coach_teams": {}, "coaches_by_team": {}, "people": {},
        "records": [], "display": {},
    }


def _add_transcript_entry(ctx: dict, subject: str, text: str):
    """Record one approved answer/opening under the subject who said it (never speakerless)."""
    clean = _clean_head_coach_name(subject)
    key = _norm(clean)
    norm = _norm(text)
    if not key or not norm:
        return
    ctx["transcript_by_speaker"].setdefault(key, []).append(norm)


def _add_coach(ctx: dict, name: str, team=None):
    clean = _clean_head_coach_name(name)
    if not clean:
        return
    key = _norm(clean)
    if len(key) < 4:
        return
    ctx["head_coaches"].add(key)
    ctx["display"].setdefault(key, clean)
    abbr = _team_abbr(team) if team else None
    person = ctx["people"].setdefault(key, {"teams": set(), "positions": set(), "is_coach": False})
    person["is_coach"] = True
    if abbr:
        ctx["coach_teams"].setdefault(key, set()).add(abbr)
        ctx["coaches_by_team"].setdefault(abbr, set()).add(key)
        person["teams"].add(abbr)


def _add_player(ctx: dict, name: str, team=None, position=None):
    clean = (name or "").strip()
    if not clean or len(clean) > 80:
        return
    key = _norm(clean)
    if len(key) < 4:
        return
    ctx["display"].setdefault(key, clean)
    person = ctx["people"].setdefault(key, {"teams": set(), "positions": set(), "is_coach": False})
    abbr = _team_abbr(team) if team and "free agent" not in str(team).lower() else None
    if abbr:
        person["teams"].add(abbr)
    pos = str(position or "").strip().upper()
    if pos:
        person["positions"].add(pos)


def _add_record(ctx: dict, obj: dict, label: str):
    holder = obj.get("holder")
    value = _number(obj.get("value"))
    if not isinstance(holder, str) or not holder.strip() or value is None:
        return
    season = obj.get("season")
    try:
        season = int(season) if season is not None and not isinstance(season, bool) else None
    except (TypeError, ValueError):
        season = None
    related = {value}
    for k in ("previous_record", "nfl_record", "previous"):
        n = _number(obj.get(k))
        if n is not None:
            related.add(n)
    try:
        rank = int(obj.get("rank")) if obj.get("rank") is not None and not isinstance(obj.get("rank"), bool) else None
    except (TypeError, ValueError):
        rank = None
    ctx["records"].append({
        "holder": holder.strip(),
        "holder_key": _norm(holder),
        "value": value,
        "related_values": related,
        "label": str(label or obj.get("label") or obj.get("category") or "").strip(),
        "category": str(obj.get("category") or "").strip(),
        "season": season,
        "rank": rank,
    })


_CHUNK_SKIP_KEYS = frozenset({"question", "reporter", "no_comment"})


def _owner_key(obj: dict) -> str:
    """The speaker/person a JSON object is about, normalised, or "" when it names no one."""
    for key in ("subject", "subject_name", "head_coach", "coach"):
        value = obj.get(key)
        if isinstance(value, str) and value.strip():
            clean = _clean_head_coach_name(value)
            norm = _norm(clean)
            if len(norm) >= 4:
                return norm
    for key in ("player_name", "full_name", "name", "player"):
        value = obj.get(key)
        if isinstance(value, str) and value.strip():
            clean = _clean_head_coach_name(value)
            norm = _norm(clean)
            if len(norm) >= 4:
                return norm
    return ""


def _push_chunk(ctx: dict, owner: str, raw: str):
    """One normalised evidence text chunk, attributed to ``owner`` when the JSON structure names one."""
    norm = _norm(raw)
    if not norm:
        return
    if owner:
        ctx["owned_chunks"].setdefault(owner, []).append(norm)
    else:
        ctx["generic_chunks"].append(norm)


def _walk_json(ctx: dict, obj, inherited_label: str = "", owner: str = ""):
    if isinstance(obj, dict):
        label = ""
        for key in ("label", "category"):
            if isinstance(obj.get(key), str) and obj.get(key).strip():
                label = obj[key].strip()
                break
        if not label:
            label = inherited_label
        local_owner = _owner_key(obj) or owner
        exchanges = obj.get("exchanges")
        if isinstance(exchanges, list):
            subject = obj.get("subject") or obj.get("subject_name")
            if isinstance(subject, str) and subject.strip():
                _add_coach(ctx, subject)
            for ex in exchanges:
                if isinstance(ex, dict) and isinstance(ex.get("answer"), str):
                    answer = ex["answer"]
                    ctx["transcript_answers"].append(answer)
                    if isinstance(subject, str) and subject.strip():
                        _add_transcript_entry(ctx, subject, answer)
        note = obj.get("press_conference_note")
        if isinstance(note, str):
            m = re.search(r"Coach\s+([^,;.]+?)\s+did not take questions", note)
            if m:
                _add_coach(ctx, m.group(1))
        if isinstance(obj.get("head_coach"), str):
            _add_coach(ctx, obj["head_coach"], obj.get("team") or obj.get("team_name")
                       or obj.get("team_abbr"))
        # get_coach_profile's wrapper: {"season", "team", "coach", ...profile fields}
        if (isinstance(obj.get("coach"), str)
                and any(k in obj for k in ("with_team_since", "record_with_team", "schemes",
                                           "this_season", "season_with_team"))):
            _add_coach(ctx, obj["coach"], obj.get("team") or obj.get("team_name"))
        # Player identity rows (get_player_season_stats and roster-like dicts).
        name = None
        for key in ("name", "player_name", "full_name", "player"):
            if isinstance(obj.get(key), str) and obj.get(key).strip():
                name = obj[key].strip()
                break
        if name:
            team = None
            for key in ("team", "team_name", "team_abbr", "team_abbreviation"):
                if isinstance(obj.get(key), str) and obj.get(key).strip():
                    team = obj[key].strip()
                    break
            position = obj.get("position") or obj.get("pos")
            _add_player(ctx, name, team, position if isinstance(position, str) else None)
        if "holder" in obj and "value" in obj:
            _add_record(ctx, obj, label)
        for key, value in obj.items():
            if isinstance(value, str):
                if str(key).lower() in _CHUNK_SKIP_KEYS:
                    continue
                _push_chunk(ctx, local_owner, value)
            elif isinstance(value, (dict, list)):
                _walk_json(ctx, value, label, local_owner)
    elif isinstance(obj, list):
        for item in obj:
            if isinstance(item, (dict, list)):
                _walk_json(ctx, item, inherited_label, owner)
            elif isinstance(item, str):
                _push_chunk(ctx, owner, item)


def build_evidence_context(evidence: str) -> dict:
    """Parse the writer's evidence into attributed transcripts, head coaches, people, and record rows."""
    ctx = _empty_context()
    text = evidence or ""
    ctx["full_norm"] = _norm(text)
    # Structured JSON tool results and the assignment brief. Each string value is a text chunk; an
    # object that names a person attributes its text to that person (never speakerless).
    spans = _json_spans(text)
    for start, end in spans:
        if end - start > 2_000_000:
            continue
        try:
            data = json.loads(text[start:end])
        except Exception:
            continue
        _walk_json(ctx, data)
    # Blank JSON spans so the plain-text pass never treats a JSON tool result as one speakerless corpus.
    chars = list(text)
    for start, end in spans:
        for i in range(max(0, start), min(end, len(chars))):
            if chars[i] != "\n":
                chars[i] = " "
    plain = "".join(chars)
    # Press-conference tool output (plain text blocks): every approved A:/OPENING: line belongs to the
    # block header's subject only. A header-less part is ambiguous and is not attributed to any coach.
    for m in re.finditer(r"(?m)^TOOL get_press_conference[^\n]*\n(.*?)(?=^TOOL |\Z)", plain, re.S):
        block = m.group(1)
        for part in re.split(r"\n\s*\n", block):
            lines = [ln.rstrip() for ln in part.strip().splitlines() if ln.strip()]
            if not lines:
                continue
            subject = ""
            hm = re.match(r"(.+?):\s*Week\s+\d+\s+vs\s+", lines[0])
            if hm:
                subject = _subject_from_header(hm.group(1))
                if subject:
                    _add_coach(ctx, subject)
            for line in lines[1:]:
                if line.startswith("A: ") or line.startswith("OPENING: "):
                    answer = line.split(":", 1)[1].strip()
                    ctx["transcript_answers"].append(answer)
                    if subject:
                        _add_transcript_entry(ctx, subject, answer)
    # Declined-note fallback when the tool result is plain text not JSON-wrapped.
    for m in re.finditer(r"Coach\s+([^,;.\n]+?)\s+did not take questions", plain):
        _add_coach(ctx, m.group(1))
    # Unstructured plain-text evidence chunks (questions and transcript answers excluded: they are not
    # speaker-attributed evidence for a named person).
    for line in plain.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("Q ") or re.match(r"^(?:A|OPENING|CLOSING):\s", stripped):
            continue
        _push_chunk(ctx, "", stripped)
    ctx["transcript_norms"] = [_norm(a) for a in ctx["transcript_answers"] if _norm(a)]
    return ctx


def _quote_segments(quote: str) -> list:
    parts = re.split(r"\s*(?:\.\.\.|\u2026|\[\.\.\.\]|\[\u2026\])\s*", quote or "")
    return [seg for seg in (_norm(p) for p in parts) if seg]


def _find_tokens(entry: str, needle: str, start: int = 0) -> int:
    """Index of ``needle`` in normalized ``entry`` at whole-token boundaries, or -1."""
    if not entry or not needle:
        return -1
    pos = max(0, start)
    while True:
        found = entry.find(needle, pos)
        if found < 0:
            return -1
        end = found + len(needle)
        before_ok = found == 0 or entry[found - 1] == " "
        after_ok = end == len(entry) or entry[end] == " "
        if before_ok and after_ok:
            return found
        pos = found + 1


def _contains_tokens(entry: str, needle: str) -> bool:
    return _find_tokens(entry, needle, 0) >= 0


def _matches_corpus(quote: str, corpus: list) -> bool:
    """Whether every normalized segment of ``quote`` appears in order, whole tokens, inside one entry.

    Normalized text is space-separated tokens, so a segment matches only at a token boundary: "play bet"
    never matches "play better". Ellipses must stay within one entry (one answer/opening, never two).
    """
    segments = _quote_segments(quote)
    if not segments:
        return False
    for entry in corpus:
        if not entry:
            continue
        pos = 0
        ok = True
        for seg in segments:
            found = _find_tokens(entry, seg, pos)
            if found < 0:
                ok = False
                break
            pos = found + len(seg)
        if ok:
            return True
    return False


def _resolve_speaker(article: str, masked: str, quote: dict, prev_sentence: str,
                     ctx: dict) -> dict:
    start, end = _sentence_span(masked, quote["start"], quote["end"])
    sentence = article[start:end].strip()
    rel_start = quote["start"] - start
    rel_end = quote["end"] - start
    window = _attribution_window(article[start:end], rel_start, rel_end)
    name = _speaker_from_window(window)
    # Pronoun fallback: "he said" in the touching clause, a unique name in the previous sentence.
    if not name and re.search(r"\b(?:he|she|they)\s+(?:" + _REPORT_VERBS + r")\b", window, re.I):
        prev_names = _names_in(prev_sentence)
        if len(prev_names) == 1:
            name = prev_names[0]
    coach_phrase = _coach_phrase(window)
    if not name and not coach_phrase and not _ANON_RE.search(window):
        # Some attributions sit at the head of the sentence across a short comma-free run.
        name = _speaker_from_window(sentence)
        coach_phrase = coach_phrase or _coach_phrase(sentence)
    is_named = bool(name)
    name_key = _norm(name) if name else ""
    # Resolve a single surname against the evidence's known people only when it is unique.
    if is_named and len(name.split()) == 1:
        matches = [p for p in ctx.get("people", {}) if p.split()[-1] == name_key]
        if len(matches) == 1:
            name_key = matches[0]
            name = ctx["display"].get(matches[0]) or " ".join(t.capitalize() for t in matches[0].split())
    is_coach = bool(
        coach_phrase or (is_named and name_key in ctx["head_coaches"])
        or (is_named and _plain(name)[:6] == "coach " and len(name.split()) >= 2)
    )
    # A generic "Coach Name" phrase is a head coach even before the evidence is consulted.
    if is_named and re.search(r"\bcoach\s+" + re.escape(name) + r"\b", window, re.I):
        is_coach = True
    if is_named:
        return {"speaker": name, "speaker_key": name_key,
                "speaker_kind": "head_coach" if is_coach else "named_person",
                "role_phrase": "coach" if is_coach else None,
                "attribution": window or sentence[:160]}
    if coach_phrase:
        return {"speaker": "head coach", "speaker_key": "", "speaker_kind": "head_coach",
                "role_phrase": "coach", "attribution": window or sentence[:160]}
    if _ANON_RE.search(window) or _ANON_RE.search(sentence):
        return {"speaker": "anonymous source", "speaker_key": "", "speaker_kind": "anonymous",
                "role_phrase": None, "attribution": window or sentence[:160]}
    if _GENERIC_ROLES.search(window):
        return {"speaker": "unnamed source", "speaker_key": "", "speaker_kind": "unnamed_role",
                "role_phrase": None, "attribution": window or sentence[:160]}
    return {"speaker": "", "speaker_key": "", "speaker_kind": "unattributed",
            "role_phrase": None, "attribution": window[:160]}


def _strict_named(strict_named):
    if strict_named is not None:
        return bool(strict_named)
    return os.environ.get("GROUNDED_STRICT_NAMED_QUOTES", "").strip().lower() in ("1", "on", "true", "yes")


def _matches_speaker_transcript(quote_text: str, who: dict, ctx: dict) -> bool:
    """Whether the quote is verbatim in a transcript attributed to THIS speaker (never another's)."""
    key = who.get("speaker_key") or ""
    if not key:
        return False
    corpus = (ctx.get("transcript_by_speaker") or {}).get(key) or []
    return _matches_corpus(quote_text, corpus)


def _matches_speaker_evidence(quote_text: str, who: dict, ctx: dict) -> bool:
    """Whether named-speaker speech has speaker-specific supporting evidence.

    Evidence owned by a JSON object that names this speaker is specific to him; unowned text counts only
    when the speaker's full name is in the same chunk. Another speaker's transcript/tool text never
    qualifies merely because the words occur somewhere in the evidence.
    """
    key = who.get("speaker_key") or ""
    if not key:
        return False
    owned = (ctx.get("owned_chunks") or {}).get(key) or []
    if owned and _matches_corpus(quote_text, owned):
        return True
    if " " not in key:
        return False
    for chunk in ctx.get("generic_chunks") or []:
        if _contains_tokens(chunk, key) and _matches_corpus(quote_text, [chunk]):
            return True
    return False


def analyze_quotes(article: str, evidence: str, ctx: dict | None = None,
                   strict_named=None) -> list:
    """Classify every quotation and return its provenance entries (and deterministic issues)."""
    ctx = ctx or build_evidence_context(evidence)
    text = article or ""
    quotes = extract_quotes(text)
    masked = _masked_quotes(text, quotes)
    strict = _strict_named(strict_named)
    # Previous sentence text for pronoun attribution, per quote.
    sentence_spans = [_sentence_span(masked, q["start"], q["end"]) for q in quotes]
    out = []
    for idx, quote in enumerate(quotes):
        start, end = sentence_spans[idx]
        prev_start, prev_end = (sentence_spans[idx - 1] if idx > 0 else (0, 0))
        prev_sentence = text[prev_start:prev_end].strip() if idx > 0 and prev_end <= start else ""
        who = _resolve_speaker(text, masked, quote, prev_sentence, ctx)
        segments = _quote_segments(quote["text"])
        matches_evidence = _matches_corpus(quote["text"], [ctx["full_norm"]]) if segments else False
        matches_transcript = (
            _matches_speaker_transcript(quote["text"], who, ctx)
            if segments and who["speaker_kind"] == "head_coach" else False)
        matches_speaker_evidence = (
            _matches_speaker_evidence(quote["text"], who, ctx) if segments else False)
        matches_unowned = (
            _matches_corpus(quote["text"], ctx.get("generic_chunks") or []) if segments else False)
        item = {
            "quote": quote["text"][:300],
            "speaker": who["speaker"],
            "speaker_kind": who["speaker_kind"],
            "role_phrase": who["role_phrase"],
            "attribution": who["attribution"][:240],
            "matches_evidence": bool(matches_evidence),
            "matches_speaker_evidence": bool(matches_speaker_evidence),
            "matches_transcript": bool(matches_transcript),
            "verified": False,
            "voiced_safe": False,
            "provenance": "unattributed",
            "category": None,
            "check": None,
        }
        kind = who["speaker_kind"]
        if kind == "head_coach":
            if matches_transcript:
                item.update(provenance="transcript", verified=True, voiced_safe=True)
            else:
                speaker = who["speaker"] or "the head coach"
                item.update(provenance="invented_head_coach")
                item["category"] = "quote_provenance"
                item["check"] = "head_coach_quote"
                item["issue"] = {
                    "claim": (f"Head-coach quotation attributed to {speaker} is not verbatim in any "
                              f"press conference transcript: \"{quote['text'][:240]}\""),
                    "verdict": "CONTRADICTED",
                    "evidence": "not in press conference transcript (head-coach quotes are transcript-only)",
                    "derived": False,
                    "category": "quote_provenance",
                    "check": "head_coach_quote",
                    "quote": quote["text"][:240],
                    "speaker": speaker,
                }
        elif kind == "named_person":
            if matches_speaker_evidence:
                item.update(provenance="evidence_backed", verified=True, voiced_safe=True)
            elif strict:
                item.update(provenance="invented_named")
                item["category"] = "quote_provenance"
                item["check"] = "named_quote_strict"
                item["issue"] = {
                    "claim": (f"Quotation attributed to {who['speaker']} is not verbatim in the "
                              f"evidence: \"{quote['text'][:240]}\""),
                    "verdict": "CONTRADICTED",
                    "evidence": "not in evidence (strict named-quote mode)",
                    "derived": False,
                    "category": "quote_provenance",
                    "check": "named_quote_strict",
                    "quote": quote["text"][:240],
                    "speaker": who["speaker"],
                }
            else:
                item.update(provenance="invented_named")
        elif kind in ("anonymous", "unnamed_role"):
            if matches_unowned:
                item.update(provenance="anonymous_texture", verified=True, voiced_safe=True)
            else:
                item.update(provenance="anonymous_texture")
        else:
            item.update(provenance="unattributed")
            if matches_evidence:
                item["verified"] = True
            item["voiced_safe"] = bool(matches_evidence)
        out.append(item)
    return out


# --------------------------------------------------------------------------------------------- identity
_HISTORICAL = re.compile(
    r"\b(?:former|formerly|previously|ex-|last\s+season|last\s+year|back\s+in|during|used\s+to|"
    r"at\s+the\s+time|then-|traded|acquired|signed\s+with|once\s+played|played\s+for|"
    r"in\s+(?:19|20)\d\d)\b", re.I,
)


_ID_ROLE_ALT = "|".join(
    re.escape(p) for p in sorted({p for _, ps in _ROLES for p in ps}, key=len, reverse=True))


def _adj_prefix():
    return r"(?:(?:starting|backup|star|rookie|veteran|interim|longtime|franchise)\s+)*"


def _identity_patterns():
    team = r"(?P<team>" + _TEAM_ALT + r")"
    role = r"(?P<role>" + _ID_ROLE_ALT + r")"
    name = r"(?P<name>" + _NAME_RE + r")"
    adj = _adj_prefix()
    return [
        re.compile(rf"(?<![\w'])(?:the\s+)?{team}\s+{adj}{role}\s+{name}"),
        re.compile(rf"\b{role}\s+{name}\s+(?:of|for)\s+(?:the\s+)?{team}"),
        re.compile(rf"{name}\s*,\s*(?:the\s+)?{team}(?:['\u2019]s|['\u2019])?\s+{adj}{role}"),
        re.compile(rf"(?<![\w'])(?:the\s+)?{team}(?:['\u2019]s|['\u2019])\s+{adj}{role}\s+{name}"),
    ]


_IDENTITY_PATTERNS = _identity_patterns()
_ID_ROLE_ONLY = re.compile(rf"\b(?P<role>{_ID_ROLE_ALT})\s+(?P<name>{_NAME_RE})")


def _sentences(text: str) -> list:
    out = []
    start = 0
    for m in re.finditer(r"(?<=[.!?])[\"'”’]?\s+|\n+", text or ""):
        if m.start() > start and text[start:m.start()].strip():
            out.append(text[start:m.start()].strip())
        start = m.end()
    if start < len(text or "") and text[start:].strip():
        out.append(text[start:].strip())
    return out


def _identity_issue(name: str, team_abbr: str | None, role_kind: str, role_phrase: str,
                    sentence: str, ctx: dict) -> dict | None:
    key = _norm(name)
    entry = ctx["people"].get(key)
    snippet = re.sub(r"\s+", " ", sentence).strip()[:260]
    team_label = team_abbr or ""
    positions = sorted(p for p in (entry or {}).get("positions", set()) if p)
    if role_kind == "coach":
        # Article calls this person a head coach.
        if entry and positions and not entry.get("is_coach"):
            return {
                "claim": (f"Misidentified role: article calls {name} a {role_phrase} "
                          f"(line: \"{snippet}\")"),
                "verdict": "CONTRADICTED",
                "evidence": f"evidence lists {name} as a player (position {', '.join(positions)})",
                "derived": False, "category": "identity", "check": "identity_role",
            }
        if team_abbr and ctx["coaches_by_team"].get(team_abbr):
            known = ctx["coaches_by_team"][team_abbr]
            if len(known) == 1 and key not in known:
                other_key = next(iter(known))
                other = ctx["display"].get(other_key, other_key)
                return {
                    "claim": (f"Misidentified head coach: article says {name} is the head coach of "
                              f"{team_label} (line: \"{snippet}\")"),
                    "verdict": "CONTRADICTED",
                    "evidence": f"evidence lists {other} as {team_label} head coach",
                    "derived": False, "category": "identity", "check": "head_coach_team",
                }
        if team_abbr and key in ctx["coach_teams"]:
            teams = ctx["coach_teams"][key]
            if len(teams) == 1 and team_abbr not in teams:
                return {
                    "claim": (f"Misidentified team: article places head coach {name} with "
                              f"{team_label} (line: \"{snippet}\")"),
                    "verdict": "CONTRADICTED",
                    "evidence": f"evidence lists {name} as head coach of {next(iter(teams))}",
                    "derived": False, "category": "identity", "check": "identity_team",
                }
        return None
    # Non-coach role.
    if entry and entry.get("is_coach") and not positions:
        return {
            "claim": (f"Misidentified role: article calls {name} a {role_phrase} "
                      f"(line: \"{snippet}\")"),
            "verdict": "CONTRADICTED",
            "evidence": f"evidence lists {name} as a head coach, not a player",
            "derived": False, "category": "identity", "check": "identity_role",
        }
    if entry and positions:
        allowed_kinds = set()
        for pos in positions:
            allowed_kinds |= _POSITION_KINDS.get(pos.upper(), set())
        if allowed_kinds and role_kind not in allowed_kinds:
            return {
                "claim": (f"Misidentified role: article calls {name} a {role_phrase} "
                          f"(line: \"{snippet}\")"),
                "verdict": "CONTRADICTED",
                "evidence": f"evidence lists {name} at position {', '.join(positions)}",
                "derived": False, "category": "identity", "check": "identity_role",
            }
    if team_abbr and entry and entry.get("teams"):
        teams = entry["teams"]
        if len(teams) == 1 and team_abbr not in teams:
            return {
                "claim": (f"Misidentified team: article places {name} with {team_label} "
                          f"(line: \"{snippet}\")"),
                "verdict": "CONTRADICTED",
                "evidence": f"evidence lists {name} with {next(iter(teams))}",
                "derived": False, "category": "identity", "check": "identity_team",
            }
    return None


def analyze_identity(article: str, ctx: dict) -> list:
    """Deterministic role/team identity findings against the evidence index (fail-open)."""
    if not ctx.get("people"):
        return []
    issues, seen = [], set()
    for sentence in _sentences(article or ""):
        if "?" in sentence or _HISTORICAL.search(sentence):
            continue
        found = []            # (span_start, name, team, role_kind, role_phrase)
        for pat in _IDENTITY_PATTERNS:
            for m in pat.finditer(sentence):
                name = _clean_name(m.group("name"))
                if not name:
                    continue
                role_phrase = m.group("role")
                role_kind = _ROLE_PHRASE_TO_KIND.get(role_phrase.lower())
                team = _team_abbr(m.group("team"))
                if role_kind:
                    found.append((m.start(), name, team, role_kind, role_phrase))
        # Role + Name without a team: only for role conflicts at the same position, and only if the
        # team-specific patterns above did not already cover this name in the sentence.
        covered = {_norm(name) for _, name, _, _, _ in found}
        for m in _ID_ROLE_ONLY.finditer(sentence):
            name = _clean_name(m.group("name"))
            if not name or _norm(name) in covered:
                continue
            role_phrase = m.group(1)
            role_kind = _ROLE_PHRASE_TO_KIND.get(role_phrase.lower())
            if role_kind:
                found.append((m.start(), name, None, role_kind, role_phrase))
        for _pos, name, team, role_kind, role_phrase in found:
            issue = _identity_issue(name, team, role_kind, role_phrase, sentence, ctx)
            if not issue:
                continue
            key = (issue["check"], _norm(name), team or "", role_kind)
            if key in seen:
                continue
            seen.add(key)
            issues.append(issue)
    return issues

# --------------------------------------------------------------------------------------------- records
_RECORD_SYNONYMS = {
    "touchdowns": "td", "touchdown": "td", "tds": "td", "td": "td",
    "yards": "yd", "yard": "yd", "yds": "yd", "yd": "yd",
    "receptions": "rec", "reception": "rec", "catches": "rec", "catch": "rec", "recs": "rec", "rec": "rec",
    "interceptions": "int", "interception": "int", "ints": "int", "int": "int",
    "points": "pts", "point": "pts", "pts": "pts", "pt": "pts",
    "passing": "pass", "pass": "pass", "threw": "pass", "throw": "pass", "throwing": "pass",
    "rushing": "rush", "rush": "rush", "running": "rush", "ran": "rush",
    "receiving": "receiving", "receives": "receiving",
    "sacks": "sack", "sack": "sack",
    "wins": "win", "win": "win", "losses": "loss", "loss": "loss",
    "field": "fg", "goals": "goal", "goal": "goal", "fgs": "fg", "fg": "fg",
    "completions": "comp", "completion": "comp", "comps": "comp", "comp": "comp",
    "attempts": "att", "attempt": "att", "att": "att",
    "returns": "ret", "return": "ret", "ret": "ret",
    "tackles": "tkl", "tackle": "tkl", "tkl": "tkl",
    "deflections": "pd", "passes": "pass", "forced": "ff", "fumbles": "fum",
}
_RECORD_STAT_STOP = frozenset({
    "in", "a", "an", "the", "of", "single", "all", "time", "nfl", "league", "record", "most",
    "best", "highest", "lowest", "mark", "season", "game", "career", "regular", "postseason",
    "playoff", "playoffs", "franchise", "team", "and", "or", "for", "by", "with", "to", "from",
})
_RECORD_SCOPE = {"season", "game", "career", "playoff", "postseason"}


def _canon_tokens(text: str) -> set:
    raw = re.findall(r"[a-z0-9]+", _norm(text).replace("single season", "single season"))
    # "single-season" and "single game" normalise to separate words; tokens below carry scope words.
    out = set()
    for tok in raw:
        if tok in _RECORD_STAT_STOP:
            if tok in _RECORD_SCOPE:
                out.add(tok)
            continue
        out.add(_RECORD_SYNONYMS.get(tok, tok))
    return out


def _record_entry_tokens(entry: dict) -> tuple:
    text = f"{entry.get('label', '')} {entry.get('category', '')}"
    tokens = _canon_tokens(text)
    scope = {t for t in tokens if t in _RECORD_SCOPE}
    stats = {t for t in tokens if t not in _RECORD_SCOPE}
    return stats, scope, tokens


_NUMBER_RE = re.compile(r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)")


def _same_number(a, b) -> bool:
    return a is not None and b is not None and abs(float(a) - float(b)) < 1e-6


def _article_number(text: str):
    m = re.search(r"\brecords?\s+(?:of|with|at|is|was|=)\s+(\d[\d,]*(?:\.\d+)?)", text, re.I)
    if m:
        return _number(m.group(1))
    m = re.search(r"(?:set|broke|breaking|broke|tied|tying|passed|surpassed|topped)\b[^.]{0,80}?"
                  r"\brecord\b[^.]{0,25}?(\d[\d,]*(?:\.\d+)?)", text, re.I)
    if m and not re.search(r"\bin\s+(?:19|20)\d\d\b", text[m.start():m.end()], re.I):
        # "broke the record with 30" style; ignore a year token.
        num = _number(m.group(1))
        if num is not None and not (1900 <= num <= 2100 and re.search(r"\b(?:19|20)\d\d\b", text)):
            return num
    return None


def _article_holder(sentence: str):
    verbs = re.search(r"\b(?:broke|breaks|breaking|passed|passes|surpassed|toppled|shattered|beat|beats|"
                     r"set|sets|setting|matched|matches|tied|ties)\b", sentence, re.I)
    if verbs:
        return None
    patterns = [
        rf"(?P<name>{_NAME_RE})['\u2019]s\s+(?:[A-Za-z-]+\s+){{0,5}}record\b",
        rf"(?P<name>{_NAME_RE})\s+(?:holds|owns)\s+the\b[^.]{{0,80}}\brecord\b",
        rf"\brecord\s+(?:held|owned)\s+by\s+(?P<name>{_NAME_RE})",
    ]
    for pat in patterns:
        m = re.search(pat, sentence)
        if m:
            name = _clean_name(m.group("name"))
            if name:
                return name
    return None


def analyze_records(article: str, ctx: dict) -> list:
    """Deterministic findings for explicit record claims against record rows in the evidence."""
    if not ctx.get("records"):
        return []
    issues = []
    for sentence in _sentences(article or ""):
        if not re.search(r"\brecords?\b", sentence, re.I) or "?" in sentence:
            continue
        if re.search(r"\b(?:could|might|would|may|projected|on\s+pace|if\s+he|chance\s+at|"
                     r"pursuit\s+of|chasing)\b", sentence, re.I):
            continue
        sent_tokens = _canon_tokens(sentence)
        sent_scope = {t for t in sent_tokens if t in _RECORD_SCOPE}
        matches = []
        for entry in ctx["records"]:
            if entry.get("rank") not in (None, 1):
                continue
            stats, scope, _all = _record_entry_tokens(entry)
            if not stats or not stats.issubset(sent_tokens):
                continue
            if scope and sent_scope and not (scope & sent_scope):
                continue
            matches.append(entry)
        if not matches:
            continue
        # If several categories match, narrow by a holder named in the sentence.
        holder = _article_holder(sentence)
        if len(matches) > 1 and holder:
            narrowed = [e for e in matches
                        if e["holder_key"].split()[-1] in _norm(holder)]
            if narrowed:
                matches = narrowed
        if len(matches) > 1 and len({(e["value"], e["season"]) for e in matches}) > 1:
            continue
        claim_num = _article_number(sentence)
        snippet = re.sub(r"\s+", " ", sentence).strip()[:260]
        if claim_num is not None:
            e = matches[0]
            if not any(_same_number(claim_num, v) for v in e["related_values"]):
                issues.append({
                    "claim": (f"Wrong record value: article gives {claim_num:g} for the "
                              f"{e['label'] or e['category']} record (line: \"{snippet}\")"),
                    "verdict": "CONTRADICTED",
                    "evidence": f"record book: {e['holder']} {e['value']:g}"
                                + (f" ({e['season']})" if e.get("season") else ""),
                    "derived": False, "category": "record", "check": "record_value",
                })
                continue
        if claim_num is not None:
            # The number matched; still check a possessive/holder claim ("X's ... record of 29").
            pass
        if holder:
            hkey = _norm(holder)
            e = matches[0]
            if e["holder_key"] != hkey and e["holder_key"].split()[-1] != hkey.split()[-1]:
                issues.append({
                    "claim": (f"Wrong record holder: article credits {holder} with the "
                              f"{e['label'] or e['category']} record (line: \"{snippet}\")"),
                    "verdict": "CONTRADICTED",
                    "evidence": f"record book: {e['holder']} {e['value']:g}",
                    "derived": False, "category": "record", "check": "record_holder",
                })
                continue
        # Record season / chronology: only when one entry, one year, and the sentence cites the holder.
        years = [int(y) for y in re.findall(r"\b(?:19|20)\d\d\b", sentence)]
        if len(matches) == 1 and len(years) == 1 and matches[0].get("season"):
            e = matches[0]
            holder_ok = holder is None or _norm(holder).split()[-1] == e["holder_key"].split()[-1]
            if holder_ok and years[0] != e["season"]:
                issues.append({
                    "claim": (f"Wrong record chronology: article places the {e['label'] or e['category']} "
                              f"record in {years[0]} (line: \"{snippet}\")"),
                    "verdict": "CONTRADICTED",
                    "evidence": f"record book: {e['holder']} {e['value']:g} in {e['season']}",
                    "derived": False, "category": "record", "check": "record_season",
                })
    return issues


# --------------------------------------------------------------------------------------------- entry point
def analyze(article: str, evidence: str, strict_named=None) -> dict:
    """All deterministic groundedness checks: quote provenance, identity, records.

    Returns ``{"quotes": [...], "issues": [...], "summary": {...}}``. Never raises: a failure in one
    check leaves that check empty rather than affecting the write path.
    """
    ctx = _empty_context()
    quotes = []
    issues = []
    checks = {}
    try:
        ctx = build_evidence_context(evidence)
    except Exception:
        ctx = _empty_context()
    try:
        quotes = analyze_quotes(article, evidence, ctx=ctx, strict_named=strict_named)
        quote_issues = []
        for q in quotes:
            found = q.pop("issue", None)
            if found:
                quote_issues.append(found)
        issues.extend(quote_issues)
        checks["quote_provenance"] = len(quote_issues)
    except Exception:
        checks["quote_provenance"] = 0
    for name, fn in (("identity", analyze_identity), ("record", analyze_records)):
        try:
            found = fn(article, ctx) or []
            issues.extend(found)
            checks[name] = len(found)
        except Exception:
            checks[name] = 0
    by_provenance = {}
    for q in quotes:
        by_provenance[q["provenance"]] = by_provenance.get(q["provenance"], 0) + 1
    summary = {
        "quotes_total": len(quotes),
        "by_provenance": by_provenance,
        "voiced_safe_quotes": sum(1 for q in quotes if q.get("voiced_safe")),
        "issues": len(issues),
        "issues_by_check": checks,
    }
    return {"quotes": quotes, "issues": issues, "summary": summary}


def quote_manifest(article: str, evidence: str, strict_named=None) -> dict:
    """Voiced-media manifest: which quotes are verified words a synthetic voice may say.

    Only transcript/evidence-backed quotations are ``safe`` by default; invented named or anonymous
    quotes are ``unsafe`` and listed with their provenance. This is the helper a voiced path should
    call once JR decides the real-name voiced-media rule (T-13); nothing in the article path calls it.
    """
    analysis = analyze(article, evidence, strict_named=strict_named)
    speech = [q for q in analysis["quotes"]
              if q["speaker_kind"] in ("head_coach", "named_person", "anonymous", "unnamed_role")]
    safe = [q for q in speech if q.get("voiced_safe")]
    unsafe = [q for q in speech if not q.get("voiced_safe")]
    return {
        "safe": safe,
        "unsafe": unsafe,
        "all": analysis["quotes"],
        "issues": analysis["issues"],
        "summary": analysis["summary"],
        "voiced_media_ok": not unsafe,
    }
