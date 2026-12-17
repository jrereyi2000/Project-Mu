# T-28 Legacy payloads plan — plaintext gates, single-boot legacy import, and the supersim A/B

**Status:** proposal, awaiting JR's approval (2026-12-17). Written by `t28-legacy-payloads` (`deepseek-v4.1-flash`)
under HANDOFF M-5326 (JR's 2026-12-16 decision on T-28: "yes we should do that, and I suspect the playbooks will
affect simulation numbers, i didn't realize we didn't port over the whole mod, I think that's part of the solution
to fixing the rb numbers we were seeing, or some other of the stats that we couldn't tune").
**Research companion:** [`../reference/T28_LEGACY_PAYLOADS_RESEARCH.md`](../reference/T28_LEGACY_PAYLOADS_RESEARCH.md).
**Related:** `OPEN_DECISIONS.md` D47/D48; `TRADEOFF_REGISTER.md` T-28; `FRANCHISE_MOD_2_2_INVENTORY.md`;
`FRANCHISE_REPACK_SPIKE.md`; `MOD_BUILDING.md`; `RB_ROTATION_MEASURE.md`; `FATIGUE_ROTATION_PROBE.md`;
`P4_06_SUPERSIM_TUNE.md`.

**One-line goal:** settle, with a measured A/B and without decrypting anyone's mod, whether the 275 unported legacy
payloads of FranchiseMod 2.2 (264 playbook XML, 4 `.ftc`, 7 `.lua`) can move supersim RB/untunable stats, and have
the owned-build path (one-file probes, single-boot legacy import, bulk port) ready if the answer is yes.

---

## 0. Survey — what is already known (no re-derivation)

| # | Fact | Consequence for this plan |
|---|---|---|
| S1 | `FranchiseMod2.2.fbmod` (8,446,667 B, build `3487906`) carries 159 `supersim*` EBX + **275 legacy records** (264 XML: 156 off + 108 def; 4 FTC: tuning/franchise/expression/league; 7 Lua: offense/defense/audible/timeout/kicktypes/libfile_common) + 3 collectors + 5 icons; every payload is `FMENC001`; 0 plaintext on disk. | Plaintext is the first gate; never decrypt the `.fbmod`. |
| S2 | The supersim half is complete and live: `Mu_MuSupersimP4Final.fbmod` (p4-final, self-contained 157 EBX, 162 resources, built 3487916) + `Mu_FatigueRotation1.fbmod` (fatrot-1, 13 ops, built 3491796) are enabled in the current `Mu Base` (19 enabled mods; applied `mods.json` 2026-12-15 21:43, sha256 `6d40abe5…`, 19/19 match). | The sim stack is not the gap; the A/B must vary only the legacy layer on top of this stack. |
| S3 | `MmcHarness` has `import-legacy <project> <path> <in.bin>` and `export-mod --legacy`, and `mod_builder` has `legacy-replace`; **only one `.ast`** has ever used that path (`franchise_only_b3491796`). No XML, FTC or Lua has been built, applied or read back. | First gate after plaintext is a **one-file probe per kind** (XML, FTC, Lua), applied and read back. |
| S4 | `mod_builder` runs one `import-legacy` exe call per file; each call boots MMC's editor (13–47 s, ~15–20 s measured for legacy ops). 275 files one at a time ≈ 70–95 min of boots. | A single-boot `import-legacy-batch` is needed before any bulk port. |
| S5 | `supersim_pass_play.throwto_weight_playbook_odds`: vanilla **85** (vs matchup 15); Sabos 2.2 **0**/100; Mu `p4-final` **40**/60. `P4_06` §8.1: at 0 "the play's receiver was chosen by matchup rather than by the called play". | The current pack leaves a 40 % playbook-weight channel in pass target selection; that makes the legacy playbooks plausible movers of targets/RB receiving/rush-pass mix. It is unmeasured whether those 264 XMLs feed that channel. |
| S6 | EA's 2026-06-04 Franchise Deep Dive says playbooks had "too much influence on sim outcomes", SuperSim was re-tuned to reduce (not remove) playbook weight, and "Teams Adapt With Their Roster … applies in gameplay and in SuperSim". Community M27 reports conflict. | JR's hypothesis has documentary support, but the effect size under EA's M27 rebalance must be measured, not assumed. |
| S7 | The 4 FTCs are pre-loaded franchise-common data tables (`bep713/madden-franchise` docs; roster mod's `franchise-franchise-binary.ftc` proven to set roster 80/65, PS years, cap +$40M at franchise creation, P7-01). The 7 Lua scripts are the live-game AI scripts from Sabos Gameplay Mod 1.2.1 (2 identical, 5 changed in 2.2). | FTC: rules/franchise logic, not per-play sim; a fair test needs a **fresh franchise**. Lua: live AI, no evidence of sim execution; test only inside the full arm to prove zero. |
| S8 | Current residuals to explain (P7, FATIGUE_ROTATION_PROBE): RB1 204.0 (real 208), RB2 96.0 (93), **RB3+ 31.0 (49)**, **team RB 335.5 (360)**, RB1 share 62.6 % (57.5 %), top-2 91.3 % (86.6 %), WR1 control 42.9 % vs 40.2 %, QB carries 78.0 vs 61.8, WR carries 7.0. P4_06 §9–§10: TFLs structural, punt/drive-conversion gap (no drive-level sim asset), TE rec avg side effect, QB sacks, RB/WR target share, rush attempts 25.11 vs band 25.92–27.25. P0/P7 repeat spreads: RB2 19.0 carries, team RB 5.0, WR1 1.05 pts; score noise 0.03 (σ ~0.008–0.019). | Decision metrics and noise floor are known; an effect below these spreads is not actionable without more repeats. |
| S9 | Build `3491796` is live; `MmcHarness info` 2026-12-17: `game_build=cache_build=3491796`, `ebx_readable=true`, 1,456,892 ebx; current `Mu Base` applied tree matches config 19/19; FATWINDOW7 reached 285/285 games on the identical `mods.json` sha; no crashlog after 2026-12-15 21:43. | No build-proof blocker to the A/B; if a new patch lands, re-run the proof first. |
| S10 | Public search (2026-12-17): no indexed 3487916+/3491796 FranchiseMod build, no plaintext dump, no repo carrying the 275 payloads. Distribution is Discord-gated with no public licence; `bep713/madden-franchise` is MIT and parses FTCs; MMC/FMT are tools only. | Route A (public release) stays a watch; short-term work is Route B (one-file probes from vanilla + batch command), then author own rules or stop. |

---

## 1. Scope and non-goals

**In scope (when approved):**
- A read-only acquisition watch for a public 3487916+/3491796 FranchiseMod release, and (if one appears) capture of
  its **applied** legacy payloads from `ModData` through the normal MMC route — never decrypting the `.fbmod`.
- One-file harness probes per legacy kind (`XML`, `FTC`, `Lua`): build via `import-legacy` + `export-mod --legacy`,
  `check`, install into `Mu Test`, apply under a launch receipt, read back the applied legacy file's path/size/sha256.
- The single-boot `import-legacy-batch` harness command and `tools/mod_builder` grouping + fallback + tests.
- A/B experiment designs on scratch clones / fresh franchises: current supersim-only stack vs the same stack + legacy
  layer, with attribution arms for XML / FTC / Lua.
- Updating the spec, T-28 records and reports after measurement.

**Non-goals / still forbidden:**
- Calling `FrostyModCryptor` / `FrostyModKeyProvider` / `FrostyModReader.GetResourceData`, or extracting/decrypting
  another author's `.fbmod` payloads.
- Redistributing Sabos' bytes or vanilla EA payloads; publishing extracted data.
- Editing `Mu Base` (except as a later JR-approved, VERSIONED install under the standing rule) or touching
  `CAREER-MU2026` / `CAREER-MUBASE`; all probes and A/B runs stay in `Mu Test` / `Mu Tune` / `Mu Bench` and scratch
  clones or fresh scratch franchises.
- Changing any tuning constant or `data/tuning/frozen.json` (P6-05 freeze stands).
- Paid APIs/cloud generation; no live-mod use in online play.

---

## 2. Design

### 2.1 Acquisition routes (in order of preference)

| Route | Gate | Action | Status |
|---|---|---|---|
| **A — public release for 3491796+** | A public `.fbmod` whose header game build is 3491796+ (or accepted by MMC on 3491796) appears in MMC Discord / Sabos' channel and is downloaded normally. | Verify header with `tools.fbmod_inspect` + `tools.franchise_mod_inventory` (expected 442 records / 275 legacy records; check game_version + header hash). Apply the release through the normal MMC Mod Manager on a **disposable pack** (`Mu Bench`/`Mu Test`, never `Mu Base`) with a recorded config backup; before the next patch, capture the applied plaintext legacy files from `ModData` (the same P4-04 applied-tree method, extended with an `export-legacy`-style capture or direct applied-tree path+sha256 read), and record a manifest. Then W2 probes + W5 A/B. | **Not available as of 2026-12-17.** Watch weekly; do not wait idly for it to start Route B. |
| **B — own vanilla edits (Mu-authored)** | One-file probe per kind proves `export-legacy → edit → import-legacy → export-mod --legacy → apply → read-back` works for XML, FTC and Lua. | Export one vanilla file per kind with `MmcHarness export-legacy` (read-only; 275 vanilla paths already in the index). Inspect schemas: playbook XML is plain XML; Lua is plain text; FTC is the pre-loaded franchise-common table format parsed by `bep713/madden-franchise` (MIT) with schemas from the game (see its README). Re-author only the changes we want (e.g. play-call usage/formations in XML; retention/testable FTC rules; Lua only if a live-game need exists). | **Recommended near-term path.** No author dependency, no decryption; effort depends on schema legibility found in W2. |
| **C — `SabosFranchiseModPatch.exe`** | JR's explicit decision (documented as M-2701 option 3). Opaque 89,716,224 B exe in `SabosFranchiseModPatch.zip`; zip mtime 2026-10-31, PE timestamp 2026-03-24, both weak evidence it predates 2.2. | Do not run in this plan unless JR says so; if JR runs it, capture output as a normal apply and treat it as Route A bytes with provenance. | **JR call only.** |
| **D — author-provided plaintext / export** | Only if JR has a channel to the author; D48 says no contact is feasible today. | Same as Route A after receiving files. | Parked per D48. |

**Provenance rule for any captured bytes:** one manifest row per legacy path: `path`, `logical_size`, `sha256`,
`source` (`applied_public_release` | `vanilla_authored`), `source_build`, `pack`, `captured_at`; stored under a
git-ignored `data/t28/` directory, with only summary/hashes committed in docs. Never commit the payload bytes.

### 2.2 W2 — one-file probes per kind (first gate on PC)

For each kind pick the smallest safe representative:

| Kind | Probe path | Vanilla logical B (from inventory) |
|---|---|---:|
| Lua | `common/luascripts/libfile_common.lua` (also byte-identical to Gameplay 1.2.1) | 2,363 |
| XML (offense) | `common/franchise/playbooks/playbook_off-176.xml` (smallest offensive record) | 26,991 |
| XML (defense) | `common/franchise/playbooks/playbook_def-001.xml` (or the smallest def record; pick in W2) | ~0.5 MB class |
| FTC | `common/franchise/frantkdata/0/franchise-expression-binary.ftc` (smallest FTC) | 255,599 |

Per kind, on `Mu Test` with JR's PC slot and launch receipt:
1. `MmcHarness export-legacy <path> work/<name>.vanilla` → record size + sha256.
2. Make a **no-op byte copy** first (same bytes) as the import probe; then one small marker edit if the format is
   plaintext and safe (e.g. Lua comment/whitespace no-op; XML whitespace; FTC no-op only until parsed) — the probe's
   purpose is byte-opaque import/export, so a byte-identical copy is enough for the first pass.
3. `python3 -m tools.mod_builder build t28_probe_<kind>` using a one-op `legacy-replace` recipe (new slug under
   `data/mod_builds/`, git-ignored) → `check` (`ok: true`, collector chunk(s) present).
4. `install --pack "Mu Test"` (backup config; MMC closed), launch with `MU_LAUNCH_TASK`/pilot `launch --pack
   "Mu Test" --timeout 900`; require `applied_verified: true`, `data_path_source: datapath_old`, `landing_screen:
   "modded"`/`FRANCHISE_LANDING`, `crashlog` empty, `mods.json` fresh.
5. Read back the applied legacy file from `ModData\Mu Test` (path, logical size, sha256) — proving the replacement
   landed, not only that the mod applied. If applied legacy files are not plainly addressable in `ModData`, record
   exactly how they are stored and add a small read-only capture helper to `MmcHarness` (`capture-legacy-batch`)
   in the same PC-approved unit; never decrypt.
6. Repeat the same `legacy-replace` in the same pack as an EBX op to confirm the collector merge still leaves the
   EBX intact (only needed once).

Pass criteria per kind: `check` OK; launch applied + verified; applied-tree legacy sha256 equals the input sha256;
game reaches the menu/franchise landing; `crashlog` untouched. If a kind fails, record the exact refusal and stop
that route for that kind (do not bulk-port).

### 2.3 W3 — single-boot `import-legacy-batch`

**File ownership:** `tools/mmc_harness/MmcHarness.cs`, `tools/mod_builder/harness.py`,
`tools/mod_builder/__main__.py`, `tests/test_mod_builder.py`, `tests/test_mmc_harness.py`, `docs/reference/
MOD_BUILDING.md`, `PROJECT_SPEC.md` (hunks). One builder unit owns them.

**CLI:** `import-legacy-batch <project.fbproject> <manifest.tsv>` where each line is
`<legacy/file/path><TAB><in file>` (blank/`#` lines skipped); a malformed line aborts before any save.
**C# shape (mirrors `EbxSetBatch` + `ImportLegacy`):**
- `Boot.WantLegacy = true; Boot.Start();` once; `if (!File.Exists(manifest)) throw ...`; `var project =
  Projects.Open(projectPath);` once.
- For each line: `var entry = Boot.Am.GetCustomAssetEntry("legacy", Norm(path));` fail if null; read vanilla size
  once via `GetCustomAsset("legacy", entry)`; `var data = File.ReadAllBytes(inPath); Boot.Am.ModifyCustomAsset(
  "legacy", entry.Name, data);` accumulate `{path, type, size, vanilla_size, sha256}`.
- After the loop, **one** `Projects.Save(project, projectPath)`; return `{ok: true, project, ops, files, legacy_manager,
  modified_legacy = LegacyModifiedCount()}`. All-or-nothing semantics: an unresolved path or missing file throws
  before the save (no project write). No path additions (same "replace existing only" rule as `import-legacy`).
- Update `Commands.Usage`; add dispatch case; keep the `Never call` list untouched.

**Python shape:** `harness.PATH_ARGS["import-legacy-batch"] = (1, 2)`. In `__main__.py:plan_build`, collect
consecutive `legacy-replace` ops (already sorted last) into one step `{"kind":"harness","action":"import-legacy-
batch","cmd":["import-legacy-batch", project, work/legacy_imports_1.tsv],"ops":[(path, resolved_file), ...]}`;
`describe` prints the op count; `_write_legacy_ops` writes the TSV. On `HarnessError` containing "unknown command"
fall back to per-file `import-legacy` (same pattern as `_run_single_ebx_sets` for `ebx-set-batch`), printing that the
exe is old. `export-mod --legacy` stays as is.

**Tests (offline):** dry-run with 2 `legacy-replace` ops yields `["info","import-legacy-batch","export-mod"]`; TSV
contents; mixed `ebx-set` + legacy ops order keeps legacy last; fallback path on mocked harness error re-runs
`import-legacy` per file; `convert_args` converts project + manifest paths and leaves legacy/input lines alone;
existing single legacy-replace dry-run test updates or keeps passing when 1 op still batches (choose: batch always,
so update the assertion to `import-legacy-batch`, or keep single op as `import-legacy` and batch only ≥2 — pick
**batch any run of ≥1** for one code path, but keep backward compatibility in the fallback; document).
**PC step:** `bash tools/mmc_harness/build.sh` (writes `C:\Madden27Modding\MuHarness\bin\MmcHarness.exe`), rerun
`info` + a small 2-file batch probe on `Mu Test`; only then bulk port. **Not built in this research session**
because the exe rebuild is a PC write and the C# would otherwise be untested.

### 2.4 W4 — bulk port or own edits (only after W2 probes pass)

- If Route A produced plaintext: build `franchise_legacy_<build>` = the 275 `legacy-replace` ops (one batch) +
  `export-mod --legacy`; check; record the port manifest. Keep the supersim EBX in its own self-contained mod
  (`Mu_MuSupersimP4Final`) plus `Mu_FatigueRotation1`; the legacy layer is a separate self-contained overlay built
  from vanilla (it carries all 275 replacements, not a partial patch). Versioned under a new slug `t28_legacy_<build>`.
- If Route B: author only the Mu-owned deltas after schema inspection, with the same one-op → batch path; keep
  each change documented with a before/after hash. Do not claim parity with Sabos 2.2 unless byte-equal.
- Install target is `Mu Test` for probes; the A/B uses a scratch pack (`Mu Tune` rebuilt from `Mu Base` + overlay,
  never `Mu Base`). Any `Mu Base` install requires JR's word and a VERSIONED recipe (existing rule).
- Port cost estimate: 1 info boot + 1 batch boot (15–30 s plus 275 in-memory `ModifyCustomAsset` + one save of
  ~130 MB logical / 3 collectors — unmeasured; measure in probe) + 1 export boot ≈ minutes instead of ~1.5 h;
  applied-tree read-back adds ~capture time for 275 files.

### 2.5 W5 — the A/B experiment (PC; scratch only)

**Question:** adding the 275 legacy payloads on top of the current shipped supersim stack changes supersim stats or
RB rotation beyond run-to-run noise?

**Design:** two stages; Stage 1 is cheap and isolates playbook/Lua; Stage 2 is only if Stage 1 moves something or if
JR wants the FTC question answered.

**Stage 1 — clone-based (no new-franchise confound; tests 264 XML + 7 Lua):**
- Arms:
  - **A0** — current stack: `Mu Base` 19-mod behavior (or a `Mu Tune` rebuilt as Mu Base + `Mu_FatigueRotation1`,
    identical EBX). No legacy layer.
  - **A1** — same as A0 + `t28_legacy_xml_lua_<build>` overlay (264 XML + 7 Lua from Route A plaintext, or
    Mu-authored equivalents if Route B; **no FTC**). Overlay sits last; verify `mods.json` names + versions and
    applied-file sha256 for a sample of each kind.
- Template: a fixed clone base at one save point (e.g. `CAREER-MU2026` week 2 or the current `CAREER-TUNE-*`
  template used by FATWINDOW; pick the one with a stable known schedule; record template sha256). For each repeat
  clone to fresh names `CAREER-T28-A0R1…A1R3`; never write the template or `CAREER-MU2026`/`CAREER-MUBASE`.
- Repeats: 3 per arm (P4-06 standard), `--to regular-season-end`, via the P4-06 driver pattern (launch under
  `MU_LAUNCH_TASK` with the pack that has the overlay; launch gate `applied_verified`/`data_path_verified`;
  `mods.json` freshness + version stamp; `compare.season_completeness` must be 272/272 else void; capture
  `rotation_probe.measure` per repeat into `madden_tune_t28_*_r<k>` scratch DBs, then drop them).
- Cost estimate: ~22 min per 3-repeat arm in P4-06 (seasons 6.5–7.3 min + launch/copy ~5 min); two arms ≈ 45–60
  min of PC time plus ingest/rotation measurement (~few min), build/install ~2 min, first launch copy. Budget one
  PC window of ~1.5 h.
- Metrics (all pre-registered):
  1. `compare` 398-stat score (mean of 3), per-season max band width, count in band; specifically the residual
     families: `RB.rush_yards.p50`/`rank25`, `RB.rec_yards.p50`/`rank25`, `RB.receptions.rank25`,
     `league.rush_attempts_per_team_game`, `league.rush_yards_per_team_game`, `league.points_per_team_game`,
     `league.punt_punts_per_team_game`, `league.def_tfl_per_team_game`, `league.turnovers_per_team_game`,
     `TE.rec_avg.p50`, QB/WR receiving/rush splits (exact metric keys from `compare`/`targets_2015_2025.json` at
     execution).
  2. Rotation (`rotation_probe.measure`): RB1/RB2/RB3+/team RB carries; RB1/RB2/top-2 rush shares; RB1/RB2/top-2
     rec shares; RB1 downs; WR1 rec-yards control; QB and WR carry leaks; HB chart depth; one-HB team-weeks;
     `restored_gap` must be 0/ok.
  3. Team-level dispersion: per-team season means of rush attempts, pass attempts, RB targets, RB carries; a
     paired per-team diff A1−A0 across 32 teams (same schedule template) to see whether a playbook change shows up
     as team-specific shifts rather than only league medians.
- Decision rule (pre-registered):
  - **Effect found** if any pre-registered target moves beyond A0's own repeat spread AND is directionally toward
    the real target (or away, for a regression), reproduced in the paired per-team diff, with completeness
    gate and score not regressing (>0.03 worse or a stat >2.0 widths) — then proceed to Stage 2 / attribution and
    draft a port recommendation to JR (no automatic tuning change).
  - **No detectable effect** if all deltas sit inside A0 spread and the paired diff has no consistent sign; record
    the confidence bounds from the 3 repeats and close the legacy question for this EBX stack (revisit only if a
    public release/EBX change reopens it). A noisy directional blip is not a win; if JR wants more power, add 2
    repeats (5 total) before judging.

**Stage 2 — fresh-franchise (FTC + attribution; only if Stage 1 positive or JR asks):**
- Because `franchise-franchise-binary.ftc` takes effect at franchise creation, create a fresh offline franchise
  from the same roster/team/settings on each pack (not a clone of an existing franchise). Arms (each created the
  same way, same team/roster/settings, one A/B block of 3 repeats each):
  - **B0** current stack (no legacy);
  - **B1** + 264 XML + 7 Lua (reproduce Stage 1 on a fresh franchise);
  - **B2** + 4 FTC only;
  - **B3** + all 275 (XML + FTC + Lua);
  - optional attribution **B4** + XML only, if B1 differs and FTC is suspected to interact.
- Cost: 4 fresh-franchise arms × 3 repeats is a larger PC budget (creation + 2026 season per repeat; estimate
  2–3 h); TRIM: if B2/B0 show no FTC effect with 1 quick probe season, stop at B1/B3. Prefer running Stage 2 only
  after Stage 1 says XML/Lua matter, or if JR prioritizes FTC.
- Metrics/decision rule as Stage 1, plus franchise-logic outcomes if FTC changes appear (roster limits/cap/age
  curves, A4/A5/A7-style counts only as report-only context; no tuning change).

**A/B guards (must all hold):**
- Scratch pack only (`Mu Tune`/`Mu Bench`), `Mu Base` untouched; pack install rebuilt from current `Mu Base` so
  the 18 base mods + p4-final + fatrot-1 are identical between arms except the legacy overlay (verified by
  `mods.json` hash/names and applied-file sha256 sample).
- Launch receipts verified (`applied_verified`, data path, landing `modded`, no crashlog); every repeat 272/272
  games (`compare.season_completeness`) else void and re-run/record.
- `CAREER-MU2026`/`CAREER-MUBASE` sha256 recorded before/after; no writes to templates; all scratch DBs dropped.
- If Madden/EA patches build during the window, stop and redo the build proof.
- No constants changed; comparison is descriptive against the frozen `p4-final`/`fatrot-1` and targets.

### 2.6 Failure guards and what "done" means

- W2 fails a kind → stop that kind, record refusal; do not attempt workarounds that decrypt or write `Mu Base`.
- W3 batch save is slow/huge or collectors misbehave → fall back to per-file `import-legacy` only for a small
  validated subset; do not ship a broken batch command (tests still land, command gated).
- W5 effect unclear → report confidence intervals and close "no detectable effect"; do not spin more PC time
  without JR.
- T-28 is settled when either: (a) A/B shows a real legacy effect and JR decides to port/author it, or (b) A/B shows
  no detectable effect and T-28 is closed as "legacy not needed for supersim under the shipped stack", or (c) plaintext
  route is inaccessible and JR parks T-28 until a public 3491796+ release.

---

## 3. Risks and mitigations

| Risk | Likelihood | Mitigation |
|---|---|---|
| No public 3491796+ release/plaintext ever appears | High near term | Route B (vanilla `export-legacy` + own edits) does not depend on the author; one-file probes are cheap and useful regardless. |
| A legacy XML/FTC/Lua import breaks at apply or game launch | Medium | One-file probe per kind on `Mu Test` with launch receipts and crashlog check before any bulk batch; stop at first refusal. |
| `import-legacy-batch` one save drops a collector or corrupts project | Medium | Unit tests + 2-file batch probe on `Mu Test`; verify every exported resource/collector in `check`; fallback to per-file. |
| FTC needs a fresh franchise and confounds clone A/B | High | Separate Stage 2 fresh-franchise arms; Stage 1 explicitly excludes FTC. |
| Effect is smaller than 3-repeat noise | Medium-High | Pre-registered decision rule + paired per-team diff; allow 5 repeats if JR wants power; publish CIs, do not overclaim. |
| Mu Tune/Mu Base pack drift during test | Medium | Rebuild test pack explicitly from `Mu Base` snapshot, record `mods.json` hashes, restore config backups; never write `Mu Base`. |
| EA updates build mid-window | Low-Medium | `MmcHarness info` build check before/after; stop and redo proof if changed. |
| Accidentally touching another author's encrypted bytes | Low | Header-only inspection; no `FrostyMod*` crypto calls; tests keep the never-call list; capture only applied `ModData`. |

---

## 4. Tests

- **Offline (no PC):** `tests/test_mod_builder.py` additions for `import-legacy-batch` planning/TSV/fallback;
  `tests/test_mmc_harness.py` path conversion + never-call list unchanged; existing legacy-replace dry-run test
  updated; `tests/test_franchise_mod_inventory.py` unchanged (already covers 442/275 inventory); new offline unit
  for the A/B metrics/reporter if a small script is built (pure functions over snapshot/rotation JSON, no PC).
- **PC (approval required):** one-file probes per kind (W2) with applied read-back; `build.sh` + 2-file batch probe
  (W3); A/B launch/completeness/rotation gates (W5).

---

## 5. Work breakdown (exclusive file ownership) and waves

| Unit | Owner (suggested) | Owns (exclusive) | Deliverable | Depends |
|---|---|---|---|---|
| **W1** Research + plan | `t28-legacy-payloads` (done 2026-12-17) | `docs/reference/T28_LEGACY_PAYLOADS_RESEARCH.md`, `docs/not_started/T28_LEGACY_PAYLOAD_PLAN.md`, T-28 rows in `TRADEOFF_REGISTER.md`/`PRE_CANONICAL_WORK.md`, `PROJECT_SPEC.md` pointer hunk | this doc + research | — |
| **W2** One-file probes + capture check | next PC-approved builder | `data/mod_builds/t28_probe_*` (git-ignored), probe report `docs/reference/T28_LEGACY_PROBE.md` (new), possibly small `MmcHarness.cs` capture helper + tests | per-kind PASS/FAIL with applied sha256 read-back | JR PC approval; MMC closed; launch task |
| **W3** `import-legacy-batch` | builder (offline tests) + PC build step | `tools/mmc_harness/MmcHarness.cs`, `tools/mod_builder/harness.py`, `tools/mod_builder/__main__.py`, `tests/test_mod_builder.py`, `tests/test_mmc_harness.py`, `docs/reference/MOD_BUILDING.md`, `PROJECT_SPEC.md` (hunks) | command + grouping/fallback + tests + docs; exe rebuild on PC | can start after/with W2; exe build needs PC write approval |
| **W4** Port or Mu-authored edits | builder (only if plaintext/Route B approved) | `data/mod_builds/t28_legacy_*` (git-ignored), `docs/reference/T28_LEGACY_PORT.md` (new), `PROJECT_SPEC.md` (hunks) | self-contained legacy overlay mod + manifest (never in Mu Base without JR) | W2 PASS; W3 for bulk; Route A bytes or Route B edits |
| **W5** A/B experiment | PC-approved builder/driver | `data/tuning/runs/t28-ab/` driver (git-ignored), report `docs/reference/T28_LEGACY_AB.md` (new), scratch DBs only | scored A/B + rotation report + decision | W2/W4 pack; PC slot; JR approval |
| **Orchestrator/spec** | `orchestrator-19` | `docs/in_progress/PRE_CANONICAL_WORK.md` T-28 status, final `TRADEOFF_REGISTER` status | status updates after each wave | W2/W5 results |

**Waves:** Wave 1 (done) W1. Wave 2 (after JR approval): W2 and W3-Python offline work can run in parallel; W3 PC
build after W2/PC slot. Wave 3: W4 (if needed) then W3 batch for bulk. Wave 4: W5 Stage 1, then Stage 2 only if
triggered. No agent writes `Mu Base` or starts Madden without JR's approval/PC lease.

**Decisions for JR (§6):** approve a PC window for W2+W3 build; choose Route B now vs wait for Route A; approve
whether W5 Stage 1 runs right after probes (≈1.5 h PC) and whether Stage 2/fresh franchise is wanted if Stage 1
is positive; decide whether Mu-authored playbook/FTC edits are in scope if no public release appears.

---

## 6. Decisions for JR

1. **PC slot for W2 + W3 build:** approve one PC session to export one vanilla XML/FTC/Lua, run the three
   `import-legacy` probes on `Mu Test`, rebuild `MmcHarness.exe` with `import-legacy-batch`, and run a 2-file batch
   probe. Nothing touches `Mu Base`; backups are taken. (Needed for any progress beyond research.)
2. **Route B now vs wait for a public release:** no public 3491796+ FranchiseMod exists as of 2026-12-17. Do we
   start vanilla-authored probes now (recommended — cheap, no author dependency) and watch Discord in parallel?
3. **A/B timing:** run Stage 1 (clones, XML+Lua only, ~1.5 h PC) once an overlay mod exists, or wait for all 275
   including FTC? (Stage 1 is the cheapest direct test of JR's playbook hypothesis.)
4. **Scope of own-authored edits (Route B):** if probes pass and no public release exists, is it in scope to author
   Mu-owned playbook XML/FTC changes from vanilla (e.g. play-call usage/tendencies) to chase RB residuals, or do we
   stop at "not obtainable"?
5. **FTC note:** `Mu Base` now carries `Mu_FatigueRotation1.fbmod` (`fatrot-1`) on the applied tree (2026-12-15
   21:43) while several tuning docs still say "Mu Tune, not Mu Base" — confirm this is the intended post-FATWINDOW
   state so the docs can be aligned (not changed in this session's own hunks).

---

## 7. Spec changes on landing

- `PROJECT_SPEC.md` mod-inspection/franchise-repack paragraph: add the 2026-12-17 3491796 read-only proof result
  (current `Mu Base` 19/19 applied match, FATWINDOW7 285/285, `Mu Base` includes `fatrot-1`), the T-28 research/plan
  links, and the single-boot `import-legacy-batch` command once built.
- When W3 lands: `MOD_BUILDING.md` §3 harness command table + §4 op-kind table + `PROJECT_SPEC.md` mod-builder
  paragraph; when W4/W5 land: their reports and T-28/tradeoff status.
