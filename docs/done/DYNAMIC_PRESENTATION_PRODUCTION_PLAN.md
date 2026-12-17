# Project Mu: Dynamic Presentation Production Integration Plan (P8-13)

**Status:** built and on main (2026-12-16); offline waves U1–U6 complete, PC track P0–P4 acceptance/cut-over and conditional Build 2 owed; committed production mode remains `"packs"`.
**As built (wave 1):**
- U1: committed `data/presentation/production.json` default `mode: "packs"`, `pipeline/presentation.py` config/validator/CLI, and static-mode `Choice`/`switched`/`choose`/`main` in `pipeline/mod_packs.py` (unmodified caller behavior until U4; explicit missing/invalid config raises; static write validates base entries without `mods_dir`, file/SHA validation is available to callers/release gate).
- U2: `import-res`/`import-cas` verbs implemented and D35/owned-prefix gated with readback; `.casrecord` survey pins 8-byte BE block headers (48 retained media records: 25 Oodle RIFF EBX + 23 stored WebM/EBML chunks; committed primetime fixtures are raw IBX1). `harness.py` converts `--in` as a path and the new option values. U2 adds no media destinations to the 17-path D35 list itself; U3 must enumerate any in-place media write targets in the build's generated allow-list.
**As built (wave 2):**
- U3 (audit-cp M-5213 conservative default): default **226-spec manifest plans 384 deterministic harness steps** with zero deferred; all 50 `font_ttf` rows (incl. the 5 D35 original-identity Font RES) use `res-clone --zero-meta --register-font --in <staged TTF> --in-sha256 <pinned sha>` so the RimeTtfAsset EBX/registration chain is preserved; the 49 in-place movie/flow specs across 25 owner paths are excluded as `known_media_gaps` pending JR's D35 ruling (`APPROVED_IN_PLACE_MEDIA_PATHS` empty; `validate_manifest` refuses unapproved in-place EA media); allow-list is exactly D35's 17 paths; staging receipts/disk SHA-256 checked at plan time. `import-res`/`import-cas` remain implemented for jr-approved in-place specs.
- U4: `game_launch` and `watch_save.prepare_next_week_mod_pack` read `presentation.active_mode()`/`load_config()`, call `choose(g, mode=mode)`, validate static base entries before write/launch, report/refuse `presentation: …` errors (dry-run included), and return/log the presentation mode/expected window (result gains `presentation`; early refusals carry `None`). Packs-mode logs/behavior unchanged.
**As built (wave 3):**
- U5: `tools/presentation_builder/release.py` dedicated `Mu Base` release gate: read-only `check` (config/static, acceptance report/JR, mod SHA-256, preflight `MATCH`, MMC closed fail-closed, safe `Mu_*.fbmod` target, planned clean `Mu Base` with static entry enabled/legacy groups off/order preserved), dry-run `install` default, gated `--apply` (only from default production config path; backs up `manager_config.json` and any replaced mod, writes pending receipt first, copies to `Mods/Madden27/<target>`, updates/selects `Mu Base`, writes static config + final `data/mod_builds/mu_presentation/release_receipt.json`; any partial failure restores mod/manager_config/config, writes failed receipt and raises `ReleaseError` with backup paths; rollback instructions); exit 0 pass/applied, 1 gate refusal including valid non-static config, 2 invalid/missing config; generic `tools/mod_builder/install.py` frozen-ledger `Mu Base` rule untouched.
- U6: production runbook/acceptance template `docs/reference/DYNAMIC_PRESENTATION_PRODUCTION.md` (mode/config, native-only expected-network limits, build/release commands, Q1–Q6 defaults, P0–P5 PC track, unfilled Seat-1 acceptance matrix/record template, Build-2 residuals) and `docs/MOD_INSTALL.md` §4 static-mode subsection. Open note: `build.py` exports header version `1.0` while config default `mod.version` is `1.0-b3491796` — record actual built header version in P4 or align in a follow-up.
**Post-audit fixes (2026-12-16, audit-cp M-5213, `dyn-pres-audit-fix`):**
- F1 HIGH: `res-clone --in FILE --in-sha256 HEX` added to MmcHarness (SFNT validation, payload SHA check, readback); all 50 font steps keep the RimeTtfAsset EBX/rimefontconfig chain and staged TTF payload; plan test pins every `FontLookup[0].FontAssetPath` target to a `--register-font` writer.
- F2 MED: `release install --apply` writes a pending receipt first, wraps all writes in try/except, restores mod/manager_config/config on any failure, writes a failed receipt with backup paths, raises `ReleaseError`; `main` catches unexpected exceptions and exits 1.
- F3 MED (conservative, no JR ruling needed): `--apply` accepts only the default production config path; `validate_base_entries` in packs mode refuses an enabled configured static mod; `game_launch`/`watch_save`/`mod_packs write` validate in both modes.
- F4 MED (conservative default per recommendation): D35 stays 17 approved paths; the 25 in-place media owner paths (49 specs) are removed from Build 1 as `known_media_gaps`; `validate_manifest` refuses any in-place media spec outside `APPROVED_IN_PLACE_MEDIA_PATHS` (empty); `qa.csv`/allow-list remain the 17 D35 paths. **Open JR question:** extend D35 to those 25 paths or keep them as a recorded gap?
- F5 MED: `import-cas --kind chunk` loads the owner EBX and requires its object graph to reference the chunk GUID before `ModifyChunk`.
- F6/F7/F8/F9/F10/F11: `manager_running` fails closed on tasklist error/empty output; `import-res` overlay preserves existing RES metadata unless `--meta-hex`; exit-code docs match code (1 valid non-static, 2 invalid/missing); all callers validate raw Mu Base before building packs; plan/runbook record `--apply` selects `Mu Base` and rewrites static config; replaced-mod backup location note retained.

**Builds on:** [`OWNED_PRESENTATION_MOD_PLAN.md`](../in_progress/OWNED_PRESENTATION_MOD_PLAN.md) (asset-ownership successor, approved 2026-11-19), [`DYNAMIC_PRESENTATION_HANDOFF.md`](../in_progress/DYNAMIC_PRESENTATION_HANDOFF.md), [`DYNAMIC_PRESENTATION_RESEARCH.md`](../in_progress/DYNAMIC_PRESENTATION_RESEARCH.md), [`DYNAMIC_PRESENTATION_RESOURCE_AUDIT.md`](../in_progress/DYNAMIC_PRESENTATION_RESOURCE_AUDIT.md), [`DYNAMIC_PRESENTATION_MOD_PLAN.md`](../_archive/DYNAMIC_PRESENTATION_MOD_PLAN.md) (2026-11-01 exploration, superseded), `PROJECT_SPEC.md` dynamic presentation section, and the P8-13 rows in `docs/CLOSE_OUT_CHECKLIST.md`.

**Goal:** Finish P8-13 as a production integration, not a research spike. Ship **one static `Mu_Presentation.fbmod`** that Madden itself switches between consecutive Franchise games from native context (ordinary afternoon follows the away team's conference: AFC → CBS, NFC → FOX; TNF/SNF/MNF take precedence; holiday themes stay native), keep it enabled in `Mu Base`, and make `pipeline/mod_packs.py` stop switching third-party broadcast/scorebug/logo/music mods per game while it keeps switching **crowd** and **ball/BCA**. Everything stays behind a committed mode switch with a **packs fallback** until the owned mod passes a live PC acceptance matrix and JR approves the cut-over.

**Delivers:**
- A committed production presentation policy (`data/presentation/production.json`, default `mode: "packs"`) and pure validator/CLI (`pipeline/presentation.py`)
- Static presentation mode in `pipeline/mod_packs.py`, wired through `pipeline/game_launch.py` and `pipeline/watch_save.py`: fresh `Mu Static …` pack names, legacy broadcast/scorebug/logo/music entries forced off, static mod left enabled, crowd and ball unchanged
- A complete offline owned-mod build: the 49 deferred movie/flow specs and the staged TTF payload import wired through explicit new MmcHarness import verbs, so `tools.presentation_builder build` plans **zero** deferred steps
- A dedicated presentation release gate (`tools/presentation_builder/release.py`) for installing the accepted mod into `Mu Base` without weakening the tuning-ledger rule in `tools/mod_builder/install.py`
- A live-PC acceptance brief and evidence reference (`docs/reference/DYNAMIC_PRESENTATION_PRODUCTION.md`), and the docs/spec/checklist updates needed to close P8-13

---

## 0. Survey (code facts that set the scope)

| # | Fact (file:line) | Consequence |
|---|---|---|
| S1 | `pipeline/mod_packs.py:46-52` matches four presentation groups (`PRESENTATION`, `MUSIC`, `SCOREBUG`, `LOGOS`); `:164-183` switches all of them per game, plus `CROWD` and `BALL_*`. `:92-98` `broadcast_window` already encodes the accepted policy (Thu ≥ 18:00 → TNF; Mon → MNF; Sat/Sun ≥ 18:00 → SNF; else AFC → CBS / NFC → FOX). | Production selection today is 100% pack-based. The accepted native rule in the research and the Mu-side rule agree by design, so **one static mod can replace the four switched groups** while `broadcast_window` stays the single Mu-side expectation for receipts and logs. |
| S2 | `pipeline/game_launch.py:153-170` builds the pack from `choose(g)` → `build_pack(base, choice)` → `write_pack`; `pipeline/watch_save.py:517-556` does the same for the next week's user games. | Exactly two production call sites need static-mode wiring (plus `mod_packs.py`'s own CLI `plan`/`write`, `:454-...`). |
| S3 | `data/mod_builds/mu_presentation/` does not exist; `python3 -m tools.presentation_builder build --dry-run` (2026-12-16) reports **275 specs, 384 harness steps, 49 deferred steps**: `1 flow_res`, `24 movie_chunk`, `24 raw .casrecord movie ebx_edit` (`tools/presentation_builder/build.py:700-741, 1126-1128`; `manifest.py:719-...`). `build.py:1126-1128` makes a build with any deferred step `partial`/`ok: false`. | The owned package is not buildable complete yet, even before the live PC step. The 49 deferred movie/flow entries are the in-scope matchup/replay/halftime media and the merged pregame chooser. |
| S4 | `OWNED_PRESENTATION_MOD_PLAN.md:4-7`: the live `ebx-diag` receipt, live `mu_presentation.fbmod` export and Seat-1 matrix are still pending; **the staged TTF payload import is not wired** (`res-clone` carries the source RES bytes today); the 17 D35 original-identity overwrites are not live-proven. Its Wave-1/2 Python code and tests are on `main`. | P8-13's mod side is **built offline but unproven live and incomplete for 49 media/flow specs + font bytes**. |
| S5 | `data/mod_builds/packaging_probe_REPORT.md:1-30`: Probes A/B/C and all probe `.fbmod`s are stamped **3487906**; Probes A/B are packaging halves because the 3487906 RIFF writer could not write `ScoreHud_MH`/`ScoreHudWrapper`/`GameScoreSmallBannerWidget_MH`; Probe C is the only complete probe and is not live-tested. `docs/reference/MOD_BUILDING.md:297`: the live game moved to **3491796** on 2026-12-08 (`MmcHarness info` = 3491796, cache heuristic fallback after the cache-layout miss; 15/16 third-party mods had targets present, `Mu_FranchiseOnly` had to be rebuilt for the collector move). | Every owned-builder and packaging-probe assumption (asset shapes, class GUIDs, wrapper topology, bundle answers) must be **refreshed on the current live build** before a complete export. A 3487906-stamped mod is refused on 3491796 (`MOD_BUILDING.md:297`). |
| S6 | `DYNAMIC_PRESENTATION_RESEARCH.md:5, 19, 275-295`: v0.5.1 passes native → cyan → native in-process same-stadium AFC → NFC → AFC and NFC → AFC → NFC; ordinary TNF/SNF/MNF and AFC-away SNF Quick Play render natively; **Monday/Thursday discrepancy, the Week12 holiday-precedence observation, AFC-away TNF/MNF and the full mixed-night lifecycle remain open**; arbitrary CBS/FOX choice for an identical afternoon matchup is **not** demonstrated and no manifest/bridge consumer is justified. | The production route is native-only and schedule-deterministic. Production code must record the expected window for audit, not pretend to command an override. Primetime/holiday edge cases need explicit PC acceptance rows. |
| S7 | `DYNAMIC_PRESENTATION_HANDOFF.md:27-34, 40-45, 55-60`: one static mod switches presentation without pack change or restart; verified afternoon/primetime families and CBS/FOX movies/wipes; still open: night/holiday halftime, CBS ticker/postseason/font styles/QB panel/ID & touchdown media, shared-logo/timeout flows, source reconciliation, team logos and broadcast music, same-session matrix, one-package consolidation; v0.41/v0.43 mixed-half-time-outro attribution is unresolved (`RESEARCH.md:1028-1090`). `OWNED_PRESENTATION_MOD_PLAN.md:54-55, 72-80`: Build 1 includes the visual broadcast stack only; **Team Logos and Broadcast Music/Audio are explicitly deferred to Build 2 per D2**, although JR earlier added both to final P8-13 scope (`DYNAMIC_PRESENTATION_RESOURCE_AUDIT.md:111-131`; `HANDOFF.md:59`). | The plan must separate **Build 1 cut-over** (visual broadcast stack) from **Build 2 scope** (logos/music) and ask JR to confirm whether P8-13 can cut over Build 1 first. Layering the three research mods is ruled out: 121 of 126 shared names conflict and no shared visual texture is safe to layer (`HANDOFF.md:60`). |
| S8 | `DYNAMIC_PRESENTATION_RESOURCE_AUDIT.md`/`HANDOFF.md`: CBS 134 unresolved rows (98 differing payload, 36 absent incl. 4 banner layouts, ticker, corners, 2 font styles), night gaps (shared logos, timeout/two-minute flows, TNF `halftime_p`/`halftimeshow_p`), add-ons: logos share 446 keys with 127 differing payloads; music shares 239 keys with 202 differing payloads and overlaps 72 afternoon audio identities. No shared visual texture among the three primetime mods is safe to layer (121 conflicting shared names, 5 header-identical `RES` owning conflicting DDS chunks). | Build 1 cannot be claimed as full source parity for every third-party visual/audio record. Acceptance must state exactly which components are covered, and Build 2 (if in P8-13) is a separate scoped plan. |
| S9 | `docs/CLOSE_OUT_CHECKLIST.md:66`: P8-13 is `☐ — (PC) + JR`, says the full-vs-skipped halftime acceptance run (`Mu Halftime Route Marker` v0.42 / `Mu Halftime Outro Marker` v0.43) is still owed and remaining integration follows the verdict; `:510` lists what's left: full + skipped halftime for both fixtures in one process, night media, source reconciliation, logos/music, same-session matrix, closing the three-mod stack into one package. `docs/reference/OPEN_DECISIONS.md:188-189`: the genuine open item is the production cut-over plan. | This plan closes the missing **integration plan**; the PC rows remain JR/Seat-1 work and are enumerated in §5 PC track. |
| S10 | `tools/mod_builder/install.py:140-146` refuses `Mu Base` for any build that is not a JR-frozen tuning-ledger version in `data/tuning/frozen.json`; `tools/presentation_builder/build.py` `install_brief` also refuses `Mu Base` and only installs to `Mu Test`. | Installing `Mu_Presentation.fbmod` permanently into `Mu Base` cannot use the generic installer and must not pollute the tuning ledger. It needs its own release gate and JR's explicit acceptance. |
| S11 | `pipeline/mod_packs.py:244-331` `pack_fingerprint` and `:333-...` `applied_mods`; `tools/madden_pilot/jobs.py:3871-3889` prove a launch from `ModData/<pack>/Data/mods.json`; `tools/mod_builder/version.py:17-23` records that MMC does not re-copy a pack whose name already matches. | A static-mode pack that reuses an old `Mu <window> <tier> <ball>` name could be served from a stale applied `ModData` tree. Static mode uses **fresh `Mu Static …` pack names**, and launch/mod checks keep reading the applied tree receipt. |
| S12 | Existing tests: `tests/test_mod_packs.py:101-140` pins pack-mode switching; `tests/test_game_launch.py:118-131` pins pack writing; `tests/test_watch_save.py:517-605` pins next-week pack writing; `tests/test_presentation_{manifest,build,preflight}.py` and `tests/test_mmc_harness_presentation.py` cover the owned builder offline. | No static-mode policy, config validator, release gate, complete-builder import verbs or PC-cutover runbook exists yet. All existing tests must stay green. |

---

## 1. Scope

**In (this plan):**
- **Production selection policy:** committed config + pure validator + static mode in `pipeline/mod_packs.py`, wired through `pipeline/game_launch.py` and `pipeline/watch_save.py`. Static mode forces the four legacy broadcast groups off, keeps `Mu_Presentation.fbmod` enabled from `Mu Base`, keeps crowd/ball/BCA switching, and records the expected network from `broadcast_window`.
- **Complete owned-mod offline build:** the 49 deferred movie/flow specs and staged TTF payload import wired through MmcHarness verbs; zero deferred steps in a full build plan.
- **Production release gate:** a dedicated `Mu Base` install/rollback path for the accepted presentation release, with config/acceptance/sha/preflight checks and a backup.
- **PC track (JR approval each time):** current-build refresh and probes, live owned export, Seat-1 acceptance matrix (including the owed halftime run), cut-over to `static`, evidence doc.
- **Tests and docs:** synthetic/offline unit tests per unit; `docs/reference/DYNAMIC_PRESENTATION_PRODUCTION.md`, `PROJECT_SPEC.md`, `docs/MOD_INSTALL.md`, and checklist/status updates.

**Out (non-goals):**
- Rebuilding/consolidating the three v0.28/v0.3 research mods into a layered package. Offline dependency evidence already shows the shared slots cannot be layered; the owned builder is the production path and the research stack stays reference/fallback evidence.
- Build 2 (Team Logos, Broadcast Music/Audio) implementation. It is scoped separately after JR answers Q1; the Build-1 cut-over does not silently claim those components.
- Crowd density and ball/BCA static routing — `pipeline/mod_packs.py` remains their production selector.
- An arbitrary CBS/FOX override for an otherwise identical afternoon matchup, save field, Lua script or runtime bridge (not demonstrated by R3; rejected as unneeded for the accepted deterministic rule).
- Decrypting third-party `.fbmod` payloads, touching the game/save/pack on the offline route, editing `docs/in_progress/DYNAMIC_PRESENTATION_{HANDOFF,RESEARCH}.md` (already dirty working-tree local files), tuning constants/`data/tuning/frozen.json`, or P8-15 portraits.
- Re-running the research probes A/B/C unchanged on 3487906; they must be rebuilt for the current build.

---

## 2. Design

### 2.1 Production configuration (`data/presentation/production.json`, new)

Committed JSON, schema version 1, default `mode: "packs"` so merging offline changes nothing in production:

```json
{
  "schema_version": 1,
  "mode": "packs",
  "mod": {
    "file": "Mu_Presentation.fbmod",
    "version": "1.0-b3491796",
    "game_build": 3491796,
    "header_hash": null,
    "sha256": null,
    "acceptance_report": null,
    "accepted_by": null,
    "accepted_on": null
  },
  "pack_prefix": "Mu Static"
}
```

- `mode` is `"packs"` or `"static"`. A missing config file means `"packs"`; an unreadable or invalid config raises `PresentationConfigError` rather than guessing.
- In `mode: "static"`, `mod.file`, `mod.version`, `mod.game_build`, `mod.sha256` (64 hex), `mod.acceptance_report` (repo-relative existing file), `mod.accepted_by == "JR"` and `mod.accepted_on` are all required. `header_hash` is filled from the build receipt when available.
- `pipeline/presentation.py` (new) exposes:
  - `PresentationConfigError(ValueError)`
  - `load_config(path=None) -> dict` (default `data/presentation/production.json`; validates schema and static-required fields)
  - `active_mode(path=None) -> str` (`"packs"` when no config; raises on invalid)
  - `validate_base_entries(base_entries, config, mods_dir=None) -> list[str]`: in static mode requires `(mod.file, True)` in the base pack, **no enabled entry matching `mod_packs.PRESENTATION/MUSIC/SCOREBUG/LOGOS`**, and (when `mods_dir` is given) the mod file exists and its SHA-256 matches `mod.sha256`; in packs mode returns `[]`.
  - `check_live(config=None, config_path=None, mods_dir=None) -> dict` for `python3 -m pipeline.presentation check [--config PATH] [--mods-dir DIR]`: reports mode, config errors, base-pack validation against the live MMC config, and expected pack naming. `show` prints the active config.
- `broadcast_window`, `parse_game_time`, `Choice` remain in `pipeline/mod_packs.py` as the single Mu-side rule; the config module does not duplicate them.

### 2.2 Static mode in `pipeline/mod_packs.py`

- `Choice` gains `mode: str = "packs"` (default preserves every existing constructor/test). `pack_name`:
  - `packs` → existing `Mu <window> <tier> <ball>` (unchanged);
  - `static` → `Mu Static <window> <tier> <ball>` (fresh namespace avoids stale `ModData`/same-name pack reuse; S11).
- `choose(g, mode="packs") -> Choice` passes `mode` through.
- `switched(name, choice)` keeps its regex rules; when `choice.mode == "static"`, an entry matching `PRESENTATION`, `MUSIC`, `SCOREBUG` or `LOGOS` returns `False` (legacy mods are switched **off** in every generated pack). `CROWD`, `BALL_BCA`, `BALL_MUDDED` and every unmatched entry keep today's behavior. `Mu_Presentation.fbmod` is unmatched, so its `Mu Base` enabled state is preserved.
- `build_pack(base_entries, choice)` stays the single pack builder; no separate static pack builder.
- `mod_packs.main` (`plan`/`write`) reads `presentation.active_mode()` and calls `choose(g, mode=mode)`. `plan` prints the mode and expected broadcast window; `write` validates the base entries in static mode before writing.

### 2.3 Caller wiring (`pipeline/game_launch.py`, `pipeline/watch_save.py`)

- `game_launch._launch`:
  - `mode = presentation.active_mode()`, `cfg = presentation.load_config()` (packs mode ignores missing file);
  - `choice = mod_packs.choose(g, mode=mode)`;
  - after `entries = mod_packs.build_pack(...)`, call `presentation.validate_base_entries(entries, cfg, mods_dir=...)` in static mode; errors refuse with `refused: "presentation: …"` before any write/launch (dry-run reports them too);
  - the returned result gains `"presentation": {"mode": mode, "expected_window": choice.window, "mod": cfg.get("mod", {}).get("file") if mode == "static" else None}`.
- `watch_save.prepare_next_week_mod_pack`:
  - same `mode`/`cfg` load and `choose(g, mode=mode)`; validate base entries once before writing any pack; a validation error logs a skip line and writes nothing;
  - log line for static mode: `<pack> | Presentation: static <file> (native expected <window>), Music: static/owned, Crowd: …, Ball: …`; packs mode log unchanged;
  - `write_pack(path, c.pack_name, mod_packs.build_pack(base, c), ...)` uses the mode-bearing `Choice`.
- No database schema, save field, or `madden_pilot` code changes are needed: `madden_pilot` already reads `pack_fingerprint`/`applied_mods` from the config and `ModData/<pack>/Data/mods.json` (S11).

### 2.4 Complete offline owned-mod build (media/flow + staged fonts)

Two new builder-side MmcHarness operations (same owned-prefix/D35 allow-list rules as the other write verbs; readback required before saving; never decrypts):

1. `import-res <project> <dest-asset-or-res-name> --in FILE --res-type 0x<code> [--bundle B[,B]] [--meta-hex HEX]`:
   - writes a new/overlaid raw `RES` record from staged bytes (zero or explicit metadata), for the merged `prg_sizzle_flow_p` `flow_res` (`.bin`) and the five CBS `0x063994C5` Font RES payloads when staging must use the **staged TTF bytes** rather than the source RES bytes (`OWNED_PRESENTATION_MOD_PLAN.md:5`);
   - validates type/length/SHA against the staged receipt and returns `{destination, res_name, res_type, bytes, sha256}`.
2. `import-cas <project> <asset> --in FILE [--kind ebx|chunk|res] [--bundle B[,B]] [--chunk-guid GUID]`:
   - imports a staged `.casrecord` payload as the named asset's EBX record, RES record or chunk (the 24 raw `.casrecord` movie `ebx_edit` specs and the 24 `movie_chunk` specs). U2 starts with an **offline format survey** of the retained `.casrecord` fixtures and pins the parser in tests; if a record kind cannot be represented through the supported writer, U2 reports the blocker instead of hand-writing unsupported bytes.
   - wire the two new verbs into `tools/mod_builder/harness.py` path/arg conversion and document them in `tools/mmc_harness/README.md`.

`tools/presentation_builder` wiring (U3):

- `plan_build` maps `flow_res` → `import-res`, `movie_chunk` / raw media `ebx_edit` → `import-cas`; **zero** `manual_or_deferred_step` entries remain for the default manifest. `run_build` still marks a build partial if any deferred step were ever re-introduced.
- All 50 `font_ttf` rows carry staged TTF payloads; `stage.py` copies those bytes into `work/staged/`, and `build.py` emits `res-clone --zero-meta --register-font --in <staged> --in-sha256 <pinned sha>` so the RimeTtfAsset EBX/registration chain is kept and the payload has the manifest's pinned SHA-256 (audit-cp F1). Conservative default after M-5213 F4: `manifest.py` excludes the 49 in-place media specs (25 owner paths) as `known_media_gaps` pending JR's D35 ruling; counts (`226` specs, `384` steps, 17-path allow-list) are pinned in the tests.
- Manifest/plan steps remain deterministic and offline; `.fbmod` export still requires the live PC track.

### 2.5 Release gate and `Mu Base` install (`tools/presentation_builder/release.py`, new)

The generic `tools/mod_builder/install.py` rule (S10) is left untouched. A dedicated release gate:

- `python3 -m tools.presentation_builder.release check --mod PATH [--config data/presentation/production.json] [--json]`:
  - requires config `mode == "static"`, the acceptance report file existing, `accepted_by == "JR"`, the built `.fbmod` SHA-256 matching `mod.sha256`, `preflight.check_stamp` returning `MATCH`, MMC closed, and `validate_base_entries` clean after a planned install (no legacy presentation group enabled, static mod present/enabled).
- `... install --mod PATH --config PATH [--apply]`:
  - dry-run by default: prints target name, pack changes, backup path that would be made, and the exact post-install verification commands;
  - with `--apply` (after JR's explicit word): backs up `manager_config.json` with the existing naming pattern, copies the `.fbmod` into `Mods/Madden27` under `Mu_Presentation.fbmod`, appends/updates that entry in `Mu Base` (keeping `Mu Base`'s other entries and order; turns any matched legacy presentation/music/scorebug/logo entry off), writes `mode: "static"` config in the same operation, and writes `data/mod_builds/mu_presentation/release_receipt.json` (config backup, sha, version, build, acceptance report, `qa.csv`, preflight verdict, notice text);
  - refuses if config is not static/valid, mod sha mismatch, acceptance report missing, preflight not `MATCH`, or `MMCModManager.exe` is running.
- Rollback is documented and tested as a dry-run instruction: restore the backed-up `manager_config.json`, copy back any replaced mod file, and set `production.json` to `mode: "packs"`; the packs fallback remains available at all times.

### 2.6 Matchup selection and expected-network audit

- Static mode keeps `broadcast_window` as Mu's expected value and records it in the launch result and next-week pack log. This is audit/diagnostic only: Madden's native context selects, and no external override channel is claimed (S6).
- Edge cases to pin in tests and verify on PC: weekday/time boundaries (Thu < 18:00 afternoon rule vs Thu ≥ 18:00 TNF; Sat/Sun ≥ 18:00 SNF), unknown/empty time → Sunday afternoon, playoffs/evening as SNF by time, AFC/NFC away, holiday afternoons and holiday nights (Halloween/Thanksgiving/Christmas), Week 12 Monday-night holiday precedence (open research observation), and kickoff vs. 18:00 threshold. Tests extend `WindowTest` in `tests/test_mod_packs.py` rather than duplicating a second rule.

---

## 3. Risks and unknowns

| # | Risk or unknown | How we find out | If it goes wrong |
|---|---|---|---|
| R1 | Live game is **3491796**, not the 3487906 of the owned manifest/probes; asset shapes/class GUIDs/wrapper topology may have changed again. | P0 PC run: `MmcHarness info`, `build.sh`, `ebx-diag` on `ScoreHudWrapper`/`ScoreHud_MH`/`ScoreHud_MN`/`GameScoreSmallBannerWidget_MH`, `hud-conference-route --wrapper-shape-check`, Probe A/B/C on the current build. | Refresh `hud-conference-route` expected shape and manifest source records from a fresh 3491796 export; rebaseline owned tests/fixtures; fallback stays `packs` until it matches. |
| R2 | Probe A/B/C bundle-placement and cloned-font answers were never live-tested and are stale (stamped 3487906). | P0 rebuilds and runs the probes on the current build (primary + fallback variants). | Switch affected manifest entries to the fallback BRT bundle(s) per the prepared manifest `bundles` field; if an asset class still fails, omit/quarantine it and record the gap before acceptance. |
| R3 | The 24 `.casrecord` movie EBX + 24 movie chunks + 1 flow RES have no import verb; `.casrecord` byte format may not map cleanly to the supported writer. | U2 starts with an offline format survey of retained fixtures and a small synthetic round-trip; verify with a single live probe/build before full acceptance. | Use existing stock aliases/records where proven (v0.35/v0.36 rule); leave unsupported media out of Build 1 and record as a known gap with JR's ruling rather than forcing a bad artifact. |
| R4 | Full vs skipped halftime remains unresolved: full Panthers–Saints plays both networks' report outros around the FOX wipe; skip route reaches `LogoID_LP` → `LogoID_MH` with no network selector; TNF halftime flows were never recovered; v0.43 not runtime-tested. | P2 acceptance matrix runs full + skipped halftime for Texans at Browns (CBS) and Panthers at Saints (FOX) in one process; P3 runs/carries the v0.43 diagnostic on a current-build rebuild if still needed. | Keep v0.41/v0.43's known behavior, preserve stock fallback, mark the row explicitly unaccepted/open with JR; do not claim P8-13 acceptance on an unverified halftime fix. |
| R5 | Static mod conflicts with legacy presentation/music/scorebug/logo mods still enabled in `Mu Base`/packs, or MMC reuses a stale same-name applied tree. | `presentation.validate_base_entries` forces legacy groups off in static mode; fresh `Mu Static …` names; `applied_mods` receipt must list the expected entries for the launch. | Refuse the launch/pack write with a clear error; clear stale `ModData/<pack>` only with JR's PC approval and relaunch; rollback to `packs`. |
| R6 | Accidental `Mu Base` production write or silently enabling an unproven mod. | Release gate is dry-run by default; requires static config + JR acceptance record + `preflight MATCH` + sha + MMC closed + backup; generic installer still refuses `Mu Base`. | No write; report missing gate item. |
| R7 | Build-1 scope excludes Team Logos and Broadcast Music although JR added both to P8-13's final scope; upstream logo/music mods also collide globally and audio switching across games is unverified. | Q1 to JR; if included before cut-over, a separate Build-2 plan/units are required; if Build 1 cuts over first, P8-13's row stays partial/open for Build 2. | Do not call P8-13 complete with Build 1 alone if JR keeps logos/music in the row; keep `mode: "packs"` or ship Build 1 with an explicit documented scope residual accepted by JR. |
| R8 | The research stack itself is stamped 3468304/other old builds and may no longer apply on 3491796; its only consolidated release never existed. | P3 first checks the research pack hash/build on the current PC; if it cannot be rebuilt cheaply, fold the halftime question into P2 and record the research pack as historical evidence. | Do not spend a PC slot resurrecting old research mods when the owned builder carries the same behavior; record the disposition on P8-13. |

**Spike first:** Before Wave 2's full live build, **P0 (PC, JR approval)** refreshes the current 3491796 harness/probe answers, and **U2's first offline step** parses the retained `.casrecord` fixtures and proves the new import verbs' interface on synthetic bytes. U1 can proceed offline in parallel with no PC.

---

## 4. Tests (synthetic, no live DB)

- `tests/test_presentation_policy.py` (new) → config schema/mode parsing; missing config defaults `packs`; invalid mode/missing fields raise; static mode requires acceptance report/sha/build/JR; `validate_base_entries` accepts a clean `Mu Base` (static mod on, legacy groups off) and rejects legacy presentation/music/scorebug/logo enabled, missing static mod, or sha mismatch; `check_live` reports against a temp config/dir; CLI `show`/`check`.
- `tests/test_mod_packs.py` (existing) → all current pack-mode expectations stay byte-identical; new `Choice(mode="static")` cases: `pack_name` uses `Mu Static`, `switched` returns `False` for PRESENTATION/MUSIC/SCOREBUG/LOGOS, leaves CROWD/BALL/other entries unchanged, static mod entry passes through enabled; `WindowTest` adds holiday/boundary/playoff cases.
- `tests/test_game_launch.py` (existing) → packs-mode behavior unchanged; static mode builds `Mu Static …`, writes static-on/legacy-off entries, returns `presentation` metadata, refuses a base missing static mod or with legacy enabled, writes nothing on validation refusal; dry-run still checks validation.
- `tests/test_watch_save.py` (existing) → packs mode log/output unchanged; static mode writes `Mu Static …` packs for each user game, logs static presentation + expected window, skips writing on validation error.
- `tests/test_presentation_build.py` (existing) → default 226-spec manifest plans 384 steps with zero deferred (`complete: true`); all 50 font rows use `res-clone --register-font --in --in-sha256` with every `FontAssetPath` target backed by a register-font writer; approved in-place media specs map to `import-res`/`import-cas` in deterministic order; staged payload SHA-256 is checked; any injected deferred spec still yields partial/exit 2; fake-harness refusal still produces the refused receipt.
- `tests/test_presentation_manifest.py` (existing) → manifest counts (226 specs, 25 known media gaps), validation/round-trip/staging, D35's 17-path allow-list and refusal of any unapproved in-place media path; shared-conflict rules unchanged.
- `tests/test_presentation_release.py` (new) → release `check`/`install` dry-run changes nothing; refuses non-static/invalid config, missing acceptance report, non-JR `accepted_by`, sha mismatch, preflight not `MATCH`, manager running; `--apply` with the default config path backs up, copies `Mu_Presentation.fbmod`, updates `Mu Base` (static on, legacy off, order preserved), writes pending/final receipt and static config; injected partial failures restore mod/manager_config/config and write a failed receipt; scratch config `--apply` is refused; rollback instructions name the backup.
- `tests/test_mmc_harness_presentation.py` (existing) → new `import-res`/`import-cas` commands registered in `MmcHarness.cs`, arg/path conversion, D35/owned-prefix refusal, write-target allow-list for new verbs, `.casrecord` fixture parser tests; `build.sh` compile test remains conditional on WSL.
- `tests/test_presentation_preflight.py` (existing) → unchanged verdicts; if the build configuration adds a `3491796` real header fixture, pin it there only if captured from a real export.

Run with:

```sh
.venv/bin/python -m pytest -m "not integration" \
  tests/test_presentation_policy.py tests/test_mod_packs.py tests/test_game_launch.py \
  tests/test_watch_save.py tests/test_presentation_build.py tests/test_presentation_manifest.py \
  tests/test_presentation_preflight.py tests/test_presentation_release.py \
  tests/test_mmc_harness_presentation.py tests/test_mmc_harness_boxed.py tests/test_mmc_harness_clone.py
```

Integration (`pytest -m integration`) is not needed for these pure/unit changes; the live PC matrix is §5.

---

## 5. Work breakdown

Shared files (orchestrator only, never owned by a unit): `PROJECT_SPEC.md`, this plan, `CLAUDE.md`, `docs/CLOSE_OUT_CHECKLIST.md`, `docs/reference/CLOSE_OUT_STATUS.md`, `docs/reference/OPEN_DECISIONS.md`.

### U1: Production presentation policy and static pack selection

- **Owns:** `pipeline/presentation.py` (new), `pipeline/mod_packs.py`, `data/presentation/production.json` (new), `tests/test_presentation_policy.py` (new), `tests/test_mod_packs.py`
- **Reads:** this plan §2.1–2.2, `pipeline/mod_packs.py`, `pipeline/game_launch.py`, `pipeline/watch_save.py`, `docs/CLAUDE.md` rules for `Mu Base`/pack writes, `tests/test_mod_packs.py`
- **Depends on:** none
- **Done when:** config loader/validator/CLI and static `Choice`/`switched` behavior are implemented with tests; default config is `mode: "packs"` and every existing pack-mode test is unchanged; `python3 -m pipeline.presentation check` works offline with `--config`/`--mods-dir`.
- **Verify:** `.venv/bin/python -m pytest -m "not integration" tests/test_presentation_policy.py tests/test_mod_packs.py`

### U2: MmcHarness raw RES/CAS import verbs (media, flow, staged font bytes)

- **Owns:** `tools/mmc_harness/MmcHarness.cs`, `tools/mmc_harness/README.md`, `tools/mod_builder/harness.py`, `tests/test_mmc_harness_presentation.py`
- **Reads:** `tools/mmc_harness/MmcHarness.cs` existing `res-clone`/`texture-clone`/`ebx-clone`/`ebx-set`/`import-legacy`/`export-mod`, `tools/presentation_builder/build.py` deferred-step block, `tools/presentation_builder/manifest.py` media rows, retained `r5/primetime_pregame/*_media_cas/*.casrecord` and `r5/primetime_pregame/merged_primetime_candidate.bin` fixtures (if present locally)
- **Depends on:** none (first step: offline `.casrecord` format survey; report blocker if unsupported)
- **Done when:** `import-res` and `import-cas` are implemented, registered, allow-list/D35-gated, covered by tests, and documented; harness argument/path conversion handles both; `build.sh` compiles cleanly on the WSL PC (PC track P0 records the compile receipt).
- **Verify:** `.venv/bin/python -m pytest -m "not integration" tests/test_mmc_harness_presentation.py` (WSL compile cases skip on Linux if `csc.exe` is unavailable; PC compile in P0).

### U3: Complete presentation builder plan (zero deferred steps; font payload wiring)

- **Owns:** `tools/presentation_builder/build.py`, `tools/presentation_builder/manifest.py`, `tools/presentation_builder/stage.py`, `tests/test_presentation_build.py`, `tests/test_presentation_manifest.py`
- **Reads:** this plan §2.4, `tools/presentation_builder/build.py:316-741, 956-1170`, `manifest.py:137-718`, `stage.py`, U2's new verb contracts
- **Depends on:** U2
- **Done when:** `python3 -m tools.presentation_builder build --dry-run` reports `deferred_step_count: 0` (no `manual_or_deferred_step` entries for the default manifest); flow_res/movie_chunk/CAS specs are harness steps; staged TTF bytes are consumed by the font steps with their pinned SHA-256; the test suite pins the new counts and the partial-build guard remains for any re-introduced deferred spec.
- **Verify:** `.venv/bin/python -m pytest -m "not integration" tests/test_presentation_build.py tests/test_presentation_manifest.py` and `.venv/bin/python -m tools.presentation_builder build --dry-run --json` (expects no deferred steps).

### U4: Wire static mode into game launch and next-week pack preparation

- **Owns:** `pipeline/game_launch.py`, `pipeline/watch_save.py`, `tests/test_game_launch.py`, `tests/test_watch_save.py`
- **Reads:** this plan §2.2–2.3, U1 interface (`active_mode`, `load_config`, `validate_base_entries`), `pipeline/game_launch.py:135-171`, `pipeline/watch_save.py:486-560`
- **Depends on:** U1
- **Done when:** both call sites use `choose(g, mode=mode)`, validate static base entries before write/launch, return/log the expected window and presentation mode, and keep packs-mode behavior identical; tests cover both modes and refusal paths.
- **Verify:** `.venv/bin/python -m pytest -m "not integration" tests/test_game_launch.py tests/test_watch_save.py`

### U5: Presentation release gate (`Mu Base` install/rollback)

- **Owns:** `tools/presentation_builder/release.py` (new), `tests/test_presentation_release.py` (new)
- **Reads:** this plan §2.5, `tools/mod_builder/install.py`, `tools/presentation_builder/build.py` (`install_brief`, receipt format), `tools/presentation_builder/preflight.py`, `pipeline/presentation.py`, `pipeline/mod_packs.py`
- **Depends on:** U1, U4 (config validator and static pack helpers)
- **Done when:** dry-run/`--apply` gate implemented with all refusal checks, backup/copy/`Mu Base` update, `release_receipt.json`, and rollback instructions; tests pass with temp configs/dirs and fake harness/preflight; generic `tools/mod_builder/install.py` still refuses unversioned `Mu Base` writes.
- **Verify:** `.venv/bin/python -m pytest -m "not integration" tests/test_presentation_release.py`

### U6: Production runbook, acceptance record template, and operator docs

- **Owns:** `docs/reference/DYNAMIC_PRESENTATION_PRODUCTION.md` (new), `docs/MOD_INSTALL.md`
- **Reads:** this plan, `docs/MOD_INSTALL.md:65-186`, `OWNED_PRESENTATION_MOD_PLAN.md:134-143, 175-207`, U1/U4/U5 CLI names, `docs/reference/MADDEN_FAILURES.md` §6 build checks
- **Depends on:** U1, U4, U5
- **Done when:** reference doc records the production mode/config schema, expected-network policy and limits (native-only, no arbitrary override), build/install/cut-over/rollback commands, acceptance matrix table with fields to fill on PC (build/fingerprint, fixture, requested/expected vs observed, capture path, verdict), and known scope residuals; `MOD_INSTALL.md` §4 explains static mode, the `Mu Static …` pack names and that crowd/ball stay pack-switched.
- **Verify:** doc lint/review only; no live claims until PC rows are filled.

### PC track (not worktree units; JR approval and `CLAIM · Madden PC (Seat 1)` for each PC session)

- **P0 — Current-build refresh and probes (needs JR's PC slot, no production pack write):**
  1. `bash tools/mmc_harness/build.sh` on WSL (compile receipt), `MmcHarness info` (record `game_build`/`cache_build`/fingerprint/`ebx_readable`; expect 3491796 or newer).
  2. `ebx-diag` on `ScoreHudWrapper`, `ScoreHud_MH`, `ScoreHud_MN`, `GameScoreSmallBannerWidget_MH` on the current build; run `hud-conference-route --wrapper-shape-check` and record any topology change.
  3. Rebuild/run Probes A/B/C on the current build (primary + fallback variants) under isolated research packs only; record bundle placement and cloned-font answers.
  4. If a newer build broke any owned manifest source, refresh the manifest/stage receipts in a follow-up offline unit before P1.
- **P1 — Live owned build (needs JR's PC slot; `Mu Test`/isolated pack only):** `tools.presentation_builder stage`, `build` (must return complete, zero deferred), `fbmod_inspect`/`check-stamp` `MATCH`, verify `qa.csv`/17 D35 entries and staged TTF proof, read back `build_receipt.json`.
- **P2 — Seat-1 acceptance matrix (JR observes/operates Madden; one process where required):** the OWNED plan §2.5 rows plus the research edge cases:
  1. cold start stability (mod alone reaches `FRANCHISE_LANDING`; two launches in `Mu Test`),
  2. same-stadium AFC → NFC → AFC (DEN at CAR → CAR at NO → BAL at CAR) scorebug/watermark/font switching with no reload,
  3. five networks (CBS/FOX/TNF/SNF/MNF) + AFC-away night precedence; record the native context and resolve/record Monday/Thursday and Week12 holiday-precedence observations,
  4. holiday bypass (Halloween CAR at GB, Thanksgiving CAR at TB) with ordinary fallback after,
  5. full **and** skipped halftime for Texans at Browns (CBS) and Panthers at Saints (FOX) in one process: one intro, correct report/outro on full, correct wipe on skip, no mixed-network outro; ordinary replay-in/out control; carry the **owed v0.43 halftime diagnostic** here or in P3 (see Q6),
  6. low-quality movie lookup/day-dusk/postgame rows if Build 1 includes them; anything excluded is written as a known gap, not silently passed.
  Capture every row in `docs/reference/DYNAMIC_PRESENTATION_PRODUCTION.md`.
- **P3 — Research-stack halftime diagnostic disposition (only if still needed):** check whether the research pack can be rebuilt for the current build; if yes, run the owed full-vs-skipped v0.43 test under an isolated pack and record the cause; if not practical, fold the question into P2 and record the research stack as historical evidence.
- **P4 — Cut-over (JR's explicit go-ahead; production pack write):** fill `data/presentation/production.json` with the accepted build/sha/acceptance report, run `python3 -m tools.presentation_builder.release check`, then `release install --apply` with MMC closed; confirm `Mu Base` backup, static mod enabled, legacy presentation/music/scorebug/logo entries off; launch one game through `pipeline.game_launch`/pilot and verify `ModData/<pack>/Data/mods.json` lists `Mu_Presentation.fbmod` and no legacy presentation mod; run one real league game. Rollback is restoring the backup config and `mode: "packs"`.
- **P5 — Build 2 (conditional, only if Q1 keeps Team Logos/Broadcast Music in P8-13):** separate plan/units for the global logo slots (446 keys/127 differing) and audio (239 keys/202 differing, 102 primetime sound conflicts) plus same-session audio verification; not started by this plan.

---

## 6. Waves

| Wave | Units | Needs merged first | Why together |
|---|---|---|---|
| 1 | U1, U2 | — | Exclusive files: policy/config/pack-selection vs harness C#/verb layer; both offline and independent. U1 can merge with `mode: "packs"` immediately without changing production behavior. |
| 2 | U3, U4 | U3←U2; U4←U1 | U3 consumes U2's `import-res`/`import-cas` contract; U4 consumes U1's config/validator contract. No file overlap. |
| 3 | U5, U6 | U5←U1,U4; U6←U1,U4,U5 | Release gate and operator/acceptance runbook; no overlap with earlier units. |
| PC after waves | P0 → P1 → P2/P3 → P4 | U3, U5, U6 merged; P0 refresh may send a fix back to U3/U2 | Each PC step needs JR's approval and a PC slot; P4 is last and reversible. |

**File ownership check:**

| File | Unit |
|---|---|
| `pipeline/presentation.py` (new) | U1 |
| `data/presentation/production.json` (new) | U1 |
| `pipeline/mod_packs.py` | U1 |
| `tests/test_presentation_policy.py` (new) | U1 |
| `tests/test_mod_packs.py` | U1 |
| `tools/mmc_harness/MmcHarness.cs` | U2 |
| `tools/mmc_harness/README.md` | U2 |
| `tools/mod_builder/harness.py` | U2 |
| `tests/test_mmc_harness_presentation.py` | U2 |
| `tools/presentation_builder/build.py` | U3 |
| `tools/presentation_builder/manifest.py` | U3 |
| `tools/presentation_builder/stage.py` | U3 |
| `tests/test_presentation_build.py` | U3 |
| `tests/test_presentation_manifest.py` | U3 |
| `pipeline/game_launch.py` | U4 |
| `pipeline/watch_save.py` | U4 |
| `tests/test_game_launch.py` | U4 |
| `tests/test_watch_save.py` | U4 |
| `tools/presentation_builder/release.py` (new) | U5 |
| `tests/test_presentation_release.py` (new) | U5 |
| `docs/reference/DYNAMIC_PRESENTATION_PRODUCTION.md` (new) | U6 |
| `docs/MOD_INSTALL.md` | U6 |

Not owned by any unit (orchestrator only): `PROJECT_SPEC.md`, this plan, `CLAUDE.md`, `docs/CLOSE_OUT_CHECKLIST.md`, `docs/reference/CLOSE_OUT_STATUS.md`, `docs/reference/OPEN_DECISIONS.md`. Dirty working-tree docs `docs/in_progress/DYNAMIC_PRESENTATION_{HANDOFF,RESEARCH}.md` stay untouched.

---

## 7. Spec changes when built

- `PROJECT_SPEC.md` dynamic presentation section: record the production policy (native-only static mod; AFC→CBS/NFC→FOX; primetime precedence; no arbitrary override), the current live build/version, `pipeline/presentation.py`, `data/presentation/production.json`, `Mu Static …` packs, the release gate, and the actual covered vs unresolved components. Replace the stale "MMC inspection/builds work on Madden build 3468304 … no production routing authorized" wording once the PC acceptance lands.
- `PROJECT_SPEC.md` §1.1 Repository Layout: add `pipeline/presentation.py`, `data/presentation/production.json`, `tools/presentation_builder/release.py`, `docs/reference/DYNAMIC_PRESENTATION_PRODUCTION.md`, `tests/test_presentation_policy.py`, `tests/test_presentation_release.py`; update `pipeline/mod_packs.py`, `pipeline/game_launch.py`, `pipeline/watch_save.py` descriptions; add this plan under `docs/not_started/` and later move it through `in_progress/`/`done/` per `/execute-plan`.
- `PROJECT_SPEC.md` §1.2 Running the System: add `python3 -m pipeline.presentation check|show` and `python3 -m tools.presentation_builder release check|install`.
- `docs/MOD_INSTALL.md` §4: document production static mode, `Mu Base` carrying `Mu_Presentation.fbmod`, `Mu Static …` generated names, and that crowd/ball stay pack-switched.
- `docs/CLOSE_OUT_CHECKLIST.md` P8-13 row and detail line: after P4, tick/replace with the evidence path and state whether Build 2 (logos/music) is still part of the row per JR's Q1; update `docs/reference/CLOSE_OUT_STATUS.md:577, 674-675` and `docs/reference/OPEN_DECISIONS.md:188-189` (record the cut-over decision). `docs/in_progress/OWNED_PRESENTATION_MOD_PLAN.md` moves to done when the owned build/acceptance lands.

---

## 8. Decisions for JR

| # | Question | Recommendation |
|---|---|---|
| Q1 | Does P8-13's production cut-over require Team Logos and Broadcast Music in the same release, or can the Build-1 visual broadcast stack cut over first with logos/music tracked as a separate Build-2 follow-up that keeps P8-13 marked partial until it lands? | **Cut over Build 1 first; scope Build 2 separately.** The owned plan deliberately deferred logos/music (D2); their shared global slots and audio switching are unverified and would block the visual acceptance. If you want them before cut-over, approve a separate Build-2 plan and keep `mode: "packs"` until it passes. |
| Q2 | Which artifact is the production presentation mod: the owned `Mu_Presentation.fbmod` built by `tools/presentation_builder`, or a consolidated rebuild of the three research mods? | **Owned `Mu_Presentation.fbmod`.** It is the approved asset-ownership successor, rebuildable for the current build, and the research layers provably conflict (121 shared names; no safe shared visual texture). |
| Q3 | Is it acceptable to merge U1/U2/U3/U4/U5 offline now with `mode: "packs"` (no production behavior change), then flip to `"static"` only in P4 after your PC acceptance? | **Yes — ship behind the committed mode switch.** Default `packs` keeps today's production until the live matrix and your explicit go-ahead. |
| Q4 | Should static mode generate new pack names (`Mu Static <window> …`) instead of reusing `Mu <window> …`? | **Yes.** It avoids MMC reusing an old applied `ModData` tree under the same pack name and makes receipts unambiguous; rollback returns to the old names. |
| Q5 | Is a dedicated presentation release gate into `Mu Base` acceptable (rather than the tuning frozen-ledger route or a test pack)? | **Yes.** It keeps `Mu Base` protected by defaults/backups/preflight/JR acceptance record and does not weaken the tuning-install rule; `Mu Test` remains the first install target. |
| Q6 | For the owed P8-13 halftime diagnostic (`halftime-v043-test`), should we first check/rebuild the research pack on the current build (P3), or fold the full-vs-skipped halftime acceptance into the owned build matrix (P2) and mark the old research run historical? | **Fold into P2; run P3 only if it is cheap and the research pack still applies.** The owned acceptance matrix must verify full and skipped halftime anyway; spend a PC slot on rebuilding old overlays only if the mixed-outro cause is still needed to fix the owned widget. |

## 9. Build log

| Unit | Wave | Branch | Worktree | Result | Merge |
|---|---|---|---|---|---|
| U1 | 1 | unit/dyn-pres-u1 | .claude/worktrees/dyn-pres-u1 | merged | 966f9de0 |
| U2 | 1 | unit/dyn-pres-u2 | .claude/worktrees/dyn-pres-u2 | merged | b2eaf2cf |
| U3 | 2 | unit/dyn-pres-u3 | .claude/worktrees/dyn-pres-u3 | merged | 7f59f0d4 |
| U4 | 2 | unit/dyn-pres-u4 | .claude/worktrees/dyn-pres-u4 | merged | dcfb5a98 |
| U5 | 3 | unit/dyn-pres-u5 | .claude/worktrees/dyn-pres-u5 | merged | 9fc2ff81 |
| U6 | 3 | unit/dyn-pres-u6 | .claude/worktrees/dyn-pres-u6 | merged | 6aa6bb99 |

---

## 10. Post-merge offline P1 source-model fix (2026-12-17, `fix-dyn-pres-manifest`, M-5581)

After the first live P1 attempt on build 3495249 refused at step 0 (`content/ui/fonts/nordtmedium` has no vanilla asset), `tools.presentation_builder` was corrected offline (no PC/MMC/fbmod live build/install; `Mu Base`, `production.json`, packs and saves untouched):

- **Manifest source model:** `AssetSpec` now carries `source_origin` (`vanilla` | `recovered_mod`) and `source_recovered`; `source_vanilla` is only ever a real vanilla game-Data asset name. The default 226-spec manifest is **104 vanilla + 122 recovered_mod** (`98 ebx_clone` + `24 texture_clone` moved from `source_vanilla` to `source_recovered`, `source_vanilla: ""`). The 50 `res_clone` rows use the real vanilla `content/ui/Fonts/Nordt-Medium` RimeTtfAsset template with `source_recovered: "content/ui/fonts/nordtmedium"`; their staged TTF payload chain is unchanged. No manifest spec claims a non-existent vanilla asset.
- **Texture staging:** `stage.py` converts the 25 raw 8-bit chunk `.bin` + 184-byte Texture RES descriptor pairs (width/height at RES offsets `0x16`/`0x18`) into deterministic grayscale PNG (`png-gray8`), records `converted_count`/`deferred_count`, source vs staged SHA-256 and conversion metadata; `build.py` feeds the staged PNG to `import-texture` and includes `--allow-original-file`. `tests/fixtures/dynamic_presentation/texture_raw_chunk_sample.json` pins a synthetic 4×2 conversion.
- **Fox watermark clone gap:** `fox.watermark.logo` (`texture_import`) now gets a preceding `texture-clone` template step from vanilla `presentation/banners/screens/maddenhero/textures/watermark/easportslogo-white1` to `mu/presentation/fox/watermark/easportslogo_fox`, followed by `import-texture` of the staged DDS and the existing fox-widget rewire; `validate_manifest` also gates `texture_import` destinations under owned prefixes.
- **Honest partial plan:** `build --dry-run --json` now plans **242 steps = 88 harness steps + 154 explicit deferred gaps** (`ok: false`, `complete: false`, `status: "partial"`, CLI exit `2`) instead of claiming zero deferred. Deferred gaps: 98 recovered baseline `ebx_clone`, 24 recovered baseline `texture_clone`, 27 vanilla-source `texture_clone` rows with Oodle `.casrecord` chunk payloads (no offline decode), and the 5 isolated shared-logo rows whose payload is a 184-byte Texture RES descriptor (the matching MNF chunk/RES `.casrecord`s are recorded in metadata). Active buildable specs: 72 (2 structural `ebx_edit`, 18 vanilla `ebx_clone`, 50 `res_clone`, 1 `texture_clone`, 1 `texture_import`).
- **Open before an acceptance-ready P1:** JR's D1 provenance ruling/path for the 122 recovered mod-added EBX/texture assets (raw-EBX/raw-texture import vs proven vanilla-template mapping), and an offline/harness decode path or decoded fixtures for the 27 Oodle texture chunks + 5 isolated RES-only rows. The runbook `docs/reference/DYNAMIC_PRESENTATION_PRODUCTION.md` §3.1/§5 records the new counts and remaining steps; `PROJECT_SPEC.md` carries the revised summary. This supersedes the earlier "0 deferred / 384 harness steps" plan statement for the default manifest until the gaps are closed.

---

## 11. Post-merge offline P1 texture-payload fix (2026-12-17, `fix-dyn-pres-textures`, M-5590)

After M-5581 left the 32 vanilla texture payload gaps deferred (27 Oodle `.casrecord` texture chunks and 5 isolated shared-logo RES-descriptor-only rows), `tools/presentation_builder` was corrected offline (no PC/MMC/fbmod live build/install; `Mu Base`, `production.json`, packs and saves untouched):

- **Texture decoder/stager (`tools/presentation_builder/texture.py`):** parses Frostbite CAS records (stored `0x00` and zlib `0x02` in pure Python; Oodle `0x11`/`0x15`/`0x19` via a pinned decoded fixture or injected decoder, unsupported codecs refused) and the 184-byte Texture RES descriptor (`RenderFormat` id at `0x0c` mapped to DXGI; width/height `0x16`/`0x18`, mip count `0x1e`, chunk GUID `0x28..0x38`, mip sizes `0x38`, chunk size `0x74`). `stage.py` wraps every texture chunk in a format-preserving DX10 DDS (BC7_UNORM/SRGB, BC3_SRGB; full mip chains byte-for-byte) and records source, decoded and staged SHA-256 receipts (`converted_count: 57`, `deferred_count: 122`); `build.py` feeds the staged `.dds` to `import-texture` with the D35 `--allow-original-file` flag.
- **32 texture payload gaps closed offline:** the 27 vanilla Oodle `.casrecord` chunks and the 5 isolated shared-logo rows are active `texture_clone` specs. Each Oodle chunk has a pinned decoded fixture (`decoded_payload_rel` + `decoded_payload_sha256`, decoded once from the game's own `oo2core_9_win64.dll` `OodleLZ_Decompress` 14-arg ABI, stored under the git-ignored asset root beside the `.casrecord`); the 5 isolated rows now pair the MNF chunk/RES `.casrecord` records per key (`payload_rel` = MNF chunk, `res_payload_rel` = MNF RES) instead of the 184-byte RES descriptor. Manifest provenance stays honest: vanilla real asset names remain `source_vanilla`, no recovered-mod name claims vanilla, and the 5 isolated rows record the original descriptor path as `legacy_res_descriptor_rel`.
- **Test fixtures:** `tests/fixtures/dynamic_presentation/texture_raw_chunk_sample.json` now pins a synthetic 4×4 BC7_UNORM raw chunk + 184-byte RES descriptor -> deterministic DX10 DDS (`dds_sha256`); `tests/test_presentation_manifest.py` covers CAS stored/zlib/Oodle-fixture decoding, fixture SHA/length failures, RES descriptor fields and DDS staging; `tests/test_presentation_build.py` pins the new dry-run counts.
- **Honest partial plan:** `build --dry-run --json` now plans **278 steps = 156 harness + 122 explicit deferred gaps** (`ok: false`, `complete: false`, `status: "partial"`, CLI exit `2`): the remaining **122 D1-blocked** recovered baseline assets are 98 `ebx_clone` + 24 `texture_clone` (no vanilla source; raw-EBX/raw-texture import vs proven vanilla-template mapping is still JR's D1 ruling — untouched here). Active buildable specs: 104. Active harness verbs: `res-clone` 50, `texture-clone` 34, `import-texture` 34, `ebx-clone` 18, `ebx-rewire` 10, `ebx-dump` 8, `hud-conference-route` 1, `export-mod` 1. D35/owned-prefix gates/readback unchanged.
- **Next P1 steps:** (1) JR/orchestrator-19 D1 ruling for the 122 recovered mod-added EBX/texture assets; (2) after that ruling, re-run `stage` + `build --dry-run --json` expecting `deferred_step_count: 0`; (3) live PC P1 build (`complete: true`, post-export preflight `MATCH`, `qa.csv` 17 D35 rows + 50 font chains + 57 staged DDS reads), P2 Seat-1 acceptance matrix, then P4 release/cut-over (production stays `mode: "packs"`, `game_build: 3491796` until then).

---

## 12. Post-merge offline P1 D51 vanilla-template mapping (2026-12-17, `fix-dyn-pres-mapping`, M-5600)

JR ruled **D51 = Option 2** (vanilla-template mapping) for the 122 `recovered_mod` specs in the owned `Mu_Presentation.fbmod` manifest; the offline mapping landed without any PC/MMC/fbmod live run (`Mu Base`, `production.json`, packs/saves untouched):

- **Mapping result (122 recovered_mod specs):** **72 mapped to proven vanilla 3495249 templates** (`source_origin: vanilla`, canonical real `source_vanilla`, `source_recovered` kept as provenance, `payload_rel`/`payload_sha256` cleared so no recovered payload is staged or imported; `metadata["vanilla_template_mapping"]` records group/rule/template_type/recovered payload path+digest for audit):
  - `font_style` 60/60 -> real vanilla `content/ui/ArtStyleGuide/FontStyles/BroadCastPackages/*` RimeFontStyle templates by theme + casing (CBS/FOX MH, TNF TN, SNF SN, MNF MN; exact NordtMedium/NordtExtraBold MH weights where named; 9 distinct templates).
  - `scorebug_ebx` 8/21 -> 6 vanilla MaddenHero child widgets (`ScoreHud_DownDistance_MH`, `ScoreHud_Flag_MH`, `ScoreHud_PlayClock_MH`, `ScoreHud_QuarterAndClock_MH`, `ScoreHud_TeamScore_MH`, `ScoreHud_Timeout_Widget_MH`) + FOX `ScoreHud_QuarterAndClock_MH` + MNF `ScoreHud_QuarterAndClock_MN`.
  - `ticker_ebx` 4/7 -> vanilla `content/ui/BottomlineTicker/BottomlineTicker`, `Widgets/BottomlineTicker_Alert`, `Widgets/BottomlineTicker_TeamWidget`, `Widgets/BottomlineTicker_TimeWidget`.
- **50 remain explicitly deferred with exact blockers (`spec_deferred_reason`):** 13 `scorebug_ebx` (10 CBS custom HUD plate/tab/headshot/tickerbridge sub-widgets with no vanilla counterpart; CBS `scorehud_playerstats_mh_home` where vanilla has only the already-mapped `ScoreHud_PlayerStats_MH`; TNF/SNF quarter-and-clock where vanilla 3495249 has only `ScoreHud_QuarterAndClock_MH`/`_MN`), 10 `quarter_card_ebx` + 3 `quarter_card_texture` (no vanilla PlayoffWM2/corner assets), 3 `ticker_ebx` (`BottomlineTicker_SuperSimObserver_Shared`, `BottomlineTicker_GameWidget`, `ScoreHud_MH_TickerScoreBox_CBS`), 12 `scorebug_texture_cbs` and 9 `scorebug_texture_fox` (custom HUD textures with no vanilla TextureAsset/RES visual-role counterpart; recovered DDS not imported). Each blocker names the owned authored/generated recipe or JR raw-payload import decision still needed; TNF/SNF quarter-clocks also need vanilla HUD graph readback/PC evidence.
- **Evidence/tests/docs:** `tests/fixtures/dynamic_presentation/vanilla_template_mapping_3495249.json` pins the per-key mapping, index-verified template types and unmapped reasons; `validate_manifest` rejects `source_vanilla` repeating a recovered name and incomplete mapping metadata; `template_mapping_summary` is exposed in manifest CLI/dry-run/receipt; `template_mapping_group`/`template_mapping_summary` exported. Tests: 193 offline presentation tests (`tests/test_presentation_manifest.py`, `test_presentation_build.py`, `test_presentation_policy.py`, `test_presentation_preflight.py`, `test_presentation_release.py`).
- **Honest partial dry-run:** `build --dry-run --json` = **339 steps = 289 harness + 50 explicit deferred gaps** (`ok: false`, `complete: false`, `status: "partial"`, CLI exit 2), `deferred_spec_kinds: {"ebx_clone": 26, "texture_clone": 24}`, `source_summary` 176 vanilla / 50 recovered_mod / 72 template-mapped (mapped by group: font_style 60, scorebug_ebx 8, ticker_ebx 4; unmapped: quarter_card_ebx 10, quarter_card_texture 3, scorebug_ebx 13, scorebug_texture_cbs 12, scorebug_texture_fox 9, ticker_ebx 3). Active buildable specs 176; active harness verbs `res-clone` 50, `texture-clone` 34, `import-texture` 34, `ebx-clone` 90 (18 original + 72 mapped), `ebx-set` 53, `ebx-rewire` 18, `ebx-dump` 8, `hud-conference-route` 1, `export-mod` 1. Stage: 149 baseline payloads + 77 structural (mapped specs `vanilla_structural`, no recovered bytes staged), `converted_count: 57`, `deferred_count: 50`; D35 17-path allow-list and 25 known media gaps unchanged; no new harness verbs.
- **Remaining blockers / next P1 steps:** resolve the 50 D51-unmapped recovered assets (owned authored/generated assets/recipes or JR explicit raw-payload import ruling; vanilla TNF/SNF HUD graph readback/PC evidence for the two quarter-clocks), then re-run `stage` + `build --dry-run --json` expecting `deferred_step_count: 0`; live PC P1 build (`complete: true`, preflight `MATCH`, `qa.csv` 17 D35 rows + 50 font chains + 57 staged DDS reads), P2 Seat-1 acceptance matrix, then P4 release/cut-over (`production.json` stays `mode: "packs"`, `game_build: 3491796` until then).

---

## 13. Post-merge offline P1 D52 Mu-owned replacements (2026-12-17, `fix-dyn-pres-owned-50`, M-5644)

JR ruled **D52** ("generate Mu owned replacements for all 50"): the 50 D51-unmapped residual P8-13 specs are now Mu-owned assets with zero recovered-baseline payload imports (offline only; no PC/MMC/fbmod live run; `Mu Base`, `data/presentation/production.json`, packs and saves untouched):

- **Owned provenance model:** `source_origin: owned` in `AssetSpec`; `source_vanilla` names a real vanilla 3495249 structural template, `source_recovered` stays provenance only, `payload_rel`/`payload_sha256` are empty (no recovered payload staged/imported), and `metadata["owned_replacement"]` records group, recipe, template/template_type, rule, recovered payload path/digest (audit only), PC evidence notes and — for textures — dimensions, RenderFormat 66 BC7_UNORM / mip 1, art recipe and pinned generated DDS SHA-256. `validate_manifest` enforces all of these fields, rejects recovered payload pins on owned specs and rejects a `source_vanilla` repeating the recovered name.
- **15 owned EBX recipes (`tools/presentation_builder/owned.py`):** structural clones of proven vanilla 3495249 templates — 13 scorebug (10 CBS custom HUD sub-widgets, CBS `scorehud_playerstats_mh_home`, TNF/SNF quarter-and-clock) + 2 CBS ticker (`BottomlineTicker_SuperSimObserver_Shared` logic from vanilla `BottomlineTickerController`; `BottomlineTicker_GameWidget` from vanilla `NewsWidget`). Owned recipes are not auto-rewired into vanilla roots; each carries exact PC evidence needs (vanilla has no custom graph/quarter-clock/ticker counterpart).
- **35 owned textures:** deterministic procedural BC7_UNORM mip-1 DX10 DDS art generated by a pure-Python BC7 mode-6 solid-block encoder (`owned.py`), imported onto structural clones of real vanilla 3495249 BC7_UNORM TextureAsset templates. 24 preserve recovered RES dimensions/format/mips (12 CBS HUD + 9 FOX HUD + 3 FOX quarter-card); 11 are reclassified TextureAsset-EBX rows (the 10 PlayoffWM2 corner EBX + CBS `scorehud_mh_tickerscorebox_cbs`, whose recovered payloads parse as TextureAsset EBX, not widgets; dims 960x220 / 276x224 from EBXD fields and matching recovered RES descriptors) now modelled as `kind: texture_clone` owned recipes. No recovered pixels are staged/imported.
- **Fixture/tests:** `tests/fixtures/dynamic_presentation/owned_replacements_3495249.json` pins all 50 recipes, real vanilla template sources/types, PC-evidence flags and generated DDS SHA-256/bytes; D51 fixture summary is now mapped 72 / unmapped 0. Tests cover owned validation, BC7 mode-6 encoding, deterministic staging with pinned SHA checks + tamper rejection, and the complete default-manifest plan; 241 offline presentation/harness tests pass (81 in manifest+build files; the rest in policy/preflight/release/mmc-harness presentation).
- **Complete offline plan + staging:** `build --dry-run --json` = **226 specs, 374 harness steps, 0 deferred** (`ok: true`, `complete: true`, `status: "complete"`, exit 0; `source_summary` 176 vanilla / 0 recovered_mod / 50 owned / 72 template-mapped; verbs `res-clone` 50, `texture-clone` 69, `import-texture` 69, `ebx-clone` 105, `ebx-set` 53, `ebx-rewire` 18, `ebx-dump` 8, `hud-conference-route` 1, `export-mod` 1; D35 17 original-identity overwrites, 25 known media gaps). `stage` = 134 staged files (99 baseline + 35 owned-generated; `converted_count: 33`, `owned_generated_count: 35`, `structural_count: 92`, `deferred_count: 0`). `build.py` validates `owned_generated` staged files/disk SHA against the manifest pin; D35/owned-prefix/readback and readback gates unchanged.
- **PC evidence still owed / hard blockers to report to JR:** vanilla 3495249 has no ScoreHud_QuarterAndClock_TN/_SN, no custom CBS sub-widgets / PlayoffWM2 graph, and no BottomlineTicker SuperSimObserver logic or GameWidget. Live PC evidence: `MmcHarness ebx-dump` readback of the owned clones and vanilla `ScoreHud_TN`/`ScoreHud_SN`/`BottomlineTicker*` graphs, authored root-graph wiring/live acceptance for those custom roles, then live P1 export (`Mu Test`) and P2 Seat-1 visual acceptance. No `Mu_Presentation.fbmod` built/installed.
