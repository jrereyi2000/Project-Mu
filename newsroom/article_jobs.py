"""Reserved `news_feed` ids and the parallel article job pool (plan U1).

`ArticleJob` pairs a planned article (national or Mu Fantasy) with the reserved
`feed_id` it will be saved under. `reserve_feed_ids` consumes the `news_feed` id
sequence in one query, so a week's articles get ascending ids in slot order no
matter which finishes first. `run_article_jobs` runs a mix of national and fantasy
jobs through `SwarmDispatcher._execute_agent` in one thread pool, logs a raising
job and carries on (as the current slates do), and requeues once — never twice —
the jobs whose result satisfies `should_requeue`, keeping each one's `feed_id`.
"""
from dataclasses import dataclass
from concurrent.futures import ThreadPoolExecutor, as_completed


@dataclass
class ArticleJob:
    """A single article to write: its slot, label, compiled prompt and the writer's team.

    `feed_id` is None until the caller reserves it (`reserve_feed_ids`) or the job
    is run with a reserved block. A job that fails both runs leaves a gap in the ids,
    which is harmless because `SERIAL` already leaves gaps on any rolled-back insert.
    """
    desk: str                 # "national" | "fantasy"
    slot: str                 # "Hero Slot", "Slot 1", "Fantasy 3", ...
    label: str                # "<article type name> by <writer>", for the log
    prompt: dict              # compile_agent_prompt(...) output
    team_id: int | None
    article_type: str
    feed_id: int | None = None


def reserve_feed_ids(cur, n: int) -> list[int]:
    """n fresh `news_feed` ids, ascending. Consumes the sequence (nextval), so no
    other writer can take them. n == 0 returns [] without a query.
    """
    if n <= 0:
        return []
    cur.execute(
        "SELECT nextval(pg_get_serial_sequence('news_feed', 'id')) FROM generate_series(1, %s)",
        (n,),
    )
    rows = cur.fetchall()
    return sorted(int(r[0]) for r in rows)


def run_article_jobs(
    dispatcher,
    jobs: list[ArticleJob],
    *,
    season: int,
    week: int,
    live: bool,
    model: str,
    save_to_db: bool,
    max_workers: int,
    should_requeue=None,
    requeue_workers: int = 2,
    log=print,
) -> list[dict]:
    """Runs every job through `dispatcher._execute_agent(..., feed_id=job.feed_id)`
    in one pool. A job that raises is logged and counted; the others carry on (same
    as the current loops). After the pool drains, the jobs whose result satisfies
    `should_requeue` run once more with `requeue_workers` workers, keeping the same
    `feed_id`. Results are returned in job order.
    """
    results = [None] * len(jobs)

    def _run(idx: int, job: ArticleJob) -> dict:
        log(f"🚀 [{job.slot}]: {job.label}")
        try:
            res = dispatcher._execute_agent(
                job.prompt, season, week, job.team_id, live=live, model=model,
                save_to_db=save_to_db, slot=job.slot, article_type=job.article_type,
                feed_id=job.feed_id,
            )
        except Exception as exc:  # noqa: BLE001 - one article must not sink the slate
            log(f"❌ Article job raised an exception: {job.label}: {exc}")
            res = {
                "text": "", "headline": None, "excerpt": None, "article_id": None,
                "slot": job.slot, "article_type": job.article_type, "error": str(exc),
                "fact_gate_status": None, "fact_gate": None,
            }
        else:
            # ✅ only for a job that saved (AUDIT newsroom LOW): the line used to print for failed and raising
            # jobs too, so with 19 interleaved jobs its count said nothing about how many articles landed. A dry
            # run saves nothing by design, so it keeps the plain line.
            if res.get("article_id") or not save_to_db:
                log(f"✅ [{job.slot}]: {job.label}")
            else:
                log(f"⏭️ [{job.slot}]: {job.label} — not saved: {res.get('error') or 'no article_id'}")
        results[idx] = res
        return res

    def _drain(indexes, workers: int) -> None:
        if workers > 1 and len(indexes) > 1:
            with ThreadPoolExecutor(max_workers=workers) as executor:
                futures = [executor.submit(_run, i, jobs[i]) for i in indexes]
                for f in as_completed(futures):
                    f.result()
        else:
            for i in indexes:
                _run(i, jobs[i])

    _drain(list(range(len(jobs))), max_workers)

    to_retry = []
    if should_requeue is not None:
        to_retry = [i for i, res in enumerate(results)
                    if res is not None and should_requeue(res)]
        if to_retry:
            log(f"⚡ Retrying {len(to_retry)} article(s) after a rate limit "
                f"({max(1, requeue_workers)} workers)...")
            _drain(to_retry, max(1, requeue_workers))

    if save_to_db:
        # One closing line, so the ✅/⏭️ lines above never have to be counted by eye (AUDIT newsroom LOW).
        saved = sum(1 for res in results if res is not None and res.get("article_id"))
        failed = sum(1 for res in results if res is not None and not res.get("article_id"))
        log(f"📊 articles: {saved} saved, {failed} failed, {len(to_retry)} requeued")
    return results
