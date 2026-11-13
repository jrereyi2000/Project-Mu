# Project Mu: Newsroom Parallelization Plan

**Status:** approved by JR (2026-11-13); building, wave 2 of 2 done.
- **Spike S1 done (2026-11-13, newsroom-parallel-plan):** google-genai 2.34.0 wraps every sync request, the automatic-function-calling turns included, in the client's `HttpRetryOptions` (`google/genai/_api_client.py:1849`, `self._retry(self._request_once, …)`). So U2 uses the SDK option, not its own loop (R2 doesn't happen). Two findings change §2.4: (1) the wait is `wait_exponential_jitter` only, and `Retry-After` is ignored; (2) the SDK also retries `httpx.TimeoutException` and `ConnectError` whatever the status list says (`_api_client.py:96-101`, `:683-687`), so a stalled call costs up to `attempts × MU_MEDIA_CALL_TIMEOUT_S`. The default is therefore **4 attempts** (3 retries), and the P8-17 paragraph must say a stall is bounded at 4 × the per-request timeout.
- **Spike S2 done (2026-11-13, build-newsroom-parallel, read-only on `madden_mu2026`):** the P8-17 media window (11:19–11:40 EST = 16:19–16:40 UTC, 2026-11-13, 625 `llm_usage` rows) peaks at **114 requests/min** (Agent Wire batch, 16:36/16:39), **8.25 M input tokens/min** (article stage, 16:29) and 87 k output/min. 114 req/min is ~6% of D1's 2,000 RPM ceiling, so R1's rate limit is not a real constraint; the token-per-minute figure is ~3–4× today's steady rate, which is what the plan's "about 3×" estimate assumed. No design change; the default article/social worker counts stand.
- **As built, wave 1 (U1 `0620d22e`, U2 `ab00a7ae`):** U1 keeps the `[n] [slot] …` commissioning list in the dispatchers and moves the 🚀/✅ lines into `run_article_jobs`, with slightly less detail per line (slot + "article name by writer", not the old `(article_type_id) -> writer (archetype)`); none of it is test-pinned and the caller-visible behaviour (commission order, reservation rule) matches §2.2. A raising article now returns a result dict with `error` set rather than a `None` gap, so the injected `should_requeue` can inspect it. U2 gives every weekly-run media client the retry options (article writer via `media_guard.gemini_client`/`go_client`, fact gate via `media_guard.gemini_client`/`go_client`, Agent Wire via `media_guard.model_client`, plus `_publish`'s one retry pass); the one Gemini client left bare is `go_transport.client_for_model`'s Gemini branch, used only by `custom_commission` (an on-demand job, not the weekly run), and the older `gemini_loop`/router path is used only by the offline `tools/dossier_ab_compare.py`. Both are noted for the audit, not changed.
- **As built, wave 2 (U3 `71ff78c2`):** one article stage (`articles: national + Mu Fantasy (Season S Week W)`) plans both slates, takes ONE `reserve_feed_ids` block (national first), and writes them in one `ARTICLE_WORKERS` pool (default 20) with the injected `is_rate_limit_text` requeue predicate; the Agent Wire's earlier-week back-fill and current-week calls both take `SOCIAL_WORKERS` (default 15); the CLI gains `--article-workers`/`--social-workers` with `--workers` as the both-pools alias, and `max_workers=` sets both (back-compat). Two deviations: (a) the weekly run's log no longer prints the `[n] [slot] …` commissioning list, because `weekly_run` now plans with `plan_weekly_national`/`plan_weekly_fantasy` directly instead of the `dispatch_weekly_*` wrappers where U1 kept that list — the 🚀/✅ lines and the stage line remain; (b) the model is passed as `model or DEFAULT_MODEL` explicitly, the same value the wrappers defaulted to. **Added at JR's call (2026-11-13): the zero-article guard** — `weekly_run` keeps `run_article_jobs`' results, counts a job saved only when it has no `error` and an `article_id`, and a live desk that planned articles and saved none is reported `failed_no_articles` (one loud log line, run status `failed_no_articles`) instead of `published`, so the week is retried rather than skipped for ever; this closes the old unconditional `todo[...] = done` defect (`newsroom/weekly_run.py:317` in the board), which `fix-pilot-audit-findings` never held (pilot files only). `tests/test_media_guard.py` was touched by U3 for a 4-line fake/stage-name update (U2's file, already merged; no retry/timeout assertion changed).
**Builds on:** PROJECT_SPEC §6.0 (weekly run), §7.3 / §7.3.1 (national and Mu Fantasy desks), §7.8 (Agent Wire), the P8-17 media guards (`newsroom/media_guard.py`); the measurement in board M-1348 and its audit M-1352; the brief in M-1356.

**Goal:** The weekly media run is 93% of a clean week (1,250.7 s of 1,351 s on CAREER-MU2026, 2026 week 3, M-1348). Most of that is waiting on the model one article at a time, five at a time. This plan writes the national and Mu Fantasy articles all at once, gives the Agent Wire more writers, and adds a retry so that a rate-limit spike slows the run down instead of dropping an article. It also makes the order of a week's articles deterministic: today their ids depend on which article finished first. Estimated result: a fantasy week's media drops from about 17.5 min to about 6 min. Simulating from now to the end of 2034 saves about 34 hours of media time (an estimate; see §2.6).

**Delivers:**
- `newsroom/article_jobs.py` (new): `ArticleJob`, `reserve_feed_ids(cur, n)`, `run_article_jobs(...)` (one thread pool for any mix of slates, with one requeue pass).
- `SwarmDispatcher.plan_weekly_national(...)`, `SwarmDispatcher.plan_weekly_fantasy(...)`; `_execute_agent(..., feed_id=None)` inserts `news_feed` with a reserved id.
- `newsroom/weekly_run.py`: national and fantasy slates run in one pool. `run_weekly_swarm(article_workers=20, social_workers=15)`, CLI `--article-workers`, `--social-workers` (`--workers` kept as an alias that sets both), env `MU_MEDIA_ARTICLE_WORKERS`, `MU_MEDIA_SOCIAL_WORKERS`.
- `newsroom/media_guard.py`: HTTP retries on 429/5xx for every media-step Gemini and Go client (`MU_MEDIA_RETRY_ATTEMPTS`, default 4); `is_rate_limit_text(text)`.
- `newsroom/social_publish.py`: Agent Wire posts that failed on a rate limit get one more try before the run gives up on them.

**JR's answers (2026-11-13):**
- D1: the Gemini key's limit is 2,000 requests/min. The full-width peak (~100 article + ~105 Agent Wire requests/min) is about a tenth of that, so the defaults stand.
- D2: one pool for both slates.
- D3: the orchestrator may run spike S2 (read-only `llm_usage` query on `madden_mu2026`).
- D4: an article that still fails on a rate limit is requeued once (JR doubts rate limits will be hit).

---

## 0. Survey (code facts that set the scope)

| # | Fact (file:line) | Consequence |
|---|---|---|
| S1 | `_run_weekly_swarm` runs national (`newsroom/weekly_run.py:308-321`), then fantasy (`:323-332`), then the Agent Wire back-fill and the week's Agent Wire (`:334-391`), one after another. | The fantasy slate waits for the national slate to finish, even though it doesn't need it. |
| S2 | Inside a slate, articles already run in a `ThreadPoolExecutor(max_workers)` (`newsroom/swarm_dispatcher.py:2665-2675` national, `:2750-2758` fantasy). The default is 5 (`weekly_run.py:173`, `:402`). | National has 10 articles and fantasy has 9, so each slate runs in two rounds. A slate takes as long as two articles back to back. |
| S3 | An article gets its `news_feed.id` when it is saved (`SERIAL`, `db/init_db.sql:2253`; `INSERT … RETURNING id` at `swarm_dispatcher.py:1938`, `:1963`), and it is saved when it finishes. | Already at 5 workers, a week's article ids follow the order the articles finished in, not slot order. More concurrency makes the order more random. |
| S4 | Readers sort a week's articles by id: the Agent Wire's article list (`newsroom/social_desk.py:348`, `ORDER BY id`), which decides what the Agent Wire shares, and the author pages (`server/api.py:3322`, `:3331`, `:3357`, `ORDER BY season DESC, week DESC, id DESC`). | Reserving ids in slot order (the prerequisite) makes those readers deterministic. Reserved id blocks must keep national ids below fantasy ids, as the sequential run did. |
| S5 | The Agent Wire reads the week's stored articles to plan SHARE posts (`social_desk.py:346-351`). | The Agent Wire has to start after both article slates. It can't overlap them (§1 Out). |
| S6 | Agent Wire posts are written in parallel and saved in assignment order (`newsroom/social_publish.py:690-691` `ex.map`, then `:763-` a loop over `zip(to_write, results)`). Replies are a second batch after the posts (`:827-838`). | Agent Wire ids are already deterministic. It only needs more workers. `weekly_run` passes its own `max_workers` to it (`weekly_run.py:384`, `:390`), so the config value (`newsroom/config/social_desk.json:5`) is overridden. |
| S7 | A failed model call in an article is caught at `swarm_dispatcher.py:1850-1855` and becomes `failure_reason = "Gemini error: …"`. The article isn't saved (`:1924-1927`) and isn't retried. | Today, a 429 in the middle of an article's tool loop loses the whole article. That is the "429-not-queued" problem from M-1356: the provider turns the request away instead of queueing it. |
| S8 | Media clients carry a per-request timeout and nothing else (`newsroom/media_guard.py:89-97`; Go: `newsroom/tool_loop/go_transport.py:95-105`). google-genai 2.34.0 is installed and has `types.HttpRetryOptions`. | We can add retries in one place for every media call (articles, tool-loop turns, Agent Wire posts), on Gemini and Go alike. |
| S9 | `engines/llm_provider.py:102-139` (`go_allowance_error`) already separates a per-minute throttle from the Go weekly/monthly allowance. | The new rate-limit check reuses its markers. Retrying an allowance that has run out is pointless, and that case keeps its existing Gemini fallback. |
| S10 | Social write failures come back as `{"error": …, "problems": ["call failed"]}` (`social_publish.py:686-687`) and are counted as "not saved" (`:765-767`). A rerun finishes a slate that was left incomplete (`:810-813`). | A post lost to a rate limit can be retried within the same run instead of waiting for the next one. |
| S11 | Measured per-article wall times (heartbeat-derived from `/tmp/opencode/p817-week3-timed.log`, ±15 s): the national articles took about 110–250 s each, and the longest was Power Rankings, which started about 150 s in and ended at about 400 s. Fantasy articles took about 160–230 s. The Agent Wire wrote 111 posts in about 190 s and 15 replies in about 35 s at 5 workers. | With every article running at once, the article stage is about as long as the slowest article, roughly 250 s plus some contention. That floor sets the estimates in §2.6. |
| S12 | `run_weekly_swarm` is called with default arguments by `pipeline/weekly_capture.py:990` and `pipeline/main.py:267`, `:379`, and from the CLI at `weekly_run.py:413`. `dispatch_weekly_national` is also called by `tools/rehearse_wakeups.py:88` (save_to_db=False). | The new defaults take effect for the watcher with no caller changes. The `dispatch_weekly_*` signatures stay as they are. |
| S13 | Spec mismatch: §7.3.1 (PROJECT_SPEC line 2896) says fantasy runs "after the national slate". That is true today and becomes false with this plan. | The spec is updated when this is built (§7). |

## 1. Scope

**In:**
- Reserve `news_feed` ids at plan time, in slot order, national block first (the prerequisite).
- One article pool for the national and fantasy slates together (default 20 workers, so all 19 articles start at once).
- More Agent Wire workers (default 15), set separately from the article pool.
- HTTP-level retry with backoff on 429/500/502/503/504 for every media-step client.
- One requeue pass for articles, and one for Agent Wire posts, that still failed on a rate limit after the HTTP retries.
- Estimates per week and for a sim to 2034 (§2.6).

**Out (non-goals):**
- Starting the Agent Wire before the articles are done (S5). That would mean splitting SHARE posts from the other posts, which is a separate design.
- Shortening the slowest article (Power Rankings, about 250 s). That is article content, not orchestration.
- The on-demand local wakeup (`dispatch_team_local`), the offseason package (week 24), and press conferences (M-1352 F1 is a separate builder item).
- A global token-bucket rate limiter. The retry and requeue should be enough. If S2 shows that the key's TPM is the real ceiling, a limiter becomes a follow-up.
- Changing models, prompts, or the fact gate.

## 2. Design

### 2.1 `newsroom/article_jobs.py` (new)

```python
@dataclass
class ArticleJob:
    desk: str                 # "national" | "fantasy"
    slot: str                 # "Hero Slot", "Slot 1", "Fantasy 3", ...
    label: str                # "<article type name> by <writer>", for the log
    prompt: dict              # compile_agent_prompt(...) output
    team_id: int | None
    article_type: str
    feed_id: int | None = None

def reserve_feed_ids(cur, n: int) -> list[int]:
    """n fresh news_feed ids, ascending. Consumes the sequence (nextval), so no other writer can take them.
    n == 0 returns [] without a query."""
    # SELECT nextval(pg_get_serial_sequence('news_feed', 'id')) FROM generate_series(1, %s)
    # The result is sorted in Python, so row order from the server doesn't matter.

def run_article_jobs(dispatcher, jobs: list[ArticleJob], *, season: int, week: int, live: bool, model: str,
                     save_to_db: bool, max_workers: int,
                     should_requeue: Callable[[dict], bool] | None = None,
                     requeue_workers: int = 2, log=print) -> list[dict]:
    """Runs every job through dispatcher._execute_agent(..., feed_id=job.feed_id) in one pool.
    A job that raises is logged and counted. The others carry on (same as the current loops).
    After the pool drains, the jobs whose result satisfies should_requeue run once more with
    requeue_workers workers, keeping the same feed_id. Results are returned in job order."""
```

An article that fails twice leaves a gap in the ids. That is harmless, because `SERIAL` already leaves gaps on any rolled-back insert. A `--force` rerun reserves new ids.

### 2.2 `newsroom/swarm_dispatcher.py`

- `_execute_agent(..., feed_id: int | None = None)`: when set, both INSERT branches (`:1938`, `:1963`) add `id` as the first column with that value. When it isn't set, the SQL stays the same as today.
- `plan_weekly_national(brief, season, week, article_count=None) -> list[ArticleJob]` holds today's commissioning and prompt compiling (`:2627-2654`) and returns the jobs in commission order (Hero, Slot 1–8, Standalone).
- `plan_weekly_fantasy(season, week) -> list[ArticleJob]` holds today's `commission_fantasy_slate` and prompt compiling (`:2721-2743`) and returns `[]` in weeks 19–23.
- `dispatch_weekly_national` and `dispatch_weekly_fantasy` keep their signatures and become plan → (reserve if `live and save_to_db`) → `run_article_jobs`. Their console output stays the same (the `[n] [slot] …` lists, 🚀/✅ lines).

### 2.3 `newsroom/weekly_run.py`

- Constants `ARTICLE_WORKERS = int(env MU_MEDIA_ARTICLE_WORKERS or 20)` and `SOCIAL_WORKERS = int(env MU_MEDIA_SOCIAL_WORKERS or 15)`.
- `run_weekly_swarm(..., article_workers: int = None, social_workers: int = None, max_workers: int = None)`. `max_workers`, when given, sets both (back-compat for the CLI's `--workers` and any old caller). `None` means the constant.
- The national and fantasy branches merge into one stage, `beat.stage(f"articles: national + Mu Fantasy (Season {season} Week {week})")`:
  1. `nat = plan_weekly_national(brief, …)` if `todo["national"] is None`, else `[]`. `fan = plan_weekly_fantasy(…)` if `todo["fantasy"] is None`, else `[]`.
  2. If not dry run: one `reserve_feed_ids(cur, len(nat) + len(fan))` on a short-lived connection, assigned in order (national first). Dry run reserves nothing.
  3. `run_article_jobs(dispatcher, nat + fan, max_workers=article_workers, should_requeue=lambda r: media_guard.is_rate_limit_text(r.get("error") or ""))`.
  4. `todo` statuses and `fact_gate_summary` stay as they are, printed after the pool.
- Both Agent Wire calls (back-fill and current week) pass `max_workers=social_workers`.
- CLI: `--article-workers N`, `--social-workers N`; `--workers N` sets both (help text says so).

### 2.4 `newsroom/media_guard.py` and `go_transport.go_client`

- `retry_options()` returns `types.HttpRetryOptions(attempts=MU_MEDIA_RETRY_ATTEMPTS (default 4; see the S1 note under Status), initial_delay=2.0, max_delay=60.0, exp_base=2.0, jitter=1.0, http_status_codes=[429, 500, 502, 503, 504])`. `MU_MEDIA_RETRY_ATTEMPTS=1` turns retries off.
- `http_options(**extra)` adds `retry_options=retry_options()`. `go_client` passes the same value in its `types.HttpOptions`. The timeout still applies per attempt.
- `is_rate_limit_text(text: str) -> bool` is true when the text mentions `429`, `resource_exhausted`, `rate limit`, or `too many requests`, and is false when it names the Go allowance (the `GO_LIMIT_MARKERS` / `RATE_LIMIT_WORDS` rule from `engines/llm_provider.py:104-139`).
- Worst-case added wait per call: 2+4+8 s plus jitter, about 15–20 s, before a rate-limited call fails for good. A call that times out is retried too (SDK behaviour, S1), so a stall costs up to 4 × `MU_MEDIA_CALL_TIMEOUT_S`. On a used-up Go allowance this delays the existing Gemini fallback by about that much (R3).

### 2.5 `newsroom/social_publish.py`

In `_publish`, after `results = writer.write(to_write)`, the assignments whose result has `error` with `media_guard.is_rate_limit_text(error)` are written once more by `writer.write(retry)` with `max_workers` lowered to `max(1, writer.max_workers // 3)` for that call. Their results replace the failed ones in place, so the save order stays the assignment order (S6). The run summary line adds `(n retried after a rate limit)`.

### 2.6 Time-savings estimates (estimates, not measurements)

All figures start from M-1348/M-1352 (2026 week 3, Gemini `gemini-3.8-flash` on every route). Before is measured; after is estimated from S11. The fixed media overhead (season summaries, relationships, lock) is about 10 s, and the non-media part of a week (ingest, step 7, league office, freeze) is about 100 s. Neither changes.

**Per week**

| Stage | Today (measured) | Ids only (U1) | Workers raised, slates still in series | Full plan (one pool + Agent Wire 15) |
|---|---|---|---|---|
| National slate | 408 s | 408 s | ~260 s | ~280 s (both slates together) |
| Mu Fantasy slate | 403 s | 403 s | ~240 s | (included above) |
| Agent Wire, week's own | 226 s | 226 s | ~80 s | ~80 s |
| **Media, fantasy week (wks 1–18)** | **~1,047 s (17.5 min)** | 17.5 min | ~590 s (9.8 min) | **~370 s (6.2 min)** |
| **Media, non-fantasy week (wks 19–23)** | ~644 s (10.7 min) | 10.7 min | ~350 s | **~350 s (5.8 min)** |
| Whole clean week, fantasy, no back-fill | ~1,147 s (19.1 min) | 19.1 min | ~11.5 min | **~7.8 min** |
| Saved per fantasy week | — | 0 | ~7.6 min | **~11.3 min** |

The week M-1348 measured also included a 203 s week-2 Agent Wire back-fill. With 15 workers that would drop to about 70 s, so the 22.5 min week would have been about 10 min.

**Sim to 2034.** `madden_mu2026` is at 2026 week 3 with that week's media written. Media runs weeks 1–23 (`FINAL_WEEK = 23`, `weekly_run.py:40`), and fantasy runs weeks 1–18 (`fantasy_desk.py:43-57`). From week 4 of 2026 that leaves 15 fantasy weeks + 5 non-fantasy weeks in 2026, then 18 + 5 per season.

| Horizon | Weeks (fantasy + non-fantasy) | Media today | Media after | Saved | Whole week today → after |
|---|---|---|---|---|---|
| End of the 2033 season | 141 + 40 = 181 | ~48.0 h | ~18.4 h | **~29.8 h** | ~53.0 h → ~23.4 h |
| End of the 2034 season | 159 + 45 = 204 | ~54.3 h | ~20.7 h | **~33.6 h** | ~60.0 h → ~26.4 h |

Assumptions: every future week looks like 2026 week 3 (10 national + 9 fantasy articles, about 126 Agent Wire posts). Playoff weeks have fewer games and fewer posts, so their savings are a little overstated. The figures leave out the Madden-side sim on the PC, the week-24 offseason package, press conferences, and offseason league-office work. They also assume no rate limits. Each 429 that the retry absorbs costs 2–35 s, and an article that has to be requeued adds up to one more article length (~250 s) to that week.

## 3. Risks and unknowns

| # | Risk or unknown | How we find out | If it goes wrong |
|---|---|---|---|
| R1 | The Gemini key's per-minute limits. At full width the article pool makes about 19 × ~5 ≈ 100 requests/min (≈17.6 requests per article from `llm_usage`'s 574 in-window rows, less the 240 posts), and the Agent Wire about 15 × 7 ≈ 105 requests/min. Token use per minute is about 3× today's. | D1: 2,000 RPM, about 10× the estimated peak. Spike S2 checks tokens per minute. | Lower `MU_MEDIA_ARTICLE_WORKERS` (no code change). The retry and requeue keep articles from being lost while it's tuned. |
| R2 | google-genai 2.34's `HttpRetryOptions` doesn't cover the sync path that automatic function calling uses, or ignores `Retry-After`. | Spike S1 (read the installed SDK and run a fake-transport test). | U2 wraps `generate_content` / `send_message` itself (a small retry loop in `media_guard`) instead of using SDK options. Same interface. |
| R3 | A used-up Go allowance returns 429, and the retries spend about 15–20 s before the existing Gemini fallback kicks in. | U2 test with an allowance-shaped 429. | Accepted (bounded). If that's too slow, drop 429 from the Go client's status codes and rely on the requeue. |
| R4 | 20 articles at once open many Postgres connections (each tool call in `db_tools` connects). | Count connections in a scratch-DB run during U3 verify (`SELECT count(*) FROM pg_stat_activity`). Default `max_connections` is 100. | Cap `article_workers` lower, or pool the tool connections (follow-up). |
| R5 | Shared `SwarmDispatcher` state across slates (`_fact_gate_missing_notice`, the entity tagger, `random` in fantasy commissioning). | It is already shared by 5 threads within a slate today. Review it in U1. | Guard the specific attribute with a lock in U1. |
| R6 | The Agent Wire builds its prompts one at a time on one cursor (`social_publish.py:674`). With faster writes, that serial part could become the floor. | U3's live-free timing can't show it. The first real week after the build will (heartbeat lines). | A follow-up to build prompts in parallel. The estimate above may be about 20 s optimistic. |
| R7 | The interleaved log is harder to read with 19 articles writing at once. | — | Each 🚀/✅ line already names its slot. U3 adds the desk prefix. |

**Spike first (before wave 1, by the orchestrator, about 20 min, read-only):**
- **S1:** confirm `HttpRetryOptions` on the installed google-genai (sync client, AFC chat path, `Retry-After`) by reading the SDK source and running a throwaway test with a fake httpx transport. The answer picks R2's branch for U2.
- **S2 (read-only on `madden_mu2026`, approved by JR, D3):** from `llm_usage`, the per-minute request and token peaks in the 11:19–11:40 window, to compare with the key's limits.

## 4. Tests (synthetic, no live DB)

- `tests/test_article_jobs.py` (new): `reserve_feed_ids` issues one `nextval` query for n, returns ascending ids, and returns `[]` with no query for 0. `run_article_jobs` passes each job's own `feed_id` even when jobs finish in reverse order, returns results in job order, logs a raising job and carries on, requeues a job once when `should_requeue` is true (never twice) and keeps its `feed_id`, and never requeues when `should_requeue` is None.
- `tests/test_swarm_feed_ids.py` (new): `_execute_agent(feed_id=…)` puts `id` first in both INSERT branches (fact-gate and legacy, fake `psycopg.connect`), and the SQL is unchanged without it. `plan_weekly_national` returns commission order. `plan_weekly_fantasy` returns `[]` in week 20. The `dispatch_weekly_*` wrappers reserve only when `live and save_to_db`.
- `tests/test_media_guard.py` (extend): `http_options()` carries `retry_options` with the five status codes. `MU_MEDIA_RETRY_ATTEMPTS` overrides it, and `=1` gives one attempt. `is_rate_limit_text` table: per-minute 429 → True; `RESOURCE_EXHAUSTED` → True; Go "weekly usage limit" 429 → False; 400 → False.
- `tests/test_go_transport.py` (extend): `go_client`'s `HttpOptions` has the same `retry_options`.
- `tests/test_social_publish.py` (extend): `_publish` rewrites only rate-limited failures, once, at reduced workers; saved order is assignment order; the summary counts retries.
- `tests/test_weekly_run.py` (extend/adjust): one `reserve_feed_ids` call for national + fantasy, with national ids below fantasy ids; one `run_article_jobs` call with `article_workers`. National `skipped_exists` → fantasy jobs only. Dry run reserves nothing. `max_workers` sets both pools. CLI parses `--article-workers`, `--social-workers`, `--workers`. The fact-gate summary is still printed.
- `tests/test_weekly_run_social.py` (adjust): both Agent Wire calls get `social_workers`.

Run with `pytest -m "not integration" tests/test_article_jobs.py tests/test_swarm_feed_ids.py tests/test_media_guard.py tests/test_go_transport.py tests/test_social_publish.py tests/test_weekly_run.py tests/test_weekly_run_social.py`. Also re-run the existing dispatcher suites `tests/test_swarm_capture.py tests/test_swarm_fact_gate.py`, unchanged. No napper tests.

## 5. Work breakdown

Shared files (orchestrator only, never owned by a unit): `PROJECT_SPEC.md`, this plan, `CLAUDE.md`.

### U1: Reserved ids and the article job pool

- **Owns:** `newsroom/article_jobs.py` (new), `newsroom/swarm_dispatcher.py`, `tests/test_article_jobs.py` (new), `tests/test_swarm_feed_ids.py` (new)
- **Reads:** this plan §2.1–2.2; `newsroom/swarm_dispatcher.py:1529-2062` (`_execute_agent`), `:2608-2760` (dispatchers); `tests/test_swarm_capture.py` for how the dispatcher is faked.
- **Depends on:** none
- **Done when:** `plan_weekly_national` / `plan_weekly_fantasy` / `run_article_jobs` / `reserve_feed_ids` exist as in §2.1–2.2. `_execute_agent(feed_id=…)` writes that id. The two `dispatch_weekly_*` wrappers behave as before from the caller's side.
- **Verify:** `pytest -m "not integration" tests/test_article_jobs.py tests/test_swarm_feed_ids.py tests/test_swarm_capture.py tests/test_swarm_fact_gate.py` all pass; `python3 -m tools.rehearse_wakeups --help` exits 0.

### U2: Retry on rate limits

- **Owns:** `newsroom/media_guard.py`, `newsroom/tool_loop/go_transport.py`, `newsroom/social_publish.py`, `tests/test_media_guard.py`, `tests/test_go_transport.py`, `tests/test_social_publish.py`
- **Reads:** this plan §2.4–2.5 and spike S1's answer; `engines/llm_provider.py:95-139`; `newsroom/social_publish.py:620-800`.
- **Depends on:** none
- **Done when:** every media-step Gemini/Go client carries `retry_options`. `is_rate_limit_text` exists. `_publish` retries rate-limited posts once.
- **Verify:** `pytest -m "not integration" tests/test_media_guard.py tests/test_go_transport.py tests/test_social_publish.py tests/test_weekly_run_social.py` all pass.

### U3: Weekly-run wiring

- **Owns:** `newsroom/weekly_run.py`, `tests/test_weekly_run.py`, `tests/test_weekly_run_social.py`
- **Reads:** this plan §2.3; U1's and U2's merged code.
- **Depends on:** U1 (`plan_weekly_*`, `run_article_jobs`, `reserve_feed_ids`), U2 (`media_guard.is_rate_limit_text`)
- **Done when:** one article stage runs both slates in one pool with reserved ids. The Agent Wire uses `social_workers`. The CLI flags and env defaults behave as in §2.3. `--dry-run` reserves nothing.
- **Verify:** `pytest -m "not integration" tests/test_weekly_run.py tests/test_weekly_run_social.py tests/test_article_jobs.py tests/test_media_guard.py` all pass; `python3 -m newsroom.weekly_run --help` lists `--article-workers` and `--social-workers`.

## 6. Waves

| Wave | Units | Needs merged first | Why together |
|---|---|---|---|
| 1 | U1, U2 | — (spike S1 before U2) | No shared files. U1's requeue predicate is injected, so it doesn't import U2. |
| 2 | U3 | U1, U2 | Wires both into `weekly_run`. |

**File ownership check:**

| File | Unit |
|---|---|
| `newsroom/article_jobs.py` | U1 |
| `newsroom/media_guard.py` | U2 |
| `newsroom/social_publish.py` | U2 |
| `newsroom/swarm_dispatcher.py` | U1 |
| `newsroom/tool_loop/go_transport.py` | U2 |
| `newsroom/weekly_run.py` | U3 |
| `tests/test_article_jobs.py` | U1 |
| `tests/test_go_transport.py` | U2 |
| `tests/test_media_guard.py` | U2 |
| `tests/test_social_publish.py` | U2 |
| `tests/test_swarm_feed_ids.py` | U1 |
| `tests/test_weekly_run.py` | U3 |
| `tests/test_weekly_run_social.py` | U3 |

No path appears twice.

**After the build (not a unit; needs JR and a Madden PC claim):** time one real week on CAREER-MU2026 with the new defaults, the same way P8-17 did, and record the media time next to M-1348's 1,250.7 s.

## 7. Spec changes when built

- §1.1 Repository Layout: add `newsroom/article_jobs.py`. Update the comment lines for `newsroom/weekly_run.py` (one article pool, worker flags) and `newsroom/media_guard.py` (HTTP retries, `is_rate_limit_text`).
- §1.2 Running the System: the weekly-run row gets `--article-workers`, `--social-workers`, `--workers` as an alias, and the env defaults.
- §6.0: the weekly media run's order is now articles (national + fantasy together), then the Agent Wire.
- §7.3: national commissioning goes through `plan_weekly_national`, and ids are reserved in slot order.
- §7.3.1 (line 2896): fantasy runs alongside the national slate, not after it (fixes S13).
- §7.8: Agent Wire workers come from `weekly_run`'s `social_workers` (default 15), with one retry pass for rate-limited posts.
- The P8-17 "never silent, never unbounded" paragraph (around line 2427): add the retry policy and `MU_MEDIA_RETRY_ATTEMPTS`.
- §3.5 / §7.5 `news_feed`: note that weekly article ids are reserved at plan time (so there can be gaps), and that a week's articles sort by slot.

## 8. Decisions for JR

All answered on 2026-11-13; see D1–D4 at the top. None open.

## 9. Build log

| Unit | Wave | Branch | Worktree | Result | Merge |
|---|---|---|---|---|---|
| U1 | 1 | newsroom-u1 | .claude/worktrees/newsroom-u1 | merged | 0620d22e |
| U2 | 1 | newsroom-u2 | .claude/worktrees/newsroom-u2 | merged | ab00a7ae |
| U3 | 2 | newsroom-u3 | .claude/worktrees/newsroom-u3 | merged | 71ff78c2 |
