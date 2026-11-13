"""
Feature comparison report for a simulated season (P5_FEATURE_REPORTS_PLAN §2.1, P5-00).

  python3 -m engines.tuning.feature_compare --dsn DSN --season 2026 [--targets PATH] [--out-dir DIR]
                                            [--outputs-root DIR] [--no-write] [--json]

`engines/tuning/decision_compare.py` scores the A1-A7 *decision* gates. This module is the report spine for the
20 personality features in `personality.features.FEATURES`: it reads the switchboard once, dispatches each
feature to its reader (`feature_readers_core`, `feature_readers_office`, `feature_readers_owners`) and writes one
Markdown/JSON report covering every feature, in canonical order, whether or not it can be measured.

Rules (P5_FEATURE_REPORTS_PLAN §2.1 item 1):
  * Every feature in `FEATURES` gets a row. A feature the switchboard has `off` prints `OFF — not measured` with
    the reason; an `off` feature is reported, never a failure and never silently dropped.
  * A `shadow`/`active` feature is `PASS`, `FAIL`, `REPORT_ONLY`, `NOT_MEASURED` or `INCOMPLETE` from its reader.
    Missing tables, ticks, receipts or targets are `INCOMPLETE`/`NOT_MEASURED` with an explicit
    `not measured: <reason>`: no silent pass. A reader that claims `PASS` with no passing metric is downgraded
    to `INCOMPLETE` by the spine.
  * `report.overall`: FAIL when any metric fails a hard invariant; INCOMPLETE when any enabled feature is
    incomplete/not measured (a section that is only waiting on a D1-D4 `not scorable in P5` band does not count
    as incomplete, per JR's option A); COMPLETE when every enabled feature has complete evidence and 0 failures.
    A season with every feature `off` is INCOMPLETE (0 features measured), not a vacuous COMPLETE.
  * P5-14 (all features observable in shadow) is a readiness line: `all_shadow_ready` is True only when all 20
    features are `shadow` or `active`, and the report prints the per-feature mode map and the off/shadow/active
    counts.

Targets: `data/tuning/feature_targets.json` (committed, unlike the generated `decision_targets.json`). It carries
D1-D4 as "not scorable in P5" plus optional JR-authored numeric bands for the checks the readers already
understand; a null band leaves that check `REPORT_ONLY`. The readers consume it unchanged through `ctx["targets"]`.

Output: features_<season>.md + .json beside decisions_<season>.* (data/tuning/seasons/<run>/ for a
madden_tune_<run> database). The report is read-only: `connect_read_only` opens a session with
`default_transaction_read_only=on` and nothing here writes to the database.
"""
import argparse
import datetime as dt
import json
import os
import sys
from dataclasses import dataclass, field

from engines.tuning import feature_readers_core
from engines.tuning import feature_readers_office
from engines.tuning import feature_readers_owners
from engines.tuning.decision_compare import connect_read_only, default_out_dir
from personality import features as F

ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
TARGETS_DEFAULT = os.path.join(ROOT, "data", "tuning", "feature_targets.json")
OUTPUTS_DEFAULT = os.path.join(ROOT, "verify_output")

PASS, FAIL, REPORT_ONLY = "PASS", "FAIL", "REPORT_ONLY"
NOT_MEASURED, OFF, INCOMPLETE = "NOT_MEASURED", "OFF", "INCOMPLETE"
# the overall verdicts are FAIL, INCOMPLETE and COMPLETE (COMPLETE: every enabled feature complete, 0 failures)
COMPLETE = "COMPLETE"

SECTION_STATUSES = (PASS, FAIL, REPORT_ONLY, NOT_MEASURED, OFF, INCOMPLETE)
METRIC_STATUSES = (PASS, FAIL, REPORT_ONLY, NOT_MEASURED)
ENABLED_MODES = ("shadow", "active")
OFF_REASON = "feature mode is 'off' in personality_feature_modes"

# One flat reader map: each feature is owned by exactly one of the three reader modules (P5 §5 U4-U6).
READERS = {}
for _module in (feature_readers_core, feature_readers_office, feature_readers_owners):
    for _name, _reader in _module.READERS.items():
        if _name in READERS:                     # a duplicate would silently pick a module; refuse it
            raise RuntimeError(f"feature {_name!r} is read by more than one reader module")
        READERS[_name] = _reader

METRIC_FIELDS = ("key", "label", "value", "target", "status", "note")


# ------------------------------------------------------------------ report model

@dataclass
class FeatureMetric:
    key: str
    label: str
    value: object = None
    target: object = None
    status: str = REPORT_ONLY
    note: str = ""

    def as_dict(self):
        return {name: getattr(self, name) for name in METRIC_FIELDS}


@dataclass
class FeatureSection:
    feature: str
    mode: str
    version: object = None
    shadow_since: object = None
    status: str = INCOMPLETE
    metrics: list = field(default_factory=list)
    reasons: list = field(default_factory=list)
    sources: list = field(default_factory=list)

    def as_dict(self):
        return {"feature": self.feature, "mode": self.mode, "version": self.version,
                "shadow_since": self.shadow_since, "status": self.status,
                "metrics": [m.as_dict() for m in self.metrics], "reasons": list(self.reasons),
                "sources": list(self.sources)}


@dataclass
class FeatureReport:
    season: int
    db_name: object = None
    league_id: object = None
    all_shadow_ready: bool = False
    sections: list = field(default_factory=list)
    generated_at: str = ""
    modes: dict = field(default_factory=dict)

    def counts(self):
        """{status: sections} over the six section statuses (every feature is in exactly one)."""
        c = {PASS: 0, FAIL: 0, REPORT_ONLY: 0, NOT_MEASURED: 0, INCOMPLETE: 0, OFF: 0}
        for s in self.sections:
            c[s.status] = c.get(s.status, 0) + 1
        return c

    def mode_counts(self):
        c = {"off": 0, "shadow": 0, "active": 0}
        for mode in self.modes.values():
            c[mode] = c.get(mode, 0) + 1
        return c

    @property
    def overall(self):
        return overall_verdict(self.sections)

    def as_dict(self):
        return {"season": self.season, "db_name": self.db_name, "league_id": self.league_id,
                "generated_at": self.generated_at, "overall": self.overall,
                "all_shadow_ready": self.all_shadow_ready, "counts": self.counts(),
                "modes": dict(self.modes), "mode_counts": self.mode_counts(),
                "sections": [s.as_dict() for s in self.sections]}


# ------------------------------------------------------------------ verdict

def _tagged_not_scorable(text):
    return "not scorable in p5" in str(text or "").lower()


def _not_scorable_metric(metric):
    """A metric the approved target policy records as unscorable (D1-D4 option A), not a coverage failure."""
    return _tagged_not_scorable(metric.value) or _tagged_not_scorable(metric.note)


def policy_only(section):
    """True when a section is INCOMPLETE/NOT_MEASURED only because of a `not scorable in P5` band (D1-D4).

    The feature still reports its telemetry and hard cap checks; there is simply no external band to score it
    against, which is a policy verdict rather than a gap in the run's evidence. Anything else — a missing table,
    an empty receipt set, an absent tick — leaves the section incomplete and the verdict INCOMPLETE.
    """
    if section.status not in (INCOMPLETE, NOT_MEASURED):
        return False
    if not section.metrics:
        return False
    measured = [m for m in section.metrics if m.status == NOT_MEASURED]
    if not measured or not all(_not_scorable_metric(m) for m in measured):
        return False
    blocked = [str(r) for r in section.reasons if str(r).lower().startswith("not measured:")]
    return all(_tagged_not_scorable(r) for r in blocked)


def overall_verdict(sections):
    """FAIL > INCOMPLETE > COMPLETE, with `off` sections counted as reported-not-failures (module docstring)."""
    if any(m.status == FAIL for s in sections for m in s.metrics):
        return FAIL
    if any(s.status == FAIL for s in sections):
        return FAIL
    if not any(s.mode in ENABLED_MODES for s in sections):
        return INCOMPLETE                    # nothing is enabled: 0 features measured, never a vacuous pass
    if any(s.status in (INCOMPLETE, NOT_MEASURED) and not policy_only(s) for s in sections):
        return INCOMPLETE
    return COMPLETE


# ------------------------------------------------------------------ extract

def _league_id(cur):
    """`league_state.madden_league_id`, or None when the table or the column is missing (never an error)."""
    try:
        cur.execute("/* q:league_state */ SELECT to_regclass('league_state') IS NOT NULL")
        row = cur.fetchone()
        if not row or not row[0]:
            return None
        cur.execute("/* q:league_column */ SELECT 1 FROM information_schema.columns "
                    "WHERE table_name = 'league_state' AND column_name = 'madden_league_id'")
        if not cur.fetchone():
            return None
        cur.execute("/* q:league_id */ SELECT madden_league_id FROM league_state WHERE id = 1")
        row = cur.fetchone()
        return None if not row or row[0] is None else int(row[0])
    except Exception:                                   # noqa: BLE001 - a missing table is a null league, not a crash
        return None


def _db_name(cur):
    try:
        return F.database_of(cur)
    except Exception:                                   # noqa: BLE001
        return None


def _metric(raw):
    """One reader metric dict as a FeatureMetric; an unknown status becomes NOT_MEASURED, never a pass."""
    raw = raw if isinstance(raw, dict) else {}
    status = raw.get("status")
    if status not in METRIC_STATUSES:
        status = NOT_MEASURED
    return FeatureMetric(key=str(raw.get("key") or "?"), label=str(raw.get("label") or raw.get("key") or "?"),
                         value=raw.get("value"), target=raw.get("target"), status=status,
                         note=raw.get("note") or "")


def _zero_or_absent(value):
    return value is None or value is False or value == 0 or value == "" or value == {} or value == []


def _section_from_dict(feature, data, mode, version, shadow_since):
    """Wrap one reader's plain dict. An unknown status, or a PASS with no passing metric, is INCOMPLETE."""
    data = data if isinstance(data, dict) else {}
    metrics = [_metric(m) for m in (data.get("metrics") or [])]
    status = data.get("status")
    reasons = [str(r) for r in (data.get("reasons") or [])]
    sources = [str(s) for s in (data.get("sources") or [])]
    if status not in SECTION_STATUSES:
        reasons.insert(0, f"not measured: the {feature} reader returned an unknown status {status!r}")
        status = INCOMPLETE
    elif status == PASS and not any(m.status == PASS for m in metrics):
        reasons.insert(0, f"not measured: the {feature} reader claimed PASS with no passing metric "
                          f"(no silent pass)")
        status = INCOMPLETE
    elif status == REPORT_ONLY and metrics and all(
            m.status == NOT_MEASURED or (m.status == REPORT_ONLY and _zero_or_absent(m.value)) for m in metrics) and any(
            m.status == NOT_MEASURED and not _not_scorable_metric(m)
            and str(m.note or "").lower().startswith("not measured") for m in metrics):
        # A backstop for the readers (audit F3): a section whose every metric is absent or zero and whose own
        # notes say a required metric was not measured cannot be read as complete. A D1-D4 `not scorable in P5`
        # band alone stays policy-only.
        reasons.insert(0, f"not measured: every {feature} metric is absent or zero and its own note says why")
        status = INCOMPLETE
    return FeatureSection(feature=feature, mode=mode, version=version, shadow_since=shadow_since, status=status,
                          metrics=metrics, reasons=reasons, sources=sources)


def _incomplete(feature, mode, version, shadow_since, reason):
    return FeatureSection(feature=feature, mode=mode, version=version, shadow_since=shadow_since,
                          status=INCOMPLETE, metrics=[], reasons=[f"not measured: {reason}"], sources=[])


def extract(cur, season, *, targets=None, outputs_root=None, now=None):
    """Every feature's report section for `season`, read-only, in `personality.features.FEATURES` order.

    `targets` is the loaded data/tuning/feature_targets.json (None means no bands: every optional target check
    is REPORT_ONLY). `outputs_root` is the sidecar root the readers fall back to. Nothing is written.
    """
    season = int(season)
    targets = targets if isinstance(targets, dict) else {}
    outputs_root = outputs_root or OUTPUTS_DEFAULT
    league_id = _league_id(cur)
    snap = F.snapshot(cur, league_id)
    modes = {feature: F.snapshot_mode(snap, feature) for feature in F.FEATURES}
    configs = snap.get("features") or {}
    sections = []
    for feature in F.FEATURES:
        cfg = configs.get(feature) or {}
        mode = modes[feature]
        version, shadow_since = cfg.get("version"), cfg.get("shadow_since")
        if mode == "off":
            sections.append(FeatureSection(feature=feature, mode="off", status=OFF,
                                           reasons=[f"not measured: {OFF_REASON}"],
                                           sources=["personality_feature_modes"]))
            continue
        ctx = {"season": season, "mode": mode, "version": version, "shadow_since": shadow_since,
               "targets": targets, "outputs_root": outputs_root}
        reader = READERS.get(feature)
        if reader is None:
            sections.append(_incomplete(
                feature, mode, version, shadow_since,
                f"no reader is registered for {feature} (engines/tuning/feature_readers_*)"))
            continue
        try:
            data = reader(cur, ctx)
        except Exception as exc:                        # noqa: BLE001 - a reader error is INCOMPLETE, never fatal
            sections.append(_incomplete(feature, mode, version, shadow_since,
                                        f"the {feature} reader failed ({type(exc).__name__}: {exc})"))
            continue
        sections.append(_section_from_dict(feature, data, mode, version, shadow_since))
    return FeatureReport(season=season, db_name=_db_name(cur), league_id=league_id,
                         all_shadow_ready=all(m in ENABLED_MODES for m in modes.values()),
                         sections=sections, generated_at=_timestamp(now), modes=modes)


def _timestamp(now=None):
    moment = now or dt.datetime.now().astimezone()
    if isinstance(moment, dt.datetime):
        return moment.isoformat(timespec="seconds")
    return str(moment)


# ------------------------------------------------------------------ report rendering

def _mark(status):
    return {PASS: "✓", FAIL: "✗", REPORT_ONLY: "·", NOT_MEASURED: "—", INCOMPLETE: "◐", OFF: "○"}.get(status, "?")


def _fmt(value):
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return f"{value:g}"
    if isinstance(value, int):
        return f"{value:,}"
    if isinstance(value, str):
        return value
    return json.dumps(value, sort_keys=True, default=str, separators=(",", ":"))


def _cell(value):
    """One Markdown table cell: pipes escaped and newlines flattened so a note cannot break the table."""
    return _fmt(value).replace("|", "\\|").replace("\n", " ").strip() or "—"


def _point(since):
    if isinstance(since, dict) and since.get("season") is not None:
        season, tick = since.get("season"), since.get("tick")
        return f"season {season}, tick {tick}"
    return _fmt(since)


def format_report(report):
    counts = report.counts()
    mode_counts = report.mode_counts()
    complete = counts[PASS] + counts[REPORT_ONLY]
    lines = [f"# Feature report: season {report.season}", ""]
    lines.append("- Targets: `data/tuning/feature_targets.json` unless `--targets` names another file (D1-D4 are "
                 "recorded `not scorable in P5`; P5_FEATURE_REPORTS_PLAN §2.4).")
    lines.append(f"- **Verdict: {report.overall}** — {counts[PASS]} pass, {counts[FAIL]} fail, "
                 f"{counts[INCOMPLETE]} incomplete, {counts[NOT_MEASURED]} not measured, {counts[OFF]} off "
                 f"({complete} of {len(report.sections)} enabled features complete).")
    lines.append(f"- **P5-14 readiness: all 20 features shadow or active — "
                 f"{'YES' if report.all_shadow_ready else 'NO'}** "
                 f"(off {mode_counts['off']}, shadow {mode_counts['shadow']}, active {mode_counts['active']}).")
    lines.append("- Switchboard: " + ", ".join(f"`{f}` {report.modes.get(f)}" for f in F.FEATURES) + ".")
    if report.db_name or report.league_id is not None:
        lines.append(f"- Database: `{_fmt(report.db_name)}`, league {_fmt(report.league_id)}.")
    lines.append("- `OFF` means the feature is off in `personality_feature_modes`: reported as "
                 "`OFF — not measured`, never a failure.")
    if report.overall == INCOMPLETE:
        lines.append("- INCOMPLETE is not a pass: a feature with no data (or not enough for its check) is a "
                     "coverage failure, and its reasons are below (`P5_FEATURE_REPORTS_PLAN` §2.1, no silent "
                     "pass). A D1-D4 `not scorable in P5` band alone does not make the verdict INCOMPLETE.")
    off_sections = [s for s in report.sections if s.status == OFF]
    if off_sections:
        lines.append(f"- {len(off_sections)} of {len(report.sections)} features are off; until they are at "
                     "least `shadow`, P5-14 readiness stays NO.")
    lines += ["", "| # | feature | mode | status | metrics |", "|---:|---|---|---:|---:|"]
    for i, s in enumerate(report.sections, 1):
        lines.append(f"| {i} | `{s.feature}` | {s.mode} | {_mark(s.status)} {s.status} | {len(s.metrics)} |")

    for i, s in enumerate(report.sections, 1):
        lines += ["", f"## {i}. {s.feature} — {s.mode} — {s.status}", ""]
        if s.status == OFF:
            lines += [f"- **OFF — not measured**: {OFF_REASON}.",
                      "- Sources: " + (", ".join(f"`{x}`" for x in s.sources) or "—") + "."]
            continue
        facts = []
        if s.version is not None:
            facts.append(f"version `{_fmt(s.version)}`")
        if s.shadow_since is not None:
            facts.append(f"shadow since {_point(s.shadow_since)}")
        if facts:
            lines += ["- " + "; ".join(facts) + ".", ""]
        if s.metrics:
            lines += ["| metric | value | target | status | note |", "|---|---|---|---|---|"]
            for m in s.metrics:
                lines.append(f"| `{m.key}` · {_cell(m.label)} | {_cell(m.value)} | {_cell(m.target)} | "
                             f"{_mark(m.status)} {m.status} | {_cell(m.note)} |")
        else:
            lines.append("- no metrics: the reader produced no checkable signal.")
        if s.reasons:
            lines += ["", "Reasons:", ""] + [f"- {r}" for r in s.reasons]
        lines += ["", "Sources: " + (", ".join(f"`{x}`" for x in s.sources) or "—") + "."]

    lines += ["", "## How this report is scored", "",
              "- `PASS`/`FAIL` come only from a target or hard invariant the reader checked; `REPORT_ONLY` is "
              "telemetry with no gate.",
              "- `NOT_MEASURED` is an honest verdict, with a reason: a D1-D4 `not scorable in P5` band, or a "
              "quantity the database cannot show yet. It is never a silent pass.",
              "- `INCOMPLETE` means the run's evidence is missing (tables, ticks, receipts, lifecycle rows): the "
              "feature could not be scored, and the overall verdict stays INCOMPLETE.",
              "- A shadow/active feature's section is produced by `engines/tuning/feature_readers_core.py` "
              "(`producers`, `relationships`, `profiles`, `evolution`, `focus_refresh`), "
              "`feature_readers_office.py` (contracts, development, trade requests, retirement, loops) or "
              "`feature_readers_owners.py` (owners, scouting directors, media voters)."]
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------ CLI

def load_targets(path=None):
    """The feature targets JSON. A missing file, bad JSON or a non-object document is an error, never a default."""
    path = path or TARGETS_DEFAULT
    if not os.path.exists(path):
        raise FileNotFoundError(f"no feature targets at {path}: the committed policy file "
                                "(data/tuning/feature_targets.json) is missing")
    with open(path, encoding="utf-8") as fh:
        doc = json.load(fh)
    if not isinstance(doc, dict):
        raise TypeError(f"feature targets at {path} must be a JSON object, not {type(doc).__name__}")
    return doc


def run(dsn, season, *, targets_path=None, out_dir=None, outputs_root=None, connect=None, write=True, now=None):
    """Extract and (by default) write features_<season>.md/.json. Returns the report and the written paths."""
    targets = load_targets(targets_path)
    connect = connect or connect_read_only
    with connect(dsn) as conn:
        cur = conn.cursor()
        report = extract(cur, season, targets=targets, outputs_root=outputs_root, now=now)
    out = {"report": report, "paths": {}}
    if write:
        out_dir = out_dir or default_out_dir(dsn)
        os.makedirs(out_dir, exist_ok=True)
        md_path = os.path.join(out_dir, f"features_{int(season)}.md")
        json_path = os.path.join(out_dir, f"features_{int(season)}.json")
        with open(md_path, "w", encoding="utf-8") as fh:
            fh.write(format_report(report))
        with open(json_path, "w", encoding="utf-8") as fh:
            json.dump({"report": report.as_dict()}, fh, indent=1, default=str)
        out["paths"] = {"md": md_path, "json": json_path}
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="Report every personality feature for a tuning season.")
    ap.add_argument("--dsn", default=os.environ.get("DATABASE_URL"),
                    help="a tuning database, e.g. host=localhost dbname=madden_tune_p2g user=postgres "
                         "password=postgres")
    ap.add_argument("--season", type=int, required=True, help="the season just played (a league year)")
    ap.add_argument("--targets", default=TARGETS_DEFAULT, help="feature targets JSON")
    ap.add_argument("--out-dir", help="default: beside the decision report for a madden_tune_* database")
    ap.add_argument("--outputs-root", default=OUTPUTS_DEFAULT,
                    help="root of the sidecar files the readers fall back to (default: verify_output)")
    ap.add_argument("--json", action="store_true", help="print the JSON report instead of the markdown")
    ap.add_argument("--no-write", action="store_true", help="print only; write no files")
    args = ap.parse_args(argv)
    if not args.dsn:
        print("no --dsn and no DATABASE_URL", file=sys.stderr)
        return 2
    try:
        out = run(args.dsn, args.season, targets_path=args.targets, out_dir=args.out_dir,
                  outputs_root=args.outputs_root, write=not args.no_write)
    except FileNotFoundError as e:
        print(str(e), file=sys.stderr)
        return 2
    except Exception as e:                              # noqa: BLE001 - a DSN that won't connect is a clean error
        try:
            import psycopg
            if isinstance(e, psycopg.Error):
                print(f"cannot read {args.dsn}: {e}", file=sys.stderr)
                return 3
        except ImportError:
            pass
        raise
    if args.json:
        print(json.dumps({"report": out["report"].as_dict()}, indent=1, default=str))
    else:
        print(format_report(out["report"]), end="")
    if out["paths"]:
        print(f"\nwrote {out['paths']['md']}\nwrote {out['paths']['json']}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
