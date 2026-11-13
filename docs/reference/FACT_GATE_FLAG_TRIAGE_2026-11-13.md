# Fact-gate flag triage — the 2026 week-2 slate, six `flagged` articles

**Status:** read-only triage and verdict. Session `fix-fact-gate-rate` (`deepseek-v4.1-flash`), 2026-11-13.
**Source:** the stored `news_feed` rows in `madden_mu2026` (SELECTs only) — `fact_gate_status` and the
`fact_gate` payload each row carries — cross-checked against the same database's `games`, `team_stats`,
`game_stat_lines`, `coach_tenures` and the live `engines.matchup_edges` / `team_efficiency_engine`
figures. **No live model call was made in this session**, so no claim was re-judged by a checker:
every classification below is reasoned from the stored claim text, the stored evidence quote, and a
read-only lookup of the league fact each one is about.

**The finding (M-1195, the P8-07 row `a30ab935`):** the only completed live week has 14 articles —
**2 `clean`, 6 `rewritten`, 6 `flagged` (43%)**. JR read that slate and passed its voice and accuracy,
so the rate is either the gate over-flagging or the writers contradicting evidence more than they
should. The six flagged articles are ids **2, 3, 7, 8, 13, 14**.

## 1. The corpus, before and after the correction pass

Every article is judged twice when the first check finds a contradiction: the writer's draft, then
the corrected draft (`attempts[0]` / `attempts[1]`). The published text of a `flagged` row is the
**rewrite** (`rewritten: true`), because it had fewer contradictions than the draft — the `flagged`
status says the corrected article still carries a claim, not that the writer's draft was published.

| id | type | persona | first check (SUP/UNS/CON) | published check (SUP/UNS/CON) | status | rewrite adopted |
|---|---|---|---|---|---|---|
| 1 | PLAYER_PROGRESS_REPORT | BARNWELL | 27/5/**1** | 31/5/**0** | rewritten | yes |
| **2** | MACRO_SLATE_RECAP | ROSENTHAL | 42/1/**17** | 43/1/**2** | **flagged** | yes |
| **3** | SEASON_PROGRESS_AUDIT | SANDO | 46/2/**8** | 49/8/**2** | **flagged** | yes |
| 4 | SINGLE_GAME_SCHEMATIC_AUTOPSY | JOYNER | 33/6/**1** | 41/4/**0** | rewritten | yes |
| 5 | NATIONAL_OPINION_COLUMN | SKIP_BAYLESS | 28/4/**4** | 26/4/**0** | rewritten | yes |
| 6 | LOCAL_MATCHUP_PRIMER | beat | 36/5/**2** | 29/2/**0** | rewritten | yes |
| **7** | LOCAL_MATCHUP_PRIMER | beat | 36/8/**2** | 34/6/**1** | **flagged** | yes |
| **8** | LOCAL_MATCHUP_PRIMER | beat | 31/5/**4** | 37/5/**1** | **flagged** | yes |
| 9 | LOCAL_PLAYER_SPOTLIGHT | beat | 27/6/**0** | — | clean | no |
| 10 | LOCAL_POSTGAME_REPORT_CARD | beat | 26/4/**0** | — | clean | no |
| 11 | LOCAL_POSTGAME_REPORT_CARD | beat | 16/4/**3** | 21/4/**0** | rewritten | yes |
| 12 | LOCAL_PLAYER_SPOTLIGHT | beat | 20/6/**2** | 25/10/**0** | rewritten | yes |
| **13** | LOCAL_MATCHUP_PRIMER | beat | 27/2/**4** | 30/2/**1** | **flagged** | yes |
| **14** | LOCAL_MATCHUP_PRIMER | beat | 40/3/**2** | 38/6/**1** | **flagged** | yes |

Totals: **50 contradicted claims on the drafts → 8 on the published text (84% removed)**, 546 claims
judged on the drafts and 532 on the published text. Every one of the 14 articles was judged by the
same checker model (`deepseek-v4.1-flash`), so the split is not a model difference.

The "43% flagged" headline therefore counts *articles whose corrected text still contains at least
one claim*, not articles that were written badly: 12 of 14 articles were corrected at least once,
their contradictions fell by 50–100%, and 6 of the 12 ended at zero. The one real signal in the
number is the residue — the eight claims below.

## 2. The six flagged articles, claim by claim

`TP` = the checker is right: the evidence positively gives a different fact. `FP` = the checker is
wrong: the claim is true (or the quote does not contradict it). "DB check" is the read-only lookup
that settles it.

| # | id | claim (as stored) | evidence quote (as stored) | verdict | DB check / reasoning |
|---|---|---|---|---|---|
| 1 | 2 | "The Bears ran for 219 yards against Carolina" | `Bears "rush_yds_per_game": 113.0` | **TP** | Week 1 CHI 30–27 CAR (OT): **Chicago 113 rush yards, Carolina 219.** The writer swapped the teams; the article's next sentence attributes 219 to Carolina correctly, so the prose is self-contradictory as written. The quote is a per-game average, which in week 2 equals the one game. |
| 2 | 2 | "Washington is Dan Quinn's team" | `not in evidence` | **FP** (true fact, not retrieved) | `coach_tenures`: **Dan Quinn, WAS, 2024–present.** The claim is true in this league. "Not in evidence" means the writer's own tool results (and the brief, which carries no coach index — §3) did not include him: the writer used outside knowledge, and the invention rule fired. |
| 3 | 3 | "Green Bay, Dallas and Atlanta all won their openers by running the football" | `Cowboys: pass_yds_per_game 325.0, rush_yds_per_game 95.0` | **TP** | Week 1 DAL 31–10 NYG: **325 passing, 95 rushing, 1 giveaway.** Dallas won by throwing; Green Bay (186 rush) and Atlanta (180 rush) fit the sentence, Dallas does not. |
| 4 | 3 | "Dallas is a run-first winner despite its pass-heavy label" | `Cowboys pass_yds_per_game 325.0 versus rush_yds_per_game 95.0` | **TP** (same error as #3) | The checker's paraphrase of the same sentence. One writer error, counted twice — the article never says "run-first"; the sentence is "all won the same way: they ran the football". |
| 5 | 7 | "Seattle put the ball on the ground twice (two fumbles) in the opener against New England" | `Seahawks giveaways 2.0; Darnold 311 yds, 1 TD, 1 INT` | **TP** | Week 1 NE 30–27 SEA: Seattle gave it away twice — **one Darnold interception and one fumble (A. Barner)** in `game_stat_lines`. The article's "two fumbles" double-counts the interception. |
| 6 | 8 | "The Raiders and Chargers are the only two AFC West teams at 1-0" | `Kansas City Chiefs (ID: 16) 1-0, PF 29, PA 24` | **TP** | Week 1 AFC West: **KC 29–24 DEN, LV 31–21 MIA, LAC 24–16 AZ — three teams at 1-0**, Denver 0-1. |
| 7 | 13 | "That trench edge is an advantage over Miami's pass protection" | `Trench edge is offensive-line OVR minus the defense's top-4 pass-rusher OVR` | **FP** | The quote is the tool's **definition**, not a value. The value (`trench_edge_ovr` for SF's offense against Miami's defense) is **+4.0**: SF OL mean 81.0 minus Miami's top-4 pass rushers 77.0. The claim is true; the checker contradicted it with a scale note. |
| 8 | 14 | "Andersen and Harris combined for two tackles for loss" | `"Troy Andersen ... 6 tkl, 0.5 sacks" (only Harris has a TFL)` | **TP** | Week 1 ATL 43–27 PIT: **Andersen 6 tackles, 0 TFL; Harris 4 tackles, 1 TFL** — ten stops is right, two TFLs is not. |

**By claim: 6 true positives, 2 false positives (75% precision). By article: 5 of 6 carry at least
one true error; only article 13 is flagged on a false positive alone. By distinct writer error: 5**
(#3 and #4 are the same sentence).

## 3. Why the two false positives fired

**3.1 The invention rule vs a true fact the writer never retrieved (article 2, #2).**
`build_weekly_assignment_brief` (verified against `madden_mu2026`, 2026 week 2) carries 19,484
characters and nine keys — `recap_slate`, `preview_slate`, `standout_performances`,
`season_landscape`, … — and **no coach index**. A league-wide notebook naturally names coaches, so
any coach it names is outside the writer's evidence unless the writer happened to call
`get_coach_profile` / `get_team_profile` for that team. The rubric turns "person appears nowhere in
the evidence, with a role attached" into `CONTRADICTED` — the rule that caught the fabricated Isaiah
Carson — and that rule cannot tell an invented person from a real league fact the writer happened not
to fetch. Dan Quinn is real here (`coach_tenures`, WAS, 2024–). The gate is right about the process
(the writer used knowledge it was never given) and wrong about the article (the fact is true).

**3.2 A scale note read as a value (article 13, #7).**
`get_matchup_edges` returns the numbers and the note that defines them, and the note says what
"trench edge" *is*. The claim is about the sign of that number (+4.0, an advantage). The checker
quoted the definition and called the claim contradicted. This is a judgement slip, not a wiring
fault: the same result carries `"trench_edge_ovr": 4.0`.

## 4. Systematic causes, checked

1. **Game-level claims judged against season averages (latent; not the cause this week).** #1's quote
   is a `rush_yds_per_game` value used to contradict a claim about *one game*. In week 2 the average
   is the single game, so the verdict is right for the right reason: the writer swapped the teams (row 1
   in §2 is a true positive). From week 3 the same comparison is a
   false-positive generator for any "X ran for N yards against Y" claim: a per-game average never
   positively contradicts a single-game total, and the rubric allows `CONTRADICTED` only on a
   positive different value. Reported for JR (§6.1); the guard now refuses it unless the evidence
   carries a game line for that stat (§6 item 1).
2. **The brief carries no coach index (§3.1).** A league-wide article that names a head coach is
   outside its own evidence by construction. Reported for JR (§6.2).
3. **`EVIDENCE_LIMIT` / `BRIEF_LIMIT` were not cut in this week's runs, as far as the stored rows can
   show.** The week-2 brief is 19,484 characters (4.9% of `EVIDENCE_LIMIT` = 400,000; 32% of
   `BRIEF_LIMIT` = 60,000, which the live path never applies anyway because the brief rides inside
   `evidence`). The tools measured here are small — `get_weekly_slate` 5,140 characters,
   `get_game_box_score` 4,571 — so even a writer using the full 50-call cap at those sizes stays
   around 320,000 characters, under the window. **But the payload does not record the checker's
   `truncated` flag**, so a cut cannot be *proved* absent from the stored rows: `check()` returns it
   and `_apply_fact_gate` drops it. Reported for JR (§6.3).
4. **The rewrite interaction.** The six `rewritten` rows went to zero contradictions; the six
   `flagged` rows adopted a rewrite that still left one or two. So the flag is a *residue* of the
   correction pass, and the rewrite did not carry a flagged claim into a new shape in a way that can
   be shown: the adopted claim set differs between the passes (article 6: 43 → 31 claims judged;
   article 12: 28 → 35), which is itself the caveat — the two checks do not judge the same claim set,
   so "fewer contradictions" partly measures a different sample of the text.
5. **Rubric rules that fire on a common shape.** The only one visible in the residue is #1's
   per-game/game mix (§4.1). No tenure/draft-status, week-number or "this season" false positive
   survives in the six articles; the draft-status rule is already correct in the rubric
   (`years_of_experience` is never the draft check).

## 5. Verdict

**A mix, weighted to true positives.** The gate is not over-flagging at the point of storage: 6 of
the 8 surviving claims are real contradictions of the writers' own evidence, and 5 of the 6 `flagged`
articles contain at least one. The 43% rate overstates the problem because it counts *articles whose
corrected text still has a claim* — the correction pass already removed 84% of the contradictions
(50 → 8), and two of the eight survivors are the gate's own false positives (a true coach name it
never retrieved; a definition read as a value).

**The writers do contradict evidence at a rate worth fixing**: five distinct errors in a 14-article
week — a swapped team in a rushing line, a run-first claim about a 325-yard passing game (counted
twice), an interception counted as a fumble, a 1-0 claim about a division with three 1-0 teams, and a
TFL double-count. All five are the kind of error the gate exists to catch, and all five were caught
after a correction pass had already tried to fix them.

## 6. What was fixed, and what was decided

### Fixed: the correction reply's preamble was published as the article

**Defect (rewrite adoption).** Article **#4** is stored with the model's note about the fix as its
opening — 179 characters before its own headline:

> "The claim is correct in every particular except the first name: the evidence names him **Divine
> Deablo**, not DeMarco. Corrected article below, with only that line changed."

`_apply_fact_gate` adopts the reply to `rewrite_prompt` verbatim, and the reading view renders that
sentence as the article's lead paragraph (`ArticleMarkdown` skips the H1 and the excerpt, not a
preface). Its first check was exactly one contradiction — DeMarco vs Deablo — so this is the
correction reply, not the writer's draft.

**Fix.** `fact_gate.strip_rewrite_preamble(text, original)` cuts a reply at its own first level-1
heading, and only when the article it replaces also opened with one — so an article shape the gate
does not know is never altered. `_apply_fact_gate` applies it before the re-check, so the checker
judges the article and not the note, and logs how many characters it dropped. Two tests in
`tests/test_fact_gate.py` and one in `tests/test_swarm_fact_gate.py`; the swarm test fails on the
parent by publishing the note (`AssertionError: assert 'The claim is...ed the front.' == '# Headline...ed the front.'`).
No change to the rubric, `FACT_GATE_MODEL`, the gate's default, the writer prompts, or the status
rules; the stored payload shape is unchanged.

### Decided and built — JR approved all four, `1c14e48a`

**Built 2026-11-13 by `fix-fact-gate-proposals` (`deepseek-v4.1-flash`) in `1c14e48a`** (six code/test
paths plus `PROJECT_SPEC.md` §1.1/§3.3/§7.3/§7.5 by hunk, `Model: deepseek-v4.1-flash`). JR approved
them in M-1240. All four are additive: the gate's on/off default, `FACT_GATE_MODEL`, the one correction
pass, the kept-better rule, the `rewritten`/`rewrite_attempted` semantics and the
no-rewrite-on-an-unmigrated-DB rule are unchanged, and no writer prompt or article logic moved. Each
carries a test that fails on the parent: 7 unit in `tests/test_fact_gate.py`, 5 in
`tests/test_swarm_fact_gate.py`, 4 in `tests/test_season_landscape.py` (10 of the fact-gate/swarm ones
red on the parent, plus the 4 that could not import; the negative controls pass on both).

1. **Rubric and guard: a `*_per_game` value never contradicts a claim about ONE game** (§4.1). The
   rubric names the evidence's per-game keys (`fact_gate.per_game_keys`) and says such a value is a
   season rate, not a game total. `fact_gate.apply_per_game_guard(claims, evidence)` enforces it only
   where the evidence proves the average cannot be that game: a `CONTRADICTED` claim whose quote is
   nothing but per-game values (`per_game_only_quote`), which states a number itself, whose team has
   played more than one game (the `record` W-L(-T) or a `games` value beside the per-game key), and
   with no game-level figure for that stat for a team it names, becomes `UNSUPPORTED`; it keeps
   `checker_verdict: "CONTRADICTED"`, takes `guard: "per_game"` and is stored in the payload's
   `guarded` list (§6 item 1, audit F1/F4 of 1c14e48a). The triage's exact case — row 1, article 2,
   "The Bears ran for 219 yards against Carolina" — is a **true positive** and stays `CONTRADICTED`: in
   week 2 the Bears were 1-0, so the average *was* that game. At 2-1 or later with no game line it
   becomes `UNSUPPORTED`. A game line, a stated average, a claim that states no number, a season-total
   claim and a quote that carries a game line beside a per-game key are all still `CONTRADICTED`.
   JR's Q1 and Q3 remain open on the design side; this build takes the no-key side only (Q2 stays
   open too: the season total is not guarded).
2. **Evidence: head coaches in the brief** (§3.1). `season_landscape.head_coaches` names each team's
   current head coach as one line (`City Team (ID: n): Coach Name`) from `coach_tenures` joined
   `coaches`, on the season-bounded tenure rule `engines/coach_profile.fetch_team_coach` already
   applies — so the brief and `get_team_profile`/`get_coach_profile` agree. A team with no recorded
   coach has no line, never a placeholder. Read-only check against `madden_mu2026`: 32 teams, 32
   lines, `Washington Commanders (ID: 32): Dan Quinn` — the triage's claim is now inside the evidence.
3. **Payload: the checker's cut state** (§4.3). `check()` returns `truncated` plus a `truncation`
   detail (`evidence_truncated`, `evidence_missing`, `brief_truncated`, `brief_missing`) from
   `render_prompt_detail`, and `_apply_fact_gate` stores both, with each `attempts[i].truncated`. A
   whole window stores `truncated: false`, never an absent key; the stored state is the kept check's
   (an adopted rewrite re-checked over a whole window says false even when the draft was cut).
4. **Payload: the draft's contradicted claims** (§4.4). `claims_first` holds the first check's
   `CONTRADICTED` claims; `claims` stays the published text's and the reading view still renders from
   it, so a fully corrected article (3 draft claims, 0 kept) keeps the record of what was wrong.

**Report-only, not changed:** the article rows themselves (no rewrite of stored content), the
newsroom prompts/config, `FACT_GATE_MODEL`, the gate's on/off default, and the P8-07 row
(`orchestrator-2` ticks it).
