"""Collect each draft class's source portraits from ESPN's college roster API
(DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN.md §2.6).

A real player keeps his own college photo. The class's real players are matched to an ESPN athlete by
normalised full name plus their school's team, the headshot is downloaded once, normalised to the canonical
896x1152 frame and stored with a manifest row; a player with no photo, no school match or an ambiguous
match stays `source_kind="generated"` with the reason in `source_note`, so nothing is ever invented for a
real person and nothing is guessed:

    python3 -m tools.portrait_sources collect --class-season 2030 [--players FILE] [--csv FILE] [--dry-run]

`--players FILE` is a JSON list of `{name, position, college, pgid?, player_id?}` and needs no database; with
no `--players` the class is read from `draft_prospects` (with `players.madden_pgid` through `player_id`)
on a read-only connection. `--csv FILE` (`name,school,url`) overrides the API for a player it cannot resolve.
`--dry-run` prints the plan and fetches nothing and writes nothing.

The roster API needs a browser User-Agent (the default one gets 403), so every request carries one. Every
network call is injectable (`fetch_json(url)`, `fetch_bytes(url)`) and the tests never touch the network.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import urllib.request
from datetime import date
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from PIL import Image

from headshots.portraits import normalize as portrait_normalize
from headshots.portraits import store
from pipeline.load_save import normalize_player_name

DEFAULT_DSN = "host=localhost dbname=madden user=postgres password=postgres"
#: ESPN's college list is 763 teams (measured 2026-12-14), so `limit=400` — the plan's figure — silently
#: drops 15 of 78 sampled FBS schools (Iowa, Kansas State, Miami, Oregon, Tennessee, ...) and sends their
#: players to a generated face for no reason. One request for the whole list costs ~1 MB and loses nothing.
ESPN_TEAMS_URL = "https://site.api.espn.com/apis/site/v2/sports/football/college-football/teams?limit=2000"
ESPN_ROSTER_URL = ("https://site.api.espn.com/apis/site/v2/sports/football/college-football/teams/"
                   "{team_id}/roster")
#: The API answers 403 to its own default Agent; a browser Agent gets the JSON.
BROWSER_USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                      "Chrome/126.0.0.0 Safari/537.36")
HTTP_TIMEOUT = 60
#: The last source layer written per player, for the session only (never persisted).
WRITE_ROWS: list[dict] = []
#: The image format to file extension; anything else keeps `.img` rather than guessing.
SOURCE_EXTENSIONS = {"PNG": ".png", "JPEG": ".jpg", "WEBP": ".webp", "GIF": ".gif", "BMP": ".bmp"}
SCHOOL_SUFFIXES = ("university", "college", "univ")


# --- network ---------------------------------------------------------------------------------------
def fetch_json(url: str) -> Any:
    """GET one URL as JSON with a browser User-Agent (the default Agent is refused with 403)."""
    request = urllib.request.Request(url, headers={"User-Agent": BROWSER_USER_AGENT,
                                                   "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as response:
        return json.loads(response.read().decode("utf-8"))


def fetch_bytes(url: str) -> bytes:
    """GET one URL as bytes (a headshot PNG) with the same browser User-Agent."""
    request = urllib.request.Request(url, headers={"User-Agent": BROWSER_USER_AGENT,
                                                   "Accept": "image/*,*/*"})
    with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as response:
        return response.read()


_DEFAULT_JSON = fetch_json
_DEFAULT_BYTES = fetch_bytes


def collection_year() -> int:
    """The year the photo is collected: the API carries no capture date, so this is the estimate (§2.6)."""
    return date.today().year


# --- the players -----------------------------------------------------------------------------------
def load_players_file(path: str | Path) -> list[dict]:
    """A class from a JSON list of `{name, position, college, pgid?, player_id?}` (the offline path)."""
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise SystemExit(f"portrait_sources: cannot read --players {path}: {exc}")
    except ValueError as exc:
        raise SystemExit(f"portrait_sources: --players {path} is not JSON: {exc}")
    if not isinstance(payload, list):
        raise SystemExit(f"portrait_sources: --players {path} must be a JSON list of players")
    players = []
    for index, entry in enumerate(payload):
        if not isinstance(entry, Mapping):
            raise SystemExit(f"portrait_sources: --players {path} entry {index} is not an object")
        name = entry.get("name") or entry.get("full_name")
        if not name:
            raise SystemExit(f"portrait_sources: --players {path} entry {index} has no name")
        players.append({"name": str(name), "position": entry.get("position"),
                        "college": entry.get("college"), "pgid": entry.get("pgid"),
                        "player_id": entry.get("player_id")})
    return players


def open_readonly(dsn: str):
    """A connection the server itself refuses to write on: collection only reads the class."""
    import psycopg
    return psycopg.connect(dsn, autocommit=True, options="-c default_transaction_read_only=on")


def _placeholder(conn) -> str:
    """`?` on a sqlite fixture connection, `%s` on psycopg (the CLI's own database)."""
    return "?" if type(conn).__module__.split(".")[0] == "sqlite3" else "%s"


def _missing_table(exc: Exception) -> str | None:
    """The table an error names, when the error is a missing table (psycopg or sqlite)."""
    name = getattr(getattr(exc, "diag", None), "table_name", None)
    if name:
        return str(name)
    text = str(exc)
    for pattern in (r'relation "([^"]+)" does not exist', r"no such table: ([A-Za-z0-9_.]+)"):
        found = re.search(pattern, text)
        if found:
            return found.group(1)
    return None


def read_players(conn, season: int) -> list[dict]:
    """One class from the database, read-only: `draft_prospects` plus `players.madden_pgid`."""
    query = f"""SELECT d.full_name, d.position, d.college, d.player_id, p.madden_pgid
                FROM draft_prospects d
                LEFT JOIN players p ON p.id = d.player_id
                WHERE d.draft_season = {_placeholder(conn)}
                ORDER BY d.id"""
    try:
        cursor = conn.cursor()
        cursor.execute(query, (int(season),))
        rows = cursor.fetchall()
    except Exception as exc:                      # noqa: BLE001 - a missing table is a user-facing error
        table = _missing_table(exc)
        if table:
            raise SystemExit(f"portrait_sources: the database has no `{table}` table; load the class "
                             "(or `draft_prospects`) before collecting portraits") from None
        raise
    return [{"name": row[0], "position": row[1], "college": row[2], "player_id": row[3], "pgid": row[4]}
            for row in rows]


def read_csv_overrides(path: str | Path) -> dict[str, list[dict]]:
    """`name,school,url` rows, grouped by normalised player name (the override for an unresolvable player)."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise SystemExit(f"portrait_sources: cannot read --csv {path}: {exc}")
    entries: dict[str, list[dict]] = {}
    for index, row in enumerate(csv.reader(io.StringIO(text))):
        cells = [cell.strip() for cell in row]
        if not cells or not any(cells):
            continue
        if index == 0 and normalize_player_name(cells[0]) == "name":
            continue
        if len(cells) < 3:
            raise SystemExit(f"portrait_sources: --csv {path} line {index + 1} needs name,school,url")
        name, school, url = cells[0], cells[1], cells[2]
        key = normalize_player_name(name)
        if not key:
            raise SystemExit(f"portrait_sources: --csv {path} line {index + 1} has an empty name")
        entries.setdefault(key, []).append({"name": name, "school": school, "url": url})
    return entries


def csv_override(entries: Mapping[str, list[dict]] | None, name: str, college: Any) -> tuple[dict | None, str]:
    """The CSV entry for one player: the only one for his name, or the one his school settles.

    Returns `(entry, note)`; `entry` is None when there is no row or the rows disagree, and `note` says why.
    """
    candidates = list((entries or {}).get(normalize_player_name(name)) or [])
    if not candidates:
        return None, ""
    if len(candidates) == 1:
        return candidates[0], ""
    school_keys = _school_keys(college)
    narrowed = [entry for entry in candidates if _school_keys(entry.get("school")) & school_keys]
    if len(narrowed) == 1:
        return narrowed[0], ""
    return None, f"ambiguous CSV: {len(candidates)} rows for {name!r}"


# --- ESPN ------------------------------------------------------------------------------------------
def _school_variants(text: str) -> set[str]:
    """The normalised spellings a school may be written in: as-is, `St` opened to `State`, no `University`."""
    words = normalize_player_name(text).split()
    if not words:
        return set()
    variants = {" ".join(words)}
    expanded = ["state" if word == "st" else word for word in words]
    variants.add(" ".join(expanded))
    if words[0] == "the":
        variants.add(" ".join(words[1:]))
    for suffix in SCHOOL_SUFFIXES:
        if words[-1] == suffix and len(words) > 1:
            variants.add(" ".join(words[:-1]))
            variants.add(" ".join(expanded[:-1]))
    return {variant for variant in variants if variant}


def _school_keys(name: Any) -> set[str]:
    return _school_variants(str(name or ""))


def team_entries(payload: Any) -> list[dict]:
    """The `team` objects of a teams payload, tolerant of the API's nesting."""
    entries: list[dict] = []
    if not isinstance(payload, Mapping):
        return entries
    for sport in payload.get("sports") or []:
        for league in (sport or {}).get("leagues") or []:
            for entry in (league or {}).get("teams") or []:
                if isinstance(entry, Mapping):
                    entries.append(entry)
        for entry in (sport or {}).get("teams") or []:
            if isinstance(entry, Mapping):
                entries.append(entry)
    return entries


def school_index(payload: Any) -> dict[str, list[dict]]:
    """Every spelling of every school's team → the teams it may mean (two for `Miami`, never one)."""
    index: dict[str, list[dict]] = {}
    for entry in team_entries(payload):
        team = entry.get("team") if isinstance(entry.get("team"), Mapping) else entry
        identifier = str(team.get("id") or "").strip()
        if not identifier:
            continue
        record = {"id": identifier,
                  "name": team.get("location") or team.get("displayName") or team.get("name") or identifier,
                  "display_name": team.get("displayName") or team.get("shortDisplayName") or identifier}
        seen = set()
        for field in ("location", "displayName", "shortDisplayName", "name", "abbreviation", "slug"):
            seen |= _school_keys(team.get(field))
        for key in seen:
            bucket = index.setdefault(key, [])
            if all(other["id"] != identifier for other in bucket):
                bucket.append(record)
    return index


def match_school(index: Mapping[str, list[dict]], college: Any) -> list[dict]:
    """The teams a college name may mean, deduplicated by id (empty when the list has no such school)."""
    found: list[dict] = []
    seen = set()
    for key in _school_keys(college):
        for team in index.get(key) or []:
            if team["id"] not in seen:
                seen.add(team["id"])
                found.append(team)
    return found


def roster_athletes(payload: Any) -> list[dict]:
    """An athlete list from a roster payload (ESPN groups the roster by position under `items`)."""
    athletes: list[dict] = []
    groups = payload.get("athletes") if isinstance(payload, Mapping) else None
    for entry in groups or []:
        if not isinstance(entry, Mapping):
            continue
        items = entry.get("items")
        if isinstance(items, list):
            athletes.extend(item for item in items if isinstance(item, Mapping))
        elif entry.get("fullName") or entry.get("displayName"):
            athletes.append(entry)
    return athletes


def athlete_name(athlete: Mapping) -> str:
    name = athlete.get("fullName") or athlete.get("displayName")
    if not name:
        name = f"{athlete.get('firstName') or ''} {athlete.get('lastName') or ''}".strip()
    return str(name or "")


def athlete_headshot(athlete: Mapping) -> str:
    headshot = athlete.get("headshot")
    return str(headshot.get("href") or "") if isinstance(headshot, Mapping) else ""


# --- collection ------------------------------------------------------------------------------------
def collect(season: int, players: Iterable[Mapping], *, csv_path: str | Path | None = None,
            fetch_json: Callable[[str], Any] | None = None,
            fetch_bytes: Callable[[str], bytes] | None = None,
            dry_run: bool = False, limit: int | None = None) -> dict:
    """Resolve, download and store one class's source portraits; return the report.

    Every player gets a manifest row: a photo (`source_kind="photo"`) when the API resolved him, otherwise a
    `generated` row whose `source_note` says why. `--dry-run` (dry_run=True) fetches nothing and writes
    nothing. `fetch_json` and `fetch_bytes` are the injectable network; the tests pass fakes.
    """
    season = int(season)
    get_json = fetch_json if fetch_json is not None else _DEFAULT_JSON
    get_bytes = fetch_bytes if fetch_bytes is not None else _DEFAULT_BYTES
    rows = [dict(player) for player in players]
    if limit is not None and limit >= 0:
        rows = rows[:int(limit)]
    overrides = read_csv_overrides(csv_path) if csv_path else {}

    report: dict[str, Any] = {"class_season": season, "dry_run": bool(dry_run), "players": len(rows),
                              "photo": 0, "generated": 0, "kept": 0, "errors": 0, "duplicates": [],
                              "layers": {"espn": 0, "csv": 0, "generated": 0}, "entries": []}
    if dry_run:
        for player in rows:
            report["entries"].append(_plan_entry(player, season, overrides))
        return report

    index = school_index(get_json(ESPN_TEAMS_URL))
    rosters: dict[str, list[dict]] = {}
    year = collection_year()
    used: dict[str, int] = {}

    for player in rows:
        entry = _collect_one(player, season=season, index=index, rosters=rosters,
                             get_json=get_json, get_bytes=get_bytes, overrides=overrides, year=year)
        used[entry["player_key"]] = used.get(entry["player_key"], 0) + 1
        report["entries"].append(entry)
        if entry["written"] == "kept":
            report["kept"] += 1
        elif entry["source_kind"] == "photo":
            report["photo"] += 1
        else:
            report["generated"] += 1
        report["layers"][entry["source_layer"]] = report["layers"].get(entry["source_layer"], 0) + 1
        if entry.get("error"):
            report["errors"] += 1
    # Two prospects with the same name, position and class land on one name-only key: say so, never merge
    # them silently (a class normally keys on the pgid, which cannot collide).
    report["duplicates"] = sorted(key for key, count in used.items() if count > 1)
    return report


def _plan_entry(player: Mapping, season: int, overrides: Mapping[str, list[dict]]) -> dict:
    """What a dry run prints for one player: its key, its school and where its photo would come from."""
    name = str(player.get("name") or "")
    override, note = csv_override(overrides, name, player.get("college"))
    if override:
        layer, source = "csv", override["url"]
    elif player.get("college"):
        layer, source = "espn", f"roster of {player['college']!r} ({ESPN_ROSTER_URL.format(team_id='<school>')})"
    else:
        layer, source = "generated", "no college"
    return {"player_key": store.key_for({**player, "class_season": season}), "name": name,
            "position": player.get("position"), "college": player.get("college"),
            "source_kind": "photo" if layer != "generated" else "generated",
            "source_layer": layer, "source": source, "note": note, "written": "planned"}


def _collect_one(player: Mapping, *, season: int, index: Mapping[str, list[dict]],
                 rosters: dict[str, list[dict]], get_json: Callable, get_bytes: Callable,
                 overrides: Mapping[str, list[dict]], year: int) -> dict:
    """Resolve one player, write its portrait and manifest, and return its report row."""
    name = str(player.get("name") or "")
    position = player.get("position")
    college = player.get("college")
    key = store.key_for({**player, "class_season": season})
    layer, url, note = _resolve(name, college, index, rosters, get_json, overrides)

    entry = {"player_key": key, "name": name, "position": position, "college": college,
             "source_layer": layer, "source_url": url or None, "note": note, "written": None,
             "error": None}
    if url:
        try:
            payload = get_bytes(url)
        except Exception as exc:                      # noqa: BLE001 - one bad photo must not stop the class
            note = f"download failed: {exc}"
            entry.update(source_layer="generated", source_url=None, note=note, error=str(exc))
            layer, url = "generated", None
        else:
            try:
                image = Image.open(io.BytesIO(payload))
                extension = SOURCE_EXTENSIONS.get(str(image.format or "").upper(), ".img")
                normalised = portrait_normalize.normalize_source_photo(image)
            except Exception as exc:                  # noqa: BLE001 - an unreadable photo is a miss, not a stop
                note = f"cannot read the photo: {exc}"
                entry.update(source_layer="generated", source_url=None, note=note, error=str(exc))
                layer, url = "generated", None
            else:
                directory = store.portrait_dir(key)
                directory.mkdir(parents=True, exist_ok=True)
                (directory / f"source{extension}").write_bytes(payload)
                normalised.save(directory / "normalized.png")

    fields = {"player_key": key, "name": name, "position": position, "class_season": season,
              "pgid": player.get("pgid"), "source_kind": "photo" if url else "generated",
              "photo_year": year if url else None,
              "source_url": url or None, "source_note": None if url else note,
              "route": layer if url else None}
    manifest, written = _write_manifest(key, fields, keep_archive=not url)
    entry["source_kind"] = manifest.get("source_kind") or fields["source_kind"]
    entry["source_layer"] = str(manifest.get("route") or layer) if manifest.get("source_kind") == "photo" \
        else "generated"
    entry["written"] = written
    entry["source_url"] = manifest.get("source_url")
    entry["note"] = note or manifest.get("source_note") or ""
    WRITE_ROWS.append({"player_key": key, "name": name, "position": position, "college": college,
                       "source_layer": entry["source_layer"], "source_url": entry["source_url"],
                       "note": entry["note"]})
    return entry


def _resolve(name: str, college: Any, index: Mapping[str, list[dict]], rosters: dict[str, list[dict]],
             get_json: Callable, overrides: Mapping[str, list[dict]]) -> tuple[str, str, str]:
    """The source layer, URL and reason for one player: `csv`, `espn` or `generated`."""
    override, note = csv_override(overrides, name, college)
    if override:
        return "csv", override["url"], ""
    if note:
        return "generated", "", note
    teams = match_school(index, college)
    if not teams:
        return "generated", "", f"no ESPN school match for college {college!r}"
    if len(teams) > 1:
        names = ", ".join(team["display_name"] for team in teams)
        return "generated", "", f"ambiguous school {college!r}: {names}"
    team = teams[0]
    if team["id"] not in rosters:
        rosters[team["id"]] = roster_athletes(get_json(ESPN_ROSTER_URL.format(team_id=team["id"])))
    wanted = normalize_player_name(name)
    matches = [athlete for athlete in rosters[team["id"]] if normalize_player_name(athlete_name(athlete)) == wanted]
    if not matches:
        return "generated", "", f"no athlete named {name!r} on the {team['display_name']} roster"
    if len(matches) > 1:
        return "generated", "", (f"ambiguous: {len(matches)} athletes named {name!r} on the "
                                 f"{team['display_name']} roster")
    href = athlete_headshot(matches[0])
    if not href:
        return "generated", "", (f"ESPN athlete {athlete_name(matches[0])!r} on the {team['display_name']} "
                                 "roster has no headshot")
    return "espn", href, ""


def _write_manifest(key: str, fields: dict, *, keep_archive: bool) -> tuple[dict, str]:
    """Save one manifest, keeping an archived photo when this pass found no photo.

    A source photo already in the tree is the durable supply (§2.6: a roster rollover can take it down), so a
    miss never downgrades a photo to generated: the reason goes into `source_note` and the photo stays.
    """
    try:
        existing = store.load(key)
    except FileNotFoundError:
        existing = None
    if keep_archive and existing and existing.get("source_kind") == "photo" \
            and existing.get("source_url") and any(store.portrait_dir(key).glob("source.*")):
        manifest = {**existing,
                    "source_note": f"kept archived photo; re-check: {fields.get('source_note') or 'no match'}"}
        store.save(key, manifest)
        return store.load(key), "kept"
    store.save(key, fields)
    return store.load(key), "wrote"


def write_rows() -> list[dict]:
    """The layers this session wrote (espn | csv | generated), one row per player; session-only."""
    return [dict(row) for row in WRITE_ROWS]


def reset_write_rows() -> None:
    WRITE_ROWS.clear()


# --- CLI -------------------------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m tools.portrait_sources",
        description="Collect a draft class's source portraits from ESPN's college roster API "
                    "(DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN.md §2.6).")
    sub = parser.add_subparsers(dest="command", required=True)
    collect_parser = sub.add_parser("collect", help="resolve, download and normalise one class's portraits")
    collect_parser.add_argument("--class-season", type=int, required=True,
                                help="the draft class season (e.g. 2030)")
    collect_parser.add_argument("--players", type=Path,
                                help="a JSON list of {name, position, college, pgid?, player_id?}; no database")
    collect_parser.add_argument("--csv", type=Path,
                                help="name,school,url overrides for players the API cannot resolve")
    collect_parser.add_argument("--dry-run", action="store_true",
                               help="print the plan; fetch nothing, write nothing")
    collect_parser.add_argument("--limit", type=int, help="process at most this many players")
    collect_parser.add_argument("--db", help="DSN (or database name) for the class; default DATABASE_URL")
    collect_parser.add_argument("--json", action="store_true", help="print the report as JSON")
    return parser


def resolve_dsn(db: str | None = None) -> str:
    """A DSN from --db (a DSN, or a bare database name) or DATABASE_URL; as tools/draft_class_fit reads it."""
    if not db:
        return os.environ.get("DATABASE_URL", DEFAULT_DSN)
    if "=" in db or "://" in db:
        return db
    return f"host=localhost dbname={db} user=postgres password=postgres"


def print_report(report: Mapping[str, Any]) -> None:
    """One line per player, then the counts."""
    for entry in report.get("entries") or []:
        layer = entry.get("source_layer") or "generated"
        target = entry.get("source_url") or entry.get("source")
        note = entry.get("note") or ""
        print(f"{layer:<9} {entry.get('player_key', ''):<34} {str(entry.get('name') or ''):<26} "
              f"{str(entry.get('college') or ''):<18} {note or target or ''}".rstrip())
    layers = report.get("layers") or {}
    print(f"portrait_sources: {report.get('players', 0)} players -> {report.get('photo', 0)} photos "
          f"(espn {layers.get('espn', 0)}, csv {layers.get('csv', 0)}), "
          f"{report.get('generated', 0)} generated"
          + (f", {report['kept']} archived photos kept" if report.get("kept") else "")
          + (f", {report['errors']} download errors" if report.get("errors") else "")
          + (f", duplicates {report['duplicates']}" if report.get("duplicates") else "")
          + (" [dry-run]" if report.get("dry_run") else ""))


def main(argv: list[str] | None = None, *, fetch_json: Callable[[str], Any] | None = None,
         fetch_bytes: Callable[[str], bytes] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command != "collect":
        parser.print_help()
        return 2
    if args.players:
        players = load_players_file(args.players)
    else:
        season = int(args.class_season)
        with open_readonly(resolve_dsn(args.db)) as conn:
            players = read_players(conn, season)
    report = collect(args.class_season, players, csv_path=args.csv, fetch_json=fetch_json,
                     fetch_bytes=fetch_bytes, dry_run=args.dry_run, limit=args.limit)
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print_report(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
