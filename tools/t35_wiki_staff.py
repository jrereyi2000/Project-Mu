"""Coordinator/GM/head-coach tenure observations from Wikipedia staff tables (T-35, gap c).

No nflverse release carries coordinators or general managers (checked 2026-12-17: nflverse-data's
releases and nflreadr's loaders have no coaches/staff dataset; Pro-Football-Reference coach pages
refuse automated fetches with a Cloudflare 403). Wikipedia's team-season articles carry the staff
each season in `{{NFL final staff}}` parameters (Front Office / Head Coaches / Offensive Coaches /
Defensive Coaches), and the MediaWiki API serves the wikitext with revision ids and timestamps.

  fetch  queries en.wikipedia.org/w/api.php in batches (`action=query&prop=revisions&rvprop=
         content|ids|timestamp&redirects=1`), writes raw pages + manifest to the git-ignored
         data/history/.cache/wiki/wiki_staff_pages.json; no database, no paid API.
  build  parses the cached pages offline and writes derived CSVs with per-row source title,
         revision id/timestamp and URL under data/history/, plus a coverage/summary report.

Attribution: Wikipedia text is CC BY-SA 4.0 (https://creativecommons.org/licenses/by-sa/4.0/);
the derived files keep source_title, revision_id and revision_timestamp on every row, and
data/history/LICENSES.md records the share-alike notice. Facts (names/roles) are extracted; no
Wikipedia prose is redistributed.

Limitations (stated for T-36): the model is the page's *final* staff table. A coordinator, HC or GM
fired mid-season is often missing or replaced only by the interim, so the Wikipedia HC set is
unioned with the cached nflverse games.csv HC set (plus the curated interim overrides) when deriving
`nfl_staff_tenures_2015_2025.csv`; the role-observation CSV remains Wikipedia-only. Observations are
season-level, not mid-season date-stamped; `interim` marks an interim title in the role text. Prior-HC
experience is left-censored to the 2015-2025 window (a pre-2015 HC stint is not observed).

User-Agent: a generic research UA by default; set `MU_WIKI_USER_AGENT` to supply contact details
if desired (no personal identifier is embedded in the source).

Commands:
  python3 -m tools.t35_wiki_staff fetch [--seasons 2015-2025] [--cache-dir ...] [--refresh]
  python3 -m tools.t35_wiki_staff build [--seasons 2015-2025]
      [--out data/history/nfl_staff_2015_2025.csv]
      [--tenures data/history/nfl_staff_tenures_2015_2025.csv]
      [--report verify_output/t35/wiki_staff.md]
"""
from __future__ import annotations

import argparse
import collections
import csv
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE_DIR = os.path.join(ROOT, "data", "history", ".cache", "wiki")
CACHE_FILE = "wiki_staff_pages.json"
DEFAULT_OUT = os.path.join(ROOT, "data", "history", "nfl_staff_2015_2025.csv")
DEFAULT_TENURES = os.path.join(ROOT, "data", "history", "nfl_staff_tenures_2015_2025.csv")
DEFAULT_REPORT = os.path.join(ROOT, "verify_output", "t35", "wiki_staff.md")
DEFAULT_JSON = os.path.join(ROOT, "verify_output", "t35", "wiki_staff_summary.json")
API = "https://en.wikipedia.org/w/api.php"
USER_AGENT = os.environ.get("MU_WIKI_USER_AGENT", "project-mu-t35-research/1.0 (offline research tool)")
TODAY = "2026-12-17"

# nflverse team abbreviation -> Wikipedia franchise name; historical names applied by page_title()
TEAMS = {
    "ARI": "Arizona Cardinals", "ATL": "Atlanta Falcons", "BAL": "Baltimore Ravens",
    "BUF": "Buffalo Bills", "CAR": "Carolina Panthers", "CHI": "Chicago Bears",
    "CIN": "Cincinnati Bengals", "CLE": "Cleveland Browns", "DAL": "Dallas Cowboys",
    "DEN": "Denver Broncos", "DET": "Detroit Lions", "GB": "Green Bay Packers",
    "HOU": "Houston Texans", "IND": "Indianapolis Colts", "JAX": "Jacksonville Jaguars",
    "KC": "Kansas City Chiefs", "LA": "Los Angeles Rams", "LAC": "Los Angeles Chargers",
    "LV": "Las Vegas Raiders", "MIA": "Miami Dolphins", "MIN": "Minnesota Vikings",
    "NE": "New England Patriots", "NO": "New Orleans Saints", "NYG": "New York Giants",
    "NYJ": "New York Jets", "PHI": "Philadelphia Eagles", "PIT": "Pittsburgh Steelers",
    "SEA": "Seattle Seahawks", "SF": "San Francisco 49ers", "TB": "Tampa Bay Buccaneers",
    "TEN": "Tennessee Titans", "WAS": "Washington Commanders",
}
ROLE_COLUMNS = ("season", "team", "role", "name", "interim", "source_title", "revision_id",
                "revision_timestamp", "source_url")
TENURE_COLUMNS = ("role", "name", "team", "start_season", "end_season", "seasons", "is_interim",
                  "prior_stints", "is_new_hire", "internal_promotion", "hc_experience")
RELOCATIONS = {"OAK": "LV", "SD": "LAC", "STL": "LA"}
DEFAULT_OVERRIDES = os.path.join(ROOT, "data", "history", "nfl_hc_interim_overrides.csv")


def page_title(year, team):
    name = TEAMS[team]
    if team == "LAC" and year <= 2016:
        name = "San Diego Chargers"
    elif team == "LA" and year == 2015:
        name = "St. Louis Rams"
    elif team == "LV" and year <= 2019:
        name = "Oakland Raiders"
    elif team == "WAS":
        if year <= 2019:
            name = "Washington Redskins"
        elif year <= 2021:
            name = "Washington Football Team"
    return f"{year} {name} season"


def team_seasons(seasons):
    out = []
    for year in seasons:
        for team in sorted(TEAMS):
            out.append((year, team, page_title(year, team)))
    return out


def fetch_pages(seasons, cache_dir, refresh=False, delay=0.5, batch=40):
    """Fetch team-season wikitext via the MediaWiki API into one cached JSON document."""
    os.makedirs(cache_dir, exist_ok=True)
    path = os.path.join(cache_dir, CACHE_FILE)
    existing = {}
    manifest = {"api": API, "fetched_at": None, "license": "CC BY-SA 4.0 (Wikipedia text)",
                "user_agent": USER_AGENT, "pages": {}}
    if os.path.exists(path) and not refresh:
        with open(path, encoding="utf-8") as f:
            existing = json.load(f)
        manifest = existing.get("manifest", manifest)
    manifest["user_agent"] = USER_AGENT
    pages = dict(existing.get("pages", {}))
    wanted = team_seasons(seasons)
    titles = [t for _, _, t in wanted]
    done = set(pages)
    todo = [t for t in titles if t not in done]
    for i in range(0, len(todo), batch):
        chunk = todo[i:i + batch]
        params = {
            "action": "query", "prop": "revisions", "rvprop": "content|ids|timestamp",
            "titles": "|".join(chunk), "format": "json", "redirects": "1",
        }
        url = API + "?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.load(resp)
        norm = {x["from"]: x["to"] for x in data.get("query", {}).get("normalized", [])}
        redir = {x["from"]: x["to"] for x in data.get("query", {}).get("redirects", [])}
        by_title = {p.get("title"): p for p in data.get("query", {}).get("pages", {}).values()}
        for wanted_title in chunk:
            resolved = norm.get(wanted_title, wanted_title)
            resolved = redir.get(resolved, resolved)
            p = by_title.get(resolved)
            entry = {"requested_title": wanted_title, "resolved_title": resolved,
                     "pageid": None, "revision_id": None, "revision_timestamp": None,
                     "missing": True, "wikitext": ""}
            if p and "missing" not in p:
                revs = p.get("revisions") or []
                rev = revs[0] if revs else {}
                entry.update({
                    "pageid": p.get("pageid"), "revision_id": rev.get("revid"),
                    "revision_timestamp": rev.get("timestamp"),
                    "missing": False, "wikitext": rev.get("*") or "",
                })
            pages[wanted_title] = entry
        if delay:
            time.sleep(delay)
    manifest["fetched_at"] = manifest.get("fetched_at") or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    manifest["pages"] = {t: {"revision_id": pages[t].get("revision_id"),
                             "revision_timestamp": pages[t].get("revision_timestamp"),
                             "resolved_title": pages[t].get("resolved_title"),
                             "missing": pages[t].get("missing")}
                         for t in titles if t in pages}
    doc = {"manifest": manifest, "pages": pages}
    tmp = path + ".part"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False)
    os.replace(tmp, path)
    return doc, len(todo)


# ---------- wikitext parsing (pure) ----------

def _strip_refs(text):
    return re.sub(r"<ref[^>]*>.*?</ref>", "", text or "", flags=re.S)


def _template_body(wikitext, name="NFL final staff"):
    m = re.search(r"\{\{\s*" + re.escape(name) + r"\s*(?=[|}\n])", wikitext or "", re.I)
    if not m:
        return None
    i = m.end()
    depth, j = 2, i
    while j < len(wikitext) and depth > 0:
        if wikitext.startswith("{{", j):
            depth += 2
            j += 2
        elif wikitext.startswith("}}", j):
            depth -= 2
            j += 2
        else:
            j += 1
    return wikitext[i:j - 2]


def template_params(wikitext):
    """Top-level |Key=Value parameter blocks of the first NFL final staff template."""
    body = _template_body(wikitext)
    if body is None:
        return None
    params = {}
    cur_key, cur_lines = None, []
    brace_depth = 0
    for line in body.splitlines():
        if brace_depth == 0:
            mm = re.match(r"^\|\s*([A-Za-z][A-Za-z0-9 /_-]*?)\s*=\s*(.*)$", line)
            if mm and "=" in line[:40]:
                if cur_key is not None:
                    params[cur_key] = "\n".join(cur_lines)
                cur_key, cur_lines = mm.group(1).strip(), [mm.group(2)]
                brace_depth += line.count("{{") * 2 - line.count("}}") * 2
                continue
        if cur_key is not None:
            cur_lines.append(line)
        brace_depth += line.count("{{") * 2 - line.count("}}") * 2
        brace_depth = max(brace_depth, 0)
    if cur_key is not None:
        params[cur_key] = "\n".join(cur_lines)
    return params


def wiki_names(text):
    """Person names in a bullet's value: wiki links (display or target, without qualifier) or plain text."""
    text = _strip_refs(text or "")
    links = re.findall(r"\[\[([^\]|#]+)(?:\|([^\]]+))?\]\]", text)
    names = []
    if links:
        for target, display in links:
            n = (display or target).strip()
            n = re.sub(r"\s*\([^)]*\)$", "", n).strip()
            if n and not n.lower().startswith(("file:", "category:", "image:")):
                names.append(n)
    else:
        plain = re.sub(r"\{\{[^{}]*\}\}", "", text)
        plain = re.sub(r"\[\[([^\]|]+)\|?([^\]]*)\]\]", lambda m: m.group(2) or m.group(1), plain)
        plain = re.sub(r"<[^>]+>", "", plain)
        plain = plain.replace("'''", "").replace("''", "").strip()
        if plain:
            names.append(plain)
    return [n for n in names if n]


def _role_matches(role_lower, role):
    if role == "GM":
        return role_lower == "general manager" or role_lower.startswith("general manager ") \
            or role_lower.startswith("general manager/")
    if role == "HC":
        return role_lower in ("head coach", "interim head coach")
    if role == "OC":
        return ("offensive coordinator" in role_lower
                and not any(w in role_lower for w in ("assistant", "pass game", "run game", "quality control", "consultant")))
    if role == "DC":
        return ("defensive coordinator" in role_lower
                and not any(w in role_lower for w in ("assistant", "pass game", "run game", "quality control", "consultant")))
    return False


def classify_staff_role_entries(role_text):
    """All GM/HC/OC/DC entries a staff bullet's role text names, with an interim flag.

    Exact title tokens: HC is only a `/`-separated token exactly `head coach` or `interim head coach`
    (so "director of football/head coach administration" and "head coach research specialist" do not
    match); GM is only a `/, &, and`-separated token exactly `general manager` or `interim general
    manager` (so "assistant to the general manager", "senior assistant to general manager",
    "chief of staff/assistant to the general manager" and "assistant general manager" do not match)."""
    r = re.sub(r"\s+", " ", (role_text or "").strip().lower())
    if not r:
        return []
    entries = []
    gm_tokens = [t.strip() for t in re.split(r"\s*(?:/|&|,|\band\b)\s*", r) if t.strip()]
    if any(t in ("general manager", "interim general manager") for t in gm_tokens):
        entries.append({"role": "GM", "interim": any(t == "interim general manager" for t in gm_tokens)})
    hc_tokens = [t.strip() for t in r.split("/") if t.strip()]
    hc_tokens = [t for t in hc_tokens if t in ("head coach", "interim head coach")]
    if hc_tokens:
        entries.append({"role": "HC", "interim": any(t == "interim head coach" for t in hc_tokens)})
    interim_word = "interim" in r
    if "offensive coordinator" in r \
            and not re.search(r"(assistant|asst\.?)\s+offensive coordinator", r) \
            and "quality control" not in r and not r.startswith("assistant to") and "consultant" not in r:
        entries.append({"role": "OC", "interim": interim_word})
    if "defensive coordinator" in r \
            and not re.search(r"(assistant|asst\.?)\s+defensive coordinator", r) \
            and "quality control" not in r and not r.startswith("assistant to") and "consultant" not in r:
        entries.append({"role": "DC", "interim": interim_word})
    return entries


def classify_staff_roles(role_text):
    """All of GM/HC/OC/DC a staff bullet's role text names (dual interim HC/DC counts twice)."""
    return [e["role"] for e in classify_staff_role_entries(role_text)]


def classify_staff_role(role_text):
    """First role of classify_staff_roles (back-compat helper)."""
    roles = classify_staff_roles(role_text)
    return roles[0] if roles else None


def _staff_text(wikitext):
    body = _template_body(wikitext)
    if body is not None:
        return body
    m = re.search(r"==+\s*Staff\s*==+(.*?)(?:\n==[^=]|\Z)", wikitext or "", re.I | re.S)
    return m.group(1) if m else None


def _staff_role_bullets(wikitext):
    body = _staff_text(wikitext)
    if body is None:
        return
    for raw in body.splitlines():
        line = _strip_refs(raw).strip()
        if line.startswith("|"):
            line = line[1:].strip()
        if not line.startswith("*"):
            continue
        line = line.lstrip("*").strip()
        parts = re.split(r"\s+[–—−-]\s+|\s*[–—]\s*", line, maxsplit=1)
        if len(parts) != 2:
            continue
        role_text = re.sub(r"\{\{[^{}]*\}\}", "", parts[0])
        role_text = re.sub(r"\[\[([^\]|]+)\|?([^\]]*)\]\]", lambda m: m.group(2) or m.group(1), role_text)
        role_text = role_text.replace("'''", "").replace("''", "").strip()
        yield role_text, parts[1]


def parse_staff_detailed(wikitext):
    """Extract {role: [{"name": str, "interim": bool}]} from a team-season article's staff section."""
    if _staff_text(wikitext) is None:
        return {}
    out = {r: [] for r in ("GM", "HC", "OC", "DC")}
    for role_text, value in _staff_role_bullets(wikitext):
        entries = classify_staff_role_entries(role_text)
        if not entries:
            continue
        for entry in entries:
            role = entry["role"]
            for n in wiki_names(value):
                if not n:
                    continue
                existing = next((x for x in out[role] if x["name"] == n), None)
                if existing is None:
                    out[role].append({"name": n, "interim": bool(entry["interim"])})
                elif entry["interim"]:
                    existing["interim"] = True
    return out


def parse_staff(wikitext):
    """Extract {role: [names]} for GM/HC/OC/DC from a team-season article's staff section.

    Scans every bullet in the `{{NFL final staff}}` template (or, for articles that use a staff
    table instead, the ==Staff== section) and classifies by the role text itself, so malformed
    parameter separators or extra parameters do not drop a coach."""
    return {role: [e["name"] for e in entries] for role, entries in parse_staff_detailed(wikitext).items()}


def load_overrides(path=DEFAULT_OVERRIDES):
    """Load the curated interim HC override CSV (season, team, coach, first_week, last_week, source)."""
    if not path or not os.path.exists(path):
        return []
    out = []
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            try:
                out.append({
                    "season": int(row["season"]), "team": row["team"].strip(),
                    "coach": row["coach"].strip(), "first_week": int(row["first_week"]),
                    "last_week": int(row["last_week"]), "source": (row.get("source") or "").strip(),
                })
            except (KeyError, TypeError, ValueError):
                continue
    return out


def games_hc_team_seasons(games_rows, seasons, overrides=None):
    """{(season, team, coach): {"first_week": int, "last_week": int, "interim": bool}} from games.csv.

    Teams are normalised (OAK->LV, SD->LAC, STL->LA) and curated overrides replace the games.csv coach
    for their week range."""
    rel = RELOCATIONS
    by_override = collections.defaultdict(list)
    for ov in overrides or []:
        by_override[(int(ov["season"]), rel.get(ov["team"], ov["team"]))].append(ov)
    weeks = collections.defaultdict(set)
    for g in games_rows:
        if (g.get("game_type") or "REG").upper() != "REG":
            continue
        season = int(g["season"])
        if season not in seasons:
            continue
        week = int(float(g.get("week") or 0))
        for team_key, coach_key in (("home_team", "home_coach"), ("away_team", "away_coach")):
            team = rel.get((g.get(team_key) or "").strip(), (g.get(team_key) or "").strip())
            coach = str(g.get(coach_key) or "").strip()
            if not team or not coach:
                continue
            for ov in by_override.get((season, team), []):
                if ov["first_week"] <= week <= ov["last_week"]:
                    coach = ov["coach"]
                    break
            weeks[(season, team, coach)].add(week)
    out = {}
    for (season, team, coach), ws in weeks.items():
        out[(season, team, coach)] = {
            "first_week": min(ws), "last_week": max(ws), "interim": min(ws) > 1,
        }
    return out


def observations(pages_by_title, wanted, seasons):
    """Parsed staff rows from cached pages for the requested (season, team, title) list."""
    rows = []
    for season, team, title in wanted:
        if season not in seasons:
            continue
        p = pages_by_title.get(title)
        if not p or p.get("missing"):
            continue
        staff = parse_staff_detailed(p.get("wikitext") or "")
        rev = p.get("revision_id")
        rts = p.get("revision_timestamp")
        resolved = p.get("resolved_title") or title
        url = f"https://en.wikipedia.org/w/index.php?title={urllib.parse.quote(resolved.replace(' ', '_'))}&oldid={rev}"
        for role in ("GM", "HC", "OC", "DC"):
            for entry in staff.get(role, []):
                rows.append({
                    "season": season, "team": team, "role": role, "name": entry["name"],
                    "interim": bool(entry.get("interim")),
                    "source_title": resolved, "revision_id": rev,
                    "revision_timestamp": rts, "source_url": url,
                })
    rows.sort(key=lambda r: (r["season"], r["team"], r["role"], r["name"]))
    return rows


def derive_tenures(rows):
    """Group role observations into contiguous (role, name, team) stints; annotate hires.

    A stint is `is_interim` only when it both starts and stays an interim-role observation for one
    season (an interim retained the next season is treated as a full-time stint). Interim stints are
    not new hires and do not count as prior HC experience. `hc_experience` is left-censored to the
    observation window (2015-2025 for the committed table)."""
    by_key = collections.defaultdict(dict)
    for r in rows:
        by_key[(r["role"], r["name"], r["team"])][r["season"]] = r
    raw = []
    for (role, name, team), seasons_map in by_key.items():
        years = sorted(seasons_map)
        cur = [years[0]]
        for y in years[1:]:
            if y == cur[-1] + 1:
                cur.append(y)
            else:
                raw.append((role, name, team, cur, seasons_map))
                cur = [y]
        raw.append((role, name, team, cur, seasons_map))
    first_season = min((r["season"] for r in rows), default=None)
    stints = []
    for role, name, team, years, seasons_map in raw:
        start, end = min(years), max(years)
        interim_flags = [bool(seasons_map[y].get("interim")) for y in years]
        is_interim = all(interim_flags) and len(years) == 1
        stints.append({
            "role": role, "name": name, "team": team, "start_season": start, "end_season": end,
            "seasons": len(years), "is_interim": is_interim, "prior_stints": 0,
            "is_new_hire": False, "internal_promotion": None, "hc_experience": None,
        })
    for st in stints:
        start = st["start_season"]
        st["prior_stints"] = sum(1 for x in stints if x["name"] == st["name"] and x["role"] == st["role"]
                                 and x["end_season"] < start)
        prior_hc = sum(1 for x in stints if x["name"] == st["name"] and x["role"] == "HC"
                       and x["end_season"] < start and not x["is_interim"])
        internal = False
        if st["role"] == "HC":
            for x in stints:
                if x["name"] == st["name"] and x["team"] == st["team"] and x["role"] in ("OC", "DC") \
                        and x["end_season"] == start - 1:
                    internal = True
        st["is_new_hire"] = bool(start > first_season and not st["is_interim"])
        st["internal_promotion"] = internal if st["role"] == "HC" else None
        st["hc_experience"] = prior_hc > 0 if st["role"] == "HC" else None
    stints.sort(key=lambda s: (s["role"], s["name"], s["team"], s["start_season"]))
    return stints


def summarize(rows, tenures, seasons):
    by_season_role = {}
    for s in sorted(seasons):
        by_season_role[s] = {}
        for role in ("GM", "HC", "OC", "DC"):
            teams = {r["team"] for r in rows if r["season"] == s and r["role"] == role}
            by_season_role[s][role] = len(teams)
    hc_stints = [t for t in tenures if t["role"] == "HC" and t["is_new_hire"]]
    oc_stints = [t for t in tenures if t["role"] == "OC" and t["is_new_hire"]]
    dc_stints = [t for t in tenures if t["role"] == "DC" and t["is_new_hire"]]
    gm_stints = [t for t in tenures if t["role"] == "GM" and t["is_new_hire"]]
    interim_stints = {role: sum(1 for t in tenures if t["role"] == role and t["is_interim"])
                      for role in ("GM", "HC", "OC", "DC")}
    def share(items, pred):
        return round(sum(1 for x in items if pred(x)) / len(items), 4) if items else None
    completed_hc = [t["seasons"] for t in tenures
                    if t["role"] == "HC" and t["end_season"] < max(seasons)]
    return {
        "seasons": [min(seasons), max(seasons)],
        "rows": len(rows),
        "team_season_coverage": by_season_role,
        "roles_total": {role: sum(1 for r in rows if r["role"] == role) for role in ("GM", "HC", "OC", "DC")},
        "distinct_names": {role: len({r["name"] for r in rows if r["role"] == role})
                           for role in ("GM", "HC", "OC", "DC")},
        "new_hires": {"GM": len(gm_stints), "HC": len(hc_stints), "OC": len(oc_stints), "DC": len(dc_stints)},
        "interim_stints": interim_stints,
        "hc_retread_share": share(hc_stints, lambda t: t["hc_experience"]),
        "hc_retread_share_note": "prior full-time HC stint inside the 2015-2025 window only (left-censored)",
        "hc_internal_promotion_share": share(hc_stints, lambda t: t["internal_promotion"]),
        "oc_to_hc_share": share(hc_stints, lambda t: any(
            x["name"] == t["name"] and x["team"] == t["team"] and x["role"] in ("OC", "DC")
            and x["end_season"] >= t["start_season"] - 1 for x in tenures if x is not t)),
        "median_hc_tenure_seasons_completed": _median(completed_hc) if completed_hc else None,
    }


def _median(vals):
    vals = sorted(vals)
    if not vals:
        return None
    n = len(vals)
    return vals[n // 2] if n % 2 else round((vals[n // 2 - 1] + vals[n // 2]) / 2, 2)


def write_csv(rows, path, cols):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(cols), lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in cols})


def render_report(doc):
    lines = [
        "# T-35 coordinator / GM / HC staff observations (Wikipedia team-season staff tables)",
        "",
        f"- source: Wikipedia team-season articles `{{{{NFL final staff}}}}` via the MediaWiki API, fetched "
        f"2026-12-17; text CC BY-SA 4.0, per-row revision id/timestamp/url in the CSV",
        f"- seasons {doc['seasons'][0]}–{doc['seasons'][1]}; {doc['rows']} role rows; "
        f"distinct names GM {doc['distinct_names']['GM']}, HC {doc['distinct_names']['HC']}, "
        f"OC {doc['distinct_names']['OC']}, DC {doc['distinct_names']['DC']}",
        f"- new hires in window (excl. first observed season): {doc['new_hires']}",
        f"- HC retread share {doc['hc_retread_share']} (prior full-time HC stint inside 2015-2025 only, left-censored); "
        f"internal OC/DC→HC promotion share {doc['hc_internal_promotion_share']}; OC-to-HC same-team/prior share {doc['oc_to_hc_share']}",
        f"- interim stints (excluded from new hires/retread): {doc.get('interim_stints')}; "
        f"HC tenure table unions the Wikipedia HC set with nflverse games.csv + overrides ({doc.get('hc_union_extra_rows', 0)} extra HC rows)",
        "",
        "| Season | GM teams | HC teams | OC teams | DC teams |",
        "|---:|---:|---:|---:|---:|",
    ]
    for s, v in doc["team_season_coverage"].items():
        lines.append(f"| {s} | {v['GM']} | {v['HC']} | {v['OC']} | {v['DC']} |")
    return "\n".join(lines) + "\n"


def cmd_fetch(args):
    seasons = list(range(*_range(args.seasons)))
    doc, fetched = fetch_pages(seasons, args.cache_dir, refresh=args.refresh, delay=args.delay)
    sizes = sum(len(p.get("wikitext") or "") for p in doc["pages"].values())
    print(json.dumps({"cache": os.path.join(args.cache_dir, CACHE_FILE), "pages": len(doc["pages"]),
                      "fetched_now": fetched, "total_wikitext_bytes": sizes}, indent=2))
    return 0


def _range(spec):
    lo, hi = (int(x) for x in spec.split("-")) if "-" in spec else (int(spec), int(spec))
    return lo, hi + 1


def cmd_build(args):
    lo, hi = _range(args.seasons)
    seasons = set(range(lo, hi))
    path = os.path.join(args.cache_dir, CACHE_FILE)
    if not os.path.exists(path):
        raise SystemExit(f"missing wiki cache: {path} (run tools.t35_wiki_staff fetch first)")
    with open(path, encoding="utf-8") as f:
        doc = json.load(f)
    pages = doc.get("pages", {})
    wanted = team_seasons(seasons)
    rows = observations(pages, wanted, seasons)
    wiki_hc_keys = {(r["season"], r["team"], r["name"]) for r in rows if r["role"] == "HC"}
    extra = []
    union_source = None
    games_cache = os.path.join(ROOT, "data", "history", ".cache", "nflverse_games.csv")
    if os.path.exists(games_cache):
        with open(games_cache, newline="", encoding="utf-8") as f:
            games_rows = list(csv.DictReader(f))
        overrides = load_overrides(getattr(args, "overrides", DEFAULT_OVERRIDES))
        ghc = games_hc_team_seasons(games_rows, seasons, overrides)
        for (season, team, coach), info in sorted(ghc.items()):
            if (season, team, coach) not in wiki_hc_keys:
                extra.append({
                    "season": season, "team": team, "role": "HC", "name": coach,
                    "interim": bool(info["interim"]), "source_title": "nflverse games.csv",
                    "revision_id": "", "revision_timestamp": "", "source_url": "",
                })
        union_source = os.path.relpath(games_cache, ROOT)
    tenures = derive_tenures(rows + extra)
    write_csv(rows, args.out, ROLE_COLUMNS)
    write_csv(tenures, args.tenures, TENURE_COLUMNS)
    summary_doc = summarize(rows, tenures, seasons)
    missing_pages = [t for s, team, t in wanted if s in seasons and (t not in pages or pages[t].get("missing"))]
    summary_doc["missing_pages"] = missing_pages
    summary_doc["hc_union_extra_rows"] = len(extra)
    summary_doc["hc_union_source"] = union_source
    summary_doc["out"] = args.out
    summary_doc["tenures"] = args.tenures
    os.makedirs(os.path.dirname(os.path.abspath(args.report)), exist_ok=True)
    with open(args.report, "w", encoding="utf-8") as f:
        f.write(render_report(summary_doc))
    os.makedirs(os.path.dirname(os.path.abspath(args.json)), exist_ok=True)
    with open(args.json, "w", encoding="utf-8") as f:
        json.dump(summary_doc, f, indent=2)
    print(json.dumps({k: v for k, v in summary_doc.items() if k != "team_season_coverage"}, indent=2))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch", help="fetch Wikipedia team-season staff wikitext into the local cache")
    f.add_argument("--seasons", default="2015-2025")
    f.add_argument("--cache-dir", default=CACHE_DIR)
    f.add_argument("--delay", type=float, default=0.5)
    f.add_argument("--refresh", action="store_true")
    f.set_defaults(func=cmd_fetch)
    b = sub.add_parser("build", help="parse cached wikitext into committed staff/tenure CSVs")
    b.add_argument("--seasons", default="2015-2025")
    b.add_argument("--cache-dir", default=CACHE_DIR)
    b.add_argument("--out", default=DEFAULT_OUT)
    b.add_argument("--tenures", default=DEFAULT_TENURES)
    b.add_argument("--report", default=DEFAULT_REPORT)
    b.add_argument("--json", default=DEFAULT_JSON)
    b.add_argument("--overrides", default=DEFAULT_OVERRIDES)
    b.set_defaults(func=cmd_build)
    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
