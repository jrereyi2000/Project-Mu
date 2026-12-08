# Feature report: season 2026

- Targets: `data/tuning/feature_targets.json` unless `--targets` names another file (D1-D4 are recorded `not scorable in P5`; P5_FEATURE_REPORTS_PLAN §2.4).
- **Verdict: COMPLETE** — 5 pass, 0 fail, 0 incomplete, 0 not measured, 0 off (20 of 20 enabled features complete).
- **P5-14 readiness: all 20 features shadow or active — YES** (off 0, shadow 20, active 0).
- Switchboard: `producers` shadow, `relationships` shadow, `profiles` shadow, `evolution` shadow, `focus_refresh` shadow, `contracts_ambition` shadow, `contracts_relationships` shadow, `development_learning` shadow, `trade_requests` shadow, `retirement` shadow, `development_opportunity` shadow, `coach_loop` shadow, `player_loop` shadow, `owner_patience` shadow, `owner_hiring` shadow, `coaching_tree_hiring` shadow, `owner_spending` shadow, `owner_meddling` shadow, `scout_directors` shadow, `media_voters` shadow.
- Database: `madden_tune_protorunc`, league 1,287,775,425.
- `OFF` means the feature is off in `personality_feature_modes`: reported as `OFF — not measured`, never a failure.

| # | feature | mode | status | metrics |
|---:|---|---|---:|---:|
| 1 | `producers` | shadow | ✓ PASS | 11 |
| 2 | `relationships` | shadow | · REPORT_ONLY | 14 |
| 3 | `profiles` | shadow | · REPORT_ONLY | 5 |
| 4 | `evolution` | shadow | ✓ PASS | 10 |
| 5 | `focus_refresh` | shadow | · REPORT_ONLY | 8 |
| 6 | `contracts_ambition` | shadow | · REPORT_ONLY | 15 |
| 7 | `contracts_relationships` | shadow | · REPORT_ONLY | 15 |
| 8 | `development_learning` | shadow | · REPORT_ONLY | 9 |
| 9 | `trade_requests` | shadow | · REPORT_ONLY | 6 |
| 10 | `retirement` | shadow | · REPORT_ONLY | 11 |
| 11 | `development_opportunity` | shadow | · REPORT_ONLY | 13 |
| 12 | `coach_loop` | shadow | · REPORT_ONLY | 9 |
| 13 | `player_loop` | shadow | ✓ PASS | 13 |
| 14 | `owner_patience` | shadow | · REPORT_ONLY | 6 |
| 15 | `owner_hiring` | shadow | · REPORT_ONLY | 9 |
| 16 | `coaching_tree_hiring` | shadow | · REPORT_ONLY | 9 |
| 17 | `owner_spending` | shadow | ✓ PASS | 9 |
| 18 | `owner_meddling` | shadow | ✓ PASS | 5 |
| 19 | `scout_directors` | shadow | · REPORT_ONLY | 7 |
| 20 | `media_voters` | shadow | · REPORT_ONLY | 7 |

## 1. producers — shadow — PASS

- version `protorunc-1`; shadow since season 2026, tick 1.

| metric | value | target | status | note |
|---|---|---|---|---|
| `tick_coverage` · Producer ticks run | 32/32 | every tick 1..32 | ✓ PASS | ticks 1..32 all ran |
| `failed_runs` · FAILED producer runs | 0 | 0 | ✓ PASS | no FAILED runs |
| `appended` · Events appended | 129,746 | — | · REPORT_ONLY | — |
| `duplicates` · Duplicate events | 2,051 | — | · REPORT_ONLY | — |
| `held` · Events held | 1,282 | — | · REPORT_ONLY | — |
| `dropped` · Events dropped | 0 | — | · REPORT_ONLY | — |
| `rejected` · Rejected envelopes | 0 | 0 | ✓ PASS | no rejections |
| `observation_coverage` · Run ticks with roster observations | 23/23 | every in-season run tick | ✓ PASS | every run tick observed |
| `observations` · Roster observation rows | 92,854 | — | · REPORT_ONLY | 32 ticks |
| `pending_events` · PENDING events (held for identity) | 1,282 | — | · REPORT_ONLY | subject_unresolved=1282 |
| `dropped_events` · DROPPED events | 0 | — | · REPORT_ONLY | none |

Sources: `relationship_producer_runs`, `relationship_roster_observations`, `relationship_pending_events`.

## 2. relationships — shadow — REPORT_ONLY

- version `protorunc-1`; shadow since season 2026, tick 1.

| metric | value | target | status | note |
|---|---|---|---|---|
| `active_personas` · Active personas with season events | 2,621 | — | · REPORT_ONLY | 376 with a trust-bearing event |
| `events` · Relationship events in the season | 127,695 | — | · REPORT_ONLY | — |
| `kind_mix` · Events by kind | {"role_window":53675,"situation":2902,"tenure_window":70710,"treatment":408} | — | · REPORT_ONLY | — |
| `source_kind_mix` · Events by source kind | {"relationship_producer":127695} | — | · REPORT_ONLY | — |
| `trust_min` · Projected _trust min | -0.8 | — | · REPORT_ONLY | 465 projected edges |
| `trust_p10` · Projected _trust p10 | -0.45 | — | · REPORT_ONLY | 465 projected edges |
| `trust_median` · Projected _trust median | 0 | — | · REPORT_ONLY | 465 projected edges |
| `trust_p75` · Projected _trust p75 | 0.175625 | — | · REPORT_ONLY | 465 projected edges |
| `trust_p90` · Projected _trust p90 | 0.175625 | — | · REPORT_ONLY | 465 projected edges |
| `trust_max` · Projected _trust max | 0.282339 | — | · REPORT_ONLY | 465 projected edges |
| `capped_share` · Edges capped at +/-cap (%) | 0.4 | — | · REPORT_ONLY | cap 0.8; 2 of 465 edges at a cap |
| `positive_share` · Edges with positive _trust (%) | 44.3 | — | · REPORT_ONLY | — |
| `negative_share` · Edges with negative _trust (%) | 42.6 | — | · REPORT_ONLY | — |
| `trust_edges` · Projected edges with numeric _trust | 465 | — | · REPORT_ONLY | 0 of 376 subjects failed to project |

Sources: `persona_relationship_events`, `personality_feature_modes`.

## 3. profiles — shadow — REPORT_ONLY

- version `protorunc-1`; shadow since season 2026, tick 1.

| metric | value | target | status | note |
|---|---|---|---|---|
| `profiles_by_type` · Seeded core profiles by persona type | {"coach":111,"gm":32,"owner":32,"player":3236,"scout":32} | — | · REPORT_ONLY | 3443 profiles |
| `trait_distribution` · Profiles by trait count | {"3":97,"4":3346} | — | · REPORT_ONLY | — |
| `lifecycle_people` · Lifecycle people by role and state | {"coach:ready":111,"gm:ready":32,"owner:ready":32,"player:ready":3236,"scout:ready":32} | — | · REPORT_ONLY | — |
| `roster_binding` · Roster rows with a lifecycle binding | {"coaches":{"bound":38,"roster":38,"unbound":0},"players":{"bound":2847,"roster":3236,"unbound":389}} | — | · REPORT_ONLY | 389 of 3274 rows unbound |
| `unbound_pct` · Unbound roster share (%) | 11.9 | — | · REPORT_ONLY | 389 of 3274 player/coach rows have no lifecycle binding |

Sources: `persona_core_profiles`, `persona_lifecycle_people`, `persona_lifecycle_bindings`, `players`, `coaches`.

## 4. evolution — shadow — PASS

- version `protorunc-1`; shadow since season 2026, tick 1.

| metric | value | target | status | note |
|---|---|---|---|---|
| `people` · Personas checked | 2,943 | — | · REPORT_ONLY | — |
| `candidates` · Candidates evaluated | 262 | — | · REPORT_ONLY | — |
| `applied` · Candidates applied / would apply | 57 | — | · REPORT_ONLY | counts key "would_apply" |
| `apply_rate` · Share of candidates applied (%) | 21.8 | — | · REPORT_ONLY | — |
| `drawn_out` · Candidates drawn out | 196 | — | · REPORT_ONLY | — |
| `blocked` · Candidates blocked | 9 | — | · REPORT_ONLY | — |
| `superseded` · Candidates superseded | 0 | — | · REPORT_ONLY | — |
| `max_changes_per_persona` · Max changes per persona | 1 | 1 | ✓ PASS | — |
| `change_mix` · Slider steps vs trait changes | {"slider":48,"trait":9} | — | · REPORT_ONLY | — |
| `blocked_reasons` · Blocked reasons | {"invalid_change: added trait already present":2,"invalid_change: trait category overflow or conflict":2,"slider_out_of_range":3,"slider_total_outside_band":2} | — | · REPORT_ONLY | — |

Sources: `personality_shadow_summaries`, `verify_output/personality_evolution/evolution_mu_36d630b9-539c-4382-8b5d-899bc0d1dfb5_2026.md`.

## 5. focus_refresh — shadow — REPORT_ONLY

- version `protorunc-1`; shadow since season 2026, tick 1.

| metric | value | target | status | note |
|---|---|---|---|---|
| `checked_personas` · Personas checked | 128 | — | · REPORT_ONLY | — |
| `focus_rows` · Active focus rows read | 78 | — | · REPORT_ONLY | — |
| `kept` · Focus rows kept | 76 | — | · REPORT_ONLY | — |
| `jr_stale` · JR rows stale and kept | 0 | — | · REPORT_ONLY | — |
| `refreshed` · Focus rows refreshed | 2 | — | · REPORT_ONLY | counts key "would_replace" |
| `slots` · Want vs fear slots among refreshed rows | {"changed:want":2} | — | · REPORT_ONLY | from the .md changes (refreshed rows, not active totals) |
| `stale_causes` · Stale causes | {"SUBJECT_RETIRED":2} | — | · REPORT_ONLY | — |
| `stale_cause_top_share` · Top stale cause share (%) | 100 | — | · REPORT_ONLY | top cause "SUBJECT_RETIRED" |

Sources: `personality_shadow_summaries`, `verify_output/personality_focus/focus_mu_36d630b9-539c-4382-8b5d-899bc0d1dfb5_2026.md`.

## 6. contracts_ambition — shadow — REPORT_ONLY

- version `protorunc-1`; shadow since season 2026, tick 1.

| metric | value | target | status | note |
|---|---|---|---|---|
| `receipts` · league office personality receipts | 7 | — | · REPORT_ONLY | one per _dual contract call across the season's WRITTEN runs |
| `evaluations` · contract decisions evaluated | 690 | — | · REPORT_ONLY | decisions in each receipt's adjusted path (re-sign and every free-agency wave and UDFA) |
| `stages` · evaluations by stage | resign=418, udfa=159, free_agency:3=51, free_agency:2=41, free_agency:1=18, street=3 | — | · REPORT_ONLY | resign / free_agency:<wave> / udfa |
| `paired` · decisions paired with their baseline | 690 | — | · REPORT_ONLY | same player in the receipt's baseline and adjusted decision list; active-mode receipts carry only the applied decision, so they pair with nothing |
| `status_mix` · counterfactual status mix | baseline: ACCEPT=268, LET_GO=252, CONTRACT=160, TAG=6, COUNTER=4; adjusted: ACCEPT=269, LET_GO=233, CONTRACT=185, COUNTER=3 | — | · REPORT_ONLY | — |
| `flips` · counterfactual status flips | 34 | — | · REPORT_ONLY | baseline status/kind differs from adjusted (ACCEPT/COUNTER/REJECT, or a re-sign kind) |
| `flip_rate` · counterfactual flip rate | 0.0493 | — | · REPORT_ONLY | — |
| `flip_mix` · flip directions | LET_GO->CONTRACT=23, TAG->CONTRACT=6, CONTRACT->LET_GO=4, COUNTER->ACCEPT=1 | — | · REPORT_ONLY | before->after, largest first |
| `utility_delta` · utility delta (adjusted - baseline) | {"max":0.0775,"med":0.0,"min":-0.0501,"n":272,"p90":0.0281} | — | · REPORT_ONLY | — |
| `run_modes` · switchboard mode per family | contracts_ambition: shadow=33; contracts_relationships: shadow=33 | — | · REPORT_ONLY | frozen in the run's personality.modes; in shadow the engine's baseline was written and only the adjusted path was recorded |
| `ui_receipts` · contract_policy_decisions receipts | 0 | — | · REPORT_ONLY | UI-only policy receipts; mode mix none. A CPU season has none and does not need one |
| `offers` · stored contract offers | 502 | — | · REPORT_ONLY | status mix ACCEPTED=264, EXPIRED=230, COUNTERED=4, REFUSED=4 |
| `shared_receipt` · shared contract receipt | {"feature":"contracts_ambition","framing":"ambition","receipt":"contracts"} | — | · REPORT_ONLY | contracts_ambition and contracts_relationships are two readings of the one feature='contracts' league-office receipt: this section's own number is ambition_share |
| `d1_band` · external FA band (D1) | not scorable in P5 (D1) | — | — NOT_MEASURED | not scorable in P5 (D1): no external dataset measures this, and P5 option A records the band rather than guessing one; the counterfactual/cap telemetry below is still reported |
| `ambition_share` · adjusted offers above the baseline bar | 0.658 | — | · REPORT_ONLY | share of paired decisions whose adjusted status is a deal (ACCEPT or a re-sign kind) rather than a reject/let-go |

Reasons:

- both contract families are recorded in one feature='contracts' personality receipt, so this section reports the combined counterfactual (P5 §2.2)
- the two contract sections are told apart by their own framing metric and share (ambition_share vs counter_share); the shared receipt is not duplicated evidence
- A5 (team_movement) stays the league-health gate; the external FA-dollar band is D1 option A ('not scorable in P5')

Sources: `league_office_runs.summary->'personality' (feature='contracts')`, `contract_policy_decisions`, `contract_offers`.

## 7. contracts_relationships — shadow — REPORT_ONLY

- version `protorunc-1`; shadow since season 2026, tick 1.

| metric | value | target | status | note |
|---|---|---|---|---|
| `receipts` · league office personality receipts | 7 | — | · REPORT_ONLY | one per _dual contract call across the season's WRITTEN runs |
| `evaluations` · contract decisions evaluated | 690 | — | · REPORT_ONLY | decisions in each receipt's adjusted path (re-sign and every free-agency wave and UDFA) |
| `stages` · evaluations by stage | resign=418, udfa=159, free_agency:3=51, free_agency:2=41, free_agency:1=18, street=3 | — | · REPORT_ONLY | resign / free_agency:<wave> / udfa |
| `paired` · decisions paired with their baseline | 690 | — | · REPORT_ONLY | same player in the receipt's baseline and adjusted decision list; active-mode receipts carry only the applied decision, so they pair with nothing |
| `status_mix` · counterfactual status mix | baseline: ACCEPT=268, LET_GO=252, CONTRACT=160, TAG=6, COUNTER=4; adjusted: ACCEPT=269, LET_GO=233, CONTRACT=185, COUNTER=3 | — | · REPORT_ONLY | — |
| `flips` · counterfactual status flips | 34 | — | · REPORT_ONLY | baseline status/kind differs from adjusted (ACCEPT/COUNTER/REJECT, or a re-sign kind) |
| `flip_rate` · counterfactual flip rate | 0.0493 | — | · REPORT_ONLY | — |
| `flip_mix` · flip directions | LET_GO->CONTRACT=23, TAG->CONTRACT=6, CONTRACT->LET_GO=4, COUNTER->ACCEPT=1 | — | · REPORT_ONLY | before->after, largest first |
| `utility_delta` · utility delta (adjusted - baseline) | {"max":0.0775,"med":0.0,"min":-0.0501,"n":272,"p90":0.0281} | — | · REPORT_ONLY | — |
| `run_modes` · switchboard mode per family | contracts_ambition: shadow=33; contracts_relationships: shadow=33 | — | · REPORT_ONLY | frozen in the run's personality.modes; in shadow the engine's baseline was written and only the adjusted path was recorded |
| `ui_receipts` · contract_policy_decisions receipts | 0 | — | · REPORT_ONLY | UI-only policy receipts; mode mix none. A CPU season has none and does not need one |
| `offers` · stored contract offers | 502 | — | · REPORT_ONLY | status mix ACCEPTED=264, EXPIRED=230, COUNTERED=4, REFUSED=4 |
| `shared_receipt` · shared contract receipt | {"feature":"contracts_relationships","framing":"counter","receipt":"contracts"} | — | · REPORT_ONLY | contracts_ambition and contracts_relationships are two readings of the one feature='contracts' league-office receipt: this section's own number is counter_share |
| `d1_band` · external FA band (D1) | not scorable in P5 (D1) | — | — NOT_MEASURED | not scorable in P5 (D1): no external dataset measures this, and P5 option A records the band rather than guessing one; the counterfactual/cap telemetry below is still reported |
| `counter_share` · adjusted counters and rejects | 0.342 | — | · REPORT_ONLY | share of paired decisions whose adjusted status is COUNTER/REJECT/LET_GO (the relationship family's push-back, beside the ambition family's deals) |

Reasons:

- both contract families are recorded in one feature='contracts' personality receipt, so this section reports the combined counterfactual (P5 §2.2)
- the two contract sections are told apart by their own framing metric and share (ambition_share vs counter_share); the shared receipt is not duplicated evidence
- A5 (team_movement) stays the league-health gate; the external FA-dollar band is D1 option A ('not scorable in P5')

Sources: `league_office_runs.summary->'personality' (feature='contracts')`, `contract_policy_decisions`, `contract_offers`.

## 8. development_learning — shadow — REPORT_ONLY

- version `protorunc-1`; shadow since season 2026, tick 1.

| metric | value | target | status | note |
|---|---|---|---|---|
| `events` · checkpoints with a development receipt | 65,281 | — | · REPORT_ONLY | the personality_development_v1 block on an event's metadata |
| `applied` · APPLIED checkpoints | 65,281 | — | · REPORT_ONLY | PREPARED proposals never spend |
| `events_with_effect` · receipts with a nonzero effect | 5,961 | — | · REPORT_ONLY | shadow_effect in shadow, attributed_effect in active |
| `modes` · receipt mode mix | shadow=65281 | — | · REPORT_ONLY | — |
| `shift` · per-rating shift distribution | {"max":0.085,"med":0.0006,"min":-0.0816,"n":11671,"p90":0.0114} | — | · REPORT_ONLY | — |
| `shadow_caps_not_configured` · receipts where the caps were not configured | 0 | — | · REPORT_ONLY | SHADOW_CAPS_NOT_CONFIGURED: the shadow effect was recorded UNCAPPED, so the shift distribution above is a pre-cap bound, not the active policy's output |
| `cap_hits` · receipts with an active cap hit | 0 | — | · REPORT_ONLY | cap_reasons other than SHADOW_CAPS_NOT_CONFIGURED |
| `cap_reasons` · cap_reasons mix | none | — | · REPORT_ONLY | — |
| `mentor` · mentor.status mix | disabled=65281 | — | · REPORT_ONLY | — |

Sources: `progression_events.metadata->'personality_development_v1' (earned_season=2026)`, `engines/personality_development.POLICY_SCHEMA ('personality_development_v1')`.

## 9. trade_requests — shadow — REPORT_ONLY

- version `protorunc-1`; shadow since season 2026, tick 1.

| metric | value | target | status | note |
|---|---|---|---|---|
| `ticks` · shadow ticks recorded | 32 | — | · REPORT_ONLY | ticks 1..9 |
| `evaluated` · players evaluated (largest tick) | 2,468 | — | · REPORT_ONLY | the summary row keeps counts only, so this is the largest single tick, not a deduped season count; the per-tick JSON gives the latest decision per player |
| `outcome_mix` · outcome mix (all ticks) | DEFERRED=36810, INELIGIBLE=36552, NO_REQUEST=11 | — | · REPORT_ONLY | — |
| `episodes` · trade-request episodes | — | — | — NOT_MEASURED | not measured: no stored player_trade_requests row (shadow persists no episodes) |
| `public_share` · public episodes | — | — | — NOT_MEASURED | not measured: no stored episode; a shadow leak stays private and is never public |
| `d2_band` · external holdout / trade-request band (D2) | not scorable in P5 (D2) | — | — NOT_MEASURED | not scorable in P5 (D2): no external dataset measures this, and P5 option A records the band rather than guessing one; the counterfactual/cap telemetry below is still reported |

Reasons:

- the external holdout/trade-request band is D2 option A ('not scorable in P5'); A4 executed trades stays the league-health gate, never this feature's signal
- shadow records the season's decisions only in personality_shadow_summaries and the per-tick JSON (the trade-request ledgers stay empty)
- the season summary row keeps counts only, so per-player causes and episodes come from the per-tick JSON files, not from the row

Sources: `personality_shadow_summaries (feature='trade_requests', summary->'ticks')`, `player_trade_request_decisions`, `player_trade_requests`, `player_trade_request_actions`, `report_path=verify_output/personality_trade_requests/shadow_mu_36d630b9-539c-4382-8b5d-899bc0d1dfb5_2026_31.json`.

## 10. retirement — shadow — REPORT_ONLY

- version `protorunc-1`; shadow since season 2026, tick 1.

| metric | value | target | status | note |
|---|---|---|---|---|
| `evaluated` · retirees evaluated by the policy | 236 | — | · REPORT_ONLY | one receipt per player Madden retired (the policy never retires an active player) |
| `observed` · player_retirements rows | 54 | — | · REPORT_ONLY | Madden's own observed retirements for the season |
| `counterfactual` · receipts carrying a baseline | 236 | — | · REPORT_ONLY | only a shadow receipt records the baseline beside the adjusted decision; active records the applied decision alone, so an active season has no flip to show |
| `flips` · keep/retire flips vs the baseline | 2 | — | · REPORT_ONLY | baseline[0] != adjusted['keep']: the feature's own counterfactual, never a retirement-age measurement |
| `flip_rate` · flip rate | 0.0085 | — | · REPORT_ONLY | — |
| `flip_directions` · flip directions | keep->retire=1, retire->keep=1 | — | · REPORT_ONLY | — |
| `flip_ages` · flipped retirees by age cohort | veteran=2 | — | · REPORT_ONLY | youth <= 24, mid 25..29, veteran >= 30; age from player_seasons for the season |
| `flip_age_median` · median age of a flipped retiree | {"max":32.0,"med":32.0,"min":32.0,"n":2,"p90":32.0} | — | · REPORT_ONLY | — |
| `blocked` · receipts the policy blocked | 0 | — | · REPORT_ONLY | adjusted carries blocked=True (blocked data or an unknown identity: today's rule decided) |
| `outcomes` · adjusted outcome mix | retire=235, adjusted=1 | — | · REPORT_ONLY | — |
| `a2_retirement_age` · A2 retirement age | — | — | · REPORT_ONLY | A2 retirement_age is a league-health gate in decision_compare, never the retirement feature signal (P5 §2.2); this section reads the counterfactual receipts only |

Reasons:

- A2 (retirement_age) is deliberately not read as this feature's measurement: it stays the league-health gate in decision_compare (D1-D4 framing, P5 §2.2)

Sources: `league_office_runs.summary->'personality' (feature='retirement', what='player:<pgid>')`, `player_retirements`, `players.madden_pgid + player_seasons.age`.

## 11. development_opportunity — shadow — REPORT_ONLY

- version `protorunc-1`; shadow since season 2026, tick 1.

| metric | value | target | status | note |
|---|---|---|---|---|
| `charts` · charts with a counterfactual result | 800 | — | · REPORT_ONLY | one receipt per CPU chart (what='chart:<team_id>') |
| `swap_flips` · close-call SWAP flips | 1,343 | — | · REPORT_ONLY | nonzero score adjustments the counterfactual would make (each is one promote/demote) |
| `swap_pairs` · promote/demote pairs | 0 | — | · REPORT_ONLY | slots where a man is promoted and another demoted together |
| `swap_slots` · slots touched | 836 | — | · REPORT_ONLY | slots carrying any nonzero adjustment |
| `snap:youth:starter` · snap share, youth starter | 0.548 | — | · REPORT_ONLY | n=195; downs_played / the largest downs_played on the player's team and side of the ball (compensatory_picks_run.snap_shares) |
| `snap:youth:backup` · snap share, youth backup | 0.202 | — | · REPORT_ONLY | n=209; downs_played / the largest downs_played on the player's team and side of the ball (compensatory_picks_run.snap_shares) |
| `snap:mid:starter` · snap share, mid starter | 0.451 | — | · REPORT_ONLY | n=561; downs_played / the largest downs_played on the player's team and side of the ball (compensatory_picks_run.snap_shares) |
| `snap:mid:backup` · snap share, mid backup | 0.104 | — | · REPORT_ONLY | n=589; downs_played / the largest downs_played on the player's team and side of the ball (compensatory_picks_run.snap_shares) |
| `snap:veteran:starter` · snap share, veteran starter | 0.383 | — | · REPORT_ONLY | n=349; downs_played / the largest downs_played on the player's team and side of the ball (compensatory_picks_run.snap_shares) |
| `snap:veteran:backup` · snap share, veteran backup | 0.114 | — | · REPORT_ONLY | n=151; downs_played / the largest downs_played on the player's team and side of the ball (compensatory_picks_run.snap_shares) |
| `snap:unknown:starter` · snap share, unknown starter | — | — | — NOT_MEASURED | not measured: no players in cohort |
| `snap:unknown:backup` · snap share, unknown backup | — | — | — NOT_MEASURED | not measured: no players in cohort |
| `snap_all` · snap share, all players | 0.299 | — | · REPORT_ONLY | — |

Reasons:

- cohorts follow the coaching plan: youth <= 24, mid 25..29, veteran >= 30; starter = depth 1 in a stored chart

Sources: `league_office_runs.summary->'personality' (feature='development_opportunity', what='chart:<team_id>')`, `season_stat_general.downs_played`, `player_seasons.age`, `depth_charts (depth = 1)`.

## 12. coach_loop — shadow — REPORT_ONLY

- version `protorunc-1`; shadow since season 2026, tick 1.

| metric | value | target | status | note |
|---|---|---|---|---|
| `decisions` · coach loop decisions | 800 | — | · REPORT_ONLY | — |
| `kind:CHART` · CHART decisions | 800 | — | · REPORT_ONLY | — |
| `kind:PROMISE` · PROMISE decisions | 0 | — | · REPORT_ONLY | — |
| `kind:PROMISE_REVIEW` · PROMISE_REVIEW decisions | 0 | — | · REPORT_ONLY | — |
| `kind:INBOX_REPLY` · INBOX_REPLY decisions | 0 | — | · REPORT_ONLY | — |
| `source_mix` · choice_source mix | POLICY=800 | — | · REPORT_ONLY | — |
| `override_rate` · policy override rate | 0 | — | · REPORT_ONLY | chosen_key != policy_key; the policy always ran, the model only where a case was seen |
| `swap_rate` · SWAP rate on close calls | 0.325 | — | · REPORT_ONLY | 260 SWAP choice(s) of 800 chart(s) that offered one |
| `marquee_per_week` · model-backed CPU cases, busiest week | — | <= 4 | — NOT_MEASURED | not measured: the season recorded no model-backed CHART/PROMISE case, so the weekly budget was never spent |

Sources: `agent_loop_decisions (persona_type='coach')`.

## 13. player_loop — shadow — PASS

- version `protorunc-1`; shadow since season 2026, tick 1.

| metric | value | target | status | note |
|---|---|---|---|---|
| `decisions` · player loop decisions | 68 | — | · REPORT_ONLY | — |
| `kind:CONTRACT` · CONTRACT decisions | 65 | — | · REPORT_ONLY | — |
| `kind:LEAK` · LEAK decisions | 3 | — | · REPORT_ONLY | — |
| `kind:INBOX_REPLY` · INBOX_REPLY decisions | 0 | — | · REPORT_ONLY | — |
| `action_mix` · chosen action mix | COUNTER_MIN=35, COUNTER_ASK=24, COUNTER_HARD=3, LEAK_AND_COUNTER=3, STATEMENT=3 | — | · REPORT_ONLY | ACCEPT / COUNTER_MIN / COUNTER_ASK / COUNTER_HARD / REJECT / LEAK_AND_COUNTER |
| `accepts_offered` · contract cases where the engine accepted | 0 | — | · REPORT_ONLY | of 65 CONTRACT decision(s); ACCEPT is an option only when the engine's bar accepts |
| `accepts_chosen` · contract cases the loop accepted | 0 | — | · REPORT_ONLY | — |
| `accept_bar_moved` · acceptances outside the engine's bar | 0 | == 0 | ✓ PASS | a chosen ACCEPT without an ACCEPT option would mean the loop moved the acceptance bar |
| `leak_per_player_season` · most leaks by one player | 1 | <= 1 | ✓ PASS | LEAK hard cap per player per season |
| `leak_per_week` · most leaks in one week | 3 | <= 3 | ✓ PASS | LEAK hard cap league-wide per week |
| `public_share` · public decisions | 0 | — | · REPORT_ONLY | shadow leaks are recorded private (nothing is published) |
| `lo_contract_responses` · league office counter-chooser responses | 65 | — | · REPORT_ONLY | outcome mix COUNTER=65; 65 carried a counter |
| `d2_band` · external holdout / leak-rate band (D2) | not scorable in P5 (D2) | — | — NOT_MEASURED | not scorable in P5 (D2): no external dataset measures this, and P5 option A records the band rather than guessing one; the counterfactual/cap telemetry below is still reported |

Sources: `agent_loop_decisions (persona_type='player')`, `league_office_runs.summary->'personality' (feature='player_loop', _counter_chooser)`.

## 14. owner_patience — shadow — REPORT_ONLY

- version `protorunc-1`; shadow since season 2026, tick 1.

| metric | value | target | status | note |
|---|---|---|---|---|
| `teams_evaluated` · Head coaches evaluated | 32 | — | · REPORT_ONLY | coach_hot_seat rows for the season. A3 coach_changes is a league-health gate and never the owner_patience measurement |
| `hc_shadow_flips` · HC shadow firing flips | 0 | — | · REPORT_ONLY | coach_hot_seat rows whose owner terms would have fired (or kept) a different head coach (fired != owner_fired); 32 row(s) carry an owner_shadow receipt |
| `hc_shadow_flip_rate` · HC shadow firing flip rate | 0 | — | · REPORT_ONLY | shadow firing flips / head coaches evaluated |
| `gm_shadow_flips` · GM shadow firing flips | 0 | — | · REPORT_ONLY | gm_team_seasons rows whose owner terms would have fired a different GM (fired != owner_fired); 32 row(s) carry an owner_shadow receipt |
| `gm_shadow_flip_rate` · GM shadow firing flip rate | 0 | — | · REPORT_ONLY | shadow firing flips / gm_team_seasons rows with a hot-seat decision |
| `tenure_lengths` · Head-coach tenure lengths (seasons) | {"max":14.0,"median":2.5,"min":1.0,"n":32,"p25":1.0,"p75":5.0} | — | · REPORT_ONLY | coach_tenures that had started by the season: a closed tenure length is end_season - start_season + 1, an open one counts to the report season |

Sources: `coach_hot_seat`, `gm_team_seasons`, `coach_tenures`.

## 15. owner_hiring — shadow — REPORT_ONLY

- version `protorunc-1`; shadow since season 2026, tick 1.

| metric | value | target | status | note |
|---|---|---|---|---|
| `hires` · Hires by role | {"DC":6,"HC":6,"OC":10} | — | · REPORT_ONLY | 22 HIRED staff_moves row(s) for the season; GM hires are `gm_profiles` rows, not staff_moves |
| `gm_hires` · GM hires starting next season | 2 | — | · REPORT_ONLY | gm_profiles rows whose tenure starts after the season (the carousel's GM fills) |
| `retread_share` · Head-coach retread share | 0 | — | · REPORT_ONLY | source RETREAD / all head-coach hires (never a hire-quality score, D3) |
| `first_timer_share` · Head-coach first-timer share | 1 | — | · REPORT_ONLY | source POACHED/PROMOTED/OUTSIDE / all head-coach hires; OUTSIDE is the invented outsider |
| `owner_shadow_entries` · owner_shadow entries on hires | {"evaluated_hires":6,"flips":0,"opening_order":0,"owner_meddling":0,"pick":0} | — | · REPORT_ONLY | staff_moves.inputs->'owner_shadow' entries by kind; a hire is evaluated even when the owner terms agreed (`flip: false`), so 0 flips is told apart from never ran (audit F4). The meddling entries are reported under owner_meddling |
| `owner_shadow_flip_rate` · Owner shadow hire flip rate | 0 | — | · REPORT_ONLY | 0 flip(s) over 22 hire(s); 6 hire(s) carry owner_shadow |
| `gm_tier_mix` · GM tier mix | {"PROMOTION":1,"STANDARD":3} | — | · REPORT_ONLY | the tier of each GM hired for the coming season: gm_rollover's hiring_<season>.json sidecar when present, else the filed contract's annual salary in staff_contracts_engine.STAFF_SALARY_SCALES['GM'] (a 0 or out-of-band salary is UNKNOWN) |
| `gm_owner_shadow` · GM search owner_shadow (tier/appeal flip) | {"evaluated":4,"flips":3,"hires":4} | — | · REPORT_ONLY | gm_rollover's hiring_<next season>.json sidecar: every evaluated GM search carries {evaluated, flip}, so a season the owner terms agreed with reads 0 flips, not missing |
| `hire_quality` · Hire quality | — | — | — NOT_MEASURED | not scorable in P5 (D3): nflverse has no GM/OC/DC tenures or hire-quality data; A3 coach_changes stays a league-health gate only |

Sources: `staff_moves`, `gm_profiles`, `staff_contracts`.

## 16. coaching_tree_hiring — shadow — REPORT_ONLY

- version `protorunc-1`; shadow since season 2026, tick 1.

| metric | value | target | status | note |
|---|---|---|---|---|
| `hires` · Hires by role | {"DC":6,"HC":6,"OC":10} | — | · REPORT_ONLY | 22 HIRED staff_moves row(s) for the season |
| `tree_connected_share` · Tree-connected hire share | — | — | — NOT_MEASURED | not measured: tree_provenance is written in active only (this run is shadow); the tree_shadow flips below are the shadow evidence |
| `mentor_edges` · Mentor edges behind hires | {} | — | · REPORT_ONLY | tree_provenance.edge_kind: HC->COORD (a head coach's protégé) or SHARED_STAFF |
| `rehired_proteges` · REHIRED protégés | {"followed_from_hc":0,"rehired_hires":1} | — | · REPORT_ONLY | REHIRED hires and those whose provenance records followed_from_hc (the new head coach's own protégé) |
| `tree_bonus_total` · Tree bonus total | — | — | · REPORT_ONLY | sum of tree_provenance.tree_bonus across hires |
| `tree_shadow_flips` · tree_shadow pick flips | 0 | — | · REPORT_ONLY | hires whose persisted tree_shadow says the tree terms would have picked someone else (10 hire(s) evaluated, so 0 flips is evidence the terms agreed) |
| `tree_shadow_flip_rate` · tree_shadow pick flip rate | 0 | — | · REPORT_ONLY | 0 flip(s) over 10 evaluated hire(s) of 22 |
| `tree_sidecar` · tree_<season>.json sidecar | {"edge_kinds":{},"tree_bonus_total":0,"tree_connected":0} | — | · REPORT_ONLY | — |
| `hire_quality` · Hire quality | — | — | — NOT_MEASURED | not scorable in P5 (D3): nflverse has no coaching-tree or hire-quality data; the tree share and flip rate above are review-only telemetry |

Sources: `staff_moves`, `personality_owners/tree_2026.json`.

## 17. owner_spending — shadow — PASS

- version `protorunc-1`; shadow since season 2026, tick 1.

| metric | value | target | status | note |
|---|---|---|---|---|
| `teams_with_ledger` · Teams with an owner cash ledger | 32 | — | · REPORT_ONLY | owner_cash_ledgers rows for the season (report_card_run.annual files them) |
| `cash_utilisation` · Cash utilisation | {"max":1.553,"median":0.757,"min":0.32,"n":32,"p25":0.474,"p75":0.978} | — | · REPORT_ONLY | (staff_payroll + opex_committed + capex_spent + dead_buyouts) / total_cash_budget per team; a ratio above 1 is an overspend out of the reserve, not a failure by itself |
| `reserve_ratio` · Reserve ratio | {"max":0.68,"median":0.243,"min":0.0,"n":32,"p25":0.022,"p75":0.526} | — | · REPORT_ONLY | accumulated_reserve / total_cash_budget per team |
| `ledger_solvency` · Ledger solvency | {"impossible":[],"teams":32} | — | ✓ PASS | every ledger row has a positive cash budget, non-negative spend buckets and a non-negative reserve |
| `facility_capex_orders` · Facility CapEx orders by wealth band | {"TIER_1":{"categories":{"food_nutrition":1,"weight_room":1},"cost":10000000,"orders":2},"TIER_2":{"categories":{"food_nutrition":2},"cost":17000000,"orders":2},"TIER_3":{"categories":{"food_nutrition":1},"cost":5000000,"orders":1}} | — | · REPORT_ONLY | facility_upgrades ordered this season, grouped by the owner's wealth band (AGGRESSIVE/BALANCED/FRUGAL style differentiation is review-only, D4) |
| `fa_bid_nudges` · owner_spending FA bid nudges | {"applied_only_waves":0,"offers_adjusted":389,"offers_baseline":340,"teams_nudged":16,"waves":3} | — | · REPORT_ONLY | per-wave baseline vs adjusted CPU offer counts from the league-office receipts; an active wave carries the applied counts only. teams_nudged is a distinct-team count over the season |
| `cap_context` · Cap space (team_cap_seasons) | {"median_cap_space":60180000.0,"teams":32} | — | · REPORT_ONLY | cap context only: cash-to-cap is D4 and not scorable in P5 |
| `receipt_errors` · owner_spending receipt errors | 0 | — | · REPORT_ONLY | no owner_spending receipt failed |
| `cash_to_cap` · Cash-to-cap | — | — | — NOT_MEASURED | not scorable in P5 (D4): NFL clubs publish no off-cap cash budgets, staff payrolls or facility CapEx; ledger solvency and style differentiation are the option A checks |

Sources: `owner_cash_ledgers`, `facility_upgrades`, `team_cap_seasons`, `league_office_runs`.

## 18. owner_meddling — shadow — PASS

- version `protorunc-1`; shadow since season 2026, tick 1.

| metric | value | target | status | note |
|---|---|---|---|---|
| `shadow_vs_active` · Shadow vs active decisions | {"hc_hires":{},"signings":{"APPROVE":40,"VETO":6}} | — | · REPORT_ONLY | APPROVE/VETO/PUSH by source: league-office signings (receipts) and head-coach hires (staff_moves owner_shadow). This run's mode: shadow |
| `owner_decisions_rows` · owner_decisions rows | {"by_decision":{},"by_kind":{},"total":0} | — | · REPORT_ONLY | rows the active meddling wrote; a shadow run must write none |
| `shadow_writes` · owner_decisions rows in shadow | 0 | {"max":0} | ✓ PASS | hard invariant: shadow never burns a veto, so it writes 0 owner_decisions rows |
| `receipt_errors` · owner_meddling receipt errors | 0 | — | · REPORT_ONLY | no owner_meddling receipt failed |
| `vetoes_used` · Vetoes by team | {} | — | · REPORT_ONLY | owner_decisions VETO rows per team for the season |

Reasons:

- shadow: the recorded decisions are counterfactual; the hires and signings actually made are the baseline's

Sources: `league_office_runs`, `staff_moves`, `owner_decisions`.

## 19. scout_directors — shadow — REPORT_ONLY

- version `protorunc-1`; shadow since season 2026, tick 1.

| metric | value | target | status | note |
|---|---|---|---|---|
| `shadow_rows` · scout_director_shadows rows | 832 | — | · REPORT_ONLY | counterfactual per-team, per-step diffs for draft classes 2026-2027 |
| `director_steps` · Scouting steps with directors | {"modes":{"shadow":26},"steps":26} | — | · REPORT_ONLY | scout_runs.params->'scout_directors' (U3): the steps that created directors |
| `rank_shift` · Board rank shift | {"max":16.0,"mean":0.992,"mean_of_max":5.617} | — | · REPORT_ONLY | max_abs_rank_shift and mean_abs_rank_shift: how far the director-leaned board moves the neutral one |
| `turnover` · Board turnover | {"top_100_mean":1.3,"top_32_mean":0.834} | — | · REPORT_ONLY | players entering plus leaving the top 32 / top-100 window (a swap counts 2) |
| `report_grade_shifts` · Report grade shifts | {"steps_with_reports":64,"total":3721} | — | · REPORT_ONLY | report grades the director bias would have moved (None = the step stored no report edition) |
| `bias` · Director board bias | {"max_abs":0.5,"mean_abs":0.188} | — | · REPORT_ONLY | the absolute board bias the counterfactual applied |
| `by_lens` · Director lenses | {"CEILING":78,"CHARACTER":208,"TAPE":234,"TRAITS":182,"UNKNOWN":130} | — | · REPORT_ONLY | one lens per director voice |

Sources: `scout_director_shadows`, `scout_runs`.

## 20. media_voters — shadow — REPORT_ONLY

- version `protorunc-1`; shadow since season 2026, tick 1.

| metric | value | target | status | note |
|---|---|---|---|---|
| `shadow_rows` · award_ballot_shadows rows | 68 | — | · REPORT_ONLY | consensus winners the shadow ballot produced for season 2026 (62 All-Pro slot(s), 6 award(s)) |
| `ballots` · Ballots cast | 580 | — | · REPORT_ONLY | award_ballots rows for the season (one per voter and award/slot) |
| `differs_share` · Shadow winners differing from awards | — | — | — NOT_MEASURED | 0 of 0 decided row(s) differ; a row with no baseline `awards` winner has differs NULL and is excluded |
| `rows_without_baseline` · Rows with no awards baseline | 68 | — | · REPORT_ONLY | differs is NULL when `awards` had no winner for that key |
| `awards_detail` · Award-by-award shadow winners | {"COTY":{"baseline":null,"differs":null,"winner":"Jim Harbaugh"},"DPOY":{"baseline":null,"differs":null,"winner":"Myles Garrett"},"DROY":{"baseline":null,"differs":null,"winner":"Rueben Bain Jr."},"MVP":{"baseline":null,"differs":null,"winner":"Christian McCaffrey"},"OPOY":{"baseline":null,"differs":null,"winner":"Christian McCaffrey"},"OROY":{"baseline":null,"differs":null,"winner":"Denzel Boston"}} | — | · REPORT_ONLY | — |
| `vote_distribution` · Shadow ballot vote distribution | {"all_pro_votes":{"max":19.0,"median":6.0,"min":0.0,"n":62,"p25":4.0,"p75":9.0,"unanimous":0,"unanimous_share":0.0},"awards":{"COTY":{"first_place_share":1.0,"points":200,"points_share":0.476,"runner_up_margin":152,"votes":20},"DPOY":{"first_place_share":0.4,"points":116,"points_share":0.276,"runner_up_margin":52,"votes":8},"DROY":{"first_place_share":0.3,"points":99,"points_share":0.236,"runner_up_margin":4,"votes":6},"MVP":{"first_place_share":0.3,"points":73,"points_share":0.174,"runner_up_margin":7,"votes":6},"OPOY":{"first_place_share":0.25,"points":89,"points_share":0.212,"runner_up_margin":19,"votes":5},"OROY":{"first_place_share":0.4,"points":109,"points_share":0.26,"runner_up_margin":37,"votes":8}},"unanimous_awards_share":0.167} | — | · REPORT_ONLY | winner points/first-place votes (plus share and runner-up margin when tally is recorded) and All-Pro vote spread |
| `awards_rows` · Stored awards rows | 0 | — | · REPORT_ONLY | the live `awards` table for the season: the baseline the shadow diff is taken against, never written by a shadow run |

Reasons:

- no stored `awards` baseline for season 2026 (tuning / no-articles season): shadow winners + ballots recorded; differs_share stays NOT_MEASURED (M-1096 P5 Q2)

Sources: `award_ballot_shadows`, `award_ballots`, `awards`.

## How this report is scored

- `PASS`/`FAIL` come only from a target or hard invariant the reader checked; `REPORT_ONLY` is telemetry with no gate.
- `NOT_MEASURED` is an honest verdict, with a reason: a D1-D4 `not scorable in P5` band, or a quantity the database cannot show yet. It is never a silent pass.
- `INCOMPLETE` means the run's evidence is missing (tables, ticks, receipts, lifecycle rows): the feature could not be scored, and the overall verdict stays INCOMPLETE.
- A shadow/active feature's section is produced by `engines/tuning/feature_readers_core.py` (`producers`, `relationships`, `profiles`, `evolution`, `focus_refresh`), `feature_readers_office.py` (contracts, development, trade requests, retirement, loops) or `feature_readers_owners.py` (owners, scouting directors, media voters).
