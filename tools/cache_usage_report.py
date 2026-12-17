"""Per-site cache/token/allowance report from the existing usage ledgers (C1).

Reads the two places Project Mu already records model usage:

- the OpenCode Go allowance ledger (`data/usage/go_allowance.jsonl`): one JSON line per Go request
  with its label, model, dollars (`allowance_usd`, `list_cost_usd`), and token counts when the
  response reported them (`input_tokens`, `cached_tokens`, `output_tokens`, optional
  `cache_write_tokens`);
- the PostgreSQL `llm_usage` table (optional `--db DSN`, read-only): token counts per call
  (`source`, `label`, `model`, `input_tokens`, `cached_tokens`, `output_tokens`, `thinking_tokens`),
  which has no dollars and no cache-write column by default.

For each site/label it prints: calls, uncached input (`input - cached`), cached input, cache writes,
output+thinking and allowance. Cache writes are reported only when a response carries a
cache-creation/write token count; when the provider does not report one the cell is `n/a`, never a
fabricated zero. Go's Google-shaped `usageMetadata` currently reports `cachedContentTokenCount` only.

    python3 -m tools.cache_usage_report
    python3 -m tools.cache_usage_report --ledger data/usage/go_allowance.jsonl --json
    python3 -m tools.cache_usage_report --db madden_mu2026
    python3 -m tools.cache_usage_report --db "host=localhost dbname=madden_mu2026 user=postgres password=postgres"
    python3 -m tools.cache_usage_report --since 2026-11-13 --until 2026-12-02

The report is read-only: the database connection is opened with
`default_transaction_read_only=on`, and the ledger is only read.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone

from newsroom.tool_loop import go_allowance

DEFAULT_LOCAL_DSN = "host=localhost dbname=madden_mu2026 user=postgres password=postgres"


def parse_bound(value):
    """An ISO date/time or datetime string as an aware UTC datetime, or None."""
    if value in (None, ""):
        return None
    dt = go_allowance.to_datetime(value)
    if dt is None:
        raise ValueError(f"unreadable timestamp: {value!r}")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def resolve_dsn(db):
    """A bare database name becomes the local postgres/postgres DSN; a DSN passes through."""
    if not db:
        return None
    text = str(db).strip()
    if "=" in text or "://" in text:
        return text
    return f"host=localhost dbname={text} user=postgres password=postgres"


def filter_ledger_rows(rows, since=None, until=None):
    """Keep ledger rows whose parseable `at` lies in [since, until)."""
    if since is None and until is None:
        return list(rows or [])
    kept = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        at = go_allowance.to_datetime(row.get("at"))
        if at is None:
            continue
        if since is not None and at < since:
            continue
        if until is not None and at >= until:
            continue
        kept.append(row)
    return kept


def _num(value):
    """A finite number, or None when the field is absent / not numeric."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def _int(value):
    number = _num(value)
    return int(number) if number is not None else 0


def _empty_metrics():
    return {
        "calls": 0,
        "input_tokens": 0,
        "uncached_input_tokens": 0,
        "cached_input_tokens": 0,
        "cache_write_tokens": None,
        "cache_write_reported_calls": 0,
        "output_tokens": 0,
        "thinking_tokens": 0,
        "output_plus_thinking_tokens": 0,
        "allowance_usd": 0.0,
        "list_cost_usd": 0.0,
        "unpriced_calls": 0,
        "cached_share": 0.0,
        "models": [],
    }


def _finalize(metrics):
    inp = metrics["input_tokens"]
    metrics["cached_share"] = round(metrics["cached_input_tokens"] / inp, 6) if inp else 0.0
    if metrics["allowance_usd"] is not None:
        metrics["allowance_usd"] = round(metrics["allowance_usd"], 9)
    if metrics["list_cost_usd"] is not None:
        metrics["list_cost_usd"] = round(metrics["list_cost_usd"], 9)
    metrics["models"] = sorted(metrics["models"])
    return metrics


def _add_ledger_row(bucket, row):
    bucket["calls"] += 1
    inp = max(_int(row.get("input_tokens")), 0)
    cached = min(max(_int(row.get("cached_tokens")), 0), inp)
    bucket["input_tokens"] += inp
    bucket["cached_input_tokens"] += cached
    bucket["uncached_input_tokens"] += max(inp - cached, 0)
    output = max(_int(row.get("output_tokens")), 0)
    bucket["output_tokens"] += output
    # go_transport counts Go's thoughtsTokenCount inside output_tokens; the ledger stores that sum.
    bucket["output_plus_thinking_tokens"] += output
    cache_write = _num(row.get("cache_write_tokens"))
    if cache_write is not None:
        bucket["cache_write_tokens"] = int((bucket["cache_write_tokens"] or 0) + int(cache_write))
        bucket["cache_write_reported_calls"] += 1
    allowance = _num(row.get("allowance_usd"))
    if allowance is None:
        bucket["unpriced_calls"] += 1
    else:
        bucket["allowance_usd"] += allowance
    list_cost = _num(row.get("list_cost_usd"))
    if list_cost is not None:
        bucket["list_cost_usd"] += list_cost
    model = row.get("model")
    if model:
        bucket["models"].add(str(model))


def summarize_ledger(rows):
    """Per-label (site/client) metrics from Go allowance ledger rows."""
    sites = {}
    total = _empty_metrics()
    total["models"] = set()
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        label = str(row.get("label") or "(unlabelled)")
        bucket = sites.get(label)
        if bucket is None:
            bucket = _empty_metrics()
            bucket["models"] = set()
            sites[label] = bucket
        _add_ledger_row(bucket, row)
        _add_ledger_row(total, row)
    ordered = sorted(sites.items(),
                     key=lambda item: (-item[1]["allowance_usd"], -item[1]["calls"], item[0]))
    return {
        "entries": sum(metrics["calls"] for _label, metrics in ordered),
        "sites": {label: _finalize(metrics) for label, metrics in ordered},
        "total": _finalize(total),
    }


def _add_db_row(bucket, row):
    bucket["calls"] += 1
    inp = max(_int(row.get("input_tokens")), 0)
    cached = min(max(_int(row.get("cached_tokens")), 0), inp)
    bucket["input_tokens"] += inp
    bucket["cached_input_tokens"] += cached
    bucket["uncached_input_tokens"] += max(inp - cached, 0)
    output = max(_int(row.get("output_tokens")), 0)
    thinking = max(_int(row.get("thinking_tokens")), 0)
    bucket["output_tokens"] += output
    bucket["thinking_tokens"] += thinking
    bucket["output_plus_thinking_tokens"] += output + thinking
    cache_write = _num(row.get("cache_write_tokens"))
    if cache_write is not None:
        bucket["cache_write_tokens"] = int((bucket["cache_write_tokens"] or 0) + int(cache_write))
        bucket["cache_write_reported_calls"] += 1
    model = row.get("model")
    if model:
        bucket["models"].add(str(model))


def summarize_llm_usage(rows):
    """Per-source (site) metrics from `llm_usage` rows."""
    sites = {}
    total = _empty_metrics()
    total["models"] = set()
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        site = str(row.get("source") or "(unknown)")
        bucket = sites.get(site)
        if bucket is None:
            bucket = _empty_metrics()
            bucket["models"] = set()
            sites[site] = bucket
        _add_db_row(bucket, row)
        _add_db_row(total, row)
    ordered = sorted(sites.items(), key=lambda item: (-item[1]["calls"], item[0]))
    for _label, bucket in ordered:
        # llm_usage stores tokens only: no dollars, so the allowance column is unavailable rather
        # than $0.
        bucket["allowance_usd"] = None
        bucket["list_cost_usd"] = None
        bucket["unpriced_calls"] = bucket["calls"]
    total["allowance_usd"] = None
    total["list_cost_usd"] = None
    total["unpriced_calls"] = total["calls"]
    return {
        "entries": sum(metrics["calls"] for _label, metrics in ordered),
        "sites": {label: _finalize(metrics) for label, metrics in ordered},
        "total": _finalize(total),
    }


def load_db_rows(db, since=None, until=None):
    """Read `llm_usage` read-only. `db` is a DSN or a bare database name; a missing table raises."""
    dsn = resolve_dsn(db)
    if not dsn:
        return None
    import psycopg
    with psycopg.connect(dsn, connect_timeout=5, autocommit=True,
                         options="-c default_transaction_read_only=on") as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = 'llm_usage' "
                "AND column_name = 'cache_write_tokens'")
            has_cache_write_column = cur.fetchone() is not None
            columns = ["source", "label", "model", "input_tokens", "cached_tokens",
                       "output_tokens", "thinking_tokens"]
            if has_cache_write_column:
                columns.append("cache_write_tokens")
            columns.append("created_at")
            sql = f"SELECT {', '.join(columns)} FROM llm_usage WHERE TRUE"
            params = []
            if since is not None:
                sql += " AND created_at >= %s"
                params.append(since)
            if until is not None:
                sql += " AND created_at < %s"
                params.append(until)
            sql += " ORDER BY created_at, id"
            cur.execute(sql, params)
            names = [desc.name for desc in cur.description]
            return [dict(zip(names, row)) for row in cur.fetchall()]


def build_report(ledger_rows=None, db_rows=None, *, ledger_path=None,
                 since=None, until=None, generated_at=None, db_error=None):
    """The JSON-ready report document from already-loaded (or filtered) rows."""
    doc = {
        "generated_at": (generated_at or datetime.now(timezone.utc)).astimezone(timezone.utc)
                        .isoformat().replace("+00:00", "Z"),
        "since": since.isoformat().replace("+00:00", "Z") if since is not None else None,
        "until": until.isoformat().replace("+00:00", "Z") if until is not None else None,
        "ledger": None,
        "llm_usage": None,
    }
    if ledger_rows is not None:
        ledger = summarize_ledger(ledger_rows)
        ledger["path"] = str(ledger_path) if ledger_path is not None else None
        doc["ledger"] = ledger
    if db_rows is not None:
        doc["llm_usage"] = summarize_llm_usage(db_rows)
    elif db_error:
        doc["llm_usage"] = {"error": db_error}
    return doc


def _fmt_int(value):
    return f"{int(value or 0):,}"


def _fmt_usd(value):
    if value is None:
        return "n/a"
    if value and abs(value) < 0.00005:
        return "<$0.0001"
    return f"${float(value):,.4f}"


def _fmt_cache_writes(metrics):
    reported = int(metrics.get("cache_write_reported_calls") or 0)
    if reported == 0:
        return "n/a"
    text = _fmt_int(metrics.get("cache_write_tokens"))
    calls = int(metrics.get("calls") or 0)
    if reported < calls:
        text += f" ({reported}/{calls} calls)"
    return text


def _fmt_share(metrics):
    return f"{float(metrics.get('cached_share') or 0.0) * 100:.1f}%"


def render_markdown(doc):
    """Render the report document as the Markdown tables used by the C1 audit note."""
    lines = [f"# Cache / token usage report — {doc.get('generated_at')}", ""]
    if doc.get("since") or doc.get("until"):
        lines.append(f"Window: since {doc.get('since') or '(start)'} · until {doc.get('until') or '(now)'}")
        lines.append("")

    ledger = doc.get("ledger")
    if ledger is not None:
        lines.append(f"## Go allowance ledger (`{ledger.get('path') or 'data/usage/go_allowance.jsonl'}`)")
        lines.append("")
        lines.append(f"{int(ledger.get('entries') or 0)} entr{'y' if int(ledger.get('entries') or 0) == 1 else 'ies'}")
        lines.append("")
        lines.append("| Site / ledger label | Calls | Uncached input | Cached input | Cache writes | "
                     "Output+thinking | Allowance | List cost | Cached share |")
        lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
        rows = list((ledger.get("sites") or {}).items())
        if ledger.get("total") and ledger.get("entries"):
            rows = rows + [("**TOTAL**", ledger["total"])]
        for label, metrics in rows:
            lines.append(
                f"| {label} | {_fmt_int(metrics.get('calls'))} | {_fmt_int(metrics.get('uncached_input_tokens'))} "
                f"| {_fmt_int(metrics.get('cached_input_tokens'))} | {_fmt_cache_writes(metrics)} "
                f"| {_fmt_int(metrics.get('output_plus_thinking_tokens'))} "
                f"| {_fmt_usd(metrics.get('allowance_usd'))} | {_fmt_usd(metrics.get('list_cost_usd'))} "
                f"| {_fmt_share(metrics)} |")
        if not rows:
            lines.append("| _(no rows)_ | 0 | 0 | 0 | n/a | 0 | $0.0000 | $0.0000 | 0.0% |")
        lines.append("")
        lines.append("Cache writes are `n/a` when no response reported a cache-creation/write token "
                     "count; Go's Google-shaped `usageMetadata` reports `cachedContentTokenCount` "
                     "only. `Output+thinking` is the ledger's `output_tokens`, which already includes "
                     "Go's `thoughtsTokenCount`.")
        lines.append("")

    db = doc.get("llm_usage")
    if db is not None:
        lines.append("## `llm_usage` by source (site)")
        lines.append("")
        if db.get("error"):
            lines.append(f"Unavailable: `{db['error']}`")
            lines.append("")
        else:
            total_entries = int(db.get("entries") or 0)
            lines.append(f"{total_entries} row{'s' if total_entries != 1 else ''}")
            lines.append("")
            lines.append("| Site (source) | Calls | Uncached input | Cached input | Cache writes | Output | "
                         "Thinking | Output+thinking | Allowance | Cached share |")
            lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
            rows = list((db.get("sites") or {}).items())
            if db.get("total") and total_entries:
                rows = rows + [("**TOTAL**", db["total"])]
            for site, metrics in rows:
                lines.append(
                    f"| {site} | {_fmt_int(metrics.get('calls'))} "
                    f"| {_fmt_int(metrics.get('uncached_input_tokens'))} "
                    f"| {_fmt_int(metrics.get('cached_input_tokens'))} | {_fmt_cache_writes(metrics)} "
                    f"| {_fmt_int(metrics.get('output_tokens'))} | {_fmt_int(metrics.get('thinking_tokens'))} "
                    f"| {_fmt_int(metrics.get('output_plus_thinking_tokens'))} "
                    f"| {_fmt_usd(metrics.get('allowance_usd'))} | {_fmt_share(metrics)} |")
            if not rows:
                lines.append("| _(no rows)_ | 0 | 0 | 0 | n/a | 0 | 0 | 0 | n/a | 0.0% |")
            lines.append("")
            lines.append("`llm_usage` stores tokens only (no dollars), so allowance is `n/a` here; "
                         "the Go allowance ledger above carries the dollars. `Output+thinking` is "
                         "`output_tokens + thinking_tokens`. Cache writes are `n/a` unless the table "
                         "has a `cache_write_tokens` column.")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--ledger", default=None,
                        help="Go allowance ledger path (default MU_GO_ALLOWANCE_FILE or data/usage/go_allowance.jsonl)")
    parser.add_argument("--db", default=None,
                        help="PostgreSQL DSN or database name for llm_usage (read-only); omitted = skip DB section")
    parser.add_argument("--since", default=None, help="inclusive start (ISO date/datetime, UTC)")
    parser.add_argument("--until", default=None, help="exclusive end (ISO date/datetime, UTC)")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    args = parser.parse_args(argv)

    try:
        since = parse_bound(args.since)
        until = parse_bound(args.until)
    except ValueError as exc:
        parser.error(str(exc))
    ledger_path = go_allowance.ledger_path(args.ledger)
    ledger_rows = filter_ledger_rows(go_allowance.entries(args.ledger), since=since, until=until)
    db_rows = None
    db_error = None
    if args.db:
        try:
            db_rows = load_db_rows(args.db, since=since, until=until)
        except Exception as exc:  # noqa: BLE001 - report the ledger even when the DB is unreachable
            db_error = f"{type(exc).__name__}: {exc}"
            print(f"cache_usage_report: llm_usage unavailable: {db_error}", file=sys.stderr)
    doc = build_report(ledger_rows, db_rows, ledger_path=ledger_path, since=since, until=until,
                       db_error=db_error)
    if args.json:
        print(json.dumps(doc, indent=2, sort_keys=True))
    else:
        print(render_markdown(doc), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
