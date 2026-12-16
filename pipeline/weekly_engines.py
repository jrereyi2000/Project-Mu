"""
pipeline/weekly_engines.py: the active post-save engine, newsroom and state helpers, extracted from
pipeline/weekly_capture.py (REPO_HYGIENE_PLAN §2.4, U3). Runs on a loaded database state or a freshly
ingested save: weekly/offseason/preseason engine steps, GM/scouting/carousel/media-voter steps and the
newsroom articles step. It never captures a console screen; pipeline/watch_save.py calls it after a load.

CLI (also the #debug job entrypoint, server/debug_api.py):
  python3 -m pipeline.weekly_engines --no-articles
  python3 -m pipeline.weekly_engines --mode season --no-articles
  python3 -m pipeline.weekly_engines --mode transactions --no-articles --gm-next-stage
"""
import argparse, datetime, glob, os, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CAPTURES = os.path.join(ROOT, "captures")
MODES = ("weekly", "games", "playoff", "roster", "prospects", "season", "postgame", "draft-results", "team-overalls",
         "contracts", "transactions")
FIRST_PLAYOFF_WEEK = 19    # league_state.current_week is the week the next run captures (Wild Card = 19)
PRO_BOWL_WEEK, FINAL_WEEK = 22, 23
SUPER_BOWL_LABEL = "POST SEASON SUPER BOWL"   # named for the Super Bowl postgame capture
MEDIA_VOTERS_ENV = "MU_MEDIA_VOTERS"          # kill switch for the shadow ballot step (never for the article path)
MEDIA_VOTERS_SCOPES = ((FIRST_PLAYOFF_WEEK, "ALL_PRO"), (PRO_BOWL_WEEK, "AWARDS"))   # week from which each is due
TRADE_REQUESTS_ENV = "MU_TRADE_REQUESTS"


class WeekStopped(Exception):
    """A step failed: the week stops here."""


def notify(message, **kw):
    from pipeline.notify import notify as send
    return send(message, **kw)


def log(msg):
    print(f"[{datetime.datetime.now():%H:%M:%S}] {msg}", flush=True)


# --------------------------------------------------------------- state ----
def folder_mode(folder):
    """A run folder's mode from what it holds."""
    if os.path.exists(os.path.join(folder, "draft_results.csv")) or os.path.exists(os.path.join(folder, "draft_results.json")) or os.path.isdir(os.path.join(folder, "draft_results")):
        return "draft-results"
    if os.path.isdir(os.path.join(folder, "team_overalls")):
        return "team-overalls"
    if os.path.isdir(os.path.join(folder, "season_schedule")) and (os.path.isdir(os.path.join(folder, "roster")) or os.path.isdir(os.path.join(folder, "prospects"))):
        return "season"
    if os.path.isdir(os.path.join(folder, "contracts")) and not any(
            os.path.isdir(os.path.join(folder, d)) for d in ("roster", "season_schedule", "prospects")):
        return "contracts"
    if os.path.isdir(os.path.join(folder, "prospects")):
        return "prospects"
    if os.path.isdir(os.path.join(folder, "roster")):
        return "roster"
    if os.path.isdir(os.path.join(folder, "season_schedule")):
        return "season_schedule"
    if os.path.isdir(os.path.join(folder, "games")):
        return "playoff" if os.path.isdir(os.path.join(folder, "schedule")) else "games"
    if os.path.isdir(os.path.join(folder, "transactions")) and not any(
            os.path.isdir(os.path.join(folder, d)) for d in ("stats", "schedule", "team_stats", "injuries")):
        return "transactions"
    return "weekly"


def tx_pages(folder):
    """League Transactions screenshots (PNG, or WebP after shrink)."""
    return glob.glob(os.path.join(folder, "transactions", "page_*.png")) + \
        glob.glob(os.path.join(folder, "transactions", "page_*.webp"))


def tx_extracted(folder):
    """No transactions pages, or transactions.csv written."""
    return not tx_pages(folder) or os.path.exists(os.path.join(folder, "transactions.csv"))


def capture_done(folder, mode="weekly"):
    if os.path.exists(os.path.join(folder, ".capture_done")):
        return True
    if mode in ("draft-results", "draft_results"):
        return (os.path.exists(os.path.join(folder, "draft_results.csv"))
                or os.path.exists(os.path.join(folder, "draft_results.json"))
                or os.path.isdir(os.path.join(folder, "draft_results")))
    if mode in ("team-overalls", "team_overalls"):
        return (os.path.exists(os.path.join(folder, "team_overalls.csv"))
                or os.path.isdir(os.path.join(folder, "team_overalls")))
    return mode == "weekly" and os.path.exists(os.path.join(folder, "week.json"))


def extract_done(folder, mode="weekly"):
    if mode in ("draft-results", "draft_results"):
        return os.path.exists(os.path.join(folder, "draft_results.csv")) or os.path.exists(os.path.join(folder, "draft_results.json"))
    if mode in ("team-overalls", "team_overalls"):
        return os.path.exists(os.path.join(folder, "team_overalls.csv"))
    if mode in ("games", "postgame"):
        return os.path.exists(os.path.join(folder, "game_scores.csv"))
    if mode == "playoff":
        if os.path.isdir(os.path.join(folder, "games", "01_super_bowl")) or not os.path.isdir(os.path.join(folder, "schedule")):
            return os.path.exists(os.path.join(folder, "game_scores.csv"))
        ok = all(os.path.exists(os.path.join(folder, f)) for f in ("game_scores.csv", "schedule.csv"))
        if os.path.isdir(os.path.join(folder, "injuries")):
            ok = ok and os.path.exists(os.path.join(folder, "injuries.csv"))
        return ok and tx_extracted(folder)
    if mode == "transactions":
        return os.path.exists(os.path.join(folder, "transactions.csv"))
    if mode == "contracts":
        return all(os.path.exists(os.path.join(folder, f)) for f in ("contracts.csv", "team_cap.csv"))
    if mode == "roster":
        return all(os.path.exists(os.path.join(folder, f)) for f in ("roster_cards.csv", "roster_list.csv"))
    if mode == "prospects":
        return os.path.exists(os.path.join(folder, "prospects.csv"))
    if mode == "season":
        ok = (os.path.exists(os.path.join(folder, "season_schedule.csv"))
                and all(os.path.exists(os.path.join(folder, f)) for f in ("roster_cards.csv", "roster_list.csv"))
                and os.path.exists(os.path.join(folder, "prospects.csv")))
        if os.path.isdir(os.path.join(folder, "injuries")):
            ok = ok and os.path.exists(os.path.join(folder, "injuries.csv"))
        if os.path.isdir(os.path.join(folder, "team_overalls")):
            ok = ok and os.path.exists(os.path.join(folder, "team_overalls.csv"))
        if os.path.isdir(os.path.join(folder, "contracts")):
            ok = ok and all(os.path.exists(os.path.join(folder, f)) for f in ("contracts.csv", "team_cap.csv"))
        return ok
    weekly_ok = (os.path.exists(os.path.join(folder, "schedule.csv"))
                 and bool(glob.glob(os.path.join(folder, "stats_*.csv"))))
    if os.path.isdir(os.path.join(folder, "injuries")):
        weekly_ok = weekly_ok and os.path.exists(os.path.join(folder, "injuries.csv"))
    if os.path.isdir(os.path.join(folder, "team_overalls")):
        weekly_ok = weekly_ok and os.path.exists(os.path.join(folder, "team_overalls.csv"))
    return weekly_ok and tx_extracted(folder)


def load_status(folder):
    """The run's captures row status, or None."""
    import psycopg
    from pipeline.load_capture import DSN
    with psycopg.connect(DSN) as conn:
        row = conn.execute("SELECT status FROM captures WHERE folder = %s",
                           (os.path.basename(os.path.normpath(folder)),)).fetchone()
    return row[0] if row else None


def league_state():
    import psycopg
    from pipeline.load_capture import DSN
    with psycopg.connect(DSN) as conn:
        return conn.execute("SELECT current_season, current_week FROM league_state WHERE id = 1").fetchone()


def _regclass(cur, table):
    """True when `table` is migrated (the shadow observability tables are optional until U0's migration lands)."""
    cur.execute("SELECT to_regclass(%s) IS NOT NULL", (table,))
    row = cur.fetchone()
    return bool(row and row[0])


def step_engines(season):
    from engines.game_stat_generator import generate_team_and_player_stats
    try:
        generate_team_and_player_stats(season_year=season, strict=True)
    except Exception as e:
        traceback.print_exc()
        raise WeekStopped(f"Backfill / engines failed after the load (the week's stats are stored; no "
                          f"articles): {e!r}")


def trade_request_signals(cur, season, week, log=print):
    """The trade-requests plan's GM signals for run_week (PERSONALITY_ACTIVATION_PLAN.md §2.4), or None.

    Only when the switchboard's trade_requests feature is active (MU_TRADE_REQUESTS=off is the kill switch; shadow
    gives None, so run_week searches exactly as before) and the request tables exist. Each ACTIVE episode's
    gm_request_signal gets the player's id (through the lifecycle save-pgid alias); teams in the franchise
    registry's user_teams get no automatic shopping (JR sees the inbox card)."""
    if os.environ.get(TRADE_REQUESTS_ENV, "").strip().lower() == "off":
        return None
    import json
    from personality import features as pf
    cur.execute("SELECT madden_league_id FROM league_state WHERE id = 1")
    row = cur.fetchone()
    if not row or row[0] is None or pf.snapshot_mode(pf.snapshot(cur, int(row[0])), "trade_requests") != "active":
        return None
    from engines import player_trade_request_store as trs
    from engines import player_trade_requests as tr
    from engines.gm_trade_engine import window_for
    from personality import lifecycle as plc, lifecycle_store
    cur.execute("SELECT to_regclass(%s) IS NOT NULL, to_regclass('persona_lifecycle_universes') IS NOT NULL",
                (trs.REQUESTS_TABLE,))
    if not all(cur.fetchone()):
        return None
    universe = lifecycle_store.universe_for_league(cur, int(row[0]))
    if universe is None:
        return None
    try:
        from db.franchises import active_entry
        _, entry = active_entry()
        users = {a.upper() for a in ((entry or {}).get("user_teams") or [])}
    except Exception:  # noqa: BLE001 - unknown authority: shop nobody's request automatically
        log("  GM trade requests: franchise registry unreadable; no requests shopped")
        return []
    cur.execute("SELECT id FROM teams WHERE upper(abbreviation) = ANY(%s)", (sorted(users),))
    user_ids = {r[0] for r in cur.fetchall()}
    tick = min(max(int(week), 1), 32)
    window = window_for(tick) or "CLOSED"
    clock = tr.RequestClock(universe_id=universe["universe_id"], season=season, checkpoint_id=f"tick:{tick}",
                            ordinal=tr.clock_ordinal(season, tick), window_id=f"{season}:{window}",
                            window_kind=window, trades_open=window != "CLOSED",
                            source_event_id=f"gm:{universe['universe_id']}:{season}:{tick}")
    cur.execute(f"SELECT state FROM {trs.REQUESTS_TABLE} WHERE universe_id = %s AND status = 'ACTIVE'",
                (universe["universe_id"],))
    signals = []
    for (state,) in cur.fetchall():
        episode = tr.episode_from_dict(json.loads(state) if isinstance(state, str) else state)
        sig = tr.gm_request_signal(episode, clock=clock)
        if sig is None or sig["team_id"] in user_ids:
            continue
        cur.execute("SELECT p.id FROM persona_core_aliases a JOIN players p ON p.madden_pgid::text = a.external_id "
                    "WHERE a.universe_id = %s AND a.persona_type = 'player' AND a.persona_id = %s "
                    "AND a.namespace = %s", (universe["universe_id"], sig["persona_id"], plc.pgid_namespace(universe)))
        found = cur.fetchone()
        if found is not None:
            signals.append(dict(sig, player_id=found[0]))
    return signals


def record_gm_week_run(season, week, proposals, status, detail=None, log=log):
    """Write the weekly GM pass's receipt to `gm_week_runs`, in its own transaction after `step_gm` commits.

    The week's fantasy projections are written before the GM pass (`run_weekly_engines`: `step_engines`, then
    `step_gm`), so projections alone never prove the pass ran; a pass that raised or was killed left them behind
    (RPLY 2028 week 6, audit-c1 M-4446 (b); M-4451). This row is that proof: `status = 'WRITTEN'` means the pass
    ran to its commit, `FAILED` that it raised, `SKIPPED` that it declined on purpose. The reader is
    `engines/tuning/decision_compare.read_trade_window_evidence` (A4.in_season), which accepts WRITTEN only.

    Its own connection and commit, so a later failure of the run cannot take the receipt back and a receipt can
    be written after a failed pass has rolled its own transaction back. Never raises: a database without the
    migration (`2027_03_07_gm_week_runs.sql`) or a write error logs a warning and the run goes on.
    """
    try:
        import psycopg
        from pipeline.load_capture import DSN
        with psycopg.connect(DSN) as conn:
            cur = conn.cursor()
            cur.execute("SELECT to_regclass('gm_week_runs') IS NOT NULL")
            if not cur.fetchone()[0]:
                log("  GM week receipt skipped: the gm_week_runs migration isn't applied")
                return None
            cur.execute("""INSERT INTO gm_week_runs (season, week, proposals, status, detail, updated_at)
                           VALUES (%s, %s, %s, %s, %s, now())
                           ON CONFLICT (season, week) DO UPDATE SET proposals = EXCLUDED.proposals,
                               status = EXCLUDED.status, detail = EXCLUDED.detail, updated_at = now()""",
                        (season, week, proposals, status, detail))
            conn.commit()
        return True
    except Exception as e:  # noqa: BLE001 - the receipt is evidence, never a reason to stop the run
        log(f"  [WARN] GM week receipt skipped: {e!r}")
        return None


def step_gm(season, next_stage=False):
    """GM trade proposals (team management step 3, engines/gm_trade_engine.py) for league_state's week, after the
    engines and before articles. Optional: a failure only logs a warning and the run goes on. Backfills Gemini
    bios for GMs still on the template first. Returns the number of new proposals.

    The offseason's five stages are NOT this caller's job (M-3299): this runs only in a weekly/playoff run, and an
    offseason ingest is neither, so `pipeline.league_office.run` runs the stage each offseason stop closes out
    (`plan_gm_offseason_stage`). The `next_stage=True` path below is the #debug "Next offseason stage" button's,
    which still works by hand: it runs the stage after the last one that ran, early when the office has not
    reached that stop yet, and the office then skips that stage at its own stop (never a second run)."""
    week = None                                    # the receipt the failure path writes needs it (M-4479 F1)
    receipt = False                                # a WRITTEN receipt is never overwritten by a later failure
    try:
        import psycopg
        from pipeline.load_capture import DSN
        from engines.gm_llm import flush, make_llm
        from engines.gm_personas import backfill_bios
        from engines.gm_trade_engine import run_stage_passes, run_week
        llm = make_llm("gm_rationale")
        talk_llm = make_llm("gm_talks")                # the CPU-to-CPU talks' words (None: templates)
        with psycopg.connect(DSN) as conn:
            cur = conn.cursor()
            cur.execute("SELECT to_regclass('gm_trade_proposals') IS NOT NULL")
            if not cur.fetchone()[0]:
                log("  GM trade proposals skipped: the GM agents migration isn't applied")
                return 0
            from engines.gm_trade_engine import OFFSEASON_STAGES, league_window, next_stage as following, read_stage
            _, week, window = league_window(cur)
            stage = None
            if next_stage:
                if window != "OFFSEASON":
                    log(f"  GM offseason stage skipped: the league isn't in the offseason (week {week})")
                    return 0
                stage = following(read_stage(cur, season))
                if stage is None:
                    log(f"  GM offseason stage skipped: all {len(OFFSEASON_STAGES)} stages have run")
                    return 0
                log(f"  GM offseason stage {stage}: {OFFSEASON_STAGES[stage - 1]}")
            elif window == "OFFSEASON":
                done = read_stage(cur, season)
                if done:
                    log(f"  GM trade proposals: offseason stage {done} already ran; run the next stage from #debug")
                    record_gm_week_run(season, week, 0, "SKIPPED",
                                       detail=f"offseason stage {done} already ran")
                    return 0
                stage = 1                                     # right after the Super Bowl scan: post-Super Bowl
            try:
                signals = trade_request_signals(cur, season, week, log=log)
            except Exception as e:  # noqa: BLE001 - requests are optional; the search runs as before
                try:
                    conn.rollback()                    # nothing written yet this run; clears an aborted read
                except Exception:  # noqa: BLE001
                    pass
                log(f"  GM trade requests unavailable ({e}); searching without them")
                signals = None
            if signals:
                log(f"  GM trade requests: {len(signals)} requesting player(s) shopped")
            bio_llm = make_llm("gm_persona")
            if bio_llm is not None:
                n = backfill_bios(cur, season, bio_llm, log=log)
                if n:
                    log(f"  GM bios: {n} written by Gemini")
                flush(bio_llm)
            if stage is not None:
                # The manual next-stage paths run the stage's whole pass budget, exactly as the league office's own
                # stage loop does (audit-cp M-4656 N-1): one pass live, `OFFSEASON_PASSES` on a tuning database.
                reps = run_stage_passes(cur, season, stage, llm=llm, log=log, request_signals=signals,
                                        talk_llm=talk_llm)
                rep = {"proposals": [p for r in reps for p in r["proposals"]],
                       "expired": [e for r in reps for e in r["expired"]],
                       "rechecked": [e for r in reps for e in r["rechecked"]],
                       "talks": {"agreed": [a for r in reps for a in (r.get("talks") or {}).get("agreed") or ()],
                                 "stalled": [s for r in reps for s in (r.get("talks") or {}).get("stalled") or ()]}}
            else:
                rep = run_week(cur, season, week, llm=llm, log=log, stage=stage, request_signals=signals,
                               talk_llm=talk_llm)
            conn.commit()
        flush(llm)
        flush(talk_llm)
        n = len(rep["proposals"])
        record_gm_week_run(season, week, n, "WRITTEN")   # the pass ran to its commit (M-4479 F1)
        receipt = True
        talks = rep.get("talks") or {}
        log(f"  GM trade proposals: {n} new, {len(rep['expired'])} expired, {len(rep['rechecked'])} no longer legal; "
            f"talks: {len(talks.get('agreed') or ())} agreed, {len(talks.get('stalled') or ())} stalled")
        if n:
            when = f"offseason stage {stage}" if stage else f"week {week}"
            notify(f"{n} new trade proposal{'s' if n != 1 else ''} for JR ({when}). Review them on #debug > "
                   "Front office.", title="Mu: trade proposals", tags=("handshake",))
        return n
    except Exception as e:
        traceback.print_exc()
        log(f"  [WARN] GM trade proposals skipped: {e!r}")
        if week is not None and not receipt:
            record_gm_week_run(season, week, 0, "FAILED", detail=repr(e)[:500])
        return 0


def step_scouting(season):
    """Scouting (team management step 4, engines/scouting_engine.py), Step 7c: the draft class's consensus board,
    events and team boards for league_state's step (the week about to be played, or 23 + the GM offseason stage
    just run), catching up any missing steps in order. A class with a draft_prospects board but no scouting rows yet
    is initialized here at the current step (a PC franchise: load_save writes the board from the save and there is no
    Season scan to run step_scouting_season). Optional: skipped without the migration or a board, and a failure only
    logs a warning. Returns the steps stored."""
    try:
        import psycopg
        from pipeline.load_capture import DSN
        from engines import scouting_engine as se
        from engines.gm_llm import flush, make_llm
        llm = make_llm("scouting_notes")
        with psycopg.connect(DSN) as conn:
            cur = conn.cursor()
            if not se.installed(cur):
                log("  Scouting skipped: the scouting migration isn't applied")
                return []
            s, step = se.current_step(cur)
            if step is None:
                log("  Scouting skipped: the draft has been held")
                return []
            cur.execute("""SELECT (SELECT count(*) FROM draft_prospects WHERE draft_season = %(d)s),
                                  (SELECT count(*) FROM scout_prospects WHERE draft_season = %(d)s)""", {"d": s + 1})
            board, scouted = cur.fetchone()
            if board and not scouted:
                se.init(cur, s + 1, step, log=log)
            done = se.catch_up(cur, s + 1, step, log=log, extras=se.default_extras, llm=llm,
                               personality=se.reviewed_scout_context(cur, log=log))
            # The steps are stored first: a SQL error in the rewrite aborts its transaction, and committing
            # afterwards would have silently rolled them back.
            conn.commit()
            # Step 7c report editions (§2.5): rewrite each new edition's consensus top LLM_TOP with the LLM.
            # The rows are already stored as templates, so a failure here only logs a warning.
            llm_report = make_llm("scout_report")
            try:
                from engines import scouting_reports
                for stored in done:
                    cur.execute("SELECT DISTINCT edition FROM scout_reports WHERE draft_season = %s AND step = %s",
                                (s + 1, stored))
                    for (ed,) in cur.fetchall():
                        scouting_reports.rewrite(cur, s + 1, ed, llm_report)
            except Exception as e:
                log(f"  [WARN] Scouting report rewrite skipped: {e!r}")
            conn.commit()
        flush(llm)
        flush(llm_report)
        log(f"  Scouting {s + 1}: steps stored {done or 'none (up to date or class not initialized)'}")
        return done
    except Exception as e:
        traceback.print_exc()
        log(f"  [WARN] Scouting skipped: {e!r}")
        return []


def step_season_archive(season):
    """engines/season_archive.py (Step 7d, before the coaching carousel): once a season's Super Bowl is complete,
    freeze it (league_seasons, team_season_results, coach_season_lines, the head coaches' career snapshots). Runs for
    league_state's season and the one before it and skips a season already archived, so it acts once. Skipped without
    the migration; a failure only logs a warning."""
    try:
        import psycopg
        from pipeline.load_capture import DSN
        from engines import season_archive as sa
        with psycopg.connect(DSN) as conn:
            cur = conn.cursor()
            if not sa.installed(cur):
                log("  Season archive skipped: the season archive migration isn't applied")
                return None
            reports = sa.run_ready(cur, season)
            conn.commit()
        for rep in reports:
            if rep["status"] == "archived":
                log(f"  Season {rep['season']} archived: champion {rep['champion']}, {rep['coaches']} coach lines"
                    + (f"; problems: {'; '.join(rep['problems'])}" if rep["problems"] else "")
                    + (f"; snapshots skipped: {'; '.join(rep['snapshots_skipped'])}" if rep["snapshots_skipped"] else ""))
        return reports
    except Exception as e:
        traceback.print_exc()
        log(f"  [WARN] Season archive skipped: {e!r}")
        return None


def step_gm_hot_seat(season):
    """engines/gm_rollover.hot_seat_only (P1-27): the GM hot seat for the season just finished, run BEFORE the
    coaching carousel so a team that fires both its head coach and its GM is dual-vacant when the carousel hires
    (the §2.3 Godfather trigger). Skipped until the Super Bowl is complete and once decided; the next preseason's
    rollover then sees the scores written. Optional, never stops the run."""
    try:
        import psycopg
        from pipeline.load_capture import DSN
        from engines import gm_rollover
        with psycopg.connect(DSN) as conn:
            cur = conn.cursor()
            cur.execute("SELECT to_regclass('gm_profiles') IS NOT NULL")
            if not cur.fetchone()[0]:
                return None
            rep = gm_rollover.hot_seat_only(cur, season + 1, log=log)
            conn.commit()
        if rep.get("fired"):
            who = "; ".join(f"{f['team']} (score {f['score']})" for f in rep["fired"])
            log(f"  GM hot seat {season}: {len(rep['fired'])} GM(s) replaced: {who}")
            notify(f"Mu has replaced these GMs: {who}.", title="Mu: GMs fired", tags=("door",))
        return rep
    except Exception as e:
        traceback.print_exc()
        log(f"  [WARN] GM hot seat skipped: {e!r}")
        return None


def step_coach_hot_seat(season):
    """engines/coaching_carousel.py (Step 7d): whatever of the coaching carousel is ready, once each: a mid-season
    firing under JR's rule while the regular season is under way (severe under-performance by a not newly hired
    coach, coach_hot_seat.midseason_seat, phase MIDSEASON), Black Monday head-coach firings (the Week 18 run, before
    the Week 19 articles), a playoff team's coach once it is out, the coordinator review of every team whose coach
    kept his job, and the hiring cycle once the Super Bowl is complete.
    Runs for league_state's season and the one before it (the league may already have rolled over), only seasons
    coaching_carousel.owns (from FIRST_SEASON 2026 on, never madden_2036's manifest-staffed 2035). Mu writes the
    staff itself (COACH_SAVE_WRITES_PLAN §2.6): one notice lists the coaches the next staff write will release,
    another the hires it will apply — nothing to do in Madden. Skipped without the migrations; a failure only logs a
    warning."""
    try:
        import psycopg
        from pipeline.load_capture import DSN
        from engines import coaching_carousel as cc
        reports = []
        with psycopg.connect(DSN) as conn:
            cur = conn.cursor()
            if not cc.installed(cur):
                log("  Coaching carousel skipped: the coach hot seat / coaching carousel migrations aren't applied")
                return None
            for s in (season - 1, season):
                if cc.owns(cur, s):             # never a season the offseason manifest staffed (2035)
                    reports.append(cc.run(cur, s, log=log, personality=cc.staff_lifecycle_context(cur, s)))
            conn.commit()
        for rep in reports:
            s, hs = rep["season"], rep["hot_seat"]
            hires = rep["hires"]
            log(f"  Coaching carousel {s}: hot seat {hs['status']}, {len(hs['fired'])} head coach(es) and "
                f"{len(rep['coordinators_fired'])} coordinator(s) fired"
                + (f", {len(hires['head_coaches'])} head coach(es) hired" if hires else ""))
            if hs["fired"]:
                who = "; ".join(f"{f['team']}: {f['coach']}" for f in hs["fired"])
                notify(f"Mu's next staff write will release these head coaches in Madden: {who}. Nothing for you "
                       "to do in Madden.", title="Mu: coaches fired", tags=("door",))
            if hires and hires["head_coaches"]:
                who = "; ".join(f"{h['team']}: {h['coach']} ({h['slant'].lower()}, {h['from']})"
                                for h in hires["head_coaches"])
                notify(f"Mu's next staff write will apply these head coaches in Madden: {who}. Nothing for you to "
                       "do in Madden.", title="Mu: coaches hired", tags=("handshake",))
            if hires and hires.get("jr_losses"):
                who = "; ".join(f"{x['team']} {x['role']} {x['lost']} left to coach {x['to']}, {x['promoted']} promoted"
                                for x in hires["jr_losses"])
                notify(f"Your coordinators were poached: {who}. Rename or replace the promotion by migration if you "
                       "want someone else.", title="Mu: coordinator poached", tags=("warning",))
            if hires and hires.get("jr_hires"):
                who = "; ".join(f"{x['team']} {x['role']}: {x['coordinator']} ({x['source'].lower()}, replaces "
                                f"{x['replaces']})" for x in hires["jr_hires"])
                notify(f"Mu filled the coordinator jobs you left open: {who}. Nothing to do in Madden.",
                       title="Mu: coordinator hired", tags=("handshake",))
        return reports
    except Exception as e:
        traceback.print_exc()
        log(f"  [WARN] Coaching carousel skipped: {e!r}")
        return None


def step_inbox(season):
    """Front-office inbox scan (engines/inbox/scan.py, docs/done/FRONT_OFFICE_INBOX_PLAN.md §2.10) right
    after step_gm: inbound conversations for the personas JR controls, promise reviews and the relationship-event
    outbox flush. A no-op with no registry user team or without the inbox migration. Optional: a failure only logs
    a warning and the run goes on."""
    try:
        from engines.inbox.scan import step_inbox as run
        return run(season, log_fn=log)
    except Exception as e:
        traceback.print_exc()
        log(f"  [WARN] Inbox skipped: {e!r}")
        return None


def step_street_fa(season, week=None, *, dsn=None, seed=None):
    """Retired Step 7b street FA hook (M-3358 H1): in-season street free agency runs only in
    pipeline.league_office, which writes signings to the save. Always returns [] and stores nothing."""
    return []


def media_voters_due(cur, season, week):
    """The shadow ballot scopes still to record for `season` at league `week`, in order: All-Pro from Week 19 and
    the six awards from Week 22 ([] before Week 19). A (season, scope) already in award_ballot_shadows is left out,
    so a replay records nothing twice."""
    if week is None:
        return []
    due = []
    for from_week, scope in MEDIA_VOTERS_SCOPES:
        if week < from_week:
            continue
        cur.execute("SELECT 1 FROM award_ballot_shadows WHERE season = %s AND scope = %s LIMIT 1", (season, scope))
        if cur.fetchone() is None:
            due.append(scope)
    return due


def step_media_voters(season, week=None):
    """Media voters in shadow only (P5_FEATURE_REPORTS_PLAN.md §2.3 item 1, D5 approved): the panel's All-Pro ballot
    at league week 19 and its six awards at week 22, even on an articles-off run (`--no-articles`) - zero LLM calls,
    `awards` untouched, every voter's ballot and the consensus winners recorded in award_ballots and
    award_ballot_shadows. The league week comes from league_state() when `week` is None.

    Only when the switchboard's media_voters mode is shadow (off stays off; active is the article path's, which
    decides the awards itself). Skipped cleanly without the two tables, before week 19, on a season with no
    completed game, or when this (season, scope) is already recorded. Optional: a failure only logs a warning and
    never stops the week. Returns the scopes recorded."""
    try:
        import psycopg
        from pipeline.load_capture import DSN
        from newsroom import award_ballots as ab
        if os.environ.get(MEDIA_VOTERS_ENV, "").strip().lower() == "off":
            return []
        try:
            conn = psycopg.connect(DSN)
        except Exception as e:  # noqa: BLE001 - an optional report-only step: an unusable driver/DSN only logs
            log(f"  [WARN] Media voters skipped: {e!r}")
            return []
        with conn:
            cur = conn.cursor()
            mode = ab.feature_mode(cur)
            if mode != "shadow":
                log(f"  Media voters skipped: media_voters is {mode} (shadow ballots only)")
                return []
            if not all(_regclass(cur, t) for t in ab.SHADOW_TABLES):
                log("  Media voters skipped: the shadow observability migration isn't applied")
                return []
            if week is None:
                week = league_state()[1]
            cur.execute("SELECT count(*) FROM games WHERE season = %s AND status = 'COMPLETED'", (season,))
            if not cur.fetchone()[0]:
                log(f"  Media voters skipped: {season} has no completed games")
                return []
            due = media_voters_due(cur, season, week)
            done = []
            for scope in due:
                # One scope's failure must not cost the other (audit F6): a savepoint per scope, so the rollback
                # reaches only that scope's writes and the ALL_PRO rows recorded before an AWARDS error survive.
                try:
                    cur.execute("SAVEPOINT media_voters_scope")
                    res = ab.run_ballot_shadow(cur, season, scope)
                    cur.execute("RELEASE SAVEPOINT media_voters_scope")
                except Exception as e:  # noqa: BLE001 - one scope's failure never costs the other
                    try:
                        cur.execute("ROLLBACK TO SAVEPOINT media_voters_scope")
                    except Exception:  # noqa: BLE001
                        pass
                    log(f"  [WARN] Media voters {scope} {season} skipped: {e!r}")
                    continue
                if res:
                    done.append(scope)
                    log(f"  Media voters shadow {season} {scope}: {res['rows']} winners, "
                        f"{res['ballots']} ballots")
                else:
                    log(f"  Media voters {scope} {season}: no candidates, nothing recorded")
            # A scope already recorded at Week 19 is never due again, but the Week 19 All-Pro article stores
            # `awards` after this step (Step 8), so on every ingest fill the baseline columns that are still NULL
            # (audit F5). Its own savepoint: a refresh failure never costs the recorded scopes.
            try:
                cur.execute("SAVEPOINT media_voters_refresh")
                refreshed = ab.refresh_shadow_baselines(cur, season)
                cur.execute("RELEASE SAVEPOINT media_voters_refresh")
            except Exception as e:  # noqa: BLE001 - the refresh is optional report evidence
                try:
                    cur.execute("ROLLBACK TO SAVEPOINT media_voters_refresh")
                except Exception:  # noqa: BLE001
                    pass
                refreshed = 0
                log(f"  [WARN] Media voters baseline refresh skipped: {e!r}")
            if refreshed:
                log(f"  Media voters shadow {season}: {refreshed} baseline row(s) refreshed from awards")
            conn.commit()
        return done
    except Exception as e:
        traceback.print_exc()
        log(f"  [WARN] Media voters skipped: {e!r}")
        return []


def run_offseason_start_engines(season, log_fn=log):
    """End-of-season steps at OFFSEASON_START once the Super Bowl is complete, before the league office plans staff.

    Week 23 (PRO BOWL) runs before the Super Bowl is played, so OFFSEASON_START is the first ingest that sees
    SUPER_BOWL COMPLETED: archiving the season, running the GM hot seat before the carousel, finishing the coaching
    carousel (including hiring_cycle and vacant GM fills), and catching up any media_voters shadow scope/baseline.
    """
    log_fn(f"Step 7d: season archive (season {season})")
    step_season_archive(season)
    log_fn(f"Step 7d: GM hot seat (before the carousel, season {season})")
    step_gm_hot_seat(season)
    log_fn(f"Step 7d: coaching carousel (season {season})")
    step_coach_hot_seat(season)
    log_fn(f"Step 7e: media voters (shadow ballots, season {season})")
    step_media_voters(season, week=24)


def run_weekly_engines(season, mode="weekly", log_fn=log, gm=True, street_fa=False):
    """Runs the deterministic stats backfill & analytics engines (Step 7) plus weekly/playoff engines.

    `gm=False` skips the GM trade proposals step (`step_gm`); an NFL mirror week uses it, because the real week's
    roster moves take the place of the GM agents' proposals (NFL_WEEKLY_MIRROR_PLAN §2.10). `street_fa` is kept only
    for caller compatibility and ignored: in-season street free agency runs exclusively in `pipeline.league_office`
    (M-3358 H1)."""
    log_fn(f"Step 7: backfill + engines (season {season})")
    step_engines(season)
    if mode in ("weekly", "playoff"):
        if gm:
            log_fn("Step 7b: GM trade proposals")
            step_gm(season)
        else:
            log_fn("Step 7b: GM trade proposals skipped (NFL mirror week)")
        log_fn("Step 7b: front-office inbox")
        step_inbox(season)
        log_fn("Step 7c: scouting")
        step_scouting(season)
    if mode in ("weekly", "playoff", "postgame"):
        log_fn("Step 7d: season archive")
        step_season_archive(season)
        log_fn("Step 7d: GM hot seat (before the carousel)")
        step_gm_hot_seat(season)
        log_fn("Step 7d: coaching carousel")
        step_coach_hot_seat(season)
        log_fn("Step 7e: media voters (shadow ballots, Weeks 19 and 22)")
        step_media_voters(season)


def step_preseason_engines(season):
    """Preseason engines for start-of-season calibration (schedule, rosters, injuries loaded):
    1. Preseason Fantasy ADP (runs 100 simulated drafts, writes Week 1 ADP board).
    2. Scheduled Game Excitement Projections (pre-game E for all scheduled games).
    3. Week 1 Fantasy Projections (points, matchup stars, pos ranks).
    Then (optional, never stops the run) Napper week 1 AI lineups (engines/napper_weekly.py, no trades),
    and the continuity/GM/scouting tail (`step_season_ledger`, `step_gm_rollover`, `step_scouting_season`),
    which still runs when the fantasy block fails before re-raising `WeekStopped` (M-3849 N1)."""
    preseason_err = None
    try:
        from engines.fantasy_adp_engine import generate_preseason_adp
        from engines.excitement_projection import project_scheduled_games
        from engines.fantasy_projection_engine import project_weeks

        log("  Preseason engine 1/3: Simulated fantasy drafts & ADP board...")
        generate_preseason_adp(season=season, redraft=True)

        log("  Preseason engine 2/3: Projected game excitement (E)...")
        project_scheduled_games(season)

        log("  Preseason engine 3/3: Week 1 fantasy projections & matchup stars...")
        project_weeks(season, [1])
    except Exception as e:
        traceback.print_exc()
        preseason_err = WeekStopped(f"Preseason engines failed after the load: {e!r}")
    if preseason_err is None:
        # Napper: week 1 AI lineups from the new projections (no trades before week 1). Optional, never stops the run.
        try:
            from engines.napper_weekly import run_napper_week
            log("  Napper: week 1 AI lineups...")
            run_napper_week(season, 1, trades=False, log=log)
        except Exception as e:
            log(f"  [WARN] Napper week 1 lineups skipped: {e!r}")
    # Player season ledger (continuity plan phase 2a): each player's fate since last season. Optional.
    step_season_ledger(season)
    # GM agents (team management step 3): the season rollover. Optional, never stops the run.
    step_gm_rollover(season)
    # Scouting (team management step 4): fo_quality from the drafts with real rookie ratings, the new class's rows.
    step_scouting_season(season)
    if preseason_err is not None:
        raise preseason_err


def step_season_ledger(season):
    """engines/season_ledger.py for the season the Season scan just loaded: player_season_transitions from last
    season's captured rosters to this one's (retained, moved, retired, free agent, drafted, new). Skipped without the
    migration or when a season isn't captured; a failure only logs a warning."""
    try:
        import psycopg
        from pipeline.load_capture import DSN
        from engines import season_ledger as sl
        with psycopg.connect(DSN) as conn:
            cur = conn.cursor()
            rep = sl.run_ready(cur, season)
            conn.commit()
        if rep["status"] == "built":
            log(f"  Season ledger {season - 1} -> {season}: "
                + ", ".join(f"{n} {k.lower()}" for k, n in rep["counts"].items())
                + (f"; flags: {', '.join(f'{n} {k}' for k, n in rep['flags'].items())}" if rep["flags"] else ""))
        else:
            log(f"  Season ledger skipped: {rep['status']} {rep.get('reason', '')}".rstrip())
        return rep
    except Exception as e:
        traceback.print_exc()
        log(f"  [WARN] Season ledger skipped: {e!r}")
        return None


def step_scouting_season(season):
    """Season scan, after the GM rollover (team management step 4): engines/fo_quality.recompute for the new season
    (this year's rookies scored at year 0, earlier classes a year on; JR's teams keep their q), then
    engines/dev_quality.recompute (player development from last season's card to this one; skipped without its
    columns), then
    scouting_engine init for the incoming class (season + 1) at the league's current step. Each part is optional:
    skipped without its migration, a failure only logs a warning."""
    out = {}
    try:
        import psycopg
        from pipeline.load_capture import DSN
        from engines import fo_quality, scouting_engine as se
        with psycopg.connect(DSN) as conn:
            cur = conn.cursor()
            cur.execute("SELECT to_regclass('gm_team_seasons') IS NOT NULL")
            if cur.fetchone()[0]:
                res = fo_quality.recompute(cur, season, log=lambda *a: None)
                out["fo_quality"] = {r["abbr"]: r["q"] for r in res.values() if not r["held"]}
                log(f"  fo_quality {season}: {len(out['fo_quality'])} teams rescored from their draft records")
                cur.execute("""SELECT 1 FROM information_schema.columns
                               WHERE table_name = 'gm_team_seasons' AND column_name = 'dev_quality'""")
                if cur.fetchone():
                    from engines import dev_quality
                    try:
                        with conn.transaction():        # a savepoint: a failure here never blocks scouting init
                            res = dev_quality.recompute(cur, season, log=lambda *a: None)
                        out["dev_quality"] = {r["abbr"]: r["D_star"] for r in res.values()}
                        log(f"  dev_quality {season}: {len(out['dev_quality'])} teams scored on player development")
                    except Exception as e:
                        log(f"  [WARN] dev_quality {season} skipped: {e!r}")
            if se.installed(cur):
                cur.execute("SELECT count(*) FROM draft_prospects WHERE draft_season = %s", (season + 1,))
                if cur.fetchone()[0]:
                    cur_season, cur_step = se.current_step(cur)
                    step = 1 if (cur_step is None or cur_season < season) else None
                    out["scouting_init"] = se.init(cur, season + 1, step=step, log=log)
                else:
                    log(f"  Scouting init skipped: no {season + 1} draft board loaded")
            conn.commit()
    except SystemExit as e:
        log(f"  [WARN] Season scouting step skipped: {e}")
    except Exception as e:
        traceback.print_exc()
        log(f"  [WARN] Season scouting step skipped: {e!r}")
    return out


def step_gm_rollover(season):
    """engines/gm_rollover.py for the new season: the automatic hot seat, gm_team_seasons rows with a preseason
    direction, fo_quality carried forward, picks seeded for the new third draft, the draft just held marked
    used. Skipped when the GM migration isn't applied; a failure only logs a warning."""
    try:
        import psycopg
        from pipeline.load_capture import DSN
        from engines.gm_llm import flush, make_llm
        from engines.gm_rollover import rollover
        with psycopg.connect(DSN) as conn:
            cur = conn.cursor()
            cur.execute("SELECT to_regclass('gm_team_seasons') IS NOT NULL")
            if not cur.fetchone()[0]:
                log("  GM rollover skipped: the GM agents migration isn't applied")
                return None
            llm = make_llm("gm_persona")
            rep = rollover(cur, season, llm, log=log)
            conn.commit()
        flush(llm)
        log(f"  GM rollover {season}: {len(rep['fired'])} GM(s) replaced, {rep['directions']} directions, "
            f"{rep['picks']} picks seeded, {rep['used']} picks marked used")
        return rep
    except Exception as e:
        traceback.print_exc()
        log(f"  [WARN] GM rollover skipped: {e!r}")
        return None


def step_rookie_headshots(season):
    """Generate broadcast media-day headshots for rookies drafted/entering in season."""
    from headshots.rookie_headshots import generate_rookie_headshots
    try:
        log("  Rookie headshots: generating media-day headshots for incoming rookie class...")
        report = generate_rookie_headshots(season=season, log_fn=log)
        log(f"  Rookie headshots done: {report.get('generated', 0)} generated, {report.get('already_had', 0)} pre-existing ({report.get('failed', 0)} failed)")
        if report.get("failed", 0) > 0 and report.get("generated", 0) == 0:
            raise RuntimeError(f"All {report.get('failed')} rookie headshot attempts failed: {report.get('errors')[:3]}")
    except Exception as e:
        traceback.print_exc()
        raise WeekStopped(f"Rookie headshots failed after the roster load: {e!r}")


def step_articles(season, week=None):
    """The newsroom (media) step, timed and logged so a silent run is visible in the log.

    P8-17: this step once ran twelve minutes with no log line and no model call. `run_weekly_swarm` now names
    each stage and beats a heartbeat while it works (newsroom/media_guard.py); these lines put the step's
    start, its wall time and (on a failure) how long it ran before failing in the same log as the other steps."""
    from newsroom.weekly_run import run_weekly_swarm
    started = time.monotonic()
    log(f"Articles: newsroom slate for {f'Week {week}' if week else 'the next week'} (season {season}) starting")
    try:
        res = run_weekly_swarm(season=season, week=week)
    except Exception as e:
        traceback.print_exc()
        log(f"Articles: newsroom FAILED after {time.monotonic() - started:.1f}s")
        raise WeekStopped(f"Articles failed: {e!r}")
    log(f"Articles: newsroom finished in {time.monotonic() - started:.1f}s ({res.get('status')})")
    return res


# ----------------------------------------------------------------- run ----
def run_engines(season=None, mode="weekly", articles=True, week=None, gm_stage=False, log_fn=log):
    """Run the post-save engine and newsroom steps for the loaded league state.

    CLI entrypoint behind the #debug jobs and the `python3 -m pipeline.weekly_engines` command. The mode names
    match pipeline.weekly_capture where a mode is still reachable from server/debug_api.py:JOB_KINDS; capture-only
    modes (contracts, prospects, draft-results, team-overalls) have no post-save engine work and only log that they
    were skipped. `mode="transactions"` with `gm_stage=True` runs the GM offseason stage then scouting, matching
    the old `--mode transactions --gm-next-stage` path. Returns 0 when the run went through, 1 when it stopped.
    """
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}")
    if season is None:
        try:
            season, _ = league_state()
        except Exception as e:  # noqa: BLE001 - report, don't traceback a missing league_state
            log_fn(f"Weekly engines stopped: could not read league_state: {e!r}")
            return 1
    try:
        if mode == "transactions":
            if gm_stage:
                log("Step 7b: GM trade proposals (next offseason stage)")
                step_gm(season, next_stage=True)
                log("Step 7c: scouting")
                step_scouting(season)
            return 0
        if mode in ("contracts", "prospects", "draft-results", "team-overalls"):
            log_fn(f"{mode}: capture-only mode; no post-save engines to run")
            return 0
        if mode == "roster":
            log(f"Step 6b: rookie headshots (season {season})")
            step_rookie_headshots(season)
            return 0
        if mode == "season":
            log(f"Step 6b: rookie headshots (season {season})")
            step_rookie_headshots(season)
            log(f"Step 7: preseason engines (season {season})")
            step_preseason_engines(season)
            if articles:
                log("Step 8: articles (Week 1 preseason slate)")
                res = step_articles(season, week=week if week is not None else 1)
                if res.get("status") not in ("published", "skipped_exists", "season_complete"):
                    raise WeekStopped(f"Preseason articles didn't publish ({res})")
            return 0
        log(f"Step 7: engines (season {season}, mode {mode})")
        run_weekly_engines(season, mode=mode, log_fn=log_fn)
        if articles and mode in ("weekly", "playoff", "postgame"):
            log("Step 8: articles")
            res = step_articles(season, week=week)
            if res.get("status") not in ("published", "skipped_exists", "season_complete"):
                raise WeekStopped(f"Articles didn't publish ({res})")
        return 0
    except WeekStopped as e:
        log(f"WEEK STOPPED: {e}")
        try:
            notify(str(e), title="Mu: weekly engines stopped", priority="urgent", tags=("warning",))
        except Exception:  # noqa: BLE001 - a notification failure never hides the stop
            pass
        return 1


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mode", choices=MODES, default="weekly",
                    help="weekly/playoff/postgame: weekly engines and articles; season: preseason engines and Week 1 "
                         "articles; roster: rookie headshots; transactions: League Transactions post-save (with "
                         "--gm-next-stage the GM offseason stage + scouting); capture-only modes are accepted for "
                         "#debug job compatibility")
    ap.add_argument("--no-articles", action="store_true", help="stop after the engines (no newsroom run)")
    ap.add_argument("--week", type=int, default=None, help="newsroom week override (season mode defaults to Week 1)")
    ap.add_argument("--no-connect", action="store_true",
                    help="accepted for weekly_capture CLI compatibility (this runner never connects a console)")
    ap.add_argument("--resume", metavar="RUN", help="accepted for #debug job args compatibility (unused here)")
    ap.add_argument("--teams", metavar="ABBRS", help="accepted for the contracts mode CLI compatibility")
    ap.add_argument("--season", type=int, help="explicitly target season for the run")
    ap.add_argument("--gm-next-stage", action="store_true",
                    help="--mode transactions in the offseason: then run the GM agents' next offseason stage")
    a = ap.parse_args(argv)
    teams = [t for t in (a.teams or "").split(",") if t.strip()] or None
    if teams and a.mode != "contracts":
        ap.error("--teams needs --mode contracts")
    if a.gm_next_stage and a.mode != "transactions":
        ap.error("--gm-next-stage needs --mode transactions")
    sys.exit(run_engines(season=a.season, mode=a.mode, articles=not a.no_articles, week=a.week,
                         gm_stage=a.gm_next_stage))


if __name__ == "__main__":
    main()
