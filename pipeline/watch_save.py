"""
pipeline/watch_save.py: Debounced save watcher daemon for Madden NFL PC franchise saves
(docs/done/PC_MIGRATION_PLAN.md §5.2, docs/done/PRE_PC_WORK.md §4).

Watches a directory for CAREER-* save files, debounces write bursts from Madden,
snapshots the save via pc_save_reader.mjs, routes it to its franchise's database, and runs
the weekly ingestion pipeline there:
  load_save (--commit) -> engines -> league office -> newsroom articles -> next week's mod pack

Madden autosaves after Advance Week, so no manual save is needed. After the load and the weekly engines, the league
office (pipeline.league_office.run, stage auto) runs in the same child process on the save just ingested, so the
articles can report its moves. It replaces the save (a verified write); that write keeps the season and week, so it is
never ingested again as a new week (classify_week: same_week; the daemon also remembers the league office's output
sha256 and skips its own write without reading it). Offseason stops have no current week: with the league office on,
an offseason save is ingested (load, league office; no engines, no articles) when league_office_runs has no WRITTEN or
PLANNED run for its stage yet. A league office failure is logged and notified and the articles still run; a run that
needs recovery names `python3 -m pipeline.league_office --recover <run_id>`. While Madden27.exe runs the league office
refuses to replace the save unless LEAGUE_OFFICE_FRANCHISE_CLOSED=1 is set (JR sets it when he works at Madden's main
menu with the franchise closed); without it the refusal is logged, not fatal, and the daemon retries the league office
on the same snapshot once Madden27.exe has closed (dropped if the save changed in the meantime). The league office is
not run on the load that first seeds a franchise (run `python3 -m pipeline.league_office setup` first) or on a forced
re-load of a week already loaded.

Each franchise has its own database (db/franchises.py), found by the save's Franchise.LeagueID, so
saves from several franchises can share the folder and every save slot of one franchise lands in the
same database. A new franchise is only set up with --auto-init: its database is created, built from
db/init_db.sql, seeded by db/seed_clean_db.py with the save's season and week, and stamped with the
league id. A database that already has data is never seeded again; --reseed drops and recreates one
franchise's database and needs --confirm-reseed <its database name>. The load, engines and articles
run in a child process with DATABASE_URL set to the franchise's database, since most modules read
DATABASE_URL when they are imported.

Usage:
  python3 -m pipeline.watch_save [PATH] [OPTIONS]

Options:
  PATH                     Save file or directory to watch (default: MADDEN_SAVES_DIR or ".")
  --saves-dir DIR          Directory to watch for CAREER-* files
  --pattern GLOB           Pattern for save files (default: "CAREER-*")
  --debounce SECONDS       Debounce wait time in seconds (default: 10)
  --poll-interval SECONDS  Polling interval for daemon loop (default: 2)
  --once                   Process the newest save once and exit
  --dry-run                Load without commit, skip engines, league office and articles; never creates or seeds a
                           database
  --no-articles            Run loader and engines, skip newsroom articles
  --no-league-office       Don't run the league office after the weekly engines
  --league-office-dry-run  Run the league office with dry_run=True (plan only: no save write, nothing acknowledged)
  --no-engines             Run the loader only (no engines, no articles)
  --season N               Override season year (default: save's calendar year)
  --force                  Proceed even if week is same as or older than league_state
  --auto-init              Create and seed the database of a franchise seen for the first time; with --dsn, create
                           and seed a madden_tune_* database from a CAREER-TUNE* clone (no registry entry)
  --franchise-name NAME    Name for a new franchise (its database becomes madden_<name>)
  --user-team TEAMS        Comma-separated user-controlled team abbreviations for a new franchise (e.g. IND)
  --reseed                 Drop and recreate this franchise's database, then seed it (--once only); with a
                           madden_tune_* --dsn it is the tuning reset path
  --confirm-reseed DB      Required with --reseed: the database name being dropped
  --dsn DSN                Load into this database instead of routing by franchise (tests, one-off loads)
  --allow-tune-save        Process CAREER-TUNE* clones (default: ignored; the same is implied by a --dsn that
                           names a madden_tune_* database)
  --lock-file PATH         Custom lock file path (default: captures/.weekly_run.lock)
  --no-freeze              Don't freeze the database + save after the ingest (pipeline/weekly_freeze.py)

After every committed ingest (a week, an offseason stage or the seeding load) the database and the save are frozen
together into MU_FREEZE_DIR/<db>/<label>/ (pipeline/weekly_freeze.py); a league office retry re-freezes the same
label once it has replaced the save, so the pair stays in sync. A freeze failure is logged and notified, never fatal.
"""
import argparse
import datetime
import fcntl
import glob
import hashlib
import json
import os
import signal
import subprocess
import sys
import shutil
import time
import traceback
from contextlib import contextmanager

from db import franchises
from pipeline.load_save import current_week
from pipeline.notify import env, notify as send_notify
from pipeline import weekly_freeze
from pipeline.weekly_engines import (
    run_offseason_start_engines,
    run_weekly_engines,
    step_articles,
    step_preseason_engines,
    step_rookie_headshots,
    WeekStopped,
)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CAPTURES = os.path.join(ROOT, "captures")
# The press child's logs live beside the watcher's run folders, under the output root it already owns (git-ignored).
PRESS_LOG_DIR = os.path.join(CAPTURES, "logs")
READER_SCRIPT = os.path.join(ROOT, "pipeline", "save_reader", "pc_save_reader.mjs")
DEFAULT_LOCK_PATH = os.path.join(CAPTURES, ".weekly_run.lock")
DEFAULT_DEBOUNCE = 10
DEFAULT_POLL_INTERVAL = 2
# Set by JR when Madden27.exe sits at its main menu with the franchise closed (pipeline.league_office reads it too).
FRANCHISE_CLOSED_ENV = "LEAGUE_OFFICE_FRANCHISE_CLOSED"
LO_RESULT = "league_office_result.json"
# Tuning clones carry the real franchise's LeagueID, so ingesting one into the routed database would mix a
# disposable tuning season into the live league (CLOSE_OUT_CHECKLIST P1-24). The watcher ignores them; a tuning
# DB destination (`--dsn madden_tune_*`) or --allow-tune-save opts in for P2-04's deliberate tuning ingest.
TUNE_SAVE_PREFIX = "CAREER-TUNE"   # no trailing hyphen: Madden's Save As cannot type one (M-0140)
TUNE_DB_PREFIX = "madden_tune_"


class WatcherError(Exception):
    """Base error for watch_save daemon."""
    pass


class LockError(WatcherError):
    """Raised when unable to acquire the run lock."""
    pass


def is_tuning_save(path):
    return os.path.basename(str(path)).upper().startswith(TUNE_SAVE_PREFIX)


def is_tuning_db(db):
    return str(db or "").lower().startswith(TUNE_DB_PREFIX)


def check_tuning_destination(save_name, db):
    """Refuse a tuning clone whose destination is not a tuning database (defence in depth)."""
    if is_tuning_save(save_name) and not is_tuning_db(db):
        raise WatcherError(f"{os.path.basename(save_name)} is a CAREER-TUNE* clone; it is only ingested into "
                           f"a {TUNE_DB_PREFIX}* database (got {db})")


def log(msg):
    print(f"[{datetime.datetime.now():%H:%M:%S}] [watch_save] {msg}", flush=True)


def _write_universe_json(path, record):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(record, sort_keys=True, indent=1, ensure_ascii=False) + "\n")


def register_tuning_universe(dsn, snapshot, save_season=None, log_fn=log, connect=None, out_path=None):
    """Idempotently register a personality lifecycle universe in a tuning database from its snapshot.

    Implements JR's 2026-11-13 ruling for tuning DBs: without a `persona_lifecycle_universes` row,
    relationship producers hold every envelope as `universe_unregistered` and league-office personality
    adapters raise `StageError`. Registers only when the lifecycle tables exist and the league has no
    universe yet; never creates player/staff profiles and never raises on failure. `start_season` anchors
    to `snapshot['season']['calendar_year']` (falling back to `save_season`, then 2026) so `--season`
    overrides cannot desync it from the hashed snapshot. When `out_path` is provided, writes the active
    universe record JSON there on both `registered` and `exists`.
    """
    if not snapshot or not isinstance(snapshot, dict):
        log_fn("Personality: no snapshot; skipping lifecycle universe registration.")
        return None
    league_id = (snapshot.get("franchise") or {}).get("league_id")
    if league_id is None:
        log_fn("[WARN] Personality: snapshot has no franchise.league_id; skipping lifecycle universe registration.")
        return None
    snap_season = (snapshot.get("season") or {}).get("calendar_year")
    if snap_season is not None and save_season is not None and int(save_season) != int(snap_season):
        log_fn(f"[WARN] Personality: --season {save_season} differs from snapshot calendar_year {snap_season}; "
               f"anchoring universe start_season to snapshot ({snap_season}).")
    season_val = snap_season if snap_season is not None else save_season
    start_season = int(season_val) if season_val is not None else 2026
    try:
        if connect is None:
            import psycopg
            connect = psycopg.connect
        from personality import lifecycle as L, lifecycle_store as LS
        with connect(dsn) as conn:
            with conn.cursor() as cur:
                if not LS.available(cur):
                    conn.rollback()
                    log_fn("Personality: lifecycle tables not migrated; skipping universe registration.")
                    return None
                existing = LS.universe_for_league(cur, league_id)
                if existing is not None:
                    conn.rollback()
                    if out_path:
                        _write_universe_json(out_path, existing)
                    return {"status": "exists", "universe_id": existing["universe_id"]}
                snap_sha = L.snapshot_sha256(snapshot)
                universe = L.new_universe(str(league_id), snap_sha, start_season=start_season)
                receipt = LS.import_universe(cur, universe, league_id=str(league_id), snapshot_sha256=snap_sha)
            conn.commit()
        if out_path:
            _write_universe_json(out_path, universe)
        log_fn(f"Personality: registered lifecycle universe {receipt['universe_id']} for league {league_id}.")
        return {"status": "registered", "universe_id": receipt["universe_id"]}
    except Exception as e:      # noqa: BLE001 - a universe setup error must not fail the ingest
        log_fn(f"[WARN] could not register lifecycle universe: {e}")
        return None


def setup_tuning_dsn(db, dsn, save_name, save_season, save_week, auto_init=False, reseed=False,
                     confirm_reseed=None, dry_run=False, log_fn=log, league_id=None, snapshot=None,
                     save_sha256=None, run_folder=None):
    """Creates, seeds or resets the madden_tune_* database an explicit --dsn bypasses routing for.

    Tuning clones deliberately get no registry entry: the registry is keyed by LeagueID and every clone carries
    the live franchise's, so registering one would collide with the live franchise. `league_id` is only stamped
    into league_state (the personality universe key). When this call seeds an empty/reseeded database, it also
    registers a lifecycle universe idempotently (`register_tuning_universe`) and writes `universe.json` into
    `run_folder` when given; non-seeding tuning ingests register in `process_save` only once the ingest passes
    all guards and no-op checks. Returns "seeded" when this call created and seeded the database (the load that
    follows is the first one), "no_op" when a dry run would have needed to set it up, else False.
    """
    universe_out = os.path.join(run_folder, "universe.json") if run_folder else None
    reg_kw = {"out_path": universe_out} if universe_out else {}
    if not (auto_init or reseed):
        return False
    if not is_tuning_db(db) or not is_tuning_save(save_name):
        raise WatcherError(f"--auto-init/--reseed with --dsn is only for a CAREER-TUNE* clone into a "
                           f"{TUNE_DB_PREFIX}* database (got {os.path.basename(save_name)} -> {db})")
    if reseed:
        if confirm_reseed != db:
            raise WatcherError(f"--reseed drops {db}; pass --confirm-reseed {db} to confirm.")
        if dry_run:
            raise WatcherError("--reseed can't be combined with --dry-run.")
        log_fn(f"Reseed: dropping {db}...")
        franchises.drop_db(db)
    if not franchises.db_exists(db):
        if dry_run:
            log_fn(f"Dry run: would create and seed {db}.")
            return "no_op"
        log_fn(f"Creating tuning database {db}...")
        franchises.create_db(db)
    if franchises.db_state(dsn) == "empty":
        if dry_run:
            log_fn(f"Dry run: would seed {db}.")
            return "no_op"
        initial_week = save_week if save_week is not None else 1
        log_fn(f"Seeding tuning database {db} for season {save_season}, week {initial_week} "
               "(no registry entry: a clone shares the live franchise's LeagueID)")
        from db.seed_clean_db import run_clean_seed
        run_clean_seed(dsn=dsn, season=save_season, week=initial_week, user_teams=[], log=log_fn)
        # The clone carries the live franchise's LeagueID; stamping it (not registering it) keeps the
        # personality universe resolvable without giving the tuning copy a registry entry.
        if league_id is not None and str(league_id).lstrip("-").isdigit():
            franchises.stamp_league_id(dsn, int(league_id))
        if snapshot is not None:
            register_tuning_universe(dsn, snapshot, save_season, log_fn=log_fn, **reg_kw)
        return "seeded"
    return False


@contextmanager
def run_lock(lock_path):
    """File lock using fcntl to prevent concurrent pipeline/weekly runs."""
    os.makedirs(os.path.dirname(os.path.abspath(lock_path)), exist_ok=True)
    lock_file = open(lock_path, "w")
    try:
        fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (BlockingIOError, OSError) as e:
        lock_file.close()
        raise LockError(f"Another pipeline run is in progress ({lock_path} locked): {e}")
    try:
        yield
    finally:
        try:
            fcntl.flock(lock_file, fcntl.LOCK_UN)
        except OSError:
            pass
        lock_file.close()


def find_save_files(watch_path, pattern="CAREER-*", include_tuning=False):
    """Finds save files to watch: either a single file or matching pattern in directory.
    Returns files oldest-modified first, so a backlog of weekly saves loads in week order.
    Tuning clones are skipped unless include_tuning (P1-24)."""
    if not os.path.exists(watch_path):
        return []
    if os.path.isfile(watch_path):
        return [os.path.abspath(watch_path)] if include_tuning or not is_tuning_save(watch_path) else []
    matches = glob.glob(os.path.join(watch_path, pattern))
    # Exclude directories, lock files and tuning clones
    files = [os.path.abspath(f) for f in matches if os.path.isfile(f) and not f.endswith(".lock")
             and (include_tuning or not is_tuning_save(f))]
    files.sort(key=lambda p: (os.path.getmtime(p), p))
    return files


class FileDebouncer:
    """Tracks modification times and sizes to debounce write bursts."""

    def __init__(self, debounce_seconds=DEFAULT_DEBOUNCE):
        self.debounce_seconds = debounce_seconds
        self.states = {}  # path -> dict

    def is_settled(self, path, now=None):
        """Returns True if the file size > 0, hasn't changed, and mtime is >= debounce_seconds old."""
        now = now if now is not None else time.time()
        try:
            st = os.stat(path)
            mtime = st.st_mtime
            size = st.st_size
        except OSError:
            return False

        if size == 0:
            return False

        if path not in self.states:
            # First time observing this file
            age = now - mtime
            if age >= self.debounce_seconds:
                # File hasn't been touched in a long time; already settled
                self.states[path] = {
                    "last_mtime": mtime,
                    "last_size": size,
                    "stable_since": mtime,
                    "last_processed_mtime": None,
                }
                return True
            else:
                self.states[path] = {
                    "last_mtime": mtime,
                    "last_size": size,
                    "stable_since": now,
                    "last_processed_mtime": None,
                }
                return False

        state = self.states[path]
        if mtime != state["last_mtime"] or size != state["last_size"]:
            # File is actively changing
            state["last_mtime"] = mtime
            state["last_size"] = size
            state["stable_since"] = now
            return False

        # File unchanged since last check
        if (now - state["stable_since"] >= self.debounce_seconds) and (now - mtime >= self.debounce_seconds):
            return True

        return False

    def is_already_processed(self, path):
        """Returns True if this exact file modification was already processed."""
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            return False
        state = self.states.get(path)
        return state is not None and state.get("last_processed_mtime") == mtime

    def mark_processed(self, path, mtime=None):
        """Records that the file's mtime (the current one, or `mtime`, e.g. the one seen before processing started)
        has been processed."""
        if mtime is None:
            try:
                mtime = os.path.getmtime(path)
            except OSError:
                return
        if path not in self.states:
            self.states[path] = {}
        self.states[path]["last_processed_mtime"] = mtime

    def note_own_write(self, path, sha256):
        """Remembers the sha256 of a save the league office wrote, so the watcher doesn't ingest its own write."""
        if sha256:
            self.states.setdefault(path, {})["own_write_sha256"] = sha256

    def is_own_write(self, path):
        """True when the file's content is exactly the league office's last write to it (then forgets the note
        only once a different content is seen)."""
        sha = (self.states.get(path) or {}).get("own_write_sha256")
        if not sha:
            return False
        try:
            current = file_sha256(path)
        except OSError:
            return False
        if current == sha:
            return True
        self.states[path].pop("own_write_sha256", None)
        return False


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def wait_for_settle(path, debounce_seconds=DEFAULT_DEBOUNCE, timeout=60, poll_interval=1):
    """Synchronously wait for a file to settle. Useful for --once mode."""
    debouncer = FileDebouncer(debounce_seconds=debounce_seconds)
    deadline = time.time() + timeout
    while time.time() < deadline:
        if debouncer.is_settled(path):
            return True
        time.sleep(poll_interval)
    return False




def get_league_state(dsn):
    """Returns (current_season, current_week) from league_state table, or (None, None) if unseeded/empty."""
    import psycopg
    try:
        with psycopg.connect(dsn) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT to_regclass('public.league_state')")
                reg = cur.fetchone()
                if not reg or not reg[0]:
                    return None, None
                cur.execute("SELECT current_season, current_week FROM league_state WHERE id = 1")
                row = cur.fetchone()
                if not row:
                    return None, None
                return int(row[0]), int(row[1])
    except Exception:
        return None, None


def classify_week(save_season, save_week, stored_season, stored_week):
    """
    Classifies a save snapshot against its own franchise's league_state (franchises are told apart by
    league id, db/franchises.py, never by season):
      - 'new_week': save advances current week or rolls over season
      - 'same_week': save matches current season & week
      - 'older_week': save is behind stored season & week
      - 'season_gap': save is more than one season ahead (whole seasons were never read)
      - 'no_current_week': save is not in a regular season or playoff week
    """
    if save_week is None:
        return "no_current_week"
    if save_season == stored_season:
        if save_week > stored_week:
            return "new_week"
        elif save_week == stored_week:
            return "same_week"
        else:
            return "older_week"
    elif save_season == stored_season + 1:
        return "new_week"
    elif save_season < stored_season:
        return "older_week"
    else:
        return "season_gap"


def snapshot_save(save_path, run_folder, reader_script=READER_SCRIPT, node_bin="node"):
    """Runs pc_save_reader.mjs on save_path and writes save.json into run_folder."""
    os.makedirs(run_folder, exist_ok=True)
    snapshot_path = os.path.join(run_folder, "save.json")
    cmd = [node_bin, reader_script, save_path, "--out", snapshot_path]
    log(f"Reading save snapshot: {' '.join(cmd)}")
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        err = p.stderr.strip() or p.stdout.strip()
        raise WatcherError(f"Save reader failed (exit {p.returncode}): {err}")
    if not os.path.exists(snapshot_path):
        raise WatcherError(f"Save reader did not write {snapshot_path}")
    return snapshot_path


def queue_nightly_jobs(season, week, log_fn=log):
    """Hook point for Plan §7.5 local-model jobs going onto the nightly queue."""
    log_fn(f"Nightly queue hook: season {season} week {week} (local-model jobs queued when queue is active)")
    # Only reports the queue. The queue is run by the nightly runner, never inline here: the ingest
    # happens while Madden is usually still open, when the runner waits indefinitely, and no job
    # handlers are registered in this process, so running it here would block the week or fail the jobs.
    try:
        from pipeline.gpu_queue.queue import GPUQueue

        pending = GPUQueue().list_jobs(status="pending")
        log_fn(f"GPU queue hook: checked queue, {len(pending)} pending jobs found "
               f"(left for the nightly runner).")
    except Exception as e:
        log_fn(f"Warning: GPU queue hook check encountered an error: {e}")


def prepare_next_week_mod_pack(dsn, season, next_week, log_fn=log):
    """Writes the mod pack for each user team's next game (`next_week`: the save's current week, Madden's next
    unplayed week, games.week numbering) into the Mod Manager's config with mod_packs.write_pack, selecting the first
    one. Skips writing (with a log line) while MMCModManager.exe is open (it saves its own copy of the packs), when
    its config or the `Mu Base` pack is missing, when the presentation config is invalid, or when static-mode base
    validation fails. Returns the names of the packs written."""
    written = []
    if not next_week or not season:
        return written
    try:
        from db import franchises
        from pipeline import mod_packs
        from pipeline import presentation

        try:
            mode = presentation.active_mode()
            cfg = presentation.load_config()
        except presentation.PresentationConfigError as e:
            log_fn(f"Next-week mod pack: not written, presentation config error ({e}).")
            return written

        reg = franchises.load_registry()
        db = db_name_of(dsn) if dsn else None
        _, entry = franchises.find(reg, db) if db else (None, None)
        if not entry:
            _, entry = franchises.active_entry(reg)
        user_teams = (entry or {}).get("user_teams") or []
        if not user_teams:
            log_fn("Next-week mod pack: no user teams registered in franchises.json; skipping.")
            return written

        planned = []      # (team, game, choice)
        import psycopg
        with psycopg.connect(dsn) as conn, conn.cursor() as cur:
            for team in user_teams:
                games = mod_packs.load_games(cur, season, week=next_week, team=team)
                if not games:
                    log_fn(f"Next-week mod pack: no scheduled game found for user team {team} in season {season} week {next_week}.")
                    continue
                for g in games:
                    c = mod_packs.choose(g, mode=mode)
                    pres = c.window
                    music = c.window if c.window in ("CBS", "FOX") else "None (Primetime)"
                    crowd = f"Tier {c.tier}" if c.tier != "FULL" else "FULL"
                    ball = "BCA Pink" if c.bca else "Mudded"
                    if mode == "static":
                        mod_file = (cfg.get("mod") or {}).get("file")
                        log_fn(
                            f"Next-week mod pack plan for {team} (Week {next_week}, {g.away} @ {g.home}, {g.game_time}): "
                            f"{c.pack_name} | Presentation: static {mod_file} (native expected {c.window}), "
                            f"Music: static/owned, Crowd: {crowd} (score: {c.score}), Ball: {ball}"
                        )
                    else:
                        log_fn(
                            f"Next-week mod pack plan for {team} (Week {next_week}, {g.away} @ {g.home}, {g.game_time}): "
                            f"{c.pack_name} | Presentation: {pres}, Music: {music}, Crowd: {crowd} (score: {c.score}), Ball: {ball}"
                        )
                    planned.append((team, g, c))
        if not planned:
            return written

        # mod_packs' config / manager checks raise SystemExit; they mean "skip writing", never a failed week.
        try:
            path = mod_packs.config_path()
        except SystemExit as e:
            log_fn(f"Next-week mod pack: not written, no Mod Manager config ({e}).")
            return written
        if not os.path.exists(path):
            log_fn(f"Next-week mod pack: not written, Mod Manager config {path} is missing.")
            return written
        try:
            running = mod_packs.manager_running()
        except SystemExit as e:
            log_fn(f"Next-week mod pack: not written, can't tell whether MMCModManager.exe is open ({e}).")
            return written
        if running:
            log_fn("Next-week mod pack: not written, MMCModManager.exe is open (it saves its own copy of the packs); "
                   "close it and run `python3 -m pipeline.mod_packs write --team <TEAM>`.")
            return written
        try:
            base = mod_packs.base_pack(path)
        except SystemExit as e:
            log_fn(f"Next-week mod pack: not written, {e}.")
            return written
        # One raw-base validation rule in both modes (audit-cp F9/F3): static requires the static
        # mod enabled and legacy groups off; packs refuses an enabled configured static mod.
        errors = presentation.validate_base_entries(
            base, cfg, mods_dir=os.path.join(mod_packs.manager_dir(), "Mods"))
        if errors:
            log_fn("Next-week mod pack: not written, presentation: " + "; ".join(errors))
            return written
        for team, g, c in planned:
            if c.pack_name in written:
                continue
            mod_packs.write_pack(path, c.pack_name, mod_packs.build_pack(base, c), select=not written)
            log_fn(f"Next-week mod pack: wrote '{c.pack_name}' for {team} ({g.away} @ {g.home}) to {path}"
                   + ("" if written else " and selected it"))
            written.append(c.pack_name)
    except Exception as e:
        log_fn(f"Warning: next-week mod pack preparation skipped: {e}")
    return written


def franchise_id(snapshot, save_path):
    """The save's Franchise.LeagueID (reader v3+), else the save's file name for older snapshots."""
    league_id = (snapshot.get("franchise") or {}).get("league_id")
    if league_id is not None:
        return str(int(league_id))
    return "file_" + franchises.slugify(os.path.basename(save_path))


def db_name_of(dsn):
    """The database name in a libpq DSN; a bare/placeholder string is its own name."""
    from psycopg import ProgrammingError
    from psycopg.conninfo import conninfo_to_dict
    try:
        return conninfo_to_dict(dsn).get("dbname") or dsn
    except ProgrammingError:
        return dsn


def route_franchise(fid, save_name, save_season, save_week, auto_init=False, reseed=False, confirm_reseed=None,
                    user_teams=None, franchise_name=None, dry_run=False, log_fn=log):
    """
    Finds (or, with --auto-init, sets up) the franchise's database. Returns
    {"status": "ready", "db", "dsn", "seeded"}, or {"status": "no_op", "reason", "db"} when a dry run would
    have had to create or seed it. Never seeds a database that already has data.
    """
    with franchises.editing_registry() as reg:
        _, entry = franchises.find(reg, fid)
        if entry is None:
            if not auto_init:
                raise WatcherError(
                    f"{save_name} is from a franchise not seen before (league id {fid}). "
                    "Run with --auto-init (and --franchise-name, --user-team) to create its database."
                )
            if dry_run:
                db = franchises.db_name_for(fid, franchise_name, {e["db"] for e in reg["franchises"].values()})
                log_fn(f"Dry run: would register new franchise {fid} as {db}, then create and seed it.")
                return {"status": "no_op", "reason": "new_franchise", "db": db}
            entry = franchises.register(reg, fid, name=franchise_name, user_teams=user_teams, save_name=save_name)
            log_fn(f"New franchise {fid} registered as {entry['db']}"
                   + (" (now the active franchise)" if reg["active"] == fid else ""))
        else:
            franchises.note_save(entry, save_name)
        entry = dict(entry)

    db = entry["db"]
    dsn = franchises.dsn_for_db(db)

    if reseed:
        if confirm_reseed != db:
            raise WatcherError(f"--reseed drops {db}; pass --confirm-reseed {db} to confirm.")
        if dry_run:
            raise WatcherError("--reseed can't be combined with --dry-run.")
        log_fn(f"Reseed: dropping {db}...")
        franchises.drop_db(db)

    setup = auto_init or reseed
    if not franchises.db_exists(db):
        if not setup:
            raise WatcherError(f"Database {db} for franchise {fid} does not exist. Run with --auto-init to create it.")
        if dry_run:
            log_fn(f"Dry run: would create and seed {db}.")
            return {"status": "no_op", "reason": "database_missing", "db": db}
        log_fn(f"Creating database {db}...")
        franchises.create_db(db)

    if franchises.db_state(dsn) == "empty":
        if not setup:
            raise WatcherError(f"Database {db} is empty. Run with --auto-init to seed it from the save.")
        if dry_run:
            log_fn(f"Dry run: would seed {db}.")
            return {"status": "no_op", "reason": "database_empty", "db": db}
        initial_week = save_week if save_week is not None else 1
        log_fn(f"Seeding {db} for season {save_season}, week {initial_week}...")
        from db.seed_clean_db import run_clean_seed
        run_clean_seed(dsn=dsn, season=save_season, week=initial_week,
                       user_teams=entry.get("user_teams") or [], log=log_fn)
        if fid.lstrip("-").isdigit():
            franchises.stamp_league_id(dsn, int(fid))
        return {"status": "ready", "db": db, "dsn": dsn, "seeded": True}

    stamped = franchises.stamped_league_id(dsn)
    if stamped is not None and fid.lstrip("-").isdigit() and stamped != int(fid):
        raise WatcherError(f"Database {db} belongs to franchise {stamped}, not {fid} ({save_name}). "
                           f"Check {franchises.registry_path()}.")
    return {"status": "ready", "db": db, "dsn": dsn, "seeded": False}


# ------------------------------------------------------------------------------ personality switchboard ---
# The personality feature switchboard (personality/features.py, PERSONALITY_ACTIVATION_PLAN.md §2.4) decides the
# personality steps below; it is read once per ingest (personality_modes) and handed to each step. Each step's
# environment variable stays as a kill switch: "off" turns the step off whatever the switchboard says, and "on" is
# an operator override that runs it as active (the variables' behaviour before the switchboard existed).
PRODUCERS_ENV = "MU_RELATIONSHIP_PRODUCERS"
TRADE_REQUESTS_ENV = "MU_TRADE_REQUESTS"


def env_switch(name):
    """'on', 'off' or None (unset / anything else) for a personality step's environment variable."""
    v = os.environ.get(name, "").strip().lower()
    return v if v in ("on", "off") else None


def personality_modes(dsn=None, connect=None, log_fn=log):
    """The switchboard snapshot for this database's league, read once per ingest; None when it can't be read
    (no database, no league yet). Never raises: every personality step then reads 'off'."""
    if not (dsn or os.environ.get("DATABASE_URL")) and connect is None:
        return None
    conn = None
    try:
        from personality import features as pf
        if connect is None:
            import psycopg
            connect = psycopg.connect
        conn = connect(dsn or os.environ.get("DATABASE_URL"))
        with conn.cursor() as cur:
            cur.execute("SELECT madden_league_id FROM league_state WHERE id = 1")
            row = cur.fetchone()
            snap = None if not row or row[0] is None else pf.snapshot(cur, int(row[0]))
        conn.rollback()
        return snap
    except Exception as e:  # noqa: BLE001 - personality steps then stay off
        log_fn(f"Personality switchboard not read ({e}); personality steps stay off.")
        return None
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass


def feature_gate(feature, env_name, modes):
    """(mode, why) for a watcher step: the environment kill switch wins, else the switchboard snapshot."""
    switch = env_switch(env_name)
    if switch == "off":
        return "off", f"{env_name}=off (kill switch)"
    if switch == "on":
        return "active", f"{env_name}=on (operator override)"
    if modes is None:
        return "off", "switchboard not read"
    from personality import features as pf
    mode = pf.snapshot_mode(modes, feature)
    return mode, f"switchboard {feature} is {mode}"


def relationship_producers_on(modes=None):
    """True when the producers step runs: MU_RELATIONSHIP_PRODUCERS=on, or the switchboard's producers feature in
    shadow (observe) or active, unless MU_RELATIONSHIP_PRODUCERS=off."""
    return feature_gate("producers", PRODUCERS_ENV, modes)[0] != "off"


def step_relationship_producers(snapshot_path, save_season, dsn=None, log_fn=log, connect=None, modes=None):
    """Relationship event producers for this save (RELATIONSHIP_EVENT_PRODUCERS_PLAN.md §2.4), right after the
    load, on weekly ingests and offseason stops alike. Its own connection and transaction; runs when the switchboard
    `modes` has producers in shadow (observe: events recorded, consumers neutral) or active (feature_gate: the
    MU_RELATIONSHIP_PRODUCERS kill switch wins), skipped (with a logged reason) when the producer or relationships
    tables aren't migrated. Never fails the ingest: an error is logged, notified and recorded as a FAILED run."""
    mode, why = feature_gate("producers", PRODUCERS_ENV, modes)
    if mode == "off":
        log_fn(f"Relationship producers off ({why}).")
        return {"status": "off"}
    season = tick = league = None
    conn = None
    try:
        from engines.relationship_producers import calendar as rcal, run as runner, sources
        from pipeline import league_office as lo
        with open(snapshot_path) as fh:
            snapshot = json.load(fh)
        stage = lo.detect_stage(snapshot)
        season = lo.league_season(snapshot, stage)
        tick = rcal.tick_for(snapshot, lo.league_week(snapshot, stage) if stage in lo.IN_SEASON else None)
        # A tick can hold two real stops (free-agency waves 1 and 2 both tick at 26): the run is keyed by the
        # stop too, so wave 2 neither overwrites wave 1's receipt nor corrects its events (audit-cp MED-2).
        stop = rcal.stop_for(snapshot)
        if connect is None:
            import psycopg
            connect = psycopg.connect
        conn = connect(dsn or os.environ.get("DATABASE_URL"))
        with conn.cursor() as cur:
            ready = sources.tables_ready(cur)
            missing = [k for k in ("producers", "relationships") if not ready[k]]
            if missing:
                conn.rollback()
                log_fn(f"Relationship producers skipped: {', '.join(missing)} tables not migrated.")
                return {"status": "skipped", "reason": "not_migrated", "missing": missing}
            league = sources.league_id(cur)
            roster = sources.roster_from_snapshot(cur, snapshot)
            result = runner.run_tick(cur, season, tick, source="SAVE", league_id=league, roster=roster,
                                     roster_season=save_season, stop=stop)
        conn.commit()
        counts = result.get("counts") or {}
        log_fn(f"Relationship producers {season}:{tick} stop {stop}: {result['status']} "
               f"({counts.get('appended', 0)} appended, {counts.get('held', 0)} held, "
               f"{counts.get('rejected', 0)} rejected)")
        return {"status": result["status"], "season": season, "tick": tick, "stop": stop, "counts": counts}
    except Exception as e:  # noqa: BLE001 - never fatal to the ingest
        msg = f"Relationship producers failed for season {season} tick {tick}: {e}"
        log_fn(msg)
        traceback.print_exc()
        if conn is not None:
            try:
                conn.rollback()
                if league is not None and season is not None and tick is not None:
                    from engines.relationship_producers import run as runner
                    with conn.cursor() as cur:
                        runner.record_failure(cur, league, season, tick, "SAVE", e, stop=stop)
                    conn.commit()
            except Exception as rec_err:  # noqa: BLE001
                log_fn(f"Could not record the FAILED producer run: {rec_err}")
        try:
            send_notify(msg, title="Mu: relationship producers failed", priority="default", tags=("warning",))
        except Exception:  # noqa: BLE001
            pass
        return {"status": "failed", "error": str(e)}
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass


# --------------------------------------------------------------------------------------- coach promises ---
# The CPU coach loop's promises (AGENT_LOOPS_FOLLOWUPS_PLAN.md §2.1), after the relationship producers wrote this
# tick's role windows and before the trade-request reviews. It uses the switchboard's coach_loop feature; the
# environment variable is the kill switch (off) and operator override (on), as for every personality step.
COACH_PROMISES_ENV = "MU_COACH_PROMISES"


def step_coach_promises(snapshot_path, save_season, dsn=None, log_fn=log, connect=None, modes=None):
    """CPU coach promises for this save (AGENT_LOOPS_FOLLOWUPS_PLAN.md §2.1), right after the relationship
    producers so this tick's role windows exist, and before the trade-request reviews. Its own connection and
    transaction; runs by the switchboard `modes` (feature_gate: the MU_COACH_PROMISES kill switch wins). Reviews
    first, then creation for every team not in the registry's `user_teams` (JR's coach never runs). shadow records
    the decisions only; active also appends promise_made / promise_resolved through the relationships store. The
    decisions table is the record, so the transaction commits in both modes. Skipped (with a logged reason) when the
    decisions, lifecycle or relationships tables aren't migrated or the league has no lifecycle universe. Never
    fails the ingest: an error is logged, notified and returned as a failed result."""
    mode, why = feature_gate("coach_loop", COACH_PROMISES_ENV, modes)
    if mode == "off":
        log_fn(f"Coach promises off ({why}).")
        return {"status": "off"}
    season = tick = universe = league = None
    conn = None
    try:
        from engines.agent_loops import watcher as agent_watcher
        from engines.relationship_producers import calendar as rcal, sources
        from personality import lifecycle_store
        from pipeline import league_office as lo
        with open(snapshot_path) as fh:
            snapshot = json.load(fh)
        stage = lo.detect_stage(snapshot)
        season = lo.league_season(snapshot, stage)
        tick = rcal.tick_for(snapshot, lo.league_week(snapshot, stage) if stage in lo.IN_SEASON else None)
        if connect is None:
            import psycopg
            connect = psycopg.connect
        conn = connect(dsn or os.environ.get("DATABASE_URL"))
        with conn.cursor() as cur:
            cur.execute("SELECT to_regclass('agent_loop_decisions') IS NOT NULL, "
                        "to_regclass('persona_lifecycle_universes') IS NOT NULL, "
                        "to_regclass('persona_relationship_events') IS NOT NULL")
            have_decisions, have_lifecycle, have_relationships = cur.fetchone()
            missing = [name for name, ok in (("agent_loop_decisions", have_decisions),
                                             ("persona_lifecycle_universes", have_lifecycle),
                                             ("persona_relationship_events", have_relationships)) if not ok]
            if missing:
                conn.rollback()
                log_fn(f"Coach promises skipped: {', '.join(missing)} tables not migrated.")
                return {"status": "skipped", "reason": "not_migrated", "missing": missing}
            league = sources.league_id(cur)
            universe = lifecycle_store.universe_for_league(cur, league)
            if universe is None:
                conn.rollback()
                log_fn("Coach promises skipped: no lifecycle universe for this league.")
                return {"status": "skipped", "reason": "no_universe"}
            result = agent_watcher.promise_tick(cur, league_id=league, season=season, tick=tick,
                                                universe_id=universe["universe_id"], mode=mode,
                                                user_team_ids=registry_user_team_ids(cur), snapshot=snapshot)
        # The decisions table is the record in shadow too; active also appended its envelopes above.
        conn.commit()
        log_fn(f"Coach promises {season}:{tick} ({mode}): {result['made']} made, {result['reviewed']} reviewed "
               f"({result['kept']} kept, {result['broken']} broken, {result['unknown']} unknown, "
               f"{result['deferred']} deferred), {result['errors']} error(s)")
        return {"status": result["status"], "season": season, "tick": tick,
                "counts": {k: result[k] for k in ("made", "reviewed", "kept", "broken", "unknown", "deferred",
                                                  "errors")}}
    except Exception as e:  # noqa: BLE001 - never fatal to the ingest
        msg = f"Coach promises failed for season {season} tick {tick}: {e}"
        log_fn(msg)
        traceback.print_exc()
        if conn is not None:
            try:
                conn.rollback()
            except Exception:  # noqa: BLE001
                pass
        try:
            send_notify(msg, title="Mu: coach promises failed", priority="default", tags=("warning",))
        except Exception:  # noqa: BLE001
            pass
        return {"status": "failed", "error": str(e)}
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass


# ------------------------------------------------------------------------------------- personality evolution ---
EVOLUTION_ENV = "MU_PERSONALITY_EVOLUTION"
EVOLUTION_TICK = 24   # league_office.STAGE_WEEKS["OFFSEASON_START"]


def personality_evolution_on(modes=None):
    """True when the evolution step runs: MU_PERSONALITY_EVOLUTION=on, or the switchboard's evolution feature in
    shadow (dry run) or active, unless MU_PERSONALITY_EVOLUTION=off (the kill switch)."""
    return feature_gate("evolution", EVOLUTION_ENV, modes)[0] != "off"


def development_evolution_candidates(cur, universe, season, evolution_mode, modes):
    """The development plan's evolution candidates (personality/evolution_development.py, source DEVELOPMENT) for
    run_season(external=...): [] unless the switchboard's development_learning feature is on too (development
    active feeds its applied receipts; development shadow feeds its shadow receipts only to a dry run)."""
    from personality import evolution_development as ed
    from personality import features as pf
    dev_mode = pf.snapshot_mode(modes, ed.FEATURE) if modes is not None else "off"
    return ed.external_candidates(cur, universe, season,
                                  receipt_mode=ed.development_mode(evolution_mode, dev_mode))


def step_personality_evolution(snapshot_path, save_season, dsn=None, log_fn=log, connect=None, modes=None):
    """Personality evolution for the season just ended (PERSONALITY_EVOLUTION_PLAN.md §2.5), on the OFFSEASON_START
    ingest (tick 24) only, after the relationship producers and before the league office. Its own connection and
    transaction; runs by the switchboard `modes` (feature_gate: the MU_PERSONALITY_EVOLUTION kill switch wins):
    shadow runs the season as a dry run (report only, no profile changes), active applies it. The development
    plan's candidates join as source DEVELOPMENT only when development_learning is on too
    (development_evolution_candidates). Skipped (with a
    logged reason) when the evolution tables aren't migrated or the league has no lifecycle universe. Writes the
    season report under verify_output/ and a report-only counts row in personality_shadow_summaries (P5 §2.2a;
    counts only, never decision state), and, when applied, notifies "Mu: N personality changes in <season>". Never
    fails the ingest: an error is logged, notified and recorded as a FAILED run."""
    mode, why = feature_gate("evolution", EVOLUTION_ENV, modes)
    if mode == "off":
        log_fn(f"Personality evolution off ({why}).")
        return {"status": "off"}
    season = universe = None
    conn = None
    try:
        from pipeline import league_office as lo
        from personality import evolution_run as er
        with open(snapshot_path) as fh:
            snapshot = json.load(fh)
        stage = lo.detect_stage(snapshot)
        if stage in lo.IN_SEASON or lo.STAGE_WEEKS.get(stage) != EVOLUTION_TICK:
            return {"status": "skipped", "reason": "not_offseason_start", "stage": stage}
        season = lo.league_season(snapshot, stage)
        if connect is None:
            import psycopg
            connect = psycopg.connect
        conn = connect(dsn or os.environ.get("DATABASE_URL"))
        with conn.cursor() as cur:
            if not er.tables_ready(cur):
                conn.rollback()
                log_fn("Personality evolution skipped: persona_evolution tables not migrated.")
                return {"status": "skipped", "reason": "not_migrated"}
            try:
                universe = er.resolve_universe(cur)
            except er.EvolutionRunError as e:
                conn.rollback()
                log_fn(f"Personality evolution skipped: {e}")
                return {"status": "skipped", "reason": "no_universe"}
            external = development_evolution_candidates(cur, universe, season, mode, modes)
            report = er.run_season(cur, universe, season, dry_run=mode == "shadow", external=external)
        if mode == "shadow":
            conn.rollback()
        else:
            conn.commit()
        path = er.write_report(report, er.report_path(universe, season))
        from personality import shadow_summary
        shadow_summary.record(conn, "evolution", universe, season, mode,
                              {"status": report["status"], "counts": report.get("counts") or {}}, report_path=path)
        changes = report["counts"].get("applied", 0) if report["status"] == "applied" else 0
        log_fn(f"Personality evolution {season} ({mode}): {report['status']} ({changes} changes); report {path}")
        if report["status"] == "applied":
            send_notify(f"Mu: {changes} personality changes in {season}. Report: {path}",
                        title="Mu: personality evolution", tags=("busts_in_silhouette",))
        return {"status": report["status"], "season": season, "universe_id": universe, "changes": changes,
                "report": path, "development_candidates": len(external)}
    except Exception as e:  # noqa: BLE001 - never fatal to the ingest
        msg = f"Personality evolution failed for season {season}: {e}"
        log_fn(msg)
        traceback.print_exc()
        if conn is not None:
            try:
                conn.rollback()
                if universe is not None and season is not None:
                    from personality import evolution_run as er
                    with conn.cursor() as cur:
                        er.record_failure(cur, universe, season, e)
                    conn.commit()
            except Exception as rec_err:  # noqa: BLE001
                log_fn(f"Could not record the FAILED evolution run: {rec_err}")
        try:
            send_notify(msg, title="Mu: personality evolution failed", priority="default", tags=("warning",))
        except Exception:  # noqa: BLE001
            pass
        return {"status": "failed", "error": str(e)}
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass


# ----------------------------------------------------------------------------------------- focus refresh ---
FOCUS_ENV = "MU_FOCUS_REFRESH"


def focus_refresh_on(modes=None):
    """True when the focus refresh runs: MU_FOCUS_REFRESH=on, or the switchboard's focus_refresh feature in shadow
    (dry run) or active, unless MU_FOCUS_REFRESH=off (the kill switch)."""
    return feature_gate("focus_refresh", FOCUS_ENV, modes)[0] != "off"


def step_focus_refresh(snapshot_path, save_season, dsn=None, log_fn=log, connect=None, modes=None):
    """Refresh the current focus of real coaches and owners for the season just ended
    (INFERRED_SLIDERS_AND_FOCUS_PLAN.md §2.7), on the OFFSEASON_START ingest (tick 24) only, right after personality
    evolution and before the league office and trade-request steps. Its own connection and transaction; runs by the
    switchboard `modes` (feature_gate: the MU_FOCUS_REFRESH kill switch wins): shadow runs the season as a dry run
    (report only), active applies it. Skipped (with a logged reason) when the persona_focus tables aren't migrated
    or the league has no lifecycle universe. Writes the season report under verify_output/ and a report-only counts
    row in personality_shadow_summaries (P5 §2.2a), and, when applied, notifies "Mu: N focus refreshes in <season>".
    Never fails the ingest: an error is logged, notified and recorded as a FAILED run."""
    mode, why = feature_gate("focus_refresh", FOCUS_ENV, modes)
    if mode == "off":
        log_fn(f"Focus refresh off ({why}).")
        return {"status": "off"}
    season = universe = None
    conn = None
    try:
        from pipeline import league_office as lo
        from personality import focus_run as fr
        with open(snapshot_path) as fh:
            snapshot = json.load(fh)
        stage = lo.detect_stage(snapshot)
        if stage in lo.IN_SEASON or lo.STAGE_WEEKS.get(stage) != EVOLUTION_TICK:
            return {"status": "skipped", "reason": "not_offseason_start", "stage": stage}
        season = lo.league_season(snapshot, stage)
        if connect is None:
            import psycopg
            connect = psycopg.connect
        conn = connect(dsn or os.environ.get("DATABASE_URL"))
        with conn.cursor() as cur:
            if not fr.tables_ready(cur):
                conn.rollback()
                log_fn("Focus refresh skipped: persona_focus tables not migrated.")
                return {"status": "skipped", "reason": "not_migrated"}
            try:
                universe = fr.resolve_universe(cur)
            except fr.FocusRunError as e:
                conn.rollback()
                log_fn(f"Focus refresh skipped: {e}")
                return {"status": "skipped", "reason": "no_universe"}
            report = fr.run_season(cur, universe, season, dry_run=mode == "shadow")
        if mode == "shadow":
            conn.rollback()
        else:
            conn.commit()
        path = fr.write_report(report, fr.report_path(universe, season))
        from personality import shadow_summary
        shadow_summary.record(conn, "focus_refresh", universe, season, mode,
                              {"status": report["status"], "counts": report.get("counts") or {}}, report_path=path)
        changes = report["counts"].get("replaced", 0) if report["status"] == "applied" else 0
        log_fn(f"Focus refresh {season} ({mode}): {report['status']} ({changes} refreshed); report {path}")
        if report["status"] == "applied":
            send_notify(f"Mu: {changes} focus refreshes in {season}. Report: {path}",
                        title="Mu: focus refresh", tags=("busts_in_silhouette",))
        return {"status": report["status"], "season": season, "universe_id": universe, "changes": changes,
                "report": path}
    except Exception as e:  # noqa: BLE001 - never fatal to the ingest
        msg = f"Focus refresh failed for season {season}: {e}"
        log_fn(msg)
        traceback.print_exc()
        if conn is not None:
            try:
                conn.rollback()
                if universe is not None and season is not None:
                    from personality import focus_run as fr
                    with conn.cursor() as cur:
                        fr.record_failure(cur, universe, season, e)
                    conn.commit()
            except Exception as rec_err:  # noqa: BLE001
                log_fn(f"Could not record the FAILED focus run: {rec_err}")
        try:
            send_notify(msg, title="Mu: focus refresh failed", priority="default", tags=("warning",))
        except Exception:  # noqa: BLE001
            pass
        return {"status": "failed", "error": str(e)}
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass


# ------------------------------------------------------------------------------------------ trade requests ---
TRADE_REQUEST_REPORTS = os.path.join("verify_output", "personality_trade_requests")


def trade_request_clock(universe_id, season, tick):
    """The trade-requests plan's RequestClock for an ingest: the 32-tick relationships calendar and the GM window
    (gm_trade_engine.window_for; ticks 24-32 are the offseason window)."""
    from engines import gm_trade_engine as gm
    from engines import player_trade_requests as tr
    window = gm.window_for(tick) or "CLOSED"
    return tr.RequestClock(universe_id=universe_id, season=season, checkpoint_id=f"tick:{tick}",
                           ordinal=tr.clock_ordinal(season, tick), window_id=f"{season}:{window}",
                           window_kind=window, trades_open=window != "CLOSED",
                           source_event_id=f"ingest:{universe_id}:{season}:{tick}")


def trade_request_policy(modes, mode):
    """The request policy from the switchboard's trade_requests config (flat RequestPolicy fields or
    {'policy': ...}), tying RequestPolicy.version to the switchboard row's version unless the stored policy is
    offline-illustration-v1; falls back to the offline illustration policy in shadow when unconfigured, and None
    when active without a reviewed policy (the store refuses the offline one)."""
    from dataclasses import fields as dc_fields
    from engines import player_trade_requests as tr
    from personality import features as pf
    row = ((modes or {}).get("features") or {}).get("trade_requests") or {}
    raw_cfg = row.get("config") or {}
    row_version = row.get("version")
    cfg = dict(raw_cfg["policy"]) if isinstance(raw_cfg.get("policy"), dict) else None
    if cfg is None and not pf.is_legacy_placeholder(raw_cfg):
        policy_keys = {f.name for f in dc_fields(tr.RequestPolicy)}
        if any(k in raw_cfg for k in policy_keys - {"version"}):
            cfg = {k: v for k, v in raw_cfg.items() if k in policy_keys}
    if cfg is not None:
        if row_version and cfg.get("version") != tr.OFFLINE_POLICY_VERSION:
            cfg["version"] = row_version
        elif "version" not in cfg:
            cfg["version"] = row_version or tr.DEFAULT_POLICY_VERSION
        return tr.policy_from_dict(cfg)
    return tr.offline_illustration_policy() if mode == "shadow" else None


def trade_request_contexts(cur, universe, season, tick, clock, modes, user_team_ids, *, mode=None):
    """[(RequestContext, current team_id)] for every player persona on a team: the relationships plan's incidents
    (only while its policy is in the switchboard's relationships config, and never consuming shadow relationships
    into an active trade_requests decision; otherwise none, so nobody qualifies) and the core's trade_requests
    view. Players without a stored persona are skipped."""
    from engines import player_trade_requests as tr
    from personality import core, lifecycle as plc, store
    from personality import reactions as rx, relationships as rel, relationship_store as rs
    uid = universe["universe_id"]
    features = (modes or {}).get("features") or {}
    tr_mode = mode or (features.get("trade_requests") or {}).get("mode") or "off"
    rel_row = features.get("relationships") or {}
    rel_mode = rel_row.get("mode") or "off"
    rel_cfg = rel_row.get("config") or {}
    allow_rel = rel_mode == "active" or (rel_mode == "shadow" and tr_mode != "active")
    rel_policy = rel_cfg.get("policy") if allow_rel else None
    if allow_rel and rel_policy is None and any(
        rel_cfg.get(k) is not None for k in ("trust", "attachment", "reactions")
    ):
        rel_policy = {
            "mode": "enabled" if rel_mode == "active" else "observe",
            "rule_version": rel_row.get("version") or "relationships-v1",
            **{k: rel_cfg[k] for k in ("trust", "attachment", "reactions") if rel_cfg.get(k) is not None},
        }
    cur.execute("SELECT to_regclass(%s) IS NOT NULL", (rs.EVENTS_TABLE,))
    have_events = bool(cur.fetchone()[0])
    cur.execute("SELECT p.id, p.madden_pgid, ps.team_id FROM players p "
                "JOIN player_seasons ps ON ps.player_id = p.id "
                "WHERE ps.season = %s AND ps.team_id IS NOT NULL "
                "AND ps.released_week IS NULL AND p.madden_pgid IS NOT NULL ORDER BY p.id",
                (season,))
    out = []
    as_of = {"season": season, "tick": tick}
    for player_id, pgid, team_id in cur.fetchall():
        ident = store.resolve_alias(cur, uid, "player", plc.pgid_namespace(universe), str(pgid))
        if ident is None:
            continue
        profile = store.read(cur, ident)
        if profile is None:
            continue
        view = core.feature_view(profile, "trade_requests")
        subject = {"kind": "person", "universe_id": uid, "role": "player", "persona_id": profile["persona_id"]}
        incidents, rel_rev, rx_rev = (), "none", "none"
        if rel_policy is not None and have_events:
            events = rs.read_events(cur, subject=subject, as_of=as_of)
            seasons = {ev["occurred_at"]["season"] for ev in events} | {season}
            cal = {y: 32 for y in range(min(seasons), max(seasons) + 1)}
            state = rel.project_relationships(events, subject=subject, as_of=as_of, known_through=None,
                                              policy=rel_policy, calendar=cal)
            reactions = rx.project_reactions(events, state, feature_view=core.feature_view(profile, "reactions"),
                                             as_of=as_of, known_through=None, policy=rel_policy, calendar=cal)
            incidents = tuple(tr.incidents_from_shared(events, state, reactions, team_id=int(team_id),
                                                       team_key=f"team:{team_id}"))
            rel_rev, rx_rev = state["input_hash"], reactions["input_hash"]
        control = tr.control_context(int(team_id), user_team_ids=user_team_ids, suggestions_on=True)
        ctx = tr.RequestContext(schema_version=tr.SCHEMA_VERSION, persona_id=profile["persona_id"],
                                team_id=int(team_id), profile_view=view, relationship_revision=rel_rev,
                                reaction_revision=rx_rev, assessment_id=f"{season}:{tick}",
                                as_of_ordinal=clock.ordinal, complete_through_ordinal=clock.ordinal,
                                incidents=incidents, control=control)
        out.append((ctx, int(team_id)))
    return out


def registry_user_team_ids(cur):
    """JR's teams from the franchise registry's user_teams (ids), or None when the registry can't say."""
    try:
        _, entry = franchises.active_entry()
        abbrs = [a.upper() for a in ((entry or {}).get("user_teams") or [])]
    except Exception:  # noqa: BLE001 - unknown authority
        return None
    if not abbrs:
        return set()
    cur.execute("SELECT id FROM teams WHERE upper(abbreviation) = ANY(%s)", (abbrs,))
    return {r[0] for r in cur.fetchall()}


def review_trade_requests(cur, universe, season, tick, mode, modes, *, contexts=None, user_team_ids=None):
    """One checkpoint review for every player context (pure orchestration over the trade-requests plan's engine and
    store). shadow: evaluate_request in SHADOW mode, nothing persisted, decisions returned for the report; active:
    record_decision through the store and, for an ACTIVE stored episode, REVIEW_REPAIR (still on the requesting
    team) or a deferred CLOSE_EMPLOYMENT (he left it; the departure is not verified here). One player's error is
    recorded and the others carry on."""
    from engines import player_trade_request_store as trs
    from engines import player_trade_requests as tr
    from personality import features as pf
    clock = trade_request_clock(universe["universe_id"], season, tick)
    policy = trade_request_policy(modes, mode)
    if policy is None:
        return {"status": "skipped", "reason": "no_policy", "decisions": []}
    if contexts is None:
        contexts = trade_request_contexts(cur, universe, season, tick, clock, modes, user_team_ids, mode=mode)
    raw_cfg = (((modes or {}).get("features") or {}).get("trade_requests") or {}).get("config") or {}
    decisions, counts = [], {}
    for ctx, team_id in contexts:
        try:
            if mode == "shadow":
                d = tr.evaluate_request(ctx, clock, None, None, policy, mode="SHADOW")
                row = {"persona_id": ctx.persona_id, "team_id": team_id, "outcome": d.outcome,
                       "decision": tr.to_dict(d)}
            else:
                episode = trs.read_active(cur, clock.universe_id, ctx.persona_id)
                if episode is not None:
                    left = team_id != episode.team_id
                    action = tr.RequestAction(
                        event_id=f"{'close' if left else 'repair'}:{clock.season}:{clock.checkpoint_id}",
                        source_event_id=clock.source_event_id, expected_revision=episode.revision,
                        kind="CLOSE_EMPLOYMENT" if left else "REVIEW_REPAIR", actor="SYSTEM",
                        payload={"reason": "UNKNOWN", "from_team_id": episode.team_id} if left else {})
                    if left:
                        ctx = tr.RequestContext(**dict(tr.to_dict(ctx) | {"team_id": episode.team_id,
                                                "control": tr.control_context(episode.team_id,
                                                user_team_ids=user_team_ids, suggestions_on=True),
                                                "incidents": ctx.incidents}))
                    r = trs.apply_action(cur, episode.request_id, action, ctx, clock, policy)
                    row = {"persona_id": ctx.persona_id, "team_id": team_id, "outcome": action.kind,
                           "receipt": r}
                else:
                    r = trs.record_decision(cur, ctx, clock, policy, mode="ENABLED")
                    row = {"persona_id": ctx.persona_id, "team_id": team_id,
                           "outcome": r["decision"]["outcome"], "receipt": r}
        except Exception as e:  # noqa: BLE001 - one player never stops the review
            row = {"persona_id": ctx.persona_id, "team_id": team_id, "outcome": "ERROR",
                   "error": f"{type(e).__name__}: {e}"}
        counts[row["outcome"]] = counts.get(row["outcome"], 0) + 1
        decisions.append(row)
    out = {"status": mode, "policy_version": policy.version, "counts": counts, "decisions": decisions,
           "clock": tr.to_dict(clock)}
    if pf.is_legacy_placeholder(raw_cfg):
        out["placeholder_fallback"] = True
    return out


def step_trade_requests(snapshot_path, save_season, dsn=None, log_fn=log, connect=None, modes=None):
    """Trade-request reviews (PERSONALITY_ACTIVATION_PLAN.md §2.4) on every ingest, after the producers and
    evolution steps, when the switchboard's trade_requests feature is not off (MU_TRADE_REQUESTS=off is the kill
    switch). Its own connection and transaction. shadow writes the decisions to a report under
    verify_output/personality_trade_requests/ and persists nothing; active persists through the trade-requests
    store. Either mode then records this tick's counts in personality_shadow_summaries (P5 §2.2a; one row per
    season, ticks merged). Skipped (with a logged reason) when the tables aren't migrated or the league has no
    lifecycle universe. Never fails the ingest."""
    mode, why = feature_gate("trade_requests", TRADE_REQUESTS_ENV, modes)
    if mode == "off":
        log_fn(f"Trade requests off ({why}).")
        return {"status": "off"}
    conn = None
    try:
        from engines import player_trade_request_store as trs
        from engines.relationship_producers import calendar as rcal, sources
        from pipeline import league_office as lo
        with open(snapshot_path) as fh:
            snapshot = json.load(fh)
        stage = lo.detect_stage(snapshot)
        season = lo.league_season(snapshot, stage)
        tick = rcal.tick_for(snapshot, lo.league_week(snapshot, stage) if stage in lo.IN_SEASON else None)
        if connect is None:
            import psycopg
            connect = psycopg.connect
        conn = connect(dsn or os.environ.get("DATABASE_URL"))
        with conn.cursor() as cur:
            cur.execute("SELECT to_regclass(%s) IS NOT NULL, to_regclass('persona_lifecycle_universes') IS NOT NULL",
                        (trs.REQUESTS_TABLE,))
            have_requests, have_lifecycle = cur.fetchone()
            if not (have_requests and have_lifecycle):
                conn.rollback()
                log_fn("Trade requests skipped: trade-request or lifecycle tables not migrated.")
                return {"status": "skipped", "reason": "not_migrated"}
            from personality import lifecycle_store
            universe = lifecycle_store.universe_for_league(cur, sources.league_id(cur))
            if universe is None:
                conn.rollback()
                log_fn("Trade requests skipped: no lifecycle universe for this league.")
                return {"status": "skipped", "reason": "no_universe"}
            result = review_trade_requests(cur, universe, season, tick, mode, modes,
                                           user_team_ids=registry_user_team_ids(cur))
        if mode == "active":
            conn.commit()
        else:
            conn.rollback()
        out = {"status": result["status"], "season": season, "tick": tick, "counts": result.get("counts", {})}
        if mode == "shadow" and result.get("decisions") is not None:
            os.makedirs(TRADE_REQUEST_REPORTS, exist_ok=True)
            path = os.path.join(TRADE_REQUEST_REPORTS,
                                f"shadow_{universe['universe_id'].replace(':', '_')}_{season}_{tick:02d}.json")
            with open(path, "w") as fh:
                json.dump(result, fh, indent=1, sort_keys=True, default=str)
            out["report"] = path
        from personality import shadow_summary
        shadow_summary.record(conn, "trade_requests", universe["universe_id"], season, mode,
                              result.get("counts") or {}, report_path=out.get("report"), tick=tick)
        log_fn(f"Trade requests {season}:{tick} ({mode}): {out['counts']}")
        return out
    except Exception as e:  # noqa: BLE001 - never fatal to the ingest
        msg = f"Trade requests failed: {e}"
        log_fn(msg)
        traceback.print_exc()
        if conn is not None:
            try:
                conn.rollback()
            except Exception:  # noqa: BLE001
                pass
        try:
            send_notify(msg, title="Mu: trade requests failed", priority="default", tags=("warning",))
        except Exception:  # noqa: BLE001
            pass
        return {"status": "failed", "error": str(e)}
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass


# ----------------------------------------------------------------------------------------- league office ---
def franchise_closed_env():
    """True when JR has set LEAGUE_OFFICE_FRANCHISE_CLOSED (Madden at its main menu, franchise closed)."""
    return os.environ.get(FRANCHISE_CLOSED_ENV, "").strip().lower() in ("1", "true", "yes")


def league_office_stage(snapshot, log_fn=log):
    """{"stage", "wave", "season", "week"} as the league office will see the snapshot (league_state numbering), or
    None when it isn't one of the league office's stages."""
    try:
        from pipeline import league_office as lo
        stage, wave = lo.stage_and_wave(snapshot)
        return {"stage": stage, "wave": wave, "season": lo.league_season(snapshot, stage),
                "week": lo.league_week(snapshot, stage)}
    except Exception as e:      # noqa: BLE001 - StageError or a snapshot without a season block
        log_fn(f"League office stage not recognised for this save: {e}")
        return None


def league_office_stage_done(dsn, info):
    """True when league_office_runs already has a WRITTEN (or PLANNED: waiting for --recover) run for this stage,
    week and free-agency wave. A database without the table, or one that can't be read, counts as done (no-op)."""
    import psycopg
    try:
        with psycopg.connect(dsn) as conn, conn.cursor() as cur:
            cur.execute("SELECT to_regclass('public.league_office_runs')")
            reg = cur.fetchone()
            if not reg or not reg[0]:
                return True
            cur.execute("""SELECT 1 FROM league_office_runs WHERE season = %s AND stage = %s
                           AND week IS NOT DISTINCT FROM %s AND status IN ('WRITTEN', 'PLANNED')
                           AND COALESCE(summary->>'wave', '') = %s LIMIT 1""",
                        (info["season"], info["stage"], info["week"],
                         "" if info.get("wave") is None else str(info["wave"])))
            return cur.fetchone() is not None
    except Exception:
        return True


# ------------------------------------------------------------------------------------- NFL weekly mirror ---
MIRROR_UNCONFIRMED_REASON = "unconfirmed trade or claim"


def mirror_connect(dsn):
    """A read-only connection for the mirror checks (a short timeout so a missing database never stalls an ingest)."""
    import psycopg
    return psycopg.connect(dsn, connect_timeout=5)


def mirror_week_active(dsn, snapshot, log_fn=log):
    """(league office stage info, True) when the NFL weekly mirror is active for this save's own (season, stage,
    week), else (info, False). Never raises: a missing migration, an unknown stage or an unreadable database all
    mean "not a mirrored week" (NFL_WEEKLY_MIRROR_PLAN §2.10)."""
    info = league_office_stage(snapshot, log_fn=log_fn)
    if info is None or not dsn or not snapshot.get("players"):
        # No loaded franchise (the snapshot carries no players, e.g. a season-only one), no recognised stage or no
        # database: the mirror cannot be on for this save, and there is no roster to mirror anyway.
        return info, False
    try:
        from engines.nfl_mirror import store as mirror_store
        with mirror_connect(dsn) as conn, conn.cursor() as cur:
            return info, bool(mirror_store.mirror_active(cur, info["season"], info["stage"], info["week"]))
    except Exception as e:      # noqa: BLE001 - the mirror check never fails an ingest
        log_fn(f"[WARN] NFL mirror check skipped: {e}")
        return info, False


def _cached_mirror_rows(season):
    """{name: [row]} for the real-week files already in the nflverse cache; FileNotFoundError when one is missing.

    The mirror's league office run fetched these with refresh=True just before this, so a mirrored week reads
    them offline. The caller falls back rather than downloading from an ingest."""
    from engines.nfl_history.fetch import cache_path
    from engines.nfl_mirror import fetch as mirror_fetch
    names = ("rosters", "injuries", "depth", "games")
    files = mirror_fetch.file_list(season)
    paths = {}
    for name in names:
        path = cache_path(files[name][1])
        if not os.path.exists(path):
            raise FileNotFoundError(f"{path} is not cached")
        paths[name] = path
    return {name: list(mirror_fetch.read_rows(paths[name])) for name in names}


def mirror_unconfirmed_switches(season, real_week):
    """The real week's team-to-team switches with no hand-kept trade leg (`engines.nfl_mirror.trades`).

    Reads only the cached nflverse files, so an ingest never waits on the network for it."""
    from engines.nfl_mirror import real_state
    from engines.nfl_mirror import trades as mirror_trades
    rows = _cached_mirror_rows(season)

    def build(week):
        return real_state.build_week(rows["rosters"], rows["injuries"], rows["depth"], rows["games"], season, week)

    week = int(real_week)
    switches = mirror_trades.infer_switches(build(week - 1), build(week)) if week > 1 else []
    return mirror_trades.unconfirmed(switches, mirror_trades.read_trades())


def mirror_week_notice(dsn, season, week, log_fn=log):
    """The week-done notification fragment "mirror: N moves (M unconfirmed switches)" for a mirrored week, or "".

    N is the week's WRITTEN `nfl_mirror_moves` count. M is the real week's unconfirmed switches; when the cached
    files aren't there, the week's RELEASE moves that were planned as unconfirmed switches are counted instead.
    Never raises and never fails an ingest."""
    if season is None or week is None or not dsn:
        return ""
    try:
        from engines.nfl_mirror import store as mirror_store
        with mirror_connect(dsn) as conn, conn.cursor() as cur:
            if not mirror_store.installed(cur):
                return ""
            cur.execute("SELECT COUNT(*) FROM nfl_mirror_moves WHERE season = %s AND week = %s "
                        "AND status = 'WRITTEN'", (int(season), int(week)))
            row = cur.fetchone()
            moves = int(row[0]) if row and row[0] is not None else 0
            cur.execute("SELECT real_week FROM nfl_mirror_weeks WHERE season = %s AND week = %s",
                        (int(season), int(week)))
            row = cur.fetchone()
            real_week = int(row[0]) if row and row[0] is not None else None
            cur.execute("SELECT COUNT(*) FROM nfl_mirror_moves WHERE season = %s AND week = %s "
                        "AND kind = 'RELEASE' AND reason ILIKE %s",
                        (int(season), int(week), f"%{MIRROR_UNCONFIRMED_REASON}%"))
            row = cur.fetchone()
            planned = int(row[0]) if row and row[0] is not None else 0
    except Exception as e:      # noqa: BLE001 - a notification never fails an ingest
        log_fn(f"[WARN] NFL mirror notification skipped: {e}")
        return ""
    unconfirmed = planned
    if real_week is not None:
        try:
            unconfirmed = len(mirror_unconfirmed_switches(season, real_week))
        except Exception as e:      # noqa: BLE001 - fall back to the planned releases
            log_fn(f"[WARN] NFL mirror unconfirmed switches unavailable ({e}); counted the planned releases")
    return f"mirror: {moves} moves ({unconfirmed} unconfirmed switches)"


def league_office_command(snapshot_path, save_path, dsn):
    """The manual command that runs the league office on this snapshot later."""
    return (f"{FRANCHISE_CLOSED_ENV}=1 python3 -m pipeline.league_office --snapshot {snapshot_path} "
            f"--save '{save_path}' --dsn '{dsn}'")


def run_league_office(snapshot_path, save_path, dsn, dry_run=False, expected_sha256=None, log_fn=log):
    """Runs pipeline.league_office.run(cur, snapshot, save_path, stage="auto") in this process on the franchise's
    database. Never raises: returns {"status": "written" | "dry_run" | "failed" | "franchise_open" |
    "needs_recovery" | "skipped", "run_id", "error", "output_sha256", "stage", "replaced"}."""
    from pipeline import league_office as lo

    res = {"status": None, "run_id": None, "error": None, "output_sha256": None, "stage": None, "replaced": False,
           "dry_run": bool(dry_run)}
    if not save_path or not os.path.exists(save_path):
        return dict(res, status="skipped", error=f"save {save_path!r} not found")
    if expected_sha256 and file_sha256(save_path) != expected_sha256:
        return dict(res, status="skipped",
                    error="the save changed since it was read (a newer save will be ingested on its own)")
    with open(snapshot_path) as fh:
        snapshot = json.load(fh)
    reports = []

    def out(text):
        reports.append(text)

    def last_report():
        for text in reversed(reports):
            try:
                return json.loads(text)
            except (TypeError, ValueError):
                continue
        return {}

    log_fn(f"League office: {os.path.basename(save_path)} (stage auto, dry_run={bool(dry_run)})")
    try:
        import psycopg
        with psycopg.connect(dsn) as conn:
            run_id = lo.run(conn.cursor(), snapshot, save_path, stage="auto", dry_run=dry_run,
                            confirm_franchise_closed=franchise_closed_env(), out=out)
    except lo.FranchiseOpenError as e:
        return dict(res, status="franchise_open",
                    error=f"{e}. Left for a later retry (the watcher retries once Madden27.exe has closed; JR sets "
                          f"{FRANCHISE_CLOSED_ENV}=1 when he works at Madden's main menu).")
    except lo.RecoveryError as e:
        rep = last_report()
        run_id = rep.get("run_id")
        msg = str(e)
        if "--recover" not in msg:
            msg += f"; run `python3 -m pipeline.league_office --recover {run_id if run_id else '<run_id>'}`"
        return dict(res, status="needs_recovery", run_id=run_id, stage=rep.get("stage"), error=msg)
    except Exception as e:      # noqa: BLE001 - StageError, ProgressionIntegrationError, CompositionError, ...
        rep = last_report()
        return dict(res, status="failed", run_id=rep.get("run_id"), stage=rep.get("stage"),
                    error=f"{type(e).__name__}: {e}")
    rep = last_report()
    res.update(run_id=run_id, stage=rep.get("stage"))
    status = rep.get("status")
    if dry_run:
        return dict(res, status="dry_run")
    if status == "WRITTEN":
        return dict(res, status="written", replaced=bool(rep.get("replaced")), output_sha256=rep.get("output_sha256"),
                    retirement_window=(rep.get("summary") or {}).get("retirement_window"))
    return dict(res, status="failed", error=rep.get("error") or f"league office run {run_id} ended {status}")


def retirement_window_notice(result):
    """(line, priority) for the offseason notification from a written league office run's
    summary["retirement_window"] (RETIREMENT_WINDOW_PLAN §2.5), or None without one. High priority when a rostered
    player vanished or a restore hit a conflict."""
    from pipeline import retirement_window as rw

    window = (result or {}).get("retirement_window")
    if not isinstance(window, dict) or window.get("role") not in ("decision", "window"):
        return None          # in-season runs store only the roster image
    return rw.notice(window)


def report_league_office(result, save_name, log_fn=log):
    """Logs the league office result and notifies on a failure; returns a short line for the week's notification."""
    status = result.get("status")
    run = f" (run {result['run_id']})" if result.get("run_id") else ""
    if status == "written":
        line = (f"League office wrote {save_name}{run}" if result.get("replaced")
                else f"League office: nothing to write{run}")
        log_fn(line)
        return line
    if status == "dry_run":
        line = f"League office dry run{run} (nothing written)"
        log_fn(line)
        return line
    if status == "franchise_open":
        line = "League office waiting: Madden27.exe is running"
        log_fn(f"[WARN] League office not run on {save_name}: {result.get('error')}")
        return line
    if status == "skipped":
        line = f"League office skipped: {result.get('error')}"
        log_fn(line)
        return line
    title = "Mu: league office needs recovery" if status == "needs_recovery" else "Mu: league office failed"
    msg = f"League office on {save_name}{run} {status.replace('_', ' ')}: {result.get('error')}"
    log_fn(f"[ERROR] {msg}")
    send_notify(msg, title=title, priority="high", tags=("warning", "x"))
    return f"League office {status.replace('_', ' ')}{run}"


def _detect_stage_safe(snapshot):
    """Best-effort stage detection for ingest_snapshot; returns None when minimal test snapshots lack stage keys."""
    from pipeline import league_office as lo
    try:
        return lo.detect_stage(snapshot)
    except lo.StageError:
        return None


def _preseason_engines_needed(dsn, season):
    """True when CUTDOWN runs without PRESEASON having populated both gm_team_seasons and week-1 fantasy_projections."""
    if not dsn:
        return False
    try:
        import psycopg
        with psycopg.connect(dsn) as conn, conn.cursor() as cur:
            cur.execute("SELECT to_regclass('gm_team_seasons') IS NOT NULL")
            if cur.fetchone()[0]:
                cur.execute("SELECT 1 FROM gm_team_seasons WHERE season = %s LIMIT 1", (season,))
                if cur.fetchone() is None:
                    return True
            cur.execute("SELECT 1 FROM fantasy_projections WHERE season = %s AND week = 1 LIMIT 1", (season,))
            return cur.fetchone() is None
    except Exception:  # noqa: BLE001 - best-effort guard; step_preseason_engines handles its own errors
        return True


# The stops whose ingest may write the drafted class's actual picks into draft_prospects: DRAFT itself
# plans the class (no player row yet, so a no-op), and UDFA/CUTDOWN/PRESEASON come after Madden's draft
# has been recorded.
DRAFT_ACTUAL_STAGES = ("DRAFT", "UDFA", "CUTDOWN", "PRESEASON")


def write_draft_actuals(dsn, log_fn=log):
    """Write a drafted class's draft_prospects actual picks for one ingest (audit-cp M-4538 N2).

    Runs after a WRITTEN league office run at DRAFT/UDFA/CUTDOWN/PRESEASON, on a live franchise as
    well as a tuning database (JR, 2026-12-11: the hook is not tuning-gated; the data is truthful and
    feeds the live pick curve, `fo_quality` and the season ledger). The DRAFT run's stored
    `draft_plan` says which prospect each pick was, and the load that preceded the run recorded the
    drafted rookies as `players` rows. `pipeline.draft_results.load_from_draft_plan` joins them. A
    failure is a `[WARN]` and the ingest continues: a data step never fails an ingest."""
    try:
        import psycopg
        from pipeline import draft_results
        with psycopg.connect(dsn) as conn, conn.cursor() as cur:
            return draft_results.load_from_draft_plan(cur, log_fn=log_fn)
    except Exception as exc:  # noqa: BLE001 - a data step must never fail the ingest
        log_fn(f"[WARN] draft_prospects actual picks not written: {type(exc).__name__}: {exc}")
        return None


def ingest_snapshot(snapshot_path, save_season, save_week, dry_run=False, no_articles=False, no_engines=False,
                    save_name="", log_fn=log, save_path=None, league_office=False, league_office_dry_run=False,
                    save_sha256=None, stage_only=False):
    """load_save -> engines -> league office -> articles -> next week's mod pack against DATABASE_URL. Runs in the
    child process run_ingest starts. `league_office` runs the league office on `save_path` (checked against
    `save_sha256`); `stage_only` (an offseason stop) loads and runs the league office only."""
    from pipeline import load_save

    load_report = load_save.load(snapshot_path, season=save_season, commit=(not dry_run))
    log_fn(f"Load report: {load_report.get('league_state')}, players: {load_report.get('players')}, "
           f"completed games: {load_report.get('games_completed')}")

    if dry_run:
        log_fn("Dry run mode: database changes rolled back, skipping engines and articles.")
        return {"status": "success", "dry_run": True, "season": save_season, "week": save_week, "load_report": load_report}
    dsn = os.environ.get("DATABASE_URL")
    lo_result = None
    # Step: progression state for every player Mu has never tracked, before any progression stage plans
    with open(snapshot_path) as fh:
        snapshot = json.load(fh)
    new_players = bootstrap_new_players(dsn, snapshot, load_report.get("players_created_ids") or {},
                                        source_fingerprint=save_sha256, log_fn=log_fn)
    # Step: a persona identity for every player the universe has never seen (after the load wrote the rows;
    # never fatal; a database with no registered universe for this league is left alone).
    personality_identities = bootstrap_new_people(dsn, snapshot, season=save_season, log_fn=log_fn)

    # Step: is this week mirrored? The NFL weekly mirror owns the week's roster moves, so its ingest skips the GM
    # trade proposals, the newsroom articles and the press conferences (NFL_WEEKLY_MIRROR_PLAN §2.10).
    mirror_info, mirror_on = (None, False)
    if save_week is not None:
        mirror_info, mirror_on = mirror_week_active(dsn, snapshot, log_fn=log_fn)
        if mirror_on:
            log_fn(f"NFL mirror week: real week {mirror_info.get('week')} ({mirror_info.get('stage')})")

    # The personality switchboard, read once for this ingest (every feature off by default)
    modes = personality_modes(dsn, log_fn=log_fn)
    # Step: relationship producers (after the load, before the stage_only branch; off by default; never fatal)
    producers = step_relationship_producers(snapshot_path, save_season, dsn=dsn, log_fn=log_fn, modes=modes)
    # Step: CPU coach promises (after the producers wrote this tick's role windows; off by default; never fatal)
    coach_promises = step_coach_promises(snapshot_path, save_season, dsn=dsn, log_fn=log_fn, modes=modes)
    # Step: personality evolution (OFFSEASON_START only, after the producers, before the league office; off by default)
    evolution = step_personality_evolution(snapshot_path, save_season, dsn=dsn, log_fn=log_fn, modes=modes)
    # Step: focus refresh (OFFSEASON_START only, right after evolution, before the league office; off by default)
    focus_refresh = step_focus_refresh(snapshot_path, save_season, dsn=dsn, log_fn=log_fn, modes=modes)
    # Step: trade-request reviews (after producers and evolution; off by default; never fatal)
    trade_requests = step_trade_requests(snapshot_path, save_season, dsn=dsn, log_fn=log_fn, modes=modes)

    def step_league_office():
        nonlocal lo_result
        if not league_office:
            return None
        log_fn("Step 7e: league office")
        lo_result = run_league_office(snapshot_path, save_path, dsn, dry_run=league_office_dry_run,
                                      expected_sha256=save_sha256, log_fn=log_fn)
        if lo_result["status"] == "franchise_open":
            lo_result["retry_command"] = league_office_command(snapshot_path, save_path, dsn)
            log_fn(f"League office retry, by hand: {lo_result['retry_command']}")
        return report_league_office(lo_result, save_name, log_fn=log_fn)

    preseason_error = None
    draft_plan = None

    def result():
        out = {"status": "success", "dry_run": False, "season": save_season, "week": save_week,
               "load_report": load_report, "league_office": lo_result, "relationship_producers": producers,
               "coach_promises": coach_promises, "personality_evolution": evolution,
               "focus_refresh": focus_refresh, "trade_requests": trade_requests, "new_players": new_players,
               "personality_identities": personality_identities,
               "nfl_mirror_week": bool(mirror_on), "draft_plan": draft_plan}
        if preseason_error is not None:
            out["preseason_engines"] = {"status": "failed", "error": preseason_error}
        return out

    if stage_only:
        # An offseason stop: no weekly slate or mod pack, but OFFSEASON_START runs the post-Super-Bowl
        # archive/GM hot seat/coaching carousel before step_staff, and PRESEASON (or CUTDOWN if PRESEASON was
        # skipped) runs step_preseason_engines before the league office plans the new season.
        stage = _detect_stage_safe(snapshot)
        if not no_engines:
            if stage == "OFFSEASON_START":
                run_offseason_start_engines(save_season, log_fn=log_fn)
            elif stage == "PRESEASON" or (stage == "CUTDOWN" and _preseason_engines_needed(dsn, save_season)):
                log_fn(f"Step 7: start-of-season calibration engines (season {save_season})")
                try:
                    step_preseason_engines(save_season)
                except Exception as exc:  # noqa: BLE001 - fail-soft on stage_only so step_league_office() still runs
                    preseason_error = f"{type(exc).__name__}: {exc}"
                    log_fn(f"[WARN] Preseason engines failed on {stage} (continuing to league office): {preseason_error}")
        lo_line = step_league_office()
        # The drafted class's actual picks (audit-cp M-4538 N2, JR M-4540; live as well
        # as tuning since JR's 2026-12-11 allow-live ruling, M-4548): Madden sims the draft and the next
        # load records every drafted rookie as a players row; the league office's DRAFT plan says which
        # pick each prospect was. Joining them writes draft_prospects.actual_pick, without which
        # trade_value's pick curve is flat and no draft-day deal clears `accepts`; on a live franchise it
        # feeds the pick curve, fo_quality and the season ledger. It runs only when the league office
        # reports the stage it just wrote — a no-op before the class's players are loaded (the DRAFT stop)
        # and on a second ingest of the same stop; never fatal.
        draft_plan = None
        if (lo_result and lo_result.get("status") == "written"
                and lo_result.get("stage") in DRAFT_ACTUAL_STAGES):
            draft_plan = write_draft_actuals(dsn, log_fn=log_fn)
        rw_notice = retirement_window_notice(lo_result)
        rw_line, rw_priority = rw_notice if rw_notice else ("", "default")
        if rw_line:
            log_fn(rw_line)
        parts = [f"Ingested season {save_season} offseason stage from {save_name}."]
        if preseason_error:
            parts.append(f"Preseason engines failed ({preseason_error}).")
        if lo_line:
            parts.append(lo_line)
        if rw_line:
            parts.append(rw_line)
        priority = "high" if (rw_priority == "high" or preseason_error) else rw_priority
        tags = ("warning",) if priority != "default" else ("white_check_mark",)
        send_notify(" ".join(parts), title="Mu: offseason stage done", priority=priority, tags=tags)
        return result()

    if no_engines:
        log_fn("--no-engines: loaded only, skipping engines, league office and articles.")
        return result()

    # Step: engines
    if save_week is None:
        log_fn(f"Step 6b: rookie headshots (season {save_season})")
        step_rookie_headshots(save_season)
        log_fn(f"Step 7: start-of-season calibration engines (season {save_season})")
        step_preseason_engines(save_season)
    else:
        if mirror_on:
            run_weekly_engines(save_season, mode="weekly", log_fn=log_fn, gm=False)
        else:
            run_weekly_engines(save_season, mode="weekly", log_fn=log_fn)
        queue_nightly_jobs(save_season, save_week, log_fn=log_fn)

    # Step: league office (after the engines, before the articles, so they can report its moves; never fatal)
    lo_line = step_league_office()

    # Step: articles
    published = None
    mirror_line = ""
    if not no_articles and save_week is not None:
        if mirror_on:
            log_fn("NFL mirror week: no articles")
        else:
            log_fn("Step 8: newsroom articles")
            res = step_articles(save_season, week=save_week)
            published = f"slate for Week {res.get('week')}: {res.get('status')}"
            if res.get("status") not in ("published", "skipped_exists", "season_complete"):
                raise WeekStopped(f"Articles did not publish ({res})")

    # The mirror week's move count and its unconfirmed switches, read after the league office wrote the week.
    if mirror_on:
        mirror_line = mirror_week_notice(dsn, save_season, save_week, log_fn=log_fn)

    # Step: the mod pack for the user teams' next game (the save's current week is Madden's next unplayed week)
    if save_week is not None:
        prepare_next_week_mod_pack(dsn, save_season, save_week, log_fn=log_fn)

    # PRESEASON / CUTDOWN runs are in the retirement window too (RETIREMENT_WINDOW_PLAN §2.1)
    rw_notice = retirement_window_notice(lo_result)
    rw_line, rw_priority = rw_notice if rw_notice else ("", "default")
    if rw_line:
        log_fn(rw_line)
    send_notify(
        f"Ingested season {save_season} week {save_week or 'preseason'} from {save_name}. "
        f"{published or 'Articles skipped.'}" + (f" {lo_line}." if lo_line else "") + (f" {rw_line}" if rw_line else "")
        + (f" {mirror_line}" if mirror_line else ""),
        title="Mu: week done", priority=rw_priority,
        tags=("white_check_mark",) if rw_priority == "default" else ("warning",)
    )

    return result()


def press_week(dsn, season):
    """The season's latest week with completed games: the games an ingest just loaded (the save is made after
    Advance Week, so its own week is Madden's next unplayed one). None when the season has no completed game or the
    press tables aren't installed (an unmigrated database simply has no pressers)."""
    if season is None:
        return None
    import psycopg
    with psycopg.connect(dsn) as conn, conn.cursor() as cur:
        cur.execute("""SELECT to_regclass('public.press_conferences') IS NOT NULL AS press_installed,
                              (SELECT MAX(week) FROM games WHERE season = %s AND status = 'COMPLETED') AS latest_week""",
                    (int(season),))
        row = cur.fetchone()
    if not row or not row[0] or row[1] is None:
        return None
    return int(row[1])


def press_log_path(season, week, log_dir=None):
    """The press child's own log file: `<log_dir>/press_s<season>_w<week>.log` (one file per week, appended)."""
    return os.path.join(log_dir or PRESS_LOG_DIR, f"press_s{int(season)}_w{int(week)}.log")


def start_press_week(dsn, season, week, log_fn=log, log_dir=None):
    """Spawn `newsroom.press_room run-week` detached after the articles and the mod pack (PRESS_CONFERENCE_PLAN
    §2.2); never waits for it and never fails the ingest.

    The child's stdout and stderr go to its own persistent log file (`press_log_path`), appended, so a failed
    presser's `[press_room] conference <id> FAILED: <error>` line and its timings survive the run instead of
    being discarded (audit-cp week-3 F1 MED: 29 of 32 pressers failed and left no trace). The parent closes its
    own copy of the handle right after Popen, so the child owns the only one. An unwritable log directory is
    logged and the child's output falls back to DEVNULL rather than failing the ingest.
    """
    cmd = [sys.executable, "-m", "newsroom.press_room", "run-week",
           "--season", str(int(season)), "--week", str(int(week))]
    log_path = press_log_path(season, week, log_dir)
    log_file = None
    try:
        os.makedirs(os.path.dirname(os.path.abspath(log_path)), exist_ok=True)
        log_file = open(log_path, "ab")
    except OSError as exc:
        log_fn(f"Press conferences: could not open {log_path} for the run-week output ({exc}); "
               "its output is discarded this run.")
    try:
        subprocess.Popen(cmd, cwd=ROOT, env={**os.environ, "DATABASE_URL": dsn}, start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=log_file or subprocess.DEVNULL,
                         stderr=subprocess.STDOUT if log_file is not None else subprocess.DEVNULL)
    finally:
        if log_file is not None:
            log_file.close()
    if log_file is not None:
        log_fn(f"Press conferences: run-week for season {season} week {week} started in the background; "
               f"output goes to {log_path}.")
    else:
        log_fn(f"Press conferences: run-week for season {season} week {week} started in the background.")


def run_ingest(snapshot_path, dsn, save_season, save_week, dry_run=False, no_articles=False, no_engines=False,
               save_name="", log_fn=log, save_path=None, league_office=False, league_office_dry_run=False,
               save_sha256=None, stage_only=False):
    """Runs ingest_snapshot in a child process with DATABASE_URL=dsn (most modules read it at import time);
    returns the child's result dict."""
    result_path = os.path.join(os.path.dirname(snapshot_path), "ingest_result.json")
    cmd = [sys.executable, "-m", "pipeline.watch_save", "--ingest", snapshot_path,
           "--season", str(save_season), "--save-name", save_name]
    if save_week is not None:
        cmd += ["--week", str(save_week)]
    if dry_run:
        cmd.append("--dry-run")
    if no_articles:
        cmd.append("--no-articles")
    if no_engines:
        cmd.append("--no-engines")
    if league_office:
        cmd += ["--run-league-office", "--save-path", save_path]
        if save_sha256:
            cmd += ["--save-sha256", save_sha256]
        if league_office_dry_run:
            cmd.append("--league-office-dry-run")
    if stage_only:
        cmd.append("--stage-only")
    # PYTHONUNBUFFERED: Steps 1–7 print with bare `print()` before the media step line-buffers its own stdout
    # (`newsroom.media_guard.line_buffer_stdout`), so without it a SIGTERM still loses their lines (P8-17, F5).
    child_env = {**os.environ, "DATABASE_URL": dsn, "PYTHONUNBUFFERED": "1"}
    # A tuning season must not spend API budget (P2-07): the whole child process runs with every LLM seam
    # falling back to templates. An explicit MU_NO_LLM=0 is the operator's deliberate override.
    if is_tuning_db(db_name_of(dsn)) and not os.environ.get("MU_NO_LLM"):
        child_env["MU_NO_LLM"] = "1"
        log_fn(f"{db_name_of(dsn)}: model calls disabled for this tuning ingest (MU_NO_LLM=1)")
    p = subprocess.run(cmd, cwd=ROOT, env=child_env)
    if p.returncode != 0 or not os.path.exists(result_path):
        raise WatcherError(f"Ingest of {save_name} into {db_name_of(dsn)} failed (exit {p.returncode}); see the log above.")
    with open(result_path) as fh:
        result = json.load(fh)
    # Press conferences (PRESS_CONFERENCE_PLAN §2.2): the ingest has loaded, run the engines, written the
    # national slate and the mod pack; now start this week's pressers in a detached process. Never on a dry
    # run, with the articles or engines skipped, for a preseason / no-week save, or in an NFL mirror week (§2.10).
    if result.get("nfl_mirror_week"):
        log_fn("NFL mirror week: no press conferences")
    elif not dry_run and not no_articles and not no_engines and save_week is not None:
        try:
            press = press_week(dsn, save_season)
            if press is not None:
                start_press_week(dsn, save_season, press, log_fn)
        except Exception as e:      # noqa: BLE001 - a presser never fails the week
            log_fn(f"[WARN] press conference week not started: {e}")
    return result


def run_league_office_child(snapshot_path, dsn, save_path, save_sha256=None, dry_run=False):
    """A retry of the league office alone (after a franchise-open refusal), in a child process with
    DATABASE_URL=dsn; returns run_league_office's result."""
    result_path = os.path.join(os.path.dirname(snapshot_path), LO_RESULT)
    if os.path.exists(result_path):
        os.remove(result_path)
    cmd = [sys.executable, "-m", "pipeline.watch_save", "--league-office-only", snapshot_path,
           "--save-path", save_path]
    if save_sha256:
        cmd += ["--save-sha256", save_sha256]
    if dry_run:
        cmd.append("--league-office-dry-run")
    p = subprocess.run(cmd, cwd=ROOT, env={**os.environ, "DATABASE_URL": dsn})
    if p.returncode != 0 or not os.path.exists(result_path):
        return {"status": "failed", "error": f"league office child failed (exit {p.returncode}); see the log above"}
    with open(result_path) as fh:
        return json.load(fh)


def freeze_week(db, dsn, save_path, label, season, week, stage=None, extra=None, log_fn=log):
    """The paired database + save freeze after an ingest (pipeline/weekly_freeze.py). Never fatal: a failure is
    logged and notified and returns None."""
    try:
        m = weekly_freeze.freeze(db, dsn, save_path, label, season=season, week=week, stage=stage, extra=extra)
        log_fn(f"Freeze {db}/{label}: dump {m['dump_bytes'] / 1e6:.1f} MB, save {m.get('save_name')}")
        return m
    except Exception as e:      # noqa: BLE001 - a freeze never stops the week
        msg = f"Freeze {db}/{label} failed: {e}"
        log_fn(f"[ERROR] {msg}")
        send_notify(msg, title="Mu: weekly freeze failed", priority="high", tags=("warning",))
        return None


def bootstrap_new_players(dsn, snapshot, created_ids=None, *, source_fingerprint=None, log_fn=log):
    """Give every player Mu has never tracked his neutral progression state (JR, 2026-11-10).

    `prepare_pass` treats missing state as a hard failure, and only `league_office setup` and the ingest that
    seeds a tuning database ever bootstrap — so before this hook a drafted rookie failed the whole first
    regular week he was rostered ("player 2848: explicit neutral bootstrap required", 2027 week 1 of
    madden_tune_p2g). A newcomer has no Mu history to adopt, so his save ConfidenceRating is Madden's own
    and is not the setup pass's neutrality proof; form starts neutral.

    Eligibility is the database's — no `progression_player_state` row and no `progression_events` row — not
    "the players this load created", so a newcomer stranded by an older load, an unrecognised stage, a
    missing rating or an exception is healed at the next ingest. A player with event history but no state is
    left for `prepare_pass` to refuse. `created_ids` is the ingest's creation report, kept for the caller's
    shape; it no longer decides eligibility.

    Skipped while the database has no progression state at all: that is the seeding load, which keeps its
    own neutrality gate (a played save's seed must still refuse, TUNING_LEAGUE.md). Never raises: a failure
    is a warning and the next ingest retries.
    """
    if not dsn or not snapshot or not snapshot.get("players"):
        return 0
    try:
        import psycopg
        from engines import progression_checkpoint as pc
        with psycopg.connect(dsn) as conn, conn.cursor() as cur:
            cur.execute("SELECT to_regclass('public.progression_player_state')")
            reg = cur.fetchone()
            if not reg or not reg[0]:
                return 0                                   # a database without managed progression
            cur.execute("SELECT count(*) FROM progression_player_state")
            if not cur.fetchone()[0]:
                return 0                                   # the seeding load: its own bootstrap decides
            stage = league_office_stage(snapshot, log_fn=log_fn)
            if stage is None:
                log_fn("[WARN] progression newcomer check deferred to the next ingest: "
                       "the save is not at a league office stage")
                return 0
            from pipeline import league_office as lo
            application_season = lo.setup_application_season(stage["stage"], stage["season"])
            source = source_fingerprint or pc.fingerprint(snapshot)
            rows, no_ratings = pc.bootstrap_untracked(cur, snapshot, application_season,
                                                      source_fingerprint=source)
            conn.commit()
        if no_ratings:
            log_fn(f"[WARN] progression newcomer bootstrap skipped {len(no_ratings)} players with no ratings "
                   f"in the save: {no_ratings[:5]}")
        if rows:
            log_fn(f"Progression: neutral bootstrap for {len(rows)} never-tracked players "
                   f"(application season {application_season}).")
        return len(rows)
    except Exception as e:      # noqa: BLE001 - a missing bootstrap must not fail the ingest
        log_fn(f"[WARN] could not bootstrap progression for never-tracked players: {e} (the next ingest retries)")
        return 0


# The arrival-identity hook's standing approval (PLAYER_IDENTITY_ARRIVALS_PLAN §2.2, JR 2026-11-30). The same
# reason goes on every `arrival:<season>` / `class:<season>` classification receipt and on the review receipt of the
# batch the hook applies, so one sentence records who authorised the rule and why.
ARRIVAL_RECEIPT_REASON = (
    "Every player who joins the tuned league after the 2026 universe anchor is a generated identity, allocated "
    "at his first appearance under arrival:<season> (PLAYER_IDENTITY_ARRIVALS_PLAN §2.2, approved by JR 2026-11-30).")
ARRIVAL_REVIEWED_AT = "2026-11-30"
# The hook is not a person reviewing a manifest: it applies under JR's standing approval, so its receipts name the
# rule (never a bare "JR") and carry the approval behind it (M-3212, JR's option (a)). `approval_ref` cites the
# decision block the standing approval was given for; `approved_by` is the person who gave it.
ARRIVAL_STANDING_RULE = "standing-rule:PLAYER_IDENTITY_ARRIVALS"
ARRIVAL_APPROVED_BY = "JR"
ARRIVAL_APPROVAL_REF = "M-3164 D1–D4"
ARRIVALS_ENV = "MU_PERSONALITY_ARRIVALS"

# The league office's stages (pipeline.league_office.STAGES) as lifecycle cutoff phases (personality.lifecycle.PHASES).
# OFFSEASON_START is Madden's staff stop, which the league office runs BEFORE re-sign, free agency and the draft
# (pipeline/league_office.py OFFSEASON_STOPS), so it maps to `resign` at its own league week (24): it sorts after the
# playoffs and before the RESIGN stop (25) instead of after the draft, where a binding dated `post_draft` made
# `bind_db_players` refuse every later stop (M-3188 H3). COMBINE and PRO_DAY sit inside the free-agency period; UDFA
# follows the draft. CUTDOWN and PRESEASON are the new league year (see ARRIVAL_NEW_YEAR_STAGES). A stage the map does
# not know falls back to regular_season.
ARRIVAL_STAGE_PHASES = {
    "REGULAR_WEEK": "regular_season", "PLAYOFF_WEEK": "playoffs", "OFFSEASON_START": "resign",
    "RESIGN": "resign", "FREE_AGENCY": "free_agency", "COMBINE": "free_agency", "PRO_DAY": "free_agency",
    "DRAFT": "draft", "UDFA": "draft", "CUTDOWN": "preseason", "PRESEASON": "preseason",
}
# The stages whose cutoff season is the snapshot's calendar year, not the league office's league season
# (pipeline.league_office.league_season answers year - 1 there). A 2028 PRESEASON cutoff must sort after the whole
# 2027 season and before the 2028 regular season, and it must name the season `load_save` writes to
# `player_seasons` (the calendar year), or M-3188 M3 would read every preseason arrival as backlog (H3).
ARRIVAL_NEW_YEAR_STAGES = ("PRESEASON", "CUTDOWN")
# Both new-year stages sit in the `preseason` lifecycle phase, so the cutoff's `sequence` alone decides which is
# earlier. `league_office.league_week` numbers them CUTDOWN 31 / PRESEASON 32 (`STAGE_WEEKS`, a stored contract that
# `league_office_runs.week` and other code depend on), which is NOT chronological: Madden plays PRESEASON before
# `PRESEASON_CUTDOWN_WEEK` and CUTDOWN from it (`league_office.stage_and_wave`). The hook therefore orders the two
# stages itself, so a save that goes PRESEASON then CUTDOWN produces a rising cutoff and a CUTDOWN cutoff never reads
# the earlier PRESEASON binding as `future/binding_after_cutoff` (M-3230 N2). Rows already written with the old
# numbers stay readable: a PRESEASON binding (32) is not after a CUTDOWN cutoff (32).
ARRIVAL_NEW_YEAR_SEQUENCES = {"PRESEASON": 31, "CUTDOWN": 32}
ARRIVALS_ENABLED_VALUES = ("1", "true", "on", "yes")
ARRIVALS_CONNECT_TIMEOUT = 5      # seconds: a missing database must never stall an ingest (M-3188 LOW 5)


def arrivals_enabled():
    """True only when MU_PERSONALITY_ARRIVALS names an enabling value (plan R5's opt-in; M-3188 H2).

    The step is **off** unless this says on: unset, empty, `0`, `off`, `false`, `no` — in any case — all leave it
    disabled (LOW 2)."""
    return str(os.environ.get(ARRIVALS_ENV) or "").strip().lower() in ARRIVALS_ENABLED_VALUES


def arrival_cutoff(snapshot, season, log_fn=log):
    """The lifecycle cutoff for this ingest's snapshot: league_office_stage's season/week as {season, phase, sequence}.

    `sequence` is the league office's week number for the stage (0 when it has none), except PRESEASON and CUTDOWN,
    which take the hook's own chronological order (ARRIVAL_NEW_YEAR_SEQUENCES: PRESEASON before CUTDOWN, M-3230 N2).
    When the stage cannot be read the cutoff falls back to the caller's season at regular_season week
    `season.week_index` (0 when absent), so a save with no recognised stage still allocates its arrivals instead of
    deferring them. None only when there is no season to build a cutoff from. PRESEASON and CUTDOWN take the
    snapshot's calendar year (the new season, ARRIVAL_NEW_YEAR_STAGES)."""
    info = league_office_stage(snapshot, log_fn=log_fn)
    if info is not None and info.get("season") is not None:
        stage = info.get("stage")
        cutoff_season = int(info["season"])
        if stage in ARRIVAL_NEW_YEAR_STAGES:
            year = (snapshot.get("season") or {}).get("calendar_year")
            cutoff_season = int(year) if isinstance(year, int) else cutoff_season + 1
        sequence = ARRIVAL_NEW_YEAR_SEQUENCES.get(stage, info.get("week"))
        return {"season": cutoff_season,
                "phase": ARRIVAL_STAGE_PHASES.get(stage, "regular_season"),
                "sequence": int(sequence or 0)}
    if season is None:
        return None
    week = (snapshot.get("season") or {}).get("week_index")
    return {"season": int(season), "phase": "regular_season",
            "sequence": int(week) if isinstance(week, int) and week >= 0 else 0}


def _arrivals_precheck(cur, universe_id, pgid_ns, pgids, cutoff_season):
    """(anchored, new_count) in ONE statement: is a starting roster on record, and how many snapshot pgids are new.

    Anchored means the universe holds at least one player person, which only an applied (or creator-hooked)
    starting-roster classification produces; a staff-only universe has none and the hook leaves it alone
    (M-3188 H2, `no_anchor_roster`). `new_count` is the plan R5 measurement's query (M-3188 M1): snapshot pgids
    with no open `save-pgid` binding, so a no-op ingest returns before `export_state` and the full manifest.

    A pgid that is unbound only because it is **backlog** is not new (M-3230 N3): one whose `player_seasons` history
    starts before `cutoff_season` is left `pending/arrival_before_cutoff` for the reviewed path by
    `lifecycle.validate_inventory`, so it stays unbound for as long as nobody reviews it. Counting it here made
    every later ingest re-run the full `export_state` pass (~18 s on p5_shadow) and never take the fast path. The
    exclusion is only this cheap test: `_arrival_first_seasons` + `validate_inventory` remain the authority on what
    is backlog, and a first season that is not before the cutoff season (including the cutoff season itself) counts,
    so a genuinely new arrival is never suppressed."""
    cur.execute('''SELECT EXISTS (SELECT 1 FROM persona_lifecycle_people WHERE universe_id = %s AND role = 'player'),
                          (SELECT count(*) FROM unnest(%s::text[]) AS s(pgid)
                           WHERE NOT EXISTS (SELECT 1 FROM persona_lifecycle_bindings b
                                             WHERE b.universe_id = %s AND b.role = 'player' AND b.namespace = %s
                                               AND b.external_id = s.pgid AND b.valid_to IS NULL)
                             AND s.pgid NOT IN (SELECT p.madden_pgid::text FROM players p
                                                JOIN player_seasons ps ON ps.player_id = p.id
                                                WHERE p.madden_pgid IS NOT NULL AND ps.season < %s))''',
                (universe_id, [str(int(p)) for p in pgids], universe_id, pgid_ns, int(cutoff_season)))
    row = cur.fetchone()
    if not row:
        return False, 0
    return bool(row[0]), int(row[1])


def _arrivals_anchored(cur, universe_id):
    """The H2 anchored-roster gate on its own: True when the universe holds at least one player person.

    Used only when the combined pre-check cannot run (M-3230 N3), so the optimisation's failure never drops the
    safety gate it carries."""
    cur.execute('''SELECT EXISTS (SELECT 1 FROM persona_lifecycle_people
                                  WHERE universe_id = %s AND role = 'player')''', (universe_id,))
    row = cur.fetchone()
    return bool(row[0]) if row else False


def _arrival_first_seasons(cur, pgids):
    """{pgid: earliest player_seasons.season} for the snapshot's pgids the database has history for (plan R2).

    The hook passes this into validate_inventory (M-3188 M3): a newcomer whose first season predates the cutoff
    season is backlog from a disabled, failed or late hook and stays pending for the reviewed path."""
    pgids = [int(p) for p in pgids]
    if not pgids:
        return {}
    cur.execute('''SELECT p.madden_pgid, MIN(ps.season) FROM players p
                   JOIN player_seasons ps ON ps.player_id = p.id
                   WHERE p.madden_pgid = ANY(%s) GROUP BY p.madden_pgid''', (pgids,))
    return {int(pgid): int(first) for pgid, first in cur.fetchall() if pgid is not None and first is not None}


def _arrival_receipt(scope, source_ref, source_sha256):
    """One generated standing classification receipt for a scope this run classifies people under (§2.2).

    The reviewer is the standing rule, not a person: the hook never reviewed a manifest, so it must not claim a
    human receipt (M-3212). `approved_by`/`approval_ref` carry the standing approval behind the rule."""
    return {"scope": scope, "origin": "generated", "reviewer": ARRIVAL_STANDING_RULE,
            "approved_by": ARRIVAL_APPROVED_BY, "approval_ref": ARRIVAL_APPROVAL_REF,
            "reviewed_at": ARRIVAL_REVIEWED_AT, "effective_at": ARRIVAL_REVIEWED_AT, "reason": ARRIVAL_RECEIPT_REASON,
            "source_ref": source_ref, "source_sha256": source_sha256}


def bootstrap_new_people(dsn, snapshot, *, season, cutoff=None, log_fn=log):
    """Allocate a persona identity for every player the universe has never seen (JR 2026-11-30).

    The stock universe is anchored once, so only the anchor's roster and that season's class ever got identities
    and a newcomer whose `Draft` window has closed could never be allocated (PLAYER_IDENTITY_ARRIVALS_PLAN §1). This
    ingest hook is `bootstrap_new_players`' twin: eligibility is the database's, decided by the universe's exported
    state (`export_state`), so a pgid with a `save-pgid:<lifetime>` binding is a known person on the alias hand-off
    and only a pgid with no binding takes the arrival branch (`personality.lifecycle.validate_inventory(..., existing=)`,
    §2.1). It runs only when this database has registered a universe for the snapshot's league; it never registers
    one, never reads a review file, and never writes a manifest to disk.

    The standing classification receipts (§2.2) are built in process: `arrival:<season>` for the cutoff season, and
    `class:<season+1>` (this codebase's load_save convention for the coming class) when the snapshot still carries
    `status == 'Draft'` players. `cutoff` is the caller's, else `arrival_cutoff` derives it from the snapshot's league
    office stage. Both the classification receipts and the batch's review receipt name the standing rule
    (`standing-rule:PLAYER_IDENTITY_ARRIVALS`, with `approved_by: JR` and the approval reference), never a person,
    and `validate_review` accepts that rule only for `arrival:`/`class:` scopes (M-3212, JR's option (a)), so no
    second approval path exists and a standing receipt can never authorise a roster, person, staff or revert scope.

    Bounded and quiet: at most one apply per ingest, applied in one transaction and committed once, with this
    snapshot's loaded players then bound to their `db-player` alias in the same transaction (`bind_db_players`).
    A run that would initialize nobody writes nothing (a second ingest of the same snapshot is a no-op). A failure
    is a `[WARN]` line and `{applied: False, error}`, never fatal: the next ingest retries.

    Three gates before any of that work happens (M-3188):
    - **Opt-in.** `MU_PERSONALITY_ARRIVALS` must name an enabling value (`1`, `true`, `on`, `yes`); unset or anything
      else, `0`/`off`/`false`/`no` included, disables the step outright (plan R5, H2).
    - **An anchored roster.** A universe with no player person at all is staff-only (never ingested from a save or
      creator-hooked), so the hook returns `no_anchor_roster` instead of labelling a whole franchise `arrival:<year>`
      (H2).
    - **Something new.** One SQL pre-check (`_arrivals_precheck`) counts the snapshot's pgids that have no open
      `save-pgid` binding **and** no `player_seasons` history before the cutoff season (a backlog pgid is unbound
      by design and is left to the reviewed path, M-3230 N3); when there are none the hook returns before
      `export_state` and `plan_lifecycle`, so a no-op ingest costs one query (plan R5, M1). A pre-check that cannot
      run (a database without `players`/`player_seasons`) falls back to the full path and keeps the anchored-roster
      gate through its own statement, never a silent skip.

    Plan R2 (M3) is enforced through `first_seasons`: an arrival whose `player_seasons` history starts before the
    cutoff season is left pending (`arrival_before_cutoff`) for the reviewed back-allocation, never keyed to the
    wrong season for life.

    Returns {applied, batch_id, initialised, bound, scopes, manifest_sha256, reason/error}."""
    if not arrivals_enabled():
        return {"applied": False, "reason": "disabled"}
    if not dsn or not snapshot or not snapshot.get("players"):
        return {"applied": False, "reason": "no_snapshot"}
    league_id = (snapshot.get("franchise") or {}).get("league_id")
    if league_id is None:
        return {"applied": False, "reason": "no_universe"}
    pgids = [p.get("pgid") for p in snapshot.get("players") or [] if p.get("pgid") is not None]
    try:
        import psycopg
        from personality import core, lifecycle as L, lifecycle_store as LS
        with psycopg.connect(dsn, connect_timeout=ARRIVALS_CONNECT_TIMEOUT) as conn, conn.cursor() as cur:
            try:
                installed = LS.available(cur)
                universe = LS.universe_for_league(cur, league_id) if installed else None
            except Exception as e:      # noqa: BLE001 - no migration, no universe: nothing to do (never fatal)
                conn.rollback()
                log_fn(f"Personality: arrival identities skipped, the league's universe cannot be read ({e}).")
                return {"applied": False, "reason": "no_universe"}
            if universe is None:
                log_fn(f"Personality: arrival identities skipped, no universe is registered for league {league_id}.")
                return {"applied": False, "reason": "no_universe"}
            cutoff = cutoff or arrival_cutoff(snapshot, season, log_fn=log_fn)
            if cutoff is None:
                return {"applied": False, "reason": "no_cutoff"}
            # H2 + M1 in one statement: no anchor roster, or nothing new, is a quiet early return.
            try:
                anchored, new = _arrivals_precheck(cur, universe["universe_id"], L.pgid_namespace(universe), pgids,
                                                   cutoff["season"])
            except Exception as e:      # noqa: BLE001 - a pre-check that cannot run must not suppress the work
                # The pre-check is only a cheap "is there anything to do" test (M-3230 N3). It reads
                # players/player_seasons, which a database without them (personality only) cannot answer: run the
                # full path then, because a failed check is not evidence that nothing is new. The anchored-roster
                # gate keeps its own statement so H2 is never lost to the optimisation's failure.
                conn.rollback()         # a failed statement leaves the transaction unusable
                log_fn(f"Personality: the arrival pre-check could not run ({e}); running the full pass.")
                anchored, new = _arrivals_anchored(cur, universe["universe_id"]), 1
            if not anchored:
                conn.rollback()
                log_fn("Personality: arrival identities skipped, the universe has no anchored starting roster "
                       "(no player person on record).")
                return {"applied": False, "reason": "no_anchor_roster"}
            if not new:
                conn.rollback()
                return {"applied": False, "initialised": 0, "reason": "no_new_pgids"}
            first_seasons = _arrival_first_seasons(cur, pgids)
            snapshot_sha = L.snapshot_sha256(snapshot)
            source_ref = (snapshot.get("meta") or {}).get("source") or "ingest snapshot"
            scopes = [f"arrival:{cutoff['season']}"]
            if any(p.get("status") == "Draft" for p in snapshot.get("players") or []):
                scopes.append(f"class:{cutoff['season'] + 1}")      # the coming class, load_save's convention
            classifications = {"receipts": [_arrival_receipt(s, source_ref, snapshot_sha) for s in scopes]}
            export = LS.export_state(cur, universe["universe_id"])
            inventory = L.validate_inventory(snapshot, classifications, universe=universe, cutoff=cutoff,
                                             existing=export, first_seasons=first_seasons)
            catalogue = core.legacy.load_traits()
            manifest = L.plan_lifecycle(inventory, export, core_version=core.CORE_VERSION,
                                        catalogue_version=core.catalogue_version(catalogue), catalogue=catalogue)
            initialised = sum(1 for p in manifest["people"] if p.get("action") == "initialize")
            if not initialised:
                conn.rollback()
                missed = sum(1 for i in inventory.get("issues") or [] if i.get("kind") == "arrival_before_cutoff")
                if missed:
                    log_fn(f"Personality: {missed} newcomer(s) first appeared before season {cutoff['season']}; "
                           f"left pending for the reviewed back-allocation.")
                return {"applied": False, "initialised": 0, "scopes": scopes}
            review = {"reviewer": ARRIVAL_STANDING_RULE, "approved_by": ARRIVAL_APPROVED_BY,
                      "approval_ref": ARRIVAL_APPROVAL_REF, "scopes": list(scopes),
                      "reviewed_manifest_sha256": manifest["manifest_sha256"],
                      "decision": "approve", "reason": ARRIVAL_RECEIPT_REASON, "reviewed_at": ARRIVAL_REVIEWED_AT}
            batch = LS.import_identities(cur, manifest, league_id=league_id, snapshot_sha256=snapshot_sha,
                                         expected_hash=manifest["manifest_sha256"], review_receipt=review)
            bound = LS.bind_db_players(cur, manifest)
            conn.commit()
        log_fn(f"Personality: arrival identities for {initialised} newcomers (batch {batch['batch_id']}).")
        return {"applied": True, "batch_id": batch["batch_id"], "initialised": initialised,
                "bound": bound.get("bound", 0), "bind_counts": bound, "scopes": scopes,
                "manifest_sha256": manifest["manifest_sha256"]}
    except Exception as e:      # noqa: BLE001 - a missing identity must not fail the ingest
        log_fn(f"[WARN] could not allocate arrival identities for newcomers: {e} (the next ingest retries)")
        return {"applied": False, "error": str(e)}


def bootstrap_tuning_progression(dsn, db, snapshot, season, source_fingerprint=None, log_fn=log):
    """Give a freshly seeded tuning database the neutral progression bootstrap `league_office setup` gives a live
    franchise.

    A tuning database is seeded from `init_db.sql` and then loaded, which never touches progression state. The league
    office refuses at the first progression stage without it — "explicit neutral bootstrap is required before offseason
    progression" at OFFSEASON_START and "player N: explicit neutral bootstrap required" at a season's first regular
    week (2026-11-10, madden_tune_p2f and madden_tune_p2e). The tuning league's clone source is CAREER-MU2026, which
    `setup` produced with every ConfidenceRating at 50, so the save is neutral by construction; a save that isn't is
    left alone with a warning. Never raises: a failure is a warning on the ingest.
    """
    if not is_tuning_db(db) or not snapshot:
        return 0                       # nothing to bootstrap from
    try:
        confidences = {p.get("confidence") for p in (snapshot or {}).get("players") or []
                       if p.get("confidence") is not None}
        if confidences - {50}:
            log_fn(f"[WARN] progression bootstrap skipped for {db}: the save is not neutral "
                   f"(ConfidenceRating {sorted(confidences)[:5]})")
            return 0
        import psycopg
        from engines import progression_checkpoint as pc
        with psycopg.connect(dsn) as conn, conn.cursor() as cur:
            rows = pc.bootstrap_pass(cur, snapshot, season, source_fingerprint=source_fingerprint, form_neutral=True)
            conn.commit()
        log_fn(f"Progression: neutral bootstrap for {len(rows)} players (season {season}).")
        return len(rows)
    except Exception as e:      # noqa: BLE001 - a missing bootstrap must not fail the ingest
        log_fn(f"[WARN] could not bootstrap progression in {db}: {e}")
        return 0


def standard_picks_locked(cur, draft_season):
    """(numbered, total) of the draft's standard (non-compensatory) picks that carry an overall number.

    A compensatory pick row is inserted *numbered* by `compensatory_picks_run` at the free-agency waves, before
    the draft, and a standard slot carries an empty `pick_suffix` (a comp's is '01'..'09'). Counting any
    numbered row therefore reads a fully comped class as "already locked" and skips the lock: madden_tune_p2g's
    2027 draft had the 10 comps numbered and all 224 standard picks NULL, so its DRAFT stage signed only those
    10 (2026-11-10, M-0272). The class is locked only when every standard row it has is numbered; a class with
    some NULL standard rows (a writer inserted one after the lock, or a manual edit) must still be locked.
    """
    cur.execute("""SELECT count(*) FILTER (WHERE overall_pick IS NOT NULL), count(*) FROM draft_picks
                   WHERE draft_season = %s AND COALESCE(pick_suffix, '') = ''""",
                (draft_season,))
    numbered, total = cur.fetchone()
    return int(numbered), int(total)


def lock_tuning_draft_order(dsn, db, log_fn=log):
    """Lock the coming draft's order in a tuning database before the DRAFT stage runs (P2-03).

    The live franchise's Draft Room locks the order by hand (`engines.draft_room.lock_order`)
    and JR can apply fixes while doing it; a tuning league has nobody to press the button, and
    without the order the league office has no picks to write — it says so plainly ("no draft
    order (draft_picks.overall_pick) ... no picks planned") and still marks its run WRITTEN.

    Only a `madden_tune_*` destination is locked automatically, so the live franchise keeps its
    manual step. "Already locked" counts standard picks only (`standard_picks_locked`): the comp picks are
    inserted numbered before the draft, and a class of them must never pass for a locked order. It skips only
    when every standard row of the class is numbered, so a partially numbered class is still locked.

    The tuning draft-day pass runs from here too (`draft_room.tuning_clock_trades`, M-4474 item 7, JR
    2026-12-11): the live room proposes a DRAFT_DAY trade at each pick as JR records it, and a tuning
    league has no JR, so the whole Round 1's channel runs once at the draft stop, capped the same way,
    and a CPU-to-CPU deal is auto-approved and written by the same ingest. It is idempotent, so a
    retried DRAFT ingest proposes the same picks again. Returns the
    number of picks ordered (0 when it was already locked or this is not a tuning database) and never
    raises: a failure is a warning on the ingest.
    """
    if not is_tuning_db(db):
        return 0
    try:
        import psycopg
        from engines import draft_room as draft_room
        with psycopg.connect(dsn) as conn, conn.cursor() as cur:
            row = cur.execute("SELECT current_season FROM league_state WHERE id = 1").fetchone()
            draft_season = (row[0] if row else 0) + 1
            locked, expected = standard_picks_locked(cur, draft_season)
            if expected and locked == expected:
                log_fn(f"Draft order for {draft_season} is already locked ({locked} picks).")
                # A retried DRAFT ingest still runs the round's draft-day pass: it is idempotent and a
                # DRAFT_DAY row lost to a failed write is proposed again here (M-4474 item 7).
                draft_room.tuning_clock_trades(cur, draft_season, log=log_fn)
                conn.commit()
                return 0
            draft_room.lock_order(cur, draft_season, log=log_fn, draft_day=False)
            # The tuning walk runs the whole Round 1's DRAFT_DAY channel here: the live room's
            # per-pick check needs JR, and a tuning league has none (M-4474 item 7).
            draft_room.tuning_clock_trades(cur, draft_season, log=log_fn)
            n = cur.execute(
                "SELECT count(*) FROM draft_picks WHERE draft_season = %s AND overall_pick IS NOT NULL",
                (draft_season,)).fetchone()[0]
            conn.commit()
        log_fn(f"Locked the {draft_season} draft order for the tuning league ({n} picks).")
        return n
    except Exception as e:      # noqa: BLE001 - a missing order must not fail the ingest
        log_fn(f"[WARN] could not lock the {db} draft order: {e}")
        return 0


def process_save(save_path, season=None, dry_run=False, no_articles=False, no_engines=False, force=False,
                 auto_init=False, reseed=False, confirm_reseed=None, user_teams=None, franchise_name=None,
                 run_folder=None, dsn=None, reader_script=READER_SCRIPT, log_fn=log, no_league_office=False,
                 league_office_dry_run=False, no_freeze=False):
    """
    Core processing for a settled save file:
    1. Snapshots into captures/<run>/save.json
    2. Routes it to its franchise's database (route_franchise), creating and seeding it with --auto-init;
       an explicit `dsn` skips routing and loads into that database
    3. Compares save season & week against that database's league_state; with the league office on, an
       offseason stop is a 'new_stage' until league_office_runs has a WRITTEN / PLANNED run for it
    4. If new week / stage (or force or just seeded): for a non-dry-run tuning `--dsn` ingest that was not
       just seeded, idempotently registers `persona_lifecycle_universes` and writes `universe.json`, then runs
       load_save -> engines -> league office -> articles -> mod pack there (run_ingest). The league office runs
       only on a new week or stage (not right after seeding, not on a forced re-load), never with --dry-run
       or --no-league-office.
    5. Freezes the database and the save together (freeze_week), unless --dry-run or --no-freeze.
    """
    if run_folder is None:
        run_name = datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")
        run_folder = os.path.join(CAPTURES, run_name)

    lo_enabled = not no_league_office and not dry_run
    # The save's fingerprint as read: the league office (and a later retry) only runs on that exact save.
    save_sha256 = file_sha256(save_path) if lo_enabled else None
    snapshot_path = snapshot_save(save_path, run_folder, reader_script=reader_script)
    with open(snapshot_path) as fh:
        snapshot = json.load(fh)

    save_name = os.path.basename(save_path)
    save_season = season or snapshot.get("season", {}).get("calendar_year")
    save_week = current_week(snapshot)
    fid = franchise_id(snapshot, save_path)

    explicit_dsn = bool(dsn)
    if dsn:
        db, just_seeded = db_name_of(dsn), False
        setup = setup_tuning_dsn(db, dsn, save_name, save_season, save_week, auto_init=auto_init, reseed=reseed,
                                 confirm_reseed=confirm_reseed, dry_run=dry_run, log_fn=log_fn, league_id=fid,
                                 snapshot=snapshot, save_sha256=save_sha256, run_folder=run_folder)
        if setup == "no_op":
            shutil.rmtree(run_folder, ignore_errors=True)
            return {"status": "no_op", "reason": "database_missing", "db": db, "franchise": fid,
                    "season": save_season, "week": save_week}
        just_seeded = setup == "seeded"
    else:
        # The guard runs before routing: a CAREER-TUNE* clone carries the live LeagueID, so routing would write it
        # into the live franchise's registry (and --reseed would drop the live database) before the refusal.
        if is_tuning_save(save_name):
            raise WatcherError(f"{os.path.basename(save_name)} is a CAREER-TUNE* clone; it is only ingested into a "
                               f"{TUNE_DB_PREFIX}* database (pass --dsn naming one)")
        route = route_franchise(fid, save_name, save_season, save_week, auto_init=auto_init, reseed=reseed,
                                confirm_reseed=confirm_reseed, user_teams=user_teams,
                                franchise_name=franchise_name, dry_run=dry_run, log_fn=log_fn)
        if route["status"] == "no_op":
            shutil.rmtree(run_folder, ignore_errors=True)
            return {"status": "no_op", "reason": route["reason"], "db": route["db"], "franchise": fid,
                    "season": save_season, "week": save_week}
        db, dsn, just_seeded = route["db"], route["dsn"], route["seeded"]

    # A tuning clone in a real franchise's database would mix a disposable season into the live league.
    check_tuning_destination(save_name, db)

    stored_season, stored_week = get_league_state(dsn)
    if stored_season is None and not just_seeded:
        raise WatcherError(f"Database {db} has no league_state. Run with --auto-init to seed it from the save.")

    log_fn(f"{save_name} -> {db} (franchise {fid}) | Save: season {save_season}, week {save_week} | "
           f"League state: season {stored_season}, week {stored_week}")

    def no_op(reason):
        shutil.rmtree(run_folder, ignore_errors=True)
        return {"status": "no_op", "reason": reason, "db": db, "franchise": fid, "season": save_season, "week": save_week}

    classification = None
    stage_info = None
    if not just_seeded:
        classification = classify_week(save_season, save_week, stored_season, stored_week)
        if classification == "no_current_week" and lo_enabled:
            stage = league_office_stage(snapshot, log_fn=log_fn)
            if stage is not None:
                stage_info = stage
                done = league_office_stage_done(dsn, stage)
                classification = "same_stage" if done else "new_stage"
                log_fn(f"Offseason stop {stage['stage']} (season {stage['season']}, week {stage['week']}"
                       + (f", wave {stage['wave']}" if stage.get("wave") else "") + "): "
                       + ("league office already ran for it" if done else "league office not run yet"))

    if not force and not just_seeded:
        if classification == "same_stage":
            log_fn(f"Save {save_name} is at an offseason stop the league office already handled for {db}. No-op.")
            return no_op("same_stage")
        if classification == "same_week":
            log_fn(f"Save {save_name} is at season {save_season} week {save_week}, same as {db}'s league_state. No-op.")
            return no_op("same_week")

        if classification in ("older_week", "season_gap"):
            msg = (f"Watched save {save_name} is at season {save_season} week {save_week}, which is "
                   f"{classification.replace('_', ' ')} for {db} (league_state: {stored_season} week {stored_week}). "
                   "No-op; --force loads it anyway.")
            log_fn(f"[WARN] {msg}")
            send_notify(msg, title="Mu save watcher: save out of order", priority="default", tags=("warning",))
            return no_op(classification)

        if classification == "no_current_week":
            log_fn(f"Save {save_name} is not at a regular season or playoff week (season {save_season}). No-op.")
            return no_op("no_current_week")

    run_lo = lo_enabled and not no_engines and classification in ("new_week", "new_stage")
    if lo_enabled and not run_lo:
        if just_seeded:
            log_fn("League office not run on the load that seeds the franchise: run "
                   "`python3 -m pipeline.league_office setup` before its first league office run.")
        elif no_engines:
            log_fn("League office not run with --no-engines.")
        else:
            log_fn(f"League office not run on a forced re-load ({classification}).")
    elif not lo_enabled:
        log_fn("League office not run (" + ("--dry-run" if dry_run else "--no-league-office") + ").")
    stage_only = classification == "new_stage"

    log_fn(f"Ingesting {'offseason stage' if stage_only else 'week'}: season {save_season} week {save_week} into {db} "
           f"(dry_run={dry_run}, no_articles={no_articles}, no_engines={no_engines}, league_office={run_lo}"
           f"{', league office dry run' if run_lo and league_office_dry_run else ''})")
    if stage_info and str(stage_info.get("stage")) == "DRAFT" and not dry_run:
        lock_tuning_draft_order(dsn, db, log_fn=log_fn)
    if explicit_dsn and not just_seeded and not dry_run and is_tuning_db(db) and is_tuning_save(save_name):
        universe_out = os.path.join(run_folder, "universe.json") if run_folder else None
        register_tuning_universe(dsn, snapshot, save_season, log_fn=log_fn,
                                 **({"out_path": universe_out} if universe_out else {}))
    res = run_ingest(snapshot_path, dsn, save_season, save_week, dry_run=dry_run, no_articles=no_articles,
                     no_engines=no_engines, save_name=save_name, log_fn=log_fn, save_path=save_path,
                     league_office=run_lo, league_office_dry_run=league_office_dry_run,
                     save_sha256=save_sha256, stage_only=stage_only)
    if just_seeded and not dry_run:
        # after the load: bootstrap_pass maps players by pgid from the database, so it has to be
        # there first (2026-11-10: run before the load it silently created nothing)
        bootstrap_tuning_progression(dsn, db, snapshot, save_season, source_fingerprint=save_sha256, log_fn=log_fn)
    freeze = None
    if not dry_run and not no_freeze:
        label = weekly_freeze.label_for(save_season, save_week, stage_info if stage_only else None)
        lo = res.get("league_office") or {}
        freeze = freeze_week(db, dsn, save_path, label, save_season, save_week,
                             stage=stage_info if stage_only else None,
                             extra={"classification": classification, "articles": not no_articles and not stage_only,
                                    "league_office_status": lo.get("status")}, log_fn=log_fn)
        freeze = {"label": label, "season": save_season, "week": save_week,
                  "stage": stage_info if stage_only else None, "ok": freeze is not None}
    return {**res, "db": db, "dsn": dsn, "franchise": fid, "snapshot_path": snapshot_path, "save_path": save_path,
            "save_sha256": save_sha256, "classification": classification, "freeze": freeze}


def watch_loop(watch_path, pattern="CAREER-*", debounce_seconds=DEFAULT_DEBOUNCE,
               poll_interval=DEFAULT_POLL_INTERVAL, lock_path=DEFAULT_LOCK_PATH, log_fn=log,
               include_tuning=False, **process_kw):
    """Continuous polling daemon loop; process_kw goes to process_save for every settled save. Debounce state is
    per file, and each save routes to its own franchise, so saves from several franchises can share the folder."""
    debouncer = FileDebouncer(debounce_seconds=debounce_seconds)
    running = True

    def _sig_handler(sig, frame):
        nonlocal running
        log_fn("Received termination signal, shutting down watcher...")
        running = False

    signal.signal(signal.SIGINT, _sig_handler)
    signal.signal(signal.SIGTERM, _sig_handler)

    log_fn(f"Watching '{watch_path}' (pattern: {pattern}, debounce: {debounce_seconds}s, poll: {poll_interval}s)")
    pending = {}      # save path -> league office retry (refused while Madden27.exe ran)

    while running:
        poll_once(watch_path, pattern, debouncer, pending, lock_path, log_fn=log_fn,
                  include_tuning=include_tuning, **process_kw)
        time.sleep(poll_interval)


def note_league_office(res, save_file, debouncer, pending, league_office_dry_run=False, log_fn=log):
    """After process_save: remember the league office's own write, or queue a retry after a franchise-open
    refusal."""
    lo_res = (res or {}).get("league_office") or {}
    if lo_res.get("replaced") and lo_res.get("output_sha256"):
        debouncer.note_own_write(save_file, lo_res["output_sha256"])
    if lo_res.get("status") == "franchise_open" and res.get("snapshot_path") and res.get("dsn"):
        pending[save_file] = {"snapshot_path": res["snapshot_path"], "dsn": res["dsn"],
                              "save_sha256": res.get("save_sha256"), "dry_run": league_office_dry_run,
                              "db": res.get("db"), "freeze": res.get("freeze")}
        log_fn(f"League office for {os.path.basename(save_file)} queued: retried once Madden27.exe has closed.")


def retry_league_office(pending, debouncer, lock_path, madden_running=None, log_fn=log):
    """Runs queued league office retries once Madden27.exe has closed (each on its own snapshot, only while the save
    is unchanged)."""
    if not pending:
        return
    if madden_running is None:
        from pipeline.gpu_queue.process_check import is_madden_running as madden_running
    if madden_running():
        return
    for save_file, job in list(pending.items()):
        try:
            with run_lock(lock_path):
                pending.pop(save_file, None)
                log_fn(f"Madden27.exe has closed: retrying the league office on {os.path.basename(save_file)}")
                lo_res = run_league_office_child(job["snapshot_path"], job["dsn"], save_file,
                                                 save_sha256=job.get("save_sha256"), dry_run=job.get("dry_run"))
                if lo_res.get("replaced") and lo_res.get("output_sha256"):
                    debouncer.note_own_write(save_file, lo_res["output_sha256"])
                line = report_league_office(lo_res, os.path.basename(save_file), log_fn=log_fn)
                fz = job.get("freeze")
                if fz and lo_res.get("replaced") and job.get("db"):
                    # The save changed after the week's freeze: freeze the pair again under the same label.
                    freeze_week(job["db"], job["dsn"], save_file, fz["label"], fz.get("season"), fz.get("week"),
                                stage=fz.get("stage"), extra={"league_office_status": lo_res.get("status"),
                                                              "refrozen_after_retry": True}, log_fn=log_fn)
                if lo_res.get("status") in ("written", "dry_run"):
                    send_notify(f"{line} (retried after Madden closed).", title="Mu: league office done",
                                tags=("white_check_mark",))
        except LockError as e:
            pending.setdefault(save_file, job)
            log_fn(f"Lock active: {e}. League office retry waits for the next check.")
            return
        except Exception as e:      # noqa: BLE001 - a retry never stops the daemon
            traceback.print_exc()
            msg = f"League office retry on {os.path.basename(save_file)} failed: {e}"
            log_fn(f"[ERROR] {msg}")
            send_notify(msg, title="Mu: league office failed", priority="high", tags=("warning", "x"))


def poll_once(watch_path, pattern, debouncer, pending, lock_path, log_fn=log, include_tuning=False, **process_kw):
    """One pass of the daemon: league office retries, then every settled save not processed yet."""
    retry_league_office(pending, debouncer, lock_path, log_fn=log_fn)
    save_files = find_save_files(watch_path, pattern=pattern, include_tuning=include_tuning)
    for save_file in save_files:
        if debouncer.is_already_processed(save_file):
            continue

        if debouncer.is_settled(save_file):
            if debouncer.is_own_write(save_file):
                log_fn(f"{os.path.basename(save_file)} is the league office's own write; not ingested again.")
                debouncer.mark_processed(save_file)
                continue
            log_fn(f"Settled save file detected: {save_file}")
            # A newer save replaces any queued league office retry for the older one.
            if pending.pop(save_file, None):
                log_fn(f"Dropped the queued league office retry for {os.path.basename(save_file)}: the save "
                       "changed.")
            try:
                before = os.path.getmtime(save_file)
            except OSError:
                continue
            try:
                with run_lock(lock_path):
                    res = process_save(save_file, log_fn=log_fn, **process_kw)
                    # The mtime seen before processing: a save written meanwhile (Madden, or the league office,
                    # recognised by its sha256) is looked at again.
                    debouncer.mark_processed(save_file, mtime=before)
                    note_league_office(res, save_file, debouncer, pending,
                                       league_office_dry_run=process_kw.get("league_office_dry_run", False),
                                       log_fn=log_fn)
                    log_fn(f"Result for {os.path.basename(save_file)}: {res.get('status')}")
            except LockError as e:
                log_fn(f"Lock active: {e}. Will retry on next check.")
            except Exception as e:
                traceback.print_exc()
                err_msg = f"Save watcher error on {os.path.basename(save_file)}: {e}"
                log_fn(f"[ERROR] {err_msg}")
                send_notify(err_msg, title="Mu: save watcher error", priority="high", tags=("warning", "x"))
                # Mark processed so we don't immediately crash in an infinite loop on the same failing save
                debouncer.mark_processed(save_file)


def ingest_main(args):
    """The child side of run_ingest: DATABASE_URL already names the franchise's database."""
    res = ingest_snapshot(args.ingest, args.season, args.week, dry_run=args.dry_run,
                          no_articles=args.no_articles, no_engines=args.no_engines, save_name=args.save_name,
                          save_path=args.save_path, league_office=args.run_league_office,
                          league_office_dry_run=args.league_office_dry_run, save_sha256=args.save_sha256,
                          stage_only=args.stage_only)
    with open(os.path.join(os.path.dirname(args.ingest), "ingest_result.json"), "w") as fh:
        json.dump(res, fh, default=str)
    return 0


def league_office_main(args):
    """The child side of run_league_office_child (a retry): DATABASE_URL names the franchise's database."""
    res = run_league_office(args.league_office_only, args.save_path, os.environ.get("DATABASE_URL"),
                            dry_run=args.league_office_dry_run, expected_sha256=args.save_sha256)
    with open(os.path.join(os.path.dirname(args.league_office_only), LO_RESULT), "w") as fh:
        json.dump(res, fh, default=str)
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("path", nargs="?", help="Save file or folder to watch (default: MADDEN_SAVES_DIR or .)")
    ap.add_argument("--saves-dir", help="Directory to watch for CAREER-* files")
    ap.add_argument("--pattern", default="CAREER-*", help="Save filename pattern (default: CAREER-*)")
    ap.add_argument("--debounce", type=int, default=DEFAULT_DEBOUNCE, help=f"Debounce wait in seconds (default: {DEFAULT_DEBOUNCE})")
    ap.add_argument("--poll-interval", type=int, default=DEFAULT_POLL_INTERVAL, help=f"Poll interval in seconds (default: {DEFAULT_POLL_INTERVAL})")
    ap.add_argument("--once", action="store_true", help="Process the newest save once and exit")
    ap.add_argument("--dry-run", action="store_true",
                    help="Load without commit, no engines, league office, articles or database setup")
    ap.add_argument("--no-articles", action="store_true", help="Run loader and engines, skip newsroom articles")
    ap.add_argument("--no-engines", action="store_true", help="Run the loader only (no engines, no articles)")
    ap.add_argument("--no-league-office", action="store_true",
                    help="Don't run the league office (pipeline.league_office) after the weekly engines")
    ap.add_argument("--league-office-dry-run", action="store_true",
                    help="Run the league office with dry_run=True: plan only, no save write, nothing acknowledged "
                         f"(the real run needs {FRANCHISE_CLOSED_ENV}=1 while Madden27.exe is open)")
    ap.add_argument("--season", type=int, help="Override season year (default: save's calendar year)")
    ap.add_argument("--force", action="store_true", help="Run even if week is same as or older than league_state")
    ap.add_argument("--auto-init", action="store_true",
                    help="Create and seed the database of a franchise seen for the first time; with --dsn, create "
                         f"and seed a {TUNE_DB_PREFIX}* database from a {TUNE_SAVE_PREFIX}* clone (no registry entry)")
    ap.add_argument("--franchise-name", help="Name for a new franchise (its database becomes madden_<name>)")
    ap.add_argument("--user-team", default="", help="Comma-separated user-controlled teams for a new franchise (e.g. IND or IND,CAR)")
    ap.add_argument("--reseed", action="store_true",
                    help="Drop and recreate this franchise's database, then seed it (--once only); with a "
                         f"{TUNE_DB_PREFIX}* --dsn it is the tuning reset path")
    ap.add_argument("--confirm-reseed", metavar="DB", help="Required with --reseed: the database name being dropped")
    ap.add_argument("--dsn", help="Load into this database instead of routing by franchise")
    ap.add_argument("--allow-tune-save", action="store_true",
                    help=f"Process {TUNE_SAVE_PREFIX}* saves (also enabled by a --dsn naming a {TUNE_DB_PREFIX}* "
                         "database); clones carry the real LeagueID, so the default is to ignore them")
    ap.add_argument("--lock-file", default=DEFAULT_LOCK_PATH, help=f"Lock file path (default: {DEFAULT_LOCK_PATH})")
    ap.add_argument("--no-freeze", action="store_true",
                    help="Don't freeze the database + save after each ingest (pipeline/weekly_freeze.py)")
    # Internal: the child process run_ingest starts.
    ap.add_argument("--ingest", help=argparse.SUPPRESS)
    ap.add_argument("--week", type=int, help=argparse.SUPPRESS)
    ap.add_argument("--save-name", default="", help=argparse.SUPPRESS)
    ap.add_argument("--save-path", help=argparse.SUPPRESS)
    ap.add_argument("--save-sha256", help=argparse.SUPPRESS)
    ap.add_argument("--run-league-office", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--stage-only", action="store_true", help=argparse.SUPPRESS)
    # Internal: the child process run_league_office_child starts (a league office retry).
    ap.add_argument("--league-office-only", help=argparse.SUPPRESS)
    args = ap.parse_args()

    if args.ingest:
        sys.exit(ingest_main(args))
    if args.league_office_only:
        sys.exit(league_office_main(args))

    watch_path = args.path or args.saves_dir or env("MADDEN_SAVES_DIR", ".")
    watch_path = os.path.abspath(watch_path)
    user_teams = [t.strip().upper() for t in args.user_team.split(",") if t.strip()]
    include_tuning = bool(args.allow_tune_save or (args.dsn and is_tuning_db(db_name_of(args.dsn))))

    if not os.path.exists(watch_path):
        log(f"Error: watch path '{watch_path}' does not exist.")
        sys.exit(1)
    if args.reseed and not args.once:
        log("Error: --reseed only works with --once.")
        sys.exit(1)

    process_kw = dict(season=args.season, dry_run=args.dry_run, no_articles=args.no_articles,
                      no_engines=args.no_engines, force=args.force,
                      auto_init=args.auto_init, user_teams=user_teams, franchise_name=args.franchise_name,
                      dsn=args.dsn, no_league_office=args.no_league_office,
                      league_office_dry_run=args.league_office_dry_run, no_freeze=args.no_freeze)

    if args.once:
        save_files = find_save_files(watch_path, pattern=args.pattern, include_tuning=include_tuning)
        if not save_files:
            log(f"No matching save files found in '{watch_path}' (pattern: {args.pattern}).")
            sys.exit(0)

        target_save = save_files[-1]
        log(f"--once mode: targeting latest save {target_save}")
        if not wait_for_settle(target_save, debounce_seconds=args.debounce, timeout=30):
            log(f"Save file {target_save} is actively changing (did not settle within timeout).")
            sys.exit(1)

        try:
            with run_lock(args.lock_file):
                res = process_save(target_save, reseed=args.reseed, confirm_reseed=args.confirm_reseed,
                                   log_fn=log, **process_kw)
                log(f"Execution completed: {res.get('status')}")
                sys.exit(0)
        except LockError as e:
            log(f"Cannot run: {e}")
            sys.exit(1)
        except Exception as e:
            traceback.print_exc()
            err_msg = f"Save watcher error on {os.path.basename(target_save)}: {e}"
            log(f"[ERROR] {err_msg}")
            send_notify(err_msg, title="Mu: save watcher error", priority="high", tags=("warning", "x"))
            sys.exit(1)
    else:
        watch_loop(watch_path, pattern=args.pattern, debounce_seconds=args.debounce,
                   poll_interval=args.poll_interval, lock_path=args.lock_file, log_fn=log,
                   include_tuning=include_tuning, **process_kw)


if __name__ == "__main__":
    main()
