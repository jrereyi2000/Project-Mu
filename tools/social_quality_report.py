"""Agent Wire quality report (docs/done/AGENT_WIRE_VOICE_PLAN.md §2.6, §2.7 rule 6).

Measures one season of Agent Wire posts against the S5 baseline: repetition (distinct two-word openers and
within-week trigram overlap), how much of the week looks ahead, how number-heavy posts are, the kind mix and
posts per account, the real-tweet shape metrics (median words per archetype, posts without closing
punctuation, numbers per post), and how far apart the personas are (persona spread). Reads the database only;
never writes.

Season mode gates the plan's §2.6 targets — distinct two-word openers ≥ 85% for REACTION, forward-looking ≥ 30%
of the week, posts citing 3+ numbers ≤ 15%. A `--thresholds` file overrides any of them and can add
`min_distinct_openers: {OVERALL: …}` and `max_mean_trigram_overlap`. The archive baseline (the S5 check and the
per-gate comparison) needs its own source: `--archive-db DSN` for a separate read-only database, or
`--baseline-sample FILE` for a recorded set. A database run never reuses its own database as the archive; without
either flag the report says the baseline was not measured.

  python3 -m tools.social_quality_report --dsn "$DSN" --archive-db "$ARCHIVE_DSN" --season 2036
  python3 -m tools.social_quality_report --dsn "$DSN" --season 2036 --weeks 3-9 --json /tmp/report.json
  python3 -m tools.social_quality_report --dsn "$DSN" --season 2036 --thresholds docs/reference/p8_targets.json --require-pass
  python3 -m tools.social_quality_report --sample captures/social_sample_2036.json --baseline-sample captures/archive.json --season 2036

`--sample` takes a recorded posts JSON (a list of post dicts, or `{"posts": [...]}`), so a season is measurable
from a capture with no live database; the DSN path stays opt-in. `--require-pass` exits 1 when a gate with data
fails; an empty selection reads n/a (not a failure), prints why, and exits 0 (JR, 2026-11-19). The archive must be
an independent source: `--archive-db` naming the same database as `--dsn` (after normalising key order, whitespace,
quoting and the password) is refused rather than silently compared with itself (JR, 2026-11-19).

The S5 baseline was measured over the whole archive stored in `madden_2036` (both the 2035 and 2036 seasons):
2,467 posts, REACTION 553 posts with 317 distinct two-word openers, PLAYER 160/72, BEAT_INJURY 88/40. The
baseline check at the end of the report is therefore archive-wide; the per-kind table above it is the requested
season (and week range, when given).
"""
import argparse
import datetime
import json
import math
import os
import re
import statistics
import sys
import urllib.parse

CLOSING_PUNCTUATION = ".?!…"
FORWARD_KINDS = {"PICKS", "SEASON_CALL", "PREVIEW", "HOT_TAKE"}
FORWARD_WORDS = re.compile(r"\b(?:will|next\s+week|pick\w*|calling\s+it|predict\w*)", re.I)
NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
WORD = re.compile(r"[a-z0-9']+")
UNSAFE = re.compile(r"[^a-z0-9 ]")

# S5 (AGENT_WIRE_VOICE_PLAN §0, measured 2026-10-31 over the whole archive): kind -> (posts, distinct openers).
S5_BASELINE = {"REACTION": (553, 317), "PLAYER": (160, 72), "BEAT_INJURY": (88, 40)}

# The plan's §2.6 targets (estimates JR confirms after the first run). A --thresholds file overrides these;
# min_distinct_openers also takes a kind map, `OVERALL` being every post in scope.
TARGETS = {"min_distinct_openers": {"REACTION": 0.85},
           "min_forward_share": 0.30,
           "max_share_3plus_numbers": 0.15}
EXTRA_THRESHOLD_KEYS = ("max_mean_trigram_overlap",)

# Why a report can have no S5 baseline: the comparison set needs a source of its own, never the target database.
BASELINE_UNAVAILABLE = ("no independent archive set, so the S5 checks have nothing to compare against; pass "
                        "--archive-db DSN (a separate read-only database) or --baseline-sample FILE with --sample")

# An empty selection is a scope with nothing in it, not a short gate: every gate reads n/a and --require-pass passes.
EMPTY_SELECTION_REASON = "the selection holds no posts; an empty selection is not a failure"


class SchemaMissing(Exception):
    """The Agent Wire columns or the news_feed table are not in this database."""


# ---------------------------------------------------------------------------------------------------- metric ---
def two_word_opener(text: str) -> str:
    """The first two words of a post, normalised the way the S5 baseline counted them.

    Lowercase; drop punctuation and apostrophes ("can't" -> "cant"); collapse every digit run to "#" so scores
    and records ("up 14", "up 20") share an opener; take the first two tokens."""
    t = UNSAFE.sub("", (text or "").lower())
    t = re.sub(r"\d+", "#", t)
    return " ".join(t.split()[:2])


def word_count(text: str) -> int:
    return len(WORD.findall((text or "").lower()))


def number_count(text: str) -> int:
    """Numeric tokens in a post (scores, records, stats, ranks; decimals count once)."""
    return len(NUMBER.findall(text or ""))


def has_closing_punctuation(text: str) -> bool:
    """True when the post ends with . ? ! or … (surrounding whitespace and closing quotes ignored)."""
    t = (text or "").strip().rstrip("\"'”’)]}")
    return bool(t) and t[-1] in CLOSING_PUNCTUATION


def is_forward_looking(post: dict) -> bool:
    """PICKS, SEASON_CALL, PREVIEW and HOT_TAKE always look ahead; any other post does when its text does."""
    if (post.get("kind") or post.get("post_kind")) in FORWARD_KINDS:
        return True
    return bool(FORWARD_WORDS.search(post.get("content") or post.get("text") or ""))


def _trigrams(text: str) -> set:
    words = WORD.findall((text or "").lower())
    if len(words) >= 3:
        return {tuple(words[i:i + 3]) for i in range(len(words) - 2)}
    return {tuple(words)} if words else set()


def trigram_overlap(a: str, b: str) -> float:
    """Word-trigram Jaccard between two posts (0 when either has no words)."""
    ga, gb = _trigrams(a), _trigrams(b)
    return len(ga & gb) / len(ga | gb) if ga and gb else 0.0


def mean_pairwise_overlap(posts: list):
    """Mean trigram Jaccard over every pair of posts published in the same week; None when no week has a pair."""
    weeks = {}
    for p in posts:
        weeks.setdefault((p.get("season"), p.get("week")), []).append(p.get("content") or p.get("text") or "")
    values = []
    for texts in weeks.values():
        for i in range(len(texts)):
            for j in range(i + 1, len(texts)):
                values.append(trigram_overlap(texts[i], texts[j]))
    return round(statistics.mean(values), 4) if values else None


def _kind(post: dict) -> str:
    return post.get("kind") or post.get("post_kind") or "UNKNOWN"


def metrics(posts: list) -> dict:
    """Every scalar metric for a list of posts."""
    n = len(posts)
    openers = [two_word_opener(p.get("content") or p.get("text") or "") for p in posts]
    words = [word_count(p.get("content") or p.get("text") or "") for p in posts]
    numbers = [number_count(p.get("content") or p.get("text") or "") for p in posts]
    forward = sum(1 for p in posts if is_forward_looking(p))
    three = sum(1 for c in numbers if c >= 3)
    no_end = sum(1 for p in posts if not has_closing_punctuation(p.get("content") or p.get("text") or ""))
    return {
        "posts": n,
        "distinct_openers": len(set(openers)),
        "opener_ratio": round(len(set(openers)) / n, 4) if n else 0.0,
        "forward_looking": forward,
        "forward_share": round(forward / n, 4) if n else 0.0,
        "posts_3plus_numbers": three,
        "share_3plus_numbers": round(three / n, 4) if n else 0.0,
        "numbers_per_post_mean": round(statistics.mean(numbers), 3) if n else 0.0,
        "words_per_post_median": statistics.median(words) if words else 0,
        "no_closing_punctuation_share": round(no_end / n, 4) if n else 0.0,
    }


def summarize(posts: list) -> dict:
    """Overall metrics plus the within-week trigram overlap."""
    out = metrics(posts)
    out["mean_trigram_overlap"] = mean_pairwise_overlap(posts)
    return out


def kind_mix(posts: list) -> dict:
    counts = {}
    for p in posts:
        counts[_kind(p)] = counts.get(_kind(p), 0) + 1
    total = len(posts)
    return {k: {"posts": v, "share": round(v / total, 4) if total else 0.0}
            for k, v in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))}


def account_counts(posts: list, top: int = 15) -> dict:
    counts = {}
    for p in posts:
        agent = p.get("agent_id")
        if agent:
            counts[agent] = counts.get(agent, 0) + 1
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return {
        "distinct_accounts": len(counts),
        "posts_per_account_mean": round(len([p for p in posts if p.get("agent_id")]) / len(counts), 3) if counts else 0.0,
        "top": [[a, n] for a, n in ranked[:top]],
    }


def archetype_metrics(posts: list) -> dict:
    """§2.7 rule 6: median words per archetype plus the shape metrics next to each archetype."""
    groups = {}
    for p in posts:
        groups.setdefault(p.get("persona") or "UNKNOWN", []).append(p)
    out = {}
    for name, group in sorted(groups.items()):
        m = metrics(group)
        out[name] = {"posts": m["posts"], "words_per_post_median": m["words_per_post_median"],
                     "numbers_per_post_mean": m["numbers_per_post_mean"],
                     "no_closing_punctuation_share": m["no_closing_punctuation_share"]}
    return out


def by_week(posts: list) -> dict:
    groups = {}
    for p in posts:
        groups.setdefault(f"{p.get('season')}:{p.get('week')}", []).append(p)
    return {key: {"posts": len(group), "distinct_openers": metrics(group)["distinct_openers"],
                  "opener_ratio": metrics(group)["opener_ratio"],
                  "mean_trigram_overlap": mean_pairwise_overlap(group)}
            for key, group in sorted(groups.items())}


# ------------------------------------------------------------------------------------- persona spread ---
def _spread(values: list):
    """min / p25 / median / p75 / max of a small list (None when it is empty)."""
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return None

    def at(q):
        pos = (len(vals) - 1) * q
        lo, hi = math.floor(pos), math.ceil(pos)
        return round(vals[lo] + (vals[hi] - vals[lo]) * (pos - lo), 4)

    return {"min": round(vals[0], 4), "p25": at(0.25), "median": round(statistics.median(vals), 4),
            "p75": at(0.75), "max": round(vals[-1], 4), "n": len(vals)}


def persona_spread(posts: list, min_posts: int = 3) -> dict:
    """How each persona reads, and how far apart the personas are.

    Per persona: posts, distinct openers and opener ratio, forward share, 3+ number share, median words. The
    spread across personas' opener ratios is taken over the personas with at least `min_posts` posts (all of them
    when none reaches that), so one two-post persona cannot read as the whole room. `thin_personas` names the
    personas below the line."""
    groups = {}
    for p in posts:
        groups.setdefault(p.get("persona") or "UNKNOWN", []).append(p)
    rows = {}
    for name, group in sorted(groups.items()):
        m = metrics(group)
        rows[name] = {"posts": m["posts"], "distinct_openers": m["distinct_openers"],
                      "opener_ratio": m["opener_ratio"], "forward_share": m["forward_share"],
                      "share_3plus_numbers": m["share_3plus_numbers"],
                      "words_per_post_median": m["words_per_post_median"]}
    thick = [r["opener_ratio"] for r in rows.values() if r["posts"] >= min_posts]
    if not thick:
        thick = [r["opener_ratio"] for r in rows.values()]
    return {"min_posts": min_posts, "personas": rows,
            "opener_ratio": _spread(thick),
            "posts": _spread([r["posts"] for r in rows.values()]),
            "thin_personas": sorted(n for n, r in rows.items() if r["posts"] < min_posts)}


# ----------------------------------------------------------------------------------------- gates ---
def _rate(name: str, value) -> float:
    try:
        rate = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a number between 0 and 1, not {value!r}") from None
    if not 0 <= rate <= 1:
        raise ValueError(f"{name} must be between 0 and 1, not {rate}")
    return rate


def load_thresholds(path: str = None) -> dict:
    """The plan's §2.6 targets, with a thresholds file's keys merged over them.

    File shape (every key optional; the ones given override the plan's):
      {"min_distinct_openers": {"REACTION": 0.85, "OVERALL": 0.75},
       "min_forward_share": 0.30, "max_share_3plus_numbers": 0.15,
       "max_mean_trigram_overlap": 0.12}
    A bare number for `min_distinct_openers` is the OVERALL gate."""
    thresholds = {"min_distinct_openers": dict(TARGETS["min_distinct_openers"]),
                  "min_forward_share": TARGETS["min_forward_share"],
                  "max_share_3plus_numbers": TARGETS["max_share_3plus_numbers"]}
    if not path:
        return thresholds
    with open(path) as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError(f"{path}: thresholds must be a JSON object")
    known = set(TARGETS) | set(EXTRA_THRESHOLD_KEYS)
    unknown = sorted(set(data) - known)
    if unknown:
        raise ValueError(f"{path}: unknown threshold key(s) {', '.join(unknown)}; known: {', '.join(sorted(known))}")
    for key, value in data.items():
        if key == "min_distinct_openers":
            if isinstance(value, dict):
                for kind, rate in value.items():
                    thresholds[key][str(kind).upper()] = _rate(f"min_distinct_openers.{kind}", rate)
            else:
                thresholds[key]["OVERALL"] = _rate(key, value)
        else:
            thresholds[key] = _rate(key, value)
    return thresholds


def _gate(name: str, comparator: str, target: float, value, count=None, posts=None, unit: str = "share") -> dict:
    """One pass/fail row. `posts` 0 means the scope is empty, which reads n/a rather than a failure."""
    passed = None
    needed = None
    if posts:
        passed = value >= target if comparator == ">=" else value <= target
        needed = math.ceil(target * posts - 1e-9) if comparator == ">=" else math.floor(target * posts + 1e-9)
    return {"gate": name, "comparator": comparator, "target": target, "value": value, "count": count,
            "posts": posts, "needed": needed, "unit": unit, "passed": passed}


def gates(posts: list, thresholds: dict) -> list:
    """Apply the §2.6 targets (and any extra gate in `thresholds`) to a season's posts."""
    by_kind = _by_kind(posts)
    out = []
    for kind, target in thresholds.get("min_distinct_openers", {}).items():
        group = posts if kind == "OVERALL" else by_kind.get(kind, [])
        m = metrics(group)
        out.append(_gate(f"distinct two-word openers, {kind}", ">=", target, m["opener_ratio"],
                         m["distinct_openers"], m["posts"]))
    overall = metrics(posts)
    out.append(_gate("forward-looking share", ">=", thresholds["min_forward_share"], overall["forward_share"],
                     overall["forward_looking"], overall["posts"]))
    out.append(_gate("posts citing 3+ numbers", "<=", thresholds["max_share_3plus_numbers"],
                     overall["share_3plus_numbers"], overall["posts_3plus_numbers"], overall["posts"]))
    if "max_mean_trigram_overlap" in thresholds:
        overlap = mean_pairwise_overlap(posts)
        out.append(_gate("mean pairwise trigram overlap (within a week)", "<=",
                         thresholds["max_mean_trigram_overlap"], overlap, None,
                         len(posts) if overlap is not None else 0, unit="value"))
    return out


def passes_all(gates_: list):
    """True when every gate with data passed, False when one failed, None when no gate has data."""
    with_data = [g for g in gates_ if g["passed"] is not None]
    if not with_data:
        return None
    return all(g["passed"] for g in with_data)


def compare_to_archive(gates_: list, archive_posts: list, thresholds: dict) -> list:
    """Each gate's season value next to the same gate on the archive (the comparison set)."""
    archive_gates = {g["gate"]: g for g in gates(archive_posts, thresholds)}
    out = []
    for gate in gates_:
        other = archive_gates.get(gate["gate"], {})
        season_value, archive_value = gate["value"], other.get("value")
        delta = round(season_value - archive_value, 4) if season_value is not None and archive_value is not None else None
        out.append({"gate": gate["gate"], "season": season_value, "archive": archive_value, "delta": delta})
    return out


# ---------------------------------------------------------------------------------------- sources ---
def _dsn_parts(dsn: str) -> dict:
    """The dbname/host of a libpq DSN or a postgres URL. The password is never read out."""
    text = (dsn or "").strip()
    if not text:
        return {}
    if "://" in text:
        parts = urllib.parse.urlsplit(text)
        try:
            port = str(parts.port or "")
        except ValueError:                              # a malformed port is not an identity
            port = ""
        return {"host": parts.hostname or "", "port": port,
                "dbname": parts.path.lstrip("/").split("?", 1)[0]}
    out = {}
    for match in re.finditer(r"(\w+)\s*=\s*(?:'((?:[^'\\]|\\.)*)'|([^\s]*))", text):
        out[match.group(1).lower()] = match.group(2) if match.group(2) is not None else match.group(3)
    return out


def safe_source(dsn: str) -> str:
    """A source identifier safe to print and to write to JSON: `dbname@host`, never the password or the DSN.

    The audit found the report copying a whole DSN (password included) into `db` and `source`. A source is
    identified by its database and host only; an unparseable DSN reads as `(database)`, never echoed back."""
    if not (dsn or "").strip():
        return ""
    parts = _dsn_parts(dsn)
    dbname, host = parts.get("dbname") or "", parts.get("host") or ""
    if not dbname and not host:
        return "(database)"
    return f"{dbname or '?'}@{host or 'localhost'}"


def same_database(one: str, other: str) -> bool:
    """True when two DSNs name the same database on the same server, so one cannot be the other's archive.

    M-2058 N4: `--archive-db` equal to `--dsn` restored the silent self-comparison the HIGH fixed. A database's
    identity is its dbname, host and port: key order, whitespace, quoting, the user and the password are not part
    of it, and a `postgres://` URL naming the same db matches its key=value form. An unparseable DSN (no dbname)
    is compared as written, and an empty one names nothing."""
    left, right = (one or "").strip(), (other or "").strip()
    if not left or not right:
        return False
    a, b = _dsn_parts(left), _dsn_parts(right)
    db_a, db_b = (a.get("dbname") or "").strip(), (b.get("dbname") or "").strip()
    if not db_a or not db_b:
        return left == right
    host = lambda parts: ((parts.get("host") or "").strip().lower() or "localhost")
    port = lambda parts: str(parts.get("port") or "").strip()
    return db_a == db_b and host(a) == host(b) and port(a) == port(b)



def load_sample(path: str) -> list:
    """A recorded posts JSON (a list, or `{"posts": [...]}`) as the report's post dicts, with no database."""
    with open(path) as f:
        data = json.load(f)
    if isinstance(data, dict):
        data = data.get("posts", [])
    if not isinstance(data, list):
        raise ValueError(f"{path}: a sample is a JSON list of posts or {{\"posts\": [...]}}")
    posts = [p for p in data if isinstance(p, dict)]
    if not posts:
        raise ValueError(f"{path}: the sample holds no posts")
    return posts


def scope_posts(posts: list, season: int = None, weeks=None) -> list:
    """The requested season and week range, for a recorded sample (a database read filters in SQL)."""
    return [p for p in posts
            if (season is None or p.get("season") == season)
            and (not weeks or weeks[0] <= (p.get("week") if p.get("week") is not None else 0) <= weeks[1])]


def build_report(posts: list, archive_posts: list = None, db: str = None, season: int = None,
                 weeks=None, thresholds: dict = None, source: str = None, archive_source: str = None) -> dict:
    """The full JSON report: the requested scope, the gates, the persona spread, and the S5 baseline check.

    The baseline is only measured when `archive_posts` is an independent comparison set; with None the report says
    so explicitly (`baseline.available` false plus a `why`), with no checks and no comparison to fake up."""
    thresholds = thresholds or load_thresholds()
    report = {
        "generated": datetime.datetime.now().isoformat(timespec="seconds"),
        "db": db,
        "source": source or db,
        "season": season,
        "weeks": f"{weeks[0]}-{weeks[1]}" if weeks else None,
        "posts": len(posts),
        "overall": summarize(posts),
        "by_kind": {kind: summarize(group) for kind, group in _by_kind(posts).items()},
        "kind_mix": kind_mix(posts),
        "accounts": account_counts(posts),
        "by_archetype": archetype_metrics(posts),
        "persona_spread": persona_spread(posts),
        "by_week": by_week(posts),
        "targets": thresholds,
        "gates": gates(posts, thresholds),
        "passed": None,
        "empty_selection": not posts,
    }
    report["passed"] = passes_all(report["gates"])
    if archive_posts is not None:
        archive = summarize(archive_posts)
        archive_by_kind = {kind: summarize(group) for kind, group in _by_kind(archive_posts).items()}
        checks = {}
        for kind, (expected_posts, expected_openers) in S5_BASELINE.items():
            got = archive_by_kind.get(kind, {})
            checks[kind] = {"posts": got.get("posts", 0), "openers": got.get("distinct_openers", 0),
                            "expected_posts": expected_posts, "expected_openers": expected_openers,
                            "match": got.get("posts", 0) == expected_posts and
                                     got.get("distinct_openers", 0) == expected_openers}
        report["baseline"] = {"available": True, "source": archive_source,
                              "posts": archive["posts"], "overall": archive,
                              "by_kind": archive_by_kind, "checks": checks}
        report["comparison"] = compare_to_archive(report["gates"], archive_posts, thresholds)
    else:
        report["baseline"] = {"available": False, "why": BASELINE_UNAVAILABLE}
    return report


def _by_kind(posts: list) -> dict:
    groups = {}
    for p in posts:
        groups.setdefault(_kind(p), []).append(p)
    return groups


# ------------------------------------------------------------------------------------------------ database ---
def _is_schema_error(exc: Exception) -> bool:
    name = type(exc).__name__
    if name in ("UndefinedTable", "UndefinedColumn"):
        return True
    msg = str(exc).lower()
    return ("does not exist" in msg or "undefined" in msg) and ("relation" in msg or "column" in msg or "news_feed" in msg)


def load_posts(conn, season: int = None, weeks=None) -> list:
    """Agent Wire posts for a scope (all seasons when season is None), as dicts.

    Raises SchemaMissing when news_feed or one of the Agent Wire columns is absent, so the caller can print a
    readable message instead of a traceback."""
    where = ["content_type = 'TWEET'", "slot LIKE %s"]
    params = ["Agent Wire%"]
    if season is not None:
        where.append("season = %s")
        params.append(season)
    if weeks:
        where.append("week BETWEEN %s AND %s")
        params.extend([weeks[0], weeks[1]])
    sql = ("SELECT season, week, post_kind, content, persona, agent_id FROM news_feed WHERE "
           + " AND ".join(where) + " ORDER BY season, week, id")
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            columns = [d.name for d in cur.description]
            return [{c: v for c, v in zip(columns, row)} for row in cur.fetchall()]
    except Exception as exc:                      # noqa: BLE001 - classified, not swallowed
        if isinstance(exc, SchemaMissing) or _is_schema_error(exc):
            raise SchemaMissing(str(exc)) from exc
        raise


def parse_weeks(value: str):
    """'3-9' -> (3, 9); '7' -> (7, 7); None -> None."""
    if not value:
        return None
    parts = str(value).replace(",", "-").split("-")
    if len(parts) == 1 and parts[0].strip():
        week = int(parts[0])
        return week, week
    if len(parts) == 2 and all(p.strip() for p in parts):
        start, end = int(parts[0]), int(parts[1])
        if start > end:
            raise ValueError("week range must be low-high")
        return start, end
    raise ValueError("weeks must look like 3-9 or 7")


# -------------------------------------------------------------------------------------------------- printing ---
def _pct(value) -> str:
    return f"{value * 100:.1f}%" if value is not None else "-"


def print_report(report: dict, out=None):
    out = out or sys.stdout
    season = report["season"] if report.get("season") is not None else "all"
    print(f"Agent Wire quality report — season {season}"
          f"{' weeks ' + report['weeks'] if report.get('weeks') else ''}, {report['posts']} posts", file=out)
    if report.get("missing"):
        print(f"cannot read news_feed: {report['missing']}", file=out)
        print("news_feed needs content_type, slot, post_kind, content, persona and agent_id.", file=out)
    print(file=out)
    header = f"{'kind':<14}{'posts':>7}{'openers':>9}{'open%':>8}{'fwd%':>7}{'3+num%':>8}{'words':>7}{'no-end%':>9}"
    print(header, file=out)
    for kind, m in report.get("by_kind", {}).items():
        print(f"{kind:<14}{m['posts']:>7}{m['distinct_openers']:>9}{_pct(m['opener_ratio']):>8}"
              f"{_pct(m['forward_share']):>7}{_pct(m['share_3plus_numbers']):>8}"
              f"{m['words_per_post_median']:>7.0f}{_pct(m['no_closing_punctuation_share']):>9}", file=out)
    overall = report.get("overall", {})
    if overall:
        print(f"{'OVERALL':<14}{overall['posts']:>7}{overall['distinct_openers']:>9}"
              f"{_pct(overall['opener_ratio']):>8}{_pct(overall['forward_share']):>7}"
              f"{_pct(overall['share_3plus_numbers']):>8}{overall['words_per_post_median']:>7.0f}"
              f"{_pct(overall['no_closing_punctuation_share']):>9}", file=out)
    if overall:
        overlap = overall.get("mean_trigram_overlap")
        print(f"\nmean pairwise trigram overlap within a week: {overlap:.3f}" if overlap is not None
              else "\nmean pairwise trigram overlap within a week: n/a", file=out)
        print(f"numbers per post (mean): {overall['numbers_per_post_mean']:.2f}", file=out)
    mix = report.get("kind_mix", {})
    if mix:
        print("\nkind mix: " + ", ".join(f"{k} {v['posts']} ({_pct(v['share'])})" for k, v in mix.items()), file=out)
    acc = report.get("accounts", {})
    if acc:
        top = ", ".join(f"{a} {n}" for a, n in acc.get("top", [])[:5])
        print(f"posts per account: {acc['distinct_accounts']} accounts, {acc['posts_per_account_mean']:.1f} each; "
              f"most: {top}", file=out)
    arch = report.get("by_archetype", {})
    if arch:
        print("median words by archetype: " + ", ".join(
            f"{k} {v['words_per_post_median']:.0f}" for k, v in sorted(arch.items())), file=out)
    spread = report.get("persona_spread")
    if spread and spread.get("personas"):
        line = f"persona spread: {len(spread['personas'])} personas"
        band = spread.get("opener_ratio")
        if band:
            line += (f", opener ratio {_pct(band['min'])}–{_pct(band['max'])} "
                     f"(median {_pct(band['median'])}, {band['n']} with {spread['min_posts']}+ posts)")
        if spread.get("thin_personas"):
            line += f"; under {spread['min_posts']} posts: {', '.join(spread['thin_personas'][:6])}"
        print(line, file=out)
    print_gates(report, out)
    baseline = report.get("baseline") or {}
    if baseline.get("available"):
        source = baseline.get("source") or "the comparison set"
        print("\nnote: S5 counted the whole archive; the table above is the requested season only.", file=out)
        print(f"\nS5 baseline (comparison set: {source}; {baseline['posts']} posts, measured 2026-10-31):", file=out)
        for kind, c in baseline["checks"].items():
            status = "PASS" if c["match"] else "FAIL"
            print(f"  {kind:<13} {c['posts']} posts / {c['openers']} distinct two-word openers "
                  f"(expected {c['expected_posts']}/{c['expected_openers']})  {status}", file=out)
    elif baseline:
        print(f"\nS5 baseline was not measured: {baseline.get('why', 'no archive source')}.", file=out)


def print_gates(report: dict, out=None):
    """The §2.6 target table, with the archive's value next to each gate when there is one."""
    out = out or sys.stdout
    gates_ = report.get("gates") or []
    if not gates_:
        return
    comparison = {c["gate"]: c for c in report.get("comparison") or []}
    print("\ngates (AGENT_WIRE_VOICE_PLAN §2.6; estimates for JR to confirm):", file=out)
    for gate in gates_:
        target = (f"{gate['comparator']} {_pct(gate['target'])}" if gate["unit"] == "share"
                  else f"{gate['comparator']} {gate['target']:.3f}")
        if gate["posts"]:
            if gate["unit"] == "share":
                got = f"{gate['count']}/{gate['posts']} = {_pct(gate['value'])}"
                if gate["needed"] is not None:
                    got += f" (needs {gate['needed']}/{gate['posts']})"
            else:
                got = f"{gate['value']:.3f}"
        else:
            got = "no posts"
        status = "PASS" if gate["passed"] else "FAIL" if gate["passed"] is False else "n/a"
        line = f"  {gate['gate']:<46}{target:>12}   {got:<34}{status}"
        other = comparison.get(gate["gate"])
        if other and other["archive"] is not None:
            archive = _pct(other["archive"]) if gate["unit"] == "share" else f"{other['archive']:.3f}"
            line += f"  (archive {archive})"
        print(line, file=out)
    if report.get("passed") is not None:
        print(f"  overall: {'PASS' if report.get('passed') else 'FAIL — at least one gate is short'}", file=out)
    else:
        print(f"  overall: n/a — no gate has data{_na_reason(report)}", file=out)


def _na_reason(report: dict) -> str:
    """The `n/a` line's reason: an empty selection passes --require-pass and says why (JR, 2026-11-19)."""
    return f" ({EMPTY_SELECTION_REASON})" if report.get("empty_selection") else ""



def _read_only(conn):
    """Make every statement on this connection read-only.

    Autocommit plus a session-level `default_transaction_read_only` keeps each query in its own read-only
    transaction: a missing table never aborts the rest of the report."""
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("SET default_transaction_read_only = on")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Measure Agent Wire post repetition, mix and shape, and gate the "
                                             "AGENT_WIRE_VOICE_PLAN §2.6 targets (read-only).")
    ap.add_argument("--db", "--dsn", dest="db",
                    help="Postgres DSN, read-only (e.g. 'host=localhost dbname=madden_2036 user=postgres password=postgres')")
    ap.add_argument("--sample", help="recorded posts JSON (a list, or {\"posts\": [...]}) instead of a database")
    ap.add_argument("--archive-db", metavar="DSN",
                    help="a separate, read-only Postgres database holding the archive used as the S5 comparison set")
    ap.add_argument("--baseline-sample", help="recorded posts JSON for the comparison set (archive) instead of the database's")
    ap.add_argument("--season", type=int, help="season to report (default: every season in the source)")
    ap.add_argument("--weeks", help="week range to report, e.g. 3-9 or 7")
    ap.add_argument("--thresholds", help="JSON gate file (default: the plan's §2.6 targets)")
    ap.add_argument("--require-pass", action="store_true",
                    help="exit 1 when a gate with data fails (a gate with no posts reads n/a and does not fail)")
    ap.add_argument("--json", help="write the full report to this JSON file")
    args = ap.parse_args(argv)

    if not args.db and not args.sample:
        ap.error("give --db/--dsn for a read-only database read, or --sample for a recorded posts JSON")
    if args.db and args.sample:
        ap.error("give either --db/--dsn or --sample, not both")
    if args.archive_db and args.sample:
        ap.error("--archive-db goes with --db/--dsn; a sample run takes --baseline-sample")
    if args.baseline_sample and not args.sample:
        ap.error("--baseline-sample goes with --sample; a database run takes --archive-db for its comparison set")
    if args.db and args.archive_db and same_database(args.db, args.archive_db):
        ap.error(f"--archive-db names the same database as --db/--dsn ({safe_source(args.db)}); the S5 comparison "
                 f"set has to be an independent source, so one database cannot be both the target and its own "
                 f"archive (JR, 2026-11-19)")
    try:
        weeks = parse_weeks(args.weeks)
        thresholds = load_thresholds(args.thresholds)
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        ap.error(str(exc))

    if args.sample:
        try:
            all_posts = load_sample(args.sample)
            archive = load_sample(args.baseline_sample) if args.baseline_sample else None
        except (ValueError, OSError, json.JSONDecodeError) as exc:
            ap.error(str(exc))
        posts = scope_posts(all_posts, args.season, weeks)
        report = build_report(posts, archive, db=None, season=args.season, weeks=weeks, thresholds=thresholds,
                              source=args.sample,
                              archive_source=args.baseline_sample if archive is not None else None)
        print_report(report)
        if args.json:
            _write_json(args.json, report)
        return 1 if args.require_pass and report["passed"] is False else 0

    import psycopg

    ident = safe_source(args.db)
    conn = psycopg.connect(args.db)
    try:
        _read_only(conn)
        posts = load_posts(conn, args.season, weeks)
    except SchemaMissing as exc:
        report = {"generated": datetime.datetime.now().isoformat(timespec="seconds"), "db": ident,
                  "source": ident, "season": args.season, "weeks": None, "posts": 0, "missing": str(exc),
                  "overall": {}, "by_kind": {}, "kind_mix": {}, "accounts": {}, "by_archetype": {},
                  "persona_spread": {}, "by_week": {}, "targets": thresholds, "gates": [], "passed": None,
                  "baseline": {"available": False,
                               "why": "the target database's news_feed could not be read, so there was no "
                                      "archive to measure either"}}
        print_report(report)
        if args.json:
            _write_json(args.json, report)
        return 0
    finally:
        conn.close()

    # The archive is an independent source, never this run's own database read a second time.
    archive, archive_source, archive_why = None, None, None
    if args.archive_db:
        archive_source = safe_source(args.archive_db)
        archive_conn = None
        try:
            archive_conn = psycopg.connect(args.archive_db)
        except Exception as exc:                       # noqa: BLE001 - reported, never a traceback with the DSN
            archive_why = f"archive database {archive_source} could not be opened ({type(exc).__name__})"
        if archive_conn is not None:
            try:
                _read_only(archive_conn)
                archive = load_posts(archive_conn, None, None)
            except SchemaMissing as exc:
                archive_why = f"archive database {archive_source} has no news_feed table ({exc})"
            finally:
                archive_conn.close()
        if archive is None:
            archive_source = None

    report = build_report(posts, archive, db=ident, season=args.season, weeks=weeks, thresholds=thresholds,
                          source=ident, archive_source=archive_source)
    if archive_why:
        report["baseline"]["why"] = archive_why
    print_report(report)
    if args.json:
        _write_json(args.json, report)
    return 1 if args.require_pass and report["passed"] is False else 0


def _write_json(path: str, report: dict):
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    with open(path, "w") as f:
        json.dump(report, f, indent=1, ensure_ascii=False, default=str)
    print(f"JSON: {path}")


if __name__ == "__main__":
    sys.exit(main())
