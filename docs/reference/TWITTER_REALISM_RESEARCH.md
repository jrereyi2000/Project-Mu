# Twitter Realism Research: Mu's Agent Wire vs Real NFL Twitter (P8-02 redo)

> **Retired-API note (2026-12-16, `OPEN_DECISIONS` D49).** The paid Gemini Developer API was retired on 2026-12-16.
> The Gemini 3.8 Flash arm, pricing and blind-read numbers in this research (Gemini 46 / Muse 39 / GLM 35) are kept as
> dated historical measurements only; no live Gemini arm remains. Live benchmark arms are OpenCode Go (`glm-5.3-flash`,
> `deepseek-v4.1-flash`, `muse-spark-1.3-contributor`) or explicit local Ollama.

**Date:** 2026-12-16. **Session:** `twitter-realism-research` (`deepseek-v4.1-flash`, OpenCode Go, under `/builder`).
**Kind:** research only. No code, schema, database, or PC changes were made; the two deliverables are this file
and [`docs/not_started/TWEET_GENERATION_PLAN.md`](../not_started/TWEET_GENERATION_PLAN.md).
**Question (JR, via HANDOFF M-5102):** audit what Mu's tweets actually read like against real NFL Twitter, and
work out what it would take to make them realistic: more prompt scaffolding, few-shot/retrieval from real posts,
fine-tuning a small local model on NFL tweets, or another option. Decision is JR's; this file gives the evidence
and a recommended path, and the plan gives the build waves.

---

## 0. Bottom line

1. **The archived 2036 corpus fails all three P8-02 gates and reads as a formula.** 2,467 posts: median 45
   words, 61.8% cite 3+ numbers, only 60.6% distinct two-word openers overall (57.3% on REACTION). The same handful
   of phrases recur across the whole database: "aura" 170 posts, "cinema" 111, "tuddies" 96, "sick to my
   stomach" 94, "fraud" 47, "pure cinema" 76. The voice plan (2026-11-09) fixed the worst of this on paper, and
   the one recorded live week (15 posts) passed the opener and number gates, but that is 15 posts from 2 teams.
2. **The rewritten prompt over-corrected in the 20-assignment capture we have, and the current corpus is too
   small to call it.** In the 2035 week-9 capture (20 assignments x 3 models, prompts `new`, 2026-11-12), GLM-5.3-
   Flash, Gemini 3.8 Flash and Muse Spark produced **zero hashtags and zero emoji**, 85-100% no closing
   punctuation, 0-5% multi-line, and **zero questions** (real audit: 30% hashtags, 51% multi-line, 7% questions;
   emoji were not counted then). Median words fell to 13-24.5 (real 22). Some of that is sample mix (no insiders,
   no PICKS/HOT_TAKE/LIVE/QUARTER kinds, 13 of 20 fan reactions), so the first build step is a frozen,
   representative benchmark, not more guessing.
3. **The cheapest, highest-evidence levers are not fine-tuning.** On JR's blind read (`GLM_UNIFICATION_MEASUREMENTS.md`
   §8, 2026-11-12) Gemini 3.8 Flash scored 46, Muse Spark 39, **GLM-5.3-Flash 35 (last on 11 of 20)**; production
   runs GLM now for allowance (D3). The prompt pass that doc's §9 asks for is still owed. Our audit shows concrete
   prompt-level gaps: 40 archetypes share only 16 `post_style` tuples (13 archetypes share one template), the
   prompt contains no real style exemplars, and the model is left to invent "internet voice" from its prior.
4. **Fine-tuning on real NFL tweets is a poor first move, for three independent reasons.**
   - **Legal:** X's Developer Agreement (updated 2025-06-05) bars using the X API or X Content to fine-tune or
     train a foundation or frontier model (Grok excepted), and X's API is pay-per-use since 2026-02-06
     ($0.005 per post read, 3M reads/month cap). Scraped corpora are not a licence.
   - **Data:** there is no clean, modern, permissively licensed NFL-tweet generation corpus. The CMU NFL Tweet
     Dataset is 2010-2012 tweet **IDs** under CC BY-NC-SA 3.0 (non-commercial, needs hydration); Kaggle's NFL
     sentiment set is 3,701 posts from 6 teams over 25 days in Nov-Dec 2024, scraped, sentiment-labelled; TweetEval
     is a classification benchmark, not generation; Bluesky is technically open but the 2024 scrape wave drew a
     consent backlash and its own policy is no generative-AI training on user data.
   - **Economics/quality:** Mu writes only ~80-130 posts a week (~4,000-6,700 a year) and today pays **$0 cash**
     for them via the OpenCode Go allowance (~6-7k calls/year; at Gemini 3.8 Flash list price the capture cost
     $0.00475/post, ~$30/year, doubling to ~$60 in 2027). Fine-tuning saves a few tens of dollars a year at the
     price of running and re-training a model. The research on style LoRAs is promising but small-scale, and
     the strongest evidence for LoRA beating in-context examples is on *narrow labelled tasks*, not on
     192-account open-ended voice.
5. **Recommended path (gated, cheapest first):**
   - **Wave 1:** frozen representative benchmark (all 20 kinds, every role), baseline of the current prompts and
     the three live models (Gemini 3.8 Flash / GLM-5.3-Flash / Muse Spark); JR blind read. Decide the model
     route on voice, not on allowance alone.
   - **Wave 2:** prompt scaffolding v2: per-archetype `post_style` expansions (emoji/newlines/questions/hashtag
     policy), a **curated style bank** (authored style cards / few-shot examples, retrieved by kind+archetype,
     never raw real tweets), a cliché stoplist from this audit, a per-post format sampler for natural variety,
     and a better reply pass. Measure with the same blind sheet and an extended structural report.
   - **Wave 3 (spike):** automated prompt optimization (DSPy/GEPA-style reflection over the frozen eval set),
     human-in-the-loop; promote only on held-out wins.
   - **Wave 4 (optional, gated on Wave 2/3 plateau):** LoRA/QLoRA on a 12B-class open model (Gemma 4 12B,
     Apache 2.0, fits the RTX 5070 Ti 16 GB via 4-bit QLoRA) trained **only on Mu-owned or synthetic data**
     (vetted archive, live approved weeks, neutral->voice rewrite pairs), compared blind against the
     prompt-optimized hosted baseline. Add DPO/GRPO preference tuning only if the SFT plateau and human
     preference pairs exist.
   - **Never:** train on X content; paste real users' posts into prompts or a repo.

---

## 1. Method and data (what could and could not be measured)

| Source | What it is | Use here |
|---|---|---|
| `backup_latest.sql` (repo root, 2026-10-29 dump) | `news_feed` rows: **2,467 TWEET rows**, all `Agent Wire`/`Agent Wire Local`, seasons 2035 (591) and 2036 (1,876). Same counts as the P8-02 baseline (`P8_02_SOCIAL_MEASURE.md`), i.e. the **pre-rewrite archive** (older prompt). | Structural audit and cliché counts (all 2,467; 2036 slice quoted where comparable to the report). |
| `captures/social_compare/2035_w9_20261112_125730.json` | 20 sampled 2035 week-9 assignments written by `gemini-3.8-flash`, `glm-5.3-flash`, `muse-spark-1.3-contributor` with `prompts: new` (the current writer), 2026-11-12. Includes raw JSON, text, usage, problems, calls. | **Current-prompt** structural sample (60 posts) and model token/time/cost comparison. |
| `docs/reference/P8_02_SOCIAL_MEASURE.md` | Live 2026 week-2 Agent Wire (15 posts, 9 accounts, 2 teams) measured 2026-11-13. | What a live week currently looks like (opener 15/15, forward 2/15, 3+ numbers 0/15, median 21 words, mean 0.47 numbers/post). |
| `AGENT_WIRE_VOICE_PLAN.md` §2.7 (2026-11-02) | Real-X audit: 371 posts read on X during MNF Week 8 plus ~5 recent posts each from 14 named accounts, readers' measurements. | Real-tweet structural norms (author's own manual count; emoji rendered as images and not counted). |
| `docs/reference/GLM_UNIFICATION_MEASUREMENTS.md` §4, §5, §8, §9 (2026-11-12/13) | 6/6 JSON parse on GLM, blind 3-way read of the 20 posts (Gemini 46 / Muse 39 / GLM 35), thinking-token share. | Model-route evidence and what prompt work is already owed. |
| Kollrack, Arnold, Dodds, Danforth, *The triumphs and tragedies of fandom: Emotional arcs in NFL tweets*, arXiv:2607.18461v1 (20 Jul 2026) | 2011-2014 NFL regular-season tweets from Twitter's Decahose (10% sample), collected by team/game hashtags, ~1,500 tweets per team per season; sentiment arcs around kickoff, halftime, final whistle. | Recent peer-style evidence that NFL fandom on X is **event- and hashtag-organised** and has measurable in-game emotional arcs. |
| Live PostgreSQL (`madden_2036`, `madden_mu2026`) | **Not reachable from this session's WSL box** (TCP 5432 connection refused; no server process). | No live query was run. The archive dump and the committed capture were used instead; the plan's Wave 1 runs against the real DB on PC-1. |

**Caveats that bound every conclusion below.** (a) The 2,467-post archive is pre-rewrite; it describes what
Mu *was* and remains the reproduction baseline, not the current prompt's output. (b) The current-prompt sample
is 20 assignments per model (60 posts total), covering only 6 kinds (REACTION 10, PERFORMANCE 3, BEAT 2,
PREVIEW 2, REPLY 2, MEME 1) and 6 archetypes (13 DIE_HARD_FAN, 2 LOCAL_BEAT_REPORTER, 1 each JJ_WATT,
FORMER_PLAYER, BANDWAGON_FAN, BERRY, NFL_MEMES); insiders, stats desk, aggregator, trades, injuries, PICKS,
HOT_TAKE, SEASON_CALL, LIVE_MOMENT, QUARTER_UPDATE are absent. Zero hashtags/emoji in the sample is therefore a
signal, not a full-population estimate. (c) The real-tweet audit is a 371-post manual count from one night plus
profiles, not a stratified probability sample. (d) The existing gates measure three things; they do not measure
voice, emoji, formatting or cliché use.

---

## 2. What Mu generates today (code and config audit)

### 2.1 Architecture in one paragraph

A weekly social run plans 80-130 assignments (`newsroom/social_desk.py`, `week_mix` from
`newsroom/config/social_desk.json`: base 80, +4 per tier-1 buzz, +6 per tier-2, +3 per trade, +2 per one-score
game, +5 playoff, clamp 80-130, ±25% seeded jitter), with event-driven reactions/shares/beat notes and the rest
split by `mix_weights`. Each assignment names an account, a kind, a subject, a 1-3-item `focus` and a facts packet
built from stored data *before* Week N. Writing is one LLM call per post (`newsroom/social_writer.py`,
`build_post_prompt` -> `write_post`, temperature 0.9): system prompt = persona (voice, sliders, traits, sampled
views, formats habits, signature moves) + `post_style` (length/numbers/case/punctuation/hashtags/profanity/
off_topic) + identity + memory + relationship biases + `SOCIAL_RULES`; user prompt = `POST TYPE`, task
instruction (`KIND_INSTRUCTIONS`), sampled `SHAPE`, optional angle, parent post for replies, `FOCUS` facts and
the full `FACTS` JSON, then `OUTPUT_CONTRACT` (JSON `{text, about, picks, calls}` when the kind allows picks/calls).
`clean_post` strips links/markdown, enforces 280 chars and at most 2 hashtags, flags Madden/OVR mentions, fantasy
after the season, ungrounded dollar amounts, and "trade happened" wording on rumors; `too_similar` (word-trigram
Jaccard vs the week's corpus and the account's last 15, plus exact first-three-words match within the same kind)
triggers **one** rewrite. `newsroom/personas.py:812` renders persona views by a seeded shuffle; 40 archetypes in
`agent_personas.json` cover ~201 accounts in `agent_accounts.json`. `newsroom/social_publish.py` builds the prompt
(`_Writer.prompt`), runs 5 workers, saves to `news_feed` with simulated `posted_at`, computed engagement and
hashtags, then runs the reply pass (`social_desk.plan_replies`: rivals/foils/same-team fans reply to the most-liked
posts, with a seeded ~1-in-3 quote-post flag) and deterministic trends. The configured model is
`glm-5.3-flash` on OpenCode Go (`social_desk.json`; D3, 2026-11-13), with `model_by_kind` empty.

### 2.2 Structural comparison: real X vs archive vs current capture vs live week

| Metric | Real-X audit (371, Nov 2026) | 2036 archive (1,876; pre-rewrite) | Current prompt GLM-5.3-Flash (20) | Gemini 3.8 Flash (20) | Muse Spark (20) | Live 2026 W2 (15, GLM) |
|---|---:|---:|---:|---:|---:|---:|
| Median words | 22 (q1 12, q3 39) | 45 | 24.5 (13-48) | 15.0 (9-32) | 13.0 (8-26) | 21 |
| No closing punctuation | 75% | 44.0% | 85% | 85% | 100% | n/a |
| Multi-line | 51% | 30.8% | 0% | 0% | 5% | n/a |
| Any digit | 49% (fans far fewer) | 92.8% | 95% | 60% | 40% | n/a |
| Cites 3+ numbers | gate ≤15% | 61.8% | 15% | 0% | 0% | 0% |
| Hashtag | 30% (mostly media) | 5.7% | 0% | 0% | 0% | not recorded |
| Emoji (post has one) | not counted (images) | 37.9% | 0% | 0% | 0% | not recorded |
| All-caps word (3+ letters) | 14% | 49.2% | 25% | 75% (incl. acronyms) | 50% | n/a |
| Question mark | 7% | 22.5% | 0% | 0% | 0% | n/a |
| Median numbers/post | 49% have any | 3.0 mean 3.35 | n/a | n/a | n/a | mean 0.47 |
| Distinct 2-word openers | n/a | 60.6% overall; REACTION 57.3% | not measured | not measured | not measured | 15/15 = 100% |

Notes: the "No closing punctuation" for the archive is the quality report's `no-end%` over 2036 (REACTION 51.6%,
REPLY 74.1%, BEAT 0%, BEAT_INJURY 0%, SHARE 15.4%); by group the archive's fan no-end was 43.2% (56.8% ended with
punctuation), pundit 80%, bandwagon 6.1%, beat 92.3%. The old archive is *not* uniformly wrong in shape: beat
reporters and injury notes correctly used proper sentences and almost no emoji; the failure was the giant
formulaic middle (fans, bandwagon, reactions, comparisons) plus repetition. The current capture's 0% emoji and 0%
hashtag is surprising mainly because 13 of 20 were fan reactions, where the old archive had 43.9% emoji and 15.4%
hashtags. That is the single clearest sign the rewritten prompt's `post_style` lines are being read as
"no emoji, no hashtags, no punctuation" rather than as optional habits.

### 2.3 Voice and repetition audit (the archive, 2,467 posts)

**Phrase monoculture.** Counts across the whole archive (case-insensitive substring): `aura` 170 posts (6.9%),
`cinema` 111 (4.5%), `pure cinema` 76 (3.1%), `tuddies` 96 (3.9%), `sick to my stomach` 94 (3.8%), `fraud` 47,
`zero aura` 29, `cooked` 25, `receipts` 8, `all-time` 39, `clutch gene` 12, `not even close` 10, `on another
planet` 9, `different sport` 4, `expeditiously` 13, `coaching malpractice` 8. Top REACTION openers: `hand me the`
(17), `my living room` (9), `all that noise` (4), `go ahead and` (4). The by-kind numbers show where it lives:
REACTION 99.6% contain a digit and 90.4% contain 3+, BAD_GAME 65.7% 3+, COMPARISON 86.5%, PLAYER 92.5%
(n=160), TEAM_STORY 92.0%, MEME 90.7%; the old replies were 43-word paragraphs (94.5% with digits, 58.1% with
3+), 75.4% with emoji, and all 329 start with `@handle` but read like condensed essays rather than quick dunks.

**Examples of the formula (archive, synthetic Mu posts):**
- "Down 28-3 at halftime on national TV. I swear to god I have watched this exact horror movie every single
  year of my life. ... Back to 4-4 and I feel physically sick right now." (DIE_HARD_FAN)
- "X is playing a completely different sport than the rest of the league right now 🐐🔥 41-17 blowout and bro
  barely broke a sweat. ... nobody on earth has this kind of aura 🚀🏆" (BANDWAGON_FAN)
- Two-paragraph template with a blank line before a second paragraph: "… / / Alice did X. ..." appears in 25.4%
  of all posts and 53.2% of REACTIONs (the old writer seemed to encourage a line break before a kicker sentence).

**Persona collapse in the config.** 40 archetypes map to **16 distinct `post_style` tuples**; the largest group
is **13 archetypes sharing one identical style** (`length [15,45], numbers [1,2], plain sentence case, end
punctuation optional, hashtags [0,1]`) and 15 archetypes share the same `[15,45]` length range. Families like
ESPN, THE_ATHLETIC, BARNWELL, SANDO, JOYNER, ROSENTHAL, CHADIHA, HERBSTREIT, KIMES, WINGO, CLARK, EISEN,
ROUNDTABLE_PANEL are configuration-identical apart from their short bio/voice line; `post_shapes` weights are
identical across all 15 too. The 2026-11-09 voice plan expanded kinds and rules but left the style layer
largely templated, and the current prompt is still one call with no examples.

**Current-prompt capture observations (GLM-5.3-Flash, 20 posts).** Terse lowercase fragments, often strong ("up
27-0 at HOME and we lose it. this one's gonna sit in my stomach all week. worst loss I can remember"), but:
- zero emoji, zero hashtags, zero questions in 20 posts (all three models);
- almost no multi-line posts (0/20 GLM and Gemini, 1/20 Muse);
- fan reactions still open with an "I/we + state" emotional declaration and often re-use an emotional phrase
  ("hurt like the old days", "never learn", "heart is shot");
- beat reporters write clean but generic analytical paragraphs ("One note from the week: ... That trust showed
  up Sunday."), not the dateline/source/quote texture of a beat writer's feed;
- the two replies read like complete, polite sentences rather than quick banter, and both @-mention the parent;
- all 20 GLM outputs passed the guards (0 problems, 0 rewrites), which confirms that **the existing guards do not
  measure realism**; a post can be perfectly safe and still sound like a model.

**What the audit cannot say.** Whether PICKS/HOT_TAKE/SEASON_CALL/LIVE_MOMENT/QUARTER_UPDATE and insider kinds
read well now; whether the live 2026 corpus will show hashtags/emoji once insiders, stats, aggregator and team
accounts get sampled; how a bigger model or a different route behaves on the same frozen benchmark. Wave 1 of
the plan answers these.

### 2.4 Gaps vs real NFL Twitter, ranked by expected realism lift

| # | Gap | Evidence | Fix class |
|---|---|---|---|
| G1 | No **style exemplars**: the prompt describes voice in adjectives and asks the model to invent tweets from its prior, so it falls back on clichés. | archive phrase monoculture; current capture still generic | curated style bank / retrieval (Wave 2) |
| G2 | **Style templates shared across archetypes** (16 tuples for 40 archetypes; 13 identical). | `agent_personas.json` | prompt/config expansion + persona-specific exemplars (Wave 2) |
| G3 | `post_style` has no **emoji/newline/question** controls; models collapse to "clean short text". Real feeds mix micro-text, line breaks, hashtags by role, emoji for fans/memes, questions, caps. | current capture 0 emoji/hashtags/questions; real 30% hashtag/51% multiline/7% question/14% caps | prompt/format sampler (Wave 2) |
| G4 | **Model route**: GLM trails Gemini and Muse on JR's blind read; the `GLM` prompt pass is owed. | `GLM_UNIFICATION_MEASUREMENTS.md` §8-§9 | frozen-set model A/B (Wave 1) |
| G5 | **Replies** are essays; reply graph is shallow (one pass, seeded roles), no recurring banter, no short second-replies. | archive REPLY 43 words median, 94.5% digits; current capture 2/2 polite paragraphs | reply pass plan + kind instructions (Wave 2) |
| G6 | **Stock-phrase guard absent**: `clean_post` catches money/rumor/markdown but not "aura"/"sick to my stomach". | archive counts above | cliché stoplist / metric / one-rewrite flag (Wave 2) |
| G7 | **Fact packet pulls toward box scores**: old prompt full FACTS without a focus filter; new focus helps, but beat/injury/insider kinds need numbers and fan kinds almost never do. Role-specific number budgets are not modelled. | 2036 REACTION 90.9% 3+ numbers; live 0%; capture 0-15% | per-role number policy in `post_style` + kind instructions (Wave 2) |
| G8 | **Evaluation blind spot**: gates cover only openers/forward/3+ numbers; no emoji/hashtag/multiline/question/cliché/persona-separation metric; frozen benchmark absent. | `tools/social_quality_report.py` | Wave 1 evaluation harness |

---

## 3. Deep internet research (Dec 2026)

All URLs were fetched on **2026-12-16**; publication dates are given where the source states them. Claims from
vendor blogs are marked as such and treated as estimates, not measurements.

### 3.1 Platform data and terms: what may legally be used to learn NFL-tweet style

**X terms ban the training use.** X's Developer Agreement was updated on **2025-06-05** to add a restriction
against using "the X API or X Content to fine-tune or train a foundation or frontier model" (Grok excepted)
(TechCrunch, 2025-06-05, https://techcrunch.com/2025/06/05/x-changes-its-terms-to-bar-training-of-ai-models-using-its-content/;
X's own restricted-use page, fetched 2026-12-16, https://docs.x.com/developer-terms/restricted-use-cases, states
"at this time, X prohibits any use of the X APIs and/or X Content to fine-tune or train a foundation or frontier
model with the exception of Grok"). Even if a small LoRA is arguably not a "foundation or frontier model", the
same policy prohibits scraping for redistribution, and the practical reading for a project is: **do not fine-tune
on X content and do not put scraped tweets in the repo.**

**X API access is metered now.** Pay-per-use launched **2026-02-06** (X Developers announcement,
https://devcommunity.x.com/t/announcing-the-launch-of-x-api-pay-per-use-pricing/256476; the legacy free tier
ended for new developers, only Public Utility apps keep free scaled access). Current rates (https://docs.x.com/x-api/getting-started/pricing,
fetched 2026-12-16): **$0.005 per Post read**, $0.010 per User read, **$0.015 per Post created** ($0.20 if it
contains a URL), owned reads $0.001; pay-per-use capped at **3M Post reads per monthly billing cycle**, beyond
that Enterprise (price unpublished). A 10,000-post corpus would cost $50, 100,000 cost $500, 1,000,000 cost
$5,000 — before curation waste, and still unusable for training under the terms. Redistribution is limited (up to
50,000 hydrated posts per recipient per day, not public; academics may redistribute unlimited IDs for
non-commercial research).

**Existing datasets are old, small, encumbered, or not generation corpora.**

| Dataset | Date / size | Licence / status | Fit for style training |
|---|---|---|---|
| CMU **NFL Tweet Dataset** (Sinha, O'Connor, Dyer, Gimpel, Smith; *Predicting the NFL using Twitter*, ECML/PKDD MLSDA 2013) — https://cs.cmu.edu/~ark/football | 2010-2012 NFL seasons; **tweet IDs** aligned to games/teams | **CC BY-NC-SA 3.0**, non-commercial | Old, IDs only (hydration cost + X terms), non-commercial. Not recommended. |
| Kaggle **NFL Twitter Sentiment Analysis** (cammyc) — https://www.kaggle.com/datasets/cammyc/nfl-twitter-sentiment-analysis; HF mirror `haoxianc/cammyc_nfl-twitter-sentiment-analysis` | **3,701 labelled posts**, 2024-11-23 to 2024-12-17, **6 teams** (DEN, IND, CLE, JAX, KC, DET) | page tags MIT, but scraped with Selenium; page itself warns to comply with platform ToS | Tiny, 6-team, sentiment task. Too narrow and legally grey. |
| **TweetEval** (Barbieri et al., Findings EMNLP 2020) — https://arxiv.org/abs/2010.12421, https://huggingface.co/datasets/cardiffnlp/tweet_eval | 7 classification tasks | per-subset licences; points to X terms | Classification benchmark, not a tweet generation corpus. |
| `huggingtweets/nfl` — https://huggingface.co/huggingtweets/nfl | 3,250 downloaded / 2,150 kept tweets from @nfl | model/data card for one account | Single-account 2k tweets, no licence clarity. Not suitable. |
| **Bluesky firehose/Jetstream** public data; e.g. `bluesky-community/one-million-bluesky-posts` (Nov 2024) | 1M public posts from the firehose | creator **removed the data after a consent backlash** (80.lv, 2024-12-05, https://80.lv/articles/ai-machine-learning-models-may-be-training-on-your-bluesky-posts; 404 Media); later 2M/8M/298M scrapes reported; Bluesky says it does not train generative AI on user data | Technically open, but consent/curation/privacy problems and no guarantee for third-party posts. Not needed for Mu. |
| **Mu's own data**: `news_feed` Agent Wire posts (2,467 archived + 15 live + 80-130/week going forward) | ~4,000-6,700/year of fully owned, fictional-league text | Mu owns it; no third-party ToS/privacy | **Best legal and stylistic base** for any local training or style-card work, provided old-archive clichés are filtered out. |

**Takeaway:** there is no "just download 100k NFL tweets" move that is legal, modern and clean. The realistic
data assets are Mu's own approved posts plus synthetic style pairs; a LoRA trained on those learns the *ideal
Mu tweet* style, not X's current slang — which is arguably what the league wants.

### 3.2 The strategic question: prompt/scaffolding vs retrieval/few-shot vs fine-tuning

The 2025-2026 literature has converged on an ordering rather than a binary:

- **Automated prompt optimization has become a first-class tool.** GEPA (Agrawal et al., "GEPA: Reflective Prompt
  Evolution Can Outperform Reinforcement Learning", arXiv:2507.19457, ICLR 2026 Oral) reads full execution traces,
  reflects in natural language, edits prompts, and keeps a Pareto frontier; the paper reports +6 points on average
  and up to +19 over GRPO across six benchmarks with up to 35x fewer rollouts. A 2026-04-30 evidence review
  (LLM Stats, "Is Fine-Tuning Better Than Prompt Engineering in 2026?", https://llm-stats.com/blog/research/fine-tuning-vs-prompt-engineering-2026)
  sums the 2025 work: start with prompt optimization (DSPy/GEPA/MIPROv2), add SFT for format/small-model
  distillation, add RL only with real verifiers; prompt caching moved the fine-tuning cost breakeven for
  mid-volume workloads far to the right. BetterTogether (Soylu, Potts, Khattab, arXiv:2407.10930) showed
  alternating prompt and weight optimization beats prompt-only by up to ~6% and weight-only by up to ~60% on
  Mistral-7B/Llama-2-7B/Llama-3-8B reasoning and classification pipelines.
- **But task shape flips the answer.** A matched comparison published **2026-12-03**
  (Spiegelhalter, Franke, Hutter, "When Does Fine-Tuning Overtake Prompting? An Accuracy and Cost Analysis of
  Small Language Models on Narrow Tasks", arXiv:2612.05231v1) tested Qwen3 0.6B/1.7B/4B on 17 narrow tasks with
  5-200 labelled examples: **in-context learning saturated at 25-50 examples; LoRA kept improving and overtook
  all ICL strategies at roughly 50 labelled examples on average** (reliably only from 100 on the 4B model);
  **GEPA, as configured, was not competitive**; merged-adapter LoRA was cost-optimal once data existed. The
  authors flag that 14 of 17 tasks were template-like synthetic data and that capability loss was not measured.
  Lesson for Mu: prompt optimization has the strongest evidence on open-ended/agentic tasks, LoRA on narrow
  labelled tasks; a tweet-voice task with 192 personas and strict facts is neither, so the only honest answer is
  an empirical A/B after the evaluation harness exists.
- **SFT memorises, RL generalises** (Chu et al., arXiv:2501.17161, ICML 2025) is a warning for any later
  preference-tuning stage: SFT alone tends to overfit the training distribution (for Mu: bake in the archived
  clichés if trained on unfiltered 2036 posts).
- **Style-specific results are encouraging but small.**
  - *InMyStyle* (Chakravorty, arXiv:2607.29238, submitted 31 Jul 2026): per-user style rewriting with rank-8 LoRA
    on Qwen2.5 0.5B-7B, trained from helper-LLM-generated pairs; composite score plateaued across model sizes
    (0.689-0.695); in 400 LLM-judge ratings AI-ness fell >20%, but authorship classifier probabilities stayed
    near the decision boundary (0.51-0.53) and "stylometric improvement [was] near zero" — it naturalised more
    than it recovered a personal voice. Single-user case study.
  - `IITBGoutam/phi3-writing-style-lora` (GitHub, 2026, https://github.com/IITBGoutam/phi3-writing-style-lora):
    a 3.8B Phi-3 LoRA trained on **75 style samples** via neutral->voice rewrite pairs beat few-shot-prompted GPT-5
    by +0.12 SBERT cosine similarity (0.58 -> 0.70) against held-out samples. No human evaluation, n=75, same
    corpus family — a signal that paired rewrite construction can make small data useful, not a benchmark.
  - *RL-TweetGen* (Chitrakala & Pavithra, J. Theor. Appl. Electron. Commer. Res. 20(3):218, **26 Aug 2025**,
    https://doi.org/10.3390/jtaer20030218): LoRA on Llama-3.1-8B, Mistral-7B-Instruct and DeepSeek-7B with 2,134
    NFT tweets plus an engagement predictor and RL; reported BLEU 0.2285 and BERT-F1 0.8155. Narrow commerce
    domain, lexical/semantic metrics only, no human read — not evidence for 192 football voices.
  - **PersonaGym** (Samuel et al., arXiv:2407.18416; Findings of EMNLP 2025) evaluated 10 LLMs on 200 personas and
    10,000 questions across Expected Action, Linguistic Habits, Persona Consistency and Toxicity Control; model
    size/recency did not guarantee persona fidelity. Persona separation is hard even with the best hosted models,
    and needs per-persona evaluation.
- **Practical synthesis.** For Mu's volume and constraints the evidence supports: (1) fix the eval and model
  route; (2) prompt scaffolding + curated retrieval/few-shot style cards + deterministic diversity sampling;
  (3) automated prompt search on top; (4) only then a small, owned-data LoRA distillation, judged by humans.

### 3.3 Feasibility on Mu's hardware (RTX 5070 Ti 16 GB, WSL2/Windows, Ryzen 7 9700X, 24-32 GB DDR5)

`docs/reference/PC_HARDWARE.md`: RTX 5070 Ti 16 GB, Windows 11 for Madden / WSL2 for Mu. `OPEN_MODEL_RESEARCH.md`
(2026-10-28) and `V3_STUDIO_PLAN.md` §10 already map the local-model tier; nothing has been trained or
benchmarked on the PC yet (V3 §10: only a one-input smoke test exists).

**VRAM for fine-tuning.** Unsloth's published minimums (fetched 2026-12-16,
https://unsloth.ai/docs/get-started/fine-tuning-for-beginners/unsloth-requirements): QLoRA 4-bit: 3B 3.5 GB, 7B
5 GB, 8B 6 GB, 11B 7.5 GB, **14B 8.5 GB**, **27B 22 GB**; LoRA 16-bit: 7B 19 GB, 14B 33 GB. An independent
RTX 5070 Ti 16 GB test (dev.to/izdravkov, republished with numbers 2026-10-28,
https://teckdeck.io/posts/lora-on-a-16-gb-card-what-fits-and-what-does-not) found a 7B LoRA peaked at 11,897.9
MiB, while a 14B run spilled to 22,189.8 MiB and slowed from 0.4 s to 21.7 s per step; gradient checkpointing
was 59% slower and did not make 14B fit. Their test was 16-bit LoRA; QLoRA (4-bit) changes the budget, but the
safe conclusion on 16 GB is: **QLoRA on 7B-12B (possibly 14B at batch 1, short sequence, gradient checkpointing)
is the practical tier; 27B+ is not.** With Mu's short examples (<= ~300 tokens of FACTS + output, seq 512-1024,
batch 1-2, gradient accumulation 8-16), a 12B QLoRA run is realistic.

**Candidate bases as of December 2026** (licences/weights confirmed in `OPEN_MODEL_RESEARCH.md` and Dec 2026
roundups; all need a real trial on the PC):

| Candidate | Params / licence | Fits 16 GB? | Notes |
|---|---|---|---|
| **Gemma 4 12B** (Google, released **2026-06-03**, Apache 2.0; Google Developers Blog, https://developers.googleblog.com/gemma-4-12b-the-developer-guide/) | 12B dense multimodal, encoder-free; Q4_0 ~6.7 GB (aiprimetech, 2026-12-03) | **Yes** — marketed for 16 GB GPU laptops; Unsloth/TRL QLoRA supported; Google's QLoRA guide puts rank 16/alpha 16-32 for tone/format, rank 32 for domain, all 7 linear projections (https://gemma.ai/tuning/qlora/) | **First choice** for a Mu QLoRA experiment. |
| Ministral 3 8B / 14B (Mistral, Apache 2.0) | 8B/14B | Yes (Q4 downloads 6.0/9.1 GB) | Viable alternative, 14B QLoRA tight. |
| Qwen3.8-27B (Qwen, Apache 2.0, released 2026-08-14; 262K native context) | 27B dense | Inference ~3.5-bit; **QLoRA needs ~22 GB** (Unsloth table) -> does not fit 16 GB training | Strongest dense creative candidate for hosted/inference, not for local QLoRA. |
| Gemma 4 26B-A4B (Apache 2.0, MoE 4B active) | 26B / 4B | Q4 14.4 GB inference; MoE QLoRA ~21 GB per gemma.ai MoE guide | Not for 16 GB training. |
| Qwen3.6-35B-A3B, Nemotron 3 Nano 30B, gpt-oss-20b (Apache 2.0 / NVIDIA / Apache 2.0) | MoE | Inference with CPU-expert offload (llama.cpp `--n-cpu-moe`) or fits (gpt-oss 13-16 GB) | Good local inference options; MoE fine-tuning on 16 GB is not established. gpt-oss prose is flat (`OPEN_MODEL_RESEARCH.md`). |
| LFM2.5-24B-A2B (LFM Open License v1.0), LFM3-1.7B | MoE / tiny | Inference yes | Not style-training candidates. |

**Serving a LoRA.** Ollama **removed `ADAPTER`/LoRA support in September 2026** (v0.34.1 `ollama create`
rejects adapters; see https://koishiai.com/en/tutorials/fine-tune/ch05-deploy and
https://khadim.tech/blog/ollama-lora-adapters). The working paths are: merge the adapter into a 16-bit base
(needs ~24 GB host RAM for 12B bf16, doable on 24-32 GB but tight; or use llama.cpp's `export-lora` on the base
GGUF) -> convert/quantise to GGUF -> run with Ollama/llama.cpp; or keep the adapter separate and serve with
`llama-server --lora` or vLLM `--enable-lora` (best if multiple personas adapters are ever wanted).

**Expected speed and cost (estimates to measure).** Third-party 2026 reports put a 16 GB 5070 Ti at ~90-120+
tokens/s for 7B-14B Q4 models (Compute Market, 2026, vendor blog). A 100-120 post week at ~120 output tokens
each is ~12-15k generated tokens, roughly **2-4 minutes of local generation per week** once the model is
resident. Training a 2,000-5,000-example QLoRA set (roughly one epoch over ~0.5-1.5M tokens) should take on the
order of **minutes to about an hour** on the 5070 Ti with Unsloth/TRL (estimate; HPO sweeps multiply it). So the
bottleneck is **not** compute — it is obtaining enough high-quality, approved voice examples and proving a
realism lift a human can see. Also note the GPU is shared with Madden: train when Madden is closed, as
`V3_STUDIO_PLAN.md` §10.5 requires.

### 3.4 Evaluation: the hard part

- **Human blind reading is the only reference Mu trusts for voice.** Mu already has the protocol: JR's blind
  week-2 read (P8-03, 15 posts, passed) and the 2026-11-12 blind 3-way read of 20 week-9 posts (Gemini 46, Muse
  39, GLM 35, one reader). The plan should scale this: 80-120 assignments per comparison, per-item randomized
  A/B order (the existing `social_model_compare.py` blind sheet does this), text only (no handles/archetypes),
  tie allowed, pre-registered rubric, and a second reader on a subset if JR wants an agreement estimate.
- **LLM-as-a-judge is useful for triage, dangerous as the verdict.** Surveys document position, verbosity and
  self-preference biases (Gu et al., "A survey on LLM-as-a-judge", 2026, https://www.sciencedirect.com/science/article/pii/S2666675825004564;
  Wataoka et al., "Self-Preference Bias in LLM-as-a-Judge", NeurIPS 2024 / arXiv:2410.21819). A 2026 study of
  rubric-based judges found systematic position bias toward particular score options (arXiv:2602.02219,
  "Am I More Pointwise or Pairwise? Revealing Position Bias in Rubric-Based LLM-as-a-Judge"). Most directly,
  Tutone, Franceschelli & Musolesi, "The Limits of Automatic Evaluation of Creativity in Large Language Models"
  (arXiv:2608.23705, 24 Aug 2026) found LLM judges systematically preferred AI-generated stories and that
  objective automatic metrics had near-zero correlation with human creativity ratings. (We excluded
  arXiv:2606.19544 from citation: arXiv admin withdrew it on 2026-11-03.) If used at all, a judge must run on a
  different model family from the generator, swap A/B order and average, control for length, be validated against
  the human-rated subset, and never override JR.
- **Structural metrics are cheap and already half-built.** `tools/social_quality_report.py` measures distinct
  two-word openers, within-week trigram overlap, forward-looking share, 3+ number share, median words, no-end
  punctuation, kind mix, posts per account, persona spread, gates with archived baseline, and runs offline on
  `--sample` JSON (this session ran it on the backup sample: 1,876 posts, all three gates FAIL on 2036, matching
  the baseline). It does **not** yet measure emoji, hashtags, multi-line, questions, all-caps, cliché phrases,
  or role-specific distributions; the plan extends it in a separate tool.
- **What good looks like.** Not "every post has 2 emoji": real feeds vary by role. The audit's numbers are
  endpoints: fans/memes can be fragments, lowercase, emoji, double newlines, no punctuation; beat writers and
  insiders write sentences, periods, team hashtags sometimes; analysts write 15-45 words; pundits are short and
  loud but not all caps every time. Targets should be banded per role, and a low signal-to-noise metric like
  "share of posts containing a stock phrase" is more actionable than a vague style score.

### 3.5 Compliance and policy notes

- **X terms:** do not scrape X, do not train on X content, do not commit real posts.
- **EU AI Act, Article 50** (applies from **2026-08-02**; https://artificialintelligenceact.eu/article/50/):
  providers of AI systems generating synthetic text must mark outputs machine-readable and detectable as
  AI-generated "as far as technically feasible"; deployers publishing AI-generated text "with the purpose of
  informing the public on matters of public interest" must disclose it unless the content had human review or
  editorial control with a person holding editorial responsibility; the deepfake-disclosure duty covers
  image/audio/video and is more lenient for evidently fictional/artistic works. Mu is a simulated fictional
  league; the practical policy is to keep editorial responsibility recorded (the project does), keep content
  clearly framed as a simulation on public-facing pages, and avoid presenting Agent Wire as real-world news.
  This is an engineering note, not legal advice.
- **Data minimisation:** a public post being visible is not consent to be a training corpus (the Bluesky 2024
  controversy); Mu's own text avoids the issue entirely.

---

## 4. Options compared

Scores are qualitative judgements from the evidence above; effort is for a single DeepSeek builder session
unless noted.

| Option | Realism potential | Evidence | Data / legal | Feasibility here | Effort / cost | Verdict |
|---|---|---|---|---|---|---|
| **A. Prompt scaffolding v2** (style directives, per-role format sampler, cliché stoplist, reply instructions) | High (fixes G2/G3/G6/G7) | Direct changes to measured gaps; prompt-only tasks show big slack (GEPA/LLM-stats) | None | Very high | 1 unit, ~1-2 days | **Do first (Wave 2)** with B |
| **B. Curated style bank / few-shot retrieval** (authored style cards, retrieved by kind+archetype+topic tags; never raw real tweets) | High | Few-shot examples are the oldest proven steering device; Mu's capture shows no examples yet; InMyStyle/phi3 show paired style examples transfer to small models too | Mu-authored cards: no legal issue | Very high | 1 unit + ongoing card curation | **Do with A (Wave 2)** |
| **C. Model route / per-kind routing** (Gemini 3.8 Flash vs GLM-5.3-Flash vs Muse Spark) | High immediate | JR blind read: Gemini 46 > Muse 39 > GLM 35; GLM was chosen for allowance, quality re-read owed | None | Existing `social_model_compare.py` | Zero build; small spend (cap $1/run) or Go allowance | **Decide in Wave 1** (JR) |
| **D. Automated prompt optimization** (DSPy/GEPA/MIPROv2 reflective edits over frozen benchmark) | Medium-high | GEPA +6 to +19 over GRPO; but Dec 2026 narrow-task study found GEPA not competitive there | Frozen eval set (human scores or rubric) | Medium; needs eval harness and API budget | 1 spike, days | **Wave 3 spike**; promote only on held-out blind win |
| **E. LoRA/QLoRA on owned+synthetic data** (Gemma 4 12B, QLoRA 4-bit) | Medium-uncertain | Narrow-task LoRA wins at ~50+ examples (12/2026); style LoRAs show gains but no human eval; SFT can memorise clichés | Owned Mu data + synthetic pairs; no X content | **Yes on 16 GB** (Gemma 4 12B; Unsloth/TRL; merge+GGUF) | 1 unit + training runs (minutes-hours each) + eval | **Wave 4, gated** on Wave 2-3 plateau |
| **F. DPO/GRPO preference tuning** | Uncertain (incremental over E) | SFT memorises/RL generalises (arXiv:2501.17161); GRPO fits 17B in 15 GB per Unsloth claims; needs reliable reward/judge | Needs 500-2,000 human or judge preference pairs | Possible but immature for voice | High; judge cost, instability | **Only if E plateaus and JR wants** |
| **G. Post-generation critic / rerank** (sample k, score with rubric/judge, keep best; or one refine pass) | Medium | Self-refine and best-of-n work but add calls and can flatten voice; judge biases apply at selection too | Eval rubric | Easy to bolt on; k× latency/cost | Medium; 2-5× calls | Optional for high-stakes kinds (insider/injury/contract) only |
| **H. Fine-tune on real NFL tweets (X/CMU/Kaggle)** | Uncertain | Domain SFT helps narrow formats (RL-TweetGen), not shown for persona array | **X ToS bans training; CMU non-commercial old IDs; Kaggle 3.7k/6-team scraped** | Legal/data blockers | Would still need hydration/cleaning | **Do not do** |
| **I. Hybrid prompt-opt -> distill into small model** | Medium-high | BetterTogether; LLM-stats 2026 playbook ("step 4") | Owned completions + approved outputs | Feasible after A-D | After A-D | Natural bridge to E if needed |

---

## 5. Recommended path (detail, with wave mapping in the plan)

### 5.1 Wave 1: measure before changing

1. **Freeze a representative benchmark.** From a read-only DB contact on PC-1, plan 3 weeks (e.g. 2035 weeks
   9/12/18 or the 2036 archive with the current planner) and sample **80-120 assignments** covering every
   `mix_weights` kind at least twice (REACTION, PERFORMANCE, BAD_GAME, COMPARISON, TEAM_STORY, STANDINGS,
   PREVIEW, MEME, PLAYER, REPLY, PICKS, HOT_TAKE, AWARD_RACE, POWER_TAKE, QUESTION, SEASON_CALL, LIVE_MOMENT,
   QUARTER_UPDATE, TRADE_IDEA, DRAFT_POSITION) plus event kinds available in the week (BEAT, BEAT_INJURY, SHARE,
   TRADE_*, MOVE_*, DRAFT_BOARD, INJURY_SHOCK), spread across all 40 archetypes/roles. Store the frozen
   assignment JSON under `captures/tweet_realism_benchmark/` (git-ignored generated data; metadata + recipe
   committed).
2. **Baseline the current prompt with three models** on those assignments (GLM-5.3-Flash, Gemini 3.8 Flash,
   Muse Spark; budgets under the existing $1/run cap; Go models on allowance). Report JSON + `social_quality_report`
   + the new realism report (structural/cliché metrics) + a blind read sheet for JR (existing tool, extended to
   cover all kinds). **This single read decides the model route** and whether the current prompt's short,
   emoji-free output is genuinely worse than Gemini/Muse.
3. **Establish targets** (JR confirms; see plan §2.6): primary human pairwise preference; secondary structural
   bands by role, gate thresholds, cliché cap, guard/fact error rate = 0 severe.

### 5.2 Wave 2: prompt scaffolding v2 + curated style bank

- **Style bank (the biggest lever).** Write 4-8 original style cards per archetype (or per role cluster where
  accounts are genuinely similar, with account-level overrides) — short notes ("open hot, fragment, no ending
  period"; "dateline-style: one clause of context then status"; "label + colon then claim"; "two short lines,
  line break before the kicker"; "sarcastic lowercase, one emoji at most") **plus 1-3 original synthetic
  exemplar posts** that contain no real people, no invented stats and no facts (they show shape only). Retrieve
  2-4 cards deterministically per post from `(kind, archetype, tags)` and put them in the system prompt as
  "VOICE EXAMPLES — voice only, do not copy names/numbers/claims". This gives the model concrete texture
  without touching real posts or facts, and because the system prefix is stable it is cheap under prompt caching.
- **Expand `post_style`** with optional fields `emoji` (`none|rare|some` per role), `newlines`
  (`never|sometimes|often`), `hashtag_style` (team tags for insiders/team-adjacent, rare for fans per audit,
  zero for beat/injury by default), explicit `question` allowance, and per-archetype `length`/`numbers` that
  actually differ (break the 13-archetype template). Keep validation strict and backwards compatible.
- **Per-post format plan.** `pick_shape` already samples a shape; extend it to sample a small format plan
  (emoji yes/no, line break yes/no, end punctuation yes/no, hashtag count) weighted by role and seeded by
  post identity, so that *within a week* the distribution matches the real audit bands instead of every post
  inheriting one template. Pass as a short line ("FORMAT: 1-2 short lines, no period, one emoji at most").
- **Cliché stoplist.** Commit the audit's stock phrases (and their close variants) to a config; track their
  rate as a metric and add the worst to the one-rewrite asks (e.g. "this phrase is overused on Agent Wire this
  week; say it another way") rather than a hard ban on words like "aura" that can be fine occasionally.
- **Reply pass.** Terser reply instructions, more second-level replies (reply to a reply) and same-team banter,
  quote-posts on insider breaking news and aggregator/stats posts (the planner already seeds `quote`), and a
  rule that beat writers/insiders don't reply with slogans.
- **Fact rules per role.** Fans get score/numbers background only when it is the point; beat/injury/insider
  kinds keep exact facts. The facts packet should flag whether a number is "required" for the kind.

### 5.3 Wave 3: automated prompt optimization spike

Run a small DSPy/GEPA-style loop over the frozen benchmark, searching instruction/example edits against a
composite metric (structural bands + cliché rate + optional swapped-order LLM judge calibrated on a human-rated
subset), then re-read candidates blind with JR on a held-out split. Output is a candidate config/report, never
an automatic production edit. If it does not beat Wave 2 by a clear margin on held-out posts, drop it.

### 5.4 Wave 4 (gated): owned-data LoRA experiment

**Only if Waves 2-3 fail the target or JR wants to explore local training.** Recipe:
- Base: **Gemma 4 12B** (Apache 2.0), QLoRA 4-bit NF4, rank 16-32, alpha = rank, all seven linear projections,
  dropout 0, sequence <= 1024, batch 1-2 with gradient accumulation 8-16, lr 1e-4 to 2e-4 cosine, 2-3 epochs,
  bf16 compute; Unsloth or TRL/PEFT on the 5070 Ti 16 GB (run with Madden closed). Fallback base if 12B is tight:
  an 8B/9B-class Apache/MIT model; do not try 27B QLoRA on 16 GB.
- Data: **Mu-owned only** — vetted 2036 archive posts that pass the new style/cliché filter (do not train on the
  94 "sick to my stomach" posts), approved 2026+ live posts as they accumulate, and **synthetic neutral->voice
  pairs** (take a factual neutral sentence/FACTS summary and have the hosted model produce the in-voice post;
  keep output + input; this is the phi3/InMyStyle trick and multiplies a small corpus). Split by week and by
  account (never the same week across train/test) to avoid leakage; aim 2,000-5,000 pairs for the pilot.
- Serving: merge bf16 -> GGUF -> llama.cpp/Ollama or `llama-server --lora`; measure latency and VRAM on the PC.
- Evaluation: same frozen held-out assignments, same blind read vs the Wave 2/3 best hosted prompt; also run
  the full guard suite (facts, money, rumor, length, clichés) and a forgetting spot-check on unseen personas/kinds.
- Kill criteria: does not beat the prompt-optimized hosted model on JR's blind read (e.g., <60% of decided
  reads), regresses guards/facts, or cannot hold persona separation. If it wins, consider a second stage:
  DPO/GRPO on human preference pairs (JR's blind sheets are a natural source) or distillation from the best
  hosted voice model.

### 5.5 What not to do

- Do not fine-tune on X content or commit scraped tweets (terms + reproducibility).
- Do not buy X API reads for a corpus (cost + terms); if a real-tweet sanity audit is ever needed, it is a
  read-only manual look like the 2026-11-02 audit, not a stored dataset.
- Do not chase exact real-world slang; Mu's league is fictional and its accounts include real pundit names
  ("in the style of"). Style cards must be original text; no real person's quotes.
- Do not judge realism by the old three gates alone; and do not let an LLM judge replace JR's blind read.

---

## 6. Sources (accessed 2026-12-16)

**Mu internal**
- `docs/CLOSE_OUT_CHECKLIST.md` P8-02/P8-03/P8-06b; `docs/reference/P8_02_SOCIAL_MEASURE.md` (2026-11-13).
- `docs/done/AGENT_WIRE_VOICE_PLAN.md`, especially §2.7 real-tweet audit (2026-11-02) and §2.6 gates.
- `docs/reference/GLM_UNIFICATION_MEASUREMENTS.md` §4-§5, §8-§9 (2026-11-12/13).
- `docs/reference/OPEN_MODEL_RESEARCH.md` (2026-10-28); `docs/done/V3_STUDIO_PLAN.md` §10; `docs/reference/PC_HARDWARE.md`.
- `docs/done/SOCIAL_MATRIX.md`; `PROJECT_SPEC.md` §7.8; `newsroom/social_desk.py`, `social_writer.py`, `social_publish.py`, `personas.py`, `config/agent_personas.json`, `config/social_desk.json`, `tools/social_quality_report.py`, `tools/social_model_compare.py`.
- Data: `backup_latest.sql` (2026-10-29 dump, 2,467 TWEET rows); `captures/social_compare/2035_w9_20261112_125730.json`.

**External (URLs fetched 2026-12-16)**
1. X Developer Agreement restricted uses — https://docs.x.com/developer-terms/restricted-use-cases (X policy page, no publication date shown; fetched 2026-12-16).
2. TechCrunch, "X changes its terms to bar training of AI models using its content", 2025-06-05 — https://techcrunch.com/2025/06/05/x-changes-its-terms-to-bar-training-of-ai-models-using-its-content/
3. X API pay-per-usage pricing and credits — https://docs.x.com/x-api/getting-started/pricing (fetched 2026-12-16).
4. X Developers, "Announcing the Launch of X API Pay-Per-Use Pricing", 2026-02-06 — https://devcommunity.x.com/t/announcing-the-launch-of-x-api-pay-per-use-pricing/256476
5. CMU NFL Tweet Dataset (Sinha, O'Connor, Dyer, Gimpel, Smith; 2013; 2010-2012; CC BY-NC-SA 3.0) — https://cs.cmu.edu/~ark/football
6. Kaggle, NFL Twitter Sentiment Analysis (cammyc; 3,701 posts, Nov-Dec 2024) — https://www.kaggle.com/datasets/cammyc/nfl-twitter-sentiment-analysis
7. Barbieri et al., "TweetEval: Unified Benchmark and Comparative Evaluation for Tweet Classification", Findings of EMNLP 2020 — https://arxiv.org/abs/2010.12421 ; https://huggingface.co/datasets/cardiffnlp/tweet_eval
8. `huggingtweets/nfl` — https://huggingface.co/huggingtweets/nfl
9. 80.lv, "AI & Machine Learning Models May Be Training on Your Bluesky Posts", 2024-12-05 (covers the Nov 2024 1M-post dataset removal and larger scrapes) — https://80.lv/articles/ai-machine-learning-models-may-be-training-on-your-bluesky-posts
10. Kollrack, Arnold, Dodds, Danforth, "The triumphs and tragedies of fandom: Emotional arcs in NFL tweets", arXiv:2607.18461v1, 2026-07-20 — https://arxiv.org/html/2607.18461
11. Agrawal et al., "GEPA: Reflective Prompt Evolution Can Outperform Reinforcement Learning", arXiv:2507.19457 (ICLR 2026 Oral) — https://arxiv.org/abs/2507.19457 ; DSPy GEPA docs — https://dspy.ai/current/learn/optimization/optimizers
12. LLM Stats, "Is Fine-Tuning Better Than Prompt Engineering in 2026?", 2026-04-30 — https://llm-stats.com/blog/research/fine-tuning-vs-prompt-engineering-2026
13. Soylu, Potts, Khattab, "Fine-Tuning and Prompt Optimization: Two Great Steps That Work Better Together", arXiv:2407.10930 — https://arxiv.org/abs/2407.10930
14. Spiegelhalter, Franke, Hutter, "When Does Fine-Tuning Overtake Prompting? An Accuracy and Cost Analysis of Small Language Models on Narrow Tasks", arXiv:2612.05231v1, 2026-12-03 — https://arxiv.org/html/2612.05231v1
15. Chu et al., "SFT Memorizes, RL Generalizes", arXiv:2501.17161 (ICML 2025) — https://arxiv.org/abs/2501.17161
16. Chakravorty, "Small Is Enough: Per-User Style Rewriting of AI-Edited Text via LoRA Adapters" (InMyStyle), arXiv:2607.29238, v1 2026-07-31 — https://arxiv.org/abs/2607.29238
17. Singh, "Personal Writing-Style Fine-Tuner — LoRA on Phi-3-mini", GitHub — https://github.com/IITBGoutam/phi3-writing-style-lora
18. Chitrakala & Pavithra, "RL-TweetGen: A Socio-Technical Framework for Engagement-Optimized Short Text Generation ...", JTAER 20(3):218, 2025-08-26 — https://doi.org/10.3390/jtaer20030218
19. Samuel et al., "PersonaGym: Evaluating Persona Agents and LLMs", arXiv:2407.18416; Findings of EMNLP 2025 — https://arxiv.org/html/2407.18416v5
20. Unsloth requirements / VRAM table — https://unsloth.ai/docs/get-started/fine-tuning-for-beginners/unsloth-requirements
21. "LoRA on a 16 GB card: what fits and what does not" (dev.to/izdravkov, republished 2026-10-28) — https://teckdeck.io/posts/lora-on-a-16-gb-card-what-fits-and-what-does-not
22. Google Developers Blog, "Gemma 4 12B: The Developer Guide", 2026-06-03 — https://developers.googleblog.com/gemma-4-12b-the-developer-guide/
23. Gemma docs, "(Q)LoRA", and MoE fine-tuning VRAM note — https://gemma.ai/tuning/qlora/
24. AI Prime Tech, "Best Local LLMs in December 2026", 2026-12-03 — https://aiprimetech.io/blog/best-local-llms-december-2026/
25. Koishi AI tutorial, "Deploying a fine-tuned model: merge the adapter, convert to GGUF, run with Ollama or vLLM" (notes Ollama dropped LoRA adapters in Sept 2026) — https://koishiai.com/en/tutorials/fine-tune/ch05-deploy ; Khadim, "Ollama LoRA Adapters No Longer Supported: What to Do", 2026 — https://khadim.tech/blog/ollama-lora-adapters
26. Gu et al., "A survey on LLM-as-a-judge", 2026 — https://www.sciencedirect.com/science/article/pii/S2666675825004564
27. Wataoka et al., "Self-Preference Bias in LLM-as-a-Judge", NeurIPS 2024 — https://openreview.net/forum?id=Ns8zGZ0lmM ; arXiv:2410.21819
28. "Am I More Pointwise or Pairwise? Revealing Position Bias in Rubric-Based LLM-as-a-Judge", arXiv:2602.02219 (2026) — https://arxiv.org/abs/2602.02219v1
29. Tutone, Franceschelli, Musolesi, "The Limits of Automatic Evaluation of Creativity in Large Language Models", arXiv:2608.23705v2, 2026-08-24 — https://arxiv.org/abs/2608.23705
30. EU Artificial Intelligence Act, Article 50 (in force 2026-08-02) — https://artificialintelligenceact.eu/article/50/
31. Compute Market, "RTX 5070 Ti Local AI: 90-120 tok/s, 16GB, $880 (2026)" (vendor estimate) — https://www.compute-market.com/blog/rtx-5070-ti-local-ai-2026

*Excluded after checking: arXiv:2606.19544 (LLM-as-a-judge large-scale evaluation) was withdrawn by arXiv admin
on 2026-11-03 and is not relied on.*
