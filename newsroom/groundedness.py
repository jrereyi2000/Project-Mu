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

# D54 ledger-mode extraction: spans may be short, long, or multi-paragraph; non-speech quoted phrases are
# filtered later by speech construction/content (T-13 mode keeps _QUOTE_RE/_quote_is_speech unchanged).
_QUOTE_RE_LEDGER = re.compile(
    r'"([^"]{1,10000})"'
    r'|\u201c([^\u201d]{1,10000})\u201d'
    r'|\u2018([^\u2019]{1,10000})\u2019'
    r"|(?<![A-Za-z0-9])'([^'\n]{1,10000})'(?![A-Za-z0-9])"
)

_LEDGER_EXTRA_VERBS = (
    "joked|jokes|teased|teases|grinned|grins|snapped|snaps|stressed|stresses|emphasized|emphasises|"
    "reiterated|reiterates|suggested|suggests|argued|argues|boasted|boasts|bragged|brags|"
    "remembered|remembers|recalled|recalls|commented|comments|posted|posts|tweeted|tweets|"
    "texted|texts|agreed|agrees|snorted|snorts|muttered|mutters|whispered|whispers|barked|barks|"
    "shot\\s+back|fired\\s+back|replied|replies|answered|answers|responded|responds"
)
_NEGATION_TOKENS = frozenset({
    "not", "no", "never", "none", "nothing", "nobody", "neither", "nor", "without", "cannot",
    "cant", "wont", "dont", "didnt", "isnt", "arent", "wasnt", "werent", "hasnt", "havent",
    "hadnt", "shouldnt", "wouldnt", "couldnt", "aint", "barely", "hardly", "scarcely",
})


def _strip_possessive(name: str) -> str:
    clean = re.sub(r"['\u2019]s$", "", (name or "").strip()).strip()
    return re.sub(r"[.,:;!?]+$", "", clean).strip()


def _ledger_names_in(text: str) -> list:
    out = []
    for n in _names_in(text or ""):
        clean = _strip_possessive(n)
        if clean and clean not in out:
            out.append(clean)
    return out


def _teams_mentioned(text: str) -> set:
    found = set()
    for m in _TEAM_RE.finditer(text or ""):
        abbr = _team_abbr(m.group(0))
        if abbr:
            found.add(abbr)
    for m in re.finditer(r"(?<![A-Za-z])(ARI|ATL|BAL|BUF|CAR|CHI|CIN|CLE|DAL|DEN|DET|GB|HOU|IND|JAX|JAC|KC|"
                         r"LV|LAC|LAR|MIA|MIN|NE|NO|NYG|NYJ|PHI|PIT|SF|SEA|TB|TEN|WAS)(?![A-Za-z])",
                         text or ""):
        abbr = m.group(1)
        found.add("JAX" if abbr == "JAC" else ("WAS" if abbr == "WSH" else abbr))
    return found


def _speech_like_content(text: str) -> bool:
    """Whether a quoted span reads like a spoken utterance rather than a title/phrase nickname."""
    t = (text or "").strip()
    if not t:
        return False
    if re.search(r'[.!?]["\'\u201d\u2019]?$', t):
        return True
    return bool(re.search(
        r"\b(?:i|i'm|im|i've|ive|i'll|ill|i'd|id|me|my|mine|we|we're|we've|we'll|us|our|ours|"
        r"you|you're|you've|you'll|your|yours)\b", t, re.I))


def _ledger_direct_context(before: str, after: str, quote_text: str = "") -> bool:
    """True when the quotation sits in a speech construction (trailing/leading speech tag or colon)."""
    b, a = before or "", after or ""
    if re.search(rf"(?:{_VERB_RE_LEDGER.pattern})\b[^.!?;\n]{{0,140}}?[,:]\s*$", b, re.I):
        return True
    # M-6044 H3(a): a no-comma reporting verb directly before the quote ("Bryce Young said \"...\"",
    # "Bryce Young tells @x \"...\""). The verb must follow a speaker/role/pronoun, so a bare reporter
    # question ("Asked \"...\"") is not read as an attribution.
    m = re.search(
        rf"(?:{_VERB_RE_LEDGER.pattern})\b"
        r"(?:\s+(?:to\s+[A-Za-z@][\w@.'-]*|@[\w.-]+|reporters|everyone|us|me|him|her|them|the\s+media))?\s*$",
        b, re.I)
    if m and re.search(r"\b[A-Za-z]+\b", b[:m.start()]):
        prefix = b[:m.start()].strip().lower()
        if prefix not in ("when", "after", "before", "then", "while"):
            return True
    # M-6044 H3(b): possessive + noun + colon ("Bryce Young's message: \"...\"").
    if re.search(r"[A-Z][A-Za-z'\u2019.-]+(?:['\u2019]s|s['\u2019])\s+"
                 r"[a-z][A-Za-z'\u2019 -]{0,60}:\s*$", b):
        return True
    # Name: "quote" and Coach Name: "quote"
    if re.search(r"(?:[A-Z][A-Za-z'\u2019.-]+(?:\s+[A-Z][A-Za-z'\u2019.-]+){0,2})\s*:\s*$", b):
        return True
    tail = a.strip()
    if re.match(r"^(?:[,:]\s*)?(?:according\s+to|per)\b", tail, re.I):
        return True
    if re.match(r"^[,:]\s*", a):
        rest = re.sub(r"^[,:]\s*", "", a)
        if _VERB_RE_LEDGER.search(rest[:160]):
            # "..., he said" / "..., said Name" / "..., Name said"
            return True
    # M-6044 H3(c): trailing attribution after a closing ./!/? without a comma ("\"...\" Bryce Young said.").
    if re.match(
        r"^[\s,;:\-\u2014\u2013]*"
        r"(?:[A-Z][A-Za-z'\u2019.-]+(?:\s+[A-Z][A-Za-z'\u2019.-]+){0,2}"
        r"|he|she|they|the\s+[A-Za-z][A-Za-z'\u2019 -]{1,40})?\s*"
        rf"(?:{_VERB_RE_LEDGER.pattern})\b", a, re.I):
        return True
    if (quote_text or "").rstrip().endswith((",", ":", ";")) and tail:
        if re.match(r"^(?:he|she|they)\b", tail, re.I) and _VERB_RE_LEDGER.search(tail[:120]):
            return True
        if _VERB_RE_LEDGER.search(tail[:120]):
            return True
    return False


def _role_speaker(text: str, ctx: dict) -> str:
    """Resolve a role phrase like 'The Panthers quarterback' to the unique evidence player."""
    phrase = text or ""
    teams = _teams_mentioned(phrase)
    if not teams:
        return ""
    kinds = set()
    for m in re.finditer(rf"\b({_ROLE_ALT})\b", phrase, re.I):
        kind = _ROLE_PHRASE_TO_KIND.get(m.group(1).lower())
        if kind:
            kinds.add(kind)
    if not kinds:
        return ""
    matches = []
    for key, person in (ctx.get("people") or {}).items():
        if person.get("is_coach"):
            continue
        if not ((person.get("teams") or set()) & teams):
            continue
        p_kinds = set()
        for pos in person.get("positions") or []:
            p_kinds |= _POSITION_KINDS.get(str(pos).upper(), set())
        if p_kinds & kinds:
            matches.append((key, ctx.get("display", {}).get(key) or key))
    if len(matches) == 1:
        return matches[0][1]
    return ""


def _name_from_attr(before: str, after: str, ctx: dict) -> str:
    """Best named speaker from immediate attribution context (verb, colon, 'according to')."""
    for segment in (before or "", after or ""):
        m = re.search(r"\baccording\s+to\s+(?:the\s+)?([A-Z][A-Za-z'\u2019.-]+(?:\s+[A-Z][A-Za-z'\u2019.-]+){0,2})",
                      segment, re.I)
        if m:
            clean = _strip_possessive(m.group(1))
            if clean:
                return clean
    # M-6044 H3(b): possessive + noun + colon ("Bryce Young's message: ...").
    m = re.search(r"([A-Z][A-Za-z'\u2019.-]+(?:\s+[A-Z][A-Za-z'\u2019.-]+){0,2})['\u2019]s\s+"
                  r"[a-z][A-Za-z'\u2019 -]{0,60}:\s*$", (before or "").strip())
    if m:
        clean = _strip_possessive(m.group(1))
        if clean:
            return clean
    m = re.search(r"([A-Z][A-Za-z'\u2019.-]+(?:\s+[A-Z][A-Za-z'\u2019.-]+){0,2})\s*:\s*$",
                  (before or "").strip())
    if m:
        clean = _strip_possessive(m.group(1))
        if clean:
            return clean
    # Last speech verb in before/after: prefer a name on its left, then its right.
    for segment in (before or "", after or ""):
        verbs = list(_VERB_RE_LEDGER.finditer(segment))
        for vm in reversed(verbs):
            left_names = _ledger_names_in(segment[:vm.start()])
            if left_names:
                return left_names[-1]
            right_names = _ledger_names_in(segment[vm.end():])
            if right_names:
                return right_names[0]
    return _role_speaker(before, ctx) or _role_speaker(after, ctx)


def _previous_sentence_text(article: str, masked: str, sentence_start: int) -> str:
    prefix = masked[:max(0, int(sentence_start))]
    para = prefix.rfind("\n\n")
    base = para + 2 if para >= 0 else 0
    tail = masked[base:int(sentence_start)]
    parts, last = [], 0
    for m in re.finditer(r'(?<=[.!?])["\'\u201d\u2019]?\s+|\n+', tail):
        if m.start() > last:
            parts.append((last, m.start()))
        last = m.end()
    if last < len(tail):
        parts.append((last, len(tail)))
    for a, b in reversed(parts):
        piece = masked[base + a:base + b].strip()
        if piece:
            return article[base + a:base + b].strip()
    return ""


def _ledger_make_who(name: str, window: str, ctx: dict, ledger_index: dict) -> dict:
    clean = _strip_possessive((name or "").strip())
    if not clean:
        return {"speaker": "", "speaker_key": "", "speaker_kind": "unattributed",
                "role_phrase": None, "attribution": (window or "")[:160]}
    key = _norm(clean)
    if len(clean.split()) == 1:
        matches = [p for p in ctx.get("people", {}) if p.split()[-1] == key]
        if len(matches) == 1:
            key = matches[0]
            clean = ctx.get("display", {}).get(matches[0]) or clean
        elif not matches and ledger_index:
            led = [p for p in (ledger_index.get("by_speaker") or {}) if p.split()[-1] == key]
            if len(led) == 1:
                key = led[0]
                clean = (ledger_index.get("display") or {}).get(led[0]) or clean
    is_coach = bool(
        _coach_phrase(window or "") or key in ctx.get("head_coaches", set())
        or (clean.lower().startswith("coach ") and len(clean.split()) >= 2)
    )
    return {"speaker": clean, "speaker_key": key,
            "speaker_kind": "head_coach" if is_coach else "named_person",
            "role_phrase": "coach" if is_coach else None,
            "attribution": (window or "")[:160]}


def _ledger_quote_attribution(article: str, quote: dict, sentence_start: int, sentence_end: int,
                              prev_sentence: str, carried, ctx: dict, ledger_index: dict):
    """D54 ledger-mode speaker/speech resolution; None when the span is a quoted phrase, not speech."""
    before = article[sentence_start:quote["start"]]
    after = article[quote["end"]:sentence_end]
    window = f"{before} {after}".strip()
    direct = _ledger_direct_context(before, after, quote.get("text") or "")
    standalone = not before.strip() and not after.strip()
    if not direct and not standalone:
        return None
    if standalone and not _speech_like_content(quote["text"]):
        return None
    if _ANON_RE.search(before) or (direct and _ANON_RE.search(after)):
        return {"speaker": "anonymous source", "speaker_key": "", "speaker_kind": "anonymous",
                "role_phrase": None, "attribution": window[:160]}
    if _GENERIC_ROLES.search(before) or (direct and _GENERIC_ROLES.search(after)):
        # A concrete team+position role phrase is resolved to its unique player below.
        if not (_role_speaker(before, ctx) or _role_speaker(after, ctx)):
            return {"speaker": "unnamed source", "speaker_key": "", "speaker_kind": "unnamed_role",
                    "role_phrase": None, "attribution": window[:160]}
    name = _name_from_attr(before, after, ctx)
    if not name and not direct:
        prev_names = _ledger_names_in(prev_sentence)
        if len(prev_names) == 1:
            name = prev_names[0]
    if not name and direct:
        # Pronoun tag ("he said") resolves only against one name, else carried within the paragraph.
        if re.search(r"\b(?:he|she|they)\b", after, re.I):
            prev_names = _ledger_names_in(prev_sentence)
            if len(prev_names) == 1:
                name = prev_names[0]
    if not name and carried:
        # Carry the speaker forward through the same paragraph when the current sentence has no other name.
        prev_names = _ledger_names_in(prev_sentence)
        if len(prev_names) <= 1:
            name = carried.get("speaker") or ""
    if not name:
        return {"speaker": "", "speaker_key": "", "speaker_kind": "unattributed",
                "role_phrase": None, "attribution": window[:160]}
    return _ledger_make_who(name, window, ctx, ledger_index)


def _matches_any_ledger(quote_text: str, ledger_index: dict):
    if not ledger_index:
        return None
    segments = _quote_segments(quote_text)
    if not segments:
        return None
    for entry in ledger_index.get("entries") or []:
        pos, ok = 0, True
        for seg in segments:
            found = _find_tokens(entry["text"], seg, pos)
            if found < 0:
                ok = False
                break
            pos = found + len(seg)
        if ok:
            return entry
    return None

_REPORT_VERBS = (
    r"said|says|say|told|tells|tell|added|adds|noted|notes|explained|explains|asked|asks|replied|"
    r"replies|responded|responds|continued|continues|insisted|insists|acknowledged|acknowledges|"
    r"admitted|admits|conceded|concedes|claimed|claims|wrote|writes|stated|states|answered|answers|"
    r"announced|announces|shouted|shouts|yelled|yells|quipped|quips|warned|warns|smiled|smiles|"
    r"laughed|laughs|put\s+it"
)
_VERB_RE = re.compile(rf"\b(?:{_REPORT_VERBS})\b", re.I)
_VERB_RE_LEDGER = re.compile(rf"\b(?:{_REPORT_VERBS}|{_LEDGER_EXTRA_VERBS})\b", re.I)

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
        # G1 deterministic expansion: structured facts from the writer's evidence (fail-open).
        "season": None,
        "games": [],              # {home, away, home_score, away_score, week, season, source}
        "stats": {},              # player_key -> [{scope, week, opponent, season, team, stats}]
        "team_records": {},       # team_abbr -> [{w, l, t, pf, pa, diff, division, season, source}]
        "division_orders": {},    # division -> [{order: [abbr...], season, source}]
        "awards": [],             # {award, season, winner, winner_key, team, source}
        "injuries": [],           # {player_name, player_key, team, season, week, ...}
        "moves": [],              # parsed Week/Offseason move lines
        "trades": [],             # parsed executed trade legs
        "contracts": {},          # player_key -> [contract facts]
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


def _parsed_json_objects(text: str) -> list:
    """Every JSON object/array in evidence as (start, end, data), robust to prose braces in the prompt.

    Two layouts exist: the live writer's evidence is a brief + task prompt followed by
    ``TOOL name(args):\\n<result>`` blocks, while the capture comparison joins the tool results without
    headers. A balanced-brace scan handles inline JSON (unit fixtures); a line-start ``{``/``[``
    ``raw_decode`` finds each concatenated tool result past the prompt; and a header-then-JSON scan
    catches a result that starts on the same line as its ``TOOL`` header. Only valid JSON spans are
    returned, so an unmatched brace in prompt prose cannot swallow the tool results after it.
    """
    decoder = json.JSONDecoder()
    found, occupied = [], []

    def overlaps(a: int, b: int) -> bool:
        return any(a < e and s < b for s, e in occupied)

    def add(start: int, end: int, data):
        if end - start > 2_000_000 or overlaps(start, end):
            return
        found.append((start, end, data))
        occupied.append((start, end))

    for start, end in _json_spans(text):
        if end - start > 2_000_000:
            continue
        try:
            data = json.loads(text[start:end])
        except Exception:
            continue
        add(start, end, data)
    for m in re.finditer(r"(?m)^[{\[]", text):
        start = m.start()
        if overlaps(start, start + 1):
            continue
        try:
            data, end = decoder.raw_decode(text, start)
        except Exception:
            continue
        add(start, end, data)
    for m in re.finditer(r"(?m)^TOOL [^\n]*:\s*([{\[].*)$", text):
        start = m.start(1)
        if overlaps(start, start + 1):
            continue
        try:
            data, end = decoder.raw_decode(text, start)
        except Exception:
            continue
        add(start, end, data)
    found.sort(key=lambda item: item[0])
    return found


def build_evidence_context(evidence: str) -> dict:
    """Parse the writer's evidence into attributed transcripts, head coaches, people, and record rows."""
    ctx = _empty_context()
    text = evidence or ""
    ctx["full_norm"] = _norm(text)
    # Structured JSON tool results and the assignment brief. Each string value is a text chunk; an
    # object that names a person attributes its text to that person (never speakerless).
    parsed = _parsed_json_objects(text)
    for _start, _end, data in parsed:
        _walk_json(ctx, data)
        try:
            _extract_structured(ctx, data)
        except Exception:
            pass
    # Blank parsed JSON spans so the plain-text pass never treats a JSON tool result as one speakerless corpus.
    chars = list(text)
    for start, end, _data in parsed:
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


def _ledger_index(ledger_quotes) -> dict:
    """Index canonical ledger rows by normalized speaker name, keeping quote ids and source kinds.

    ``ledger_quotes`` items may carry ``speaker``/``speaker_name``, ``text``/``quote_text``,
    ``quote_id``/``id`` and ``source_kind``. Malformed rows are skipped (fail-open).
    """
    index = {"by_speaker": {}, "entries": [], "display": {}}
    for raw in ledger_quotes or []:
        if not isinstance(raw, dict):
            continue
        text = raw.get("text")
        if text is None:
            text = raw.get("quote_text")
        if text is None:
            text = raw.get("quote")
        speaker = raw.get("speaker") or raw.get("speaker_name") or ""
        clean = _clean_head_coach_name(str(speaker))
        key = _norm(clean)
        norm = _norm(str(text or ""))
        if not key or not norm:
            continue
        entry = {
            "speaker": clean,
            "speaker_key": key,
            "text": norm,
            "quote_id": raw.get("quote_id") if raw.get("quote_id") is not None else raw.get("id"),
            "source_kind": str(raw.get("source_kind") or "").strip(),
            "team_abbr": _team_abbr(str(raw.get("team_abbr") or raw.get("team") or "")),
        }
        index["by_speaker"].setdefault(key, []).append(entry)
        index["entries"].append(entry)
        index["display"].setdefault(key, clean)
    return index


def _matches_ledger(quote_text: str, who: dict, ledger_index: dict, kinds=None, context_text=None):
    """The canonical ledger entry this quote matches verbatim for THIS speaker, or None.

    Ledger mode adds two precision guards: a team named in the attribution/sentence must not contradict the
    entry's team (same-name players, M-5800 L5d), and an ellipsis may not drop a negation from the entry
    (M-5800 M4)."""
    if not ledger_index:
        return None
    key = who.get("speaker_key") or ""
    if not key:
        return None
    entries = ledger_index.get("by_speaker", {}).get(key) or []
    if kinds is not None:
        entries = [e for e in entries if e.get("source_kind") in kinds]
    if not entries:
        return None
    segments = _quote_segments(quote_text)
    if not segments:
        return None
    mentioned = _teams_mentioned(context_text or "") if context_text else set()
    quote_tokens = set(" ".join(segments).split())
    for entry in entries:
        team = entry.get("team_abbr")
        if mentioned and team and team not in mentioned:
            continue
        pos = 0
        ok = True
        for seg in segments:
            found = _find_tokens(entry["text"], seg, pos)
            if found < 0:
                ok = False
                break
            pos = found + len(seg)
        if not ok:
            continue
        # M-6044 M4: a quote must not drop a negation from its ledger entry, whether it spans several
        # ellipsis segments or is a single-segment substring ("play well enough" inside "I did not ...").
        entry_tokens = set(entry["text"].split())
        if (entry_tokens & _NEGATION_TOKENS) - quote_tokens:
            continue
        return entry
    return None


def _resolve_speaker(article: str, masked: str, quote: dict, prev_sentence: str,
                     ctx: dict, ledger_index: dict | None = None) -> dict:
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
        elif not matches and ledger_index:
            led = [p for p in (ledger_index.get("by_speaker") or {}) if p.split()[-1] == name_key]
            if len(led) == 1:
                name_key = led[0]
                name = (ledger_index.get("display") or {}).get(led[0]) or name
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


def _masked_quotes_ledger(article: str, quotes: list) -> str:
    """Mask every quoted span with a non-whitespace placeholder (length preserved) for sentence boundaries."""
    chars = list(article or "")
    for q in quotes:
        for i in range(max(0, q["start"]), min(len(chars), q["end"])):
            chars[i] = "x"
    return "".join(chars)


def _extract_quotes_ledger(article: str) -> list:
    out = []
    for m in _QUOTE_RE_LEDGER.finditer(article or ""):
        inner = next((g for g in m.groups() if g is not None), "")
        if not (inner or "").strip():
            continue
        out.append({"start": m.start(), "end": m.end(), "raw": m.group(0), "text": inner.strip()})
    return out


def _named_quote_ledger_issue(quote: str, speaker: str, unattributed: bool = False) -> dict:
    if unattributed:
        claim = (f"Unattributed quotation is not verbatim in the canonical quote ledger: "
                 f"\"{quote[:240]}\"")
        speaker = speaker or "unattributed"
    else:
        claim = (f"Quotation attributed to {speaker} is not verbatim in the "
                 f"canonical quote ledger: \"{quote[:240]}\"")
    return {
        "claim": claim, "verdict": "CONTRADICTED",
        "evidence": "not in canonical quote ledger (ledger-only mode)",
        "derived": False, "category": "quote_provenance", "check": "named_quote_ledger",
        "quote": quote[:240], "speaker": speaker,
    }


def _analyze_quotes_ledger(article: str, evidence: str, ctx: dict, strict_named,
                           ledger_quotes, ledger_only: bool) -> list:
    text = article or ""
    quotes = _extract_quotes_ledger(text)
    masked = _masked_quotes_ledger(text, quotes)
    strict = _strict_named(strict_named)
    ledger_idx = _ledger_index(ledger_quotes)
    out, carried, last_para = [], None, None
    for quote in quotes:
        sentence_start, sentence_end = _sentence_span(masked, quote["start"], quote["end"])
        para = text.rfind("\n\n", 0, quote["start"])
        if para != last_para:
            carried = None
            last_para = para
        prev_sentence = _previous_sentence_text(text, masked, sentence_start)
        who = _ledger_quote_attribution(text, quote, sentence_start, sentence_end,
                                        prev_sentence, carried, ctx, ledger_idx)
        if who is None:
            continue
        if who.get("speaker_kind") in ("named_person", "head_coach") and who.get("speaker"):
            carried = dict(who)
        sentence = text[sentence_start:sentence_end]
        segments = _quote_segments(quote["text"])
        matches_evidence = _matches_corpus(quote["text"], [ctx["full_norm"]]) if segments else False
        matches_transcript = (
            _matches_speaker_transcript(quote["text"], who, ctx)
            if segments and who["speaker_kind"] == "head_coach" else False)
        matches_speaker_evidence = (
            _matches_speaker_evidence(quote["text"], who, ctx) if segments else False)
        matches_unowned = (
            _matches_corpus(quote["text"], ctx.get("generic_chunks") or []) if segments else False)
        ledger_coach = (_matches_ledger(quote["text"], who, ledger_idx,
                                        kinds=("press_transcript",), context_text=sentence)
                        if segments and who["speaker_kind"] == "head_coach" else None)
        ledger_named = (_matches_ledger(quote["text"], who, ledger_idx, context_text=sentence)
                        if segments and who["speaker_kind"] == "named_person" else None)
        item = {
            "quote": quote["text"][:300],
            "speaker": who["speaker"],
            "speaker_kind": who["speaker_kind"],
            "role_phrase": who["role_phrase"],
            "attribution": who["attribution"][:240],
            "start": quote["start"],
            "end": quote["end"],
            "matches_evidence": bool(matches_evidence),
            "matches_speaker_evidence": bool(matches_speaker_evidence),
            "matches_transcript": bool(matches_transcript),
            "verified": False,
            "voiced_safe": False,
            "provenance": "unattributed",
            "category": None,
            "check": None,
            "ledger_quote_id": None,
        }
        kind = who["speaker_kind"]
        if kind == "head_coach":
            if matches_transcript or ledger_coach:
                item.update(provenance="transcript", verified=True, voiced_safe=True)
                if ledger_coach:
                    item["ledger_quote_id"] = ledger_coach.get("quote_id")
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
                    "derived": False, "category": "quote_provenance", "check": "head_coach_quote",
                    "quote": quote["text"][:240], "speaker": speaker,
                }
        elif kind == "named_person":
            if ledger_named:
                item.update(provenance="ledger", verified=True, voiced_safe=True)
                item["ledger_quote_id"] = ledger_named.get("quote_id")
            elif ledger_only:
                item.update(provenance="invented_named")
                item["category"] = "quote_provenance"
                item["check"] = "named_quote_ledger"
                item["issue"] = _named_quote_ledger_issue(quote["text"], who["speaker"])
            elif matches_speaker_evidence:
                item.update(provenance="evidence_backed", verified=True, voiced_safe=False)
            elif strict:
                item.update(provenance="invented_named")
                item["category"] = "quote_provenance"
                item["check"] = "named_quote_strict"
                item["issue"] = {
                    "claim": (f"Quotation attributed to {who['speaker']} is not verbatim in the "
                              f"evidence: \"{quote['text'][:240]}\""),
                    "verdict": "CONTRADICTED",
                    "evidence": "not in evidence (strict named-quote mode)",
                    "derived": False, "category": "quote_provenance", "check": "named_quote_strict",
                    "quote": quote["text"][:240], "speaker": who["speaker"],
                }
            else:
                item.update(provenance="invented_named")
        elif kind in ("anonymous", "unnamed_role"):
            item.update(provenance="anonymous_texture", verified=bool(matches_unowned),
                        voiced_safe=False)
        else:  # unattributed spoken quote (unresolved speaker / ambiguous pronoun)
            any_ledger = _matches_any_ledger(quote["text"], ledger_idx)
            all_transcripts = [n for vals in (ctx.get("transcript_by_speaker") or {}).values() for n in vals]
            any_transcript = _matches_corpus(quote["text"], all_transcripts) if segments else False
            if any_ledger:
                item.update(provenance="ledger", verified=True, voiced_safe=True)
                item["ledger_quote_id"] = any_ledger.get("quote_id")
            elif any_transcript:
                item.update(provenance="transcript", verified=True, voiced_safe=True)
            elif ledger_only:
                item.update(provenance="unattributed")
                item["category"] = "quote_provenance"
                item["check"] = "named_quote_ledger"
                item["issue"] = _named_quote_ledger_issue(quote["text"], who.get("speaker") or "",
                                                           unattributed=True)
        out.append(item)
    return out


def analyze_quotes(article: str, evidence: str, ctx: dict | None = None,
                   strict_named=None, ledger_quotes=None, ledger_only: bool = False) -> list:
    """Classify every quotation and return its provenance entries (and deterministic issues).

    ``ledger_quotes`` (optional) is the canonical quote ledger for the as-of-week: a list of rows with
    ``speaker``/``speaker_name``, ``text``/``quote_text``, optional ``quote_id`` and ``source_kind``. When it is
    supplied, a verbatim match for the attributed speaker is canonical (`ledger`, or `transcript` for a head
    coach's press-transcript entry) and ``voiced_safe``. With ``ledger_only=True`` (D54 strict mode) a named
    person's quotation not matching the ledger is a CONTRADICTED ``named_quote_ledger`` finding. Without
    ``ledger_quotes`` the behaviour is the original T-13 provenance logic exactly.
    """
    ctx = ctx or build_evidence_context(evidence)
    if ledger_quotes is not None:
        return _analyze_quotes_ledger(article or "", evidence or "", ctx, strict_named,
                                      ledger_quotes, ledger_only)
    text = article or ""
    quotes = extract_quotes(text)
    masked = _masked_quotes(text, quotes)
    strict = _strict_named(strict_named)
    ledger_idx = _ledger_index(ledger_quotes) if ledger_quotes is not None else None
    # Previous sentence text for pronoun attribution, per quote.
    sentence_spans = [_sentence_span(masked, q["start"], q["end"]) for q in quotes]
    out = []
    for idx, quote in enumerate(quotes):
        start, end = sentence_spans[idx]
        prev_start, prev_end = (sentence_spans[idx - 1] if idx > 0 else (0, 0))
        prev_sentence = text[prev_start:prev_end].strip() if idx > 0 and prev_end <= start else ""
        who = _resolve_speaker(text, masked, quote, prev_sentence, ctx, ledger_index=ledger_idx)
        segments = _quote_segments(quote["text"])
        matches_evidence = _matches_corpus(quote["text"], [ctx["full_norm"]]) if segments else False
        matches_transcript = (
            _matches_speaker_transcript(quote["text"], who, ctx)
            if segments and who["speaker_kind"] == "head_coach" else False)
        matches_speaker_evidence = (
            _matches_speaker_evidence(quote["text"], who, ctx) if segments else False)
        matches_unowned = (
            _matches_corpus(quote["text"], ctx.get("generic_chunks") or []) if segments else False)
        ledger_coach = (_matches_ledger(quote["text"], who, ledger_idx, kinds=("press_transcript",))
                        if ledger_idx is not None and segments and who["speaker_kind"] == "head_coach" else None)
        ledger_named = (_matches_ledger(quote["text"], who, ledger_idx)
                        if ledger_idx is not None and segments and who["speaker_kind"] == "named_person" else None)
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
        if ledger_idx is not None:
            item["ledger_quote_id"] = None
        kind = who["speaker_kind"]
        if kind == "head_coach":
            if matches_transcript or ledger_coach:
                item.update(provenance="transcript", verified=True, voiced_safe=True)
                if ledger_coach:
                    item["ledger_quote_id"] = ledger_coach.get("quote_id")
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
            if ledger_named:
                item.update(provenance="ledger", verified=True, voiced_safe=True)
                item["ledger_quote_id"] = ledger_named.get("quote_id")
            elif ledger_only:
                item.update(provenance="invented_named")
                item["category"] = "quote_provenance"
                item["check"] = "named_quote_ledger"
                item["issue"] = {
                    "claim": (f"Quotation attributed to {who['speaker']} is not verbatim in the "
                              f"canonical quote ledger: \"{quote['text'][:240]}\""),
                    "verdict": "CONTRADICTED",
                    "evidence": "not in canonical quote ledger (ledger-only mode)",
                    "derived": False,
                    "category": "quote_provenance",
                    "check": "named_quote_ledger",
                    "quote": quote["text"][:240],
                    "speaker": who["speaker"],
                }
            elif matches_speaker_evidence:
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


def _quote_removal_bounds(text: str, all_quotes: list, quote: dict) -> tuple:
    """Deterministic sentence range to delete for one unledgered quotation (M-6234 / D59).

    The range covers the sentence holding the quote (its attribution phrase included) and, when the
    quote ends a sentence but a short same-line reporting attribution follows without a comma
    ("\"...\" Bryce Young said."), that attribution too. No new words are ever written."""
    start, end = int(quote["start"]), int(quote["end"])
    masked = _masked_quotes_ledger(text, all_quotes)
    sent_start = 0
    for m in re.finditer(r'(?<=[.!?])["\'\u201d\u2019]?\s+|\n+', masked[:start]):
        sent_start = m.end()
    quote_text = (quote.get("text") or "").strip()
    inner_terminal = bool(re.search(r'[.!?]["\'\u201d\u2019)]*$', quote_text))
    if inner_terminal or (end < len(text) and text[end] in ".!?\"'\u201d\u2019)]"):
        base_end = end
        if not inner_terminal:
            m = re.match(r'["\'\u201d\u2019)]*[.!?]["\'\u201d\u2019)]*', text[end:])
            if m:
                base_end = end + m.end()
    else:
        m = re.search(r'[.!?][\"\'\u201d\u2019)]*(?=\s|$)', text[end:])
        base_end = end + m.end() if m else end
    line_tail = text[base_end:].split("\n", 1)[0]
    tail_end = base_end + len(line_tail)
    if 0 < len(line_tail.strip()) <= 200 and len(line_tail.split()) <= 16 \
            and _VERB_RE_LEDGER.search(line_tail):
        m = re.search(r'[.!?][\"\'\u201d\u2019)]*(?=\s|$)', line_tail)
        if m:
            tail_end = base_end + m.end()
        return sent_start, tail_end
    return sent_start, max(base_end, end)


def remove_unledgered_quotes(article: str, evidence: str = "", ledger_quotes=None,
                             ledger_only: bool = True) -> dict:
    """Hold + deterministic removal for an invented named quote that survived the one rewrite (JR D59).

    Finds every quotation the canonical ledger gate marks CONTRADICTED (named_quote_ledger /
    head_coach_quote) and deletes the sentence that contains it (plus a short trailing attribution),
    writing no new words. Returns ``{"text", "removed", "issues"}`` where ``issues`` is the residual
    quote-provenance findings on the cleaned text. With ``ledger_quotes=None`` it is a no-op.
    """
    text = article or ""
    if ledger_quotes is None:
        return {"text": text, "removed": 0, "issues": []}
    try:
        ctx = build_evidence_context(evidence or "")
        quotes = _extract_quotes_ledger(text)
        items = analyze_quotes(text, evidence or "", ctx=ctx, ledger_quotes=ledger_quotes,
                               ledger_only=ledger_only)
    except Exception:
        return {"text": text, "removed": 0, "issues": []}
    targets = []
    for it in items or []:
        issue = it.get("issue")
        if not isinstance(issue, dict):
            continue
        if str(issue.get("verdict") or "").upper() != "CONTRADICTED":
            continue
        if str(issue.get("category") or "") != "quote_provenance":
            continue
        if it.get("start") is None or it.get("end") is None:
            continue
        targets.append(it)
    if not targets:
        return {"text": text, "removed": 0, "issues": []}
    by_span = {(q["start"], q["end"]): q for q in quotes}
    intervals = []
    for it in targets:
        q = by_span.get((int(it["start"]), int(it["end"]))) or {
            "start": int(it["start"]), "end": int(it["end"]), "text": it.get("quote") or ""}
        intervals.append(_quote_removal_bounds(text, quotes, q))
    merged = []
    for a, b in sorted(intervals):
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    cleaned = text
    for a, b in reversed(merged):
        cleaned = cleaned[:a] + cleaned[b:]
    cleaned = re.sub(r"[ \t]+\n", "\n", cleaned)
    cleaned = re.sub(r"\n[ \t]+", "\n", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"[ \t]+([.,;:!?])", r"\1", cleaned)
    cleaned = cleaned.strip()
    residual = []
    try:
        after = analyze_quotes(cleaned, evidence or "", ledger_quotes=ledger_quotes, ledger_only=ledger_only)
        residual = [it["issue"] for it in (after or [])
                    if isinstance(it.get("issue"), dict)
                    and str(it["issue"].get("category") or "") == "quote_provenance"]
    except Exception:
        residual = []
    return {"text": cleaned, "removed": len(targets), "issues": residual}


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
    team = r"(?P<team>" + _TEAM_ALT + r")(?![A-Za-z])"
    role = r"(?P<role>" + _ID_ROLE_ALT + r")(?![A-Za-z])"
    name = r"(?P<name>" + _NAME_RE + r")"
    adj = _adj_prefix()
    return [
        re.compile(rf"(?<![\w'])(?:the\s+)?{team}\s+{adj}{role}\s+{name}"),
        re.compile(rf"\b{role}\s+{name}\s+(?:of|for)\s+(?:the\s+)?{team}"),
        re.compile(rf"{name}\s*,\s*(?:the\s+)?{team}(?:['\u2019]s|['\u2019])?\s+{adj}{role}"),
        re.compile(rf"(?<![\w'])(?:the\s+)?{team}(?:['\u2019]s|['\u2019])\s+{adj}{role}\s+{name}"),
    ]


_IDENTITY_PATTERNS = _identity_patterns()
_ID_ROLE_ONLY = re.compile(rf"\b(?P<role>{_ID_ROLE_ALT})(?![A-Za-z])\s+(?P<name>{_NAME_RE})")


def _sentences(text: str) -> list:
    out = []
    start = 0
    for m in re.finditer(r"(?<=[.!?])[\"'\u201d\u2019]?\s+|\n+", text or ""):
        if m.start() > start and text[start:m.start()].strip():
            out.append(text[start:m.start()].strip())
        start = m.end()
    if start < len(text or "") and text[start:].strip():
        out.append(text[start:].strip())
    return out


_INITIAL_PERIOD_RE = re.compile(r"\b(?:[A-Z]\.)+(?=\s+[A-Z])|\b(?:Mr|Mrs|Ms|Dr|Jr|Sr|St|vs|No|Inc|etc)\.", re.I)


def _claim_sentences(text: str) -> list:
    """Sentence split for G1 checks that keeps initials ('C. Burr') and abbreviations intact."""
    protected = _INITIAL_PERIOD_RE.sub(lambda m: m.group(0).replace(".", "\u2024"), text or "")
    return [s.replace("\u2024", ".") for s in _sentences(protected)]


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


# --------------------------------------------------------------------------------------------- G1 structured evidence
def _int_or_none(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return None
    return None


def _num_from_word(text):
    """Parse a small integer/digit token used in prose ('two', '14', '1,652')."""
    if text is None:
        return None
    raw = str(text).strip().lower().replace(",", "")
    words = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
             "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
             "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
             "nineteen": 19, "twenty": 20}
    if raw in words:
        return float(words[raw])
    try:
        return float(raw)
    except ValueError:
        return None


def _parse_money(raw):
    """Parse a tool money string ('$8.18M', '$200K', '-$29.5M', 'not known') or prose money into dollars."""
    if raw is None:
        return None
    text = str(raw).strip().replace(",", "")
    if not text or "not known" in text.lower():
        return None
    m = re.search(r"(-?)\s*\$?\s*(\d+(?:\.\d+)?)\s*(billion|million|thousand|[BMK])?\b", text, re.I)
    if not m:
        return None
    value = float(m.group(2))
    unit = (m.group(3) or "").lower()
    if unit in ("b", "billion"):
        value *= 1_000_000_000
    elif unit in ("m", "million"):
        value *= 1_000_000
    elif unit in ("k", "thousand"):
        value *= 1_000
    # A bare dollar figure without a unit is dollars only when it has no decimals like a cap count.
    if m.group(1):
        value = -value
    return value


def _canon_division(text):
    m = re.search(r"\b(AFC|NFC)\s+(East|North|South|West)\b", str(text or ""), re.I)
    if not m:
        return str(text or "").strip()
    return f"{m.group(1).upper()} {m.group(2).capitalize()}"


def _team_mentions(text: str) -> list:
    """Every team alias mention in prose as (start, end, canonical_abbr)."""
    out = []
    for m in _TEAM_RE.finditer(text or ""):
        abbr = _team_abbr(m.group(1))
        if abbr:
            out.append((m.start(), m.end(), abbr))
    return out


def _team_label(abbr: str) -> str:
    aliases = _TEAM_ALIASES.get(abbr) or ()
    return aliases[0] if aliases else (abbr or "")


def _resolve_name_key(name: str, keys) -> str | None:
    """Resolve a prose name against an evidence index of normalised person keys.

    Exact full name first; then tolerant initial/full-name matching (``C. Burr`` vs ``Christopher
    Burr``); a bare surname only when it is unique in the evidence. Ambiguous names return None
    (fail-open — never guess a player).
    """
    key = _norm(name)
    if not key:
        return None
    keys = set(keys or ())
    if not keys:
        return None
    if key in keys:
        return key
    tokens = key.split()
    matches = []
    for candidate in keys:
        ct = candidate.split()
        if len(ct) == len(tokens) and all(
                a == b or (len(a) == 1 and b.startswith(a)) or (len(b) == 1 and a.startswith(b))
                for a, b in zip(tokens, ct)):
            matches.append(candidate)
        elif len(ct) == 2 and len(ct[0]) == 1 and len(tokens) >= 2 \
                and ct[0] == tokens[0][0] and ct[-1] == tokens[-1]:
            matches.append(candidate)
        elif len(tokens) == 2 and len(tokens[0]) == 1 and len(ct) >= 2 \
                and tokens[0] == ct[0][0] and ct[-1] == tokens[-1]:
            matches.append(candidate)
    if len(matches) == 1:
        return matches[0]
    if len(tokens) == 1:
        surnames = [k for k in keys if k.split()[-1] == tokens[0]]
        if len(surnames) == 1:
            return surnames[0]
    return None


def _person_mentions(text: str, keys) -> list:
    """Resolved full-name mentions in prose as (start, end, key, display)."""
    mentions, seen = [], set()
    for m in re.finditer(_NAME_RE, text or ""):
        clean = _clean_name(m.group(0))
        if not clean:
            continue
        key = _resolve_name_key(clean, keys)
        if not key:
            continue
        pair = (m.start(), m.end(), key)
        if pair in seen:
            continue
        seen.add(pair)
        mentions.append((m.start(), m.end(), key, clean))
    return mentions


def _money_close(claim, expected) -> bool:
    if claim is None or expected is None:
        return False
    return abs(float(claim) - float(expected)) <= max(1.0, 0.005 * abs(float(expected)))


def _add_game(ctx: dict, home, away, home_score, away_score, *, week=None, season=None, source=""):
    if not home or not away:
        return
    hs, as_ = _number(home_score), _number(away_score)
    if hs is None or as_ is None:
        return
    row = {"home": home, "away": away, "home_score": hs, "away_score": as_,
           "week": _int_or_none(week), "season": _int_or_none(season) or ctx.get("season"),
           "source": source}
    signature = (row["season"], row["week"], home, away, hs, as_)
    if any((g["season"], g["week"], g["home"], g["away"], g["home_score"], g["away_score"]) == signature
           for g in ctx["games"]):
        return
    ctx["games"].append(row)


def _add_game_from_dict(ctx: dict, game: dict, *, week=None, season=None, source=""):
    if not isinstance(game, dict):
        return
    week = _int_or_none(game.get("week")) or _int_or_none(week)
    season = _int_or_none(game.get("season")) or _int_or_none(season) or ctx.get("season")
    home = away = None
    hs = as_ = None
    if game.get("home_score") is not None and game.get("away_score") is not None:
        home = _team_abbr(str(game.get("home_team") or ""))
        away = _team_abbr(str(game.get("away_team") or ""))
        hs, as_ = game.get("home_score"), game.get("away_score")
    if (not home or not away) and isinstance(game.get("matchup"), str):
        m = re.match(r"^\s*(?P<away>.+?)\s+(?P<as>\d{1,3})\s*@\s*(?P<home>.+?)\s+(?P<hs>\d{1,3})\s*$",
                     game["matchup"])
        if m:
            away = away or _team_abbr(m.group("away"))
            home = home or _team_abbr(m.group("home"))
            as_ = as_ if as_ is not None else m.group("as")
            hs = hs if hs is not None else m.group("hs")
    if home and away and hs is not None and as_ is not None:
        _add_game(ctx, home, away, hs, as_, week=week, season=season, source=source)


def _add_team_record(ctx: dict, team_abbr: str, *, wins=None, losses=None, ties=None, pf=None, pa=None,
                     diff=None, division=None, season=None, source=""):
    if not team_abbr:
        return
    w, l, t = _int_or_none(wins), _int_or_none(losses), _int_or_none(ties) or 0
    if w is None or l is None:
        return
    pf_i = _number(pf)
    pa_i = _number(pa)
    if diff is None and pf_i is not None and pa_i is not None:
        diff_i = int(round(pf_i - pa_i))
    elif isinstance(diff, str):
        m = re.search(r"[+-]?\d+", diff)
        diff_i = int(m.group(0)) if m else None
    else:
        diff_i = _int_or_none(diff)
    row = {"w": w, "l": l, "t": t, "pf": None if pf_i is None else int(round(pf_i)),
           "pa": None if pa_i is None else int(round(pa_i)), "diff": diff_i,
           "division": _canon_division(division) if division else None,
           "season": _int_or_none(season) or ctx.get("season"), "source": source}
    existing = ctx["team_records"].setdefault(team_abbr, [])
    if any({k: e[k] for k in row} == row for e in existing):
        return
    existing.append(row)


def _record_from_string(ctx: dict, team_abbr: str, record: str, *, pf=None, pa=None, diff=None,
                        division=None, season=None, source=""):
    m = re.match(r"^\s*(\d{1,2})-(\d{1,2})(?:-(\d{1,2}))?\s*$", str(record or ""))
    if not m:
        return
    _add_team_record(ctx, team_abbr, wins=m.group(1), losses=m.group(2), ties=m.group(3) or 0,
                     pf=pf, pa=pa, diff=diff, division=division, season=season, source=source)


def _handle_division_lines(ctx: dict, mapping, *, season=None, source=""):
    if not isinstance(mapping, dict):
        return
    for division, rows in mapping.items():
        if not isinstance(rows, list):
            continue
        canon_div = _canon_division(division)
        order = []
        for row in rows:
            team_abbr = None
            if isinstance(row, str):
                m = re.match(r"^\s*(?P<team>.+?)\s*\(ID:\s*\d+\)\s+(?P<w>\d{1,2})-(?P<l>\d{1,2})"
                             r"(?:-(?P<t>\d{1,2}))?(?:,\s*PF\s+(?P<pf>-?\d+),\s*PA\s+(?P<pa>-?\d+),"
                             r"\s*diff\s+(?P<diff>[+-]?\d+))?", row)
                if not m:
                    continue
                team_abbr = _team_abbr(m.group("team")) or _team_abbr(row.split("(ID:")[0])
                if not team_abbr:
                    continue
                _add_team_record(ctx, team_abbr, wins=m.group("w"), losses=m.group("l"),
                                 ties=m.group("t") or 0, pf=m.group("pf"), pa=m.group("pa"),
                                 diff=m.group("diff"), division=canon_div,
                                 season=season or ctx.get("season"), source=source)
            elif isinstance(row, dict):
                team_abbr = _team_abbr(str(row.get("team") or row.get("team_name") or ""))
                if not team_abbr:
                    continue
                _record_from_string(ctx, team_abbr, row.get("record") or row.get("record_str"),
                                    pf=row.get("points_for", row.get("pf")),
                                    pa=row.get("points_against", row.get("pa")),
                                    diff=row.get("point_differential", row.get("diff")),
                                    division=canon_div, season=season or ctx.get("season"),
                                    source=source)
            if team_abbr:
                order.append(team_abbr)
        if order:
            ctx["division_orders"].setdefault(canon_div, []).append(
                {"order": order, "season": season or ctx.get("season"), "source": source})


def _handle_slate(ctx: dict, slate, *, season=None, source=""):
    if not isinstance(slate, dict):
        return
    week = _int_or_none(slate.get("week"))
    season = _int_or_none(slate.get("season")) or _int_or_none(season) or ctx.get("season")
    games = slate.get("all_games") or slate.get("games") or []
    if not isinstance(games, list):
        return
    for game in games:
        _add_game_from_dict(ctx, game, week=week, season=season, source=source)
        if isinstance(game, dict) and isinstance(game.get("key_injuries"), dict):
            for side, team_field in (("away", "away_team"), ("home", "home_team")):
                team_abbr = _team_abbr(str(game.get(team_field) or ""))
                for item in game["key_injuries"].get(side) or []:
                    _add_injury(ctx, item, team_abbr=team_abbr, season=season, week=week,
                                 source=source + ":key_injuries")


def _handle_standings_json(ctx: dict, obj: dict):
    standings = obj.get("standings")
    if isinstance(standings, dict):
        _handle_division_lines(ctx, standings, season=obj.get("season"), source="standings")
    elif isinstance(standings, list):
        for row in standings:
            if isinstance(row, dict):
                team_abbr = _team_abbr(str(row.get("team") or ""))
                if team_abbr:
                    _record_from_string(ctx, team_abbr, row.get("record"),
                                        pf=row.get("points_for", row.get("pf")),
                                        pa=row.get("points_against", row.get("pa")),
                                        diff=row.get("point_differential", row.get("diff")),
                                        season=obj.get("season") or ctx.get("season"),
                                        source="standings")


def _handle_schedule(ctx: dict, obj: dict):
    team = _team_abbr(str(obj.get("team") or obj.get("team_name") or ""))
    season = _int_or_none(obj.get("season")) or ctx.get("season")
    if team and isinstance(obj.get("record"), str):
        _record_from_string(ctx, team, obj.get("record"), pf=obj.get("points_for"),
                            pa=obj.get("points_against"), diff=obj.get("point_differential"),
                            season=season, source="schedule")
    for item in obj.get("season_schedule") or []:
        if not isinstance(item, dict):
            continue
        if str(item.get("status") or "").upper() != "COMPLETED":
            continue
        m = re.match(r"^\s*([WLT])\s+(\d{1,3})-(\d{1,3})\s*$", str(item.get("outcome") or ""))
        if not m or not team:
            continue
        opponent = _team_abbr(str(item.get("matchup") or ""))
        if not opponent:
            continue
        team_score, opp_score = int(m.group(2)), int(m.group(3))
        is_home = str(item.get("matchup") or "").strip().lower().startswith("vs")
        if is_home:
            _add_game(ctx, team, opponent, team_score, opp_score, week=item.get("week"), season=season,
                      source="schedule")
        else:
            _add_game(ctx, opponent, team, opp_score, team_score, week=item.get("week"), season=season,
                      source="schedule")


def _parse_stat_category(category: str, text: str) -> dict:
    """Canonical stat values from one prose stat category string (passing/rushing/receiving/defense/...)."""
    out = {}
    cat = str(category or "").lower()
    s = str(text or "")
    if cat == "passing":
        if (m := re.search(r"(-?\d[\d,]*)\s*yds", s)):
            out["pass_yards"] = _number(m.group(1))
        if (m := re.search(r"(\d+)\s*TD", s)):
            out["pass_tds"] = _number(m.group(1))
        if (m := re.search(r"(\d+)\s*INT", s)):
            out["pass_ints"] = _number(m.group(1))
        if (m := re.search(r"(\d+)\s*sacks?\s*taken", s)):
            out["sacks_taken"] = _number(m.group(1))
    elif cat == "rushing":
        if (m := re.search(r"(-?\d[\d,]*)\s*yds", s)):
            out["rush_yards"] = _number(m.group(1))
        if (m := re.search(r"(\d+)\s*TD", s)):
            out["rush_tds"] = _number(m.group(1))
    elif cat == "receiving":
        if (m := re.search(r"(\d+)\s*rec\b", s)):
            out["receptions"] = _number(m.group(1))
        if (m := re.search(r"(-?\d[\d,]*)\s*yds", s)):
            out["rec_yards"] = _number(m.group(1))
        if (m := re.search(r"(\d+)\s*TD", s)):
            out["rec_tds"] = _number(m.group(1))
    elif cat == "defense":
        labels = {"tkl": "tackles", "tackle": "tackles", "tackles": "tackles",
                  "sack": "sacks", "sacks": "sacks", "tfl": "tfl", "int": "def_ints",
                  "pd": "deflections", "ff": "forced_fumbles", "fr": "fumble_recoveries",
                  "def td": "def_tds", "safety": "safeties"}
        for m in re.finditer(r"(\d+(?:\.\d+)?)\s+(tkl|tackles?|sacks?|TFL|INT|PD|FF|FR|def TD|safety)\b",
                             s, re.I):
            key = labels.get(m.group(2).lower())
            if key and not re.match(r"\s+return\b", s[m.end():], re.I):
                out.setdefault(key, _number(m.group(1)))
    elif cat == "kicking":
        if (m := re.search(r"(\d+)/(\d+)\s*FG", s)):
            out["fgm"], out["fga"] = _number(m.group(1)), _number(m.group(2))
        if (m := re.search(r"long\s+(\d+)", s)):
            out["fg_long"] = _number(m.group(1))
        if (m := re.search(r"(\d+)/(\d+)\s*XP", s)):
            out["xpm"], out["xpa"] = _number(m.group(1)), _number(m.group(2))
    return {k: v for k, v in out.items() if v is not None}


def _add_stats_entry(ctx: dict, name: str, stats: dict, *, scope: str, week=None, opponent=None,
                     season=None, team=None, position=None, source=""):
    if not isinstance(name, str) or not name.strip() or not stats:
        return
    clean = name.strip()
    key = _norm(clean)
    if not key:
        return
    ctx["display"].setdefault(key, clean)
    row = {"scope": scope, "week": _int_or_none(week), "opponent": opponent,
           "season": _int_or_none(season) or ctx.get("season"),
           "team": _team_abbr(team) if team else None,
           "position": str(position or "").strip().upper() or None,
           "stats": {k: float(v) for k, v in stats.items() if v is not None},
           "source": source}
    if not row["stats"]:
        return
    existing = ctx["stats"].setdefault(key, [])
    signature = (row["scope"], row["week"], row["opponent"], tuple(sorted(row["stats"].items())))
    if any((e["scope"], e["week"], e["opponent"], tuple(sorted(e["stats"].items()))) == signature
           for e in existing):
        return
    existing.append(row)


def _handle_player_stats(ctx: dict, obj: dict):
    name = obj.get("name") or obj.get("player_name")
    if not isinstance(name, str) or not name.strip():
        return
    team = obj.get("team")
    position = obj.get("position")
    season = _int_or_none(obj.get("season")) or ctx.get("season")
    ss = obj.get("season_stats")
    if isinstance(ss, dict):
        stats = {}
        for cat, text in ss.items():
            if isinstance(text, str):
                stats.update(_parse_stat_category(str(cat), text))
        if isinstance(obj.get("games_played"), (int, float)):
            stats["games_played"] = _number(obj.get("games_played"))
        _add_stats_entry(ctx, name, stats, scope="season", season=season, team=team,
                         position=position, source="season_stats")
    post = obj.get("postseason_stats")
    if isinstance(post, dict):
        stats = {}
        for cat, text in post.items():
            if isinstance(text, str):
                stats.update(_parse_stat_category(str(cat), text))
        _add_stats_entry(ctx, name, stats, scope="postseason", season=season, team=team,
                         position=position, source="postseason_stats")


_STANDOUT_STAT_RE = (
    ("pass_yards", r"(\d[\d,]*)\s+pass\s+yds"),
    ("pass_tds", r"(\d[\d,]*)\s+pass\s+TDs?"),
    ("rush_yards", r"(\d[\d,]*)\s+rush\s+yds"),
    ("rush_tds", r"(\d[\d,]*)\s+rush\s+TDs?"),
    ("rec_yards", r"(\d[\d,]*)\s+rec\s+yds"),
    ("rec_tds", r"(\d[\d,]*)\s+rec\s+TDs?"),
    ("receptions", r"(\d[\d,]*)\s+rec\b(?!\s+yds)"),
)


def _parse_standout(ctx: dict, item: dict):
    if not isinstance(item, dict):
        return
    who = str(item.get("player") or "")
    m = re.match(r"^\s*(?P<name>[^(]+?)\s*(?:\((?P<pos>[^,]+),\s*(?P<team>[^)]+)\))?\s*$", who)
    if not m:
        return
    name = m.group("name").strip()
    team = (m.group("team") or "").strip() or None
    position = (m.group("pos") or "").strip() or None
    stats_text = item.get("stats") or ""
    stats = {}
    for key, pattern in _STANDOUT_STAT_RE:
        mm = re.search(pattern, stats_text, re.I)
        if mm:
            stats[key] = _number(mm.group(1))
    _add_stats_entry(ctx, name, stats, scope="game", week=item.get("week_earned") or item.get("week"),
                     team=team, position=position, source="standout")


def _handle_box_score(ctx: dict, obj: dict):
    _add_game_from_dict(ctx, obj, week=obj.get("week"), season=obj.get("season"), source="box_score")
    game = None
    mu = obj.get("matchup")
    if isinstance(mu, str):
        m = re.match(r"^\s*(?P<away>.+?)\s+(?P<as>\d{1,3})\s*@\s*(?P<home>.+?)\s+(?P<hs>\d{1,3})\s*$", mu)
        if m:
            game = (_team_abbr(m.group("away")), _team_abbr(m.group("home")))
    week = _int_or_none(obj.get("week"))
    for line in obj.get("key_performances") or []:
        if not isinstance(line, str):
            continue
        m = re.match(r"^\s*(?P<name>[^()]+?)\s*\((?P<pos>[^,]+),\s*(?P<team>[^)]+)\):\s*(?P<body>.*)$", line)
        if not m:
            continue
        team_abbr = _team_abbr(m.group("team"))
        body = m.group("body")
        stats = {}
        mm = re.search(r"(\d[\d,]*)\s+pass\s+yds,\s*(\d+)\s+TD,\s*(\d+)\s+INT", body, re.I)
        if mm:
            stats.update(pass_yards=_number(mm.group(1)), pass_tds=_number(mm.group(2)),
                         pass_ints=_number(mm.group(3)))
        mm = re.search(r"(\d[\d,]*)\s+rush\s+yds,\s*(\d+)\s+TD", body, re.I)
        if mm:
            stats.update(rush_yards=_number(mm.group(1)), rush_tds=_number(mm.group(2)))
        mm = re.search(r"(\d+)\s+rec,\s*(\d[\d,]*)\s+rec\s+yds,\s*(\d+)\s+TD", body, re.I)
        if mm:
            stats.update(receptions=_number(mm.group(1)), rec_yards=_number(mm.group(2)),
                         rec_tds=_number(mm.group(3)))
        opponent = None
        if game and team_abbr:
            opponent = game[1] if team_abbr == game[0] else game[0] if team_abbr == game[1] else None
        _add_stats_entry(ctx, m.group("name").strip(), stats, scope="game", week=week, opponent=opponent,
                         team=team_abbr, position=m.group("pos").strip(), source="box_score")
    for field in ("defensive_performances", "kicking"):
        for line in obj.get(field) or []:
            if not isinstance(line, str):
                continue
            m = re.match(r"^\s*(?P<name>[^()]+?)\s*\((?P<pos>[^,]+),\s*(?P<team>[^)]+)\):\s*(?P<body>.*)$", line)
            if not m:
                continue
            team_abbr = _team_abbr(m.group("team"))
            cat = "defense" if field == "defensive_performances" else "kicking"
            stats = _parse_stat_category(cat, m.group("body"))
            opponent = None
            if game and team_abbr:
                opponent = game[1] if team_abbr == game[0] else game[0] if team_abbr == game[1] else None
            _add_stats_entry(ctx, m.group("name").strip(), stats, scope="game", week=week, opponent=opponent,
                             team=team_abbr, position=m.group("pos").strip(), source="box_score")


# --------------------------------------------------------------------------------------------- G1 awards/injuries/transactions
_AWARD_PATTERNS = (
    ("Super Bowl MVP", "SBMVP"), ("Most Valuable Player", "MVP"),
    ("Offensive Player of the Year", "OPOY"), ("Defensive Player of the Year", "DPOY"),
    ("Offensive Rookie of the Year", "OROY"), ("Defensive Rookie of the Year", "DROY"),
    ("Coach of the Year", "COTY"), ("First Team All-Pro", "First Team All-Pro"),
    ("First-Team All-Pro", "First Team All-Pro"), ("First team All-Pro", "First Team All-Pro"),
    ("Second Team All-Pro", "Second Team All-Pro"), ("Second-Team All-Pro", "Second Team All-Pro"),
    ("Second team All-Pro", "Second Team All-Pro"),
    ("All-Pro", "All-Pro"), ("SBMVP", "SBMVP"), ("MVP", "MVP"), ("OPOY", "OPOY"),
    ("DPOY", "DPOY"), ("OROY", "OROY"), ("DROY", "DROY"), ("COTY", "COTY"),
)
_AWARD_CLAIM_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(p) for p, _ in sorted(_AWARD_PATTERNS, key=lambda x: -len(x[0])))
    + r")\b", re.I)


def _canon_award(text: str):
    raw = re.sub(r"\s+", " ", str(text or "").strip())
    low = raw.lower()
    table = (
        ("super bowl mvp", "SBMVP"), ("sbmvp", "SBMVP"), ("most valuable player", "MVP"),
        ("mvp", "MVP"), ("offensive player of the year", "OPOY"), ("opoy", "OPOY"),
        ("defensive player of the year", "DPOY"), ("dpoy", "DPOY"),
        ("offensive rookie of the year", "OROY"), ("oroy", "OROY"),
        ("defensive rookie of the year", "DROY"), ("droy", "DROY"),
        ("coach of the year", "COTY"), ("coty", "COTY"),
        ("first team all-pro", "First Team All-Pro"), ("first-team all-pro", "First Team All-Pro"),
        ("second team all-pro", "Second Team All-Pro"), ("second-team all-pro", "Second Team All-Pro"),
        ("all-pro", "All-Pro"),
    )
    for needle, canon in table:
        if low == needle or low.startswith(needle + " ") or low.endswith(" " + needle):
            return canon
    return None


def _add_award(ctx: dict, award, season, winner, *, team=None, source=""):
    canon = _canon_award(award) if award else None
    if not canon or not isinstance(winner, str) or not winner.strip():
        return
    season_i = _int_or_none(season)
    key = _norm(winner)
    if not key:
        return
    ctx["display"].setdefault(key, winner.strip())
    row = {"award": canon, "season": season_i, "winner": winner.strip(), "winner_key": key,
           "team": _team_abbr(str(team or "")), "source": source}
    if any((a["award"], a["season"], a["winner_key"]) == (canon, season_i, key) for a in ctx["awards"]):
        return
    ctx["awards"].append(row)


def _parse_award_year_string(text: str):
    """Parse '2035 MVP' / '2034 First Team All-Pro (WR)' -> (year, award)."""
    m = re.match(r"^\s*(?:(?P<year>(?:19|20)\d\d)\s+)?(?P<award>.+?)(?:\s+\([^)]*\))?\s*$", str(text or ""))
    if not m:
        return None, None
    return _int_or_none(m.group("year")), _canon_award(m.group("award"))


def _handle_team_history(ctx: dict, obj: dict):
    team = obj.get("team")
    for season_row in obj.get("seasons") or []:
        if not isinstance(season_row, dict):
            continue
        season = _int_or_none(season_row.get("season"))
        awards = season_row.get("awards") or []
        if isinstance(awards, list):
            for entry in awards:
                if not isinstance(entry, str):
                    continue
                if ":" in entry:
                    award, winner = entry.split(":", 1)
                else:
                    continue
                _add_award(ctx, award.strip(), season, winner.strip(), team=team, source="team_history")


def _add_injury(ctx: dict, item, *, team=None, team_abbr=None, season=None, week=None, source=""):
    if not isinstance(item, dict):
        return
    name = item.get("player_name") or item.get("name") or item.get("player")
    if not isinstance(name, str) or not name.strip():
        return
    clean = name.strip()
    key = _norm(clean)
    if not key:
        return
    team_raw = team_abbr or item.get("team_abbr") or item.get("team")
    if not team_raw and isinstance(team, str) and not team.isdigit():
        team_raw = team
    abbr = _team_abbr(str(team_raw)) if team_raw and not str(team_raw).isdigit() else None
    pos = item.get("position")
    if abbr or pos:
        _add_player(ctx, clean, abbr, pos if isinstance(pos, str) else None)
    season_i = _int_or_none(item.get("season")) or _int_or_none(season) or ctx.get("season")
    week_i = _int_or_none(item.get("week")) or _int_or_none(week)
    row = {
        "player_name": clean, "player_key": key, "team": abbr,
        "position": str(pos).strip().upper() if pos else None,
        "season": season_i, "week": week_i,
        "injury_type": str(item.get("injury_type") or "").strip(),
        "duration": str(item.get("duration") or "").strip(),
        "weeks_remaining": _int_or_none(item.get("weeks_remaining")),
        "is_ir": bool(item.get("is_ir")),
        "is_starter": item.get("is_starter", item.get("depth_starter")),
        "is_key_injury": item.get("is_key_injury", item.get("is_starting_qb")),
        "source": source,
    }
    if any(all(e.get(k) == row[k] for k in ("player_key", "season", "week", "team", "is_ir",
                                             "weeks_remaining", "injury_type", "duration"))
           for e in ctx["injuries"]):
        return
    ctx["injuries"].append(row)


_MOVE_TYPES = ("SIGNED", "RELEASED", "RE_SIGNED", "EXTENDED", "RESTRUCTURED", "TRADED")


def _split_player_pos(left: str):
    text = (left or "").strip()
    m = re.match(r"^\s*(?P<pos>[A-Z0-9/]{1,4})\s+(?P<name>.+?)\s*$", text)
    if m and not m.group("pos").isdigit():
        return m.group("pos"), m.group("name").strip()
    return None, text


def _parse_move_line(ctx: dict, line: str):
    if not isinstance(line, str) or " · " not in line:
        return
    parts = [p.strip() for p in line.split(" · ")]
    if len(parts) < 3:
        return
    period, typ, body = parts[0], parts[1].upper(), parts[2]
    if typ not in _MOVE_TYPES and not typ.startswith("TRADED"):
        return
    week = _int_or_none(re.search(r"Week\s+(\d+)", period).group(1)) if re.search(r"Week\s+(\d+)", period) else None
    years = money = start = from_team = dead_money = None
    player_name = pos = team = None
    verb = None
    # Terms are after the first colon in the body segment.
    main, _, terms = body.partition(":")
    if typ == "SIGNED":
        m = re.match(r"^\s*(?P<team>.+?)\s+signed\s+(?P<rest>.+?)\s*$", main)
        if not m:
            return
        team = _team_abbr(m.group("team"))
        rest = m.group("rest")
        if "practice squad" in rest:
            return
        origin_m = re.search(r"\s*\((?P<origin>[^)]+)\)\s*$", rest)
        origin = origin_m.group("origin") if origin_m else ""
        rest = rest[:origin_m.start()].strip() if origin_m else rest.strip()
        pos, player_name = _split_player_pos(rest)
        if origin.startswith("from the "):
            from_team = _team_abbr(origin[len("from the "):])
        if (mm := re.search(r"(\d+)\s+years?", terms or "")):
            years = int(mm.group(1))
        if (mm := re.search(r"\$[\d.,]+\s*[MK]?", terms or "")):
            money = _parse_money(mm.group(0))
    elif typ == "RELEASED":
        m = re.match(r"^\s*(?P<team>.+?)\s+released\s+(?P<rest>.+?)\s*$", main)
        if not m:
            return
        team = _team_abbr(m.group("team"))
        pos, player_name = _split_player_pos(m.group("rest"))
    elif typ in ("RE_SIGNED", "EXTENDED"):
        m = re.match(r"^\s*(?P<team>.+?)\s+(?:re-signed|extended)\s+(?P<rest>.+?)\s*$", main)
        if not m:
            return
        team = _team_abbr(m.group("team"))
        pos, player_name = _split_player_pos(m.group("rest"))
        if (mm := re.search(r"(\d+)\s+years?", terms or "")):
            years = int(mm.group(1))
        if (mm := re.search(r"\$[\d.,]+\s*[MK]?", terms or "")):
            money = _parse_money(mm.group(0))
        if (mm := re.search(r"new deal starts\s+(\d{4})", terms or "")):
            start = int(mm.group(1))
    elif typ == "RESTRUCTURED":
        m = re.match(r"^\s*(?P<team>.+?)\s+restructured\s+(?P<rest>.+?)\s*$", main)
        if not m:
            return
        team = _team_abbr(m.group("team"))
        rest = m.group("rest")
        if "'s contract" in rest:
            left, _sep, tail = rest.partition("'s contract")
            pos, player_name = _split_player_pos(left)
            terms = tail.lstrip(": ") + " " + (terms or "")
        else:
            pos, player_name = _split_player_pos(rest)
        if (mm := re.search(r"freed\s+(\$[\d.,]+\s*[MK]?)", terms or "")):
            money = _parse_money(mm.group(1))
    else:
        return
    if not isinstance(player_name, str) or not player_name.strip():
        return
    for extra in parts[3:]:
        if extra.lower().startswith("dead money "):
            dead_money = _parse_money(extra[len("dead money "):])
    row = {"type": typ, "week": week, "team": team, "player_name": player_name.strip(),
           "player_key": _norm(player_name), "position": pos, "years": years, "money": money,
           "start": start, "from_team": from_team, "dead_money": dead_money, "raw": line}
    if any(e["raw"] == line for e in ctx["moves"]):
        return
    ctx["display"].setdefault(row["player_key"], row["player_name"])
    ctx["moves"].append(row)


def _parse_trade_line(ctx: dict, line: str):
    if not isinstance(line, str) or "TRADE" not in line.upper():
        return
    parts = [p.strip() for p in line.split(" · ")]
    if len(parts) < 3:
        return
    week_m = re.search(r"Week\s+(\d+)", parts[0])
    week = int(week_m.group(1)) if week_m else None
    sides_idx = next((i for i, p in enumerate(parts) if "acquired" in p.lower()), None)
    if sides_idx is None:
        return
    for side in parts[sides_idx].split(";"):
        m = re.match(r"^\s*(?P<receiver>.+?)\s+acquired\s+(?P<items>.+?)\s+from\s+the\s+(?P<sender>.+?)\s*$",
                     side)
        if not m:
            continue
        receiver = _team_abbr(m.group("receiver"))
        sender = _team_abbr(m.group("sender"))
        items_text = re.sub(r"\s*\([^)]*\)", "", m.group("items"))
        for item in re.split(r",\s*|\s+and\s+", items_text):
            item = item.strip()
            if not item or "pick" in item.lower():
                continue
            pos, name = _split_player_pos(item)
            if not name:
                continue
            row = {"receiver": receiver, "sender": sender, "player_name": name,
                   "player_key": _norm(name), "position": pos, "week": week, "raw": line}
            if any(e["raw"] == line and e["player_key"] == row["player_key"] for e in ctx["trades"]):
                continue
            ctx["display"].setdefault(row["player_key"], row["player_name"])
            ctx["trades"].append(row)


_CONTRACT_SUMMARY_KEYS = ("total_value", "length", "years_remaining", "through", "bonus",
                           "cap_hit_this_season", "cut_savings", "cut_penalty")


def _add_contract(ctx: dict, player_name, summary: dict, *, team=None, source=""):
    if not isinstance(player_name, str) or not player_name.strip() or not isinstance(summary, dict):
        return
    name = re.sub(r"\s*\([^)]*\)\s*$", "", player_name).strip()
    key = _norm(name)
    if not key:
        return
    row = {"player_name": name, "player_key": key, "team": _team_abbr(str(team or "")),
           "length": _int_or_none(summary.get("length")),
           "years_remaining": _int_or_none(summary.get("years_remaining")),
           "through": _int_or_none(summary.get("through")),
           "money": _parse_money(summary.get("total_value")),
           "cap_hit": _parse_money(summary.get("cap_hit_this_season")),
           "bonus": _parse_money(summary.get("bonus")), "source": source,
           "raw": json.dumps({k: summary.get(k) for k in _CONTRACT_SUMMARY_KEYS}, sort_keys=True, default=str)}
    if not any(e["raw"] == row["raw"] and e["player_key"] == key for e in ctx["contracts"].get(key, [])):
        ctx["contracts"].setdefault(key, []).append(row)
        ctx["display"].setdefault(key, name)


def _handle_contract_obj(ctx: dict, obj: dict):
    player = obj.get("player")
    team = obj.get("team")
    contract = obj.get("contract")
    if isinstance(contract, dict):
        _add_contract(ctx, player or contract.get("player"), contract,
                      team=team or contract.get("team"), source="player_contract")
    new_deal = obj.get("new_deal")
    if isinstance(new_deal, str) and isinstance(player, str):
        years = money = None
        m = re.search(r"(\d+)\s+years?", new_deal)
        if m:
            years = int(m.group(1))
        m = re.search(r"\$[\d.,]+\s*[MK]?", new_deal)
        if m:
            money = _parse_money(m.group(0))
        key = _norm(player)
        row = {"player_name": player, "player_key": key, "team": _team_abbr(str(team or "")),
               "length": years, "years_remaining": None, "through": None, "money": money,
               "cap_hit": None, "bonus": None, "source": "new_deal",
               "raw": new_deal}
        if key and not any(e["raw"] == new_deal for e in ctx["contracts"].get(key, [])):
            ctx["contracts"].setdefault(key, []).append(row)
            ctx["display"].setdefault(key, player)


def _extract_structured(ctx: dict, node, parent=None):
    """Collect deterministic check facts from parsed evidence JSON (brief and writer tool results)."""
    if isinstance(node, list):
        for item in node:
            _extract_structured(ctx, item, parent=parent)
        return
    if not isinstance(node, dict):
        return
    if ctx.get("season") is None and isinstance(node.get("season"), (int, float)) \
            and not isinstance(node.get("season"), bool) and 2000 <= int(node["season"]) <= 2200:
        ctx["season"] = int(node["season"])
    skip = set()

    def handle(key, fn):
        skip.add(key)
        try:
            fn()
        except Exception:
            pass

    if "recap_slate" in node:
        handle("recap_slate", lambda: _handle_slate(ctx, node["recap_slate"], source="brief"))
    if "preview_slate" in node:
        handle("preview_slate", lambda: _handle_slate(ctx, node["preview_slate"], source="brief"))
    if isinstance(node.get("standout_performances"), list):
        handle("standout_performances", lambda: [_parse_standout(ctx, x) for x in node["standout_performances"]])
    if isinstance(node.get("season_landscape"), dict):
        landscape = node["season_landscape"]
        if isinstance(landscape.get("division_standings"), dict):
            handle("season_landscape", lambda: _handle_division_lines(
                ctx, landscape["division_standings"], season=node.get("season"), source="brief"))
    if isinstance(node.get("league_transactions"), dict):
        block = node["league_transactions"]
        for key in ("notable_moves", "moves"):
            if isinstance(block.get(key), list):
                handle("league_transactions", lambda k=key, b=block: [
                    _parse_move_line(ctx, x) for x in b[k]])
    if isinstance(node.get("league_trades"), dict):
        block = node["league_trades"]
        if isinstance(block.get("executed_trades"), list):
            handle("league_trades", lambda: [_parse_trade_line(ctx, x) for x in block["executed_trades"]])
    if isinstance(node.get("team_transactions"), dict):
        block = node["team_transactions"]
        if isinstance(block.get("moves_this_week"), list):
            handle("team_transactions", lambda: [_parse_move_line(ctx, x) for x in block["moves_this_week"]])
    if isinstance(node.get("team_trades"), dict):
        block = node["team_trades"]
        if isinstance(block.get("executed_trades"), list):
            handle("team_trades", lambda: [_parse_trade_line(ctx, x) for x in block["executed_trades"]])
    if isinstance(node.get("team_injury_report"), dict):
        block = node["team_injury_report"]
        handle("team_injury_report", lambda: [
            _add_injury(ctx, x, team_abbr=None, season=node.get("season"), week=block.get("week"),
                        source="brief") for x in block.get("starter_injuries") or []])
    if isinstance(node.get("season_schedule"), list):
        handle("season_schedule", lambda: _handle_schedule(ctx, node))
    if isinstance(node.get("games"), list) and ("week" in node or "season" in node):
        handle("games", lambda: _handle_slate(ctx, node, source="slate"))
    if isinstance(node.get("standings"), (dict, list)):
        handle("standings", lambda: _handle_standings_json(ctx, node))
    if isinstance(node.get("injuries"), list):
        week = node.get("week")
        team_ctx = node.get("team")
        team_abbr = node.get("team_abbr")
        handle("injuries", lambda: [
            _add_injury(ctx, x, team=team_ctx, team_abbr=(x.get("team") if isinstance(x, dict) else None) or team_abbr,
                        season=node.get("season"), week=(x.get("week") if isinstance(x, dict) else None) or week,
                        source="injuries") for x in node["injuries"]])
    if isinstance(node.get("season_stats"), dict):
        handle("season_stats", lambda: _handle_player_stats(ctx, node))
    if isinstance(node.get("postseason_stats"), dict) and "season_stats" not in node:
        handle("postseason_stats", lambda: _handle_player_stats(ctx, node))
    if isinstance(node.get("career_awards"), list):
        player = node.get("name") or node.get("player_name") or node.get("player")
        if isinstance(player, str):
            def _career_awards():
                for entry in node["career_awards"]:
                    if isinstance(entry, str):
                        year, award = _parse_award_year_string(entry)
                        if award:
                            _add_award(ctx, award, year, player, team=node.get("team"), source="career_awards")
            handle("career_awards", _career_awards)
    if isinstance(node.get("player"), str) and isinstance(node.get("awards"), list):
        player = node["player"]
        def _player_awards():
            for entry in node["awards"]:
                if isinstance(entry, str):
                    year, award = _parse_award_year_string(entry)
                    if award:
                        _add_award(ctx, award, year, player, source="player_awards")
                elif isinstance(entry, dict):
                    _add_award(ctx, entry.get("award_type") or entry.get("award"), entry.get("season"),
                               entry.get("player_name") or entry.get("coach_name") or entry.get("winner"),
                               source="player_awards")
        handle("awards", _player_awards)
    if isinstance(node.get("seasons"), list) and "team" in node:
        handle("seasons", lambda: _handle_team_history(ctx, node))
    if isinstance(node.get("coach_of_the_year"), list) and isinstance(node.get("coach"), str):
        handle("coach_of_the_year", lambda: [
            _add_award(ctx, "COTY", y, node["coach"], team=node.get("team"), source="coach_profile")
            for y in node["coach_of_the_year"] if isinstance(y, (int, float))])
    if isinstance(node.get("moves"), list) and "season" in node:
        handle("moves", lambda: [_parse_move_line(ctx, x) for x in node["moves"] if isinstance(x, str)])
    if isinstance(node.get("trades"), list) and "season" in node:
        handle("trades", lambda: [_parse_trade_line(ctx, x) for x in node["trades"] if isinstance(x, str)])
    if isinstance(node.get("contract"), (dict, str)) and ("player" in node or "name" in node):
        if isinstance(node.get("contract"), dict):
            handle("contract", lambda: _handle_contract_obj(ctx, node))
    if isinstance(node.get("top_contracts"), list):
        handle("top_contracts", lambda: [
            _add_contract(ctx, x.get("player") or x.get("name"), x, team=node.get("team"), source="cap_sheet")
            for x in node["top_contracts"] if isinstance(x, dict)])
    if isinstance(node.get("player"), str) and isinstance(node.get("stats"), str) and (
            "week_earned" in node or "player_id" in node):
        handle("stats", lambda: _parse_standout(ctx, node))
    if "key_performances" in node or ("matchup" in node and any(
            k in node for k in ("game_script", "game_story", "team_situational", "excitement_index"))):
        handle("key_performances", lambda: _handle_box_score(ctx, node))
    if isinstance(node.get("matchup"), str) and node.get("away_score") is not None and node.get("home_score") is not None:
        handle("matchup", lambda: _add_game_from_dict(ctx, node, source="slate"))
    for key, value in node.items():
        if key in skip:
            continue
        if isinstance(value, (dict, list)):
            _extract_structured(ctx, value, parent=node)


# --------------------------------------------------------------------------------------------- G1 analyses
_PREDICTION_RE = re.compile(
    r"\b(?:could|might|would|may|should|if\b|unless|projected|projection|on\s+pace|expected|"
    r"expects?|anticipat|likely|probably|maybe|perhaps|going\s+to|will\b|set\s+to|scheduled\s+to|"
    r"needs?\s+to|looking\s+to|trying\s+to|chance\s+(?:at|to)|hopes?\s+to|aims?\s+to|"
    r"barring|to\s+reach|would\s+be|could\s+be|can\s+be|plan\s+to|plans\s+to)\b", re.I)


def _is_question_or_prediction(sentence: str) -> bool:
    return "?" in sentence or bool(_PREDICTION_RE.search(sentence or ""))


def _same_signature_score(claim_nums, game: dict) -> bool:
    a, b = claim_nums
    return ({float(a), float(b)} == {float(game["home_score"]), float(game["away_score"])})


def _game_winner(game: dict):
    if game["home_score"] > game["away_score"]:
        return game["home"]
    if game["away_score"] > game["home_score"]:
        return game["away"]
    return None


_SEASON_YEAR_RE = re.compile(r"\b((?:19|20)\d\d)\b")
_MONTH_YEAR_RE = re.compile(
    r"\b(?:January|February)\s+((?:19|20)\d\d)\b", re.I)
_REL_SEASON_RE = re.compile(
    r"\b(?:last\s+season|last\s+year|previous\s+season|prior\s+season|the\s+season\s+before|"
    r"the\s+previous\s+year|the\s+year\s+before|a\s+year\s+ago|a\s+season\s+ago|"
    r"(?:one|two|three|four|five|\d+)\s+(?:years?|seasons?)\s+ago)\b", re.I)
_THIS_SEASON_RE = re.compile(r"\b(?:this\s+season|this\s+year|current\s+season)\b", re.I)
# Clause boundaries used to keep a season word from borrowing a claim in another clause.
_CLAUSE_SEP_RE = re.compile(
    r"[,;:]|\b(?:and|but|while|whereas|although|though|because|after|before|when|who|which)\b",
    re.I)
_TEMPORAL_LEAD_RE = re.compile(
    r"^(?:(?:in|during|by|since|through|throughout|for)\s+)?(?:the\s+)?$", re.I)
_EXPLICIT_TEMPORAL_PRE_RE = re.compile(
    r"\b(?:in|during|through|throughout|of|since|by)\s+(?:the\s+)?$", re.I)


def _season_mentions(sentence: str, ctx: dict) -> list:
    """Every season word in `sentence` with its span and resolved season kind.

    Handles month-year playoff dates (`January 2036` belongs to the 2035 season), explicit
    years, relative phrases (`last season`, `two years ago`, `the year before` ...) and
    `this season` (the context season).
    """
    text = sentence or ""
    mentions = []
    month_spans = []
    for m in _MONTH_YEAR_RE.finditer(text):
        year = int(m.group(1))
        mentions.append({"kind": "explicit", "season": year - 1, "start": m.start(),
                         "end": m.end(), "text": m.group(0)})
        month_spans.append((m.start(), m.end()))
    for m in _SEASON_YEAR_RE.finditer(text):
        if any(s <= m.start() < e for s, e in month_spans):
            continue
        mentions.append({"kind": "explicit", "season": int(m.group(1)), "start": m.start(),
                         "end": m.end(), "text": m.group(0)})
    for m in _REL_SEASON_RE.finditer(text):
        mentions.append({"kind": "relative", "season": None, "start": m.start(),
                         "end": m.end(), "text": m.group(0)})
    for m in _THIS_SEASON_RE.finditer(text):
        current = _int_or_none(ctx.get("season"))
        mentions.append({"kind": "explicit", "season": current, "start": m.start(),
                         "end": m.end(), "text": m.group(0)})
    mentions.sort(key=lambda item: item["start"])
    return mentions


def _opening_temporal_phrase(sentence: str, mention: dict) -> bool:
    """True when the mention is an opening temporal adverbial like `In 2035,` / `Last season,`."""
    prefix = sentence[:mention["start"]].strip()
    if not _TEMPORAL_LEAD_RE.match(prefix):
        return False
    after = sentence[mention["end"]:]
    return bool(re.match(r"^\s*(?:season\s*)?,\s*", after, re.I))


def _explicit_temporal(sentence: str, mention: dict) -> bool:
    """True when an explicit year is used as a time marker (`in 2035`, `of 2035`, `in the 2035
    season`), not as a modifier of a noun phrase (`from the 2035 draft class`, `behind 2035
    first-rounder`, `after the 2035 collapse`, `2035 division champs`)."""
    before = sentence[:mention["start"]]
    if _EXPLICIT_TEMPORAL_PRE_RE.search(before):
        return True
    after = sentence[mention["end"]:]
    return bool(re.match(r"^\s*season\b", after, re.I)) and bool(
        re.search(r"\b(?:in|during|of|through|throughout)\b[^.]{0,12}$", before, re.I))


def _season_attaches(sentence: str, mention: dict, claim_span) -> bool:
    """Whether this season mention modifies the claim (same clause / opening adverbial)."""
    start, end = claim_span
    ms, me = mention["start"], mention["end"]
    if me <= start:
        between = sentence[me:start]
        before_claim = True
    elif start <= ms:
        between = sentence[end:ms] if end <= ms else ""
        before_claim = False
    else:
        # The claim span overlaps the season mention (e.g. "went 10-7 in 2035" with a broad span).
        return True
    if _CLAUSE_SEP_RE.search(between):
        return _opening_temporal_phrase(sentence, mention)
    if mention["kind"] == "relative":
        return True
    if mention["kind"] == "explicit":
        if mention.get("season") is None:
            return False
        if _explicit_temporal(sentence, mention):
            return True
        return _opening_temporal_phrase(sentence, mention)
    return False


def _claim_season(sentence: str, ctx: dict, claim_span=None):
    """(kind, season) for a claim's season scope: none / explicit / relative / unattached /
    ambiguous.

    A season word attaches to a claim only within its own clause and when it modifies the
    result (`in 2035`, `last season,` opening the result clause, or a trailing time phrase).
    A season word in another clause (`After missing the playoffs last season, ...`; `... who
    added starters from the 2035 draft class, ...`) is `unattached`, and callers then flag only
    if the claim disagrees with EVERY season's row (M-5898 MED-2).
    """
    text = sentence or ""
    if claim_span is None:
        claim_span = (0, len(text))
    mentions = _season_mentions(text, ctx)
    if not mentions:
        return "none", None
    attached = [m for m in mentions if _season_attaches(text, m, claim_span)]
    if len(attached) > 1:
        keys = {(m["kind"], m.get("season")) for m in attached}
        if len(keys) > 1:
            return "ambiguous", None
    if attached:
        mention = attached[0]
        if mention["kind"] == "relative":
            current = _int_or_none(ctx.get("season"))
            if current is None:
                return "ambiguous", None
            return "relative", current - 1
        if mention["season"] is None:
            return "ambiguous", None
        return "explicit", mention["season"]
    return "unattached", None


_RECORD_SCORE_NOUN_RE = re.compile(
    r"^(?:\s+[A-Z][A-Za-z0-9.'\u2019-]*){0,2}\s+"
    r"(?:victory|victories|win|wins|loss|losses|defeat|defeats|final|laugher|blowout|"
    r"demolition|shootout|setback|triumph|upset)\b")
_MAX_SEASON_GAMES = 22


def _is_attributive_record(sentence: str, sm, mentions) -> bool:
    """True when a score-shaped `N-N` token is a team record, not a final score.

    A real W-L(-T) record can never have more than a season's games (so 31-10 or 24-21 is always
    a score). Handles parenthesized records directly after a team (`Jets (8-8)`) and attributive
    records directly before a team (`the 8-8 Jets`), but a score noun after the token (`13-7
    Titans victory`, `31-10 Jets final`) or a score label inside parentheses (`final score
    31-10`) is a score (M-5898 MED-2).
    """
    try:
        w, l = int(sm.group(1)), int(sm.group(2))
        t = int(sm.group(3) or 0) if (sm.lastindex or 0) >= 3 else 0
    except (IndexError, TypeError, ValueError):
        return False
    if w < 0 or l < 0 or t < 0 or w + l + t > _MAX_SEASON_GAMES:
        return False
    after = sentence[sm.end():]
    if _RECORD_SCORE_NOUN_RE.match(after):
        return False
    # A record stated with a linking verb directly after a team name ("the Bears are 9-7").
    for m in mentions:
        if m[1] <= sm.start():
            gap = sentence[m[1]:sm.start()]
            if re.fullmatch(r"\s+(?:is|are|was|were|went|finished|sits?|sitting|stands?|standing|"
                            r"moves?|moved|improves?|improved|falls?|fell|drops?|dropped|climbs?|"
                            r"climbed|slides?|slid)\s+(?:(?:at|to|with|a|an)\s+)?", gap, re.I):
                return True
    # Parenthesized record: the group opens right after a team mention and the token starts it.
    open_idx = sentence.rfind("(", 0, sm.start())
    close_idx = sentence.find(")", sm.end())
    if open_idx != -1 and close_idx != -1 \
            and ")" not in sentence[open_idx + 1:sm.start()] \
            and "(" not in sentence[sm.end():close_idx]:
        preceded_by_team = any(m[1] <= open_idx and not sentence[m[1]:open_idx].strip()
                               for m in mentions)
        if preceded_by_team and not sentence[open_idx + 1:sm.start()].strip():
            return True
        return False
    stripped = after.lstrip()
    after_start = sm.end() + (len(after) - len(stripped))
    if any(m[0] == after_start for m in mentions):
        return True
    return False


def _match_evidence_games(ctx: dict, teams, sentence: str, claim_span=None):
    """(games, season_kind) between the two prose teams, narrowed by Week N and season scope."""
    pair = set(teams)
    games = [g for g in ctx["games"] if {g["home"], g["away"]} == pair]
    if not games:
        return [], "none"
    season_kind, wanted_season = _claim_season(sentence, ctx, claim_span)
    if season_kind == "ambiguous":
        return [], season_kind
    if season_kind in ("explicit", "relative"):
        # A box-score row with no season in evidence that itself names no season is the current
        # context's game; an explicit season may still check it (M-5898 2b edge case).
        missing_season = ctx.get("season") is None
        games = [g for g in games if g.get("season") == wanted_season
                 or (missing_season and g.get("season") is None)]
        if not games:
            return [], season_kind
    wk = re.search(r"\bWeek\s+(\d+)\b", sentence, re.I)
    if wk:
        wanted = int(wk.group(1))
        with_week = [g for g in games if g["week"] == wanted]
        if not with_week:
            return [], season_kind
        games = with_week
    # A historical "back in Week N" sentence never borrows a different week's game.
    if re.search(r"\b(?:back\s+in|earlier\s+in|in\s+Week\s+\d+)\b", sentence, re.I) and not wk:
        return [], season_kind
    return games, season_kind


_GAME_VERB_RE = re.compile(
    r"\b(?:beat|beats|defeated|defeats|topped|tops|dismantled|dismantles|routed|routs|crushed|"
    r"edged|edges|outlasted|outlasts|downed|downs|stunned|stuns|rolled\s+past|rolled\s+over|"
    r"squeaked\s+past|squeaked\s+by|escaped\s+with|won|wins|prevailed|triumphed|survived|"
    r"blanked|shut\s+out|clipped|upset|upsets|outscored|outlasted|held\s+off|lost|loses|fell|falls|"
    r"dropped|drops|succumbed)\b", re.I,
)


_GAME_WIN_RE = re.compile(
    r"\b(beat|beats|defeated|defeats|topped|tops|dismantled|dismantles|routed|routs|"
    r"crushed|edged|edges|outlasted|outlasts|downed|downs|stunned|stuns|rolled\s+past|"
    r"rolled\s+over|squeaked\s+past|squeaked\s+by|escaped\s+with|won|wins|prevailed|"
    r"triumphed|survived|blanked|shut\s+out|clipped|upset|upsets|outscored|held\s+off)\b", re.I)


def _claim_game_winner(sentence: str, mentions: list):
    """(winner_abbr, loser_abbr, start, end) when the sentence states which of two named teams
    beat the other. A passive `outscored by` is not a win, and a conjugated verb in another
    clause (`beat nobody, and the Titans won ...`) does not name the other team (M-5898 LOW-5)."""
    if len(mentions) != 2:
        return None
    (s1, e1, t1), (s2, e2, t2) = mentions
    if t1 == t2:
        return None
    text = sentence
    for win in _GAME_WIN_RE.finditer(text):
        if re.match(r"\s+by\b", text[win.end():], re.I):
            continue
        before_teams = [m for m in mentions if m[1] <= win.start()]
        after_teams = [m for m in mentions if m[0] >= win.end()]
        if not (before_teams and after_teams):
            continue
        between = text[win.end():after_teams[0][0]]
        if re.search(r"[,;:.]|\b(?:and|but|nobody|no\s+one|none)\b", between, re.I):
            continue
        return before_teams[-1][2], after_teams[0][2], win.start(), win.end()
    loss = re.search(r"\b(?:lost|loses|fell|falls|dropped|drops|succumbed)\b(?P<mid>[^.]{0,60}?)"
                     r"\b(?:to|at|against)\b", text, re.I)
    if loss:
        before_teams = [m for m in mentions if m[1] <= loss.start()]
        after_teams = [m for m in mentions if m[0] >= loss.end()]
        if before_teams and after_teams:
            return after_teams[0][2], before_teams[-1][2], loss.start(), loss.end()
    return None


def _game_claim_agrees(game: dict, winner_claim, score_pair) -> bool:
    """True when this evidence game agrees with the claim's winner (if any) and score (if any)."""
    actual_winner = _game_winner(game)
    if winner_claim and actual_winner and winner_claim[0] != actual_winner:
        return False
    if score_pair:
        if winner_claim and actual_winner:
            expected_pair = ((game["home_score"], game["away_score"])
                             if actual_winner == game["home"]
                             else (game["away_score"], game["home_score"]))
            if tuple(int(v) for v in score_pair) != tuple(int(v) for v in expected_pair):
                return False
        elif not _same_signature_score(score_pair, game):
            return False
    return True


def analyze_games(article: str, ctx: dict) -> list:
    """Deterministic explicit game score/winner claims against box scores, slates and schedules."""
    if not ctx.get("games"):
        return []
    issues, seen = [], set()
    for sentence in _claim_sentences(article or ""):
        if "?" in sentence:
            continue
        mentions = _team_mentions(sentence)
        distinct = []
        for _s, _e, abbr in mentions:
            if abbr not in distinct:
                distinct.append(abbr)
        if len(distinct) != 2:
            continue
        winner_info = _claim_game_winner(sentence, mentions)
        winner_claim = winner_info[:2] if winner_info else None
        score_pair = None
        claim_span = None
        for sm in re.finditer(r"(?<![\w$])(\d{1,3})\s*[-\u2013]\s*(\d{1,3})(?![\w%])", sentence):
            if _is_attributive_record(sentence, sm, mentions):
                continue
            before = sentence[max(0, sm.start() - 70):sm.start()]
            after = sentence[sm.end():sm.end() + 70]
            window = f"{before} {after}"
            if re.search(r"\b(?:record|one-score|in\s+one-score|games?\s+decided|W-L|won-loss)\b",
                         window, re.I):
                continue
            if re.search(r"\b(?:led|lead|leads|leading|trailed|trails|trailing|ahead|behind)\b",
                         before, re.I):
                continue
            if re.search(r"\b(?:halftime|at\s+half|first\s+half|second\s+half|first\s+quarter|"
                         r"second\s+quarter|third\s+quarter|fourth\s+quarter|opening|early|"
                         r"late\s+in|built|bolted|jumped|went\s+up|extended|cut\s+to|pulled\s+within|"
                         r"closed\s+to|trimmed|took\s+a|held\s+a|grabbed|surged|unanswered|"
                         r"dominating\s+the\s+(?:first|second)\s+half|went\s+to|improved\s+to|"
                         r"moved\s+to|fell\s+to|dropped\s+to|slides\s+to|climbs\s+to|finished|"
                         r"on\s+a|most\s+fraudulent|lead\s+by|fell\s+down|down\s+by)\b",
                         window, re.I):
                continue
            final_anchor = re.search(
                r"\b(?:beat|beats|defeated|topped|dismantled|routed|crushed|edged|outlasted|downed|"
                r"stunned|blanked|shut\s+out|clipped|upset|outscored|held\s+off|escaped\s+with|escaped|"
                r"won|wins|lost|loses|fell|falls|dropped|drops|succumbed|win|loss|victory|victories|"
                r"defeat|defeats|laugher|demolition|blowout|shootout|setback|final)\b", window, re.I)
            if not final_anchor and not winner_claim:
                continue
            score_pair = (int(sm.group(1)), int(sm.group(2)))
            claim_span = (sm.start(), sm.end())
            break
        if not score_pair and not winner_claim:
            continue
        if not score_pair and not _GAME_VERB_RE.search(sentence):
            continue
        if claim_span is None:
            claim_span = (winner_info[2], winner_info[3]) if winner_info else (0, len(sentence))
        # A prediction word in the claim's own clause skips the check; a future aside in another
        # clause ("beat the Jets 31-10 and will look back ...") does not hide a past result.
        pred = _PREDICTION_RE.search(sentence)
        if pred and pred.start() <= claim_span[1]:
            continue
        if pred and not _CLAUSE_SEP_RE.search(sentence[claim_span[1]:pred.start()]):
            continue
        games, season_kind = _match_evidence_games(ctx, distinct, sentence, claim_span)
        if not games:
            continue
        if season_kind in ("none", "unattached"):
            if len(games) > 1:
                # Unscoped or unattached season word: flag only if the claim disagrees with
                # EVERY season's row for the pair; matching any season stays silent (M-5898 MED-2).
                if any(_game_claim_agrees(g, winner_claim, score_pair) for g in games):
                    continue
        elif len(games) != 1:
            # Explicit/relative season: multiple same-season games stay fail-open on conflict.
            if winner_claim and len({_game_winner(g) for g in games}) > 1:
                continue
            if score_pair and len({(g["home_score"], g["away_score"]) for g in games}) > 1:
                continue
        game = games[0]
        snippet = re.sub(r"\s+", " ", sentence).strip()[:260]
        actual_winner = _game_winner(game)
        winner_wrong = bool(winner_claim and actual_winner and winner_claim[0] != actual_winner)
        if winner_wrong:
            key = ("game_winner", winner_claim[0], tuple(distinct), _norm(sentence))
            if key not in seen:
                seen.add(key)
                issues.append({
                    "claim": (f"Wrong game result: article says {_team_label(winner_claim[0])} "
                              f"beat {_team_label(winner_claim[1])} (line: \"{snippet}\")"),
                    "verdict": "CONTRADICTED",
                    "evidence": f"game result: {game['away']} {game['away_score']:g} @ "
                                f"{game['home']} {game['home_score']:g}"
                                + (f" (Week {game['week']})" if game.get("week") else ""),
                    "derived": False, "category": "game_result", "check": "game_winner",
                })
        if score_pair and not winner_wrong:
            if winner_claim and actual_winner:
                expected_pair = ((game["home_score"], game["away_score"]) if actual_winner == game["home"]
                                 else (game["away_score"], game["home_score"]))
                score_wrong = tuple(score_pair) != tuple(int(v) for v in expected_pair)
            else:
                score_wrong = not _same_signature_score(score_pair, game)
            if score_wrong:
                key = ("game_score", score_pair, tuple(distinct), _norm(sentence))
                if key not in seen:
                    seen.add(key)
                    issues.append({
                        "claim": (f"Wrong game score: article gives {_team_label(distinct[0])} vs "
                                  f"{_team_label(distinct[1])} {score_pair[0]}-{score_pair[1]} "
                                  f"(line: \"{snippet}\")"),
                        "verdict": "CONTRADICTED",
                        "evidence": f"game result: {game['away']} {game['away_score']:g} @ "
                                    f"{game['home']} {game['home_score']:g}"
                                    + (f" (Week {game['week']})" if game.get("week") else ""),
                        "derived": False, "category": "game_result", "check": "game_score",
                    })
    return issues


# --------------------------------------------------------------------------------------------- G1 stat lines
_NUM_TOKEN = r"(?:\d[\d,]*(?:\.\d+)?|zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty)"
_STAT_PATTERNS = (
    ("pass_yards", re.compile(r"\b(?:threw|throws?|passed|passes?)\s+for\s+(?P<num>" + _NUM_TOKEN + r")\s+(?:yards?|yds?)\b", re.I)),
    ("pass_yards", re.compile(r"\b(?P<num>" + _NUM_TOKEN + r")\s+(?:passing|pass)\s+(?:yards?|yds?)\b", re.I)),
    ("pass_yards", re.compile(r"\b(?P<num>" + _NUM_TOKEN + r")\s+yards\s+passing\b", re.I)),
    ("pass_tds", re.compile(r"\b(?:threw|throws?|passed|passes?)\s+(?P<num>" + _NUM_TOKEN + r")\s+(?:touchdowns?|TDs?|touchdown\s+passes?|TD\s+passes?)\b", re.I)),
    ("pass_tds", re.compile(r"\b(?P<num>" + _NUM_TOKEN + r")\s+(?:passing|pass)\s+(?:touchdowns?|TDs?)\b", re.I)),
    ("pass_tds", re.compile(r"\b(?P<num>" + _NUM_TOKEN + r")\s+(?:touchdowns?|TDs?)\s+passes?\b", re.I)),
    ("pass_ints", re.compile(r"\bthrew\s+(?P<num>" + _NUM_TOKEN + r")\s+(?:interceptions?|INTs?|picks?)\b", re.I)),
    ("rush_yards", re.compile(r"\b(?:ran|runs?|rushed|rushes?)\s+for\s+(?P<num>" + _NUM_TOKEN + r")\s+(?:yards?|yds?)\b", re.I)),
    ("rush_yards", re.compile(r"\b(?P<num>" + _NUM_TOKEN + r")\s+(?:rushing|rush)\s+(?:yards?|yds?)\b", re.I)),
    ("rush_yards", re.compile(r"\b(?P<num>" + _NUM_TOKEN + r")\s+yards\s+(?:rushing|on\s+the\s+ground)\b", re.I)),
    ("rush_tds", re.compile(r"\b(?:ran|runs?|rushed|rushes?)\s+for\s+(?P<num>" + _NUM_TOKEN + r")\s+(?:touchdowns?|TDs?)\b", re.I)),
    ("rush_tds", re.compile(r"\b(?P<num>" + _NUM_TOKEN + r")\s+(?:rushing|rush)\s+(?:touchdowns?|TDs?)\b", re.I)),
    ("receptions", re.compile(r"\bcaught\s+(?P<num>" + _NUM_TOKEN + r")\s+(?:passes|receptions|catches|balls)\b", re.I)),
    ("receptions", re.compile(r"\b(?P<num>" + _NUM_TOKEN + r")\s+(?:receptions?|catches)\b", re.I)),
    ("rec_yards", re.compile(r"\bcaught\s+" + _NUM_TOKEN + r"\s+(?:passes|receptions|catches)\s+for\s+(?P<num>" + _NUM_TOKEN + r")\s+(?:yards?|yds?)\b", re.I)),
    ("rec_yards", re.compile(r"\bcaught\s+(?P<num>" + _NUM_TOKEN + r")\s+(?:yards?|yds?)\b", re.I)),
    ("rec_yards", re.compile(r"\b(?P<num>" + _NUM_TOKEN + r")\s+(?:receiving|rec)\s+(?:yards?|yds?)\b", re.I)),
    ("rec_yards", re.compile(r"\b(?P<num>" + _NUM_TOKEN + r")\s+yards\s+receiving\b", re.I)),
    ("rec_tds", re.compile(r"\b(?P<num>" + _NUM_TOKEN + r")\s+(?:receiving|rec)\s+(?:touchdowns?|TDs?)\b", re.I)),
    ("rec_tds", re.compile(r"\b(?P<num>" + _NUM_TOKEN + r")\s+(?:touchdowns?|TDs?)\s+receiving\b", re.I)),
    ("sacks", re.compile(r"\b(?P<num>" + _NUM_TOKEN + r")\s+sacks?\b", re.I)),
    ("tfl", re.compile(r"\b(?P<num>" + _NUM_TOKEN + r")\s+(?:tackles?\s+for\s+loss|TFLs?)\b", re.I)),
    ("tackles", re.compile(r"\b(?P<num>" + _NUM_TOKEN + r")\s+(?:tackles?|tkl)\b(?!\s+for\s+loss)", re.I)),
    ("deflections", re.compile(r"\b(?P<num>" + _NUM_TOKEN + r")\s+(?:pass\s+deflections?|PDs?)\b", re.I)),
    ("forced_fumbles", re.compile(r"\b(?P<num>" + _NUM_TOKEN + r")\s+forced\s+fumbles?\b", re.I)),
    ("fumble_recoveries", re.compile(r"\b(?P<num>" + _NUM_TOKEN + r")\s+fumble\s+recover(?:y|ies)\b", re.I)),
    ("ints_any", re.compile(r"\b(?P<num>" + _NUM_TOKEN + r")\s+(?:interceptions?|INTs?)\b", re.I)),
)

_STAT_LABELS = {
    "pass_yards": "passing yards", "pass_tds": "passing touchdowns", "pass_ints": "interceptions",
    "rush_yards": "rushing yards", "rush_tds": "rushing touchdowns", "receptions": "receptions",
    "rec_yards": "receiving yards", "rec_tds": "receiving touchdowns", "sacks": "sacks",
    "tfl": "tackles for loss", "tackles": "tackles", "deflections": "pass deflections",
    "forced_fumbles": "forced fumbles", "fumble_recoveries": "fumble recoveries",
    "def_ints": "interceptions", "def_tds": "defensive touchdowns",
}

_STAT_APPROX_RE = re.compile(
    r"\b(?:nearly|about|around|roughly|approximately|close\s+to|upwards\s+of|more\s+than|less\s+than|"
    r"fewer\s+than|at\s+least|at\s+most|north\s+of|south\s+of|per\s+game|a\s+game|per\s+contest|"
    r"averag(?:e|es|ing)|per\s+season|(?:over|under|below|above)\s+(?:" + _NUM_TOKEN + r"))\b", re.I)
_STAT_SEASON_RE = re.compile(
    r"\b(?:this\s+season|on\s+the\s+season|season\s+total|season\s+stats?|season\s+line|for\s+the\s+season|"
    r"so\s+far\s+this\s+season|through\s+\d+\s+games|in\s+\d+\s+games|on\s+the\s+year|this\s+year|"
    r"has\s+(?:thrown|passed|run|rushed|caught|recorded|totaled|posted)|has\s+\d+|enters\s+(?:with|the)|"
    r"brings\s+(?:in\s+)?|leads\s+(?:the\s+league|the\s+team|all|the\s+NFL)|season\s+high)\b", re.I)
_STAT_GAME_RE = re.compile(
    r"\b(?:last\s+week|last\s+night|this\s+week|on\s+(?:Sunday|Monday|Tuesday|Wednesday|Thursday|Friday|Saturday)|"
    r"in\s+Week\s+\d+|in\s+(?:the|a)\s+(?:win|loss|victory|defeat|opener|finale|shootout|laugher|blowout|"
    r"comeback|rematch|game|rematch)|in\s+overtime|on\s+the\s+road|at\s+home|in\s+the\s+(?:first|second|"
    r"third|fourth)\s+quarter)\b", re.I)
_STAT_HISTORY_RE = re.compile(
    r"\b(?:last\s+season|last\s+year|previous\s+season|as\s+a\s+rookie|in\s+his\s+rookie|career|all-time|"
    r"record|in\s+(?:19|20)\d\d|since\s+(?:19|20)\d\d|back\s+in|former|over\s+his\s+career|throughout\s+his\s+career)\b",
    re.I)


def _stat_value_hint(sentence: str, player_team) -> str | None:
    if _STAT_SEASON_RE.search(sentence):
        return "season"
    if _STAT_GAME_RE.search(sentence):
        return "game"
    teams = {a for _s, _e, a in _team_mentions(sentence)}
    if player_team and (teams - {player_team}):
        return "game"
    if any(re.search(rf"\b(?:against|vs\.?|versus|at)\s+(?:the\s+)?{re.escape(a)}\b", sentence, re.I)
           for a in teams):
        return "game"
    return None


def _scope_entries(ctx: dict, player_key: str, stat_key: str, scope: str):
    return [e for e in ctx["stats"].get(player_key, [])
            if e["scope"] == scope and stat_key in e["stats"]]


def _choose_stat_entries(ctx: dict, player_key: str, stat_key: str, sentence: str, player_team,
                         hint: str | None):
    """Pick evidence stat rows matching the claim's scope (and opponent/week when the prose names one)."""
    scopes = [hint] if hint else ["season", "game"]
    entries = []
    for scope in scopes:
        rows = _scope_entries(ctx, player_key, stat_key, scope)
        if not rows:
            continue
        if scope == "game":
            wk = re.search(r"\bWeek\s+(\d+)\b", sentence, re.I)
            if wk:
                rows = [r for r in rows if r["week"] == int(wk.group(1))]
            opp = {a for _s, _e, a in _team_mentions(sentence)}
            if player_team:
                opp.discard(player_team)
            if len(opp) == 1:
                only = next(iter(opp))
                rows = [r for r in rows if r["opponent"] == only]
            if re.search(r"\blast\s+week\b|\bthis\s+week\b", sentence, re.I):
                weeks = [r["week"] for r in rows if r["week"] is not None]
                if weeks:
                    latest = max(weeks)
                    rows = [r for r in rows if r["week"] == latest]
        entries.extend(rows)
    # A scope hint is strict: a single-game claim is never contradicted by a season total (and vice versa).
    if not entries:
        # A generic interception claim resolves to whichever interception column the player has.
        if stat_key == "ints_any":
            for alt in ("def_ints", "pass_ints"):
                if _scope_entries(ctx, player_key, alt, hint or "season") or \
                        _scope_entries(ctx, player_key, alt, "game"):
                    resolved, alt_entries = _choose_stat_entries(ctx, player_key, alt, sentence,
                                                                   player_team, hint)
                    if alt_entries:
                        return resolved, alt_entries
        return None, []
    return stat_key, entries


def _resolve_stat_claim_key(key: str, player_key: str, ctx: dict):
    if key != "ints_any":
        return key
    has_def = any("def_ints" in e["stats"] for e in ctx["stats"].get(player_key, []))
    has_pass = any("pass_ints" in e["stats"] for e in ctx["stats"].get(player_key, []))
    if has_def and not has_pass:
        return "def_ints"
    if has_pass and not has_def:
        return "pass_ints"
    return None


def analyze_stat_lines(article: str, ctx: dict) -> list:
    """Deterministic explicit player stat-line numbers against season stats and box-score lines."""
    if not ctx.get("stats"):
        return []
    keys = set(ctx["stats"].keys())
    issues, seen = [], set()
    for sentence in _claim_sentences(article or ""):
        if _is_question_or_prediction(sentence) or _STAT_APPROX_RE.search(sentence) \
                or _STAT_HISTORY_RE.search(sentence):
            continue
        mentions = _person_mentions(sentence, keys)
        if not mentions:
            continue
        phrases = []
        taken = set()
        for stat_key, pattern in _STAT_PATTERNS:
            for m in pattern.finditer(sentence):
                span = (m.start(), m.end())
                if span in taken:
                    continue
                num = _num_from_word(m.group("num"))
                if num is None:
                    continue
                # "8 tackles for loss" is TFL, never also 8 tackles.
                if stat_key == "tackles" and re.match(r"\s+for\s+loss\b", sentence[m.end():], re.I):
                    continue
                if stat_key == "sacks" and re.search(r"\b(?:allowed|gave\s+up|taken|suffered)\s*$",
                                                     sentence[max(0, m.start() - 20):m.start()], re.I):
                    continue
                if stat_key == "ints_any" and re.search(r"\b(?:threw|passed|throw|throws)\s*$",
                                                        sentence[max(0, m.start() - 12):m.start()], re.I):
                    continue
                taken.add(span)
                phrases.append((m.start(), m.end(), stat_key, num))
        if not phrases:
            continue
        phrases.sort(key=lambda item: item[0])
        for p_start, p_end, stat_key, num in phrases:
            before = [m for m in mentions if m[1] <= p_start and p_start - m[1] <= 180]
            chosen = None
            if before:
                chosen = max(before, key=lambda m: m[1])
            elif len({m[2] for m in mentions}) == 1:
                chosen = min(mentions, key=lambda m: abs(m[0] - p_end))
            if not chosen:
                continue
            key = chosen[2]
            resolved = _resolve_stat_claim_key(stat_key, key, ctx)
            if not resolved:
                continue
            player_team = None
            for entry in ctx["stats"].get(key, []):
                if entry.get("team"):
                    player_team = entry["team"]
                    break
            hint = _stat_value_hint(sentence, player_team)
            evidence_key, entries = _choose_stat_entries(ctx, key, resolved, sentence, player_team, hint)
            if not entries:
                continue
            values = {e["stats"].get(evidence_key) for e in entries if e["stats"].get(evidence_key) is not None}
            if not values:
                continue
            if any(_same_number(num, v) for v in values):
                continue
            if len(values) != 1:
                continue
            expected = next(iter(values))
            snippet = re.sub(r"\s+", " ", sentence).strip()[:260]
            label = _STAT_LABELS.get(resolved, resolved.replace("_", " "))
            source = entries[0]
            ctx_desc = ("season stats" if source["scope"] == "season"
                        else "box score" + (f" Week {source['week']}" if source.get("week") else ""))
            key_sig = ("stat_value", key, resolved, num, _norm(sentence))
            if key_sig in seen:
                continue
            seen.add(key_sig)
            display_name = ctx["display"].get(key, key)
            issues.append({
                "claim": (f"Wrong stat line: article gives {num:g} {label} for {display_name} "
                          f"(line: \"{snippet}\")"),
                "verdict": "CONTRADICTED",
                "evidence": f"{ctx_desc}: {display_name} {expected:g} {label}",
                "derived": False, "category": "stat_line", "check": "stat_value",
            })
    return issues


# --------------------------------------------------------------------------------------------- G1 standings/awards
_RECORD_CLAIM_PATTERNS = (
    re.compile(r"\brecord\s+(?:of|is|was|at|to|now|stands\s+at|sits\s+at)\s+(?P<w>\d{1,2})-(?P<l>\d{1,2})(?:-(?P<t>\d{1,2}))?\b", re.I),
    re.compile(r"\b(?:pushes?|pushed|moves?|moved|improves?|improved|falls?|fell|drops?|dropped|goes?|went|climbs?|climbed|slides?|slid)\b[^.]{0,40}?\b(?:record\s+)?(?:to|at)\s+(?P<w>\d{1,2})-(?P<l>\d{1,2})(?:-(?P<t>\d{1,2}))?\b", re.I),
    re.compile(r"\b(?:is|are|sits?|sitting|stands?|standing|remains?|now|enters?|entered|finishes?|finished|wraps?|ends?|ending)\s+(?:at\s+|with\s+|a\s+|an\s+)?(?P<w>\d{1,2})-(?P<l>\d{1,2})(?:-(?P<t>\d{1,2}))?\b", re.I),
    re.compile(r"\b(?:has|have|owns?|owns?|posted|posts|carries?|carried|finished\s+with|went)\s+(?:a\s+|an\s+)?(?:record\s+of\s+)?(?P<w>\d{1,2})-(?P<l>\d{1,2})(?:-(?P<t>\d{1,2}))?\b", re.I),
    re.compile(r"\((?P<w>\d{1,2})-(?P<l>\d{1,2})(?:-(?P<t>\d{1,2}))?\)"),
    re.compile(r"\bat\s+(?P<w>\d{1,2})-(?P<l>\d{1,2})(?:-(?P<t>\d{1,2}))?\b", re.I),
)


def analyze_standings(article: str, ctx: dict) -> list:
    """Deterministic explicit team record, division-leader and point-differential claims."""
    if not ctx.get("team_records") and not ctx.get("division_orders"):
        return []
    issues, seen = [], set()
    for sentence in _claim_sentences(article or ""):
        if _is_question_or_prediction(sentence):
            continue
        mentions = _team_mentions(sentence)
        distinct = []
        for _s, _e, abbr in mentions:
            if abbr not in distinct:
                distinct.append(abbr)
        if not distinct:
            continue
        # Ignore a game-result sentence's score numbers; the record patterns need a record context.
        snippet = re.sub(r"\s+", " ", sentence).strip()[:260]
        one_score_context = bool(re.search(r"\bone-score\b|\bin\s+one\s+score\b|\bgames?\s+decided\b|"
                                           r"\b(?:last|past|previous)\s+\d+\s+games\b", sentence, re.I))
        has_game_result = bool(_GAME_VERB_RE.search(sentence)) or bool(
            re.search(r"\b(?:win|loss|victory|defeat|laugher|blowout|demolition)\b", sentence, re.I))
        score_pairs = re.findall(r"(?<![\w$])\d{1,3}\s*[-\u2013]\s*\d{1,3}(?![\w%])", sentence)
        record_patterns = () if one_score_context or has_game_result or len(score_pairs) > 1 else _RECORD_CLAIM_PATTERNS
        for pat in record_patterns:
            for m in pat.finditer(sentence):
                if not ("w" in m.groupdict() and m.group("w")):
                    continue
                # Pick the team named in the same clause (nearest mention before the match, else unique).
                before = [x for x in mentions if x[1] <= m.start() and m.start() - x[1] <= 100]
                team = before[-1][2] if before else (distinct[0] if len(distinct) == 1 else None)
                if not team:
                    continue
                if len(distinct) > 1 and not before:
                    continue
                season_kind, claim_season = _claim_season(sentence, ctx, (m.start(), m.end()))
                if season_kind == "ambiguous":
                    continue
                rows = ctx["team_records"].get(team) or []
                claim = (int(m.group("w")), int(m.group("l")), int(m.group("t") or 0))
                if season_kind in ("explicit", "relative"):
                    rows = [r for r in rows if r.get("season") == claim_season]
                    if not rows:
                        continue
                    values = {(r["w"], r["l"], r["t"]) for r in rows}
                    if len(values) != 1:
                        continue
                    expected = next(iter(values))
                    if claim == expected:
                        continue
                elif season_kind == "unattached":
                    # An unattached season word: flag only when the claim disagrees with EVERY
                    # season's row; a conflicting season stays fail-open (M-5898 MED-2).
                    if not rows:
                        continue
                    by_season = {}
                    for r in rows:
                        by_season.setdefault(r.get("season"), set()).add((r["w"], r["l"], r["t"]))
                    if claim in {v for vals in by_season.values() for v in vals}:
                        continue
                    if any(len(vals) != 1 for vals in by_season.values()):
                        continue
                    expected = next(iter(next(iter(by_season.values()))))
                else:
                    # No season word: records across conflicting seasons stay fail-open.
                    if not rows:
                        continue
                    values = {(r["w"], r["l"], r["t"]) for r in rows}
                    if len(values) != 1:
                        continue
                    expected = next(iter(values))
                    if claim == expected:
                        continue
                key = ("team_record", team, claim, _norm(sentence))
                if key in seen:
                    continue
                seen.add(key)
                e = rows[0]
                issues.append({
                    "claim": (f"Wrong record: article gives {team} {claim[0]}-{claim[1]}"
                              + (f"-{claim[2]}" if claim[2] else "") + f" (line: \"{snippet}\")"),
                    "verdict": "CONTRADICTED",
                    "evidence": f"standings: {team} {e['w']}-{e['l']}"
                                + (f"-{e['t']}" if e['t'] else "")
                                + (f", PF {e['pf']}, PA {e['pa']}, diff {e['diff']:+d}"
                                   if e['pf'] is not None and e['pa'] is not None else ""),
                    "derived": False, "category": "standings", "check": "team_record",
                })
        # Division leader claims.
        for dm in re.finditer(r"\b(AFC|NFC)\s+(East|North|South|West)\b", sentence, re.I):
            division = f"{dm.group(1).upper()} {dm.group(2).capitalize()}"
            if division not in ctx["division_orders"]:
                continue
            leader_words = re.search(
                r"\b(?:lead|leads|leading|atop|top\s+of|first\s+place|first-place|title|crown|clinched|"
                r"locked\s+up|locked\s+in|wraps?\s+up|captured|claimed|sealed|won\s+the)\b", sentence, re.I)
            if not leader_words or re.search(r"\b(?:lost|miss(?:ed|es)?|out\s+of|eliminated)\b", sentence, re.I):
                continue
            if len(distinct) != 1:
                continue
            team = distinct[0]
            season_kind, claim_season = _claim_season(sentence, ctx, (dm.start(), dm.end()))
            if season_kind == "ambiguous":
                continue
            orders = ctx["division_orders"].get(division) or []
            if season_kind in ("explicit", "relative"):
                orders = [o for o in orders if o.get("season") == claim_season]
                order_sets = {tuple(o["order"]) for o in orders if o.get("order")}
                if len(order_sets) != 1:
                    continue
                leader = next(iter(order_sets))[0]
                if leader == team:
                    continue
            else:
                order_sets = {tuple(o["order"]) for o in orders if o.get("order")}
                if not order_sets:
                    continue
                if any(orders_ and orders_[0] == team for orders_ in order_sets):
                    continue
                by_season = {}
                for o in orders:
                    if o.get("order"):
                        by_season.setdefault(o.get("season"), set()).add(tuple(o["order"]))
                if any(len(vals) != 1 for vals in by_season.values()):
                    continue
                leader = next(iter(order_sets))[0]
            key = ("division_leader", division, team, _norm(sentence))
            if key in seen:
                continue
            seen.add(key)
            issues.append({
                "claim": f"Wrong division leader: article puts {team} on top of the {division} (line: \"{snippet}\")",
                "verdict": "CONTRADICTED",
                "evidence": f"standings: {leader} leads the {division}",
                "derived": False, "category": "standings", "check": "division_leader",
            })
        # Point differential claims ("plus-574 point differential", "on a -100 differential").
        for dm in re.finditer(r"(?:\b(plus|minus)\s*[-\u2013]?\s*(\d{1,4})|(?<![\w])([+-])\s*(\d{1,4}))"
                              r"\s+(?:point\s+)?differential\b", sentence, re.I):
            before_teams = [x for x in mentions if x[1] <= dm.start() and dm.start() - x[1] <= 160]
            if not before_teams:
                continue
            team_match = max(before_teams, key=lambda x: x[1])
            team = team_match[2]
            prefix = sentence[max(0, team_match[0] - 12):team_match[0]]
            if re.search(r"\b(?:in|at|by|from|of|against|versus|vs\.?|over|for)\s+$", prefix, re.I):
                continue
            season_kind, claim_season = _claim_season(sentence, ctx, (dm.start(), dm.end()))
            if season_kind == "ambiguous":
                continue
            sign = -1 if (dm.group(1) or "").lower() == "minus" or dm.group(3) == "-" else 1
            claim = sign * int(dm.group(2) or dm.group(4))
            rows = [r for r in ctx["team_records"].get(team) or [] if r.get("diff") is not None]
            if season_kind in ("explicit", "relative"):
                rows = [r for r in rows if r.get("season") == claim_season]
                values = {r["diff"] for r in rows}
                if len(values) != 1 or claim == next(iter(values)):
                    continue
                expected_diff = next(iter(values))
            else:
                by_season = {}
                for r in rows:
                    by_season.setdefault(r.get("season"), set()).add(r["diff"])
                if any(claim in vals for vals in by_season.values()):
                    continue
                if not by_season or any(len(vals) != 1 for vals in by_season.values()):
                    continue
                expected_diff = next(iter(next(iter(by_season.values()))))
            key = ("point_differential", team, claim, _norm(sentence))
            if key in seen:
                continue
            seen.add(key)
            issues.append({
                "claim": f"Wrong point differential: article gives {team} {claim:+d} (line: \"{snippet}\")",
                "verdict": "CONTRADICTED",
                "evidence": f"standings: {team} differential {expected_diff:+d}",
                "derived": False, "category": "standings", "check": "point_differential",
            })
    return issues


_AWARD_PREDICTION_RE = re.compile(
    r"\b(?:race|candidate|frontrunner|favorite|case\s+for|odds|vot(?:e|ing)|ballot|debate|contender|"
    r"chasing|pursuit|chance|if\b|unless|deserve|deserves|arguably|likely|probably|maybe|should|"
    r"will\b|would|could|might|going\s+to|expect|projected|on\s+pace|in\s+the\s+lead|steal)\b", re.I)
_AWARD_WIN_RE = re.compile(
    r"\b(?:won|wins|earned|received|took(?:\s+home)?|captured|claimed|secured|was\s+(?:named|voted|awarded|"
    r"selected|chosen)|were\s+(?:named|voted|awarded|selected)|named|voted|awarded|reigning|defending|"
    r"back-to-back|repeat)\b", re.I)


def _award_matches(sentence: str):
    matches, occupied = [], []
    for pattern, canon in sorted(_AWARD_PATTERNS, key=lambda x: -len(x[0])):
        for m in re.finditer(r"\b" + re.escape(pattern) + r"\b", sentence, re.I):
            if any(m.start() < e and s < m.end() for s, e in occupied):
                continue
            # "All-Pro" is inside First/Second-Team All-Pro already matched by the longer pattern.
            if canon == "All-Pro" and re.search(r"(?:First|Second)[-\s]+Team\s+All-Pro",
                                                sentence[max(0, m.start() - 20):m.end()], re.I):
                continue
            matches.append((m.start(), m.end(), canon))
            occupied.append((m.start(), m.end()))
    matches.sort(key=lambda item: item[0])
    return matches


_AWARD_NAME_MASK_RE = re.compile(
    r"\b(?:back[-\s]to[-\s]back|repeat|two[-\s]time|three[-\s]time|four[-\s]time|reigning|"
    r"defending|former|current|incumbent|the|a|an|this|that|his|her|their|its|and|or|of|in|for|"
    r"with|as|at|by|from|to|on|is|was|are|were|has|have|had|won|wins|earned|received|took|home|"
    r"captured|claimed|secured|named|voted|awarded|selected|goes|went|during|after|before|last|"
    r"season|year|also|now|still|just|only|even|twice|again|his|her)\b", re.I)


def _award_claim_names(sentence: str, awards: list) -> list:
    """Person-name candidates around award claims, with award/qualifier words masked out."""
    chars = list(sentence)
    for a_start, a_end, _canon in awards:
        for i in range(a_start, min(a_end, len(chars))):
            chars[i] = " "
    for m in _AWARD_NAME_MASK_RE.finditer(sentence):
        for i in range(m.start(), m.end()):
            chars[i] = " "
    for s, e, _abbr in _team_mentions(sentence):
        for i in range(s, min(e, len(chars))):
            chars[i] = " "
    masked = "".join(chars)
    names = []
    for m in re.finditer(_NAME_RE, masked):
        clean = _clean_name(m.group(0))
        if not clean or _canon_award(clean):
            continue
        tokens = clean.split()
        if not tokens or len(tokens) > 3:
            continue
        if any(_plain(t) in _NAME_STOPWORDS for t in tokens if len(tokens) > 1):
            continue
        if _team_abbr(clean):
            continue
        if clean not in names:
            names.append(clean)
    return names


def analyze_awards(article: str, ctx: dict) -> list:
    """Deterministic explicit award-winner claims against award rows/winner lists in the evidence."""
    if not ctx.get("awards"):
        return []
    issues, seen = [], set()
    award_index = {}
    for row in ctx["awards"]:
        award_index.setdefault((row["award"], row["season"]), set()).add(row["winner_key"])
    for sentence in _claim_sentences(article or ""):
        if _is_question_or_prediction(sentence) or _AWARD_PREDICTION_RE.search(sentence):
            continue
        awards = _award_matches(sentence)
        if not awards or not _AWARD_WIN_RE.search(sentence):
            continue
        if any(canon == "All-Pro" for _s, _e, canon in awards):
            # Generic All-Pro without first/second team is not a deterministic winner claim.
            awards = [a for a in awards if a[2] != "All-Pro"]
        if not awards:
            continue
        names = _award_claim_names(sentence, awards)
        if len(names) != 1:
            continue
        winner = names[0]
        winner_key = _norm(winner)
        snippet = re.sub(r"\s+", " ", sentence).strip()[:260]
        for a_start, a_end, canon in awards:
            years = [int(y) for y in re.findall(r"\b(?:19|20)\d\d\b", sentence[max(0, a_start - 45):a_end + 45])]
            season = None
            if len(set(years)) == 1:
                season = years[0]
            elif re.search(r"\b(?:reigning|defending|last\s+season|previous\s+season|back-to-back)\b",
                           sentence, re.I) and ctx.get("season"):
                season = int(ctx["season"]) - 1
            if season is None:
                continue
            evidence_winners = award_index.get((canon, season))
            if not evidence_winners or len(evidence_winners) != 1:
                continue
            expected_key = next(iter(evidence_winners))
            if _resolve_name_key(winner, {expected_key}) == expected_key:
                continue
            key = ("award_winner", canon, season, winner_key, _norm(sentence))
            if key in seen:
                continue
            seen.add(key)
            expected_display = ctx["display"].get(expected_key, expected_key)
            issues.append({
                "claim": (f"Wrong award winner: article gives {winner} the {season} {canon} "
                          f"(line: \"{snippet}\")"),
                "verdict": "CONTRADICTED",
                "evidence": f"awards: {expected_display} won the {season} {canon}",
                "derived": False, "category": "award", "check": "award_winner",
            })
    return issues


# --------------------------------------------------------------------------------------------- G1 injuries
def _latest_injuries(ctx: dict, key: str) -> list:
    rows = [r for r in ctx["injuries"] if r["player_key"] == key]
    if not rows:
        return []
    latest_season = max((r.get("season") or 0) for r in rows)
    rows = [r for r in rows if (r.get("season") or 0) == latest_season]
    weeks = [r.get("week") for r in rows if r.get("week") is not None]
    if weeks:
        latest_week = max(weeks)
        rows = [r for r in rows if r.get("week") == latest_week]
    return rows


def analyze_injuries(article: str, ctx: dict) -> list:
    """Deterministic explicit injury-status claims (IR, weeks remaining, duration) against injury rows."""
    if not ctx.get("injuries"):
        return []
    keys = {r["player_key"] for r in ctx["injuries"]}
    issues, seen = [], set()
    ir_claim = re.compile(
        r"\b(?:placed|put|sent|moved|shifted|headed|transferred)\s+(?:on|to)\s+(?:the\s+)?(?:injured\s+reserve|IR)\b|"
        r"\b(?:is|was|remains?|stays?|sitting|currently)\s+(?:on|to)\s+(?:the\s+)?(?:injured\s+reserve|IR)\b", re.I)
    weeks_claim = re.compile(
        r"\b(?:miss|misses|missed|out|sidelined|absent|unavailable|done)\b[^.]{0,35}?\b(?:for\s+)?"
        r"(?P<num>" + _NUM_TOKEN + r")\s+(?:games?|weeks?)\b", re.I)
    season_claim = re.compile(
        r"\b(?:out|done|sidelined|miss(?:es|ed)?|lost|lose)\b[^.]{0,45}?\b(?:for\s+the\s+(?:rest\s+of\s+the\s+)?season|"
        r"the\s+rest\s+of\s+the\s+season|season[-\s]ending|rest\s+of\s+the\s+year)\b|"
        r"\bseason[-\s]ending\s+(?:injury|injury\s+to)\b", re.I)
    week_claim = re.compile(r"\bweek[-\s]to[-\s]week\b", re.I)
    for sentence in _claim_sentences(article or ""):
        if "?" in sentence:
            continue
        mentions = _person_mentions(sentence, keys)
        if not mentions:
            continue
        snippet = re.sub(r"\s+", " ", sentence).strip()[:260]
        for _s, _e, key, display in mentions:
            rows = _latest_injuries(ctx, key)
            if not rows:
                continue
            irs = {bool(r["is_ir"]) for r in rows}
            ir_value = next(iter(irs)) if len(irs) == 1 else None
            if ir_claim.search(sentence) and not re.search(r"\b(?:not|isn't|wasn't|no\s+longer|off|from)\b",
                                                            sentence, re.I):
                if ir_value is False:
                    sig = ("injury_ir", key, _norm(sentence))
                    if sig not in seen:
                        seen.add(sig)
                        issues.append({
                            "claim": f"Wrong injury status: article puts {display} on injured reserve (line: \"{snippet}\")",
                            "verdict": "CONTRADICTED",
                            "evidence": f"injury report: {display} is not on IR",
                            "derived": False, "category": "injury", "check": "injury_ir",
                        })
            if weeks_claim.search(sentence):
                m = weeks_claim.search(sentence)
                claim_num = _num_from_word(m.group("num"))
                wrs = {r["weeks_remaining"] for r in rows if r.get("weeks_remaining") is not None}
                if claim_num is not None and len(wrs) == 1 and not re.search(
                        r"\b\d+\s*[-\u2013]\s*\d+\s*(?:games?|weeks?)\b", sentence):
                    expected = next(iter(wrs))
                    if abs(float(claim_num) - float(expected)) > 1e-6:
                        sig = ("injury_weeks", key, claim_num, _norm(sentence))
                        if sig not in seen:
                            seen.add(sig)
                            issues.append({
                                "claim": (f"Wrong injury timeline: article says {display} misses "
                                          f"{claim_num:g} weeks/games (line: \"{snippet}\")"),
                                "verdict": "CONTRADICTED",
                                "evidence": f"injury report: {display} has {expected} weeks remaining",
                                "derived": False, "category": "injury", "check": "injury_weeks",
                            })
            durations = {re.sub(r"\s+", " ", str(r.get("duration") or "").strip().upper()) for r in rows
                         if r.get("duration")}
            if len(durations) == 1:
                dur = next(iter(durations))
                if season_claim.search(sentence) and dur == "WEEK TO WEEK" and ir_value is False:
                    sig = ("injury_duration", key, "season", _norm(sentence))
                    if sig not in seen:
                        seen.add(sig)
                        issues.append({
                            "claim": (f"Wrong injury status: article calls {display}'s injury season-ending "
                                      f"(line: \"{snippet}\")"),
                            "verdict": "CONTRADICTED",
                            "evidence": f"injury report: {display} is week to week ({dur})",
                            "derived": False, "category": "injury", "check": "injury_duration",
                        })
                if week_claim.search(sentence) and (dur == "SEASON" or ir_value is True):
                    sig = ("injury_duration", key, "week", _norm(sentence))
                    if sig not in seen:
                        seen.add(sig)
                        issues.append({
                            "claim": f"Wrong injury status: article calls {display} week to week (line: \"{snippet}\")",
                            "verdict": "CONTRADICTED",
                            "evidence": f"injury report: {display} duration {dur}"
                                        + (" (IR)" if ir_value is True else ""),
                            "derived": False, "category": "injury", "check": "injury_duration",
                        })
    return issues


# --------------------------------------------------------------------------------------------- G1 transactions
_TXN_PREDICTION_RE = re.compile(
    r"\b(?:rumor|rumors|rumou?red|talks|discussed|discussing|interest|interested|expected\s+to|"
    r"plans?\s+to|planning|scheduled\s+to|set\s+to|likely|probably|might|could|would|may|should|"
    r"if\b|unless|reportedly\s+(?:considering|targeting)|targeting|pursuing|chasing|needs?\s+to|"
    r"looking\s+to|trying\s+to|hopes?\s+to)\b", re.I)
_TXN_VERB_TYPES = (
    (re.compile(r"\bre-?signed\b|\bre-?sign\b|\bre-?signing\b", re.I), {"RE_SIGNED"}),
    (re.compile(r"\bexten(?:ded|ds|sion|sions|d)\b", re.I), {"EXTENDED", "RE_SIGNED"}),
    (re.compile(r"\brestructur(?:ed|es|ing)\b", re.I), {"RESTRUCTURED"}),
    (re.compile(r"\breleased\b|\bcut\b|\bwaived\b", re.I), {"RELEASED"}),
    (re.compile(r"\bsigned\b|\bsigns?\b|\bsigning\b|\bink(?:ed|s)?\b", re.I), {"SIGNED", "RE_SIGNED", "EXTENDED"}),
)


def _claim_years(sentence: str):
    m = re.search(r"\b(?P<num>" + _NUM_TOKEN + r")[-\s]years?\b", sentence, re.I)
    return _num_from_word(m.group("num")) if m else None


def _claim_money(sentence: str):
    """First currency figure in a transaction sentence (unless hedged as approximate)."""
    for m in re.finditer(r"(?:\$\s?(?P<num1>\d[\d,]*(?:\.\d+)?)\s*(?P<unit1>billion|million|thousand|[BMK])?\b|"
                         r"(?P<num2>\d[\d,]*(?:\.\d+)?)\s*(?P<unit2>billion|million)\s*(?:dollars?)?\b)",
                         sentence, re.I):
        prefix = sentence[max(0, m.start() - 18):m.start()]
        if re.search(r"\b(?:about|roughly|around|nearly|approximately|close\s+to|over|under|more\s+than|"
                     r"less\s+than|upwards\s+of|~)\s*$", prefix, re.I):
            return None
        raw = m.group(0)
        if m.group("num1") is not None:
            num = float(m.group("num1").replace(",", ""))
            unit = (m.group("unit1") or "").lower()
            if not unit and num < 1000:
                continue
        else:
            num = float(m.group("num2").replace(",", ""))
            unit = (m.group("unit2") or "").lower()
        if unit in ("b", "billion"):
            num *= 1_000_000_000
        elif unit in ("m", "million"):
            num *= 1_000_000
        elif unit in ("k", "thousand"):
            num *= 1_000
        return num
    return None


def _txn_moves_for(ctx: dict, key: str):
    return [m for m in ctx["moves"] if m["player_key"] == key]


def _txn_contracts_for(ctx: dict, key: str):
    return list(ctx["contracts"].get(key) or [])


def _trade_team_claims(sentence: str):
    """(receiver, sender) teams named by a trade sentence, never guessing from word order alone."""
    to_team = from_team = None
    for m in re.finditer(r"\bto\s+(?:the\s+)?((?:[A-Z][A-Za-z0-9.'\u2019-]*\s*){1,3})", sentence):
        abbr = _team_abbr(m.group(1))
        if abbr:
            to_team = abbr
            break
    for m in re.finditer(r"\bfrom\s+(?:the\s+)?((?:[A-Z][A-Za-z0-9.'\u2019-]*\s*){1,3})", sentence):
        abbr = _team_abbr(m.group(1))
        if abbr:
            from_team = abbr
            break
    acq = sentence.lower().find("acquired")
    if acq >= 0 and not to_team:
        before = [x for x in _team_mentions(sentence) if x[1] <= acq]
        if before:
            to_team = before[-1][2]
    return to_team, from_team


def analyze_transactions(article: str, ctx: dict) -> list:
    """Deterministic explicit transaction/contract-term claims against move, trade and contract rows."""
    keys = set()
    for m in ctx.get("moves") or []:
        keys.add(m["player_key"])
    for t in ctx.get("trades") or []:
        keys.add(t["player_key"])
    keys |= set((ctx.get("contracts") or {}).keys())
    if not keys:
        return []
    issues, seen = [], set()
    for sentence in _claim_sentences(article or ""):
        if "?" in sentence or _TXN_PREDICTION_RE.search(sentence) or _PREDICTION_RE.search(sentence):
            continue
        mentions = _person_mentions(sentence, keys)
        if not mentions:
            continue
        snippet = re.sub(r"\s+", " ", sentence).strip()[:260]
        for _s, _e, key, display in mentions:
            moves = _txn_moves_for(ctx, key)
            trades = [t for t in ctx.get("trades") or [] if t["player_key"] == key]
            contracts = _txn_contracts_for(ctx, key)
            # Contract/move terms: years and money.
            term_context = bool(re.search(r"\b(?:deal|contract|extension|worth|total|salary|sign(?:ed|s)?|"
                                          r"re-?signed|agreed|terms)\b", sentence, re.I))
            if term_context and not trades:
                claim_years = _claim_years(sentence)
                claim_money = _claim_money(sentence)
                if claim_years is not None or claim_money is not None:
                    move_candidates = [m for m in moves if m.get("type") in
                                       ("SIGNED", "RE_SIGNED", "EXTENDED") and (m.get("years") is not None or m.get("money") is not None)]
                    contract_candidates = [c for c in contracts if c.get("length") is not None or c.get("money") is not None]
                    candidates = move_candidates or contract_candidates
                    if candidates:
                        def _cand_years(item):
                            return item["years"] if item.get("years") is not None else item.get("length")
                        if claim_years is not None:
                            vals = {float(_cand_years(m)) for m in candidates if _cand_years(m) is not None}
                            if len(vals) == 1 and abs(claim_years - next(iter(vals))) > 1e-6:
                                sig = ("txn_terms", key, "years", claim_years, _norm(sentence))
                                if sig not in seen:
                                    seen.add(sig)
                                    expected = next(iter(vals))
                                    issues.append({
                                        "claim": (f"Wrong contract term: article gives {display} a "
                                                  f"{claim_years:g}-year deal (line: \"{snippet}\")"),
                                        "verdict": "CONTRADICTED",
                                        "evidence": f"transaction: {display} {expected:g} year(s)",
                                        "derived": False, "category": "transaction", "check": "transaction_terms",
                                    })
                        if claim_money is not None:
                            vals = [m["money"] for m in candidates if m.get("money") is not None]
                            distinct_money = {round(float(v), 2) for v in vals}
                            if len(distinct_money) == 1 and not _money_close(claim_money, next(iter(distinct_money))):
                                sig = ("txn_terms", key, "money", round(claim_money, 2), _norm(sentence))
                                if sig not in seen:
                                    seen.add(sig)
                                    expected = next(iter(distinct_money))
                                    issues.append({
                                        "claim": (f"Wrong contract value: article gives {display} "
                                                  f"${claim_money:,.0f} (line: \"{snippet}\")"),
                                        "verdict": "CONTRADICTED",
                                        "evidence": f"transaction: {display} ${expected:,.0f}",
                                        "derived": False, "category": "transaction", "check": "transaction_terms",
                                    })
                # Move type/team mismatch when the evidence has exactly one move for this player.
                if len(moves) == 1:
                    move = moves[0]
                    claimed_types = None
                    for pattern, types in _TXN_VERB_TYPES:
                        if pattern.search(sentence):
                            claimed_types = types
                            break
                    if claimed_types and move["type"] not in claimed_types:
                        sig = ("txn_type", key, move["type"], _norm(sentence))
                        if sig not in seen:
                            seen.add(sig)
                            issues.append({
                                "claim": (f"Wrong transaction: article describes {display} as "
                                          f"{' / '.join(sorted(claimed_types)).lower()} (line: \"{snippet}\")"),
                                "verdict": "CONTRADICTED",
                                "evidence": f"transaction: {display} {move['type']} (Week {move.get('week') or 'offseason'})",
                                "derived": False, "category": "transaction", "check": "transaction_move",
                            })
                    teams = sorted({a for _s, _e, a in _team_mentions(sentence)})
                    if len(teams) == 1 and move.get("team") and move["team"] != teams[0] \
                            and move["type"] in (claimed_types or {move["type"]}) and not re.search(
                                r"\b(?:from|to)\b", sentence, re.I):
                        sig = ("txn_team", key, move["team"], _norm(sentence))
                        if sig not in seen:
                            seen.add(sig)
                            issues.append({
                                "claim": f"Wrong team: article places {display}'s move with {teams[0]} (line: \"{snippet}\")",
                                "verdict": "CONTRADICTED",
                                "evidence": f"transaction: {move['type']} with {move['team']}",
                                "derived": False, "category": "transaction", "check": "transaction_team",
                            })
            # Executed trade destination/origin.
            trade_context = re.search(r"\b(?:traded|trade|acquired|acquires|acquiring|dealt|shipped|sent)\b",
                                      sentence, re.I)
            if trades and trade_context:
                teams = sorted({a for _s, _e, a in _team_mentions(sentence)})
                to_team, from_team = _trade_team_claims(sentence)
                if not to_team and not from_team and len(teams) == 1:
                    to_team = teams[0]
                if to_team or from_team:
                    matched = any((not to_team or not t.get("receiver") or to_team == t["receiver"])
                                  and (not from_team or not t.get("sender") or from_team == t["sender"])
                                  for t in trades)
                    if not matched:
                        receivers = {t.get("receiver") for t in trades if t.get("receiver")}
                        senders = {t.get("sender") for t in trades if t.get("sender")}
                        if to_team and len(receivers) == 1 and to_team not in receivers:
                            sig = ("trade_team", key, "to", to_team, _norm(sentence))
                            if sig not in seen:
                                seen.add(sig)
                                trade = trades[0]
                                issues.append({
                                    "claim": (f"Wrong trade team: article sends {display} to "
                                              f"{_team_label(to_team)} (line: \"{snippet}\")"),
                                    "verdict": "CONTRADICTED",
                                    "evidence": (f"executed trade: {display} went to "
                                                 f"{_team_label(trade['receiver'])} from "
                                                 f"{_team_label(trade['sender'])}"),
                                    "derived": False, "category": "transaction", "check": "trade_team",
                                })
                        if from_team and len(senders) == 1 and from_team not in senders:
                            sig = ("trade_team", key, "from", from_team, _norm(sentence))
                            if sig not in seen:
                                seen.add(sig)
                                trade = trades[0]
                                issues.append({
                                    "claim": (f"Wrong trade team: article says {display} came from "
                                              f"{_team_label(from_team)} (line: \"{snippet}\")"),
                                    "verdict": "CONTRADICTED",
                                    "evidence": (f"executed trade: {display} went to "
                                                 f"{_team_label(trade['receiver'])} from "
                                                 f"{_team_label(trade['sender'])}"),
                                    "derived": False, "category": "transaction", "check": "trade_team",
                                })
    return issues


# --------------------------------------------------------------------------------------------- entry point
def analyze(article: str, evidence: str, strict_named=None, ledger_quotes=None,
            ledger_only: bool = False) -> dict:
    """All deterministic groundedness checks: quote provenance, identity, records, and G1 scores/stats/standings/awards/injuries/transactions.

    Returns ``{"quotes": [...], "issues": [...], "summary": {...}}``. Never raises: a failure in one
    check leaves that check empty rather than affecting the write path. ``ledger_quotes`` / ``ledger_only``
    switch quote provenance to the D54 canonical quote ledger (see ``analyze_quotes``).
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
        quotes = analyze_quotes(article, evidence, ctx=ctx, strict_named=strict_named,
                                ledger_quotes=ledger_quotes, ledger_only=ledger_only)
        quote_issues = []
        for q in quotes:
            found = q.pop("issue", None)
            if found:
                quote_issues.append(found)
        issues.extend(quote_issues)
        checks["quote_provenance"] = len(quote_issues)
    except Exception:
        checks["quote_provenance"] = 0
    for name, fn in (("identity", analyze_identity), ("record", analyze_records),
                     ("game_result", analyze_games), ("stat_line", analyze_stat_lines),
                     ("standings", analyze_standings), ("award", analyze_awards),
                     ("injury", analyze_injuries), ("transaction", analyze_transactions)):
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


def quote_manifest(article: str, evidence: str, strict_named=None, ledger_quotes=None,
                   ledger_only: bool = False) -> dict:
    """Voiced-media manifest: which quotes are verified words a synthetic voice may say.

    Under D54 (canonical quote ledger) pass ``ledger_quotes``: only quotations verbatim in the ledger or a
    press-conference transcript are ``voiced_safe`` / ``safe``. Without a ledger the T-13 helper behaviour is
    unchanged (only transcript/evidence-backed quotations are safe; invented named or anonymous quotes are
    ``unsafe`` and listed with their provenance).
    """
    analysis = analyze(article, evidence, strict_named=strict_named, ledger_quotes=ledger_quotes,
                       ledger_only=ledger_only)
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
