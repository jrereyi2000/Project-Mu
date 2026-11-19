"""`python3 -m tools.voice_cast` — the voice cast's commands (VOICE_CAST_SCAFFOLDING_PLAN §2.6, U6).

    python3 -m tools.voice_cast cast   --season 2034 [--dsn DSN]
    python3 -m tools.voice_cast brief  --season 2034 [--out FILE] [--dry-run]
    python3 -m tools.voice_cast assign [--season S] [--limit N] [--dry-run] [--dsn DSN]
    python3 -m tools.voice_cast design --season S [--limit N] [--max-usd 2] [--dry-run] [--force] [--dsn DSN]
    python3 -m tools.voice_cast approve --picks picks.json [--approved-by JR]
    python3 -m tools.voice_cast render --person KEY --text "…" [--style S] [--max-usd 2] [--allow-unapproved]
    python3 -m tools.voice_cast report [--json]
    python3 -m tools.voice_cast listen [--out FILE] [--library PATH] [--registry PATH]
    python3 -m tools.voice_cast probe  [--live] [--out FILE]

**What each one answers.**
`cast` is who speaks in a season — a query against the database, never a maintained list — with `voice_source` per
person and `summarise`'s cap line. `brief` is one deterministic, hashed design brief per person (the input a design
call takes). `assign` gives the **stock** seats (the beat) a catalogue voice; it writes no slot and spends nothing.
`design` makes the Voice Design calls, idempotent on the brief hash, refused unless the season is the league's own
current one, and capped per run — the deferral to 2034 and the money are both mechanical, not notes in a doc.
`approve` records JR's per-voice approval from the listen page's `picks.json`. `render` speaks one line in one
person's voice through the cache, and refuses a voice JR has not approved. `report` is the registry as a table with
the spend total. `listen` writes the one-file listen-and-pick page. `probe` is the two Live-API questions, and a dry
run unless `--live` is given.

**Where the money is.** Only `design`, `assign` (a $0 ledger entry, no API call), `render` at a cache miss and
`probe --live` can spend. Everything else reads. A dry run never calls the API, and every write that costs is the
module's, not this file's: this file parses arguments, opens a connection and a client when a command needs one,
prints what the module returns, and sets the exit code. `design` and `render` both carry `--max-usd` (default $2,
plan R4) and print the estimate against it.

**Where the season comes from.** `--season` is the season being planned; when it is omitted, the league's own
`league_state.current_season` is used, and a database with no answer is an error rather than a guess. `design` is
the exception: **it requires `--season`** (plan §2.2), because a fallback to the league's current season made its
season guard always pass (audit-c1 M1). `design` also passes `league_state.current_season` as `current_season=` so
the guard can refuse a future cast — that guard is JR's deferral (2026-11-19), and `--force` is the one deliberate
way past it.

Exit codes: 0 done, 1 the run was refused or a line timed out, 2 bad input (a missing DSN, a missing person, an
unreadable registry or catalogue, an unknown season, a voice JR has not approved).
"""

import argparse
import json
import os
import sys
from pathlib import Path

from tools.voice_cast import brief as brief_module
from tools.voice_cast import design as design_module
from tools.voice_cast import listen as listen_module
from tools.voice_cast import probe as probe_module
from tools.voice_cast import registry as registry_module
from tools.voice_cast import render as render_module
from tools.voice_cast.cast import cast, summarise
from tools.voice_cast.registry import Registry, RegistryError

ROOT = Path(__file__).resolve().parents[2]

REGISTRY_ENV = "MU_VOICE_CAST_REGISTRY"
LIBRARY_ENV = "MU_VOICE_LIBRARY"

# The three things this file owns an opinion about: where the two data files live and how a Cursor is read.
DEFAULT_REGISTRY = registry_module.DEFAULT_PATH
DEFAULT_LIBRARY = design_module.LIBRARY_PATH


class CLIError(Exception):
    """Bad input: printed as one line, exit 2, never a traceback."""


# ----------------------------------------------------------------------------- shared plumbing ---
def _registry_path(args):
    """The registry file: `--registry`, else `$MU_VOICE_CAST_REGISTRY`, else `data/voice_cast/registry.json`."""
    return Path(getattr(args, "registry", None) or os.environ.get(REGISTRY_ENV) or DEFAULT_REGISTRY)


def _library_path(args):
    """The catalogue: `--library`, else `$MU_VOICE_LIBRARY`, else `data/voice_cast/library.json`."""
    return Path(getattr(args, "library", None) or os.environ.get(LIBRARY_ENV) or DEFAULT_LIBRARY)


def _year(value, *, what="season"):
    """A league year as an int, or a plain refusal. A season is never read from a half-parsed flag."""
    try:
        year = int(value)
    except (TypeError, ValueError):
        raise CLIError(f"{what} must be a year, got {value!r}") from None
    if not 1900 <= year <= 2200:
        raise CLIError(f"{what} {year} is not a plausible league year")
    return year


def _connect(dsn):
    import psycopg
    return psycopg.connect(dsn)


def _close(conn):
    try:
        conn.close()
    except Exception:                       # noqa: BLE001 - closing is never the reason a command failed
        pass


def _api_key():
    """The Gemini key the two spending paths need, from the environment or the repo `.env`."""
    from engines.gm_llm import api_key

    key = api_key()
    if not key:
        raise CLIError("GEMINI_API_KEY is not set: a real design, assignment from the API, render or probe "
                       "needs it (put it in .env or export it); --dry-run needs no key")
    return key


def _client():
    """One genai client for the calls that cost money or list the catalogue."""
    from google import genai

    return genai.Client(api_key=_api_key())


def _open(args, connect):
    """`(cursor, connection)` for a database command; the caller closes the connection."""
    dsn = getattr(args, "dsn", None) or os.environ.get("DATABASE_URL")
    if not dsn and connect is None:
        raise CLIError("no DSN: pass --dsn or set DATABASE_URL")
    try:
        conn = (connect or _connect)(dsn or "")
    except Exception as exc:                # noqa: BLE001 - a bad DSN is a bad request, not a traceback
        raise CLIError(f"cannot connect to the database: {exc}") from None
    return conn.cursor(), conn


def _row_value(row, index=0):
    """The first column of a row from either a tuple cursor or a dict-row cursor."""
    if row is None:
        return None
    if isinstance(row, dict):
        return next(iter(row.values()), None)
    if isinstance(row, (list, tuple)):
        return row[index] if len(row) > index else None
    return row


def _league_season(cur):
    """`league_state.current_season`, or None. Never the calendar year (the module's guard says why)."""
    try:
        cur.execute("SELECT current_season FROM league_state ORDER BY id LIMIT 1")
        value = _row_value(cur.fetchone())
    except Exception:                       # noqa: BLE001 - a missing table/row is "unknown", not a crash
        return None
    if value is None:
        return None
    try:
        return _year(value)
    except CLIError:                        # a league row with a nonsense season is no answer at all
        return None


def _season(args, cur):
    """`--season`, else the league's current season; a database with no answer is an error."""
    if getattr(args, "season", None) is not None:
        return _year(args.season)
    season = _league_season(cur)
    if season is None:
        raise CLIError("no --season and league_state has no current_season: pass --season")
    return season


def _design_season(args, cur):
    """`design` requires `--season` (plan §2.2): a fallback to the league's season made its guard a no-op.

    The guard compares the requested season with `league_state.current_season`. When the request fell back
    to that same row, the comparison was always true and a bare `design` spent on the 2026 cast (audit-c1
    M1). Requiring the flag makes the season a deliberate act, which is what the deferral to 2034 rests on.
    """
    if getattr(args, "season", None) is None:
        raise CLIError("design requires --season: pass the league season you mean to design "
                       "(a bare design must not fall back to the league's current season)")
    return _year(args.season)


def _current_season(cur, args):
    """The league's own season for design's guard: `league_state`, else `$MU_CURRENT_SEASON`, else None."""
    return design_module.league_current_season(explicit=_league_season(cur))


def _briefs(people):
    """One brief per cast row, keyed by `person_key`; the mapping `design_cast` and `assign` both take."""
    made = {}
    for person in people:
        made[person["person_key"]] = brief_module.brief_for(person, person.get("brief_input") or {})
    return made


def _table(headers, rows, *, indent="  "):
    """A plain fixed-width table. No dependency, no colour, and stable across a re-run."""
    cells = [[("" if value is None else str(value)) for value in row] for row in rows]
    widths = [len(str(head)) for head in headers]
    for row in cells:
        for i, value in enumerate(row):
            widths[i] = max(widths[i], len(value))

    def line(values):
        return indent + "  ".join(value.ljust(widths[i]) for i, value in enumerate(values)).rstrip()

    out = [line([str(head) for head in headers])]
    out.append(indent + "  ".join("-" * width for width in widths))
    out.extend(line(row) for row in cells)
    return "\n".join(out)


def _registry(args):
    """The registry, read fail-closed: a missing file is empty, a bad one raises (never overwritten)."""
    return Registry.load_or_new(_registry_path(args))


def _catalogue(args):
    """The catalogue from disk (`library.json`), or None so the module lists it from the client instead."""
    path = _library_path(args)
    if path.exists():
        return design_module.load_library(path)
    return None


# ------------------------------------------------------------------------------------ commands ---
def _cmd_cast(args, connect, client):
    cur, conn = _open(args, connect)
    try:
        season = _season(args, cur)
        people = cast(cur, season)
        registry = _registry(args)
        summary = summarise(people, registry)
    finally:
        _close(conn)

    print(f"voice cast — season {season}")
    if people:
        print(_table(
            ("person", "role", "team", "name", "voice_source", "persona_source"),
            [(row["person_key"], row["role"], row.get("team") or "-", row.get("display_name") or "-",
              row["voice_source"], row.get("persona_source") or "-") for row in people],
        ))
    else:
        print("  no one in the cast for this season")
    print(f"  {summary['total']} people — designed {summary['designed']}, stock {summary['stock']} "
          f"(no slot, no TTL, $0); headroom {summary['headroom']} of {design_module.CAP} stored-voice slot(s) free; "
          f"over cap: {'yes' if summary['over_cap'] else 'no'}")
    for note in getattr(people, "notes", ()):
        print(f"  note: {note}")
    return 0


def _cmd_brief(args, connect, client):
    cur, conn = _open(args, connect)
    try:
        season = _season(args, cur)
        people = cast(cur, season)
    finally:
        _close(conn)

    briefs = _briefs(people)
    payload = {"season": season, "briefs": list(briefs.values())}
    text = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    if args.dry_run:
        print(text, end="")
        print(f"# {len(briefs)} brief(s) for season {season}; dry run, nothing written", file=sys.stderr)
        return 0

    out = Path(args.out) if args.out else (ROOT / "data" / "voice_cast" / f"briefs_{season}.json")
    if not out.is_absolute():
        out = ROOT / out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    for key, made in briefs.items():
        print(f"  {key:<24} {made['brief_sha256'][:16]}  {made['register'][:60]}")
    print(f"wrote {len(briefs)} brief(s) for season {season} to {out}")
    return 0


def _cmd_assign(args, connect, client):
    """Assign a catalogue voice to every `voice_source == "stock"` person. No API spend, no slot."""
    cur, conn = _open(args, connect)
    try:
        season = _season(args, cur)
        seats = [row for row in cast(cur, season) if row.get("voice_source") == "stock"]
    finally:
        _close(conn)

    if args.limit is not None:
        if args.limit < 0:
            raise CLIError(f"--limit cannot be negative, got {args.limit}")
        seats = seats[:args.limit]
    if not seats:
        print(f"voice assign — season {season}: nothing to assign "
              f"(the cast has no stock seat within --limit; the beat may be absent)")
        return 0

    registry = _registry(args)
    catalogue = _catalogue(args)
    if catalogue is None and client is None:
        client = _client()                  # no library.json: the module lists the catalogue from the API
    briefs = _briefs(seats)

    print(f"voice assign — season {season}"
          + (" — dry run" if args.dry_run else "") + f" — {len(seats)} stock seat(s)")
    counts = {"assigned": 0, "reused": 0, "no_candidate": 0}
    if args.dry_run:
        # The same matcher and the same write path, against a throwaway copy of the registry in a temp directory:
        # a dry run reports what a real run would do and leaves the real file (and the ledger) untouched.
        import tempfile

        with tempfile.TemporaryDirectory(prefix="voice-cast-assign-") as scratch:
            copy = Registry(Path(scratch) / "registry.json",
                            {row["person_key"]: row for row in registry.rows()}, registry.spend_log())
            for person in seats:
                result = design_module.assign_stock(None, person, briefs[person["person_key"]], copy,
                                                    library=catalogue)
                counts[result["status"]] = counts.get(result["status"], 0) + 1
                _print_assign("would be " + result["status"], person, result)
    else:
        for person in seats:
            result = design_module.assign_stock(None, person, briefs[person["person_key"]], registry,
                                                library=catalogue)
            counts[result["status"]] = counts.get(result["status"], 0) + 1
            _print_assign(result["status"], person, result)
    print(f"  {counts.get('assigned', 0)} assigned, {counts.get('reused', 0)} reused, "
          f"{counts.get('no_candidate', 0)} no candidate; $0.000000 (a catalogue voice takes no slot)")
    return 0


def _print_assign(status, person, result):
    team = person.get("team") or "-"
    name = person.get("display_name") or "-"
    if result["status"] == "no_candidate":
        print(f"  {status:<20} {person['person_key']:<24} {name:<22} {team:<4} — {result.get('reason', '')}")
        return
    voice = result.get("voice_id") or "-"
    tier = result.get("matched") or ""
    extra = " ".join(part for part in (result.get("display_name"), result.get("accent"),
                                       result.get("gender"), tier) if part)
    print(f"  {status:<20} {person['person_key']:<24} {name:<22} {team:<4} {voice:<24} {extra}")


def _cmd_design(args, connect, client):
    """Voice Design calls, idempotent on the brief hash and guarded by the league's own season."""
    cur, conn = _open(args, connect)
    try:
        season = _design_season(args, cur)
        people = cast(cur, season)
        current = _current_season(cur, args)
    finally:
        _close(conn)

    registry = _registry(args)
    briefs = _briefs(people)
    if not args.dry_run and client is None:
        client = _client()
    result = design_module.design_cast(
        client,
        season,
        limit=args.limit,
        dry_run=args.dry_run,
        registry=registry,
        cast=people,
        briefs=briefs,
        force=args.force,
        current_season=current,
        max_usd=args.max_usd,
    )
    print(design_module.format_report(result))
    if result.get("status") == design_module.STATUSES_BLOCKED:
        return 1
    return 0


def _cmd_render(args, connect=None, client=None):
    """One cached line in one person's voice: the registry finds the voice, the cache decides the price.

    JR's Q3 gates this: a row with no `approved_by` is refused before a client exists, unless
    `--allow-unapproved` is given, and that render is recorded as `render-unapproved` in the ledger.
    """
    registry = _registry(args)
    row = registry.get(args.person)
    if row is None:
        raise CLIError(f"no registry row for {args.person!r}: design or assign the voice first "
                       f"(python3 -m tools.voice_cast report)")
    voice_id = row.get("voice_id")
    if not voice_id:
        raise CLIError(f"the registry row for {args.person!r} has no voice_id")
    if not row.get("approved_by") and not args.allow_unapproved:
        raise CLIError(f"the voice for {args.person!r} is not approved: approve it on the listen page "
                       f"(python3 -m tools.voice_cast approve --picks picks.json), or pass "
                       f"--allow-unapproved to use it anyway (which the ledger records)")

    style = args.style
    model = args.model
    spoken = render_module.speak(args.text)
    cache_dir = Path(args.cache_dir)
    if not cache_dir.is_absolute():
        cache_dir = ROOT / cache_dir
    cache_path = cache_dir / f"{render_module.cache_key(voice_id, spoken, style, model)}.wav"
    # A cache hit needs no key and no client; only a real synthesis does.
    if client is None and not cache_path.is_file():
        client = _client()

    result = render_module.render_cached(
        client,
        voice_id,
        args.text,
        style=style,
        model=model,
        registry=registry,
        cache_dir=args.cache_dir,
        person_key=args.person,
        allow_unapproved=args.allow_unapproved,
        max_usd=args.max_usd,
    )
    if result.get("timeout"):
        filler = "yes" if result.get("filler") else "no"
        print(f"{args.person} ({voice_id}) timed out; nothing cached; filler on disk: {filler}", file=sys.stderr)
        return 1
    print(f"rendered {args.person} ({voice_id}) — {result['path']}")
    print(f"  from_cache: {'yes' if result['from_cache'] else 'no'}")
    print(f"  approved: {'yes' if row.get('approved_by') else 'no (--allow-unapproved)'}")
    print(f"  seconds: {float(result.get('seconds') or 0.0):.3f}")
    print(f"  usd: ${float(result.get('usd') or 0.0):.6f}")
    return 0


def _cmd_approve(args, connect=None, client=None):
    """Record JR's per-voice approval from the listen page's `picks.json` (JR's Q3).

    The whole file is checked before anything is written: every pick must name a `person_key` the
    registry holds, and a pick that carries a `voice_id` must name the voice the row holds now, so a
    stale page cannot approve a voice that has since been re-designed.
    """
    picks_path = Path(args.picks)
    try:
        payload = json.loads(picks_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise CLIError(f"no picks file at {picks_path}: export picks from the listen page first") from None
    except OSError as exc:
        raise CLIError(f"cannot read {picks_path}: {exc}") from None
    except ValueError as exc:
        raise CLIError(f"{picks_path} is not valid JSON: {exc}") from None

    picks = payload.get("picks") if isinstance(payload, dict) else None
    if not isinstance(picks, list) or not picks:
        raise CLIError(f"{picks_path} carries no picks list: export picks from the listen page")
    picks = [pick for pick in picks if isinstance(pick, dict)]
    without_person = [pick for pick in picks if not pick.get("person_key")]
    if without_person:
        raise CLIError(f"{len(without_person)} pick(s) carry no person_key: a catalogue voice alone cannot be "
                       f"approved — pick the registry row it belongs to and export again")

    registry = _registry(args)
    problems = []
    for pick in picks:
        key = str(pick["person_key"])
        row = registry.get(key)
        if row is None:
            problems.append(f"{key}: no registry row")
        elif pick.get("voice_id") and str(pick["voice_id"]) != str(row.get("voice_id")):
            problems.append(f"{key}: the pick names {pick['voice_id']} but the row holds {row.get('voice_id')}")
    if problems:
        raise CLIError("refusing the picks file, nothing was approved: " + "; ".join(problems[:5]))

    approved = [registry.approve(str(pick["person_key"]), args.approved_by, voice_id=pick.get("voice_id"))
                for pick in picks]
    print(f"voice approve — {len(approved)} voice(s) approved by {args.approved_by} from {picks_path}")
    for row in approved:
        print(f"  {row['person_key']:<24} {row.get('voice_id') or '-':<24} "
              f"{'stock' if row.get('stock') else 'designed':<9} {row['approved_at']}")
    return 0


def _cmd_report(args, connect=None, client=None):
    """The registry as a table: person, role/team, voice, accent, dates, status, approval, and the spend total."""
    registry = _registry(args)
    rows = registry.rows()
    spend_log = registry.spend_log()
    spent = round(sum(float(entry.get("usd") or 0.0) for entry in spend_log), 6)

    if args.json:
        print(json.dumps({
            "registry": str(_registry_path(args)),
            "voices": rows,
            "spend": spend_log,
            "spend_usd": spent,
            "headroom": registry.headroom(),
            "cap": design_module.CAP,
        }, indent=2, ensure_ascii=False))
        return 0

    print(f"voice registry — {_registry_path(args)}")
    if rows:
        table = []
        for row in rows:
            role, team = _role_team(row.get("person_key"))
            approved = f"{row['approved_by']} {str(row.get('approved_at') or '')[:10]}".strip() \
                if row.get("approved_by") else "-"
            table.append((row["person_key"], row.get("display_name") or "-", role or "-", team or "-",
                          row.get("voice_id") or "-", "yes" if row.get("stock") else "no",
                          row.get("accent") or "-", str(row.get("created_at") or "-")[:10],
                          str(row.get("expire_time") or "-")[:10], row.get("status") or "-", approved))
        print(_table(("person", "name", "role", "team", "voice", "stock", "accent", "created", "expires",
                      "status", "approved"), table))
    else:
        print("  no voices yet")
    designed = sum(1 for row in rows if not row.get("stock"))
    stock = sum(1 for row in rows if row.get("stock"))
    entries = f"{len(spend_log)} ledger entr{'y' if len(spend_log) == 1 else 'ies'}"
    print(f"  {len(rows)} voice(s): {designed} designed, {stock} stock; headroom {registry.headroom()} of "
          f"{design_module.CAP} stored-voice slot(s) free; spend ${spent:.6f} over {entries}")
    return 0


def _cmd_listen(args, connect=None, client=None):
    """Write the one-file listen-and-pick page for the registry and the catalogue."""
    registry = _registry(args)
    path = _library_path(args)
    catalogue, note = [], None
    if path.exists():
        catalogue = design_module.load_library(path)
    else:
        note = f"no catalogue at {path}: the page lists the registry only"
    out = listen_module.write_page(args.out, registry=registry, catalogue=catalogue)
    print(f"listen page: {out}")
    print(f"  {len(registry.rows())} registry voice(s), {len(catalogue)} catalogue voice(s)")
    if note:
        print(f"  note: {note}")
    print("  open it in a browser: it needs no server (file://), and Export picks downloads picks.json")
    return 0


def _cmd_probe(args, connect=None, client=None):
    """The two Live-API questions; a dry run (no call, no file) unless `--live` is given."""
    out = args.out or probe_module.DEFAULT_OUT
    result = probe_module.probe(client=client, live=args.live, out=out)
    questions = result.get("questions") or {}
    print(f"probe — {result.get('status')}"
          + (f" — ${float(result.get('spend_usd') or 0.0):.6f}" if args.live else " (dry run, nothing spent)"))
    for name in ("text_modality", "designed_voice"):
        answer = questions.get(name) or {}
        error = f" — {answer['error']}" if answer.get("error") else ""
        print(f"  {name:<15} {answer.get('status')}{error}")
    if args.live:
        print(f"  wrote {probe_module._out_path(out)}")
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


def _role_team(person_key):
    """`owner:CAR` -> ("owner", "CAR"), `coach:CAR:HC` -> ("coach", "CAR"), `media:espn_desk` -> ("media", "")."""
    head, _, rest = str(person_key or "").partition(":")
    if head not in ("gm", "owner", "media", "coach"):
        return "", ""
    if head == "owner":
        return head, rest
    if head == "coach":
        return head, rest.split(":", 1)[0]
    return head, ""


# ---------------------------------------------------------------------------------------- main ---
def build_parser():
    parser = argparse.ArgumentParser(
        prog="python3 -m tools.voice_cast",
        description="The voice cast: who speaks, their briefs, the design calls, the registry, the listen page.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--dsn", default=os.environ.get("DATABASE_URL"),
                        help="PostgreSQL DSN (default $DATABASE_URL)")
    parser.add_argument("--registry", help=f"registry file (default $MU_VOICE_CAST_REGISTRY or {DEFAULT_REGISTRY})")
    verbs = parser.add_subparsers(dest="command", required=True)

    def shared(sub, *, dsn=True, registry=False, library=False):
        """The options that mean the same thing on every verb, so `cmd --dsn …` works as well as `--dsn … cmd`."""
        if dsn:
            sub.add_argument("--dsn", default=argparse.SUPPRESS,
                             help="PostgreSQL DSN (default $DATABASE_URL)")
        if registry:
            sub.add_argument("--registry", default=argparse.SUPPRESS, help="registry file")
        if library:
            sub.add_argument("--library", default=argparse.SUPPRESS,
                             help=f"voice catalogue (default $MU_VOICE_LIBRARY or {DEFAULT_LIBRARY})")

    cast_cmd = verbs.add_parser("cast", help="the speaking cast for a season, with the cap accounting")
    shared(cast_cmd, registry=True)
    cast_cmd.add_argument("--season", help="league season (default league_state.current_season)")

    brief_cmd = verbs.add_parser("brief", help="one deterministic, hashed design brief per person")
    shared(brief_cmd)
    brief_cmd.add_argument("--season", help="league season (default league_state.current_season)")
    brief_cmd.add_argument("--out", help="where to write the briefs (default data/voice_cast/briefs_<season>.json)")
    brief_cmd.add_argument("--dry-run", action="store_true", help="print the briefs and write nothing")

    assign_cmd = verbs.add_parser("assign", help="give the stock seats (the beat) a catalogue voice")
    shared(assign_cmd, registry=True, library=True)
    assign_cmd.add_argument("--season", help="league season (default league_state.current_season)")
    assign_cmd.add_argument("--limit", type=int, help="at most N stock seats")
    assign_cmd.add_argument("--dry-run", action="store_true",
                            help="report what would be assigned against a throwaway copy; write nothing")

    design_cmd = verbs.add_parser("design", help="Voice Design calls for the designed seats, capped and idempotent")
    shared(design_cmd, registry=True)
    design_cmd.add_argument("--season", required=False,
                            help="the league season to design (REQUIRED: a bare design is refused)")
    design_cmd.add_argument("--limit", type=int, help="at most N voices this run")
    design_cmd.add_argument("--max-usd", type=float, default=design_module.DEFAULT_MAX_USD,
                            help=f"per-run money cap (default ${design_module.DEFAULT_MAX_USD:.2f})")
    design_cmd.add_argument("--dry-run", action="store_true", help="print format_report's plan and call nothing")
    design_cmd.add_argument("--force", action="store_true",
                            help="design even when --season is not the league's current season")

    approve_cmd = verbs.add_parser("approve", help="record JR's per-voice approval from the listen page's picks.json")
    shared(approve_cmd, dsn=False, registry=True)
    approve_cmd.add_argument("--picks", required=True, help="picks.json exported by the listen page")
    approve_cmd.add_argument("--approved-by", default="JR", help="who approved them (default JR)")

    render_cmd = verbs.add_parser("render", help="one cached line in one person's voice")
    shared(render_cmd, registry=True)
    render_cmd.add_argument("--person", required=True, help="the registry's person_key, e.g. gm:4821")
    render_cmd.add_argument("--text", required=True, help="the line to speak")
    render_cmd.add_argument("--style", help="delivery style")
    render_cmd.add_argument("--model", default=render_module.DEFAULT_MODEL, help="TTS model")
    render_cmd.add_argument("--cache-dir", default=render_module.DEFAULT_CACHE_DIR, help="WAV cache directory")
    render_cmd.add_argument("--max-usd", type=float, default=design_module.DEFAULT_MAX_USD,
                            help=f"per-run money cap (default ${design_module.DEFAULT_MAX_USD:.2f})")
    render_cmd.add_argument("--allow-unapproved", action="store_true",
                            help="speak a voice JR has not approved; the ledger records it as render-unapproved")

    report_cmd = verbs.add_parser("report", help="the registry as a table, with the spend total")
    shared(report_cmd, dsn=False, registry=True)
    report_cmd.add_argument("--json", action="store_true", help="the registry and the ledger as JSON")

    listen_cmd = verbs.add_parser("listen", help="write the one-file listen-and-pick page")
    shared(listen_cmd, dsn=False, registry=True, library=True)
    listen_cmd.add_argument("--out", default=listen_module.DEFAULT_OUT, help="the HTML page to write")

    probe_cmd = verbs.add_parser("probe", help="the two Live-API questions (dry run unless --live)")
    shared(probe_cmd, dsn=False)
    probe_cmd.add_argument("--live", action="store_true", help="make the two calls (costs cents)")
    probe_cmd.add_argument("--out", help=f"where to write the answer (default {probe_module.DEFAULT_OUT})")

    return parser


HANDLERS = {
    "cast": _cmd_cast,
    "brief": _cmd_brief,
    "assign": _cmd_assign,
    "design": _cmd_design,
    "approve": _cmd_approve,
    "render": _cmd_render,
    "report": _cmd_report,
    "listen": _cmd_listen,
    "probe": _cmd_probe,
}


def main(argv=None, connect=None, client=None):
    """Run one command. `connect` (dsn -> connection) and `client` are injectable, which keeps the tests offline."""
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return HANDLERS[args.command](args, connect, client)
    except CLIError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except (RegistryError, design_module.DesignError, render_module.RenderError) as exc:
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
