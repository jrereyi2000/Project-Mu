"""The write-time fact gate: does an article contradict the evidence its writer had?

Every article is checked claim by claim after it is written, so nothing reaches `news_feed` with a
claim that disagrees with the tool results its writer actually received. This module is the single
source for the rubric, the response parser and the client construction; `tools/article_factcheck.py`
(the offline veracity CLI) imports them back instead of keeping its own copies.

Three verdicts per claim:

- **SUPPORTED** — the evidence states it (including arithmetic the writer did on evidence values).
- **CONTRADICTED** — the evidence states something different for the same thing (the real error),
  or the article attaches a statistic, record, award, status word, team or role to a person the
  evidence never mentions — an invented person with a stat line is a fabrication, not an omission.
  A bare name in passing is UNSUPPORTED: absence alone is never a contradiction.
- **UNSUPPORTED** — the evidence does not mention it. Not an error by itself.

The window is the whole evidence. The first R1 run (docs/done/ARTICLE_FACT_GATE_PLAN.md §3.1,
2026-11-12) kept the CLI's 24,000-character evidence and 6,000-character brief bounds, so the checker
never saw the tool results: the 18 compared articles carry 56,590-205,579 characters of evidence
(median 97,004), and their assignment alone is 46,484-48,496. 20-62% of claims came back
"contradicted", almost all falsely ("Mike LaFleur is the Cardinals' head coach" ×37 in one article);
the bound was the bug. So `EVIDENCE_LIMIT` is 400,000 characters — past any real article and far
inside DeepSeek V4.1 Flash's context — the assignment is never the part that is cut unless it alone
fills the window (then it is bounded too and the marker says so), and a cut is marked in the prompt
and turns absence into UNSUPPORTED, never CONTRADICTED. The same rule covers the whole tool result:
the dispatcher hands it over uncut, so the only cut is this visible one.

The fix is coverage, not the model. The rubric runs three passes before it weighs any number:
every named person's team and role, every status word against the shared season-aware rookie rule
(`engines/rookie_rule.py` — never one stored `years_of_experience`), and every
game result as a (winner, loser, score) triple. That is the class of error the first veracity pass
missed (the fabricated Isaiah Carson, docs/reference/MODEL_ROUTING_EVALUATION.md §8.1).

A gate outage must never fail an article write: no key, no client, no SDK, a transport error or an
unparsable answer all return `{"ok": True, "skipped": "no checker", ...}` and never raise.

A per-game average is not a game total. From week 3 a `rush_yds_per_game` quote cannot settle a claim
about one game — the season rate is not that game's total — which `docs/reference/
FACT_GATE_FLAG_TRIAGE_2026-11-13.md` §4.1 calls a latent false-positive generator. The rubric names the
evidence's `*_per_game` keys and says such a value never contradicts a claim about one game, and
`apply_per_game_guard` enforces the same rule on the checker's answer only where the evidence proves
it: the claim itself states a number, its team has played more than one game (`record` W-L(-T) or a
`games` value beside the per-game key), and the evidence carries no game-level figure for that stat.
One game played means the average *is* that game, so the week-2 verdict stands: a per-game quote against
"The Bears ran for 219 yards against Carolina" was a true positive (the writer swapped the teams) and is
still CONTRADICTED (triage §2 row 1). Anything that cannot be decided leaves the verdict alone — the
guard exists to remove false positives and must never hide a real contradiction. The rule is about one
game: a season total is *not* guarded, because a per-game value times games played can refute it.

On the live path the assignment rides inside `evidence` (the dispatcher prepends it), so a cut
assignment is `evidence_truncated`; `brief_truncated` and `brief_missing` are always false/0 there, and
only the offline CLI, which passes the assignment as its own `brief`, can report a cut brief.

A malformed answer is not an outage. The second R1 run (plan §3.2) lost 4 of 18 articles to
"no parsable answer" — intermittent malformation of a 60-claim answer quoting article text, not a
size limit — and a parse failure is a `skipped` verdict, so those articles reached `news_feed`
ungated. `parse_answer` therefore repairs the two common ways a long JSON answer breaks (a trailing
comma before `}`/`]`, and a raw newline, tab or other control character inside a JSON string), and
`judge` makes at most one retry asking for JSON only. Both the gate and the CLI call `judge`, so a
retry behaves the same in production and in an offline audit.

    from newsroom.fact_gate import check, rewrite_prompt
    result = check(article_text, evidence)
    if result["counts"]["CONTRADICTED"]:
        message = rewrite_prompt([c for c in result["claims"] if c["verdict"] == "CONTRADICTED"])
"""
from __future__ import annotations

import json
import os
import re

from engines.rookie_rule import ROOKIE_RULE
from newsroom import groundedness

FACT_GATE_MODEL = os.environ.get("FACT_GATE_MODEL") or "deepseek-v4.1-flash"
DEFAULT_MODEL = "deepseek-v4.1-flash"

# A raised cap from the CLI's 40: the Carson section sat past the cut.
MAX_CLAIMS = 60

# Bounds on the prompt. The first R1 run kept the CLI's 24,000 / 6,000 and the checker never saw the
# tool results (plan §3.1): a real article's evidence is 56,590-205,579 characters, median 97,004, and
# the assignment alone 46,484-48,496. The whole evidence now fits with room to spare — DeepSeek V4.1
# Flash's context is far larger than this — and a cut, if it ever happens, is marked and never silent.
EVIDENCE_LIMIT = 400_000
BRIEF_LIMIT = 60_000
# The dispatcher hands the gate every tool result whole (newsroom/swarm_dispatcher.py
# `evidence_blocks`); a single result is no longer cut to 12,000 characters on the way in, so the
# only cut is the visible one `window_evidence` makes at `EVIDENCE_LIMIT`.
TOOL_RESULT_LIMIT = 12_000  # kept for callers that still bound their own trace

# A tool block starts at the beginning of a line: the evidence is "<assignment>\n\nTOOL name(args):\n
# <result>\n\nTOOL ..." (newsroom/swarm_dispatcher.py `_execute_agent`).
TOOL_MARKER = "TOOL "
# Written into the prompt where the cut is, so the checker knows the evidence is partial. `{missing}`
# is the exact number of tool-result characters dropped.
TRUNCATION_MARKER = ("[... EVIDENCE TRUNCATED HERE: {missing:,} characters of tool results "
                     "not shown ...]")
# Used when the assignment alone is already over the window: no tool result is shown at all and the
# count covers the assignment's own tail as well, so the prompt never claims more than it shows.
ASSIGNMENT_TRUNCATION_MARKER = ("[... EVIDENCE TRUNCATED HERE: {missing:,} characters not shown "
                                "(the assignment alone exceeds the window, so no tool results are "
                                "shown) ...]")
# The brief is the assignment's copy in the prompt; a cut there is marked and reported too.
BRIEF_TRUNCATION_MARKER = "[... ASSIGNMENT TRUNCATED HERE: {missing:,} characters not shown ...]"

# Thinking shares the output cap on Go's reasoning models: at 8,192 DeepSeek V4.1 Flash spent the
# whole budget thinking and returned nothing. The cap is generous and thinking is asked low.
MAX_OUTPUT_TOKENS = 32768
THINKING_LEVEL = "LOW"

SKIP_REASON = "no checker"

RUBRIC_TEMPLATE = """You are a fact-checker for a fictional NFL league's newsroom. You get an article, the \
assignment it answered, and the evidence its writer retrieved from the league database. Judge the \
article's factual claims ONLY against that evidence.

Make these three passes FIRST, before you judge any number. They are the claims the writers get \
wrong most often, and a number does not excuse a wrong person, status or result:
1. Every named person a claim is attached to: for each person the article credits with a statistic, \
a record, an award, a status word, a team or a role, is that person in the evidence, on the same team \
and in the same role? This pass is about the claims attached to people, not about whether every name \
is mentioned: a name that carries no claim is not an error.
2. Every status word ("rookie", "second-year", "veteran"): """ + ROOKIE_RULE + """ A draft \
status ("undrafted", "first-round pick") is only CONTRADICTED when the evidence states a different \
draft round or pick; with no draft round in the evidence it is UNSUPPORTED, never an error.
3. Every game result: the winner, the loser and the exact score, as a (winner, loser, score) triple. \
A swapped winner and a swapped score are each a contradiction.

Then check these three claim classes (they are the remaining grounding defects the deterministic \
quote-provenance and identity checks cannot always decide alone):
4. Quotations: a head coach may be quoted ONLY word for word from a press conference transcript in \
the evidence (`press_conference` or `get_press_conference`). A quotation attributed to a head coach \
that is not verbatim in a transcript is CONTRADICTED with evidence "not in press conference \
transcript". A quotation attributed to a player, coordinator, captain or GM that does not appear \
verbatim in the evidence is allowed creative texture; do not mark it CONTRADICTED merely because it \
is invented, but DO mark it CONTRADICTED when what it says contradicts the evidence. Unnamed or \
anonymous quotations ("an NFC executive") are allowed texture and are never an error unless they \
contradict a recorded fact.
5. Records: every "record", "all-time record" or "most ever" claim must match the record book in \
the evidence (the reconciled value, never a stale book_value). A different record holder, value or \
season is CONTRADICTED; quote the record row in the evidence.
6. Identity and chronology: a named player's team, position or role, award or season, and every \
season/week/year claim must match the evidence. A misidentified player, coach, team or season is \
CONTRADICTED; quote the evidence line. Never infer a contradiction from absence.

Claim types: numbers (yards, records, scores, ranks, percentages, ages, money), names and roles \
(player on team, coach on team), quotations (a named or anonymous speaker and what was said), \
records (holder, value, season), events (a trade, a firing, a result), and stated standings.

For each claim output one of:
- "SUPPORTED": the evidence states this value/fact.
- "CONTRADICTED": the evidence gives a DIFFERENT value/fact for the same thing. Use this only when \
the evidence positively says otherwise; never infer it from silence.
- "UNSUPPORTED": the evidence does not mention it. This is not an error; say so and move on.

A claim is CONTRADICTED with the evidence quote "not in evidence" only when the article attaches \
something to a person — a statistic, a record, an award, a status word, a team or a role — and that \
person appears nowhere in the evidence: the whole line is invented. A bare name in passing, or a \
coach named without a claim attached, is UNSUPPORTED, not a contradiction. Any other fact the \
evidence simply does not mention is UNSUPPORTED.

Rules:
- Cluster a sentence's numbers into one claim per fact (a stat line is several claims).
- Skip pure opinion, prediction, style, and obvious arithmetic the writer did on evidence values \
(mark arithmetic "SUPPORTED" and set "derived": true).
- {per_game_rule}
- Quote the evidence line for every SUPPORTED or CONTRADICTED claim, 12 words maximum.
- Cap at {max_claims} claims, the most load-bearing first.
- Never use outside knowledge about real NFL players or teams; this league is fictional.

Reply with JSON only:
{"claims": [{"claim": "...", "verdict": "SUPPORTED|CONTRADICTED|UNSUPPORTED", "evidence": "...", \
"derived": false}], "note": "one sentence on the article's overall accuracy"}"""


# Added to the rubric only when the evidence was cut. The first R1 run (plan §3.1) judged a truncated
# window as if it were the whole evidence, which is how real coaches became "not in evidence".
TRUNCATION_RULE = """The evidence shown to you is PARTIAL: it was longer than the window, so part of \
the tool results is missing where the truncation marker sits. Absence is then never proof — a person \
or fact that might sit in the omitted part is UNSUPPORTED, never CONTRADICTED."""


# A per-game average is a season rate, never one game's total. Named from the evidence when it is
# known (triage §4.1), so the checker is told which keys are per-game rather than having to infer it.
# Scoped to a claim about ONE game: a season total can be refuted by a per-game value times games.
PER_GAME_RULE = """A per-game average is a season rate, not a game total. A value under {keys} never \
positively contradicts a claim about ONE game: with no game line for that game in the evidence the \
claim is UNSUPPORTED, never a contradiction. Only a claim that is itself stated as an average (per \
game, on average) can be contradicted by a per-game value."""

# Evidence keys that hold a per-game average: the naming convention is the definition.
PER_GAME_KEY = re.compile(r"\b([a-z][a-z0-9_]*_per_game)\b")


def per_game_keys(evidence: str) -> list:
    """The `*_per_game` keys the evidence carries, sorted (so the rubric can name them)."""
    return sorted({m.group(1) for m in PER_GAME_KEY.finditer(evidence or "")})


def build_rubric(max_claims: int = MAX_CLAIMS, truncated: bool = False,
                 per_game_keys: list | None = None) -> str:
    """The checker's system instruction, with the claim cap it should honour.

    `truncated=True` adds the rule that makes a partial window safe: when the evidence shown has a
    hole in it, absence is never proof, so anything that might sit in the omitted part is UNSUPPORTED.
    `per_game_keys` names the evidence's per-game average keys in the rule that no per-game value may
    contradict a single-game claim.
    """
    named = (", ".join(f"`{key}`" for key in per_game_keys) if per_game_keys
             else "any evidence key ending in `_per_game`")
    rubric = (RUBRIC_TEMPLATE.replace("{max_claims}", str(int(max_claims)))
              .replace("{per_game_rule}", PER_GAME_RULE.replace("{keys}", named)))
    if truncated:
        rubric += "\n\n" + TRUNCATION_RULE
    return rubric


RUBRIC = build_rubric()


def resolve_model(model: str | None = None) -> str:
    """The argument, else `FACT_GATE_MODEL` from the environment now, else the module default."""
    return (model or os.environ.get("FACT_GATE_MODEL") or FACT_GATE_MODEL
            or DEFAULT_MODEL)


def client_for_model(model: str):
    """(client, error). OpenCode Go model ids use the Go transport; every other id is refused.

    The checker is Go-only: `go_client` authenticates with OPENCODE_GO_API_KEY and carries the
    per-request timeout/retry policy. A retired Gemini-family id or another non-Go id is refused
    here without building any Google-endpoint client or reading a Google API key.
    """
    from newsroom.tool_loop.go_transport import go_client, is_go_model
    if not is_go_model(model):
        return None, (
            f"Unsupported model for the OpenCode Go transport: {model!r}. "
            "Only OpenCode Go model ids are served (Gemini-family ids are retired)."
        )
    try:
        return go_client(label="fact_gate"), None
    except Exception as exc:
        return None, f"{type(exc).__name__}: {exc}"


class CheckerSession:
    """One checker Go client/session reused across a fact-gate check and its re-check.

    The gate runs two calls on the same article: the first check and, after the writer's rewrite,
    the re-check. Before this session object each `check()` called `client_for_model`, which built a
    new `go_client(label="fact_gate")` and a new `x-opencode-session` id every time, so the two calls
    had no shared Go session/prefix-cache affinity. A session caches the client per resolved model
    (and caches a failed build, so a missing key is not retried twice). It builds nothing until the
    first `check()` asks for a model, and it only holds a client for the current `_apply_fact_gate`
    call — never a process-wide client shared across article worker threads.
    """

    def __init__(self):
        self._clients = {}
        self.builds = 0

    def client(self, model: str):
        """The client for `model`, built once via `client_for_model`; None when it cannot be built."""
        if model in self._clients:
            return self._clients[model]
        self.builds += 1
        try:
            client, _error = client_for_model(model)
        except Exception:
            client = None
        self._clients[model] = client
        return client


def split_evidence(evidence: str) -> tuple[str, list]:
    """(the assignment, the tool blocks) — the tool results start at the first "TOOL " line.

    The writer's evidence is the assignment followed by one `TOOL name(args):\\n<result>` block per
    call (newsroom/swarm_dispatcher.py `_execute_agent`). The boundary is what lets a cut fall on the
    tool results only: the assignment is the writer's own instruction and is never dropped.
    """
    text = evidence or ""
    start = None
    for needle in ("\n\n" + TOOL_MARKER, "\n" + TOOL_MARKER):
        idx = text.find(needle)
        if idx >= 0 and (start is None or idx < start):
            start = idx
    if start is None:
        return text, []
    assignment = text[:start]
    rest = text[start:].lstrip("\n")
    parts = rest.split("\n" + TOOL_MARKER)
    # `parts[0]` already starts with TOOL_MARKER (the boundary find stopped on it): prefixing it again
    # both corrupted block 0 and inflated the tool-text length `window_evidence` counts.
    blocks = [parts[0]] + [TOOL_MARKER + part for part in parts[1:]]
    return assignment, [block for block in blocks if block.strip()]


def window_evidence_detail(evidence: str, limit: int | None = None) -> tuple[str, bool, int]:
    """(the evidence the checker sees, whether it was cut, characters dropped). Never silent.

    Under the limit — any real article, and every article in the 18-article R1 run — the evidence is
    returned whole. Over it, the tool results are cut from the middle outwards (the first and last
    blocks are the ones the writer leaned on), the assignment is kept in full, and a marker carrying
    the exact number of characters dropped is written at the cut.
    """
    limit = EVIDENCE_LIMIT if limit is None else limit
    text = evidence or ""
    if len(text) <= limit:
        return text, False, 0
    assignment, blocks = split_evidence(text)
    tool_text = "\n".join(blocks)
    if not tool_text:
        # Nothing but the assignment: there is no tool text to cut, so the window bounds it and says so.
        kept = assignment[:limit].rstrip()
        missing = len(assignment) - len(kept)
        marker = TRUNCATION_MARKER.format(missing=missing)
        return f"{kept}\n{marker}", True, missing
    budget = limit - len(assignment)
    if budget <= 0:
        # The assignment alone fills the window (a long brief). Bound it too, and count every dropped
        # character — the assignment's own tail plus all of the tool results — in the marker.
        kept = assignment[:max(limit, 0)].rstrip()
        missing = (len(assignment) - len(kept)) + len(tool_text)
        marker = ASSIGNMENT_TRUNCATION_MARKER.format(missing=missing)
        return f"{kept}\n{marker}", True, missing
    head_len = budget // 2
    tail_len = budget - head_len
    head = tool_text[:head_len].rstrip()
    tail = tool_text[len(tool_text) - tail_len:].lstrip() if tail_len else ""
    # The exact number of characters that are not shown, counted from the slices actually kept.
    missing = len(tool_text) - len(head) - len(tail)
    marker = TRUNCATION_MARKER.format(missing=missing)
    shown = f"{head}\n{marker}\n{tail}" if head else f"{marker}\n{tail}"
    return (f"{assignment.rstrip()}\n\n{shown}" if assignment.strip() else shown), True, missing


def window_evidence(evidence: str, limit: int | None = None) -> tuple[str, bool]:
    """(the evidence the checker sees, whether it was cut); `window_evidence_detail` adds the count."""
    shown, truncated, _missing = window_evidence_detail(evidence, limit)
    return shown, truncated


def clip_brief_detail(brief: str, limit: int = BRIEF_LIMIT) -> tuple[str, bool, int]:
    """(the brief the prompt shows, whether it was cut, characters dropped). A cut is never silent."""
    text = (brief or "").strip()
    if len(text) <= limit:
        return text, False, 0
    keep = max(limit - len(BRIEF_TRUNCATION_MARKER), 0)
    kept = text[:keep].rstrip()
    missing = len(text) - len(kept)
    marker = BRIEF_TRUNCATION_MARKER.format(missing=missing)
    return f"{kept}\n{marker}", True, missing


def render_prompt_detail(text: str, evidence: str = "",
                         brief: str = "", partial: bool = False) -> tuple[str, dict]:
    """(the prompt, the cut detail). The detail is what the stored payload records: a triage can then
    tell a cut window from a whole one from the row alone (triage §4.3).

    On the live path the assignment rides inside `evidence`, so a cut assignment is
    `evidence_truncated`; `brief_truncated` and `brief_missing` are always false/0 there. Only a
    caller that passes the assignment as its own `brief` (the offline CLI) can report a cut brief.
    """
    shown, evidence_cut, evidence_missing = window_evidence_detail(evidence)
    brief_text, brief_cut, brief_missing = clip_brief_detail(brief)
    sections = []
    if brief_text:
        sections.append("ASSIGNMENT (what the writer was asked to produce):\n"
                        f"{brief_text}")
    sections.append("EVIDENCE THE WRITER RETRIEVED (the only facts it may use):\n"
                    f"{shown.strip()}")
    sections.append(f"ARTICLE:\n{text or ''}")
    detail = {
        "truncated": bool(evidence_cut or brief_cut or partial),
        "evidence_truncated": bool(evidence_cut or partial),
        "evidence_missing": int(evidence_missing),
        "brief_truncated": bool(brief_cut),
        "brief_missing": int(brief_missing),
    }
    if partial:
        detail["evidence_compacted"] = True
    return "\n\n".join(sections), detail


def render_prompt(text: str, evidence: str = "", brief: str = "",
                  partial: bool = False) -> tuple[str, bool]:
    """(the prompt, whether the evidence or the assignment was cut)."""
    prompt, detail = render_prompt_detail(text, evidence, brief, partial=partial)
    return prompt, detail["truncated"]


def build_prompt(text: str, evidence: str = "", brief: str = "") -> str:
    """The prompt alone, for callers that do not need the truncation flag (the CLI keeps this shape)."""
    return render_prompt(text, evidence, brief)[0]


def answer_text(response) -> str:
    """The model's answer text, from `response.text` or the non-thought parts (some Go models only fill parts)."""
    text = getattr(response, "text", "") or ""
    if text.strip():
        return text
    chunks = []
    try:
        for part in response.candidates[0].content.parts:
            if not getattr(part, "thought", False) and getattr(part, "text", None):
                chunks.append(part.text)
    except Exception:
        pass
    return "\n".join(chunks)


def json_blobs(text: str) -> list:
    """Every balanced `{...}` object in the text, string-aware, so nested JSON parses cleanly."""
    blobs, start, depth, in_string, escape = [], None, 0, False, False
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
                blobs.append(text[start:i + 1])
                start = None
    return blobs


# Control characters that JSON forbids raw inside a string, and their escapes. A 60-claim answer that
# quotes an article line breaks exactly here: the model writes a real newline instead of "\n".
_CONTROL_ESCAPES = {"\n": "\\n", "\r": "\\r", "\t": "\\t", "\b": "\\b", "\f": "\\f"}


def _escape_control_chars(blob: str) -> str:
    """Escape raw control characters that sit inside a JSON string; leave the rest of the blob alone.

    The walk is string-aware, so a newline between tokens (legal) is untouched and an escaped sequence
    (`\\n`, `\\\"`, `\\u00e9`) passes through unchanged.
    """
    out, in_string, escape = [], False, False
    for ch in blob:
        if not in_string:
            if ch == '"':
                in_string = True
            out.append(ch)
            continue
        if escape:
            escape = False
            out.append(ch)
        elif ch == "\\":
            escape = True
            out.append(ch)
        elif ch == '"':
            in_string = False
            out.append(ch)
        elif ch < " " or ch == "\x7f":
            out.append(_CONTROL_ESCAPES.get(ch, "\\u%04x" % ord(ch)))
        else:
            out.append(ch)
    return "".join(out)


def _strip_trailing_commas(blob: str) -> str:
    """Drop a comma that sits just before a closing `}` or `]`, outside a string.

    String-aware, so a claim that itself ends in ",}" keeps its text.
    """
    out, in_string, escape = [], False, False
    i, n = 0, len(blob)
    while i < n:
        ch = blob[i]
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            out.append(ch)
            i += 1
            continue
        if ch == '"':
            in_string = True
        elif ch == ",":
            j = i + 1
            while j < n and blob[j] in " \t\r\n":
                j += 1
            if j < n and blob[j] in "}]":
                i += 1                      # the comma was trailing: drop it
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def repair_json(blob: str) -> str:
    """The blob with the two common malformations undone, in the order that keeps both safe."""
    return _strip_trailing_commas(_escape_control_chars(blob))


def parse_answer(text: str) -> dict | None:
    """The last JSON object in the answer that carries a `claims` list, or None.

    A strictly valid blob always wins. Only when none parses is each candidate tried again after
    `repair_json` — a trailing comma, or a raw newline/tab/control character inside a string — so a
    long answer that quotes article text still yields its claims. Never raises.
    """
    try:
        blobs = json_blobs(text or "")
        for repaired in (False, True):           # valid blobs first; repair only when none parses
            for blob in reversed(blobs):
                try:
                    data = json.loads(repair_json(blob) if repaired else blob)
                except Exception:
                    continue
                if isinstance(data, dict) and isinstance(data.get("claims"), list):
                    return data
    except Exception:
        return None
    return None


def normalize_claims(answer: dict | None, max_claims: int = MAX_CLAIMS) -> list:
    """One dict per claim, with exactly `claim`, `verdict`, `evidence`, `derived`, capped."""
    claims = []
    for raw in (answer or {}).get("claims", [])[:max_claims]:
        if not isinstance(raw, dict):
            continue
        claims.append({
            "claim": str(raw.get("claim") or "").strip(),
            "verdict": str(raw.get("verdict") or "").strip().upper(),
            "evidence": str(raw.get("evidence") or "").strip(),
            "derived": bool(raw.get("derived")),
        })
    return claims


def count_claims(claims: list) -> dict:
    """The three verdict counts, with unknown verdicts left uncounted."""
    counts = {"SUPPORTED": 0, "CONTRADICTED": 0, "UNSUPPORTED": 0}
    for claim in claims:
        verdict = str(claim.get("verdict", "")).upper()
        if verdict in counts:
            counts[verdict] += 1
    return counts


# A number in a quote, and the number a `key: value` pair gives it. A quote is "per-game only" when
# every number in it is the value of a `*_per_game` key: then it states a season rate and nothing else.
_QUOTE_NUMBER = re.compile(r"-?\d[\d,]*(?:\.\d+)?")
_KEYED_NUMBER = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\s*[\"']?\s*[:=]\s*[\"']?\s*(-?\d[\d,]*(?:\.\d+)?)")

# A claim that speaks in averages is about the same thing a per-game value is, so the guard spares it.
# "219 yards a game", "per contest", "each outing", "a week" and "ypg" say the same thing as "per game".
_AVERAGE_LANGUAGE = re.compile(
    r"\b(?:per[- ]game|averag(?:e|es|ed|ing)|on average|a clip|ypg)\b"
    r"|\b(?:a|each|every|per)\s+(?:game|contest|outing|week)\b", re.IGNORECASE)

# A season total is not what the rule is about (triage §4.1, JR's Q2): per-game × games played can
# refute one, so a claim that speaks of the season is never guarded.
_SEASON_LANGUAGE = re.compile(
    r"\b(?:this season|the season|season total|so far|this year|on the year|year to date)\b",
    re.IGNORECASE)

# A team's games played sit beside its per-game averages as the season record (`"record": "1-0"`, or
# W-L-T) or an explicit `games` value. One game played means the average IS that game's total, so the
# guard must not fire.
_RECORD_PAIR = re.compile(
    r"\brecord\b\s*[\"']?\s*[:=]\s*[\"']?\s*(\d+)\s*-\s*(\d+)(?:\s*-\s*(\d+))?", re.IGNORECASE)
_GAMES_VALUE = re.compile(r"\bgames\b\s*[\"']?\s*[:=]\s*[\"']?\s*(\d+)", re.IGNORECASE)

# Words that never name a team or a person, so a claim's opening word is not taken for one.
_NOT_A_NAME = frozenset({
    "The", "A", "An", "He", "His", "She", "Her", "They", "Their", "It", "Its", "This", "That",
    "These", "Those", "But", "And", "Or", "So", "If", "When", "While", "After", "Before", "Then",
    "There", "In", "On", "At", "By", "For", "From", "To", "With", "Of", "As", "Not", "No", "One",
    "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten", "Week", "Season",
})


def per_game_only_quote(quote: str) -> bool:
    """True when every number in the evidence quote is the value of a `*_per_game` key.

    The triage's case (docs/reference/FACT_GATE_FLAG_TRIAGE_2026-11-13.md §4.1) is a quote of exactly
    `Bears "rush_yds_per_game": 113.0`: a season average and nothing else, so it cannot say what the
    Bears ran for in one game. A quote that also carries a game line, or any other number, is not
    per-game-only and is left alone.
    """
    text = quote or ""
    per_game_spans = [m.span(2) for m in _KEYED_NUMBER.finditer(text)
                      if m.group(1).lower().endswith("_per_game")]
    if not per_game_spans:
        return False
    for number in _QUOTE_NUMBER.finditer(text):
        if not any(start <= number.start() and number.end() <= end
                   for start, end in per_game_spans):
            return False
    return True


def _per_game_values(quote: str) -> list:
    """The (key, value) pairs a per-game-only quote carries, in the order it writes them."""
    return [(m.group(1), m.group(2)) for m in _KEYED_NUMBER.finditer(quote or "")
            if m.group(1).lower().endswith("_per_game")]


def _key_position(evidence: str, key: str, value: str) -> int | None:
    """Where the evidence states `key: value` for the quoted team, else the key's first mention."""
    matches = list(re.finditer(
        rf"{re.escape(key)}\s*[\"']?\s*[:=]\s*[\"']?\s*(-?\d[\d,]*(?:\.\d+)?)",
        evidence or "", re.IGNORECASE))
    if not matches:
        return None
    try:
        wanted = float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        wanted = None
    if wanted is not None:
        for match in matches:
            try:
                if float(match.group(1).replace(",", "")) == wanted:
                    return match.start()
            except ValueError:
                continue
    return matches[0].start()


def _games_played(evidence: str, key: str, value: str) -> int | None:
    """Games played by the team whose `key: value` average this is, or None when undecidable.

    Read from the `record` W-L(-T) or a `games` value within reach of that same per-game key, so a
    record elsewhere in a league-wide dump is not taken for this team's. Two different counts in that
    window mean the team cannot be pinned down, and the guard does not fire.
    """
    position = _key_position(evidence, key, value)
    if position is None:
        return None
    window = (evidence or "")[max(0, position - 300):position + 300]
    counts = {int(w) + int(l) + (int(t) if t else 0) for w, l, t in _RECORD_PAIR.findall(window)}
    if not counts:
        counts = {int(n) for n in _GAMES_VALUE.findall(window)}
    return counts.pop() if len(counts) == 1 else None


def _claim_names(claim: str, evidence: str) -> list:
    """The claim's capitalised words that the evidence also carries: its team or person names."""
    names = []
    for word in re.findall(r"\b[A-Z][a-z][A-Za-z'’-]*\b", claim or ""):
        if word in _NOT_A_NAME:
            continue
        if re.search(rf"\b{re.escape(word)}\b", evidence or ""):
            names.append(word)
    return list(dict.fromkeys(names))


def _stat_forms(stat: str) -> set:
    """The forms a stat key takes when it is not per game: `rush_yds` -> rush yds / rushing yards."""
    parts = [part for part in str(stat or "").split("_") if part]
    if not parts:
        return set()
    heads = {parts[0]}
    if parts[0].endswith("sh"):
        heads.add(parts[0] + "ing")
    words = {"yds": ("yds", "yards"), "tds": ("tds", "touchdowns"), "pts": ("pts", "points")}
    forms = {stat}
    for head in heads:
        for tail in parts[1:] or [""]:
            forms.add(f"{head} {tail}".strip())
            for word in words.get(tail, (tail,)):
                forms.add(f"{head} {word}".strip())
    return {form for form in forms if form}


def _game_line_near(window: str, forms: set) -> bool:
    """Whether the text carries a number for one of the stat's non-per-game forms."""
    for form in forms:
        if re.search(rf"{re.escape(form)}\s*[\"']?\s*[:=]\s*[\"']?\s*-?\d", window, re.IGNORECASE):
            return True
        if re.search(rf"\b\d[\d,]*\s+{re.escape(form)}\b", window, re.IGNORECASE):
            return True
    return False


def _has_game_line(evidence: str, claim: str, stat: str) -> bool | None:
    """Whether the evidence gives a game-level figure for `stat` for a team the claim names.

    True when one is found near one of the claim's names, False when the evidence is searched and
    has none, and None when the claim names nothing the evidence carries — an undecidable case, which
    leaves the verdict alone. A per-game key is never a game line: `rush_yds_per_game: 113` does not
    match `rush_yds: 113`.
    """
    names = _claim_names(claim, evidence)
    if not names:
        return None
    forms = _stat_forms(stat)
    for name in names:
        for found in re.finditer(rf"\b{re.escape(name)}\b", evidence or ""):
            window = (evidence or "")[max(0, found.start() - 400):found.end() + 400]
            if _game_line_near(window, forms):
                return True
    return False


def apply_per_game_guard(claims: list, evidence: str = "") -> list:
    """A CONTRADICTED claim that only a per-game average refutes is UNSUPPORTED, not an error.

    Enforces in post-processing what the rubric asks for (triage §6.1), but only where the evidence
    proves the average cannot be that game. It does not fire unless all of these hold:

    - the claim itself states a number (a bare "Dallas won by running" is a contradiction a rate can
      still settle, and is left alone);
    - the evidence carries no game-level figure for that stat for a team the claim names;
    - the team has played more than one game, from the `record` W-L(-T) or a `games` value beside the
      per-game key.

    When any of those cannot be determined the verdict is left exactly as the checker returned it: the
    guard exists to remove false positives, so it defaults to not downgrading. A claim that is itself
    stated as an average, a claim about the season (a per-game value times games can refute a season
    total), and a quote of "not in evidence" are never guarded.

    A guarded claim keeps the checker's answer in `checker_verdict`, takes `verdict = "UNSUPPORTED"`
    and `guard = "per_game"`, and one log line names the count, so a triage can tell a machine
    downgrade from the checker's own UNSUPPORTED (triage §6.4).
    """
    guarded = []
    downgraded = 0
    for claim in claims or []:
        item = dict(claim)
        quote = str(item.get("evidence") or "")
        text = str(item.get("claim") or "")
        pairs = _per_game_values(quote) if per_game_only_quote(quote) else []
        if not pairs or str(item.get("verdict") or "").strip().upper() != "CONTRADICTED":
            guarded.append(item)
            continue
        if (_AVERAGE_LANGUAGE.search(text) or _SEASON_LANGUAGE.search(text)
                or not _QUOTE_NUMBER.search(text)):
            guarded.append(item)
            continue
        key, value = pairs[0]
        games = _games_played(evidence, key, value)
        line = _has_game_line(evidence, text, key[:-len("_per_game")])
        if games is not None and games > 1 and line is False:
            item["checker_verdict"] = str(item.get("verdict") or "").strip().upper()
            item["verdict"] = "UNSUPPORTED"
            item["guard"] = "per_game"
            downgraded += 1
        guarded.append(item)
    if downgraded:
        print(f"🛡️  [FACT GATE] per-game guard: {downgraded} contradicted claim(s) downgraded to "
              f"UNSUPPORTED (a season average cannot refute one game)")
    return guarded


def ask_checker(client, model: str, prompt: str, max_claims: int = MAX_CLAIMS,
                truncated: bool = False, per_game_keys: list | None = None) -> dict | None:
    """One checker call at temperature 0, low thinking and a thinking-inclusive output cap.

    `truncated` selects the rubric that makes a partial evidence window safe, and `per_game_keys`
    names the evidence's per-game average keys in the rule that they cannot refute one game. Returns
    the parsed answer, or None. Transport and SDK errors propagate; `check` swallows them (the CLI
    prints them).
    """
    # google.genai.types are the Go SDK's request-config types (D1: Go transport only).
    from google.genai import types

    config = types.GenerateContentConfig(
        system_instruction=build_rubric(max_claims, truncated, per_game_keys),
        temperature=0.0,
        max_output_tokens=MAX_OUTPUT_TOKENS)
    try:
        config.thinking_config = types.ThinkingConfig(thinking_level=THINKING_LEVEL)
    except Exception:
        pass
    response = client.models.generate_content(model=model, contents=prompt, config=config)
    return parse_answer(answer_text(response))


# Appended to the same prompt when the first answer did not parse. Short on purpose: the rubric and the
# schema are already in the conversation, so this only says "again, JSON only".
REPAIR_INSTRUCTION = ("Your last answer was not valid JSON. Reply with JSON only, in the schema above, "
                      "no prose.")


def judge(client, model: str, prompt: str, max_claims: int = MAX_CLAIMS,
          truncated: bool = False, per_game_keys: list | None = None) -> dict | None:
    """One checker call, and at most one retry when the answer does not parse or carries no claims.

    The retry re-sends the same prompt with `REPAIR_INSTRUCTION` appended and the same rubric, so a
    malformed answer costs one extra call, never a loop. Returns the parsed answer or None; transport
    and SDK errors propagate (`check` swallows them, the CLI prints them). `check` and
    `tools/article_factcheck.verify` both go through here, so production and an offline audit retry
    identically.
    """
    answer = ask_checker(client, model, prompt, max_claims, truncated=truncated,
                         per_game_keys=per_game_keys)
    if answer is not None and answer.get("claims"):
        return answer
    return ask_checker(client, model, f"{prompt}\n\n{REPAIR_INSTRUCTION}", max_claims,
                       truncated=truncated, per_game_keys=per_game_keys)


def _skipped(model: str) -> dict:
    """The shape a failed checker returns: gate open, nothing judged, no exception."""
    return {"ok": True, "skipped": SKIP_REASON, "claims": [],
            "counts": {"SUPPORTED": 0, "CONTRADICTED": 0, "UNSUPPORTED": 0}, "model": model}


def _claim_norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


def grounding_findings(text: str, evidence: str, strict_named=None, ledger_quotes=None,
                       ledger_only: bool = False) -> dict:
    """The deterministic groundedness analysis, never raising (fail-open like the checker)."""
    try:
        return groundedness.analyze(text, evidence, strict_named=strict_named, ledger_quotes=ledger_quotes,
                                    ledger_only=ledger_only)
    except Exception:
        return {"quotes": [], "issues": [], "summary": {}}


def merge_grounding_findings(claims: list, issues: list) -> tuple:
    """(merged claims, deterministic findings with a duplicate tagged ``already_claimed``).

    A deterministic finding is not appended twice when the checker already returned a CONTRADICTED
    claim carrying the same claim text or quote.
    """
    merged = list(claims or [])
    contradicted = [_claim_norm(c.get("claim")) for c in merged
                    if str(c.get("verdict") or "").strip().upper() == "CONTRADICTED"]
    added = []
    for issue in issues or []:
        if not isinstance(issue, dict):
            continue
        item = dict(issue)
        item["verdict"] = str(item.get("verdict") or "CONTRADICTED").strip().upper()
        cnorm = _claim_norm(item.get("claim"))
        quote = _claim_norm(item.get("quote"))
        dup = cnorm in contradicted
        if not dup and quote and any(quote in existing or existing in quote for existing in contradicted
                                     if existing):
            dup = True
        if dup:
            added.append({**item, "already_claimed": True})
            continue
        merged.append(item)
        added.append(item)
        if item["verdict"] == "CONTRADICTED":
            contradicted.append(cnorm)
    return merged, added


def check(text: str, evidence: str, model: str | None = None, client=None,
          grounding: bool = True, strict_named=None, session=None, ledger_quotes=None,
          ledger_only: bool = False, partial: bool = False) -> dict:
    """Judge `text` against `evidence`. Never raises: a checker outage is a skip, not a failure.

    `evidence` is the assignment text plus the tool results the writer received. `client=None`
    builds one for the resolved model (or reuses the one `session.client(resolved)` holds when a
    `CheckerSession` is passed — the check + re-check share one Go client/session); a caller may
    inject a client (tests, or a shared session). Deterministic groundedness checks (quote
    provenance, identity, records) run locally and merge into `claims`; their full provenance rides
    on the additive result fields `quote_provenance` and `grounding`. `ledger_quotes` (D54 canonical
    quote ledger rows) with `ledger_only=True` switches the deterministic quote check to ledger-only
    named quoting; leaving them unset preserves T-13 behaviour byte-for-byte.
    """
    resolved = resolve_model(model)
    try:
        if client is None:
            if session is not None:
                client = session.client(resolved)
            else:
                client, _error = client_for_model(resolved)
            if client is None:
                return _skipped(resolved)
        prompt, detail = render_prompt_detail(text, evidence, partial=partial)
        answer = judge(client, resolved, prompt, MAX_CLAIMS, truncated=detail["truncated"],
                       per_game_keys=per_game_keys(evidence))
        if not answer:
            return _skipped(resolved)
        claims = apply_per_game_guard(normalize_claims(answer, MAX_CLAIMS), evidence)
        analysis = (grounding_findings(text, evidence, strict_named=strict_named, ledger_quotes=ledger_quotes,
                                       ledger_only=ledger_only)
                    if grounding else {"quotes": [], "issues": [], "summary": {}})
        claims, added_findings = merge_grounding_findings(claims, analysis.get("issues") or [])
        counts = count_claims(claims)
        grounding_payload = {
            "issues": added_findings,
            "summary": analysis.get("summary") or {},
        }
        return {"claims": claims, "counts": counts,
                "ok": counts["CONTRADICTED"] == 0, "model": resolved,
                "truncated": detail["truncated"], "truncation": detail,
                "quote_provenance": analysis.get("quotes") or [],
                "grounding": grounding_payload}
    except Exception:
        return _skipped(resolved)


def rewrite_prompt(contradicted: list) -> str:
    """One correction message: each contradicted claim, its evidence, and no new claims allowed."""
    items = [c for c in (contradicted or []) if isinstance(c, dict)]
    flagged = [c for c in items if str(c.get("verdict", "")).upper() == "CONTRADICTED"]
    chosen = flagged or items
    if not chosen:
        return ""
    lines = ["The article contradicts the evidence its writer had. Correct or delete each claim "
             "below, using only the evidence quoted. Do not add any new claims and do not "
             "introduce a fact the evidence does not state.", ""]
    if any(str(c.get("category") or "") == "quote_provenance" for c in chosen):
        checks = {str(c.get("check") or "") for c in chosen}
        if "head_coach_quote" in checks or not (checks & {"named_quote_ledger"}):
            lines.append("For a head-coach quotation, replace it with words from his press conference "
                         "transcript or remove the quotation; never invent a head-coach quote.")
        if checks & {"named_quote_ledger"}:
            lines.append("For a named quotation, use a quote verbatim from the canonical quote ledger "
                         "(get_quotes / the quote_ledger brief block), or paraphrase and remove the quotation; "
                         "never invent a named quote.")
        lines.append("")
    for claim in chosen:
        quote = str(claim.get("evidence") or "").strip() or "not in evidence"
        line = f"- CLAIM: {str(claim.get('claim') or '').strip()} — EVIDENCE: {quote}"
        category = str(claim.get("category") or "").strip()
        if category:
            line += f" [{category}]"
        lines.append(line)
    lines += ["", "Rewrite the article now. Change only what these lines require; add no new claims."]
    return "\n".join(lines)


# An article's own title: a markdown level-1 heading at the start of a line. Every writer-produced
# ARTICLE opens with one (the dispatcher reads the headline back out of it), so a correction reply
# that opens with prose has that prose in front of the article, not in it.
H1_LINE = re.compile(r"^#\s+\S", re.MULTILINE)


def strip_rewrite_preamble(text: str, original: str = "") -> str:
    """The corrected article alone: a correction reply's conversational preface is not article text.

    The reply to `rewrite_prompt` is published in place of the article, so a reply that opens with a
    sentence about the fix ("The claim is correct in every particular except the first name ...
    Corrected article below, with only that line changed") would ship as the article's first
    paragraph. It did: article #4 of the 2026 week-2 slate, which the reading view renders as its
    lead paragraph (docs/reference/FACT_GATE_FLAG_TRIAGE_2026-11-13.md). A reply is cut only when
    the article it replaces also opened with a level-1 heading — that article's rewrite must open
    with its own title too — and only at the reply's first heading. A reply with no heading, one
    that already opens with it, or a rewrite of an article without a title line is returned
    untouched, so a shape this gate does not know is never altered.
    """
    reply = text or ""
    if not reply.strip():
        return reply
    first = H1_LINE.search(reply)
    if first is None:
        return reply                        # no title line to cut to: never guess at the boundary
    if not reply[:first.start()].strip():
        return reply                        # the reply already opens with the article's title
    if H1_LINE.search(original or "") is None:
        return reply                        # the replaced article had no title line: leave it alone
    return reply[first.start():]


# ---------------------------------------------------------------- D54 ledger-mode checker-down fallback
# M-5800 M1: when the LLM checker is unavailable/unparsable in D54 ledger-only mode, the deterministic
# ledger gate still runs (it must not skip behind a checker outage). Wrapped here so the existing check()
# signature/behavior in T-13 mode stays byte-identical.
_base_check = check


def _ledger_deterministic_check(text: str, evidence: str, resolved: str, grounding: bool = True,
                                strict_named=None, ledger_quotes=None, ledger_only: bool = False) -> dict:
    try:
        analysis = (grounding_findings(text, evidence, strict_named=strict_named, ledger_quotes=ledger_quotes,
                                       ledger_only=ledger_only)
                    if grounding else {"quotes": [], "issues": [], "summary": {}})
        claims, added_findings = merge_grounding_findings([], analysis.get("issues") or [])
        counts = count_claims(claims)
        return {"claims": claims, "counts": counts, "ok": counts["CONTRADICTED"] == 0, "model": resolved,
                "truncated": False, "truncation": {},
                "quote_provenance": analysis.get("quotes") or [],
                "grounding": {"issues": added_findings, "summary": analysis.get("summary") or {}},
                "checker_skipped": "no checker"}
    except Exception:
        return _skipped(resolved)


def check(text: str, evidence: str, model: str | None = None, client=None, grounding: bool = True,
          strict_named=None, session=None, ledger_quotes=None, ledger_only: bool = False,
          partial: bool = False) -> dict:
    """Judge `text` against `evidence`; in D54 ledger-only mode a checker outage falls back to the
    deterministic ledger gate instead of skipping (M-5800 M1). T-13 behavior is unchanged."""
    result = _base_check(text, evidence, model=model, client=client, grounding=grounding,
                         strict_named=strict_named, session=session, ledger_quotes=ledger_quotes,
                         ledger_only=ledger_only, partial=partial)
    if ledger_only and ledger_quotes is not None and result.get("skipped"):
        return _ledger_deterministic_check(text, evidence, result.get("model") or resolve_model(model),
                                           grounding=grounding, strict_named=strict_named,
                                           ledger_quotes=ledger_quotes, ledger_only=ledger_only)
    return result


check.__doc__ = _base_check.__doc__
