# E2 Prompt/Program Optimization Results — OPEN AFTER SCORING

> **SPOILERS. Do not open this file before scoring the Agent Wire held-out blind packet.**
> It describes the selected candidate block, the dev and held-out numbers, and the archived
> run's interpretation (audit M-5899 R4). The method, commands, budget, tests and limits are in
> `docs/reference/E2_PROMPT_OPT_2026-12-17.md`. The archived live run is `6a95eaa5` (2026-12-17);
> the code and fixture were corrected offline afterwards (`a8376822`, then the M-5899 fix batch)
> and nothing was rerun, so no live number moves unless JR approves a new run.

## 1. Agent Wire track (frozen 2035-w9 benchmark; no production change)

Candidate blocks tested: `format_variety`, `fresh_openers`, `fan_numbers`, `beat_texture`.

**Dev (10 assignments):**

| program | score | structured | guard clean | median words | 3+ numbers | cliché share |
|---|---:|---:|---:|---:|---:|---:|
| baseline | 0.8546 | 100% | 100% | 26.5 | 20% | 0% |
| `fan_numbers` | **0.8609** | 100% | 100% | 20.0 | 10% | 0% |
| `fan_numbers+fresh_openers` | 0.8380 | 100% | 100% | 22.0 | 30% | 10% |
| `fresh_openers` | 0.8292 | 100% | 100% | 23.5 | 10% | 0% |
| `format_variety` | 0.8030 | 90% | 100% | 25.0 | 20% | 10% |
| `beat_texture` | 0.7666 | 100% | 100% | 23.0 | 40% | 10% |

Selected on dev: **`fan_numbers`**. The dev selection margin is only **0.0063** (paired bootstrap 95% interval **−0.042 to +0.075**) — noise, not a clear dev winner.

**Held-out (8 assignments, disjoint accounts; automated deterministic structural score `mu.e2.agent_wire_structural/v1`):**

| metric | baseline | `fan_numbers` | delta |
|---|---:|---:|---:|
| **structural score** | 0.7660 | **0.8668** | **+0.1008** |
| uninstructed score (length/number/guard components removed) | 0.8022 | 0.7976 | **−0.0046** |
| structured parse rate | 100% | 100% | 0 |
| guard-clean rate | 87.5% | **100%** | +12.5 pp |
| distinct openers / opener ratio | 8 / 1.0 | 8 / 1.0 | 0 |
| median words (real-X target 22) | 27.0 | **22.5** | closer |
| posts with 3+ numbers (gate ≤15%) | 50.0% (4/8) | **12.5%** (1/8) | −37.5 pp |
| mean numbers per post | 2.375 | **1.25** | −1.125 |
| cliché post share | 0% | 0% | 0 |
| hashtag share (real 30%) | 0% | 0% | 0 |
| multi-line share (real ~51%) | 12.5% | 12.5% | 0 |
| question share (real 7%) | 12.5% | 0% | −12.5 pp |
| no closing punctuation (real ~75%) | 87.5% | 87.5% | 0 |
| forward-looking share | 12.5% | 50.0% | +37.5 pp |

**The +0.1008 is circular and uncertain (M-5797 F3).** The selected `fan_numbers` block instructs fan reactions to stay short (about 5–25 words) and cite zero or one number, never 3+ numbers. The scorer rewards median words near 22 and ≤15% of posts with 3+ numbers, so the gain says **the model followed the block's own length/number instruction**; no independent score component improved. Component decomposition: `number_score` **+0.07000**, `guard_clean_rate` **+0.01875** (one baseline post was "rewritten once for length", so also a length effect), `median_words_score` **+0.01500**, `question_score` **−0.00300** = **+0.10075** (rounded 0.1008). In counts, posts with 3+ numbers went from **4 of 8 to 1 of 8**. Exact paired swap test: **p = 0.125 two-sided** (0.0625 one-sided); paired bootstrap 95% interval **+0.015 to +0.165**; one sample per post at temperature 0.9. Removing the components the block instructs (`median_words_score`, `number_score`, `guard_clean_rate`) leaves the held-out uninstructed score basically flat/slightly down (0.8022 → 0.7976, −0.0046).

**Split subject overlap (M-5797 F4).** The inner split is account-disjoint, but 4 of 8 held-out assignments (3, 8, 16, 18) share their game or player subject with a dev assignment; the validator now reports `shared_subjects` and `shared_heldout_assignments` instead of only claiming disjoint accounts.

The real-X hashtag share remains 0% on this small sample; multi-line share is **12.5%** (not 0%, matching the table above, M-5797 F10b); `format_variety` did not win dev (it dropped one structured parse and increased cliché share on 10 posts), a caution against a broad format mandate on a short benchmark.

**Instructed components (M-5899 R8).** `WIRE_BLOCK_COMPONENTS["format_variety"]` now also lists `median_words_score`, because that block states a word range; the instruction-following decomposition above is for the selected `fan_numbers` block and is unchanged.

**Held-out blind read still required (research §9/§10 #14).** No prompt change is applied to `newsroom/social_writer.py` or configs; promotion would need a JR blind-read win plus the normal audit.

## 2. Fact-gate track (archived live run withdrawn; no valid number)

The original scorer could grade a true fragment in place of the contradicted claim, and `live.json` stored only a claim count and the matched claim, not the full normalized claims, so the archived run cannot be rescored and its true scores are unknown. The earlier dev table and held-out comparison are withdrawn and must not be cited as a result. Keeping the production rubric is still right, and nothing was applied.

The current offline scorer treats every returned claim as relevant, requires a CONTRADICTED claim covering the case's `false_part` alternative token groups while failing if any claim covering the false part is SUPPORTED, and marks conflicting covering claims `ambiguous` for hand review (M-5899 R1). A future rerun requires new Go spend: JR's call.
