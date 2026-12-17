# T-28 — Legacy payloads (playbooks / FTC / Lua) research and supersim impact

**Status:** research delivered 2026-12-17 (`t28-legacy-payloads`, `deepseek-v4.1-flash`) under HANDOFF M-5326 (JR's
2026-12-16 decision on T-28: "yes we should do that, and I suspect the playbooks will affect simulation numbers").
**Companion plan:** [`../not_started/T28_LEGACY_PAYLOAD_PLAN.md`](../not_started/T28_LEGACY_PAYLOAD_PLAN.md).
**Related records:** `OPEN_DECISIONS.md` D47/D48; `TRADEOFF_REGISTER.md` T-28; `FRANCHISE_MOD_2_2_INVENTORY.md`;
`FRANCHISE_REPACK_SPIKE.md`; `MOD_BUILDING.md`; `RB_ROTATION_MEASURE.md`; `FATIGUE_ROTATION_PROBE.md`;
`P4_06_SUPERSIM_TUNE.md`; `docs/in_progress/PRE_CANONICAL_WORK.md` (T-28 row).

## 1. Answer in one paragraph

**JR's hypothesis is plausible for the playbook XMLs, weak for Lua and FTC, and unmeasured under the current pack.**
EA's own 2026-06-04 Franchise Deep Dive says playbooks had "too much influence on sim outcomes" in Madden 27 SuperSim
and that SuperSim was re-tuned to reduce (not remove) that influence, and the vanilla supersim asset
`supersim_pass_play` carries `throwto_weight_playbook_odds` (vanilla 85, Sabos 2.2 set it to **0**, Mu's accepted
`p4-final` set it back to **40** of 100 against `throwto_weight_matchup_odds` 60). So a playbook-odds channel exists
in the supersim pass model and the current Mu pack leaves it at 40 %, while the 264 legacy playbook XMLs are not
ported. But **no public FranchiseMod 2.2 build for 3487916/3491796 and no public plaintext of its 275 legacy payloads
was found on the indexed web or GitHub as of 2026-12-17; distribution is Discord-gated with no public licence, and
project rules forbid decrypting the author's `.fbmod`.** The 4 `.ftc` files are franchise-common data tables
(roster/cap/progression/league rules), not supersim play-by-play inputs; the 7 `.lua` files are the live-game AI
scripts shared with Sabos Gameplay Mod 1.2.1 (2 identical, 5 changed in 2.2), with no evidence they run in simmed
weeks. **Read-only proof: build `3491796` is live and EBX-readable, and the current `Mu Base` applied tree
(`mods.json` sha256 `6d40abe5…`, 19 mods including `Mu_MuSupersimP4Final.fbmod` `p4-final` and
`Mu_FatigueRotation1.fbmod` `fatrot-1`) matches its selected pack config 19/19 with no crashlog since — a PASS.**
The next step is the plan's one-file legacy probe + single-boot `import-legacy-batch` + A/B experiment, which needs
JR's PC approval; nothing was launched, saved, built or installed in this session.

## 2. What is missing (carried from the inventory; not re-derived)

`PC_MODS/MMC SABOS M27 Franchise Mod/FranchiseMod2.2.fbmod` is 8,446,667 B, format v9, header game build `3487906`,
sha1/header hash `ea4ac90ba4ada460f8e9837e0b5d757a39e359a6`, title `Franchise Mod`, author `MMC SABOS`, version `2.2`.
Header-only inventory (`tools/franchise_mod_inventory.py`, never decrypting): 442 records / 403 distinct data entries;
438 encrypted records; 159 `supersim*` EBX (157 field-diff assets, 2 zero-diff — all ported in
`franchise_supersim_b3487916` and superseded by the self-contained `mu_supersim_p4_final`), and **275 legacy file
records**:

| Kind | Records | Distinct payloads | Distinct logical B | Stored B (FMENC001) | Ported | Harness write evidence |
|---|---:|---:|---:|---:|---:|---|
| Legacy XML `common/franchise/playbooks/playbook_{off,def}-*.xml` | 264 (156 off, 108 def) | 229 (156 off, 73 def) | 124,809,987 | 3,679,784 | 0 | `import-legacy` + `export-mod --legacy` exists; never carried XML |
| Legacy FTC `common/franchise/frantkdata/0/franchise-*-binary.ftc` | 4 (tuning, franchise, expression, league) | 4 | 5,533,398 | 4,582,336 | 0 | exists; never carried FTC (1.3 carried only tuning) |
| Legacy Lua `common/luascripts/*.lua` | 7 | 7 | 280,574 | 32,488 | 0 | exists; never carried Lua (1.3 has the same 7) |

Every one of the 275 paths exists in the vanilla asset index (`data/mod_builds/_index/madden27_assets.sqlite`), and
`FranchiseMod2.2.fbmod` is refused by MMC Mod Manager on build 3487916+ because its header is pinned to `3487906`.
The inventory is `docs/reference/FRANCHISE_MOD_2_2_INVENTORY.md` §5–§7; the single legacy proof ever built is one
`.ast` with a `Presentation_Common` collector (`franchise_only_b3491796`).

Local check (read-only): the PC holds only `FranchiseMod1.3.fbmod` (2026-10-22) and
`FranchiseMod2.2.fbmod` (2026-11-19 14:17) plus `SabosFranchiseModPatch.zip` (2026-10-31) under
`PC_MODS/MMC SABOS M27 Franchise Mod/`; no newer `FranchiseMod*` file exists on the PC.

## 3. Internet research (searched 2026-12-17)

### 3.1 Public 3487916 / 3491796 release or plaintext: none found on indexed web/GitHub

Searched (queries included `"FranchiseMod" 2.2 Madden 27`, `"MMC SABOS" Franchise Mod`, `"FranchiseMod2.2.fbmod"`,
`"FranchiseMod 2.3"`, `"Sabos Franchise Mod 2.2/2.3"`, `"Franchise Mod" "2.2" 3487916/3491796`, `"frantkdata"`,
`"franchise-league-binary.ftc"`, `"franchise-expression-binary.ftc"`, `"common/franchise/playbooks" "playbook_off"`,
`"common/luascripts" "offense.lua"`, GitHub topic `madden-nfl`, and GitHub repository search for `FranchiseMod`,
`Sabos franchise mod`, `madden27 fbmod`, `madden 27 mod manager`). Findings:

| Source (URL) | Date / fetched | What it says | Value for T-28 |
|---|---|---|---|
| Madden Modding Community — Discord invite `https://discord.com/invite/maddenmoddingcommunity`; X `https://x.com/MaddenModding` | accessed 2026-12-17 | The community hub (~91,981 Discord members per the invite page) where MMC's tools and community mods, including Sabos' mods, are shared; X says MMC "officially released our official modding tool for Madden 27". | Mod files are Discord-distributed, not web-indexed; no accessible public download of FranchiseMod 2.2+ or plaintext. We did not log in or scrape. |
| Sabo's Franchise Mod historical thread, Operation Sports `https://forums.operationsports.com/forums/forum/football/madden-nfl-football/madden-nfl-football-pc/919900-sabo-s-franchise-mod-madden-22-edition` (page 403 on fetch; search excerpts) | accessed 2026-12-17 | Lists "SUPER-SIM STATS — Based entire system around matching NFL 3 yr averages", punting/running/passing rebuilds, franchise logic (morale, archetypes, retirement) and playbook edits. | Confirms the mod historically carried both supersim tuning and legacy playbooks/FTC; not a payload source. |
| EA SPORTS Madden NFL 27 — Franchise Deep Dive `https://ea.com/en/games/madden-nfl/madden-nfl-27/news/madden-27-franchise-mode` (published 2026-06-04) | fetched 2026-12-17 | "Supersim, Rebalanced": feedback was that **playbooks have had too much influence on sim outcomes**; SuperSim was fully re-tuned to reduce volatility and put more weight on ratings/roster quality; "Teams Adapt With Their Roster … That applies in gameplay and in SuperSim", powered by the Persona Engine. | Direct developer statement that playbooks influence Madden 27 SuperSim, reduced but not eliminated. Strongest support for JR's hypothesis. |
| Yahoo/Athlon — Madden 27 November 18 patch notes `https://tech.yahoo.com/gaming/articles/madden-27-patch-notes-gameplay-225435147.html` (2026-11-17) | fetched 2026-12-17 | Nov 18 title update: expanded playbooks (279-play retro playbook, 8 formations; Raiders +45 plays, Eagles/Commanders +21 each), Franchise contract/cap/progression fixes. | Playbooks change per title update; a pre-update legacy port is version-brittle. No payload files. |
| GitHub topic `madden-nfl` `https://github.com/topics/madden-nfl`; GitHub repository searches (API) | fetched 2026-12-17 | Six repos, none Madden 27 mod payloads (Madden 08 recomp, Madden 64, a playbook call-sheet app, utilities); repository searches returned 0 results for FranchiseMod/Sabos/madden27 fbmod (API rate-limited after 4 queries). | No code/repo hosting the 275 payloads or plaintext. |
| `bphit4/MMC-Frosty-Modding-Tools` releases `https://github.com/bphit4/MMC-Frosty-Modding-Tools/releases` | fetched 2026-12-17 | MMC Modding Tools packaged releases (v1.1.0.0/v1.1.0.1/v1.1.0.2 Jul 2026, v1.1.0.4 Sep 3 2026); README: tools built on Frosty for MMC, Madden Discord link. No explicit licence file/text on the README; tool only. | Public tooling, not mod content; we already run v1.1.0.7 from PC. |
| `FMTDev/FMT.Releases` `https://github.com/FMTDev/FMT.Releases/releases`; `FMTDev/FMT.Madden26Plugin` `https://github.com/FMTDev/FMT.Madden26Plugin` | fetched 2026-12-17 | Frostbite Modding Tool: Madden 27 support added in 2026 (initially read-only, then format/mesh/compat), MMC mod-file support in Oct 2026, roster container export; plugin for FMT. Tool only, no patch mods. | Confirms third-party tooling exists; does not distribute Sabos payloads or a 3491796 FranchiseMod. |
| `bep713/madden-franchise` `https://github.com/bep713/madden-franchise` (v4.4.1, `package.json` license **MIT**) and `bep713/madden-franchise-editor` releases | fetched 2026-12-17 | Open-source JS reader/writer for Madden saves **and FTC pre-loaded game files** ("FTC: Pre-loaded file within the game files that contains common data"); editor releases note `.FTC` files come from Frosty Legacy Editor `common/Franchise/FranTkData/0` and are imported back with Frosty. | Public, MIT-licensed parser for FTCs we legally export from our own vanilla game; no mod payloads. Useful for inspecting/authoring our own FTC edits, not for obtaining Sabos's. |
| FootballIdiot "The Madden Resource Editor" `https://footballidiot.com/forum/viewtopic.php?t=22136` (page 403 on fetch; search excerpts) | accessed 2026-12-17 | Community instructions to extract `Franchise-*-binary.FTC` via Legacy Explorer and edit with the Resource Editor. | FTC editing from vanilla is established public practice. |
| Community reports on Madden 27 playbooks vs sim stats (search snippets): EA Forums "Are playbooks actually working?" `https://forums.ea.com/discussions/madden-nfl-27-franchise-en/are-playbooks-actually-working/13724352`; Operation Sports "Madden 27 Franchise Simulation Stats" `…/26931386-madden-27-franchise-simulation-stats`; Reddit `r/Madden` threads `1w3trnm`, `1w3vuxv`, `1wy9oxj`, `1voxrhd`, `1w5dne1` | accessed 2026-12-17 (pages 403/empty on fetch; search excerpts only) | Conflicting anecdotes: some say "Playbooks don't have any effect on stats anymore / locked to team", others say vertical playbooks still move pass totals and scheme/playbook affects sim stats. | Anecdotal only; supports measuring the current pack rather than assuming. |
| `fbmod.com` | fetched 2026-12-17 | Geometry Dash mod site, unrelated. | Excluded. |
| Madden 27 patch tracker `https://maddenturf.com/madden-27-patch-notes/` | fetched 2026-12-17 | Running tracker; last edited 2026-07-27, no Dec 2026 detail. | Not useful for build history beyond launch. |

**Not found:** any public FranchiseMod 2.3+/3487916+/3491796 `.fbmod`, any plaintext dump of the 264 playbooks, 4
`.ftc` or 7 `.lua` files, any repository carrying them, or any public author export. `madden.tools/playbooks` is a
web playbook database (33 formations / 10,174 plays) and does **not** provide the legacy XML payloads.

### 3.2 Licensing / terms boundary

- **Sabos Franchise Mod 2.2:** distributed via the MMC Discord; no public licence or redistribution permission was
  found. Copyright remains the author's. Project standing rule (`FRANCHISE_MOD_2_2_INVENTORY.md`, `MOD_BUILDING.md`,
  `tests/test_mmc_harness.py`): never call `FrostyModCryptor` / `FrostyModKeyProvider` /
  `FrostyModReader.GetResourceData`, never decrypt another author's `.fbmod`. The only permitted route for the
  author's bytes is a public build that the **normal MMC Mod Manager applies**, followed by capturing the applied
  plaintext payloads from `ModData` (the P4-04 method already used for EBX) before the next game patch — or an
  author-provided plaintext export. Do not redistribute captured payloads.
- **MMC tools (`bphit4/MMC-Frosty-Modding-Tools`):** README has no explicit licence statement; we use the installed
  MMC Editor/Mod Manager through their own export/import path (already the project's practice) and do not bundle or
  redistribute them.
- **`bep713/madden-franchise`:** MIT (package.json v4.4.1), usable for own-vanilla FTC inspection/authoring if the
  plan's Route B is approved.
- **Vanilla EA game files** (`playbook_*.xml`, `.ftc`, `.lua`) are EA's copyrighted game data; editing them for a
  local mod through MMC's Legacy Explorer/`import-legacy` is the same local-modification boundary the project
  already uses for `corenode.ast` and `franchise_only_b3491796`. Do not publish extracted vanilla payloads.

## 4. Does each payload kind affect supersim numbers? (technical evaluation)

### 4.1 Payload-by-payload trace

| Kind | What the files are | What they control | Evidence of supersim link | Verdict |
|---|---|---|---|---|
| **264 playbook XML** (156 off, 108 def; `common/franchise/playbooks/`) | Plaintext legacy XML playbooks (per-team/generic/retro; Sabos historically edited playbooks' formations and "real-life play call usage"); 156 off are distinct, 108 def share payloads in 31 groups. Exact XML schema unread (plaintext gate). | Play definitions, formations, situation/star weights, CPU play-call selection; EA says teams adapt playbooks to personnel "in gameplay and in SuperSim". | **Direct link exists in principle.** EA 2026-06-04: playbooks had "too much influence on sim outcomes"; SuperSim re-tuned to reduce it. Vanilla `supersim_pass_play.throwto_weight_playbook_odds` = **85** (vs matchup 15): receiver selection used playbook odds heavily. Sabos 2.2 changed 85→**0** (matchup 100). Mu `p4-final` set **40**/60 (P4_06 §10), so the current pack carries a 40 % playbook-odds weight in pass receiver choice. | **Most plausible legacy lever on supersim numbers (targets, pass/run mix, RB usage).** Whether the game reads these 264 XMLs to compute the playbook odds is unproven; the A/B experiment decides it. Under Sabos 2.2 EBX alone the weight was 0; under current Mu 40 it is live. |
| **4 FTC** (`franchise-{tuning,franchise,expression,league}-binary.ftc`; 1.3 had only tuning, 2.2 added 3) | Pre-loaded franchise-common data tables; `franchise-franchise-binary.ftc` is the rules binary (proven by the community roster-size mod: roster 80 preseason / 65 cut day, PS eligibility, +$40M cap — JR verified in game, P7-01 checklist). `bep713/madden-franchise` parses FTC files with game schemas; the other three are tuning/expression/league tables (names + sizes). | Franchise rules and league logic: roster limits, salary-cap math, progression/expression curves/league settings — loaded when a franchise starts (roster mod "applies only at franchise creation"). | **Not supersim play-by-play.** The per-play stat engine is the supersim EBX set (all 157 touched assets ported). FTC changes can alter a league indirectly (cap/roster/progression feed rosters and ratings over seasons, and may affect franchise-phase gates A4/A5/A7), but do not add a drive/third-down or play-call model to the sim. | **Weak/unlikely direct effect on RB or supersim stat residuals.** Could matter for long-horizon/franchise-logic expectations; should be tested only with a fresh-franchise arm. |
| **7 Lua** (`offense.lua` 174,820 B, `offense_audible` 15,532, `offense_timeout` 37,573, `defense` 39,837, `defense_timeout` 7,989, `offense_kicktypes` 2,460, `libfile_common` 2,363) | Legacy AI scripts under `common/luascripts/`; `FranchiseMod1.3`'s 7 are byte-identical to `SabosMaddenGameplayMod1.2.1.fbmod`; 2.2 changes 5 of 7 (`defense_timeout`, `libfile_common` unchanged). | Live-game CPU AI: offensive/defensive playcalling logic, audibles, timeouts, kick types (`libfile_common` shared library). | **No evidence of supersim execution.** Supersim is an EBX probability model; the scout handoff's P4/P5 work never found a Lua path in simmed weeks. These scripts ship in the Gameplay mod (live AI), not a sim asset set. | **Weak/unlikely direct effect on supersim numbers.** Affects played games' CPU behaviour, not simmed-week box scores; include in the full-legacy arm only to prove it. |

### 4.2 What the numbers say now

- The shipped supersim EBX stack is complete relative to 2.2: 157/157 field-diff assets plus JR-accepted `fatrot-1`
  (`HBSubstitutionFatigueThreshold` 0.4, `MultiplierRb` 2.3; 2 zero-diff assets left vanilla intentionally).
  `Mu_MuSupersimP4Final.fbmod` is self-contained (162 resources, 157 EBX payloads) and built on 3487916.
- Measured residuals the legacy layer would have to explain (FATIGUE_ROTATION_PROBE.md, P7 on `Mu Tune`):
  RB1 204.0 carries (real 208), RB2 96.0 (93), **RB3+ 31.0 (49)**, **team RB 335.5 (360)**; RB1 share 62.6 % (57.5 %),
  RB2 28.8 % (25.9 %), top-2 91.3 % (86.6 %); WR1 control 42.9 % vs 40.2 %; QB carries 78.0 vs 61.8; WR carries
  7.0; P7 score 0.188 (within noise of P0 0.1853) — guard 3 failed under the strict rule and JR accepted it anyway
  (M-4911/M-4919). P4_06 §9–§10 also records structural residuals: TFLs (run-outcome distribution), punting/drive
  conversion (no drive-level sim asset), TE receiving average (side effect of tuning), QB sack distribution, RB
  receiving targets, and possession-model rush attempts (25.11 vs band 25.92–27.25). **The missing carries are not
  recovered by the two fatigue fields; a playbook that changes run/pass mix or RB target distribution is one of the
  few remaining unmeasured levers that could touch them** — which is exactly why the A/B is worth one run.
- However, EA's rebalance reduces per-playbook influence, and the community reports are split on whether M27
  playbooks still move sim stats. Do not assume a win: treat it as a falsifiable experiment with a clear stop rule
  (plan §2.5).

### 4.3 What the hypothesis needs to be true

For the 264 XMLs to move the current pack's sim numbers, all of these must hold: (a) SuperSim reads the legacy
franchise playbook XMLs (not only a modern internal playbook asset) for its playbook-odds/tendency input;
(b) `throwto_weight_playbook_odds` at 40 has a material effect size at `short_pass_yardage` 4.5 / route depths as
tuned; (c) the XML deltas in 2.2 are large enough to move 32-team medians beyond the measured repeat spread
(RB2 ±19 carries, team RB ±5, WR1 ±1.05 pts per P0). The A/B in the plan measures (a)–(c) directly.

## 5. Read-only proof check on build 3491796 (this session)

**What was checked (no Madden launch, no save write, no pack/config write, no `.fbmod` build/install):**

1. **Harness/build identity (read-only `MmcHarness info`):** `ok: true`, `editor_version: 1.1.0.7`,
   `profile: Madden27`, **`game_build: 3491796`**, **`cache_build: 3491796`**, `ebx_count: 1,456,892`,
   `ebx_readable: true`, `key_source: editor_builtin`, fingerprint
   `6693ede1c207867b2ff7239fddd34f4b2bbfb88c`. Build `3491796` is live and EBX-readable.
2. **Selected pack and config:** `C:\Users\jrere\AppData\Local\MMC\manager_config.json` (`Games.Madden27.Options.
   SelectedPack`) = **`Mu Base`**; its pack string lists 70 entries, **19 enabled**, in order ending
   `… Special Teams Formations.fbmod, NO Bootflow Video.fbmod, Mu_FranchiseOnlyB3491796.fbmod,
   Mu_MuSupersimP4Final.fbmod, Mu_FatigueRotation1.fbmod`. The latest pre-change backup is
   `manager_config.backup-20261215-213815-before-mu-base-fatrot1.json` (selected then `Mu Tune`, 18 enabled), i.e.
   **`Mu_FatigueRotation1.fbmod` was added to `Mu Base` on 2026-12-15** (JR's own step after the FATWINDOW window;
   compare `FATIGUE_ROTATION_PROBE.md` "Mu Base is not touched by any agent").
3. **Applied tree `.mods.json` proof:** `C:\Program Files\EA Games\Madden NFL 27\ModData\Mu Base\Data\mods.json`
   written **2026-12-15 21:43:29 -0500**, 3,175 B, **sha256
   `6d40abe5704934941aad6f65f661af6ce8a1baac8876205574b3d96fba1efe28`**; 19 entries, every entry has a version, and
   the names **equal the 19 enabled entries of the selected `Mu Base` pack in the same order** (all 19 files exist
   in `Mods/Madden27`). Last entry `Mu_FatigueRotation1.fbmod v1.0-b3491796` (`fatrot-1`); it also lists
   `Mu_MuSupersimP4Final.fbmod p4-final` and `Mu_FranchiseOnlyB3491796.fbmod 1.0-b3491796`. `datapath.old` points to
   `…\ModData\Mu Base` (mtime 21:43:29). This is the applied-tree comparison the pilot's `applied` proof uses
   (names/versions, no missing/unordered/extra/no_version) — **19/19 PASS**. The exact apply/launch start stamp for
   the 21:43 write is not in the repo (no pilot launch receipt for it); the check is the applied tree vs the selected
   pack config.
4. **Installed mod files vs repo builds (sha256):** installed `Mu_MuSupersimP4Final.fbmod` =
   `6d62045a…b3dc` = repo `data/mod_builds/mu_supersim_p4_final/…fbmod` (check.json `ok: true`, 162 resources,
   157 EBX payloads, header game build 3487916); installed `Mu_FranchiseOnlyB3491796.fbmod` =
   `aa508b11…f607` = repo build; installed `Mu_FatigueRotation1.fbmod` = `3dd1ac75…6aeb` = repo build (header
   game build 3491796, 13 ops, 1 EBX payload `supersim_fatigue`). `Mu_FranchiseSupersimB3487916.fbmod` is present in
   the Mods folder with its repo hash `c64983d6…051d2` but is not enabled in `Mu Base` (superseded by the
   self-contained `p4-final`). Headers parsed with `tools.fbmod_inspect`; no payload was decrypted.
5. **No crashlog since apply:** MMC Manager `crashlog.txt` mtime stays **2026-12-14 05:02:55** (a user-cancelled
   shell launch on Dec 14), i.e. no new refusal line at/after the 2026-12-15 21:43 Mu Base apply. (The game
   directory has no `crashlog.txt`.)
6. **Live application on 3491796 (repo receipts):** the 19-mod list + sha256 `6d40abe5…` is the exact applied tree
   used by the **FATWINDOW** acceptance window (`data/tuning/seasons/FATWINDOW3…FATWINDOW7/evidence/provenance_{start,
   end}.json`: 19 mods, same sha, `Mu_FatigueRotation1.fbmod` last). `FATWINDOW7` ran 2026-12-15 15:18–16:04 on
   `Mu Tune` (pid 23968, launch receipt `data/pilot_runs/2026-12-14_160830_launch/result.json`: `applied_verified:
   true`, `data_path_source: datapath_old`, `landing_screen: "modded"`, `FRANCHISE_LANDING`, `basis: mmc`,
   `missing/unordered/extra/no_version/crashlog` all empty) and completed the 2028 regular season to **285/285
   games** (`FATWINDOW7/REPORT.md`); `FATWINDOW3–6` completed 2026–2027 on the identical applied `mods.json` sha.
   `Mu Base`'s current `mods.json` is byte-identical (same sha256) to that proven Mu Tune receipt, so the current
   selected `Mu Base` pack's mod list/versions are exactly the ones that applied and ran on 3491796. (Not re-proven
   here: a fresh 2026→27 offseason rollover on Mu Base — that is P8-14, a PC session.)
7. **Formats on build 3491796:** `MmcHarness info` confirms the build's EBX/asset index; `MOD_BUILDING.md` §8
   records the 2026-12-08 re-measurement (3487916→3491796, rebuild of `franchise_only_b3491796`, all non-legacy
   `Mu_*` and 15/16 third-party targets present, live launches reached `FRANCHISE_LANDING`). The present proof
   extends that to the current 19-mod `Mu Base` including `fatrot-1`.

**Caveats and mismatch found:** (a) `Mu Base` now carries `Mu_FatigueRotation1.fbmod` (`fatrot-1`) on the applied
tree, while `PROJECT_SPEC.md`, `TUNING_LEDGER.md` and `FATIGUE_ROTATION_PROBE.md` still describe `fatrot-1` as
shipped in `Mu Tune`, not `Mu Base`. That is a JR-side pack change (backup name
`…-before-mu-base-fatrot1.json`, applied 2026-12-15 21:43), not made by this session; flagged in the board NOTICE
so the orchestrator/owner can update those tuning lines. (b) The 21:43 Mu Base write has no pilot launch receipt;
the evidence is the applied `mods.json`, the config backup, `datapath.old`, and the identical-SHA launch/run
receipts from Mu Tune. (c) No game build number beyond 3491796 was observed; if EA patches again, the
build-proof must be re-run.

## 6. Single-boot `import-legacy-batch`: assessment

**Needed: yes, before any 275-file port.** Today `tools/mod_builder` plans one `import-legacy` command per
`legacy-replace` op (`tools/mod_builder/__main__.py`), and each `MmcHarness.exe` call boots MMC's editor and loads
the project (`MOD_BUILDING.md`: 13–47 s a call; the inventory estimates ~15–20 s each). 275 files one at a time is
roughly **70–95 minutes** of boots and 275 project saves, and every call re-opens the same project. The project
already solved this shape for EBX with `ebx-set-batch` (one boot, one project load, one `Projects.Save`).

**Design (put in the plan, not built here):** add `import-legacy-batch <project> <manifest.tsv>` to
`tools/mmc_harness/MmcHarness.cs` beside `ImportLegacy`/`EbxSetBatch`: one `Boot.WantLegacy = true; Boot.Start()`,
one `Projects.Open`, loop lines `<legacy path><TAB><in file>` validating each path against
`Boot.Am.GetCustomAssetEntry("legacy", Norm(path))`, capture vanilla size, `ModifyCustomAsset("legacy", entry.Name,
data)`, accumulate per-file `{path, type, size, vanilla_size, sha256}`; after the loop `Projects.Save(project,
projectPath)` once; return `{ok, ops, files[], modified_legacy, legacy_manager}`. `tools/mod_builder/harness.py`
adds `PATH_ARGS["import-legacy-batch"] = (1, 2)`; `tools/mod_builder/__main__.py` groups consecutive
`legacy-replace` ops into that step (writing a TSV like `_write_ops`), with a fallback to per-file `import-legacy`
when the exe reports "unknown command" (mirroring `ebx-set-batch`), and tests in `tests/test_mod_builder.py` /
`tests/test_mmc_harness.py` (dry-run command shape, TSV contents, fallback, path conversion). `export-mod
--legacy` still produces the merged collector chunks; whether one `Projects.Save` + `WriteToMod` emits all three
collector storages for a mixed XML/FTC/Lua set must be verified by the one-file probes before the bulk port.

**Why not implemented in this session:** building `MmcHarness.exe` runs `tools/mmc_harness/build.sh` on Windows and
writes `C:\Madden27Modding\MuHarness\bin\MmcHarness.exe` (plus a Windows temp launcher), which is a PC write and
outside this session's "PC read-only proof only, no pack writes" boundary; adding untested C# would also be unsafe.
The plan assigns it to a PC-approved builder unit with tests and an explicit rebuild.

## 7. Next actions

1. **JR/orchestrator:** decide the plan's open questions (`T28_LEGACY_PAYLOAD_PLAN.md` §6): approve a PC session for
   the one-file probes + batch command (Route B, vanilla-authored or probe-first), and whether to spend one A/B
   window now with the current (`Mu Base` 19-mod) pack vs a full legacy overlay, or wait for a public 3491796+
   release. No public release/plaintext exists as of 2026-12-17; monitor MMC Discord / Sabos' channel.
2. **If a public 3487916+ release appears:** download only through the normal MMC route, apply it on a compatible
   build in `Mu Bench`/`Mu Test` (never `Mu Base`), snapshot `ModData` legacy payloads (plaintext) before the next
   patch, record per-kind path/sha256/logical size, then run the one-file probe per kind and the A/B in the plan.
3. **If no public release (likely near term):** Route B — one-file probes from vanilla via `export-legacy` →
   `import-legacy` on `Mu Test`; build `import-legacy-batch`; then either mirror Sabos-equivalent rules in our own
   playbook/FTC edits or stop at "legacy payloads not obtainable; no supersim effect measured". Do not change
   `Mu Base` without JR's word and the VERSIONED-install rule.
4. **Spec/records:** T-28 tradeoff entry updated with this proof + plan pointer; T-28 row in
   `PRE_CANONICAL_WORK.md` updated; `PROJECT_SPEC.md` mod-inspection paragraph updated with the proof and docs.

## 8. Board/session boundaries

- No Madden launch, no save write, no pack/config write, no `.fbmod` build/install, no `MmcHarness` write command;
  the only PC execution was read-only `MmcHarness info` and file reads/hashes.
- No decryption of any `.fbmod`; all mod inspection was header-only (`tools.fbmod_inspect`,
  `tools.franchise_mod_inventory`), per the standing rule.
- No paid API; web research used the provided search/fetch tools only.
