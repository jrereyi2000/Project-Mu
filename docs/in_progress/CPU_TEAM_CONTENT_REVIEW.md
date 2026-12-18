# CPU-Team Content Scope Review (T-13 context)

**Date:** 2026-12-17
**Session:** `t13-cpu-content-scope` (`deepseek-v4.1-flash`), HANDOFF M-5604 from `orchestrator-19` for JR's question: with the new capabilities since the last analysis, how much content makes sense to generate for CPU teams, including the 2026–2033 all-CPU run?
**Status:** research and recommendation only. **No content-generation code, config, schema, save or database state was changed.** Read-only analysis of docs, code, the git-ignored coordination plane and read-only PostgreSQL (`madden_mu2026`, `madden_2036`, `madden_test`). No PC/Madden/save/canonical-DB writes, no paid API, no live LLM calls.
**Addendum (2026-12-17, M-5636):** opinion-first follow-up — measured persona/account take coverage, separate cheap opinion/take generation vs article-derived takes, article-quality risks and blind-read test plan, cost/volume options and JR decisions — is in [`CPU_OPINION_FIRST_ADDENDUM.md`](CPU_OPINION_FIRST_ADDENDUM.md).
**Coordinate with:** `audit-cost-tradeoffs` (Codex, M-5603) — its report path `data/audit_reports/audit-cost-tradeoffs/REPORT.md` did not exist at the time of this review. This document covers the CPU-team content volume/editorial tradeoff only and links the wider cost-saving inventory there and in `docs/reference/TRADEOFF_REGISTER.md` (T-01, T-02, T-13, T-17, T-19, T-43, T-44).

---

## 1. Bottom line

1. **Today's newsroom is league-wide, not user-team-gated — with one large exception and two gaps.**
   - **League-wide and automatic for every CPU team:** the weekly national Editorial Matrix slate (10 articles), the Mu Fantasy slate (7–9 articles), the weekly Agent Wire slate (~80–130 posts), GM agents, CPU coach/player loops, scouting content, the annual deterministic Report Card and Compensatory Picks articles, stored awards/All-Pro/Super Bowl MVP, and rookie headshots (local ComfyUI).
   - **The large new per-team CPU channel: postgame press conferences.** Since V2.2 every completed game schedules both head coaches: **~30–32 pressers every week (~544 regular-season + ~26 postseason = ~570 per season)**. In the all-CPU years all 32 are `AGENT` and run automatically; in 2034+ only JR's team is `USER`/interactive, the other 31 still run automatically. Each full presser is a multi-call session (measured **46–56 LLM calls** for 7–9 questions; corpus shape ~12 questions), making pressers the largest CPU-team content volume and the largest call-count line in the weekly run.
   - **The two gaps:** (a) **local beat portfolios** (`LOCAL_POSTGAME_REPORT_CARD`, `LOCAL_MATCHUP_PRIMER`, `LOCAL_PLAYER_SPOTLIGHT`, `LOCAL_SEASON_PROGRESS_REPORT`) and **Agent Wire Local** posts are generated **only on demand** when a team page / Team Hub is viewed (or presser approve), not weekly for all teams; (b) **front-office inbox** is JR-only (user-team controlled personas), so it is completely empty in 2026–2033.
2. **In 2026–2033 all 32 teams are CPU** (active franchise registry `user_teams: []`). The current pipeline would run the **full** national + fantasy + Agent Wire + all-32-presser slate every week automatically, with **zero automatic local beat** unless pages are viewed. The old plan expected a **reduced background CPU slate** (V2 §7.2, V3 §3: JR reads 1–2 articles a season; ~2,500 articles and ~15,000 posts over 8 seasons at the 2036 pace; write in week order from freezes, at no paid API cost). Since that plan (Oct 30), **Colab was retired (Nov 13) and the paid Gemini API retired (Dec 16, D49)**, so its free-lane assumption is gone; the routes now are the OpenCode Go allowance, local Ollama/ComfyUI, and subscription agent tools, with no paid API and no silent fallback.
3. **Measured today** (read-only DBs): the 2036 archive has **320 articles** (181 national, 105 fantasy, 34 local beat on only 7 teams; CAR 26/17 local; 7 teams with zero team-tagged articles; 25/32 teams with any team-tagged article) and **1,876 posts** (1,777 national + 99 local; all 32 teams appear in posts; CAR 164). The fresh 2026 CPU fixture (`madden_mu2026`, `user_teams: []`, 2026 W2–4) has **51 articles** (27 national, 18 fantasy, 6 local on 2 teams), **367 posts** (352 national, 15 local), **96 press conferences over 3 weeks** (32/week; only 7 closed because of the historical Week-2/3 run failures), 5 leftover inbox threads (step skipped with no user team), 6 stalled CPU-to-CPU GM talks (12/12 turns LLM words), 32 scout directors, and 0 agent-loop decisions.
4. **Recommendation: Option B — Target / balanced CPU coverage** (Section 7):
   - keep the **hardware/history articles** (W19 All-Pro, W22 Awards, W24 Super Bowl package) and the full postseason/offseason edition;
   - run a **reduced regular-season national slate** (~5–6 articles/week instead of 10; **~147 articles/season** vs 232);
   - **suspend the weekly Mu Fantasy desk in 2026–2033** (saves **152 articles/season**, the largest clean cut — no human fantasy reader in the CPU years; resume in 2034);
   - keep **all CPU head-coach pressers** as the per-team CPU base (suggest a compact CPU-era profile if quota is tight);
   - run **Agent Wire at a reduced weekly mix (~50–65 posts/week, ~1,200–1,500/season)** that still gives every team a die-hard reaction, keeps picks/season calls and the memory chain alive, and trims routine replies/memes/comparisons;
   - keep **local beat on-demand for every team**, and add a **rotating CPU team of the week (1–2 teams/week)** for deeper local coverage over 8 seasons instead of auto-waking all 32 teams every week (which would be ~2,000+ extra articles/season and is not affordable);
   - keep GM/agent loops, scouting prose, annual deterministic articles and rookie headshots; keep **inbox and interactive pressers for JR's team only (2034+)**; keep **seasonal portraits post-2034 (D8)**, voice retired, article art not adopted.
   - **Rough list-cost** at GLM-5.3-Flash list prices: **~$75–100/season** (8 seasons ≈ **$600–800**) without rotating local beat, or **~$95–125/season** (8 seasons ≈ **$760–1,000**) with one rotating team/week (~$115–150 with two); **vs ~$165–195/season full parity** and **~$945–1,065/season if all 32 local portfolios auto-ran every week** (addends in §7). One season/month on Option B is near/over the GLM-5.3-Flash $60/month limit. Go's per-model limits are shares of **one weighted allowance** (`sum(list spend / model limit) <= 1`, with 20% five-hour and 50% weekly ceilings), so splitting across GLM-Flash + DeepSeek V4.1 Flash + Muse Spark **adds the fractions rather than creating a second allowance** (e.g. $30 GLM + $50 DeepSeek = 100%, leaving zero Muse; two months at $125/season GLM = $62.50/mo = 104.17% before other traffic); JR must pick pacing, model routing and trimming (local Ollama for short sites after quality tests) — never a paid fallback.
5. **JR decisions needed** are listed in Section 9 (options/pacing, fantasy off, presser scope, rotating local beat, model routing, T-13 voiced-media rule, weekly live vs freeze backfill).

---

## 2. What "CPU team" vs "user team" means in the code

- **Source of truth:** the active franchise registry entry's `user_teams` (`data/franchises.json`, `db/franchises.py`). **Empty list means no team is JR's — never all 32** (`engines/inbox/actors.py:44-56`, `newsroom/press_room.py:160-167,1802-1810`, `engines/front_office.py:50-67`, `engines/gm_trade_engine.py:561-568`). The active franchise `madden_mu2026` currently has **`user_teams: []`**.
- **Where `user_teams` actually gates something:**
  - **Press conferences:** `subject_controller` → `USER` for a registry user team, `AGENT` otherwise (`newsroom/press_room.py:1802-1810`). User pressers wait for JR through the API; AI pressers run in `press_room.run_week`. A user team's open presser **holds its beat wakeup** until CLOSED/DECLINED (`server/api.py:98-127`); CPU pressers never hold anything.
  - **Front-office inbox:** only registry user teams and personas JR explicitly controls (`controlled_personas`) are scanned; no user team → `step_inbox` logs "skipped: no user team" and writes nothing (`engines/inbox/scan.py:153-212`, `engines/inbox/actors.py:44-62`).
  - **GM/trade/owner authority:** deals with a user-controlled team stay **advisory PROPOSED** for JR; CPU-to-CPU deals go through `gm_talks` and can auto-approve (`engines/gm_trade_engine.py:2033-2035,2616-2757`). Player trade-request shopping skips user teams (`pipeline/weekly_engines.py:171-220`). CPU owners auto-order facility upgrades; user teams are excluded (`engines/report_card_run.py:177-192`, `engines/owner_policy.py:247-248`). GM/owner rollover skips user-controlled teams (`engines/gm_rollover.py:63-69`).
  - **CPU agent loops:** watcher promises and CPU coach/player cases apply to "every team not in the registry's `user_teams`" (`engines/agent_loops/watcher.py:4-5,249-316`); JR's coach never runs the loop.
- **Where `user_teams` does NOT gate content:** national weekly slate, Mu Fantasy slate, national Agent Wire, local beat wakeup (any team's page can trigger it), GM-to-GM talk words, scouting/draft content, annual Report Card/Comp Picks articles, rookie headshots. Those are league-wide; their only "CPU vs user" difference is demand (who opens pages, answers a presser, or controls a persona).

---

## 3. Inventory: content types, volumes, caps, gating and routes

Evidence keys: **[doc]** documented/spec, **[code]** current source, **[DB]** read-only query this session, **[derived]** arithmetic from the above.

### 3.1 Editorial / written articles

| Content type | Frequency / volume | CPU vs user gating | Caps / guards / route | Evidence |
|---|---|---|---|---|
| **Weekly national Editorial Matrix slate** (Hero, Slots 1–8, Standalone; record-breaker slots added dynamically) | 10/edition regular; 19/season weeks W1–19 ×10 + W20–23 ×9 + W24 offseason ×6 = **232/season** [derived]; occasional record-breaker extras | League-wide; targeted slots pick subjects across teams (3 matchup primers, Crisis Beat, eliminated/hot-seat/playoff autopsy). National run never wakes extra beat reporters. No user-team flag. | Writer = `glm-5.3-flash` on OpenCode Go (`newsroom/model_default.py`); ≤50 tool calls; 25–184k-token contexts; 20 article workers; every live ARTICLE goes through the **fact gate** (`deepseek-v4.1-flash`, 400k-char evidence window, one rewrite + recheck) and **T-13 deterministic groundedness** (`newsroom/groundedness.py`). | `newsroom/weekly_run.py:381-436`; `newsroom/swarm_dispatcher.py:2707-2770`; `docs/EDITORIAL_MATRIX.md`; `PROJECT_SPEC.md` §7.3 |
| **Mu Fantasy desk** | W1 7, W2 7, W3–14 9×12, W15 9, W16 8, W17 8, W18 5 = **152/season** (none W19–23) | League/player-wide; no team control. | Same writer default, fact gate and T-13; fantasy brief/tools. | `newsroom/fantasy_desk.py:73-120`; `newsroom/swarm_dispatcher.py:2673-2705` |
| **Offseason editorial package (W24)** | 6 articles as one package (within the national count above): Super Bowl recap, champ retrospective, runner-up postmortem, coaching carousel audit, FA signing grades, Round-1 draft recap | League-wide; anti-leakage cascade; all 32 teams appear in grades/carousel/draft | Same writer default/fact gate; strict cutoffs. | `PROJECT_SPEC.md` §7.10; `docs/EDITORIAL_MATRIX.md:120-185`; `newsroom/offseason_service.py` |
| **Local beat portfolio** (`LOCAL_POSTGAME_REPORT_CARD`, `LOCAL_MATCHUP_PRIMER`, `LOCAL_PLAYER_SPOTLIGHT`, `LOCAL_SEASON_PROGRESS_REPORT`) | Per team wakeup: **3–4 articles** (postgame if played last week, primer if plays this week, spotlight always, season progress from W6; types already covered skipped). **Not scheduled weekly.** If every one of 32 teams woke every week: ~2,000–2,300 articles/season [derived]. | **On-demand only**, any team: team news page / Team Hub view calls `maybe_start_team_wakeup` → `start_local_wakeup` → `dispatch_team_local`; also presser approve and direct API/CLI wakeup. No user-team check; user team's open presser holds the wakeup. | Same writer default/fact gate/T-13; 5 local workers; Agent Wire Local shares written after articles. | `newsroom/local_portfolio.py:1-39`; `newsroom/swarm_dispatcher.py:2812-2946`; `server/api.py:62-154,3429-3458,3515-3520`; `server/press_api.py:116-160` |
| **Annual deterministic articles** | **2/season**: NFLPA Team Report Card (all 32 team grades, one Standalone) and Compensatory Picks announcement; written at FREE_AGENCY wave 1 | All 32 teams; no user gating | **0 LLM calls** (deterministic SANDO voice from rows); failure only warns and never fails the league-office write | `pipeline/league_office.py:5181-5241`; `newsroom/report_card_article.py`; `newsroom/compensatory_picks_article.py` |
| **Stored pages / awards** | Power Rankings (weekly), All-Pro (W19), Awards winners (W22), Super Bowl MVP (W24), record book | All teams | Stored/derived from articles + engine data; W19/W22/W24 articles must run before `OFFSEASON_START` so `awards` exists for progression | `PROJECT_SPEC.md` §7.6, §7.6b–d; `docs/done/V3_STUDIO_PLAN.md:107-108` |
| **Custom commission** | User-initiated only (`Special Commission`, `Fantasy Spotlight`) | User/operator-triggered; not automatic | `glm-5.3-flash`; same fact gate | `newsroom/custom_commission.py`; `server/debug_api.py` |

### 3.2 Social / Agent Wire

| Content type | Frequency / volume | CPU vs user gating | Caps / guards / route | Evidence |
|---|---|---|---|---|
| **Agent Wire national weekly slate** | `mix_total` = clamp(80 + 4·tier-1 buzz + 6·tier-2 buzz + 3·trades + 2·one-score games + 5·playoff week, **80, 130**) per week (≈ **1,840–2,990/season**, ~2,400 typical over 23 publication weeks; archive 2036: 1,777 national + 99 local = **1,876 posts** across its active weeks). One die-hard `REACTION` per team that played; includes picks, season calls, injuries, moves, trades, team stories, previews, memes, comparisons, replies, shares, draft board, player statements, live moments, etc. | League-wide; all 32 teams get fan reactions/previews; no user-team flag. | One LLM call per post + one rewrite; `glm-5.3-flash` on Go (`SOCIAL_MODEL`/`social_desk.json`); 280 chars; ≤2 hashtags; money guard (only facts-packet dollars), rumor guard, fantasy suppression after W18, ratings/Madden ban; account weekly caps (pundit 3, fantasy 4, beat 2, fan 2, bandwagon 3, ex-player 3); 15 workers; dedup guards. | `newsroom/social_desk.py`; `newsroom/social_writer.py`; `newsroom/social_publish.py`; `newsroom/config/social_desk.json`; `PROJECT_SPEC.md` §7.8 |
| **Agent Wire Local** (per team wakeup) | Per wakeup ≈ **8–12 posts** [derived from code]: shares of each local article, beat reporters' notes (injury/move/beat), die-hard fan reactions/previews, 1–3 pundits by team popularity (>55 → 1, >70 → 3, at least 1 with a team storyline), the team's ex-player if any. Only teams whose pages were opened. | **On-demand only**, same wakeup trigger as local beat | Same model/guards; slot `Agent Wire Local`; no reply pass | `newsroom/social_desk.py:3524-3618`; `newsroom/social_publish.py:894-936` |

### 3.3 Press conferences (the large automatic CPU-team channel)

| | Detail |
|---|---|
| **Volume** | Every completed game schedules both head coaches: 32 per full regular week; a 272-game season × 2 coaches = **544 regular-season pressers** + ~26 postseason ≈ **570/season** [derived; 2026 DB: 32/week over 3 weeks = 96 scheduled]. Each is a full presser: opening, reporter hands/questions/follow-ups, coach picks/answers, closing, reporter judgments/memory/relationship events. |
| **Gating** | Every team is scheduled; `subject_controller` = `AGENT` for CPU teams, `USER` for a registry user team. All 32 CPU pressers in 2026–2033 run automatically after ingest (`watch_save` spawns `python3 -m newsroom.press_room run-week`); 31 AI + 1 user-interactive from 2034. A user presser waits on / is answered in the Game Center. |
| **Caps / safety** | `MAX_QUESTIONS = 25`; follow-ups in a row max 2; patience budget starts 14 (win +1, blowout loss −1, losing streak −1, hot seat −2, personality ±, clamped 6–20); opening ≤240 words, answer/closing ≤120, reporter turn ≤60; each turn one retry then drop/fallback; `press_facts.check_line` checks every number/name/event against the frozen game sheet; transcript-only head-coach quoting rule; off-record never repeated; `PRESS_WORKERS = 6`; `PRESS_LLM_TIMEOUT_S` 10 s (timeout falls back open, provider error marks FAILED); `PRESS_MODEL = glm-5.3-flash` on Go; FALLBACK telemetry. |
| **Measured cost / size** | Current compact prompt (`7eff7486`, Nov 29) projects the sheet from 133 KB to ~14 KB (`_prompt_sheet`). **Before** compaction, the 2026-11-14 closed pressers measured: 46 calls / 2.17M input tokens / 5,260 output for 20 turns; 56 calls / 2.75M input / 7,274 output for 16 turns; shorter RAN_OUT sessions 5–17 calls / 0.24–0.47M. The liveliness study extrapolated **1,660–1,940 coach calls/month** at 32 pressers/week × 12–14 coach turns, costing **~$1.7–2.0/month cached or $7.6–8.9 uncached on GLM-5.3-Flash** (coach turns only; reporter/pick/judgment calls add calls, with the compact sheet lower per call). Wall time ~8 s per parallel round × ~12 questions ≈ 1.5–2 min per presser; 32 pressers / 6 workers ≈ **9–15 min/week**, ~4–6 h/season [derived]. |
| **Evidence** | `newsroom/press_room.py:56,1186-1335,1709+`; `newsroom/press_agents.py`; `PROJECT_SPEC.md` §7.14; `docs/reference/AGENT_LIVELINESS_BRAINSTORM.md:406-420,567,637`; `madden_mu2026.press_conferences/press_turns`; commit `7eff7486`/`4daa1400`. |

### 3.4 Interactive / agent / front-office content

| Content type | Volume and gating | Model / caps / notes |
|---|---|---|
| **Front-office inbox** (`engines/inbox/`) | JR's controlled personas ↔ counterpart agents. **Only registry user teams + controlled personas.** Empty in 2026–2033 by design (`step_inbox` skips with no user team); from 2034 JR's team only. Counterpart words on model or template; appraisal/relationship events; promise reviews. | `glm-5.3-flash` (`INBOX_MODEL`); `MU_INBOX_LLM_BUDGET_S` 10 s shared deadline, one bounded retry; template fallback + `[fallback]` telemetry; thread caps; never changes engine outcomes. `engines/inbox/scan.py:1-15,153-212`; `engines/inbox/actors.py`; `engines/inbox/voice.py` |
| **GM agents / CPU-to-CPU trade talks** | 32 GM profiles. Weekly GM proposal pass (in-season) + offseason stages for all 32; deals with no user team go through `gm_talks` (short CPU↔CPU talk) and can auto-approve; leaks/rationales feed social/writers. `gm_negotiation` is JR↔GM only. 2026 DB: 6 CPU talks (all STALLED), 12/12 turns `message_source='LLM'`; 6 proposals, 6/6 `rationale_source='TEMPLATE'` (stalled by design in T-17). | `glm-5.3-flash` (`gm_llm.DEFAULT_MODEL`); `gm_persona` bios once per GM; `gm_rationale` for non-stalled deals; templates on failure/budget. `engines/gm_talks.py`; `engines/gm_rationale.py`; `engines/gm_personas.py`; `pipeline/weekly_engines.py:257-353` |
| **CPU agent loops** (coach chart/promises, player contract responses/leaks, watcher) | All CPU teams: coach close depth-chart calls/promises, player contract counters, public leaks → Agent Wire `PLAYER_STATEMENT` (max 3/week), promise reviews each tick. Feature switchboard **off by default**; active in the current acceptance DB (`protorunc-1`) but 0 decisions recorded through W4. | Policy always decides; **model only for seen/marquee cases, capped at `MARQUEE_PER_WEEK = 4` model calls per league week**; leaks max 1/player/season, 3/week; model text must pass `grounded()`; template fallback. `engines/agent_loops/base.py:32,374-410`; `engines/agent_loops/player.py:39-40`; `engines/agent_loops/watcher.py` |
| **Scouting & draft prose** | Up to `MAX_NOTES = 8` weekly scouting notes; consensus report editions rewrite the consensus top `LLM_TOP = 64` (2 sections each; 2026 DB: 389 `scout_reports`, 63 LLM / 326 TEMPLATE); per-team private boards and director rows are deterministic templates; 32 scout directors; all teams. | `glm-5.3-flash`; `validate_scout_text` rejects any number/school/team/height not on the fact sheet, ratings/Madden, banned claims; template on failure/no key. `engines/scouting_narrative.py:1-30`; `engines/scouting_reports.py:36,536-575`; `engines/scout_directors.py` |
| **Player statements / leaks** | Public leak decisions become Agent Wire `PLAYER_STATEMENT` posts (facts only; 3/week window cap). | Source is CPU player loop; social writer + guards. `PROJECT_SPEC.md` §7.8; `engines/agent_loops/player.py` |

### 3.5 Visual / audio / memory / other

| Content type | Volume and gating | Status / cost |
|---|---|---|
| **Rookie headshots** | Every preseason for all incoming rookies (~200–300/season; ~247 entrants/season per D7). Runs on a preseason/roster load (`step_rookie_headshots`) for **all teams**, CPU included. Local ComfyUI primary + rembg; saves WebP + DDS. | **Active, $0 cash**, GPU time; no paid API fallback. `pipeline/watch_save.py:1770-1775`; `pipeline/weekly_engines.py:830-841`; `headshots/rookie_headshots.py:1-190` |
| **Seasonal portraits** | Offline built; U6 sample run planned on one canonical 2026–2033 season. **D8 pins the portrait pipeline post-2034**; no automatic league-wide generation in 2026–2033 today. If activated: up to ~3,200 live players/season, carry-forward and low pass rates; local ComfyUI edit primary / Antigravity fallback, Codex subscription base tool. | Deferred post-2034; JR decisions N-3/N-8/N-9/Q5 pending. `docs/done/SEASONAL_PORTRAIT_PLAN.md:339,397-402`; `docs/reference/OPEN_DECISIONS.md` D8; Q-Comfy 2026-12-16 |
| **Voice / audio** | **None active.** Gemini TTS voice cast retired 2026-12-16 (D34/D49); local Kokoro is a future route only. No synthetic speech under any name today. | `PROJECT_SPEC.md` §7.16; T-13 open JR voiced-media call |
| **Article art / images** | **None active.** SDXL/FLUX.2-klein experiment not adopted; article pages use placeholders. | `TRADEOFF_REGISTER.md` T-19; `docs/reference/ARTICLE_ART_EXPERIMENT.md` |
| **Agent memory** | Every live article/tweet records the writer's takes (tweets as takes, articles one extra LLM call: `agent_memory`); agents with ≥3 new takes get a first-person season summary at the weekly run start (measured 40 summaries over 2026 W1–3); picks/season calls graded; press memories from attended pressers. | `glm-5.3-flash`; low thinking cap; 201 accounts (66 beat reporters across 32 teams, 81 die-hards, 20 bandwagon, national/pundit/ex-player/fantasy/meme accounts). `newsroom/agent_memory.py`; `PROJECT_SPEC.md` §7.7 |
| **Local embeddings / league memory** | Local Ollama `qwen3-embedding:0.6b` default, keyless, fails closed; search index only; no live re-index/model download yet. | `docs/OPEN_MODEL_RESEARCH.md` retirement note; `TRAINED_MODEL_OPPORTUNITIES.md` |
| **Mod pack / phone sim / UI** | User team's next-game mod pack; MuPhone separate subproject; Command Center APIs for JR. Not CPU-team media generation. | `PROJECT_SPEC.md` §1.1, §6.0b |

---

## 4. Measured volumes today (read-only Postgres)

### 4.1 `madden_2036` — old universe archive (2035–2036; pre-press, pre-inbox, pre-GM talks)

| Metric | 2036 season | Notes |
|---|---:|---|
| Articles total | **320** | 181 national, 105 fantasy, 34 local beat |
| Local beat teams | **7 of 32** | CAR 26 articles (17 local), then IND 7, PIT 7, CIN 6, …; **7 teams had 0 team-tagged articles**; only 25/32 teams had any team-tagged article |
| Posts total | **1,876** | 1,777 `Agent Wire` + 99 `Agent Wire Local`; 255 replies; all 32 teams appear (CAR 164, others 20–49) |
| Takes | 3,362 over 2035–2036 | Agent memory entries |
| LLM usage log | newsroom 5,402 calls / 244M in / 1.6M out; agent_wire 1,113; agent_memory 543; scouting_notes 135; gm_persona 33; gm_rationale 28; extract 7,512 (retired) | historical Gemini 3.8 Flash + embeddings; no press/inbox tables in this archive |

### 4.2 `madden_mu2026` — fresh 2026 CPU fixture (registry `user_teams: []`, `league_state` 2026 W4)

| Metric | Value | Notes |
|---|---:|---|
| Articles | **51** over W2–4 | 27 national, 18 fantasy, **6 local beat** (W2 only, teams 5 and 20: 3 each); W3 19 articles, W4 18 |
| Agent Wire | **367** | 352 national (114/126/112 per week) + 15 local (W2 wakeups); replies 14/15/12 per week |
| Press conferences | **96** over W1–3 | 32/week scheduled; 7 CLOSED, 2 FAILED weeks (30 + 29 — the historical W2/W3 run failures); 53 press turns; 244 attendees; measured full pressers 46–56 calls |
| Inbox | 5 threads / 7 messages | leftover from an earlier user-team test; `step_inbox` skips with empty `user_teams` |
| GM | 32 profiles; 6 CPU talks (all STALLED); 12/12 turns LLM words; 6 proposals, 6/6 rationale TEMPLATE | all-CPU market active |
| Agent loops | **0** decisions | feature modes active (`protorunc-1`) in this fixture; off by default in a fresh switchboard |
| Scouting | 32 scout directors; 389 scout reports (63 LLM / 326 TEMPLATE); 128 scout_report + 16 scouting_notes calls | all-team data, consensus prose only |
| Fact gate | 51/51 articles have `fact_gate_status` | groundedness gate live on every article |

The active DB's W1–3 history is not a full normal week (the historical Go-quota failures explain the FAILED pressers); use it for shape/ratios, not as a normal weekly total.

---

## 5. What changed since the last analysis (and why the old budget assumptions no longer hold)

The last CPU-era media analysis was **V2_MASTER_PLAN §7.2 (2026-10-30)** and **V3_STUDIO_PLAN §3/§5**:
- Media for 2026–2033 is a V3 job, not a prerequisite for the simulation; coverage can be written in week order during or after the run from weekly freezes; every writer must still reach 2034 with seven years of memories; JR expects to read 1–2 articles a season; a **reduced background slate** is expected.
- Volume framing: 2036 pace 320 articles + 1,876 posts per season → **~2,500 articles and ~15,000 posts over 8 seasons**, ~4 months at two seasons/month.
- "**No paid API spend for CPU years by default**; route to the Colab batch or the local GPU queue"; Colab was then the assumed free lane.

**What changed since (all after that analysis):**
1. **The free-lane assumptions are gone.** Colab was retired 2026-11-13 (project spec §1); the paid Gemini Developer API was retired 2026-12-16 (D49), along with its fallback (T-02). Routes are now **OpenCode Go allowance** (text/tool loops/short calls), **local Ollama** (explicit, keyless), **local ComfyUI** (images), and **Codex/Antigravity subscriptions** (agent harnesses and the portrait base/edit tools — not general runtime pipeline APIs). No silent paid fallback: a spent Go allowance raises or degrades to the site's template.
2. **Go routing now exists and is cheap per token, but its per-model monthly limits are shares of one weighted allowance.** All text sites default to `glm-5.3-flash` on Go (D3, T-01); the fact gate uses `deepseek-v4.1-flash` on Go; Muse Spark 1.3 Contributor is a Go option (trains on request data; JR accepted for its contract); local Ollama is explicit. OpenCode Go documents **one shared allowance**: each model's list-priced spend is divided by that model's monthly limit and the fractions are summed (`sum(list spend / model limit) <= 1`), with 20% five-hour and 50% weekly ceilings ([Go usage limits](https://opencode.ai/docs/console/go/#usage-limits)). The per-model limits (2026-11-12, not re-probed) are **not additive budgets**: GLM-5.3-Flash $60/mo (5h 20% = $12, weekly 50% = $30), DeepSeek V4.1 Flash $100/mo, Muse Spark $60/mo. For example, $30 GLM-Flash (50%) + $50 DeepSeek (50%) consumes 100% and leaves zero Muse; two months/season at $125 GLM-Flash = $62.50/mo = 104.17% before fact gate or existing traffic. List cost for ~80 articles/month on GLM-5.3-Flash ≈ **$29.49/mo ≈ $0.37/article**; short sites (tweets/memory/GM) are far cheaper per call than the article tool loop (`data/usage/go_allowance.jsonl` actual Nov 2026: 1,602 GLM calls, 16.8M input of which 9.57M cached, 910k output, **$1.83 list**; that was not a full weekly run). The ledger shows actual usage, not full-season pace.
3. **New content systems were built after the plan:** structured personas (201 accounts / 37 archetypes in DB, 40 in config), Agent Wire voice/picks/season calls/relationships, GM agents + CPU-to-CPU talks, CPU agent loops (coach/player/watcher, capped at 4 model cases/week), **postgame press conferences for every head coach** (the big per-team CPU volume and call count), front-office inbox (user-only), Report Card + Comp Picks annual deterministic articles, seasonal portraits offline, local embeddings, weekly freezes for point-in-time backfill, and **T-13 deterministic groundedness** (quote provenance, identity, records) layered on the article fact gate.
4. **Quality/grounding constraints are stronger.** Every article is gated; head coaches can only be quoted from press transcripts; named non-coach invented quotes are allowed prose texture but tagged `voiced_safe: false`; the voiced-media rule is still an open JR call. Any expansion of CPU coverage must run through the same gate, not bypass it.
5. **New quality research is available but not built:** tweet realism plan (Wave 1–4) is proposed, not implemented; the voice/prompt pass on Go is still owed (T-01). Local-model quality for newsroom/Agent Wire has not been benchmarked on current models (only old short probes); local 16 GB GPU cannot run article tool loops; ComfyUI can generate images at $0 cash.

**Implication:** the old "free Colab backfill" budget is dead. The CPU years are now limited by **(a) the shared weighted Go allowance (per-model monthly limits, 20% five-hour and 50% weekly ceilings) and (b) wall-clock media time next to the simulation**, not by cash (no paid API). The decision is therefore **how much of the full live newsroom to run during 2026–2033, and which model routing/pacing fits it** — exactly the tradeoff JR flagged.

---

## 6. Cost / volume estimate basis

All dollar figures are **list-cost estimates** (what counts against a Go model allowance), not cash, and are rounded ranges. The basis:
- **Article:** ~$0.37/article on GLM-5.3-Flash (`MODEL_ROUTING_EVALUATION.md` §5: $29.49/mo for ~80 articles/mo, 73M uncached + 456M cached input + ~9.7M output+thinking); plus a small fact-gate cost on DeepSeek (~$0.006/article per spec §7.3, historical estimate). Cache hits vary by run.
- **Presser:** measured pre-compact 2.16–2.75M input tokens for full sessions; compact sheet (~14 KB vs 133 KB) since 2026-11-29 lowers the base prompt but transcript grows. The liveliness study's 32-pressers/week coach-turn extrapolation is $1.7–2.0/mo cached / $7.6–8.9 uncached on GLM-Flash; reporter/pick/judgment calls add to that. Use **~$15–40/season** as a placeholder range for all ~570 pressers (and note it may be lower with compaction/cache; not re-measured after compaction).
- **Agent Wire post:** ~1.5–2.5k input, ~60–100 output tokens, one rewrite sometimes → ~$0.0003/post list on GLM-5.3-Flash; even 2,500 posts/season is only a few dollars. (The old Gemini $26/mo quote included thinking tokens; GLM-5.3-Flash is much cheaper on these short prompts.)
- **Memory / GM / scouting / loop short calls:** a few dollars per season; templates/fallback reduce it.
- **Annual deterministic articles, stored pages, rookie headshots (ComfyUI):** ~$0 list cash.
- **Wall time:** live Go retime of a full 19-article + Agent Wire week was 673 s (~11 min) (`TRAINED_MODEL_OPPORTUNITIES.md` §2.2); pressers add ~9–15 min/week at 6 workers; local wakeups add ~1–3 min each. Season media wall ~5–8 h across 24 editions.

---

## 7. Options for CPU-team content (2026–2033)

**Assumptions for every option:** no paid API; every article runs the writer tool loop + fact gate + T-13 groundedness; every CPU presser keeps the transcript-only quote rule and `press_facts` checker; every Agent Wire post keeps the facts/money/rumor/ratings guards; posts/articles in publication-week order with memory updates; the three hardware-setting articles (W19 All-Pro, W22 Awards, W24 Super Bowl recap) always run before `OFFSEASON_START`; rookie headshots stay on; inbox stays JR-only.

### Option A — Minimum / memory-only

| Channel | What runs in 2026–2033 | Volume/season | Rough list cost/season |
|---|---|---|---:|
| National articles | Hardware 3 (W19 All-Pro, W22 Awards, W24 Super Bowl recap) + ~5 feature/recap pieces (1–2 JR reads + quarterly features) | **~8** | ~$3 |
| Mu Fantasy | **None** | 0 | $0 |
| Special/playoff/offseason | Only the hardware 3 (or the 6-piece offseason package optionally) | included above | — |
| Agent Wire | Memory skeleton: 1 die-hard reaction per team that played (~30/wk) + picks/season calls on their weeks (~10–16/wk) + a few season calls; **~45–55 posts/wk** | **~1,000–1,250** | ~$0.5–1 |
| Local beat | **On-demand only** (unchanged; no automatic wakeups) | 0 auto (user-triggered only) | $0 |
| Press conferences | **None** in regular season (or postseason only ~26 pressers) | 0–26 | $0–2 |
| GM/loops/scouting | Policy decisions for all CPU teams; template words; **marquee cap 4/wk** or 0; consensus scouting templates (no LLM rewrite) | short calls | ~$1–3 |
| Annual deterministic articles / pages | Keep (Report Card, Comp Picks, stored awards etc.) | 2 | $0 |
| Rookie headshots | Keep (local ComfyUI) | ~250 | $0 |
| **Kicker** | Every team still gets a weekly social reaction; every writer/fan has a memory path; hardware/awards/progression is safe; JR still gets 1–2 read-worthy pieces a season | ~8 articles + ~1,100 posts + ~0–26 pressers + 2 deterministic | **~$5–10/season (~$40–80 over 8 seasons)** |

**Tradeoff:** almost no team-specific local coverage, no coach transcripts (so beat/national articles cannot quote coaches in the CPU years unless a presser is requested on demand), and the CPU years feel thin; but it fits any allowance even at two seasons/month and keeps memory alive. Good fallback if JR wants to spend Go allowance on 2034+ instead.

### Option B — Target / balanced CPU coverage (**recommended**)

| Channel | What runs in 2026–2033 | Volume/season | Rough list cost/season |
|---|---|---|---:|
| National weekly | **Reduced regular-season slate (~5–6/wk):** Hero `MACRO_SLATE_RECAP`, Slot 1 `SLATE_LOOKAHEAD_PREDICTIONS`, 1 rotating Feature-pool piece (deep profile/progress/state-of-union/audit/columnist), 1 targeted Primer/Crisis Beat, Standalone `POWER_RANKINGS`; **full 10-slot W1**; **full postseason matrix W19–W23** (includes W19 All-Pro, W22 Awards, W23 Super Bowl) and **full W24 offseason 6**; record-breaker extras | **~147** (vs 232 full) | ~$55 |
| Mu Fantasy | **Suspend weekly desk** in 2026–2033 (no human fantasy reader; data/projections still generated); resume in 2034 | **0** (vs 152) | $0 |
| Agent Wire | Reduced weekly mix **~50–65 posts/wk (~1,200–1,500/season):** keep one die-hard `REACTION` per team that played, `PICKS` + `SEASON_CALL`, `TEAM_STORY`, top performances/bad games, injuries/moves/trades, some pundit/ex-player/comparison; trim routine `MEME`/`PREVIEW`/`REPLY` bloat | **~1,200–1,500** | ~$1–3 |
| Local beat | **On-demand wakeup for any team (unchanged)** + **rotating CPU team of the week: 1 team/week** (or 2 if budget allows), auto portfolio (~3–4 articles + ~8–10 local posts); every team gets a deeper local week ~1×/season over 8 seasons | **~55–65** (1 team/wk) or ~110–125 (2/wk) | ~$20–25 (1/wk) / ~$40–50 (2/wk) |
| Press conferences | **All ~570 CPU pressers/season** (every coach, every game) as the per-team CPU base and quote source; **compact CPU-era profile** optional: cap patience/questions to ~6–8 answers on non-marquee games, full for playoffs/rivalry/primetime | **~570** | ~$15–40 |
| GM/loops/scouting | Policy decisions for all teams; CPU-to-CPU talks with LLM/template words; marquee 4/wk; weekly scouting notes up to 8; consensus top-64 report rewrites; keep director boards | short calls | ~$3–8 |
| Annual deterministic / pages / headshots | Keep (Report Card + Comp Picks + stored awards/pages; ~250 rookie headshots ComfyUI) | 2 + pages + ~250 | $0 |
| Inbox | Off (2026–2033); JR's team only from 2034 | 0 | $0 |
| **Totals** | ~147 national + ~60 local + ~1,350 posts + ~570 pressers + 2 deterministic + ~250 headshots | **~210 articles, ~1,350 posts, ~570 pressers** | **~$95–125/season (~$760–1,000 over 8 seasons) with 1 rotating team/wk; ~$75–100 without rotation** |

**Why B:** it preserves what the CPU years exist for — a populated, grounded history, writer memory, awards/progression, every team visible in league coverage — while cutting the two biggest unread costs (half the routine national slate, all 152 fantasy articles) and avoiding the 32-team local-beat blowup. Pressers are kept because they are the only automatic per-team CPU content and the only source of grounded head-coach quotes; if the weekly Go window is tight, the compact-profile knob is the first thing to tighten, then the rotating local team. **Pacing/routing:** at one season/month, B is ~$95–125/mo list, above the GLM-5.3-Flash $60 limit; Go's per-model limits are not additive — the allowance is `sum(list spend / model limit) <= 1` (20% five-hour, 50% weekly ceilings) — so splitting sites across GLM-Flash, DeepSeek V4.1 Flash and Muse Spark only changes each dollar's weighted share, not the budget (e.g. $30 GLM + $50 DeepSeek = 100%, leaving zero Muse), and the fact gate plus existing traffic count in the same sum. Options: route to models with a lower list-price-to-limit ratio (e.g. DeepSeek off-peak, or local Ollama for short sites after quality tests), slow to ~2 months/season (~$48–63/mo = 79–104% of the GLM-Flash $60 limit before fact gate/other traffic; fits only at the low end), or trim to B-lite (no rotating local beat, compact pressers, ~100 national → ~$75–100/season).

### Option C — Full parity (and stress case C+)

| Channel | What runs | Volume/season | Rough list cost/season |
|---|---|---|---:|
| National + Fantasy | Full 10-slot national + full Mu Fantasy + W24 package | **232 national + 152 fantasy = 384 articles** | ~$142 |
| Agent Wire | Full weekly mix 80–130 posts + replies | **~1,840–2,990** | ~$1–3 |
| Press conferences | All ~570 full pressers | ~570 | ~$15–40 |
| Local beat | On-demand only (unchanged) | user-triggered | $0 |
| GM/loops/scouting + deterministic + headshots | Keep | short calls + 2 + ~250 | ~$5–10 |
| **C total** | Full live newsroom every CPU week | **~384 articles, ~2,400 posts, ~570 pressers** | **~$165–195/season (~$1,320–1,560 over 8 seasons)** |
| **C+ stress: auto-wake local beat for all 32 teams every week** | adds ~2,000–2,300 local articles + ~5,000–7,000 local posts/season | +2,100 articles, +5,500 posts | **+$780–870/season → ~$945–1,065/season total (~$7,560–8,520 over 8 seasons)** |

At one season/month C is ~$165–195/mo list on GLM-5.3-Flash — **2.75–3.25× that model's $60 share** (and C+ ~$945–1,065/mo ≈ **15.8–17.8×**) before the fact gate; at two seasons/month (V3's old pacing) double that. At these list prices C does not fit the Go $10 allowance as a single GLM-5.3-Flash, DeepSeek or Muse Spark workload at 1 season/month (GLM-5.3-Flash $170.93/$60 = 285%; DeepSeek off-peak $111.89/$100 = 112%; Muse Spark $63.72/$60 = 106%), and the per-model limits are shares of **one weighted allowance** rather than additive buckets, so spreading across GLM-Flash ($60), DeepSeek ($100) and Muse Spark ($60) does not create a $220/mo budget — every model's fraction adds (`sum(list spend / model limit) <= 1`), and routing to a higher-limit model brings its own list price and limit share. Muse Ember is a capacity caveat rather than a categorical exclusion: its C list cost is $57.45/$60 = 95.8% before the fact gate, and with the DeepSeek fact gate it is 98.75% at the 3% gate endpoint (fits over 5 five-hour windows across at least 2 weekly periods) and 103.75% at the 8% gate endpoint (exceeds 100%, needs a 6th five-hour window and another monthly period) before any other traffic; whether its writing quality is approved is separate from whether the mathematical allowance has room. C+ is effectively impossible automatically on the current allowance for those writers and would add thousands of unread local articles (390+ hour of model work). **Recommendation: do not run C/C+ automatically during 2026–2033**; revisit a full CPU season as a special JR-approved backfill or after 2034 when there is a user team and a reason to read more.

### Quick comparison

| | National articles | Fantasy | Agent Wire | Pressers | Local beat | Cost/season (list) | 8-season list |
|---|---:|---:|---:|---:|---:|---:|---:|
| A Minimum | ~8 | 0 | ~1,000–1,250 | 0–26 | on-demand | ~$5–10 | ~$40–80 |
| **B Target** | **~147** | **0** | **~1,200–1,500** | **~570** | on-demand + 1 rotating/wk (~60) | **~$95–125** | **~$760–1,000** |
| C Full parity | 232 | 152 | ~2,400 | ~570 | on-demand | ~$165–195 | ~$1,320–1,560 |
| C+ Full + all-32 local | 232 + ~2,100 local | 152 | ~2,400 + ~5,500 | ~570 | auto all 32/week | ~$945–1,065 | ~$7,560–8,520 |

Totals: C = 232 national + 152 fantasy = 384 articles; C+ adds ~2,100 local articles (~2,484 total), and its $945–1,065/season = C's $165–195 + the ~$780–870 local add-on (×8 = $7,560–8,520).

---

## 8. Groundedness, editorial and voiced-media rules for CPU content

These rules apply to every option; they are not optional for CPU teams:

1. **Article fact gate + T-13 deterministic groundedness** (`newsroom/fact_gate.py`, `newsroom/groundedness.py`, `docs/reference/T13_GROUNDEDNESS_AUDIT.md`): every live article is checked; one rewrite + re-check; fail-open outages. Canonical scores/stats/records/standings/awards/draft facts/identities/chronology never invented or contradicted; creative texture (scenes, anonymous colour, invented non-coach named quotes) is allowed in prose but tagged with provenance.
2. **Head-coach quotes are transcript-only** everywhere (national and beat; hard deterministic CONTRADICTED when not verbatim in that coach's presser transcript in the writer's evidence). This makes the **CPU presser transcripts the grounding asset** that lets CPU beat/national coverage quote coaches at all; dropping pressers in Option A removes grounded coach quotes except on demand.
3. **CPU-team pressers:** transcript-only quotes, `press_facts.check_line` on every number/name/event, off-record never repeated (D30), declined pressers quote nothing; coach/player names and roles come from the DB, never real-world guesses.
4. **Agent Wire:** facts packets, money guard, rumor guard (never a done deal; no figure), ratings/Madden ban, fantasy suppression after W18, one rewrite, 280-char cap. The T-13 deterministic quote/identity/record layer runs on ARTICLE fact-gate payloads, not on tweets today [code observation]; if CPU-team tweets ever quote a named coach or player beyond the facts packet, applying the same provenance/identity check to social is a small follow-up (flagged, not implemented).
5. **Voiced media / synthetic speech:** no active voice path (Gemini TTS retired; local Kokoro future). T-13's open JR question: for any synthetic speech under a real person's name, recommended **(a) evidence-backed/transcript only** (`quote_manifest().safe`); invented named quotes stay prose-only and are never voiced under a real name; anonymous invented texture stays prose-only; option (b) would allow invented named quotes with a synthetic label. CPU coaches are fictional people but are treated as real named people under the rule. No voiced CPU content should be generated until JR rules and a local route is approved.
6. **Portraits/visual identity:** rookie headshots (ComfyUI/rembg) are active and free-cash; seasonal portrait aging/edit passes are pinned post-2034 (D8) and still have open design/quality gates (N-3/N-8/N-9/Q5, local ComfyUI edit-quality spike). Do not start a league-wide portrait run in the 2026–2033 automatic pipeline; the agreed U6 sample is one canonical 2026–2033 season only when JR authorizes it.
7. **Caps that are also editorial quality rules:** presser patience/closing, opening 240/answer 120 words, reporter 60; Agent Wire account caps; article type structure directives; slot targeting so no team is over-used in targeted slots in a week; record-book/season-line reconciliation (D2); awards before progression.

---

## 9. User-team exclusives (2034+) and what stays out of CPU years

- **Interactive press conference:** JR's head coach is `USER`: pre-drafted hands, JR picks/answers/types, pause/decline, holds the team's beat wakeup until closed/declined. CPU teams get AI pressers only.
- **Front-office inbox:** threads only for user-team personas JR controls (`controlled_personas`), with counterpart GM/coach/player agents; empty in 2026–2033.
- **Transactions/authority:** deals involving JR's team stay advisory PROPOSED for approval; CPU-to-CPU deals auto-resolve. Player trade requests for JR's team show inbox cards rather than automatic shopping. Owner policy/auto facility upgrades apply to CPU teams only; JR's team is JR's.
- **Command Center / custom commission / mod pack:** user-triggered; not simulated for CPU teams.
- **Local beat wakeup:** available for any team on view; the user team's presser can delay it, CPU teams' cannot. Keep it available for CPU teams (useful when JR browses the archive); do not auto-wake all 32.
- **In 2026–2033, none of the user-team exclusives have a recipient**; simulating inbox threads or interactive pressers for CPU teams would buy nothing and is not recommended. The CPU years should spend the allowance on league-wide/history/memory content and per-team pressers instead.

---

## 10. Recommendation and JR decisions

**Recommend Option B (Target / balanced CPU coverage)** for the 2026–2033 run, with these defaults:
- reduced regular-season national slate (~5–6/wk) + full W1, W19–W23 and W24 offseason package; hardware articles always before `OFFSEASON_START`;
- Mu Fantasy suspended during 2026–2033, resumed in 2034;
- Agent Wire reduced to ~50–65 posts/week but every team gets a weekly reaction and picks/season calls keep memories alive;
- all ~570 CPU pressers kept (start with a compact CPU-era profile: cap non-marquee pressers at ~6–8 answers; keep full for playoffs/rivalry/primetime);
- on-demand local beat for all 32 teams + 1 rotating CPU team of the week (2 if budget allows);
- keep GM agents/CPU talks, agent loops (marquee 4/wk), scouting prose budget, annual deterministic articles/pages, rookie headshots;
- keep T-13/fact gate on everything; keep inbox/interactive pressers/Command Center for JR's 2034+ team; keep voices/seasons portraits/article art deferred (portraits post-2034; no voice until JR rules);
- pick pacing/routing to fit the shared Go allowance: one season/month needs routing to lower price-to-limit models or further trimming; ~2 months/season is ~$48–63/mo = 79–104% of the GLM-5.3-Flash $60 limit before fact gate/other traffic (fits only at the low end; the gate and existing traffic add in the same weighted sum); no paid fallback ever.

**Decisions for JR:**
1. **D-CPU-1 — Option A, B (recommended) or C for 2026–2033**, and the **pacing** of the eight seasons (e.g., one season/month vs two months/season vs backfill) — pacing drives monthly Go usage against one weighted allowance (`sum(list spend / model limit) <= 1`; the $60/$100/$60 figures are model limits, not additive budgets; 20% five-hour and 50% weekly ceilings).
2. **D-CPU-2 — Mu Fantasy during 2026–2033:** suspend (recommended; removes 152 articles/season) or keep (≈$55/season list).
3. **D-CPU-3 — CPU pressers:** keep all ~570 full; keep all with a compact 6–8-question CPU profile (recommended if quota tight); or trim to selected games/postseason. Note: dropping them removes the only automatic per-team CPU content and grounded coach quotes.
4. **D-CPU-4 — Local beat for CPU teams:** on-demand only; on-demand + rotating 1–2 teams/week (recommended); or auto-wake all 32 (not recommended: +$780–870/season over C = ~$945–1,065/season total; ~$7,560–8,520 over 8 seasons).
5. **D-CPU-5 — Model routing/allowance split:** stay GLM-5.3-Flash only and trim to fit $60/mo; or route short sites/some articles to DeepSeek V4.1 Flash ($100) / Muse Spark ($60, trains on request data) / local Ollama after a quality test (routing changes each dollar's weighted share, not a second allowance: `sum(list spend / model limit) <= 1`); no paid API. Also whether to fund the owed T-01 quality read before the 2026 CPU start.
6. **D-CPU-6 — T-13 voiced-media rule** (option (a) evidence-backed/transcript only recommended; no voiced CPU content until local voice is approved) and confirm **portraits/art stay post-2034** (D8), with the seasonal-portrait U6 sample season still a separate JR authorization.
7. **D-CPU-7 — Weekly live vs freeze backfill:** run the reduced slate live each week during 2026–2033 (recommended: remembers in publication order, simplest, P9-01 currently expects media in the weekly loop) or write CPU-year media later from the frozen dossiers (`pipeline.weekly_freeze restore-scratch`), which spreads Go usage over more months.
8. **D-CPU-8 — Grounding on social/interview-style CPU content (optional follow-up):** if CPU-team quotes/statements are expanded beyond the current facts packets, extend the T-13 quote/identity/record checks to Agent Wire / GM-talk outputs rather than relying on prompt rules alone (not built now).

**Implementation note (not done here):** a follow-up builder/plan would add a CPU-era media profile (probably a config/env switch and small gating in `newsroom/weekly_run.py`, `newsroom/fantasy_desk.py`, `newsroom/social_desk.py`, `newsroom/local_portfolio.py` + a rotation hook, `newsroom/press_room.py` compact patience cap) with tests, keeping the same guards/fact gate/no-paid-API policy. No code or config was changed in this session.

---

## 11. Evidence index (files and read-only queries)

- **Spec/plans:** `PROJECT_SPEC.md` §1 (fresh start / V3), §6.0b (ingest steps and press spawn), §7.2–§7.16 (newsroom, local beat, editorial matrix, fact gate/T-13, memory, Agent Wire, offseason, personas, press room, annual articles); `docs/EDITORIAL_MATRIX.md`; `docs/done/V2_MASTER_PLAN.md` §7.2 (lines 391-408); `docs/done/V3_STUDIO_PLAN.md` §3 "Background coverage for the 2026–2033 CPU era" (lines 98-108) and §5; `docs/done/PRESS_CONFERENCE_PLAN.md`; `docs/done/FRONT_OFFICE_INBOX_PLAN.md`; `docs/done/seasonal` → `docs/done/SEASONAL_PORTRAIT_PLAN.md`; `docs/done/TRADE_NEGOTIATIONS_PLAN.md`; `docs/reference/TRADEOFF_REGISTER.md` T-01/T-02/T-13/T-17/T-19/T-43/T-44; `docs/reference/OPEN_DECISIONS.md` D3, D6/D8, D49, D50, Q-Comfy; `docs/reference/MODEL_ROUTING_EVALUATION.md` §1, §3–§5; `docs/reference/T13_GROUNDEDNESS_AUDIT.md`; `docs/reference/AGENT_LIVELINESS_BRAINSTORM.md` §5.1.4/§5.1.8; `docs/reference/TWITTER_REALISM_RESEARCH.md`; `docs/not_started/TWEET_GENERATION_PLAN.md`; `docs/reference/TRAINED_MODEL_OPPORTUNITIES.md`; `docs/OPEN_MODEL_RESEARCH.md`; `docs/reference/GLM_UNIFICATION_MEASUREMENTS.md`; `docs/in_progress/PRE_CANONICAL_WORK.md`.
- **Code (read-only):** `newsroom/weekly_run.py`; `newsroom/swarm_dispatcher.py` (`plan_weekly_fantasy`, `plan_weekly_national`, `dispatch_team_local`); `newsroom/fantasy_desk.py:73-120`; `newsroom/local_portfolio.py`; `newsroom/social_desk.py` (`plan_social_week`, `plan_team_wakeup`); `newsroom/social_publish.py` (`run_social_week`, `run_team_social`); `newsroom/press_room.py` (`schedule_week`, `run_week`, `subject_controller`, `ensure_team_presser`, `close_effects`); `newsroom/press_agents.py` (caps, prompts, `_prompt_sheet`); `newsroom/groundedness.py`; `newsroom/fact_gate.py`; `server/api.py:62-154,3429-3458,3515-3520`; `server/press_api.py:116-160`; `engines/inbox/{scan,actors,voice}.py`; `engines/gm_{trade_engine,talks,rationale,personas,negotiation}.py`; `engines/agent_loops/{base,player,watcher}.py`; `engines/scouting_{narrative,reports,engine}.py`; `pipeline/weekly_engines.py`; `pipeline/league_office.py:5181-5241`; `pipeline/watch_save.py:1770-1775`; `headshots/rookie_headshots.py`; `newsroom/report_card_article.py`; `newsroom/compensatory_picks_article.py`.
- **Read-only Postgres (`madden_mu2026`, `madden_2036`, `madden_test`):** news_feed counts by type/slot/season/week; press_conferences/press_turns/press_attendees; agent_memories and agent_memory_entries; llm_usage by source/model; gm_trade_proposals/negotiations/turns; scout_reports; agent_loop_decisions; personality_feature_modes; inbox_threads/messages; team-tagged article coverage per team. See Section 4 tables for the figures.
- **Coordination:** board M-5604 (HANDOFF), M-5603 (`audit-cost-tradeoffs`), M-5605/M-5606 (this session's NOTICE/CLAIM). `data/audit_reports/audit-cost-tradeoffs/REPORT.md` was not present when this review was written; link/reconcile its findings when it lands.
