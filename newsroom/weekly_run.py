"""Weekly national newsroom run: publishes the Editorial Matrix slate for the upcoming week.

A Week N slate is published *before* Week N kicks off: recaps cover Week N-1 and previews cover Week N
(see TEMPORAL_ARTICLE_MODES in newsroom/swarm_dispatcher.py). This module decides which week that is,
skips weeks that already have a national slate, and stops two runs from writing the same week at once.

It is called by the weekly pipeline after the stats sync (`pipeline/weekly_engines.py` article step) and can be run by hand:

    python3 -m newsroom.weekly_run                    # next week to publish, skip if already published
    python3 -m newsroom.weekly_run --week 1           # preseason slate, before any games are played
    python3 -m newsroom.weekly_run --week 23          # Super Bowl week (no games complete Week 22)
    python3 -m newsroom.weekly_run --week 7 --force   # publish again even though Week 7 exists
    python3 -m newsroom.weekly_run --dry-run          # print the plan and prompts; no model calls, no writes
    python3 -m newsroom.weekly_run --fantasy-only     # only the Mu Fantasy slate (docs/done/FANTASY_EDITORIAL_MATRIX.md)
    python3 -m newsroom.weekly_run --skip-fantasy     # national slate and Agent Wire posts, no fantasy slate
    python3 -m newsroom.weekly_run --social-only      # only the Agent Wire posts (docs/done/SOCIAL_MATRIX.md)
    python3 -m newsroom.weekly_run --skip-social      # national and fantasy slates, no Agent Wire posts

The Mu Fantasy slate (newsroom/fantasy_desk.py) is planned with the national slate and both run in ONE article
pool (newsroom/article_jobs.py), Weeks 1–18, with its own already-published check (slots 'Fantasy ...') and its
own `news_feed` id block reserved after the national one. The week's ~100 Agent Wire posts
(newsroom/social_publish.py) run last, so they can share the week's articles; their check is a *finished*
slate (posts with slot 'Agent Wire' and the reply pass), so a week a killed run left part-way is resumed
instead of skipped, and a run also finishes the newest earlier week an earlier kill left owed.
"""
import argparse
import os
import sys
import time

from newsroom import media_guard
from newsroom.model_default import DEFAULT_WRITER_MODEL
from newsroom.season_landscape import PUBLICATION_FINAL_WEEK

DEFAULT_MODEL = DEFAULT_WRITER_MODEL   # every article; teammates below work on non-articles
# The short-call sites moved to `glm-5.3-flash` on OpenCode Go by JR's 2026-11-13 decision
# (`docs/reference/OPEN_DECISIONS.md` D3): an allowance call, so the quality re-read stays owed
# (`docs/reference/GLM_UNIFICATION_MEASUREMENTS.md` §1). An env var still wins, and a Go call that hits the
# weekly/monthly allowance raises (`engines.llm_provider.generate_text`, JR 2026-11-29): the item fails or falls
# to its own template while the rest of the week runs, and no other provider is called behind the run's back
# (PROJECT_SPEC §7.3, §7.8, §7.12).
MEMORY_MODEL = os.environ.get("AGENT_MEMORY_MODEL") or "glm-5.3-flash"
SOCIAL_MODEL = os.environ.get("SOCIAL_MODEL") or "glm-5.3-flash"
FINAL_WEEK = PUBLICATION_FINAL_WEEK   # the Super Bowl week, the last slate (see POSTSEASON_EDITORIAL_SLATES)
# How many articles are written at once in the one national + fantasy pool, and how many Agent Wire posts at once.
# The article stage is about as long as the slowest article (measurement in the newsroom parallelization plan
# §0 S11), and the Go allowance's rate limit is far above the full-width peak (D1). An env var wins.
def _worker_count(name: str, default: int) -> int:
    """A positive worker count from `name`, or `default`.

    AUDIT (newsroom LOW): `int(os.environ.get(...))` at import time meant a non-int value (`MU_MEDIA_ARTICLE_WORKERS=
    twenty`) killed every importer with a bare `ValueError` before one log line, and a value below 1 reached the
    pools unchecked (0 runs sequentially, a negative `ThreadPoolExecutor` raises). A malformed or too-small value
    is the default with one warning, never a crash or a silent change of width.
    """
    raw = os.environ.get(name)
    try:
        value = int(raw) if raw not in (None, "") else default
    except (TypeError, ValueError):
        print(f"[Newsroom] {name}={raw!r} is not a whole number; using the default {default}.",
              file=sys.stderr, flush=True)
        return default
    if value < 1:
        print(f"[Newsroom] {name}={value} is below 1; using the default {default}.",
              file=sys.stderr, flush=True)
        return default
    return value


ARTICLE_WORKERS = _worker_count("MU_MEDIA_ARTICLE_WORKERS", 20)
SOCIAL_WORKERS = _worker_count("MU_MEDIA_SOCIAL_WORKERS", 15)
NATIONAL_SLOT_FILTER = "(slot IN ('Hero Slot', 'Standalone') OR slot LIKE 'Slot %%' OR slot LIKE 'Record%%')"  # local wakeups use 'Local Beat N'
FANTASY_SLOT_FILTER = "slot LIKE 'Fantasy %%'"
ADVISORY_LOCK_NAMESPACE = 470_118  # arbitrary constant for pg_try_advisory_lock(namespace, season*100 + week)


def publication_week(week_rows):
    """Week whose slate should be published next, from per-week game counts.

    week_rows: iterable of (week, non_bye_games, completed_games).
    A week counts as finished once all of its non-bye games are completed. The next slate is the latest
    finished week + 1, or Week 1 if nothing has finished. Returns None once the Super Bowl is finished.
    Partially played weeks don't count, so a stats capture mid-week maps to a slate that already exists.
    """
    finished = [w for w, total, done in week_rows if total > 0 and done == total]
    if not finished:
        return 1
    next_week = max(finished) + 1
    return next_week if next_week <= FINAL_WEEK else None


def _week_rows(cur, season: int):
    cur.execute("""
        SELECT week,
               COUNT(*) FILTER (WHERE status <> 'BYE')       AS non_bye_games,
               COUNT(*) FILTER (WHERE status = 'COMPLETED')  AS completed_games
        FROM games
        WHERE season = %s
        GROUP BY week
        ORDER BY week;
    """, (season,))
    return cur.fetchall()


def _slate_exists(cur, season: int, week: int, slot_filter: str) -> bool:
    cur.execute(f"""
        SELECT 1 FROM news_feed
        WHERE season = %s AND week = %s AND content_type = 'ARTICLE' AND {slot_filter}
        LIMIT 1;
    """, (season, week))
    return cur.fetchone() is not None


def national_slate_exists(cur, season: int, week: int) -> bool:
    return _slate_exists(cur, season, week, NATIONAL_SLOT_FILTER)


def fantasy_slate_exists(cur, season: int, week: int) -> bool:
    return _slate_exists(cur, season, week, FANTASY_SLOT_FILTER)


def unfinished_social_week(cur, season: int, before_week: int, look_back: int = 4) -> dict | None:
    """The newest week before `before_week` whose national slate was published but whose Agent Wire slate was
    left unfinished (a run that stopped part-way), or None.

    Nothing else ever returns to a week a killed run stopped in: `watch_save` passes its save's own week, so the
    next save publishes the next week and the hole is permanent. The live 2026 Week 2 is exactly that — 14
    articles and zero national posts, all 15 tweets a team wakeup's. One week per run is finished here (the
    newest); the others still owed are counted so a long hole is visible, never chased in one run."""
    from newsroom.social_publish import slate_finished, social_slate_state
    cur.execute(f"""
        SELECT DISTINCT week FROM news_feed
        WHERE season = %s AND week < %s AND content_type = 'ARTICLE' AND {NATIONAL_SLOT_FILTER}
        ORDER BY week DESC LIMIT %s;
    """, (season, before_week, look_back))
    weeks = [r[0] for r in cur.fetchall()]
    owed = []
    for w in weeks:
        posts, replies = social_slate_state(cur, season, w)
        if not slate_finished(posts, replies):
            owed.append({"week": w, "posts": posts, "replies": replies})
    if not owed:
        return None
    owed[0]["also_unfinished"] = len(owed) - 1
    return owed[0]


def fact_gate_summary(cur, season: int, week: int) -> str | None:
    """The week's fact-gate notice line, or None when this database cannot answer it.

    One count over the week's ARTICLE rows (TWEET rows are never articles): `N articles written,
    M fact-gated (K flagged)`. A database whose `news_feed` has no `fact_gate_status` column yet (the
    migration is JR's to apply) raises on the query and gets None, so the run prints nothing and carries on.
    """
    try:
        cur.execute("""
            SELECT COUNT(*)                                                          AS articles,
                   COUNT(*) FILTER (WHERE fact_gate_status IN ('clean', 'rewritten', 'flagged')) AS gated,
                   COUNT(*) FILTER (WHERE fact_gate_status = 'flagged')             AS flagged
            FROM news_feed
            WHERE season = %s AND week = %s AND content_type = 'ARTICLE';
        """, (season, week))
        row = cur.fetchone()
    except Exception:                       # a schema without the column prints nothing, never fails the run
        return None
    if not row:
        return None
    articles, gated, flagged = (int(row[0] or 0), int(row[1] or 0), int(row[2] or 0))
    return f"{articles} articles written, {gated} fact-gated ({flagged} flagged)"


def _saved_article(result) -> bool:
    """True when an article job's result is a stored row: no `error` and an `article_id`.

    `SwarmDispatcher._execute_agent` returns `article_id=None` and `error` set for a writer call that failed
    (or a mock run, or `save_to_db=False`), and only a real saved insert gives it an id."""
    return bool(result) and not result.get("error") and bool(result.get("article_id"))


def _all_failed(jobs, results, dry_run: bool) -> bool:
    """True when a live run planned articles for a desk and not one of them was saved.

    A week whose every writer call failed would otherwise be recorded `published` with no article in the
    database, and the next trigger would skip it for ever (the old unconditional `todo[...] = done`).
    A dry run never saves, so it is exempt; a desk with no planned jobs has nothing to fail."""
    return bool(not dry_run and jobs and not any(_saved_article(r) for r in results))


def update_writer_relationships(conn_info: str, season: int, week: int) -> dict:
    """Weekly writer-bias upkeep (AGENT_WIRE_VOICE_PLAN §2.5): grade every season call the stored data can now
    decide, then apply last week's graded picks and calls to the writers' relationships; a season's first run
    (Week 1) grades the previous season's calls and decays rows no event touched instead. Never raises: returns
    {"graded": n, "changed": n}, or {"error": message}."""
    from newsroom import agent_memory, relationships
    import psycopg
    try:
        with psycopg.connect(conn_info, **media_guard.db_connect_kwargs()) as conn, conn.cursor() as cur:
            if week == 1:
                # The previous season's end-of-season calls (MVP, the awards, SUPER_BOWL, COACH_FIRED) can only be
                # graded now, after the last weekly run; apply the whole season's graded picks and calls before the
                # decay, or those calls move no trust at all.
                graded = agent_memory.grade_season_calls(cur, season - 1)
                applied = relationships.apply_graded(cur, season - 1, None)
                changed = relationships.decay(cur, season) + applied
            else:
                graded = agent_memory.grade_season_calls(cur, season)
                changed = relationships.apply_graded(cur, season, week - 1)
            conn.commit()
        return {"graded": graded, "changed": changed}
    except Exception as e:                       # relationship upkeep never blocks the slate
        return {"error": str(e)}


def run_weekly_swarm(
    season: int = None,
    week: int = None,
    force: bool = False,
    dry_run: bool = False,
    db_conn_info: str = None,
    model: str = None,
    max_workers: int = None,
    national: bool = True,
    fantasy: bool = True,
    social: bool = True,
    article_workers: int = None,
    social_workers: int = None,
) -> dict:
    """Publishes the national slate, the Mu Fantasy slate and then the Agent Wire posts for `week` (default: the
    next week to publish).

    The two article slates are planned together and written in one pool of `article_workers` threads (both
    default to their module constant, `ARTICLE_WORKERS` / `SOCIAL_WORKERS`, which an env var sets). `max_workers`,
    when given, fills in whichever of the two a caller did not name — the back-compat knob the CLI's `--workers`
    and any older caller use — so an explicit `--article-workers` is never silently overridden.

    Each slate is skipped when it already exists (unless force). Returns {"season", "week", "status",
    "national", "fantasy", "social"}: status is "published", "dry_run", "skipped_exists", "skipped_locked",
    "failed_no_articles", "failed_no_posts", "failed_no_replies" or "season_complete" for the run as a whole;
    national/fantasy/social give each part's own status ("published", "dry_run", "skipped_exists", "not_requested",
    "no_fantasy_week", "failed_no_articles", "failed_no_posts", "failed_no_replies", "skipped_no_articles"). A desk
    is `failed_no_articles` when it planned articles in a live run and not one was saved (every writer call
    failed), an Agent Wire slate is `failed_no_posts` for the same reason, and `failed_no_replies` when it wrote its
    posts but not one of the replies it planned (newsroom/social_publish.py `run_social_week`): the run reports
    that instead of `published`, so the week is retried rather than recorded as done. That week's own Agent Wire
    stage is skipped (`skipped_no_articles`) — it would plan SHARE posts for articles that do not exist and then
    read as finished — so the rerun writes the articles and the Agent Wire together (JR's ruling, board M-1446).

    Progress is logged and never silent (P8-17, newsroom/media_guard.py): stdout is line-buffered, each stage
    names itself, a heartbeat repeats the stage with its elapsed time every MU_MEDIA_HEARTBEAT_S (default 60 s),
    the run logs how long it took, and the model/DB calls below have per-request and per-connect timeouts —
    the database bound is set for the whole run (`bounded_db_environment`), not only the connects this module
    opens itself."""
    if max_workers is not None:
        # `--workers` is the alias: it fills in a pool the caller did not name, so the more specific
        # `--article-workers` / `--social-workers` wins when both are given (AUDIT newsroom LOW).
        if article_workers is None:
            article_workers = max_workers
        if social_workers is None:
            social_workers = max_workers
    article_workers = ARTICLE_WORKERS if article_workers is None else max(1, article_workers)
    social_workers = SOCIAL_WORKERS if social_workers is None else max(1, social_workers)
    media_guard.line_buffer_stdout()
    started = time.monotonic()
    with media_guard.bounded_db_environment(), media_guard.Heartbeat() as beat:
        try:
            result = _run_weekly_swarm(season=season, week=week, force=force, dry_run=dry_run,
                                       db_conn_info=db_conn_info, model=model,
                                       article_workers=article_workers, social_workers=social_workers,
                                       national=national, fantasy=fantasy, social=social, beat=beat)
        except BaseException as e:
            media_guard.log(f"weekly media run FAILED after {time.monotonic() - started:.1f}s: "
                            f"{type(e).__name__}: {e}")
            raise
        media_guard.log(f"weekly media run finished in {time.monotonic() - started:.1f}s: "
                        f"season {result.get('season')}, week {result.get('week')}, {result.get('status')}")
        return result


def _run_weekly_swarm(
    season: int = None,
    week: int = None,
    force: bool = False,
    dry_run: bool = False,
    db_conn_info: str = None,
    model: str = None,
    article_workers: int = None,
    social_workers: int = None,
    national: bool = True,
    fantasy: bool = True,
    social: bool = True,
    beat: "media_guard.Heartbeat | None" = None,
) -> dict:
    """`run_weekly_swarm`'s body, with the heartbeat it logs its stages to."""
    import psycopg
    from db.db_handler import DatabaseHandler
    from newsroom.article_jobs import reserve_feed_ids, run_article_jobs
    from newsroom.fantasy_desk import fantasy_phase
    from newsroom.social_publish import run_social_week, social_slate_exists
    from newsroom.swarm_dispatcher import SwarmDispatcher, build_weekly_assignment_brief

    article_workers = ARTICLE_WORKERS if article_workers is None else max(1, article_workers)
    social_workers = SOCIAL_WORKERS if social_workers is None else max(1, social_workers)
    beat = beat or media_guard.Heartbeat()
    conn_info = db_conn_info or DatabaseHandler().db_conn_info
    if season is None:
        beat.stage("reading league_state")
        season = DatabaseHandler(conn_info).get_current_league_state()[0]

    def plan(cur):
        """Which slates still need writing: {'national': status-or-None, 'fantasy': status-or-None}."""
        n = "not_requested" if not national else (
            "skipped_exists" if not dry_run and not force and national_slate_exists(cur, season, week) else None)
        if not fantasy:
            f = "not_requested"
        elif fantasy_phase(week) is None:
            f = "no_fantasy_week"
        else:
            f = "skipped_exists" if not dry_run and not force and fantasy_slate_exists(cur, season, week) else None
        so = "not_requested" if not social else (
            "skipped_exists" if not dry_run and not force and social_slate_exists(cur, season, week) else None)
        return {"national": n, "fantasy": f, "social": so}

    # Held for the whole run so a second trigger for the same week can't start while this one writes.
    # The connection and this session's first statements are bounded: a connect or a lock wait with no timeout is
    # one of the ways the media step can go silent (P8-17, newsroom/media_guard.py). This is the explicit form of
    # the same bound `run_weekly_swarm` sets for the whole process; `lock_timeout` here is not what covers the
    # run's writes, because this connection only takes the advisory lock.
    beat.stage("connecting to the database")
    with psycopg.connect(conn_info, autocommit=True, **media_guard.db_connect_kwargs(lock_timeout=True)) as lock_conn:
        with lock_conn.cursor() as cur:
            beat.stage("plan: which slates still need writing")
            if week is None:
                week = publication_week(_week_rows(cur, season))
                if week is None:
                    print(f"[Newsroom] Season {season} is complete; no slate to publish.")
                    return {"season": season, "week": None, "status": "season_complete"}
            result = {"season": season, "week": week}

            todo = plan(cur)
            if all(v is not None for v in todo.values()):
                print(f"[Newsroom] Season {season} Week {week}: nothing to publish "
                      f"(national: {todo['national']}, fantasy: {todo['fantasy']}, social: {todo['social']}).")
                return {**result, "status": "skipped_exists", **todo}

            beat.stage(f"taking the Week {week} advisory lock")
            cur.execute("SELECT pg_try_advisory_lock(%s, %s);", (ADVISORY_LOCK_NAMESPACE, season * 100 + week))
            if not cur.fetchone()[0]:
                print(f"[Newsroom] Season {season} Week {week} slate is already being generated; skipping.")
                return {**result, "status": "skipped_locked"}

            try:
                # Re-check under the lock: another run may have finished between the check and the lock.
                todo = plan(cur)
                if all(v is not None for v in todo.values()):
                    print(f"[Newsroom] Season {season} Week {week}: already published; skipping.")
                    return {**result, "status": "skipped_exists", **todo}

                done = "dry_run" if dry_run else "published"
                beat.stage("building the dispatcher")
                dispatcher = SwarmDispatcher(debug_mode=dry_run)
                if not dry_run:
                    # Separate weekly opinion desk (JR D53, PROJECT_SPEC §7.7b): feature flag off by default;
                    # when enabled it writes private validated takes/picks/calls/about before memory blocks and
                    # summaries, and never touches the article slate or article evidence.
                    try:
                        from newsroom import opinion_desk
                        if opinion_desk.enabled():
                            beat.stage(f"opinion desk (Season {season} Week {week})")
                            od = opinion_desk.run_opinion_desk_week(conn_info, season, week)
                            print(f"[Newsroom] Opinion desk: {od.get('status')} "
                                  f"({od.get('cards', 0)} cards, {od.get('takes', 0)} takes; flag on).")
                    except Exception as exc:  # noqa: BLE001 - the opinion desk never blocks the slate
                        print(f"[Newsroom] Opinion desk failed ({type(exc).__name__}: {exc}); continuing without it.")
                    # Canonical quote ledger (JR D54, PROJECT_SPEC §7.3/§7.7c): feature flag off by default; when
                    # enabled it syncs settled head-coach press transcripts and generates the bounded non-HC quote
                    # bank for the publication week before any prompt/brief is built. Never blocks the slate.
                    try:
                        from newsroom import quote_desk
                        if quote_desk.enabled():
                            beat.stage(f"canonical quote ledger (Season {season} Week {week})")
                            ql = quote_desk.run_quote_ledger_week(conn_info, season, week)
                            print(f"[Newsroom] Quote ledger: {ql.get('status')} "
                                  f"({ql.get('cards', 0)} cards, {ql.get('quotes', 0)} quotes; flag on).")
                    except Exception as exc:  # noqa: BLE001 - the quote ledger never blocks the slate
                        print(f"[Newsroom] Quote ledger failed ({type(exc).__name__}: {exc}); continuing without it.")
                    # Agents' "season so far" memories, through last week, before any prompt is built
                    from newsroom.agent_memory import refresh_season_summaries
                    beat.stage(f"agent season summaries (through Week {week - 1})")
                    n = refresh_season_summaries(conn_info, MEMORY_MODEL, season, week)
                    print(f"[Newsroom] Refreshed {n} agent season summaries through Week {week - 1}.")
                    # Writer relationships: grade what the season's stored data can decide, then apply last week's
                    # graded picks and calls; a season's first run (Week 1) grades last season's calls and decays
                    # the rows no event touched instead (AGENT_WIRE §2.5).
                    beat.stage("writer relationships")
                    rel = update_writer_relationships(conn_info, season, week)
                    if rel.get("error"):
                        print(f"[Newsroom] Writer relationships not updated: {rel['error']}")
                    else:
                        if rel["graded"]:
                            print(f"[Newsroom] Graded {rel['graded']} season calls.")
                        if rel["changed"]:
                            print(f"[Newsroom] Updated {rel['changed']} writer relationships "
                                  f"({'season rollover' if week == 1 else f'from Week {week - 1}'}).")

                # The national and Mu Fantasy slates are planned together and written in ONE pool
                # (newsroom/article_jobs.py): neither waits for the other, and the week's articles are all
                # commissioned before any is written, so their news_feed ids are reserved in slot order —
                # the national block first, then the fantasy one, as the sequential run used to order them.
                if todo["national"] is None or todo["fantasy"] is None:
                    pending = " + ".join(label for label, status in
                                         (("national", todo["national"]), ("Mu Fantasy", todo["fantasy"]))
                                         if status is None)
                    print(f"[Newsroom] Publishing Season {season} Week {week} {pending} articles"
                          f"{' (dry run)' if dry_run else ''}...")
                    beat.stage(f"articles: national + Mu Fantasy (Season {season} Week {week})")
                    nat = []
                    if todo["national"] is None:
                        brief = build_weekly_assignment_brief(conn_info, season=season, week=week)
                        nat = dispatcher.plan_weekly_national(brief, season, week)
                    fan = dispatcher.plan_weekly_fantasy(season, week) if todo["fantasy"] is None else []
                    jobs = nat + fan
                    if not dry_run and jobs:
                        # A short-lived connection of its own, so the sequence block is consumed once and the
                        # ids belong to this run; a dry run reserves nothing (it writes nothing).
                        with psycopg.connect(conn_info, **media_guard.db_connect_kwargs()) as ids_conn, \
                                ids_conn.cursor() as ids_cur:
                            for job, feed_id in zip(jobs, reserve_feed_ids(ids_cur, len(jobs))):
                                job.feed_id = feed_id
                            ids_conn.commit()
                    results = run_article_jobs(
                        dispatcher, jobs, season=season, week=week, live=not dry_run,
                        model=model or DEFAULT_MODEL, save_to_db=not dry_run,
                        max_workers=article_workers,
                        should_requeue=lambda r: media_guard.is_rate_limit_text(r.get("error") or ""),
                    )
                    nat_results = results[:len(nat)]
                    fan_results = results[len(nat):]
                    if todo["national"] is None:
                        if _all_failed(nat, nat_results, dry_run):
                            todo["national"] = "failed_no_articles"
                            print(f"[Newsroom] National slate: 0 of {len(nat)} articles saved (every writer call "
                                  f"failed); leaving the week unpublished so it is retried, not recorded as "
                                  f"published.")
                        else:
                            todo["national"] = done
                        summary = fact_gate_summary(cur, season, week)
                        if summary:
                            print(f"[Newsroom] Fact gate: {summary}.")
                    else:
                        print(f"[Newsroom] National slate: {todo['national']}.")
                    if todo["fantasy"] is None:
                        if _all_failed(fan, fan_results, dry_run):
                            todo["fantasy"] = "failed_no_articles"
                            print(f"[Newsroom] Mu Fantasy slate: 0 of {len(fan)} articles saved (every writer call "
                                  f"failed); leaving the week unpublished so it is retried, not recorded as "
                                  f"published.")
                        else:
                            todo["fantasy"] = done
                    else:
                        print(f"[Newsroom] Fantasy slate: {todo['fantasy']}.")

                if social:
                    left = unfinished_social_week(cur, season, week)
                    if left and dry_run:
                        print(f"[Newsroom] Season {season} Week {left['week']}'s Agent Wire slate was left "
                              f"unfinished by an earlier run ({left['posts']} posts, {left['replies']} replies "
                              f"stored); a live run finishes it (dry run: not publishing it here).")
                    elif left:
                        cur.execute("SELECT pg_try_advisory_lock(%s, %s);",
                                    (ADVISORY_LOCK_NAMESPACE, season * 100 + left["week"]))
                        if not cur.fetchone()[0]:
                            print(f"[Newsroom] Season {season} Week {left['week']}'s unfinished Agent Wire slate "
                                  f"is already being written by another run; leaving it to that run.")
                        else:
                            print(f"[Newsroom] Season {season} Week {left['week']}'s Agent Wire slate was left "
                                  f"unfinished by an earlier run ({left['posts']} posts, {left['replies']} replies "
                                  f"stored): finishing it now"
                                  + (f", then the {left['also_unfinished']} older week(s) still owed"
                                     if left["also_unfinished"] else "")
                                  + ".")
                            beat.stage(f"Agent Wire posts: finishing Week {left['week']} (left unfinished)")
                            try:
                                try:
                                    res_left = run_social_week(conn_info, season, left["week"], model=SOCIAL_MODEL,
                                                               force=force, max_workers=social_workers)
                                finally:
                                    cur.execute("SELECT pg_advisory_unlock(%s, %s);",
                                                (ADVISORY_LOCK_NAMESPACE, season * 100 + left["week"]))
                            except Exception as exc:  # noqa: BLE001 - one stuck old week must not cost this one
                                # AUDIT M-1242 M1: a `try/finally` with no `except` let a failing backfill take the
                                # current week down with it (watch_save stopped with WeekStopped). Name it, carry on.
                                print(f"[Newsroom] Season {season} Week {left['week']}'s Agent Wire slate could not be "
                                      f"finished ({type(exc).__name__}: {exc}); publishing Week {week} anyway — that "
                                      f"week stays owed for a later run.")
                            else:
                                print(f"[Newsroom] Week {left['week']} Agent Wire slate: {res_left.get('status')} "
                                      f"({res_left.get('saved', 0)} saved).")
                                # AUDIT M-1242 M2: this backfill writes the Agent Wire slate only. A week killed
                                # between the fantasy and social stages has no fantasy articles and nothing returns
                                # for them, so say so instead of leaving the hole silent (JR's call: rerun by hand).
                                if (fantasy_phase(left["week"]) is not None
                                        and not fantasy_slate_exists(cur, season, left["week"])):
                                    print(f"[Newsroom] Season {season} Week {left['week']}'s Mu Fantasy slate was "
                                          f"never written; this backfill finishes the Agent Wire slate only, so it "
                                          f"stays lost unless the week is run by hand (`--week {left['week']}`).")

                if todo["social"] is None and not dry_run and any(
                        todo[desk] == "failed_no_articles" for desk in ("national", "fantasy")):
                    # JR's ruling (board M-1446): a week whose article stage ended `failed_no_articles` does not
                    # run that week's own Agent Wire. The slate would plan SHARE posts for articles that do not
                    # exist, and `social_slate_exists` would then read it as finished, so the rerun that writes
                    # the articles would never cover them. Left owed instead: the rerun of the week writes both.
                    todo["social"] = "skipped_no_articles"
                    print(f"[Newsroom] Season {season} Week {week} Agent Wire: skipped, because its article stage "
                          f"ended failed_no_articles; the rerun writes the articles and the Agent Wire together.")
                if todo["social"] is None:
                    print(f"[Newsroom] Publishing Season {season} Week {week} Agent Wire posts"
                          f"{' (dry run)' if dry_run else ''}...")
                    beat.stage(f"Agent Wire posts (Season {season} Week {week})")
                    res = run_social_week(conn_info, season, week, model=SOCIAL_MODEL, dry_run=dry_run, force=force,
                                          max_workers=social_workers)
                    todo["social"] = done if res.get("status") in ("published", "dry_run") else res.get("status")
                else:
                    print(f"[Newsroom] Agent Wire posts: {todo['social']}.")
                # A desk that planned work and saved none is not a published week: say so in the run's own status,
                # so the log and the caller's result never read `published` for an empty slate. The Agent Wire
                # twin (`failed_no_posts`) counts too (M-4206 F1: `overall` ignored it, so a week whose posts all
                # failed still returned `published`, contrary to the docstring).
                if any(todo[desk] == "failed_no_articles" for desk in ("national", "fantasy")):
                    overall = "failed_no_articles"
                elif todo["social"] in ("failed_no_posts", "failed_no_replies"):
                    overall = todo["social"]
                else:
                    overall = done
                return {**result, "status": overall, **todo}
            finally:
                beat.stage(f"releasing the Week {week} advisory lock")
                cur.execute("SELECT pg_advisory_unlock(%s, %s);", (ADVISORY_LOCK_NAMESPACE, season * 100 + week))


def _positive_int(text: str) -> int:
    """An argparse type for a worker count: a whole number, at least 1 (AUDIT newsroom LOW)."""
    try:
        value = int(text)
    except (TypeError, ValueError):
        raise argparse.ArgumentTypeError(f"{text!r} is not a whole number")
    if value < 1:
        raise argparse.ArgumentTypeError("a worker count must be at least 1")
    return value


def main():
    parser = argparse.ArgumentParser(description="Publish the weekly national newsroom slate and the Mu Fantasy slate.")
    parser.add_argument("--season", type=int, default=None, help="default: league_state.current_season")
    parser.add_argument("--week", type=int, default=None,
                        help="Slate week to publish (default: latest fully completed week + 1)")
    parser.add_argument("--force", action="store_true", help="Publish even if the week already has a slate")
    parser.add_argument("--dry-run", action="store_true", help="Print the plan and prompts; no model calls, no DB writes")
    parser.add_argument("--model", default=None, help="Override the OpenCode Go model id")
    parser.add_argument("--article-workers", type=_positive_int, default=None,
                        help="Article pool size for the national and Mu Fantasy slates together "
                             "(default: MU_MEDIA_ARTICLE_WORKERS or 20)")
    parser.add_argument("--social-workers", type=_positive_int, default=None,
                        help="Worker count for the Agent Wire posts (default: MU_MEDIA_SOCIAL_WORKERS or 15)")
    parser.add_argument("--workers", type=_positive_int, default=None,
                        help="Set both the article pool and the Agent Wire worker count for any pool the "
                             "specific flag does not name (same as --article-workers N --social-workers N)")
    parser.add_argument("--skip-fantasy", action="store_true", help="Skip the Mu Fantasy slate")
    parser.add_argument("--fantasy-only", action="store_true", help="Publish only the Mu Fantasy slate")
    parser.add_argument("--skip-social", action="store_true", help="Don't write the Agent Wire posts")
    parser.add_argument("--social-only", action="store_true", help="Write only the Agent Wire posts")
    args = parser.parse_args()
    only = [f for f in ("fantasy_only", "social_only") if getattr(args, f)]
    if len(only) > 1:
        parser.error("--fantasy-only and --social-only can't be combined")
    if args.skip_fantasy and args.fantasy_only or args.skip_social and args.social_only:
        parser.error("--skip-X and --X-only can't be combined")
    res = run_weekly_swarm(args.season, args.week, force=args.force, dry_run=args.dry_run,
                           model=args.model, max_workers=args.workers,
                           article_workers=args.article_workers, social_workers=args.social_workers,
                           national=not (args.fantasy_only or args.social_only),
                           fantasy=not (args.skip_fantasy or args.social_only),
                           social=not (args.skip_social or args.fantasy_only))
    print(f"[Newsroom] Result: {res}")


if __name__ == "__main__":
    main()
