"""Contracts, cash and cap proxies from OTC via nflverse (T-35, gap d).

Public source: nflverse-data release `contracts/historical_contracts.parquet` — "Historical Contract
Data from OverTheCap.com" (https://overthecap.com, redistributed by nflverse under the
nflverse-data repository CC-BY-4.0; release timestamp embedded in the parquet metadata and
manifest). Each player contract carries:
  top level: year_signed, years, value, apy, guaranteed, apy_cap_pct, inflated_value/apy/guaranteed
  season_history: per league year — team, base_salary, prorated_bonus, option_bonus, roster_bonus,
      guaranteed_salary, cap_number, cap_percent, cash_paid, workout_bonus, per_game_roster_bonus,
      other_bonus (all $ millions)
  contract_history: per contract event — team, contract_type (Drafted/UDFA/UFA/SFA/Extension/
      Practice/...), status (Active/Expired/Terminated/Extended/Renegotiated/...), year_signed,
      yrs, total, apy, guarantees

What is real vs approximation:
  * cap_number / cap_percent / cash_paid are OTC's contract-accounting numbers, not audited club
    cash flows; season_history repeats across duplicate contract rows, so rows are deduplicated on
    (season, team, player) before summing (2026-12-17 run: 27,839 unique player-team-seasons).
  * OTC's season_history attributes almost every player-season to a single team (only 2 of 27,839
    player-seasons appear on two teams in the 2015-2025 run), so a traded player's cap sits with
    one club and dead money left on the old club is mostly absent; per-team cash_to_cap is noisy
    for trade-heavy clubs. Team names are mapped from OTC nicknames to nflverse abbreviations
    (Washington's Redskins/Football Team/Commanders variants all become WAS) so the team key is
    stable and joins the other T-35 CSVs.
  * The sum covers players OTC tracks (active/retired contracts), ~80-85% of the official cap in
    2015-2025; cap_percent implies an effective league cap within ~1-5% of the official NFL cap
    (2020 is the widest at about +4.8%).
  * No public dataset publishes club facility-ledger spending: this tool does NOT fabricate one.
    docs/reference/T35_DATA_GAPS_RESEARCH.md records the proxy options (public subsidy trackers
    and news curation) and leaves facility spending REPORT_ONLY.
  * OTC terms prohibit systematic retrieval/redistribution without consent: keep raw parquet
    git-ignored; do not publish/distribute these aggregates outside the private repo without JR's
    ruling (data/history/LICENSES.md).

Commands (build needs pyarrow; run with the repo .venv):
  .venv/bin/python -m tools.t35_contracts_cash fetch [--refresh]
  .venv/bin/python -m tools.t35_contracts_cash build [--cache file.parquet]
      [--out data/history/nfl_team_cash_cap_2015_2025.csv]
      [--contracts data/history/nfl_contracts_by_type_2015_2025.csv]
      [--report verify_output/t35/contracts_cash.md]
"""
from __future__ import annotations

import argparse
import collections
import csv
import datetime as dt
import json
import os
import statistics
import sys
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE_DIR = os.path.join(ROOT, "data", "history", ".cache")
CACHE_PARQUET = os.path.join(CACHE_DIR, "nflverse_historical_contracts.parquet")
CACHE_MANIFEST = os.path.join(CACHE_DIR, "nflverse_historical_contracts.manifest.json")
URL = "https://github.com/nflverse/nflverse-data/releases/download/contracts/historical_contracts.parquet"
TIMESTAMP_URL = "https://github.com/nflverse/nflverse-data/releases/download/contracts/timestamp.json"
USER_AGENT = "project-mu-t35-research/1.0"
DEFAULT_OUT = os.path.join(ROOT, "data", "history", "nfl_team_cash_cap_2015_2025.csv")
DEFAULT_CONTRACTS = os.path.join(ROOT, "data", "history", "nfl_contracts_by_type_2015_2025.csv")
DEFAULT_REPORT = os.path.join(ROOT, "verify_output", "t35", "contracts_cash.md")

# Official NFL salary cap per club ($M), NFL Football Operations "NFL Salary Cap" page
# (https://operations.nfl.com/calendar-events/nfl-free-agency/nfl-salary-cap, accessed 2026-12-17)
OFFICIAL_CAP = {
    2015: 143.28, 2016: 155.27, 2017: 167.0, 2018: 177.2, 2019: 188.2, 2020: 198.2,
    2021: 182.5, 2022: 208.2, 2023: 224.8, 2024: 255.4, 2025: 279.2,
}
FUTURE_YEARS = {2026, 2027}

# OTC season_history team nickname -> nflverse abbreviation (stable across Washington name changes)
TEAM_ABBR = {
    "49ers": "SF", "Bears": "CHI", "Bengals": "CIN", "Bills": "BUF", "Broncos": "DEN",
    "Browns": "CLE", "Buccaneers": "TB", "Cardinals": "ARI", "Chargers": "LAC", "Chiefs": "KC",
    "Colts": "IND", "Commanders": "WAS", "Cowboys": "DAL", "Dolphins": "MIA", "Eagles": "PHI",
    "Falcons": "ATL", "Giants": "NYG", "Jaguars": "JAX", "Jets": "NYJ", "Lions": "DET",
    "Packers": "GB", "Panthers": "CAR", "Patriots": "NE", "Raiders": "LV", "Rams": "LA",
    "Ravens": "BAL", "Redskins": "WAS", "Saints": "NO", "Seahawks": "SEA", "Steelers": "PIT",
    "Texans": "HOU", "Titans": "TEN", "Vikings": "MIN", "Washington": "WAS",
}


def team_abbr(name):
    """Map an OTC team nickname to the nflverse abbreviation (unknown keys pass through stripped)."""
    key = str(name or "").strip()
    return TEAM_ABBR.get(key, key)

TEAM_COLUMNS = (
    "season", "team", "players", "cap_musd", "cash_musd", "cash_to_cap", "implied_cap_musd",
    "official_cap_musd", "cap_share_official", "cash_ratio_official",
)
CONTRACT_COLUMNS = (
    "year_signed", "contract_type", "n", "total_value_musd", "median_apy_musd", "p90_apy_musd",
    "total_guaranteed_musd",
)


def _f(v):
    if v is None or v == "" or str(v).lower() == "nan":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def flatten_contracts(records, years=(2015, 2025)):
    """Flatten top-level contract records + season_history into player-team-season rows (pure).

    Each record is a dict with otc_id/gsis_id/player/position/team and season_history rows.
    Returns (rows, duplicate_groups, conflicting_groups) after dedupe on
    (season, team, player_key) where player_key is gsis_id when present else otc_id."""
    lo, hi = years
    kept = {}
    duplicates = 0
    conflicts = set()
    for rec in records:
        otc = rec.get("otc_id")
        gsis = rec.get("gsis_id")
        key_player = f"gsis:{gsis}" if gsis else f"otc:{otc}"
        for sh in rec.get("season_history") or []:
            year = _f(sh.get("year"))
            if year is None:
                continue
            y = int(year)
            if not (lo <= y <= hi):
                continue
            team = sh.get("team")
            if not team:
                continue
            row = {
                "season": y, "team": team_abbr(team), "otc_id": otc, "player_key": key_player,
                "gsis_id": gsis or "", "player": rec.get("player") or "",
                "position": rec.get("position") or "",
                "cap_musd": _f(sh.get("cap_number")) or 0.0,
                "cash_musd": _f(sh.get("cash_paid")) or 0.0,
                "cap_percent": _f(sh.get("cap_percent")),
            }
            k = (y, row["team"], key_player)
            if k in kept:
                duplicates += 1
                old = kept[k]
                if (old["cap_musd"], old["cash_musd"]) != (row["cap_musd"], row["cash_musd"]):
                    conflicts.add(k)
                continue
            kept[k] = row
    rows = sorted(kept.values(), key=lambda r: (r["season"], r["team"], r["player_key"]))
    return rows, duplicates, len(conflicts)


def team_season_summary(rows, official_cap=None):
    """Per (season, team) cap/cash totals, cash-to-cap ratio, implied cap and official-cap coverage."""
    official_cap = official_cap or OFFICIAL_CAP
    groups = collections.defaultdict(list)
    for r in rows:
        groups[(r["season"], r["team"])].append(r)
    out = []
    for (season, team), rs in sorted(groups.items()):
        cap = sum(r["cap_musd"] for r in rs)
        cash = sum(r["cash_musd"] for r in rs)
        implied = [r["cap_musd"] / r["cap_percent"] for r in rs
                   if r.get("cap_percent") and r["cap_percent"] > 0 and r["cap_musd"] > 0]
        off = official_cap.get(season)
        out.append({
            "season": season, "team": team, "players": len(rs),
            "cap_musd": round(cap, 2), "cash_musd": round(cash, 2),
            "cash_to_cap": round(cash / cap, 4) if cap else None,
            "implied_cap_musd": round(statistics.median(implied), 2) if implied else None,
            "official_cap_musd": off,
            "cap_share_official": round(cap / off, 4) if off else None,
            "cash_ratio_official": round(cash / off, 4) if off else None,
        })
    return out


def flatten_contract_events(records, years=(2015, 2025)):
    """Deduplicated contract-event rows from nested contract_history (for signings/extensions)."""
    lo, hi = years
    seen = set()
    out = []
    for rec in records:
        otc = rec.get("otc_id")
        for ch in rec.get("contract_history") or []:
            y = _f(ch.get("year_signed"))
            if y is None or not (lo <= int(y) <= hi):
                continue
            row = {
                "otc_id": otc, "year_signed": int(y), "team": ch.get("team") or "",
                "contract_type": (ch.get("contract_type") or "Unknown").strip(),
                "status": (ch.get("status") or "Unknown").strip(),
                "yrs": _f(ch.get("yrs")), "total": _f(ch.get("total")) or 0.0,
                "apy": _f(ch.get("apy")) or 0.0, "guarantees": _f(ch.get("guarantees")) or 0.0,
            }
            key = (row["otc_id"], row["year_signed"], row["team"], row["contract_type"],
                   row["status"], row["yrs"], round(row["total"], 4), round(row["apy"], 4))
            if key in seen:
                continue
            seen.add(key)
            out.append(row)
    return out


def _p90(vals):
    vals = sorted(v for v in vals if v is not None)
    if not vals:
        return None
    idx = min(len(vals) - 1, max(0, int(round(0.9 * (len(vals) - 1)))))
    return vals[idx]


def contract_summary(events):
    """Group contract events by (year_signed, contract_type) with APY shape."""
    groups = collections.defaultdict(list)
    for e in events:
        if e["contract_type"] == "Practice":
            continue
        groups[(e["year_signed"], e["contract_type"])].append(e)
    out = []
    for (year, ctype), es in sorted(groups.items()):
        apys = [e["apy"] for e in es if e["apy"] > 0]
        out.append({
            "year_signed": year, "contract_type": ctype, "n": len(es),
            "total_value_musd": round(sum(e["total"] for e in es), 2),
            "median_apy_musd": round(statistics.median(apys), 3) if apys else None,
            "p90_apy_musd": round(_p90(apys), 3) if apys else None,
            "total_guaranteed_musd": round(sum(e["guarantees"] for e in es), 2),
        })
    return out


def load_parquet_records(path):
    """Read historical_contracts.parquet into plain dicts (needs pyarrow; run with .venv/python)."""
    import pyarrow.parquet as pq
    table = pq.read_table(path, columns=["otc_id", "gsis_id", "player", "position", "team",
                                         "season_history", "contract_history"])
    cols = {name: table.column(name).to_pylist() for name in table.column_names}
    n = table.num_rows
    records = []
    for i in range(n):
        records.append({
            "otc_id": cols["otc_id"][i], "gsis_id": cols["gsis_id"][i],
            "player": cols["player"][i], "position": cols["position"][i],
            "team": cols["team"][i], "season_history": cols["season_history"][i] or [],
            "contract_history": cols["contract_history"][i] or [],
        })
    return records


def write_csv(rows, path, cols):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(cols), lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow({k: ("" if r.get(k) is None else r.get(k)) for k in cols})


def render_report(doc):
    lines = [
        "# T-35 contracts / cash / cap proxies (OTC via nflverse)",
        "",
        "- source: nflverse-data release `contracts/historical_contracts.parquet` (Historical Contract Data "
        "from OverTheCap.com), fetched 2026-12-17; nflverse-data CC-BY-4.0; OTC owns the underlying data",
        f"- flattened player-team-season rows after dedupe: **{doc['rows']:,}** "
        f"(dropped {doc['duplicates']:,} duplicate rows; {doc['conflicts']} conflicting keys)",
        f"- contract events 2015-2025 (non-Practice in summary): {doc['contract_events']:,}",
        f"- player-seasons on more than one team: {doc.get('multi_team_player_seasons', 0)}; OTC attributes "
        "almost every traded player-season to one club, so dead money on the old club is mostly absent "
        "and per-team cash_to_cap is noisy for trade-heavy clubs",
        "",
        "| Season | Official cap | Median implied cap (cap/cap%) | Sum of team cap / (32×official) | "
        "Mean team cash-to-cap | Teams |",
        "|---:|---:|---:|---:|---:|---:|",
    ]
    for r in doc["season_validation"]:
        lines.append(
            f"| {r['season']} | {r['official_cap_musd']:.2f} | "
            f"{r['median_implied_cap_musd'] if r['median_implied_cap_musd'] is not None else '—'} | "
            f"{r['cap_vs_official']:.1%} | {r['mean_cash_to_cap']:.1%} | {r['teams']} |")
    lines += [
        "",
        "`cap_number`/`cash_paid` are OTC contract-accounting numbers (contract-year cap charge and "
        "cash paid), not audited club cash flows; coverage is the contracts OTC tracks. No public "
        "facility-ledger dataset exists — see docs/reference/T35_DATA_GAPS_RESEARCH.md (gap d).",
    ]
    return "\n".join(lines) + "\n"


def cmd_fetch(args):
    os.makedirs(CACHE_DIR, exist_ok=True)
    if args.refresh or not os.path.exists(CACHE_PARQUET):
        req = urllib.request.Request(URL, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = resp.read()
        tmp = CACHE_PARQUET + ".part"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, CACHE_PARQUET)
    ts = None
    try:
        req = urllib.request.Request(TIMESTAMP_URL, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=30) as resp:
            ts = resp.read().decode("utf-8", "replace").strip()
    except Exception:
        pass
    manifest = {
        "url": URL, "timestamp_url": TIMESTAMP_URL, "fetched_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": "Historical Contract Data from OverTheCap.com", "release_timestamp": ts,
        "license": "nflverse-data CC-BY-4.0; underlying data OverTheCap.com",
        "bytes": os.path.getsize(CACHE_PARQUET),
    }
    with open(CACHE_MANIFEST, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)
    print(json.dumps(manifest, indent=2))
    return 0


def cmd_build(args):
    try:
        records = load_parquet_records(args.cache)
    except ImportError as exc:
        raise SystemExit("building requires pyarrow: run with .venv/bin/python -m tools.t35_contracts_cash build") from exc
    lo, hi = (int(x) for x in args.years.split("-"))
    rows, dups, conflicts = flatten_contracts(records, years=(lo, hi))
    team_rows = team_season_summary(rows)
    events = flatten_contract_events(records, years=(lo, hi))
    c_rows = contract_summary(events)
    teams_by_player_season = collections.defaultdict(set)
    for r in rows:
        teams_by_player_season[(r["season"], r["player_key"])].add(r["team"])
    multi_team = sum(1 for ts in teams_by_player_season.values() if len(ts) > 1)
    write_csv(team_rows, args.out, TEAM_COLUMNS)
    write_csv(c_rows, args.contracts, CONTRACT_COLUMNS)
    # season validation table
    season_validation = []
    for season in range(lo, hi + 1):
        tr = [r for r in team_rows if r["season"] == season]
        if not tr:
            continue
        off = OFFICIAL_CAP.get(season)
        implied = [r["implied_cap_musd"] for r in tr if r["implied_cap_musd"]]
        cap_sum = sum(r["cap_musd"] for r in tr)
        c2c = [r["cash_to_cap"] for r in tr if r["cash_to_cap"] is not None]
        season_validation.append({
            "season": season, "official_cap_musd": off,
            "median_implied_cap_musd": round(statistics.median(implied), 2) if implied else None,
            "cap_vs_official": round(cap_sum / (32 * off), 4) if off else None,
            "mean_cash_to_cap": round(sum(c2c) / len(c2c), 4) if c2c else None,
            "teams": len(tr),
        })
    doc = {
        "rows": len(rows), "duplicates": dups, "conflicts": conflicts,
        "contract_events": len(events), "multi_team_player_seasons": multi_team,
        "season_validation": season_validation,
        "out": args.out, "contracts": args.contracts,
    }
    os.makedirs(os.path.dirname(os.path.abspath(args.report)), exist_ok=True)
    with open(args.report, "w", encoding="utf-8") as f:
        f.write(render_report(doc))
    print(render_report(doc))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch", help="download the nflverse/OTC contracts parquet into the cache")
    f.add_argument("--refresh", action="store_true")
    f.set_defaults(func=cmd_fetch)
    b = sub.add_parser("build", help="build committed cash/cap and contract-summary CSVs")
    b.add_argument("--cache", default=CACHE_PARQUET)
    b.add_argument("--years", default="2015-2025")
    b.add_argument("--out", default=DEFAULT_OUT)
    b.add_argument("--contracts", default=DEFAULT_CONTRACTS)
    b.add_argument("--report", default=DEFAULT_REPORT)
    b.set_defaults(func=cmd_build)
    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
