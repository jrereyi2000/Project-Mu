# Project Mu: Tweet Realism Plan (P8-02 redo)

**Status:** proposal, awaiting JR's approval (2026-12-16). Written by `twitter-realism-research`
(`deepseek-v4.1-flash`) from research only; no code is built by this plan's author. **Gemini note (2026-12-16):** the
paid Gemini Developer API is retired (`OPEN_DECISIONS` D49). Baseline arms below are Go (`glm-5.3-flash`,
`deepseek-v4.1-flash`, `muse-spark-1.3-contributor`) or explicit local Ollama only; past Gemini read numbers are
dated historical measurements from the retired API and no live Gemini arm remains.
**Builds on:** P8-02/P8-03 in [`CLOSE_OUT_CHECKLIST.md`](../CLOSE_OUT_CHECKLIST.md); the 2036 baseline in
[`P8_02_SOCIAL_MEASURE.md`](P8_02_SOCIAL_MEASURE.md); [`AGENT_WIRE_VOICE_PLAN.md`](../done/AGENT_WIRE_VOICE_PLAN.md)
(§2.6 gates, §2.7 real-tweet audit); [`SOCIAL_MATRIX.md`](../done/SOCIAL_MATRIX.md); the owed prompt pass and blind
read in [`GLM_UNIFICATION_MEASUREMENTS.md`](GLM_UNIFICATION_MEASUREMENTS.md) §8-§9; and the evidence in
[`TWITTER_REALISM_RESEARCH.md`](../reference/TWITTER_REALISM_RESEARCH.md) (the companion research report: audit numbers, Dec 2026
sources, options comparison).

**Goal:** Agent Wire posts that a reader who scrolls real NFL Twitter cannot tell are model-written, without
losing the hard-won factual guards: varied, persona-specific voices, natural X shape (fragments, line breaks,
occasional emoji/hashtags/questions by role, short replies), no cliché monoculture, and numbers only where a real
account would put them. This plan measures first (frozen benchmark + human blind read), fixes the cheap layers
first (model route, prompt scaffolding, curated style bank, reply pass), and keeps a local LoRA experiment as a
gated, owned-data-only option rather than a leap.

**What the research already found (so the plan is not re-litigating it):**
- The 2036 archive (2,467 posts) fails all P8-02 gates (REACTION openers 57.3%, forward 24.9%, 3+ numbers
  61.8%) and is a cliché monoculture (aura 170, cinema 111, "sick to my stomach" 94, etc.).
- The rewritten prompt was sampled only in a 20-assignment capture (2035 W9, 3 models; historical, the Gemini 3.8
  Flash arm is since retired 2026-12-16): GLM/Gemini/Muse wrote **0 hashtags and 0 emoji, 0 questions**, 0-5%
  multi-line; in JR's 2026-11-12 blind read GLM trailed Gemini and Muse (35 vs 46 vs 39) — dated historical numbers,
  and the prompt pass is owed.
- 40 archetypes share only 16 `post_style` tuples (13 share one identical template); the prompt has no style
  exemplars.
- X terms bar training on X content; no clean modern NFL-tweet corpus exists; Mu's volume is ~4-7k posts/year at
  $0 cash on the Go allowance, so fine-tuning is not an economics play. A 12B QLoRA (Gemma 4 12B, Apache 2.0)
  fits the 16 GB RTX 5070 Ti and is worth one gated experiment on Mu-owned + synthetic data if prompt work
  plateaus.

**Delivers:**
- `tools/tweet_realism_report.py` — structural/voice/cliché metrics for a weekly corpus (JSON + text), offline
  from `--sample` JSON or a read-only DB capture; extends the existing gates with role-banded realism metrics.
- `tools/social_model_compare.py` — broader kind coverage (`--quota` / `--kinds` / `--n`), usable for a frozen
  benchmark and 3-model blind sheets.
- `newsroom/config/social_style_bank.json` + `newsroom/social_style_bank.py` — curated, authored style cards
  (notes + original synthetic exemplars) selected per kind/archetype, rendered into the prompt.
- `newsroom/social_writer.py` + `newsroom/config/agent_personas.json` — expanded `post_style` schema
  (emoji/newlines/hashtag policy/question allowance), per-post format plan, stock-phrase stoplist + one-rewrite
  ask, per-role number budgets, updated reply/quote instructions; 40 archetypes given distinct styles.
- `newsroom/social_desk.py` — reply-pass upgrade (second-level replies, same-team banter, quote-post mix).
- `tools/tweet_prompt_optimize.py` (optional Wave 3 spike) — reflective prompt-edit candidate search against the
  frozen benchmark; writes candidates/reports only, never production config.
- `tools/tweet_lora/**` + `docs/reference/TWEET_LORA_EXPERIMENT.md` (optional Wave 4, gated) — owned-data
  QLoRA pipeline for Gemma 4 12B on the 5070 Ti, with eval and merge/GGUF recipe.
- `docs/reference/tweet_realism_targets.json` — the thresholds file for the new report (JR confirms values).
- `docs/reference/TWEET_REALISM_EVALUATION.md` — the frozen-benchmark recipe and JR's blind-read results (the P8-02
  live target record).

---

## 0. Survey (code facts that set the scope)

| # | Fact (file:line / config) | Consequence |
|---|---|---|
| S1 | `newsroom/config/social_desk.json`: `model = "glm-5.3-flash"`, `model_by_kind = {}`; `mix_total` base 80, max 130; `mix_weights` for 19 mix kinds. | ~80-130 posts/week, one model for every kind; model routing is a config edit, not code. |
| S2 | `newsroom/social_writer.py:24-41` `SOCIAL_RULES` (short posts, one number unless style allows, no links/markdown, no stock lines list); `:44-130` `KIND_INSTRUCTIONS` (situation+intent per kind); `:132-160` `POST_SHAPES` + `SHAPE_LINES`; `:163-180` `KIND_SHAPES`; `:273` `pick_shape` (weighted, never last 3 shapes); `:297+` `build_post_prompt` (persona, `render_post_style`, identity, memory, biases, rules, task, shape, focus, FACTS JSON, OUTPUT_CONTRACT); `:381+` `OUTPUT_CONTRACT`; `:583+` `too_similar`; `:624+` `clean_post`; `:726` `_rewrite_asks`; `:777+` `write_post` (temp 0.9, one rewrite on length/money/rumor/repetition); `:898` `load_api_key`. | Guards measure safety/format, not voice; no style exemplars; `post_style` lacks emoji/newlines/questions; rewrite triggers do not include clichés. |
| S3 | `newsroom/config/agent_personas.json`: 40 archetypes -> **16 distinct `post_style` tuples**; 13 archetypes (ESPN, THE_ATHLETIC, BARNWELL, SANDO, JOYNER, ROSENTHAL, CHADIHA, HERBSTREIT, KIMES, WINGO, CLARK, EISEN, ROUNDTABLE_PANEL) share the identical tuple (`length [15,45]`, `numbers [1,2]`, `plain sentence case`, `end punctuation optional`, `hashtags [0,1]`, `profanity none`, `off_topic_share 0.05`, identical `post_shapes`); 15 share length `[15,45]`; fans/bandwagon `[3,20]`/`[3,15]`; insiders `[10,35]` with `hashtags [1,2]`. | Persona collapse is structural (G2 in the research report); `emoji`, `newlines`, `question` are absent from the schema. |
| S4 | `newsroom/personas.py:812` `render_persona` (voice + sliders + traits + views sampled by seed + formats habits + signature moves + want/fear); `:887` `build_persona_block` adds team signals/recent work/relationship biases for articles; `social_publish.py:649` `_Writer.prompt` calls `build_persona_block(..., fmt="POST", relationships=False)` then appends memory and relationships separately. | Voice is described but never shown; changing the rendered prompt is a single seam (`build_post_prompt`/`_Writer.prompt`). |
| S5 | `newsroom/social_publish.py:808` `run_social_week` (plan -> write -> publish -> reply pass -> trends); `social_desk.py:3430` `plan_replies` (replies to most-liked posts; authors rival fans, same-team fans, bandwagon, pundit/foils/beat; `quote` seeded ~1/3 plus insider/aggregator/stats parents; `REPLY_SPREAD`; no reply-to-reply); `social_desk.json`: `REPLY` mix weight 12, limits `[10,20]`. | One reply level, no recurring banter; reply instructions live in `KIND_INSTRUCTIONS` (U2 owns them) while planner rules live in `social_desk.py` (U3 owns). |
| S6 | `tools/social_quality_report.py`: `TARGETS = {min_distinct_openers: {REACTION: 0.85}, min_forward_share: 0.30, max_share_3plus_numbers: 0.15}`; metrics: openers, opener ratio, forward share, 3+ numbers, median words, no-end punctuation, numbers/post, trigram overlap, kind mix, account counts, persona spread; `--sample FILE`, `--baseline-sample FILE`, `--archive-db DSN`, `--thresholds FILE`, `--require-pass`; offline `--sample` path works without a DB (this session ran it on the backup dump). | Reuse its metric definitions/CLI conventions; do not duplicate or break it. New report covers what it lacks (emoji/hashtag/multiline/question/caps/cliché/role bands). |
| S7 | `tools/social_model_compare.py`: `QUOTA` samples 20 posts (6 REACTION, 3 PERFORMANCE, 2 BEAT, 1 STANDINGS, 2 PREVIEW, 2 MEME, 2 SHARE, 2 REPLIES); `--models` (incl. Go models), `--prompts old|new|both`, blind sheet + `--score`, `--sheet-from`, `--max-spend-usd` $1 default, dry-run, read-only DB. | Sample misses insiders, stats, aggregator, injuries, trades, picks, hot takes, season calls, live/quarter updates; extend quota/kinds and reuse the blind sheet/scorer unchanged. |
| S8 | `docs/reference/GLM_UNIFICATION_MEASUREMENTS.md` §8: historical blind 3-way read of the 20 captured posts, 2026-11-12 (Gemini API since retired 2026-12-16): Gemini 46, Muse 39, GLM 35 (GLM last on 11 of 20). §9: per-archetype prompt work then re-read is the next step; §1: `agent_wire` JSON parse 6/6 on GLM. | Go model route is open (no Gemini arm); Wave 1 blind read must include insiders/stats/picks so the verdict is on the whole mix, not only the 20-shot sample. |
| S9 | `docs/done/AGENT_WIRE_VOICE_PLAN.md` §2.7 (2026-11-02): real-X audit of 371 posts: median 22 words (q1 12, q3 39), 75% no closing punctuation, 51% multi-line, 49% any number (fans far fewer), 30% hashtag (mostly media), 14% all-caps word, 7% questions, 5% profanity (fans only); emoji not counted. | Target bands in §2.6 come from these numbers plus role logic, not from exact mimicry. |
| S10 | `docs/reference/P8_02_SOCIAL_MEASURE.md`: live 2026 W2 has 15 posts from 2 teams, all `Agent Wire Local`, no national slate; baseline 2036 reproduces 553/317, 160/72, 88/40. Live half of P8-02 still unmeasured because the national weekly social slate has zero rows. | The plan's evaluation cannot rely on the current live DB until one full weekly slate runs; Wave 1 uses archival/planned assignments in dry-run form and the first full live week later. |
| S11 | Historical capture `captures/social_compare/2035_w9_20261112_125730.json` (2026-11-12, Gemini API since retired): 20 assignments, 3 models, `prompts: new`; per-model medians 24.5 (GLM)/15.0 (Gemini)/13.0 (Muse) words; 85/85/100% no closing punctuation; 0/0/0 hashtags; 0/0/0 emoji; 0/0/0 questions; 0/0/5% multi-line; 3+ numbers 15%/0%/0%; avg latency 2.27/9.71/21.97 s; input avg ~1.55-1.62k tokens; avg thinking tokens GLM 14.4 vs Gemini 870.7 vs Muse 2,376.2 (92-97% of generated tokens for Gemini/Muse); guards 0 problems, 0 rewrites. | Dated historical measurement for Wave 1's before-vector (no live Gemini arm); the rewrite over-corrected on shape and under-delivered texture; GLM's zero/near-zero thinking may be why it feels flat (it also was last on JR's read). |
| S12 | DB access: no local PostgreSQL (`psql` missing, TCP 5432 refused in this session); the committed archive dump `backup_latest.sql` (2026-10-29) has 2,467 TWEET rows (2036 slice 1,876) matching the P8-02 baseline; `newsroom/social_publish.py` accepts a DSN; `plan_social_week` can run `--dry-run` with no model call. | Wave 1 units must never require a live DB for unit tests; the benchmark generator runs on PC-1 against `madden_2036` read-only (or 2035 archive weeks) and saves JSON to `captures/` (git-ignored). |

---

## 1. Scope

**In:**
- A frozen, representative benchmark of 80-120 assignments covering every kind and all 40 archetypes/roles,
  plus a reproducible report and blind-read protocol (U1, U4).
- Realism metrics (structure, diversity, voice/cliché, per-role bands) and gates, with JR-confirmed targets
  (U1, plan §2.6).
- Model-route measurement on the frozen benchmark (Go arms: `glm-5.3-flash`, `deepseek-v4.1-flash`,
  `muse-spark-1.3-contributor`, plus optional explicit local Ollama arms; no paid Gemini arm; optional per-kind
  routing) (U4/Wave 1; decision for JR).
- Prompt scaffolding v2: expanded `post_style`, curated authored style bank with deterministic retrieval,
  per-post format sampling, stock-phrase stoplist, per-role number policy, updated `KIND_INSTRUCTIONS` for
  replies/quote posts/aggregator/stats/insider (U2).
- Reply-pass planner upgrade (U3).
- An optional, budgeted automated prompt-optimization spike over the benchmark (U5, Wave 3).
- A gated, owned-data-only QLoRA experiment on Gemma 4 12B (U6, Wave 4), with merge/GGUF serving and blind
  evaluation; only if Waves 2-3 plateau or JR asks.

**Out (non-goals):**
- Training on X content or any scraped real-user tweets; storing real tweets in the repo or prompts.
- Chasing live 2026 NFL slang/news (Mu is a fictional league; facts stay from FACTS packets).
- Changing the social desk's weekly mix math, posting-time simulation, engagement model, trends, API/frontend, or
  DB schema (no migration is expected; `post_style`/style bank are config + prompt code).
- Changing article generation (`swarm_dispatcher.py`) or persona sliders/traits.
- Migrating production to a local model wholesale; V3 §10 owns broader local-model routing. This plan only tests
  a tweet-voice LoRA.
- Buying X API access or building a real-tweet corpus.
- Guaranteeing live P8-02 pass on the current DB (still blocked by the missing national weekly slate, S10); the
  plan defines the measurement path, and `TWEET_REALISM_EVALUATION.md` records the first full live week when it
  exists.

---

## 2. Design

### 2.1 Evaluation harness (U1, `tools/tweet_realism_report.py`)

A standalone, offline, read-only reporting tool that complements `tools/social_quality_report.py` (do not modify
that tool except where a shared helper is imported read-only). It accepts the same `--sample` shapes plus the
`social_model_compare` capture shape.

```
python3 -m tools.tweet_realism_report --sample captures/tweet_realism_benchmark/posts.json \
    --baseline-sample captures/tweet_realism_benchmark/baseline_2036_2036.json \
    --targets docs/reference/tweet_realism_targets.json --json /tmp/realism.json
python3 -m tools.tweet_realism_report --sample captures/social_compare/<run>.json --model glm-5.3-flash --json out.json
```

- **Input normalisation.** Accept `{"posts": [...]}` or a list; each post needs `text` or `content`,
  `archetype`/`persona`, `kind`/`post_kind`, optional `season`/`week`, `hashtags`, `agent_id`, `problems`.
  A capture file with `by_model` is expanded per model via `--model`.
- **Metrics (returned as `metrics` dict, rounded like the quality report):**
  - `structure`: `words_per_post` (median, p25, p75), `share_no_closing_punct`, `share_multiline`,
    `share_emoji`, `share_hashtag`, `share_question`, `share_allcaps_word`, `share_any_number`,
    `share_3plus_numbers`, `numbers_per_post_mean`.
  - `diversity`: `distinct_two_word_openers`, `opener_ratio`, `opener_entropy` (Shannon over two-word openers),
    `mean_pairwise_trigram_overlap`, `distinct_4gram_ratio` (cheap Self-BLEU proxy), `exact_duplicate_share`.
  - `voice`: `stock_phrase_counts` and `stock_phrase_posts_share` from a configurable list (defaults from the
    research audit: aura, pure cinema, tuddies, sick to my stomach, fraud, cooked, zero aura, receipts,
    clutch gene, on another planet, different sport, expeditiously, coaching malpractice, not even close);
    `persona_groups` (per persona: posts, median words, no-end share, emoji/hashtag/question share) and
    `persona_spread` (min/p25/median/p75/max of opener ratio and per-metric ranges over personas with >=3 posts);
    `role_bands` (per role derived from archetype: fan, bandwagon, beat, insider, pundit, former, fantasy,
    meme, draft, aggregator, stats) with the same distribution subset.
  - `kinds`: per-kind counts and the structure subset (like the quality report's per-kind table).
  - `gates`: evaluate a targets JSON with keys `min_distinct_openers` (kind map + `OVERALL`),
    `min_forward_share`, `max_share_3plus_numbers`, plus new keys `role_bands` (each role has allowed
    `[lo, hi]` ranges for `share_hashtag`, `share_emoji`, `share_multiline`, `share_question`, `median_words`,
    `share_no_closing_punct`) and `max_stock_phrase_post_share` (per phrase, e.g. 0.02 = 2% of posts).
    Output `PASS`/`FAIL` per gate with the count needed and the baseline value beside it; `--require-pass` exits
    1 on a short gate with data, and an empty selection reads `n/a` and exits 0 (same convention as the quality
    report).
- **Provisional target bands** (to be confirmed by JR after Wave 1 baseline; the JSON file carries them):
  - Gates that already exist: `min_distinct_openers.REACTION >= 0.85`, `min_forward_share >= 0.30`,
    `max_share_3plus_numbers <= 0.15` (unchanged; new report re-checks them).
  - Overall structure: `share_multiline` 0.15-0.45; `share_question` 0.05-0.15; `share_allcaps_word` 0.08-0.30
    (3+ letter runs; loose because acronyms count); `share_no_closing_punct` 0.35-0.80.
  - Role hashtags: media/insider roles `share_hashtag` 0.10-0.50; fan/bandwagon 0.00-0.15; beat/fantasy 0.00-0.25.
  - Role emoji: fan/bandwagon/meme `share_emoji` 0.15-0.60; beat/insider/fantasy 0.00-0.10; pundit/former
    0.05-0.35.
  - Word counts (median per post role): fans/bandwagon 6-25; beat/insider 12-38; analysts/pundits/former 12-45.
  - Stock phrases: each listed phrase appears in <= 2% of a week's posts (no phrase in more than 2 posts of a
    100-post week); none of the top-5 audit phrases in one post if a rewrite can remove it.
  - Persona separation: at least 60% of the 40 archetypes have a `post_style` tuple distinct from every other
    (target after U2; measured by config, not text).
- **No database access, no model calls, no writes.** Tests in `tests/test_tweet_realism_report.py`.

### 2.2 Benchmark and model comparison (U4, `tools/social_model_compare.py` + `docs/reference/TWEET_REALISM_EVALUATION.md`)

- Extend `social_model_compare.py` with `--quota "KIND=n,..."` (default keeps the current 20-post QUOTA for
  existing tests/callers) and `--weeks S:W1,W2,...` (or run the tool once per week and merge sample files) so a
  frozen benchmark can cover all kinds and all 40 archetypes; add `--out-dir` (default `captures/social_compare/`)
  and make the spend projection account for the larger n (same `$1` default ceiling; Go models project $0).
- **Frozen benchmark** (`captures/tweet_realism_benchmark/benchmark_v1.json`, generated on PC-1, read-only DB):
  three weeks (recommended: one regular week, one late-season week, one playoff/preseason week if available in
  `madden_2036` or `madden_2035` archives; e.g. 2035 weeks 9, 15, 20) planned with the current `social_desk`
  dry-run, 120 assignments total, at least 2 per mix kind and at least 1 per event kind present, every
  archetype/role represented. The generator is a documented command in `TWEET_REALISM_EVALUATION.md`, not a new
  script (or a `--dry-run --out` flag if the tool already supports JSON output; check `social_desk --json`).
  Commit only the recipe, counts and SHA-256, never the DB-derived facts file if it contains generated league
  data policy forbids committing (the file stays in git-ignored `captures/`).
- **Baseline arms (Wave 1):** current prompt on OpenCode Go with `glm-5.3-flash`, `deepseek-v4.1-flash` (or
  another Go model) and `muse-spark-1.3-contributor`, plus optionally one explicit local Ollama arm
  (`ollama:<tag>`) on the 120 assignments — **no paid Gemini arm** (Gemini API retired 2026-12-16); produce a
  blind read sheet per pair (A/B random per post) and a scorer tally; run both reports. JR reads the three
  sheets (or a 3-way sheet, if `--sheet-from` can be generalised; a 3-way sheet is a nice-to-have, not required).
- **`docs/reference/TWEET_REALISM_EVALUATION.md`** records: benchmark recipe + hashes, models/settings/date,
  per-model structural tables, JR's blind preference tallies, conclusions, and the next action. Later entries
  record Wave 2 and Wave 4 comparisons on the same benchmark and the first full live week's `news_feed` export.

### 2.3 Prompt scaffolding v2 (U2: `newsroom/social_writer.py`, `newsroom/config/agent_personas.json`, new style bank)

1. **`post_style` schema extension** (backward compatible; `validate_post_style` keeps every existing check and
   gains optional keys):
   ```json
   "post_style": {
     "length": [10, 28], "numbers": [0, 1], "case": "lowercase fine; ALL CAPS on a name or a play",
     "punctuation": "often none at the end", "hashtags": [0, 1], "profanity": "mild_rare",
     "off_topic_share": 0.05,
     "emoji": "rare",                // "never" | "rare" | "some" | "often" (default "never")
     "newlines": "sometimes",        // "never" | "sometimes" | "often" (default "never")
     "questions": 0.15,              // probability a post of this archetype asks one (0..0.3], default 0
     "hashtag_policy": "team_tags",  // "none" | "rare" | "team_tags" | "media" (default derived from role)
     "number_policy": "when_it_is_the_point"  // "never" | "when_it_is_the_point" | "required_facts" | "stats"
   }
   ```
   `render_post_style` renders the new fields as short lines ("Emoji: rare, one at most when it lands." /
   "Line breaks: sometimes, two short lines." / "Hashtags: your team's tag, one at most." / "Numbers: only when
   the number is the point (correct scores, records, stats)."). Defaults keep existing configs valid.
2. **40 distinct styles.** Replace the 16 shared tuples with archetype-appropriate styles (and role-appropriate
   defaults for the 13 clones). Examples: `SCHEFTER_TWEET`/`RAPOPORT` = 10-35 words, flat sentences, period,
   `hashtags [1,2]` `team_tags`/`media`, emoji `never`, newlines `rare`; `STATS_DESK` = 10-35, numbers `[1,3]`,
   `number_policy: stats`, emoji `rare`; `AGGREGATOR` = 6-25, label-colon, `hashtags [1,2]`, newlines `sometimes`;
   `DIE_HARD_FAN` = 3-20, lowercase/caps, emoji `some`, newlines `sometimes`, questions 0.12, hashtags `[0,1]`
   rare; `BANDWAGON_FAN` = 3-15, emoji `some`, newlines `sometimes`; `NFL_MEMES` = 3-20, emoji `some`, caps okay;
   `LOCAL_BEAT_REPORTER` = 8-35, newlines `sometimes`, emoji `never`, hashtags `[0,2]` rare/team_tags;
   `FORMER_PLAYER`/ex-players = 3-25, emoji `rare`; `FANTASY_GURU`/`BERRY`/`YATES` = 12-40, emoji `never`,
   numbers `[1,2]`; `ESPN`/`THE_ATHLETIC`/analysts get genuinely different length/number/shape profiles.
   Acceptance: at least 60% pair-distinct tuples and every role family test in `tests/test_social_writer.py`.
3. **Style bank** (`newsroom/social_style_bank.json`, loader `newsroom/social_style_bank.py`):
   ```json
   {"version": 1,
    "cards": [{"id": "fan_reaction_live_fragment", "kind": "REACTION", "roles": ["fan", "bandwagon"],
               "archetypes": ["DIE_HARD_FAN"], "tags": ["late_lead", "comeback", "bad_loss"],
               "note": "In the moment: two short fragments, lowercase, line break, no final period, one emoji at most.",
               "examples": ["[original synthetic example post, no real people/teams/facts]"],
               "source": "authored"}]}
   ```
   - 4-8 cards per archetype or role cluster (~120-200 cards for a first pass), authored by the builder from the
     real-audit patterns (not copied from X or from the clichéd archive). Each card has 1-2 short original
     examples that contain **no numbers, no real names, no specific claims** (placeholder/generic words only) so
     they teach shape, not facts.
   - `select_style_cards(kind, archetype, focus_tags=(), limit=3, seed=...) -> list[dict]`: deterministic,
     filter by kind/archetype/roles, score tag overlap, drop cards whose `examples` are too similar to
     already-chosen cards (token Jaccard), return up to `limit`. Card ids are logged in the prompt metadata for
     A/B analysis (no DB column needed; optionally included in the model-compare capture).
   - `render_style_cards(cards) -> str`: "VOICE EXAMPLES (style reference only — do not reuse names, teams,
     numbers or claims from them; they are not facts):\n- [example]\n..."
   - Placement in `build_post_prompt`: after `render_post_style` and before `SOCIAL_RULES`/task, so the stable
     prefix (persona + style + cards) is cache-friendly; the variable part (shape, focus, FACTS) stays last.
   - `tests/test_social_style_bank.py`: deterministic selection, fallback when no exact card, prompt ordering,
     no card example contains digits or a team abbreviation.
4. **Per-post format plan.** Extend `pick_shape` (or a sibling `pick_format(account, kind, seed)` called from
   `_Writer.prompt`) to sample a small seeded format plan from the archetype's `post_style` + role: line break
   yes/no, emoji count (0/1), hashtag count (0/1), end punctuation yes/no, question yes/no (subject to
   `KIND_SHAPES`/kind: e.g. BEAT_INJURY keeps a flat factual line, MEME can be 2-3 lines). Render as one line
   in the user prompt: "FORMAT FOR THIS POST: 2 short lines, no end period, one emoji max, no hashtag." and keep
   the model free to ignore details that would hurt the post. Deterministic on `(season, week, agent_id, kind,
   subject id)` so re-runs reproduce the same plan.
5. **Stock-phrase stoplist.** New config `STOCK_PHRASES` (in `social_style_bank.json` or
   `newsroom/config/social_desk.json`) seeded from the audit top list; new `cliche_flags(text) -> list[str]` in
   `social_writer`; `_finish` adds `"overused phrase: X"` to `problems`; `_rewrite_asks` adds one ask for a
   flagged phrase (max one rewrite as today) — only the top 5 hardest phrases are rewrite-triggering at first
   (aura, sick to my stomach, pure cinema, tuddies, cinema); the full list is tracked by the report. Tests with
   synthetic strings.
6. **Per-role number policy.** In `build_post_prompt` the FACTS JSON for non-stat roles is already large;
   add a short directive from `post_style.number_policy` ("Numbers: one at most, only if it is the point; the
   score is background unless the score is the story") and for `required_facts` kinds (BEAT_INJURY, MOVE_NEWS,
   TRADE_NEWS, PLAYER_STATEMENT, CAP_TAKE) "use the figures in FOCUS/FACTS exactly". Keep `SOCIAL_RULES`
   unchanged on grounding. Fan reactions no longer put the final score in FOCUS unless the planner chose it
   (existing planner behaviour; verify in tests by inspecting the planner's focus for REACTION).
7. **Kind instructions update** for REPLY/REPLY_QUOTE (terser, answer the actual claim, no summary; quote-post
   adds a line, not a recap), AGGREGATOR/STATS_DESK-specific examples in instructions, and BEAT using
   observation/report texture (already `situation+intent`; add the style cards instead of rewriting every kind).

### 2.4 Reply pass upgrade (U3, `newsroom/social_desk.py` only)

- In `plan_replies`: add a small second-level pass (e.g., 10-20% of replies reply to an existing reply, same
  team or rival, if the candidate pool has an account with a reason under the weekly caps); ensure a mix of
  same-team pile-ons and rival dunks (current order starts with rivals for DIE_HARD_FAN parents); keep the
  existing quote-post rule (insider breaking news, aggregator, stats, ~1/3 seeded) and pass `quote=True` as
  today; no schema change (`reply_to_id` already exists). Respect `REPLY` mix limits `[10,20]` and total-budget
  accounting (second-level replies count inside the REPLY total, not on top).
- Optionally add a `reply_depth` field to the assignment dict (internal, not stored) so `social_writer` can
  pick a REPLY vs REPLY_QUOTE instruction cleanly (already uses `quote`).
- Tests in `tests/test_social_desk.py` (synthetic ctx): second-level replies never exceed the total, never reply
  to self, deterministic for a seed, caps respected, quote flag unchanged for the existing cases.

### 2.5 Automated prompt-optimization spike (U5, `tools/tweet_prompt_optimize.py`, Wave 3)

- Optional dependency (DSPy + GEPA); if not installed, a self-contained reflective loop (~150 lines) that asks a
  strong model to propose instruction/config edits from failure cases and scores candidates with
  `tweet_realism_report` metrics + a secondary judge (different family, A/B order swapped, length-controlled)
  on a human-rated subset, split train/validation by week. CLI:
  `python3 -m tools.tweet_prompt_optimize --benchmark captures/tweet_realism_benchmark/benchmark_v1.json --rounds 5 --out captures/tweet_prompt_opt/<run>/`.
  It writes candidates (`candidate.json` with the prompt fragments/config deltas), a report (metric deltas,
  human-correlation check) and a blind sheet for JR on a held-out split. It **never edits `newsroom/`**; promotion
  is a manual U2 follow-up or a JR-approved config patch. Budget cap via `--max-usd` (default $2).

### 2.6 LoRA experiment (U6, `tools/tweet_lora/**` + `docs/reference/TWEET_LORA_EXPERIMENT.md`, Wave 4, gated)

- **Gate:** run only if Waves 2-3 leave the blind-read target unmet or JR explicitly asks. Decide in a single
  short script/checklist at the end of Wave 3 (blind win rate vs 2036 baseline and vs the pre-U2 prompt < target).
- **Base/model:** Gemma 4 12B-it (Apache 2.0) QLoRA 4-bit NF4, rank 16 (or 32 for domain/voice mix), alpha =
  rank, dropout 0, target all 7 linear projections, seq 768-1024, batch 1-2, gradient accumulation 8-16, lr
  1e-4..2e-4 cosine, 2-3 epochs, bf16 compute; Unsloth/TRL+PEFT. Fallback if 12B OOM at 16 GB: 8B-9B class with
  the same recipe. Do not attempt 27B+ QLoRA on 16 GB (research §3.3). Run with Madden closed.
- **Dataset builder** `tools/tweet_lora/build_dataset.py`:
  - Reads a read-only DSN or exported JSON (never writes DB); builds chat-format JSONL:
    `{"messages":[{"role":"system","content":<persona+style+cards+rules, without FACTS>},{"role":"user","content":<kind+shape+focus+FACTS>},{"role":"assistant","content":<approved post>}]}`.
  - Sources: (1) vetted archive/live posts that pass the new report's cliché filter and guards (exclude any post
    hitting the stoplist, any failed guard, any duplicate); (2) **synthetic rewrite pairs**: for a factual
    neutral statement (from FACTS/box-score-like summaries, no real-world events), have the current best hosted
    model produce the in-voice post under the target system prompt, keep input+output (the phi3/InMyStyle
    pair-construction trick; no X data); (3) option: pre-generated approved post variants per persona.
  - Splits by week **and** by account so no account/week leaks across train/validation/test; records manifest
    JSON (counts, filters, source mix, hashes). Tests in `tests/test_tweet_lora_dataset.py` with tiny synthetic
    inputs (deterministic JSONL, no digits rule for cards, split disjointness, exclusion of cliché posts).
- **Trainer** `tools/tweet_lora/train_qlora.py` (config JSON; prints/saves adapter; no DB); **exporter**
  `tools/tweet_lora/merge_export.py` (merge adapter into bf16 base using ~24 GB RAM or `llama.cpp export-lora`
  on a GGUF, convert/quantise to GGUF; documents that Ollama removed `ADAPTER` in Sept 2026 and the
  `llama-server --lora` / vLLM `--enable-lora` alternative); `tools/tweet_lora/README.md` with exact commands and
  measured VRAM/time/latency filled in after the run.
- **Evaluation:** reuse the U1/U4 benchmark + blind sheet against the Wave 2/3 best hosted arm
  (`social_model_compare.py --models ollama:<merged-model>` or a local endpoint via `ollama:`/`llm_provider`).
  Report in `docs/reference/TWEET_LORA_EXPERIMENT.md`: data mix, hyperparameters, VRAM/time measured on the
  5070 Ti, held-out structural table, guard failures, JR blind tally, verdict (keep / iterate / kill). Kill if
  blind preference < 60% of decided reads vs the hosted best, or any guard regression.
- **Optional later stage (not in this plan):** DPO/GRPO on JR's blind preference pairs or distillation; only if
  U6 shows a real win and JR wants it.

---

## 3. Risks and unknowns

| # | Risk or unknown | How we find out | If it goes wrong |
|---|---|---|---|
| R1 | The live DB may still lack a full weekly social slate (S10); the benchmark relies on archived/planned assignments, not the 2026 live week. | Wave 1 runner uses read-only `madden_2036` planning; the first live week is measured when it exists. | Judge on the frozen benchmark; P8-02 live gate stays open until a full week runs (recorded honestly). |
| R2 | Small human sample (1 reader, 80-120 posts) gives noisy preference verdicts; JR's time is the scarce resource. | Pre-register n>=80 (2-arm) and report binomial CI; optionally a second reader on 30 posts. | Treat results as directional; require repeated wins across kinds before changing production. |
| R3 | Post-hoc LLM judges inherit position/verbosity/self-preference bias and judge realism poorly (research §3.4). | Judge only as triage; swap order, length control, different family, validate on a human-rated subset; never the production gate. | Ignore judge scores when they disagree with the human read. |
| R4 | JSON output contract may suppress emoji/hashtags/natural newlines (JSON escaping quirks). | Wave 2 A/B compares JSON text with/without format plan; spot-check raw vs cleaned text; if needed, add plain-text kinds or strip-safety tests. | Keep JSON for kinds needing `about/picks/calls`; test plain-text for pure reaction/meme kinds in U2. |
| R5 | Prompt bloat/caching: adding style cards grows system prompts (currently ~1.55-1.62k input tokens). | Measure prompt tokens and latency in U2 capture; keep system prefix stable and cards short (<=2 examples x 20 words). | Limit cards to 2 per post, cache the static prefix; drop if latency/cost jumps. |
| R6 | Training on the 2036 archive would teach its clichés and old voice (SFT memorises). | Dataset builder filters stoplist phrases and owns + synthetic pairs; split by week/account; compare against prompt baseline. | Reduce archive share, keep only vetted live posts + synthetic pairs; kill U6 if no blind win. |
| R7 | 16 GB VRAM is tight for 12B QLoRA or merging bf16 (~24 GB RAM). | Measure on the PC in U6; fallback base 8B-9B; export via llama.cpp `export-lora` from GGUF if RAM is tight. | Drop to an 8B model or keep the experiment offline-only; do not spill training to swap without measuring. |
| R8 | Adding `post_style` keys could break existing tests/persona validation or the per-archetype contract. | All new keys optional with defaults; `validate_post_style` backward-compatible; tests updated in U2. | Keep schema additive; defaults reproduce current output when absent. |
| R9 | Over-engineering: two new tools + 6 units for ~100 posts/week. | Waves are sequential and gated; Wave 1 + Wave 2 alone are small; U5/U6 can be dropped. | Stop after Wave 2 if the blind read passes; record the verdict in `TWEET_REALISM_EVALUATION.md`. |
| R10 | Real-person persona names (pundits "in the style of") in generated/fine-tuned text could be mistaken for real statements. | Keep cards original, never quote real posts; public pages stay clearly a simulated league (EU AI Act note, research §3.5). | Add a public "simulated league" framing/disclosure note; no real-world news format. |

**Spike first (before Wave 2 code merges):** run the U1 report on the existing capture (`captures/social_compare/2035_w9_20261112_125730.json`) and the backup-archive sample to confirm the metric definitions reproduce the numbers in `TWITTER_REALISM_RESEARCH.md` §2.2 and that the config `post_style` audit reports 16/40 distinct. That is a data check; the U1 unit's own tests are synthetic. **First real gate before Wave 4:** JR's blind read of Wave 3 candidates; no LoRA build starts without it.

---

## 4. Tests (synthetic, no live DB)

- `tests/test_tweet_realism_report.py` (U1) — metric definitions on hand-made posts (words, emoji/hashtag/question/
  caps/multiline detection, opener ratio/entropy, trigram overlap, stock-phrase counts), capture `by_model`
  expansion with `--model`, targets file PASS/FAIL arithmetic and `--require-pass` exit codes, empty selection
  reads `n/a` and exits 0, `--sample` list vs `{"posts": []}` shapes, no DB import/path.
- `tests/test_social_style_bank.py` (U2) — deterministic card selection by seed, archetype/kind/tag filtering and
  fallback, rendered block ordering and "style only" wording, no digit/team-abbrev in card examples, config
  loads and version bumps rejected if a card id repeats.
- `tests/test_social_writer.py` (U2 additions) — `validate_post_style` accepts new optional keys and rejects bad
  values/types, `render_post_style` lines for emoji/newlines/hashtags/questions/number policy, backward
  compatibility with old configs, 40 archetypes >= 60% distinct tuples, `pick_format` deterministic per seed and
  respects kind constraints (e.g., BEAT_INJURY never gets "two lines + emoji"), `cliche_flags` + `_rewrite_asks`
  for flagged phrases, `build_post_prompt` order (persona/style/cards/rules/task/format/FACTS) and no style-card
  facts bleeding into FACTS.
- `tests/test_social_desk.py` (U3 additions) — second-level reply planning: total reply count unchanged, no
  self-reply, deterministic for seed, cap/quote rules preserved, no reply to a reply of a reply beyond depth 2.
- `tests/test_social_model_compare*.py` (U4 additions) — `--quota`/`--kinds` parsing and sample size, default
  quota unchanged when flags absent, spend projection scales with n and still refuses over `$1`, `--sheet-from`
  works on the extended capture, dry-run still calls no model.
- `tests/test_tweet_prompt_optimize.py` (U5) — only if U5 is approved: candidate/report JSON shape, no edits
  under `newsroom/`, hold-out split by week, max-spend guard (fake client), deterministic seed.
- `tests/test_tweet_lora_dataset.py` (U6, gated) — dataset JSONL schema and ordering, cliché/guard exclusion,
  train/val/test disjoint by week and account, synthetic-pair tagging, manifest hashes; trainer/exporter are
  not run in unit tests (marked integration/PC and skipped without CUDA).

Run with `pytest -m "not integration" tests/test_tweet_realism_report.py tests/test_social_style_bank.py tests/test_social_writer.py tests/test_social_desk.py tests/test_social_model_compare*.py` (plus the two new files when their waves are approved).

---

## 5. Work breakdown

Shared files (orchestrator only, never owned by a unit): `PROJECT_SPEC.md`, this plan, `CLAUDE.md`,
`docs/reference/TWITTER_REALISM_RESEARCH.md`.

### U1: Realism report and targets

- **Owns:** `tools/tweet_realism_report.py` (new), `docs/reference/tweet_realism_targets.json` (new),
  `tests/test_tweet_realism_report.py` (new).
- **Reads:** `tools/social_quality_report.py` (metrics conventions), `docs/reference/TWITTER_REALISM_RESEARCH.md`
  §2.2-2.4, `docs/reference/P8_02_SOCIAL_MEASURE.md`.
- **Depends on:** none.
- **Done when:** the CLI runs offline on a `{"posts": [...]}` sample and on a model-compare capture, produces the
  metrics/gates/role tables above, and a test reproduces the archive numbers from a small fixture.
- **Verify:** `pytest -m "not integration" tests/test_tweet_realism_report.py` ; manual smoke on
  `backup_latest.sql`-derived sample.

### U2: Prompt scaffolding v2 + style bank

- **Owns:** `newsroom/social_writer.py`, `newsroom/config/agent_personas.json`,
  `newsroom/config/social_style_bank.json` (new), `newsroom/social_style_bank.py` (new),
  `tests/test_social_writer.py`, `tests/test_social_style_bank.py` (new).
- **Reads:** `TWITTER_REALISM_RESEARCH.md` §2-3, `docs/done/AGENT_WIRE_VOICE_PLAN.md` §2.7,
  `newsroom/social_publish.py` `_Writer.prompt`, `newsroom/personas.py` `render_persona`.
- **Depends on:** U1's metrics to self-check, not its code.
- **Done when:** the schema/render changes, 40 archetypes have >=60% distinct style tuples, ~120-200 authored
  cards load and are selected/rendered into the prompt, format plan and cliché stoplist are in place, existing
  tests pass and new ones cover the above.
- **Verify:** `pytest -m "not integration" tests/test_social_style_bank.py tests/test_social_writer.py`.

### U3: Reply pass upgrade

- **Owns:** `newsroom/social_desk.py` (`plan_replies` and reply assignment helpers only),
  `tests/test_social_desk.py`.
- **Reads:** `newsroom/social_writer.py` `KIND_INSTRUCTIONS["REPLY"]`/`REPLY_QUOTE` (U2 changes the text, U3 the
  planner), `newsroom/social_publish.py` reply pass.
- **Depends on:** none (interface `assignment["parent"]`, `assignment["quote"]`, `reply_to_id` unchanged).
- **Done when:** second-level replies exist within the REPLY total; quote rules unchanged; tests cover budget,
  determinism and no self-replies.
- **Verify:** `pytest -m "not integration" tests/test_social_desk.py`.

### U4: Benchmark + model comparison coverage

- **Owns:** `tools/social_model_compare.py`, `tests/test_social_model_compare.py` (and
  `tests/test_social_model_compare_spend.py`, `tests/test_social_model_compare_blind.py`),
  `docs/reference/TWEET_REALISM_EVALUATION.md` (new).
- **Reads:** `TWITTER_REALISM_RESEARCH.md` §1, §5.1; `tools/social_desk` `plan_social_week` dry-run; existing
  capture format.
- **Depends on:** none.
- **Done when:** `--quota`/`--kinds`/multi-week sampling covers all 20 kinds in 120 assignments; default QUOTA
  unchanged; spend guard tested; a benchmark recipe + first baseline runs are recorded in the evaluation doc
  (real model calls are budgeted, run by the unit only with the $1 cap per run and JR's authorized key; if no
  key/DB on the runner, the unit delivers the code + dry-run recipe and says so).
- **Verify:** `pytest -m "not integration" tests/test_social_model_compare*.py`.

### U5: Prompt-optimization spike (optional; Wave 3)

- **Owns:** `tools/tweet_prompt_optimize.py` (new), `tests/test_tweet_prompt_optimize.py` (new).
- **Reads:** U1 metrics/targets, U4 benchmark JSON + blind sheet, `TWITTER_REALISM_RESEARCH.md` §3.2/§3.4.
- **Depends on:** U1, U2, U4.
- **Done when:** a candidate run on the frozen benchmark produces `candidate.json`, a deltas report and a
  held-out blind sheet for JR; never writes `newsroom/`.
- **Verify:** `pytest -m "not integration" tests/test_tweet_prompt_optimize.py` (fake client).

### U6: Owned-data QLoRA experiment (gated; Wave 4 only after JR/GO decision)

- **Owns:** `tools/tweet_lora/**` (new: `build_dataset.py`, `train_qlora.py`, `merge_export.py`, `README.md`),
  `docs/reference/TWEET_LORA_EXPERIMENT.md` (new), `tests/test_tweet_lora_dataset.py` (new).
- **Reads:** `TWITTER_REALISM_RESEARCH.md` §3.3/§5.4, `docs/reference/PC_HARDWARE.md`,
  `docs/done/V3_STUDIO_PLAN.md` §10, U1/U4 tools, `newsroom/social_writer.py` prompt format.
- **Depends on:** U1, U4; gate from the Wave 3 blind read.
- **Done when:** dataset manifest + JSONL, trained adapter metrics (VRAM/time measured on the 5070 Ti), merged
  GGUF or llama-server recipe, and a held-out evaluation record with JR's blind tally; or a documented kill.
- **Verify:** `pytest -m "not integration" tests/test_tweet_lora_dataset.py`; PC training/eval run is opt-in.
- **PC/GPU note:** training and local inference use the RTX 5070 Ti only after JR's okay and with Madden closed
  (no concurrent PC work); no Madden/save/database writes.

---

## 6. Waves

| Wave | Units | Needs merged first | Why together |
|---|---|---|---|
| 0 (spike) | U1 report metric check on the two committed samples | — | Confirms numbers before code merges; no build. |
| 1 | U1, U4 | — | U1 builds the report/targets; U4 broadens the sampler/eval doc. Different files; no dependency. Then run baseline model reads (spend capped) and JR's blind read. |
| 2 | U2, U3 | Wave 1 baseline recorded (U4 doc) | U2 touches `social_writer.py`/personas/config/tests; U3 touches `social_desk.py`/tests — disjoint files, same acceptance benchmark. Re-run U1 report + blind read on the same benchmark. |
| 3 | U5 (optional) | U1, U2, U4 | Requires Wave 2's prompt/config as the starting point and the frozen benchmark. JR decides after seeing the Wave 2 blind read whether to fund it. |
| 4 | U6 (optional, gated) | U1, U4, Wave 3 verdict (or Wave 2 plateau) | Only starts on JR's explicit go; runs on owned/synthetic data, PC when idle; evaluated on the same benchmark. |

**File ownership check:**

| File | Unit |
|---|---|
| `tools/tweet_realism_report.py`, `docs/reference/tweet_realism_targets.json`, `tests/test_tweet_realism_report.py` | U1 |
| `newsroom/social_writer.py`, `newsroom/config/agent_personas.json`, `newsroom/config/social_style_bank.json`, `newsroom/social_style_bank.py`, `tests/test_social_writer.py`, `tests/test_social_style_bank.py` | U2 |
| `newsroom/social_desk.py` (`plan_replies` scope), `tests/test_social_desk.py` | U3 |
| `tools/social_model_compare.py`, `tests/test_social_model_compare*.py`, `docs/reference/TWEET_REALISM_EVALUATION.md` | U4 |
| `tools/tweet_prompt_optimize.py`, `tests/test_tweet_prompt_optimize.py` | U5 |
| `tools/tweet_lora/**`, `docs/reference/TWEET_LORA_EXPERIMENT.md`, `tests/test_tweet_lora_dataset.py` | U6 |
| `PROJECT_SPEC.md`, this plan, `docs/reference/TWITTER_REALISM_RESEARCH.md` | orchestrator |

---

## 7. Spec changes when built

- `PROJECT_SPEC.md` §7.8 Agent Wire Social Desk: note the realism evaluation report (`tools/tweet_realism_report.py`),
  the style bank prompt layer (`newsroom/social_style_bank.py`, `config/social_style_bank.json`), expanded
  `post_style` keys, format plan, cliché stoplist/rewrite ask, reply-pass second level, model A/B/route
  evidence (Go GLM/DeepSeek/Muse arms and any explicit local Ollama arm; past Gemini read numbers kept only as dated
  historical evidence) and `TWEET_REALISM_EVALUATION.md`; update the closed/open status of P8-02
  when a live week is measured.
- Repository Layout: add the new reference/not_started docs (`TWITTER_REALISM_RESEARCH.md`, `TWEET_GENERATION_PLAN.md`
  when approved, `TWEET_REALISM_EVALUATION.md`, `tweet_realism_targets.json`, `TWEET_LORA_EXPERIMENT.md`) and
  new tools files (`tools/tweet_realism_report.py`, `tools/tweet_prompt_optimize.py`, `tools/tweet_lora/`).
- `newsroom/config/agent_personas.json` / `social_writer` description in §7.8 and §7.11 (persona styles):
  document new optional `post_style` fields and role defaults.
- No DB schema change is expected; if U6 adds captured training artifacts, they live in git-ignored `captures/`
  and are documented, not in the schema.

---

## 8. Decisions for JR

| # | Question | Recommendation |
|---|---|---|
| Q1 | **Model route for Agent Wire.** Keep `glm-5.3-flash` (allowance, $0 cash; historical 2026-11-12 blind read 35 vs Gemini 46/Muse 39 — Gemini API since retired 2026-12-16), move to another Go model (`deepseek-v4.1-flash`/`muse-spark-1.3-contributor`), run an explicit local Ollama arm, or route per kind? (No paid Gemini route.) | Decide on the Wave 1 frozen-set blind read across the Go arms (and any explicit local Ollama arm). If GLM still loses clearly, move Agent Wire only (not the other short sites) to the best voice model or route per kind; allowance should not be the only reason to keep the weakest voice on a voice-critical site. |
| Q2 | **How much realism work do we fund now?** Wave 1 + Wave 2 (report + model read + prompt v2/style bank/reply pass) vs also Wave 3 (prompt optimization) and Wave 4 (LoRA)? | Approve Wave 1 + Wave 2 now (cheap, highest expected lift, no new data risk). Treat Wave 3 and Wave 4 as optional gates after the Wave 2 blind read. |
| Q3 | **Owned-data LoRA go/no-go (Wave 4).** Are we willing to spend a few focused sessions + PC idle time training/testing a Gemma 4 12B QLoRA adapter on Mu-owned + synthetic data, with a kill criterion? | Only if Wave 2/3 plateau below the realism target; never on X content. If yes, require the blind win criterion (>=60% of decided reads vs hosted prompt baseline) and zero guard regressions. |
| Q4 | **Training data policy.** Filtered 2036 archive + approved live 2026+ weeks + synthetic neutral->voice pairs; no X content, no scraped tweets, style cards authored in-house. | Accept the policy; exclude cliché/guard-failed archive posts; keep all training artifacts git-ignored/local; do not redistribute the adapter publicly without a policy check on the real-person persona names. |
| Q5 | **Blind-read budget.** How many posts and how many readers? Proposal: 120 assignments per arm, JR reads primary sheets (2-3 arms at Wave 1; 2 arms at Wave 2/4), one optional second reader on 30 posts for agreement; per-persona structural checks automated. | 120 x 1 reader is enough for direction; add the second reader only if two arms finish close (within ~10 points). Keep the existing `social_model_compare --score` tally. |
| Q6 | **Targets and public framing.** Confirm the provisional target bands in §2.1 (role bands, stock-phrase cap 2%/week, distinct archetype styles >=60%). Also: should public-facing pages carry a clear "simulated league / AI-generated" framing for EU AI Act transparency (research §3.5)? | Accept bands after seeing Wave 1 baseline, with wiggle for small n; add a short simulated/AI framing on the site (editorial responsibility stays with the project), not on every post. |
| Q7 | **First full live week.** P8-02's live half is still unmeasured because the national weekly slate had zero rows (P8_02_SOCIAL_MEASURE.md). Should the Wave 1/2 run include getting one full live week written and scored? | Yes if a live DB week is available; otherwise keep measuring on the frozen archival benchmark and mark the live gate open until the first full week runs. |
