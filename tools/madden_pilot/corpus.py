"""Offline corpus miner for the Madden pilot (PILOT_SPEED_AND_UNKNOWNS_PLAN section 2.7).

Reads the saved runs under `data/pilot_runs` and answers the three questions the plan's speed and
unknown-screen work needs. It reads files only: no PC, no key, no database, and it never imports
`tools.madden_pilot.win`, so it runs under the test guard like any other offline tool.

    python3 -m tools.madden_pilot.corpus unknowns [--runs DIR] [--out DIR] [--since DATE]
    python3 -m tools.madden_pilot.corpus edges    [--runs DIR] [--out DIR] [--since DATE]
    python3 -m tools.madden_pilot.corpus timing   [--runs DIR] [--out DIR] [--since DATE]

**`unknowns`** reads every `steps/*_UNKNOWN.json`, normalises its OCR to a token set
(`screens.norm`, words of three or more characters, digits-only tokens dropped) and groups the
frames greedily by Jaccard overlap at 0.6 or more. A frame joins the first group whose **first
frame** it overlaps that much, so a group cannot drift by chaining one loose frame at a time; two
frames with no tokens at all (a blank capture) are identical and share a group. Each group reports
its count, the runs it came from, its most common tokens, two example PNG paths, the
`catalog["unknowns"]` signature it already matches (`screens.unknown_signature`) and the best
`screens.nearest_screens` entry. Groups are sorted biggest first, and groups already covered by a
signature are listed last: those are named, not candidates. This is a **candidate list**, never a
catalog edit — a new screen still goes through `MADDEN_PILOT.md` section 7 with a person or a
spike confirming it (plan section 1).

**`edges`** pairs consecutive step files whose screens differ and reports the transition time per
`(from, to)`: p50/p90/p99 and n, from step-file mtimes, and again from the step JSON `t` field when
both steps carry one (a plan-wave-2 run; a pre-`t` run is reported on mtimes alone, never failed).
A gap of `MAX_GAP_S` or more is not a look gap — the run sat idle, or the clock jumped — and is
counted apart rather than reported as a hop. The plan only reports these numbers; whether `goto`
adopts per-hop budgets is a follow-up decision (plan section 8 Q2).

**`timing`** is the before/after baseline for the acceptance check: per run the median and p90 gap
between looks and the UNKNOWN share, and the same aggregate over the corpus — the median look gap
(S2's 2.2 s baseline) beside the per-run median and p90 distributions — plus a p50/p90/mean
breakdown of every `timing_ms` key a step carries (`capture`, `ocr`, `save`, `classify`). Run it
before and after a speed change on the same runs.

`--since` takes a date (`2026-11-20`) or a run dir name, compared the same way
`tools.madden_failures.py --since` compares it. From a worktree the run dirs are not there (they
are git-ignored and live in the main checkout), so point at them:
`--runs /home/jrereyi/Project-Mu/data/pilot_runs`. The output defaults to `data/pilot_corpus`,
which is git-ignored with `data/`.

A `--dry-run` session never looks at the screen: it writes every step JSON in one burst, so its
step files carry no look gap (their mtimes are milliseconds apart) and its UNKNOWN frames are
synthetic. Those runs are **skipped by default** and counted in every report; `--include-dry-runs`
mines them too.

Stdlib only.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from tools.madden_pilot import screens

DEFAULT_RUNS = os.path.join("data", "pilot_runs")
DEFAULT_OUT = os.path.join("data", "pilot_corpus")

# Two frames are the same candidate screen when their token sets overlap this much (plan 2.7).
JACCARD = 0.6
# How many tokens, example PNGs and nearest screens a group report keeps.
TOP_TOKENS = 8
EXAMPLE_PNGS = 2
# A longer wait between two looks is not a look gap: the run sat idle or the clock jumped.
MAX_GAP_S = 600.0
UNKNOWN = "UNKNOWN"
# A `--dry-run` session writes its steps in one burst without looking at the screen (its run dir
# is `<timestamp>_<job>_dry-run`), so its files carry no look gap and its UNKNOWN frames are
# synthetic. Skipped unless `--include-dry-runs` asks for them.
DRY_RUN_SUFFIX = "_dry-run"
PERCENTILES = (0.5, 0.9, 0.99)


# --------------------------------------------------------------------------------------
# Percentiles
# --------------------------------------------------------------------------------------
def percentile(values: Sequence[float], p: float) -> Optional[float]:
    """Linear-interpolated percentile of `values` (`p` in 0..1), or None when there are none.

    The same convention for every number the miner reports, so a median here is a median
    anywhere: with an even count it is the mean of the two middle values, and p90 of two values
    is 90% of the way between them. `statistics.median` agrees with p50.
    """
    if not values:
        return None
    ordered = sorted(float(v) for v in values)
    if len(ordered) == 1:
        return ordered[0]
    index = (len(ordered) - 1) * max(0.0, min(1.0, p))
    low = int(index)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (index - low)


def stats(values: Sequence[float], digits: int = 3) -> Dict[str, Any]:
    """`{"n", "p50", "p90", "p99"}` for one sample, rounded, with None where it is empty."""
    out: Dict[str, Any] = {"n": len(values)}
    for p in PERCENTILES:
        value = percentile(values, p)
        out[f"p{int(p * 100)}"] = None if value is None else round(value, digits)
    return out


# --------------------------------------------------------------------------------------
# Reading the corpus
# --------------------------------------------------------------------------------------
@dataclass
class Step:
    """One `steps/*.json` file and the fields the miner reads from it."""

    path: str
    run: str
    name: str
    screen: str
    mtime: float
    data: Dict[str, Any] = field(default_factory=dict)

    @property
    def t(self) -> Optional[float]:
        """The step's own unix time (`t`, plan 2.3/U4), or None on a pre-`t` run."""
        value = self.data.get("t")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return float(value)


def _load(path: str) -> Optional[Dict[str, Any]]:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _since_matches(run_name: str, since: str) -> bool:
    """`--since` takes a date (2026-11-20) or a run dir (a name or a path), like madden_failures."""
    token = since.strip().rstrip("/")
    if "/" in token:
        token = os.path.basename(os.path.abspath(token.rstrip("/")))
    return run_name >= token


def run_dirs(root: str, since: Optional[str] = None) -> List[str]:
    """Every run dir under `root` (one that writes `steps/`), in name order, after `--since`."""
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return []
    out: List[str] = []
    for name in names:
        path = os.path.join(root, name)
        if not os.path.isdir(os.path.join(path, "steps")):
            continue
        if since and not _since_matches(name, since):
            continue
        out.append(path)
    return out


def is_dry_run(run_dir: str) -> bool:
    """True for a `--dry-run` session's dir: it wrote steps it never looked at."""
    return os.path.basename(run_dir.rstrip(os.sep)).endswith(DRY_RUN_SUFFIX)


def corpus_runs(
    root: str, since: Optional[str] = None, include_dry: bool = False
) -> Tuple[List[str], int]:
    """`(the runs to mine, how many dry runs were skipped)`."""
    found = run_dirs(root, since)
    dry = [path for path in found if is_dry_run(path)]
    if include_dry:
        return found, 0
    return [path for path in found if not is_dry_run(path)], len(dry)


def step_paths(run_dir: str) -> List[str]:
    """The run's step JSONs in step order (the file name is zero-padded `NNNN_SCREEN.json`)."""
    steps = os.path.join(run_dir, "steps")
    try:
        names = sorted(os.listdir(steps))
    except OSError:
        return []
    return [os.path.join(steps, n) for n in names if n.lower().endswith(".json")]


def read_steps(run_dir: str) -> List[Step]:
    """The run's readable step files, in order, with their screen and mtime."""
    run = os.path.basename(run_dir.rstrip(os.sep))
    out: List[Step] = []
    for path in step_paths(run_dir):
        data = _load(path)
        if data is None:
            continue
        name = os.path.basename(path)
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            continue
        out.append(
            Step(
                path=path,
                run=run,
                name=name,
                screen=str(data.get("screen") or ""),
                mtime=mtime,
                data=data,
            )
        )
    return out


def _gap(previous: Step, current: Step) -> Optional[float]:
    """The mtime gap between two steps, or None when it is negative or is not a look gap."""
    gap = current.mtime - previous.mtime
    if gap < 0 or gap >= MAX_GAP_S:
        return None
    return gap


def _gap_t(previous: Step, current: Step) -> Optional[float]:
    """The same gap measured on the step JSON's own `t`, when both steps carry one."""
    before, now = previous.t, current.t
    if before is None or now is None:
        return None
    gap = now - before
    if gap < 0 or gap >= MAX_GAP_S:
        return None
    return gap


# --------------------------------------------------------------------------------------
# unknowns: token sets and greedy Jaccard grouping
# --------------------------------------------------------------------------------------
def token_set(lines: Optional[Iterable[Any]]) -> Set[str]:
    """The frame's OCR text as a token set: `screens.norm`, words of 3+, digits-only dropped.

    `norm` upper-cases and strips punctuation, so `PREPARING GAME` and `PREPARING, GAME` give the
    same tokens; a two-character word (`FS`, `27`, `4`) carries no evidence a screen can be told
    by, and a digits-only token is a score, a down or a clock, so neither joins the set.
    """
    text = screens.norm(" ".join(str(line) for line in (lines or [])))
    return {token for token in text.split() if len(token) >= 3 and not token.isdigit()}


def jaccard(a: Set[str], b: Set[str]) -> float:
    """Overlap of two token sets. Two empty sets are identical (1.0), so blank frames group."""
    if not a and not b:
        return 1.0
    union = a | b
    return len(a & b) / len(union) if union else 1.0


def group_by_jaccard(
    items: Sequence[Dict[str, Any]], threshold: float = JACCARD
) -> List[Dict[str, Any]]:
    """Greedy grouping: each item joins the first group whose seed it overlaps `threshold`.

    The seed is the group's **first** frame, not its growing union: a frame has to look like the
    frame that opened the group, so a run of small overlaps cannot chain two different screens
    into one group. Item order is the caller's (the corpus reads runs and steps in name order), so
    the same corpus always produces the same groups.
    """
    groups: List[Dict[str, Any]] = []
    for item in items:
        tokens = item["tokens"]
        for group in groups:
            if jaccard(tokens, group["seed"]) >= threshold:
                group["members"].append(item)
                break
        else:
            groups.append({"seed": tokens, "members": [item]})
    return groups


def _signature_of(members: Sequence[Dict[str, Any]]) -> Tuple[Optional[str], int]:
    """The group's `catalog["unknowns"]` signature: the most common one, and how many frames say it.

    A group is "covered" when the most common answer is a signature rather than None — no other
    answer explains more of its frames, so it is named rather than a candidate screen (plan 2.7
    sorts those last). Ties keep the first value seen, so the answer is stable.
    """
    counts = Counter(member["signature"] for member in members)
    if not counts:
        return None, 0
    name, count = counts.most_common(1)[0]
    return (name if name else None), count


def summarize_unknown_group(group: Dict[str, Any], catalog: Dict[str, Any]) -> Dict[str, Any]:
    """One group's report: count, runs, top tokens, examples, signature and nearest screen."""
    members: List[Dict[str, Any]] = group["members"]
    runs = sorted({member["run"] for member in members})
    token_counts: Counter = Counter()
    for member in members:
        token_counts.update(member["tokens"])
    top = sorted(token_counts.items(), key=lambda pair: (-pair[1], pair[0]))[:TOP_TOKENS]
    signature, signature_frames = _signature_of(members)
    nearest = screens.nearest_screens(members[0]["frame"], catalog, top=1)
    return {
        "count": len(members),
        "runs": runs,
        "run_count": len(runs),
        "tokens": [{"token": token, "count": count} for token, count in top],
        "examples": [member["png"] for member in members[:EXAMPLE_PNGS]],
        "signature": signature,
        "signature_frames": signature_frames,
        "covered": signature is not None,
        "nearest": nearest[0] if nearest else None,
    }


def mine_unknowns(
    root: str, since: Optional[str] = None, threshold: float = JACCARD, include_dry: bool = False
) -> Dict[str, Any]:
    """Every `steps/*_UNKNOWN.json` under `root`, grouped into candidate screens."""
    catalog = screens.load_catalog()
    runs, dry_runs = corpus_runs(root, since, include_dry)
    frames: List[Dict[str, Any]] = []
    runs_with_steps = 0
    runs_with_unknowns = 0
    for run_dir in runs:
        run = os.path.basename(run_dir.rstrip(os.sep))
        paths = step_paths(run_dir)
        if not paths:
            continue
        runs_with_steps += 1
        seen = False
        for path in paths:
            if not os.path.basename(path).endswith(f"_{UNKNOWN}.json"):
                continue
            data = _load(path)
            if data is None:
                continue
            seen = True
            lines = data.get("lines") if isinstance(data.get("lines"), list) else None
            words = data.get("words") if isinstance(data.get("words"), list) else None
            frame = screens.Frame(png=data.get("png"), words=words, lines=lines)
            signature, _entry = screens.unknown_signature(frame, catalog)
            png = data.get("png")
            if not isinstance(png, str) or not png:
                png = os.path.splitext(path)[0] + ".png"
            frames.append(
                {
                    "run": run,
                    "path": path,
                    "png": png,
                    "tokens": token_set(frame.lines),
                    "frame": frame,
                    "signature": signature,
                }
            )
        if seen:
            runs_with_unknowns += 1

    groups = [summarize_unknown_group(group, catalog) for group in group_by_jaccard(frames, threshold)]
    # Biggest first; a group already covered by a signature is named, not a candidate, so it
    # comes after every uncovered group (plan 2.7).
    groups.sort(
        key=lambda group: (
            group["covered"],
            -group["count"],
            group["tokens"][0]["token"] if group["tokens"] else "",
        )
    )
    for rank, group in enumerate(groups, start=1):
        group["rank"] = rank
    return {
        "runs_root": root,
        "since": since,
        "jaccard": threshold,
        "include_dry_runs": include_dry,
        "dry_runs": dry_runs,
        "runs": runs_with_steps,
        "runs_with_unknowns": runs_with_unknowns,
        "unknown_frames": len(frames),
        "groups": groups,
    }


# --------------------------------------------------------------------------------------
# edges: the time between two different screens
# --------------------------------------------------------------------------------------
def mine_edges(root: str, since: Optional[str] = None, include_dry: bool = False) -> Dict[str, Any]:
    """Per-edge hop times from step-file mtimes, and from `t` on the steps that carry one."""
    runs, dry_runs = corpus_runs(root, since, include_dry)
    per_edge: Dict[Tuple[str, str], Dict[str, List[float]]] = defaultdict(
        lambda: {"mtime": [], "t": []}
    )
    transitions = 0
    skipped = 0
    runs_with_steps = 0
    for run_dir in runs:
        steps = read_steps(run_dir)
        if not steps:
            continue
        runs_with_steps += 1
        for previous, current in zip(steps, steps[1:]):
            if not previous.screen or not current.screen or previous.screen == current.screen:
                continue
            transitions += 1
            gap = _gap(previous, current)
            if gap is None:
                skipped += 1
            else:
                per_edge[(previous.screen, current.screen)]["mtime"].append(gap)
            gap_t = _gap_t(previous, current)
            if gap_t is not None:
                per_edge[(previous.screen, current.screen)]["t"].append(gap_t)

    rows: List[Dict[str, Any]] = []
    for (before, after), samples in per_edge.items():
        row = {"from": before, "to": after}
        row.update(stats(samples["mtime"]))
        row["t"] = stats(samples["t"])
        rows.append(row)
    rows.sort(key=lambda row: (-row["n"], row["from"], row["to"]))

    all_mtime = [value for samples in per_edge.values() for value in samples["mtime"]]
    all_t = [value for samples in per_edge.values() for value in samples["t"]]
    return {
        "runs_root": root,
        "since": since,
        "max_gap_s": MAX_GAP_S,
        "include_dry_runs": include_dry,
        "dry_runs": dry_runs,
        "runs_with_steps": runs_with_steps,
        "transitions": transitions,
        "gaps_skipped": skipped,
        "overall": {"mtime": stats(all_mtime), "t": stats(all_t)},
        "edges": rows,
    }


# --------------------------------------------------------------------------------------
# timing: the before/after comparison
# --------------------------------------------------------------------------------------
def _timing_values(step: Step) -> Dict[str, float]:
    """A step's own `timing_ms` numbers (plan 2.3; empty on a pre-U4 run)."""
    block = step.data.get("timing_ms")
    if not isinstance(block, dict):
        return {}
    out: Dict[str, float] = {}
    for key, value in block.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        out[str(key)] = float(value)
    return out


def mine_timing(root: str, since: Optional[str] = None, include_dry: bool = False) -> Dict[str, Any]:
    """Per-run look gaps and UNKNOWN share (the plan's S2 table), plus `timing_ms` breakdowns."""
    runs, dry_runs = corpus_runs(root, since, include_dry)
    per_run: List[Dict[str, Any]] = []
    pooled: List[float] = []
    looks = 0
    unknown_looks = 0
    timing_samples: Dict[str, List[float]] = defaultdict(list)
    fields = Counter()
    transports = Counter()
    for run_dir in runs:
        steps = read_steps(run_dir)
        if not steps:
            continue
        gaps: List[float] = []
        unknown = 0
        for previous, current in zip(steps, steps[1:]):
            gap = _gap(previous, current)
            if gap is not None:
                gaps.append(gap)
        for step in steps:
            if step.screen == UNKNOWN:
                unknown += 1
            block = _timing_values(step)
            if block:
                fields["timing_ms"] += 1
                for key, value in block.items():
                    timing_samples[key].append(value)
            if step.t is not None:
                fields["t"] += 1
            transport = step.data.get("transport")
            if isinstance(transport, str) and transport:
                fields["transport"] += 1
                transports[transport] += 1
        looks += len(steps)
        unknown_looks += unknown
        pooled.extend(gaps)
        per_run.append(
            {
                "run": os.path.basename(run_dir.rstrip(os.sep)),
                "looks": len(steps),
                "gaps": len(gaps),
                "median_gap_s": _round(percentile(gaps, 0.5)),
                "p90_gap_s": _round(percentile(gaps, 0.9)),
                "unknown_looks": unknown,
                "unknown_share": round(unknown / len(steps), 4) if steps else 0.0,
            }
        )

    run_medians = [run["median_gap_s"] for run in per_run if run["median_gap_s"] is not None]
    run_p90s = [run["p90_gap_s"] for run in per_run if run["p90_gap_s"] is not None]
    breakdown = {
        key: {
            "n": len(values),
            "p50": _round(percentile(values, 0.5)),
            "p90": _round(percentile(values, 0.9)),
            "mean": _round(sum(values) / len(values)) if values else None,
        }
        for key, values in sorted(timing_samples.items())
    }
    return {
        "runs_root": root,
        "since": since,
        "max_gap_s": MAX_GAP_S,
        "include_dry_runs": include_dry,
        "dry_runs": dry_runs,
        "overall": {
            "runs": len(per_run),
            "runs_with_gaps": len(run_medians),
            "looks": looks,
            "gaps": len(pooled),
            # The plan's S2 headline: the median of every gap between looks. The per-run
            # distribution rides beside it (S2 quotes its IQR) so neither view hides the other:
            # the pooled median weights each look, the per-run median weights each session.
            "median_gap_s": _round(percentile(pooled, 0.5)),
            "p90_gap_s": _round(percentile(pooled, 0.9)),
            "p99_gap_s": _round(percentile(pooled, 0.99)),
            "run_medians": {
                "p25": _round(percentile(run_medians, 0.25)),
                "median": _round(percentile(run_medians, 0.5)),
                "p75": _round(percentile(run_medians, 0.75)),
            },
            "run_p90s": {
                "p25": _round(percentile(run_p90s, 0.25)),
                "median": _round(percentile(run_p90s, 0.5)),
                "p75": _round(percentile(run_p90s, 0.75)),
            },
            "unknown_looks": unknown_looks,
            "unknown_share": round(unknown_looks / looks, 4) if looks else 0.0,
        },
        "fields": {
            "steps_with_t": fields["t"],
            "steps_with_timing_ms": fields["timing_ms"],
            "steps_with_transport": fields["transport"],
            "transports": dict(sorted(transports.items())),
        },
        "timing_ms": breakdown,
        "runs": per_run,
    }


def _round(value: Optional[float], digits: int = 3) -> Optional[float]:
    return None if value is None else round(float(value), digits)


# --------------------------------------------------------------------------------------
# Markdown
# --------------------------------------------------------------------------------------
def _fmt(value: Optional[float], digits: int = 2) -> str:
    return "—" if value is None else f"{value:.{digits}f}"


def _pct(share: Optional[float], digits: int = 1) -> str:
    return "—" if share is None else f"{share * 100:.{digits}f}%"


def unknowns_markdown(payload: Dict[str, Any]) -> str:
    groups = payload["groups"]
    uncovered = [group for group in groups if not group["covered"]]
    lines = [
        "# UNKNOWN frames — the miner's candidate list",
        "",
        f"`{payload['runs_root']}`{' (since ' + payload['since'] + ')' if payload.get('since') else ''}: "
        f"{payload['unknown_frames']} UNKNOWN frames in {payload['runs_with_unknowns']} of "
        f"{payload['runs']} runs, in **{len(groups)} groups** ({len(uncovered)} without a signature) "
        f"at Jaccard ≥ {payload['jaccard']}.",
        "",
        *(
            ["`--dry-run` sessions are skipped: they write steps they never looked at "
             f"({payload['dry_runs']} run(s)). `--include-dry-runs` mines them too."]
            if payload.get("dry_runs") else []
        ),
        "",
        "A group is a **candidate**, not a catalog entry: a new screen still goes through "
        "`MADDEN_PILOT.md` §7 with a person or a spike confirming it. Groups already covered by a "
        "`catalog[\"unknowns\"]` signature are named, so they are listed last.",
        "",
        "A nearest `score` of 1.00 means today's catalog already carries every word of that screen "
        "(the run predates the entry), so the frame is a coverage receipt rather than a gap; the "
        "remaining groups are what no screen explains yet.",
        "",
        "| # | frames | runs | signature | nearest screen | top tokens |",
        "|---|---|---|---|---|---|",
    ]
    for group in groups:
        nearest = group["nearest"]
        nearest_text = (
            f"`{nearest['screen']}` {nearest['score']:.2f}" if nearest else "—"
        )
        tokens = " ".join(
            f"{item['token']}" + (f"×{item['count']}" if item["count"] > 1 else "")
            for item in group["tokens"]
        )
        lines.append(
            f"| {group['rank']} | {group['count']} | {group['run_count']} | "
            f"{('`' + group['signature'] + '`') if group['covered'] else '—'} | "
            f"{nearest_text} | {tokens or '—'} |"
        )
    lines += ["", "## Examples", ""]
    for group in groups:
        examples = ", ".join(f"`{path}`" for path in group["examples"]) or "—"
        label = group["signature"] if group["covered"] else "no signature"
        lines.append(f"- **#{group['rank']}** ({group['count']} frames, {label}): {examples}")
    lines.append("")
    return "\n".join(lines)


def edges_markdown(payload: Dict[str, Any]) -> str:
    overall = payload["overall"]
    mtime = overall["mtime"]
    from_t = overall["t"]
    lines = [
        "# Per-hop transition times",
        "",
        f"`{payload['runs_root']}`{' (since ' + payload['since'] + ')' if payload.get('since') else ''}: "
        f"{payload['transitions']} screen changes in {payload['runs_with_steps']} runs, in "
        f"**{len(payload['edges'])} edges**.",
        "",
        f"- from mtimes: p50 **{_fmt(mtime['p50'])} s**, p90 {_fmt(mtime['p90'])} s, "
        f"p99 {_fmt(mtime['p99'])} s (n = {mtime['n']})",
        f"- from `t`: p50 {_fmt(from_t['p50'])} s, p90 {_fmt(from_t['p90'])} s, "
        f"p99 {_fmt(from_t['p99'])} s (n = {from_t['n']}; a run before plan wave 2 has no `t`)",
        f"- {payload['gaps_skipped']} gap(s) of {payload['max_gap_s']:.0f} s or more were counted "
        "apart: the run sat idle or the clock jumped, which is not a hop",
        *(
            [f"- {payload['dry_runs']} `--dry-run` session(s) skipped: their steps are written in "
             "one burst, so they have no hop time"]
            if payload.get("dry_runs") else []
        ),
        "",
        "| from | to | n | p50 s | p90 s | p99 s | t n | t p50 s | t p90 s | t p99 s |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for row in payload["edges"]:
        t = row["t"]
        lines.append(
            f"| `{row['from']}` | `{row['to']}` | {row['n']} | {_fmt(row['p50'])} | "
            f"{_fmt(row['p90'])} | {_fmt(row['p99'])} | {t['n']} | {_fmt(t['p50'])} | "
            f"{_fmt(t['p90'])} | {_fmt(t['p99'])} |"
        )
    lines.append("")
    return "\n".join(lines)


def timing_markdown(payload: Dict[str, Any]) -> str:
    overall = payload["overall"]
    lines = [
        "# Look timing — the before/after baseline",
        "",
        f"`{payload['runs_root']}`{' (since ' + payload['since'] + ')' if payload.get('since') else ''}: "
        f"{overall['looks']} looks in {overall['runs']} runs "
        f"({overall['gaps']} gaps in {overall['runs_with_gaps']} runs).",
        "",
        f"- median look gap: **{_fmt(overall['median_gap_s'])} s** "
        f"(p90 {_fmt(overall['p90_gap_s'])} s, p99 {_fmt(overall['p99_gap_s'])} s, "
        f"n = {overall['gaps']}) — the plan's S2 figure",
        f"- per-run medians: p25 {_fmt(overall['run_medians']['p25'])} s, "
        f"median {_fmt(overall['run_medians']['median'])} s, "
        f"p75 {_fmt(overall['run_medians']['p75'])} s",
        f"- per-run p90s: p25 {_fmt(overall['run_p90s']['p25'])} s, "
        f"median {_fmt(overall['run_p90s']['median'])} s, "
        f"p75 {_fmt(overall['run_p90s']['p75'])} s",
        f"- UNKNOWN looks: {overall['unknown_looks']} of {overall['looks']} "
        f"(**{_pct(overall['unknown_share'])}**)",
        *(
            [f"- {payload['dry_runs']} `--dry-run` session(s) skipped: a dry run writes every step "
             "in one burst, so its file gaps are not look gaps and its UNKNOWN frames are synthetic"]
            if payload.get("dry_runs") else []
        ),
        "",
    ]
    if payload["timing_ms"]:
        lines += [
            "## `timing_ms`",
            "",
            f"{payload['fields']['steps_with_timing_ms']} step file(s) carry `timing_ms`.",
            "",
            "| field | steps | median ms | p90 ms | mean ms |",
            "|---|---|---|---|---|",
        ]
        for key, row in payload["timing_ms"].items():
            lines.append(
                f"| `{key}` | {row['n']} | {_fmt(row['p50'])} | {_fmt(row['p90'])} | "
                f"{_fmt(row['mean'])} |"
            )
        lines.append("")
    else:
        lines += [
            "## `timing_ms`",
            "",
            "No step file carries `timing_ms` yet (a run before plan wave 2), so the gap columns "
            "are the whole comparison. A run after U4 adds `capture` / `ocr` / `save` / "
            "`classify` here.",
            "",
        ]
    lines += [
        "## Per run",
        "",
        "| run | looks | median gap s | p90 gap s | UNKNOWN |",
        "|---|---|---|---|---|",
    ]
    for run in payload["runs"]:
        lines.append(
            f"| `{run['run']}` | {run['looks']} | {_fmt(run['median_gap_s'])} | "
            f"{_fmt(run['p90_gap_s'])} | {run['unknown_looks']} "
            f"({_pct(run['unknown_share'])}) |"
        )
    lines.append("")
    return "\n".join(lines)


# --------------------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------------------
def _write(out_dir: str, name: str, payload: Dict[str, Any], markdown: str) -> Tuple[str, str]:
    os.makedirs(out_dir, exist_ok=True)
    json_path = os.path.join(out_dir, f"{name}.json")
    md_path = os.path.join(out_dir, f"{name}.md")
    with open(json_path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=1)
        handle.write("\n")
    with open(md_path, "w", encoding="utf-8") as handle:
        handle.write(markdown)
    return json_path, md_path


def _summary(command: str, payload: Dict[str, Any]) -> List[str]:
    """The few lines the command prints, so a terminal run answers the question by itself."""
    skipped = (
        f" ({payload['dry_runs']} dry-run session(s) skipped)" if payload.get("dry_runs") else ""
    )
    if command == "unknowns":
        groups = payload["groups"]
        lines = [
            f"corpus unknowns: {payload['unknown_frames']} UNKNOWN frames in "
            f"{payload['runs_with_unknowns']} of {payload['runs']} runs -> {len(groups)} groups "
            f"(Jaccard {payload['jaccard']}){skipped}"
        ]
        for group in groups[:10]:
            nearest = group["nearest"]
            nearest_text = f"{nearest['screen']} {nearest['score']:.2f}" if nearest else "-"
            tokens = " ".join(item["token"] for item in group["tokens"][:5])
            flag = f"[{group['signature']}]" if group["covered"] else ""
            lines.append(
                f"  #{group['rank']:<3} {group['count']:>4} frames / {group['run_count']:>3} runs "
                f"{flag:<28} nearest {nearest_text:<28} {tokens}"
            )
        return lines
    if command == "edges":
        overall = payload["overall"]
        lines = [
            f"corpus edges: {payload['transitions']} screen changes in "
            f"{payload['runs_with_steps']} runs -> {len(payload['edges'])} edges{skipped}"
        ]
        for clock in ("mtime", "t"):
            row = overall[clock]
            lines.append(
                f"  {clock:>5}: p50 {_fmt(row['p50'])} s / p90 {_fmt(row['p90'])} s / "
                f"p99 {_fmt(row['p99'])} s (n={row['n']})"
            )
        lines.append(f"  {payload['gaps_skipped']} gap(s) of {payload['max_gap_s']:.0f} s+ counted apart")
        return lines
    overall = payload["overall"]
    lines = [
        f"corpus timing: {overall['looks']} looks in {overall['runs']} runs "
        f"({overall['gaps']} gaps){skipped}"
    ]
    lines.append(
        f"  median look gap: {_fmt(overall['median_gap_s'])} s "
        f"(p90 {_fmt(overall['p90_gap_s'])} s, p99 {_fmt(overall['p99_gap_s'])} s)"
    )
    lines.append(
        f"  per-run medians p25/median/p75: {_fmt(overall['run_medians']['p25'])} / "
        f"{_fmt(overall['run_medians']['median'])} / {_fmt(overall['run_medians']['p75'])} s; "
        f"per-run p90 median {_fmt(overall['run_p90s']['median'])} s"
    )
    lines.append(
        f"  UNKNOWN looks: {overall['unknown_looks']} of {overall['looks']} "
        f"({_pct(overall['unknown_share'])})"
    )
    if payload["timing_ms"]:
        for key, row in payload["timing_ms"].items():
            lines.append(
                f"  timing_ms {key}: median {_fmt(row['p50'])} ms / p90 {_fmt(row['p90'])} ms "
                f"(n={row['n']})"
            )
    else:
        lines.append("  timing_ms: no step carries it yet (a pre-U4 run)")
    return lines


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 -m tools.madden_pilot.corpus",
        description="Mine the saved Madden pilot runs: UNKNOWN screen candidates, hop times, look timing.",
    )
    parser.add_argument(
        "command",
        choices=("unknowns", "edges", "timing"),
        help="unknowns: group UNKNOWN frames; edges: per-hop transition times; timing: the look-gap table",
    )
    parser.add_argument(
        "--runs",
        default=DEFAULT_RUNS,
        help=(
            f"run dirs to read (default {DEFAULT_RUNS}); from a worktree the corpus lives in the main "
            "checkout, so pass --runs /home/jrereyi/Project-Mu/data/pilot_runs"
        ),
    )
    parser.add_argument(
        "--out",
        default=DEFAULT_OUT,
        help=f"directory for the JSON and Markdown reports (default {DEFAULT_OUT})",
    )
    parser.add_argument(
        "--since",
        default=None,
        help="only runs at or after this date (YYYY-MM-DD) or run dir name",
    )
    parser.add_argument(
        "--include-dry-runs",
        action="store_true",
        help=(
            "mine `--dry-run` sessions too (default: skip them, because a dry run never looks at "
            "the screen: its steps are written in one burst)"
        ),
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    if not os.path.isdir(args.runs):
        print(f"no run dir at {args.runs}", file=sys.stderr)
        return 2

    if args.command == "unknowns":
        payload = mine_unknowns(args.runs, args.since, include_dry=args.include_dry_runs)
        markdown = unknowns_markdown(payload)
    elif args.command == "edges":
        payload = mine_edges(args.runs, args.since, include_dry=args.include_dry_runs)
        markdown = edges_markdown(payload)
    else:
        payload = mine_timing(args.runs, args.since, include_dry=args.include_dry_runs)
        markdown = timing_markdown(payload)

    json_path, md_path = _write(args.out, args.command, payload, markdown)
    print("\n".join(_summary(args.command, payload)))
    print(f"wrote {json_path} and {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
