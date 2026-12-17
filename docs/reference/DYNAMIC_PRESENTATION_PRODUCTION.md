# Dynamic Presentation Production Runbook (P8-13)

**Status:** offline production integration is merged; **no live PC acceptance has run and no acceptance row is PASS yet.** The committed production mode stays `"packs"` until the Seat-1 acceptance matrix in §6 is filled and JR flips `data/presentation/production.json` to `"static"` in PC track P4. **PC track on build 3495249 (2026-12-17, `dyn-pres-pc`):** P0 refresh/probes done; P1 live owned build is blocked before export — the first live attempt refused at step 0 on the manifest's recovered mod-added sources (see the PC track progress note in §5). **Offline P1 source-model + texture fix (2026-12-17, `fix-dyn-pres-manifest` M-5581 + `fix-dyn-pres-textures` M-5590):** the manifest models real vanilla sources vs recovered baseline mod-added sources and made the plan an honest partial at that stage (`278` steps = `156` harness + `122` explicit deferred gaps, exit `2`; superseded by the D51 mapping below: **339** = **289** harness + **50** gaps) instead of a false zero-deferred complete plan; the 50 font rows use the real vanilla `content/ui/Fonts/Nordt-Medium` template, all 57 texture payloads (25 raw chunks + 27 Oodle `.casrecord` chunks + 5 isolated shared-logo MNF chunk/RES `.casrecord` pairs) stage as deterministic format-preserving DX10 DDS (BC7/BC3) with pinned decoded fixtures, and `fox.watermark.logo` clones its vanilla template before `import-texture`. **Offline P1 D51 vanilla-template mapping (2026-12-17, `fix-dyn-pres-mapping` M-5600):** JR's D51 Option 2 is implemented for all 122 `recovered_mod` specs: **72 mapped** to proven 3495249 vanilla templates (60 `font_style` -> real vanilla broadcast RimeFontStyle templates, 8 scorebug EBX -> vanilla MaddenHero/MondayNight child widgets, 4 CBS ticker EBX -> vanilla BottomlineTicker widgets) and **50 left explicitly deferred** (26 recovered `ebx_clone` + 24 recovered `texture_clone`) with exact blockers; mapped specs are `source_origin: vanilla` with cleared payload pins so no recovered baseline bytes are staged or imported, and `build --dry-run --json` now plans **339 steps = 289 harness + 50 explicit deferred gaps** (exit `2`). No `Mu_Presentation.fbmod` exists yet and `Mu Base`/`production.json` are untouched. **Offline P1 D52 Mu-owned replacements (2026-12-17, `fix-dyn-pres-owned-50` M-5644, `9c4a1e6f`):** all **50** former D51-unmapped specs are now `source_origin: owned` Mu-owned replacements with `metadata["owned_replacement"]` recipes and **no recovered payload imported**: **15 owned EBX** (structural clones of real vanilla 3495249 templates: 13 scorebug — 10 CBS custom HUD sub-widgets, CBS home playerstats, TNF/SNF quarter-and-clock — and 2 CBS ticker logic/widget) + **35 owned textures** (deterministic procedural BC7_UNORM mip-1 DX10 DDS art: 12 CBS HUD, 9 FOX HUD, 3 FOX quarter-card, plus 11 reclassified TextureAsset-EBX rows — 10 PlayoffWM2 corners + CBS TickerScoreBox — preserving 960x220 / 276x224 dims). `owned.py` + `tests/fixtures/dynamic_presentation/owned_replacements_3495249.json` pin every recipe/template/DDS SHA. `build --dry-run --json` is now a **complete** offline plan (226 specs, **374 harness steps, 0 deferred**, `ok: true`, exit 0, `source_summary` 176 vanilla / 50 owned / 72 template-mapped); `stage` = 99 baseline + 35 owned-generated = 134 staged files (`converted_count: 33`, `owned_generated_count: 35`, `deferred_count: 0`). No live PC build/install ran; PC readback/authoring and Seat-1 acceptance for the owned custom widgets/quarter-clocks/tickers are reported as PC evidence needs. This document is the production runbook and the acceptance record template. Plan: [`DYNAMIC_PRESENTATION_PRODUCTION_PLAN.md`](../done/DYNAMIC_PRESENTATION_PRODUCTION_PLAN.md); owned builder plan: [`OWNED_PRESENTATION_MOD_PLAN.md`](../in_progress/OWNED_PRESENTATION_MOD_PLAN.md); research history: [`DYNAMIC_PRESENTATION_HANDOFF.md`](../in_progress/DYNAMIC_PRESENTATION_HANDOFF.md) and [`DYNAMIC_PRESENTATION_RESEARCH.md`](../in_progress/DYNAMIC_PRESENTATION_RESEARCH.md).

**Scope of Build 1 (covered by this runbook):** the owned visual broadcast stack in `Mu_Presentation.fbmod` — 5-network scorebugs (`CBS`, `FOX`, `TNF`, `SNF`, `MNF`), the 5-link font chain, watermarks, quarter cards, banners, and high-quality matchup/replay/halftime movies plus the merged `prg_sizzle_flow_p` pregame flow.

**Out of Build 1 (residuals):**
- **Team Logos** (`CBS/FOX NFL Team Logos`, 446 shared keys / 127 differing payloads) and **Broadcast Music / Audio** (239 shared keys / 202 differing payloads, 102 primetime `sound/` conflicts; same-session audio switching unverified) are deferred to a separate **Build 2** plan, not started (Q1).
- The three research mods are **not** the production path; they cannot be layered (121 of 126 shared names conflict, 0 shared visual textures are safe to layer). Research evidence is reference/historical (Q2, Q6).
- **In-place EA movie/flow media (audit-cp F4, pending JR):** the 25 original EA owner paths (49 specs: TNF/SNF/MNF halftime bumpers, `LogoID`, replay wipes, `videobg` IDs, `prg_sizzle_flow_p`) are **not** overwritten in the conservative default build; they are recorded as `known_media_gaps` in receipts/plan. Whether to extend D35 beyond its 17 original-identity paths to these 25 is an open question for JR.
- Low-quality movie lookups, day/dusk variants and postgame flows are not in the default `_high` manifest; they are conditional acceptance rows only if separately added, otherwise documented known gaps.
- Crowd density and ball/BCA stay on the existing pack switching in `pipeline/mod_packs.py`; they are not replaced by static mode.

## Decisions recorded for this build (Q1–Q6 defaults)

| # | Decision recorded |
|---|---|
| Q1 | Cut over the **Build 1 visual broadcast stack** first. Team Logos and Broadcast Music/Audio are a separate **Build 2** follow-up. If JR keeps logos/music in P8-13 scope, P8-13 stays partial/open until Build 2 passes. |
| Q2 | The production mod is the owned **`Mu_Presentation.fbmod`** built by `tools/presentation_builder`, not a consolidated rebuild of the three research mods. |
| Q3 | Offline work is merged with committed **`mode: "packs"`** (no production behavior change). JR's PC acceptance flips `production.json` to `"static"` in P4. |
| Q4 | Static mode generates fresh **`Mu Static <window> <tier> <ball>`** pack names; crowd and ball keep pack switching. |
| Q5 | A dedicated presentation release gate (`tools/presentation_builder/release.py`) installs into `Mu Base`; the generic `tools/mod_builder/install.py` frozen-ledger rule is unchanged. `Mu Test` is the first install target. |
| Q6 | Full-vs-skipped halftime acceptance is folded into P2 (the owned acceptance matrix). The old research v0.43 diagnostic is historical unless cheaply rebuilt on the current build (P3 conditional, not started). |

---

## 1. Production presentation mode and config

### 1.1 Config file and validation

`data/presentation/production.json` is committed schema version 1:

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

`pipeline/presentation.py` validates it (`PresentationConfigError` on any problem):

- `schema_version` must be integer `1` (booleans rejected); `mode` must be `"packs"` or `"static"`; optional `pack_prefix` must be a non-empty string or `null`; optional `mod` must be an object; optional `mod.header_hash` must be a string or `null`.
- **`mode: "packs"` is the default.** A missing *default* config file means `packs`; an explicitly named `--config` that is missing, or any unreadable/invalid file, raises `PresentationConfigError` rather than guessing.
- **`mode: "static"` requires** `mod` with non-empty `file` and `version`, positive integer `game_build`, `sha256` as 64 hex characters, `acceptance_report` as a **repo-relative path to an existing file inside the repo** (absolute paths and paths escaping the repo are rejected), `accepted_by == "JR"`, and non-empty `accepted_on`.
- `validate_base_entries(entries, config, mods_dir=None)`: in `packs` mode it refuses an **enabled configured static mod** (`mod.file`, default `Mu_Presentation.fbmod`) in the base pack (fail-closed F3: flipping back to packs without restoring Mu Base would otherwise mix static + legacy presentation mods). In `static` mode it requires `(mod.file, True)` in the base pack, **no enabled entry matching any legacy broadcast group** (`PRESENTATION`, `MUSIC`, `SCOREBUG`, `LOGOS` in `pipeline/mod_packs.py`), and — when `mods_dir` is supplied — the mod file resolving under that Mods tree (`Mods/Madden27/<file>` first) with SHA-256 matching `mod.sha256` (case-insensitive).

### 1.2 CLI and exit codes

```bash
python3 -m pipeline.presentation show [--config PATH]
python3 -m pipeline.presentation check [--config PATH] [--mods-dir DIR]
```

- `show` prints the active config JSON. Exit `0`; `2` on config error.
- `check` prints a JSON report (`mode`, `config_path`, `config_errors`, `mmc_config`, `base_pack_errors`, `validation_errors`, `expected_pack_names`, `ok`). It checks the config and the live MMC `manager_config.json` `Mu Base` pack read through `pipeline/mod_packs.py`; `--mods-dir` adds the mod-file existence/SHA check. Exit `0` when `ok`; `2` on any config error; `1` on any other failed check (missing MMC config, missing `Mu Base`, base-pack validation error, including an enabled static mod in packs mode).

### 1.3 Static mode in `pipeline/mod_packs.py`

- `Choice(mode=...)` accepts `"packs"` (default, preserves every existing caller/test) or `"static"`. `pack_name` is:
  - `packs`: `Mu <window> <tier> <ball>` (unchanged);
  - `static`: `Mu Static <window> <tier> <ball>` — a fresh namespace so MMC cannot reuse a stale applied `ModData/<pack>` tree under an old name.
  - `<tier>` is `Full` or `Tier1..Tier4`; `<ball>` is `BCA` or `Mudded`.
- `choose(g, mode="packs")` passes the mode through.
- `switched(name, choice)`: when `choice.mode == "static"`, any name matching `PRESENTATION`, `MUSIC`, `SCOREBUG` or `LOGOS` returns `False` (switched **off** in every generated pack). `CROWD`, `BALL_BCA`, `BALL_MUDDED` and all unmatched entries keep today's pack-mode behavior. `Mu_Presentation.fbmod` is unmatched, so its enabled state in `Mu Base` is preserved.
- `build_pack(base_entries, choice)` remains the single pack builder.
- `mod_packs plan`/`write` load `presentation.active_mode()`/`load_config()`: `plan` prints the mode and expected window; `write` validates raw base entries in both modes (without `mods_dir`) before writing: static requires static mod on/legacy groups off, packs refuses an enabled configured static mod. Config errors exit via `SystemExit("presentation: …")`; `write` still refuses while `MMCModManager.exe` is open. `mod_packs.manager_running()` fails closed: a nonzero tasklist, empty stdout or output without the process line/`INFO:` header raises `SystemExit` rather than reading as "not running".

### 1.4 Caller wiring (`pipeline/game_launch.py`, `pipeline/watch_save.py`)

- **`game_launch`:** loads `presentation.active_mode()` / `load_config()` (an invalid config refuses with `presentation: …`), validates the **raw `Mu Base` entries** with `validate_base_entries(base, cfg, mods_dir=<manager_dir>/Mods)` in both modes before building any pack (static: static mod enabled + legacy off; packs: static mod not enabled; same rule as `watch_save` and `mod_packs write`, audit-cp F9), then builds `choose(g, mode=mode)`/`build_pack`. The result carries `presentation: {"mode": ..., "expected_window": ..., "mod": <mod.file in static mode else null>}`; refusals after config load carry the same metadata (early refusals carry `None`).
- **`watch_save.prepare_next_week_mod_pack`:** loads the same mode/config once; a config error logs a skip and writes nothing. In static mode the plan log line is `<pack> | Presentation: static <file> (native expected <window>), Music: static/owned, Crowd: <tier> (score: <score>), Ball: <ball>`; packs-mode logging is unchanged. Raw-base validation runs once in both modes before writing any pack (`mods_dir=<manager_dir>/Mods`; packs refuses an enabled configured static mod); on errors it logs a skip and writes nothing. Packs use the mode-bearing `Choice` (`Mu Static …` in static mode).

---

## 2. Expected-network policy and limits

`broadcast_window(game_time, away_conference)` in `pipeline/mod_packs.py` is the single Mu-side rule (also used for crowd/stakes and recorded in logs/receipts):

| `games.game_time` | Expected window |
|---|---|
| Thursday from 18:00 (`Thu …`, `t >= 18:00`) | `TNF` |
| Monday (any time) | `MNF` |
| Saturday/Sunday from 18:00 (`t >= 18:00`) | `SNF` |
| Anything else (ordinary afternoons, Thursday before 18:00, unknown/empty/missing time, unknown day) | `CBS` if the away team's conference is `AFC`; otherwise `FOX` |

`parse_game_time` splits the first token as the day and parses the rest as `%I:%M %p`; missing/unparseable day or time falls back to `Sun 13:00` (ordinary afternoon rule). `Choice.network` maps all primetime windows to `FOX` for the FOX scorebug/logo group; in text docs `TNF`/`SNF`/`MNF` are their own presentation packages.

**Native-only limit.** Madden's native context selects the broadcast package; Mu's `broadcast_window` is an **audit/diagnostic expected value** recorded in the launch result and next-week pack log, **not a control channel**. Production claims no arbitrary `CBS`-vs-`FOX` override for an otherwise identical afternoon matchup, and no save field, Lua script or runtime bridge. Primetime is only an expected-window precedence, not an injected selector.

**PC edge cases to verify on Seat 1** (also pinned by synthetic `WindowTest` cases):
- Thursday before 18:00 (afternoon rule) vs Thursday at/after 18:00 (`TNF`).
- Saturday/Sunday before 18:00 vs at/after 18:00 (`SNF`); kickoff-vs-18:00 threshold (e.g. 18:00 exactly).
- Unknown/empty `game_time` → Sunday afternoon `CBS`/`FOX` by away conference.
- Away `AFC` → `CBS`, away `NFC` → `FOX` on ordinary afternoons.
- Holiday afternoons and nights (Halloween, Thanksgiving, Christmas): holiday themes stay native; verify weekday/time predicates route the broadcast graphics cleanly and ordinary afternoon fallback works afterward.
- AFC-away night precedence (AFC road team in a night slot still shows `TNF`/`SNF`/`MNF`).
- Monday/Thursday observation and the open **Week-12 holiday-precedence** observation (research recorded native context; not a blanket night-bypass claim).

---

## 3. Owned mod build and completeness

**Artifact:** `Mu_Presentation.fbmod` built offline by `tools/presentation_builder/` (MMC Frosty libraries through `MmcHarness.exe`; no third-party decryptor). Config default records build `3491796`, version `1.0-b3491796`. The current live game is build **3495249** (2026-12-17 update from 3491796; fingerprint `343073c30899681b4b3abb55820c6d7968178361`, P0 2026-12-17); older probes/models are stamped **3487906** (archived under `data/mod_builds/packaging_probe_b3487906/`) and a 3487906-stamped mod is refused on current builds — the P0 refresh risk in §5.

> **Version note (as merged):** `tools/presentation_builder/build.py` currently passes `--version 1.0` (`MOD_VERSION = "1.0"`) to `export-mod`, while `production.json`'s default `mod.version` is `1.0-b3491796`. Before P4, record the built header version from `fbmod_inspect`/`build_receipt.json` in `production.json` (the release gate checks SHA-256, config fields and preflight, not the version string).

### 3.1 Default manifest and step completeness

The default Build-1 manifest is **226 specs** (conservative default after audit-cp M-5213 F4: the 49 in-place media specs / 25 owner paths are excluded as known gaps). **Source model (M-5581; extended by D51 M-5600):** each `AssetSpec` records `source_origin` (`vanilla`, `recovered_mod` or `owned`), `source_vanilla` (only a real vanilla game-Data asset name — for `owned` it is the real vanilla structural template), `metadata["owned_replacement"]` for D52 owned recipes, and optional `source_recovered` (the applied-baseline mod-added name for provenance only); the manifest never claims a non-existent vanilla asset and never repeats a recovered baseline name in `source_vanilla`. The historical 3495249 asset-index check (`data/mod_builds/mu_presentation_p0/manifest_source_check.json`) found 54/226 old `source_vanilla` names real and 172 recovered mod-added (98 `ebx_clone`, 50 `res_clone` pointing at the non-vanilla `content/ui/fonts/nordtmedium`, 24 `texture_clone`). All 50 font rows use the real vanilla `content/ui/Fonts/Nordt-Medium` RimeTtfAsset template + `res-clone --zero-meta --register-font --in <staged TTF> --in-sha256 <pinned sha>` (the original baseline template name is retained in `source_recovered`). Under **D51 Option 2** (`fix-dyn-pres-mapping` M-5600, 2026-12-17), **72 of the 122 recovered_mod specs map to proven vanilla 3495249 templates** (`source_origin: vanilla`, real canonical `source_vanilla`, `source_recovered` kept as provenance, `payload_rel`/`payload_sha256` cleared and `metadata["vanilla_template_mapping"]` recording group/rule/template_type + recovered payload path/digest for audit only — no recovered bytes are staged or imported); D51 left **50 `recovered_mod` specs explicitly deferred** with exact blockers; **D52 (`fix-dyn-pres-owned-50` M-5644, `9c4a1e6f`) resolved all 50 as `source_origin: owned`** (15 EBX structural clone recipes + 35 procedural BC7_UNORM mip-1 DDS textures, 0 recovered payloads staged/imported; 11 TextureAsset-EBX rows reclassified to generated textures). The per-key mapping, template types verified against the 3495249 index, and each unmapped reason are pinned in `tests/fixtures/dynamic_presentation/vanilla_template_mapping_3495249.json`. The manifest counts **176 `vanilla`** specs (104 previous + 72 D51 mapped) + **50 `owned`** (`15 ebx_clone` + `35 texture_clone`; `0 recovered_mod`). D52 owned breakdown: `scorebug_ebx` 13, `ticker_ebx` 2, `scorebug_texture_cbs` 12, `scorebug_texture_fox` 9, `quarter_card_texture` 13 (10 reclassified corner TextureAsset EBX + 3 FOX quarter-card), `ticker_texture` 1 (reclassified TickerScoreBox). The D52 fixture `tests/fixtures/dynamic_presentation/owned_replacements_3495249.json` pins recipes, structures, PC-evidence flags and generated DDS SHAs.

| Group (D51 mapping) | Total | Mapped | Unmapped / deferred | Unmapped blocker |
|---|---|---|---|---|
| `font_style` `ebx_clone` | 60 | 60 | 0 | — (CBS/FOX -> MH, TNF -> TN, SNF -> SN, MNF -> MN real vanilla RimeFontStyle template by theme + casing; 9 distinct templates incl. exact NordtMedium/NordtExtraBold MH weights) |
| `scorebug_ebx` | 21 | 8 | 13 | 6 CBS MaddenHero child widgets mapped (DownDistance, Flag, PlayClock, QuarterAndClock, TeamScore, Timeout_Widget) + FOX MH QuarterAndClock + MNF MN QuarterAndClock; 10 CBS custom HUD plates/tabs/headshots/tickerbridge sub-widgets have no vanilla MaddenHero counterpart; CBS `scorehud_playerstats_mh_home` has only the already-mapped vanilla `ScoreHud_PlayerStats_MH` (double-rewire); vanilla 3495249 has no `ScoreHud_QuarterAndClock_TN`/`_SN` for TNF/SNF |
| `ticker_ebx` | 7 | 4 | 3 | `BottomlineTicker`, `Alert`, `TeamWidget`, `TimeWidget` mapped; no vanilla 3495249 counterparts for `BottomlineTicker_SuperSimObserver_Shared`, `BottomlineTicker_GameWidget`, `ScoreHud_MH_TickerScoreBox_CBS` |
| `quarter_card_ebx` | 10 | 0 | 10 | no vanilla 3495249 PlayoffWM2/corner widget exists in the asset index |
| `quarter_card_texture` | 3 | 0 | 3 | no vanilla 3495249 PlayoffWM2 corner texture exists |
| `scorebug_texture_cbs` | 12 | 0 | 12 | custom CBS HUD textures (`darktab`, `flagbargloss`, `flatwhiteplate`, ...): no vanilla TextureAsset/RES visual-role counterpart; recovered DDS not imported |
| `scorebug_texture_fox` | 9 | 0 | 9 | custom FOX HUD textures (`bottomfade`, `flagbox`, `timeoutpip`, ...): no vanilla TextureAsset/RES visual-role counterpart; recovered DDS not imported |
| **Total** | **122** | **72** | **50** | 26 `ebx_clone` + 24 `texture_clone` deferred; needs owned authored/generated asset recipes or JR's explicit raw-payload import ruling (plus vanilla TNF/SNF HUD graph readback/PC evidence for those quarter-clocks) |

`build --dry-run --json` (D52 `9c4a1e6f`) is a **complete offline plan**: **374 harness steps, 0 explicit deferred gaps** (`ok: true`, `complete: true`, `status: "complete"`, CLI exit `0`). All 226 specs are active: 176 vanilla + 50 owned (`source_origin: owned`; 15 EBX structural clones + 35 generated BC7_UNORM textures). Owned replacements never auto-rewire into vanilla root graphs; their PC readback/authoring evidence needs are recorded in `metadata["owned_replacement"]["pc_evidence"]`. Active harness step counts: `res-clone` 50, `texture-clone` 69 (33 vanilla texture_clone specs + 35 owned texture recipes + the `fox.watermark.logo` template), `import-texture` 69, `ebx-clone` 105 (18 original vanilla + 72 D51-mapped + 15 owned), `ebx-set` 53 (D51-mapped font_style clones with Mu fonts), `ebx-rewire` 18 (unchanged; owned replacements are not auto-rewired), `ebx-dump` 8, `hud-conference-route` 1, `export-mod` 1. `source_summary` reports `vanilla: 176`, `recovered_mod: 0`, `owned: 50` (`owned_by_kind` ebx_clone 15 / texture_clone 35, `owned_by_group` as above), `template_mapped: 72`, `deferred: 0`; the dry-run result and receipts also carry a `template_mapping` summary (mapped 72, unmapped 0).

`stage_assets` records `converted_count`, `owned_generated_count` and `deferred_count`: **134 staged files = 99 baseline + 35 owned-generated**, `converted_count: 33` (the 27 vanilla Oodle `.casrecord` chunks + 5 isolated shared-logo MNF chunk/RES `.casrecord` pairs + `cbs.watermark.logo` raw chunk, all format-preserving DX10 DDS), `owned_generated_count: 35` (procedural BC7_UNORM mip-1 DX10 DDS from `owned.py`, pinned in `owned_replacements_3495249.json`), `structural_count: 92` (D51-mapped / 18 original vanilla EBX clones and 2 `ebx_edit` rows with no payload pin), `deferred_count: 0`. Owned texture entries record `source: "owned_generated"` and a `conversion` block (generator, art style, template, dims/format/mips, staged SHA-256); owned EBX specs are `vanilla_structural` with no recovered bytes. `texture.py` parses the 184-byte Texture RES descriptor (RenderFormat id at `0x0c` -> DXGI/block size, width/height `0x16`/`0x18`, mip count `0x1e`, chunk GUID `0x28..0x38`, mip sizes `0x38`, chunk size `0x74`) and CAS records (stored `0x00` and zlib `0x02` pure Python; Oodle `0x11`/`0x15`/`0x19` via pinned decoded fixture or injected decoder); DDS preserves the texture's own format (BC7_UNORM/BC7_SRGB/BC3_SRGB) and every mip byte-for-byte; receipts pin source, decoded and staged SHA-256 plus conversion metadata; unpinned non-image payloads are copied unchanged with their gap reason. `import-texture` now receives the staged PNG/DDS path and carries the D35 `--allow-original-file` flag; `fox.watermark.logo` gets a preceding `texture-clone` template step from `presentation/banners/screens/maddenhero/textures/watermark/easportslogo-white1` to `mu/presentation/fox/watermark/easportslogo_fox` (and the fox watermark widget rewires to it). `validate_manifest` gates `texture_import` destinations under `mu/presentation/`/`mu/research/` too, rejects a `source_vanilla` that repeats a recovered baseline name, and requires complete `vanilla_template_mapping` metadata when present.

Verb mapping for font payloads and approved media:

- **All 50 `font_ttf` rows** (including the 5 original-identity CBS `hud_selective` Font RES rows `content/ui/fonts/cbs*_cbs`) → **`res-clone --zero-meta --register-font --in <staged TTF> --in-sha256 <pinned sha>`**. This keeps the cloned RimeTtfAsset EBX, Font RES and `rimefontconfig` registration chain (audit-cp F1) while the payload is the staged TTF bytes in `work/staged/<network>/font_ttf/` (manifest/staging receipt pin each SHA-256).
- `flow_res` (`shared.prg_sizzle_flow_p`) → `import-res` (`--res-type 0xE113D4B1` = 3776173233, zero/default metadata, staged raw `IBX1` payload `merged_primetime_candidate.bin`, 17,948 B, SHA-256 `161d7c03b1bed52b9409428452e0b235fea6d183d8420834f58bd94a71905e8d`) **only when** its owner path is in `APPROVED_IN_PLACE_MEDIA_PATHS` (empty by default).
- 24 raw movie `ebx_edit` specs → `import-cas --kind ebx`, 24 `movie_chunk` specs → `import-cas --kind chunk` (`<owner>#chunk:<guid>` / `--chunk-guid`), each with a staged `.casrecord` file **only when** its owner path is approved; by default all 25 owner paths (49 specs) are excluded as `known_media_gaps` pending JR's D35 ruling. `import-cas --kind chunk` requires the owner EBX graph to reference the chunk GUID (audit-cp F5); `import-res` overlay preserves existing RES metadata unless `--meta-hex` is given (F7).
- `texture_clone` texture payloads (raw chunk `.bin` + RES `.bin`, or Oodle `.casrecord` chunk + stored RES `.casrecord` with a pinned decoded fixture): staged as deterministic format-preserving DX10 DDS (BC7/BC3, full mip chain) and fed to `import-texture`; the 5 isolated shared-logo rows use their MNF chunk/RES `.casrecord` pair. `texture_import` (`fox.watermark.logo`) clones its vanilla template asset first, then imports its staged DDS.

`import-res`/`import-cas` are MmcHarness write verbs implemented in `tools/mmc_harness/MmcHarness.cs` (documented in `tools/mmc_harness/README.md`), wired through `tools/mod_builder/harness.py` path/option conversion. They read back before save and never decrypt third-party payloads. The offline source-model and raw-texture staging fix adds no new harness verbs and leaves D35/owned-prefix gates and readback unchanged.

### 3.2 `.casrecord` format survey (summary)

A `.casrecord` is plain block-compressed record bytes: concatenated **8-byte big-endian block headers** (`u32 decompressed_size & 0x00FFFFFF`, `u16 code` whose codec is bits 15..8 masked `0x7F` with the compressed-size high nibble in bits 3..0, `u16` compressed-size low 16 bits) followed by each body; decoded bodies concatenate to the logical payload. `MmcHarness.CasRecord.Decode` bounds-checks headers/bodies and supports stored (`0x00`), zlib (`0x02`) and Oodle (`0x11`/`0x15`/`0x19`) blocks; Oodle decompression uses the game's own `oo2core_9_win64.dll` (block decompression, not decryption). Unsupported codecs fail explicitly rather than writing raw bytes.

The 48 retained `r5/primetime_pregame/{mnf,snf,tnf}_media_cas/*.casrecord` files split cleanly into **25 single-Oodle-block RIFF EBX** records (decoded 534–662 B) and **23 stored-block WebM/EBML chunk** records (blocks up to 65,536 B; payload starts `1A 45 DF A3`). The manifest's 24 `ebx_edit` + 24 `movie_chunk` specs reference these records (some specs share a record). Committed fixtures under `tests/fixtures/dynamic_presentation/` (`merged_primetime_candidate.bin`, `mnf.bin`, `snf.bin`, `tnf.bin`) are raw `IBX1` payloads, not CAS records. **Texture payloads:** the 25 raw texture chunk `.bin` rows, the 27 primetime branding texture chunks (Oodle `.casrecord`, multi-block; their RES payloads are stored `.casrecord` descriptors with a pinned decoded chunk fixture from the game's `oo2core_9_win64.dll`), and the 5 isolated shared-logo rows (MNF chunk/RES `.casrecord` pair recorded per key) are converted by `stage.py`/`texture.py` into deterministic format-preserving DX10 DDS files (BC7_UNORM/SRGB, BC3_SRGB; full mip chains preserved, width/height/mips/RenderFormat/chunk GUID and chunk size verified from the 184-byte RES descriptor; `tests/fixtures/dynamic_presentation/texture_raw_chunk_sample.json` pins synthetic 4×4 BC7_UNORM DDS conversion).

### 3.3 D35 write allow-list

Every write-capable harness verb may write only under `mu/presentation/` or `mu/research/`, **or** to an exact path in a generated D35 enumerated allow-list (`--allow-original-file PATH`). In the conservative default build, `data/mod_builds/mu_presentation/work/original_identity_allow_list.txt` has exactly **17 exact paths** — D35's 17 original-identity overwrites (5 Font RES + 12 CBS textures, recorded in `qa.csv`). The 25 in-place media owner paths (flow RES, 24 movie EBX/chunk owners) are **not** approve-listed; they are recorded in `known_media_gaps` (25 rows) in the receipt and plan/runbook pending JR's D35 ruling. One path per line, sorted, comments allowed; **no wildcards, no prefix rule**; wildcards, leading `/`, empty segments and `.`/`..` are refused before execution. `validate_manifest` refuses any in-place media spec whose owner path is not in `APPROVED_IN_PLACE_MEDIA_PATHS` (empty). `qa.csv` columns: `spec,kind,file,original_path,status` (`written` or `deferred`); the build receipt also records `original_identity_overwrites`, `in_place_media_overwrites` and `known_media_gaps`.

### 3.4 Build commands and receipts

```bash
python3 -m tools.presentation_builder manifest [--out PATH] [--assets-root DIR] [--json]
python3 -m tools.presentation_builder stage [--manifest PATH] [--work-dir DIR] [--assets-root DIR] [--json]
python3 -m tools.presentation_builder build --dry-run --json
python3 -m tools.presentation_builder build [--json]
python3 -m tools.presentation_builder check-stamp --mod data/mod_builds/mu_presentation/mu_presentation.fbmod [--json]
python3 -m tools.presentation_builder install-brief [--mod PATH] [--pack "Mu Test"] [--apply] [--json]
```

- **`stage`** verifies pinned SHA-256s (or `swap_override`s), copies/converts payloads and generates the 35 owned textures into `data/mod_builds/mu_presentation/work/staged/`, writing `work/staging_receipt.json` (`total_specs`, `staged_files` 134, `baseline_count` 99, `override_count`, `structural_count` 92, `converted_count` 33, `owned_generated_count` 35, `deferred_count` 0, per-entry `staged_path`, `sha256` (source payload; generated SHA for owned), `decoded_sha256`, `staged_sha256` (staged file; DDS SHA for converted/owned textures), `conversion` (format `dds`, `pixel_format`, `dxgi_format`, width/height/mips, source/decoded/staged SHAs, `decoder`/`generator`, art style, template, CAS block metadata), `deferred_reason`, `bytes`, and `font_family`/`sfnt_embedded_family` for TTFs).
- **`build --dry-run --json`** must report `manifest_count: 226`, `step_count: 374`, `harness_step_count: 374`, `deferred_step_count: 0`, `deferred_spec_kinds: {}`, `source_summary: {"vanilla": 176, "recovered_mod": 0, "owned": 50, "template_mapped": 72, ...}`, `template_mapping: {"mapped": 72, "unmapped": 0, ...}`, `complete: true`, `ok: true`, `status: "complete"`, `original_identity_overwrites` length 17, `in_place_media_overwrites` length 0, `known_media_gap_count` 25; it writes nothing and exits `0`.
- **`build`** runs `MmcHarness info` (must report `ebx_readable: true` unless `--skip-preflight` for offline debugging only), stages, writes the allow-list, runs all 374 harness steps against a fresh `mu_presentation.fbproject`, exports via `export-mod`, verifies the exported header through `fbmod_inspect` and requires post-export preflight **`MATCH`**. It writes `mu_presentation.fbmod`, `build_receipt.json`, `ACCEPTANCE.md`, `qa.csv`, `work/original_identity_allow_list.txt` and `work/staging_receipt.json`. Any deferred step still makes the build `partial`/`ok: false`; a harness refusal writes a refusal receipt and exits `2`.
- **`check-stamp`** delegates to `tools/presentation_builder/preflight.py`: verdicts `MATCH` (0), `NO_GAME_DATA` (1), `STALE_MOD` (2), `CACHE_STALE` (2), `WRITER_BLOCKED` (3), checking header `game_version`/header hash against `MmcHarness info` (`game_build`, `cache_build`, fingerprint, `ebx_readable`) and optional Windows install markers (`Madden27.exe` mtime, `EADesktop*.log` installed version).
- **`install-brief`** always refuses `--pack "Mu Base"`; dry run prints the preflight command, the `Mu Test` install command and acceptance brief. `--apply` requires preflight `MATCH`, then installs into `Mu Test` (the first install target) through `tools.mod_builder.install` with MMC closed.

**Live PC build is still owed.** The repo has no built `data/mod_builds/mu_presentation/mu_presentation.fbmod`; the first live P1 attempt on build 3495249 (2026-12-17) refused at step 0 because 172 of the 226 manifest `source_vanilla` entries were recovered mod-added asset names absent from vanilla game Data (see the §5 PC track progress note and `data/mod_builds/mu_presentation_p0/manifest_source_check.json`). The M-5581 source-model fix, M-5590 texture-payload fix and D51 M-5600 vanilla-template mapping model those sources honestly: the 32 texture payload gaps are closed (format-preserving DDS staging from raw/Oodle CAS chunks and isolated MNF chunk/RES pairs), the font template / fox watermark clone are fixed, 72 of the 122 recovered specs now clone proven vanilla 3495249 templates (no recovered payload), and `build --dry-run` is a truthful **partial** plan (339 steps = 289 harness + 50 deferred, exit 2). The **D52 owned replacements (`9c4a1e6f`)** resolved the remaining 50 D51-unmapped specs offline (15 owned EBX structural recipes + 35 procedural BC7_UNORM textures, no recovered payload; dry-run now **374 steps, 0 deferred**, `complete: true`, exit 0). Live P1 build/readback/preflight and P2 Seat-1 acceptance are still owed; PC evidence/authoring remains needed for the custom CBS sub-widgets, TNF/SNF quarter-and-clock, and ticker logic/widget graphs (no vanilla counterpart) before/within P2.

---

## 4. Release gate, cut-over, and rollback

`tools/presentation_builder/release.py` is the only approved path that changes `Mu Base` for the presentation mod. The generic `tools/mod_builder/install.py` still refuses unversioned `Mu Base` writes (only a version present in JR's `data/tuning/frozen.json` with an existing receipt is allowed); that tuning-ledger rule is intentionally untouched and must not be weakened.

### 4.1 Commands

```bash
python3 -m tools.presentation_builder.release check \
  --mod PATH [--config data/presentation/production.json] [--json]

python3 -m tools.presentation_builder.release install \
  --mod PATH --config PATH [--apply] [--json] [--receipt PATH]
```

Exit codes (both subcommands): **0** all gates pass / applied; **1** gate refusal (missing mod, SHA mismatch, preflight not `MATCH`, MMC running, unsafe target, missing `Mu Base`/manager config, a valid non-static config, a scratch config passed to `--apply`, etc.); **2** presentation config invalid or missing (schema/static validation including missing acceptance report or `accepted_by != "JR"`).

Run these commands from the main checkout (`/home/jrereyi/Project-Mu`), not a worktree: `default_config_path()` and the build/receipt defaults are relative to the checkout, so `release install --apply` from a worktree would gate on and rewrite that worktree's `data/presentation/production.json` (M-5225 I1).

### 4.2 Gates (read-only `check`)

1. Config loads and validates; `mode == "static"`; acceptance report exists repo-relatively; `accepted_by == "JR"`; `accepted_on` present; `mod.file` is a safe `Mu_*.fbmod` basename (no path separators/traversal, longer than bare prefix/suffix). For `install --apply`, `--config` must resolve to the default production config path (`data/presentation/production.json`); a scratch config is refused before any write (audit-cp F3).
2. Built mod file exists and its SHA-256 matches `mod.sha256`.
3. `preflight.check_stamp(mod)` returns **`MATCH`**.
4. `MMCModManager.exe` is not running (`mod_packs.manager_running()` runs `tasklist /FI "IMAGENAME eq MMCModManager.exe" /FO CSV /NH` and fails closed: nonzero rc or empty output refuses as "can't tell"; a CSV row for `MMCModManager.exe` is running, any other non-empty rc-0 output is not running, locale-independent; M-5225 L1).
5. Live `manager_config.json` is readable and has `Mu Base`; planned `Mu Base` entries (via `plan_pack_entries`/`plan_pack_changes`) keep every other entry and order, enable the configured `mod.file` in place (or append it enabled), and turn off any other legacy `PRESENTATION`/`MUSIC`/`SCOREBUG`/`LOGOS` entry. `validate_base_entries` on those planned entries must be clean.

`check` prints a text report (or `--json`); `install` is a **dry run by default** and prints the target/planned `Mu Base` changes, backup path patterns, receipt path, verification commands, inspect notes, notice text and rollback instructions, changing nothing. `--apply` refuses before any write if any gate fails, if the destination exists as a symlink/non-file, or if `Mods/Madden27` is missing.

### 4.3 What `--apply` writes

Only after all gates pass and JR has given the explicit acceptance word, with `MMCModManager.exe` closed:

1. Backs up `manager_config.json` as `manager_config.backup-<YYYYMMDD-HHMMSS>-before-mu-base.json`.
2. If `Mods/Madden27/<mod.file>` already exists, backs it up beside itself as `<mod-stem>.backup-<timestamp>-before-mu-base.fbmod` (note: MMC can list this backup `.fbmod`; move/remove it after cut-over if it is noisy).
3. Writes a **pending** receipt at the receipt path first (backup paths + rollback steps on disk before any live write).
4. Copies the built `.fbmod` to `Mods/Madden27/<mod.file>` (default `Mu_Presentation.fbmod`).
5. Writes `Mu Base` with the planned entries and selects it (`Options.SelectedPack = "Mu Base"`); all other entries and order are preserved.
6. Writes the validated config back with `"mode": "static"` (normalized rewrite; all accepted fields must already be filled before `check`/`install`, so the mode is already static).
7. Writes the final `data/mod_builds/mu_presentation/release_receipt.json` (override with `--receipt PATH`) with backup paths, target path, mod SHA-256, version, game build, header hash, acceptance report, `accepted_by`/`accepted_on`, config path/manager config, `pack_changes` (entries before/after), `preflight_verdict`, `qa_csv` evidence (read from a sibling `build_receipt.json`/`qa.csv`), `notice_text`, verification commands, inspect notes and rollback instructions. If any write after the backups raises, the mod, `manager_config.json` and config are restored automatically, a `failed` receipt with the backup paths is written, and `ReleaseError` exits 1 with those paths printed (audit-cp F2).

Receipt/inspect notice text: `NOTICE: pack 'Mu Base' changed: added/replaced Mu_Presentation.fbmod (version …, receipt …); notify JR on the board that Mu Base changed.` Post it on the board after applying. Post-install verification commands printed by the gate are `python3 -m pipeline.presentation check --config <cfg> --mods-dir <manager>/Mods` and `release check --mod <mod> --config <cfg>`.

> **Cut-over ordering note:** filling `production.json` with `mode: "static"` while `Mu Base` does not yet have `Mu_Presentation.fbmod` makes `pipeline.game_launch`/`watch_save` refuse static-mode base validation (`presentation: base pack has no 'Mu_Presentation.fbmod' entry…`). Do the P4 sequence in one JR-approved window (fill config → `release check` → `install` dry run → `install --apply`), or return the config to `"packs"` if stopping before `--apply`.

### 4.4 Rollback

Rollback is documented and tested as an instruction; the packs fallback is always available:

1. Restore the backed-up `manager_config.json`: `cp manager_config.backup-<timestamp>-before-mu-base.json manager_config.json`.
2. Restore the replaced mod backup if one exists (`cp <mod-backup> Mods/Madden27/<mod-file>`), otherwise remove the added `Mods/Madden27/Mu_Presentation.fbmod`.
3. Set `data/presentation/production.json` back to `"mode": "packs"` (restore the committed packs config or edit the mode).
4. Optionally clear stale `ModData/Mu Static …` trees only with JR's explicit PC approval; launch again from the packs path.

`packs` mode returns `pipeline/mod_packs.py` to its original `Mu <window> <tier> <ball>` pack names and legacy broadcast group switching; crowd/ball behavior is unchanged in both modes. **Fail-closed fallback:** simply flipping `production.json` back to `"packs"` while `Mu Base` still has `Mu_Presentation.fbmod` enabled is refused by `validate_base_entries` (launch/pack writes); restore the `Mu Base` backup (step 1) or disable the static mod entry before using packs fallback. **One rule everywhere (F9):** all callers (`game_launch`, `watch_save.prepare_next_week_mod_pack`, `mod_packs write`) validate the raw `Mu Base` entries before building/writing any pack.

---

## 5. PC track runbook (P0 → P5, each with JR's approval)

**No PC work is done by the offline U6 session.** Every PC step needs **JR's explicit approval** and a fresh session posting `CLAIM · Madden PC (Seat 1)` on the board before touching the PC. Researcher/P0 work must use **`Mu Test`** (or an isolated research pack) first; **`Mu Base` is only for the P4 release gate after JR's explicit acceptance** and a filled static config. Never write `Mu Base` with the generic installer.

### PC track progress — 2026-12-17 (build 3495249, `dyn-pres-pc`, HANDOFF M-5515)

**P0 done (harness/offline); P1 blocked before export; no `Mu_Presentation.fbmod` built or installed; `Mu Base`, `data/presentation/production.json`, the packs and saves are untouched.** No Madden/MMC launch was made (MMC and Madden were closed). Receipts are in `data/mod_builds/mu_presentation_p0/` (`REPORT.md` index) and `data/mod_builds/mu_presentation/build_receipt.json`.

- **Harness compile:** `bash tools/mmc_harness/build.sh` → `C:\Madden27Modding\MuHarness\bin\MmcHarness.exe`, 181,248 B, sha256 `753647593846f8432b4554a96acc6193a0583fdbf46f292fb6fbc5689a92f64e`, 2026-12-17 09:49 EST (`harness_compile_receipt.txt`).
- **`MmcHarness.exe info`:** `game_build` = `cache_build` = **3495249**, fingerprint `343073c30899681b4b3abb55820c6d7968178361`, `ebx_count` 1,456,894, `ebx_readable: true`, editor 1.1.0.7 (`p0_mmcharness_info.json`). Read-only live pack state: `Mu Base` 70/19 fingerprint `e1978953…fb184a`, `Mu Test` 71/20 fingerprint `ab19b0a4…f99473`, `SelectedPack` `Mu Base`, `pipeline.presentation check` OK in `packs` mode (`p0_live_pack_state.json`).
- **`ebx-diag` (3495249):** `ScoreHudWrapper`, `ScoreHud_MH` and `GameScoreSmallBannerWidget_MH` all report `WRITER_BLOCKED` for the stock `EbxWriterRiff` (`Nullable object must have a value`; 44 / 101 / 54 distinct missing class GUIDs) with the raw-RIFF fallback available (`ebx_diag_*.json`). The vanilla MNF scorebug is `…/MondayNight/ScoreHud_MN` (there is no MaddenHero `ScoreHud_MN` path; `ebx_diag_MondayNight_ScoreHud_MN.json`).
- **`hud-conference-route … --wrapper-shape-check`:** `shape_ok: true` — 25 components / 86 property connections / 130 event connections, `SelectObjectEntityData` index 8, `IntegerSwitchCaseEntityData` index 13, `FieldInfoHash` 1337071999, node flags `0x0a000000`, matches the 3487906 baseline; `writer_writable: false` (`writer_mode: blocked`) (`hud_wrapper_shape_check.json`).
- **Probes A/B/C rebuilt for 3495249** (A primary + fallback, B primary + fallback, C primary; old 3487906 probe folders/report archived under `data/mod_builds/packaging_probe_b3487906/`): table in `data/mod_builds/packaging_probe_REPORT.md`, per-probe receipts in `data/mod_builds/packaging_probe_*/export_receipt.json`. The offline receipts record bundle placement and cloned-font registration; live probe observations (startup safety, cyan texture markers, cloned clock face) still need a Seat-1 launch and are OWED.
- **Owned manifest source check (`manifest_source_check.json`):** only **54/226** `source_vanilla` entries exist in vanilla 3495249 game Data; **172 missing** — 98 `ebx_clone`, 50 `res_clone` (all `content/ui/fonts/nordtmedium`, not a vanilla asset; the vanilla last-font template is `content/ui/Fonts/Nordt-Medium`), 24 `texture_clone`. The missing names are recovered **mod-added** assets from the applied CBS/FOX/TNF/SNF/MNF baseline (`cbsbold_mixed_mh_fs_cbs`, `scorehud_quarterandclock_mh_fox`, `scorehud_mh_darktab_cbs`, `scorehud_mh_bottomfade_fox`, …), not vanilla game Data. This is a latent manifest gap (first live build), not a 3495249 regression.
- **P1 attempt (first live run; superseded by the M-5581 offline fix):** `stage` OK (221 baseline payloads + 5 structural, 0 overrides; `work/staging_receipt.json`); `build --dry-run --json` reported 226 specs / 384 harness steps / 0 deferred, 17 D35 original-identity overwrites, 25 known media gaps; live `build` **refused at step 0**: `res-clone` `cbs.hud_selective.font.cbsbold_cbs` → `MmcHarness … no ebx asset named content/ui/fonts/nordtmedium` (`data/mod_builds/mu_presentation/build_receipt.json`; `p1_build_attempt1_error.json`). No `.fbmod`, header version or sha exists, and nothing was installed into `Mu Test`.
- **Further latent P1 gaps (static plan check):** `texture_clone` rows hand `import-texture` the raw chunk `.bin` payload (`r5/*/decoded/<chunk sha1>.bin`), but `import-texture` accepts only `.png/.tga/.hdr/.dds`; `fox.watermark.logo` (`texture_import`) imports into `mu/presentation/fox/watermark/easportslogo_fox` with no earlier clone creating that asset.
- **Offline P1 source-model fix (`fix-dyn-pres-manifest`, M-5581, 2026-12-17; no PC run):** `manifest.py` now models `source_origin` (`vanilla` vs `recovered_mod`; 104/122 across the 226 specs) and never places a recovered baseline name in `source_vanilla`; the 50 `res_clone` rows use the real vanilla `content/ui/Fonts/Nordt-Medium` template with `source_recovered` provenance; `build.py` adds the missing `texture-clone` template step for `fox.watermark.logo` (and keeps the D35 `--allow-original-file` flag on `import-texture`).
- **Offline P1 texture-payload fix (`fix-dyn-pres-textures`, M-5590, 2026-12-17; no PC run):** `texture.py` parses CAS records (stored/zlib pure Python; Oodle via pinned decoded fixtures from the game's own `oo2core_9_win64.dll`) and the 184-byte Texture RES descriptor; `stage.py` stages all 57 texture payloads as deterministic format-preserving DX10 DDS (BC7_UNORM/SRGB, BC3_SRGB; full mip chains preserved) with source/decoded/staged SHA-256 receipts (`converted_count: 57`), and `build.py` feeds the staged DDS to `import-texture`. The 27 vanilla `.casrecord` texture rows and 5 isolated shared-logo rows (now MNF chunk/RES `.casrecord` pairs instead of the 184-byte descriptor) are active; `build --dry-run --json` at that point planned **278 steps = 156 harness + 122 explicit deferred gaps** (`ok: false`, `complete: false`, `status: "partial"`, exit 2): 98 recovered `ebx_clone` + 24 recovered `texture_clone`. Active buildable specs were 104 (superseded by the D51 mapping bullet below: 339 = 289 harness + 50 deferred, 176 active). No `Mu_Presentation.fbmod` was produced, nothing was installed, and `Mu Base`/`data/presentation/production.json`/packs/saves were untouched.
- **Offline P1 D51 vanilla-template mapping (`fix-dyn-pres-mapping`, M-5600, 2026-12-17; no PC run):** JR's D51 Option 2 mapped **72 of 122** recovered_mod specs to proven vanilla 3495249 templates (`source_origin: vanilla`, `source_vanilla` real canonical index name, `source_recovered` provenance only, `payload_rel`/`payload_sha256` cleared, `metadata["vanilla_template_mapping"]` audit record): 60 `font_style` -> real vanilla broadcast-package RimeFontStyle templates by theme/casing (CBS/FOX MH, TNF TN, SNF SN, MNF MN), 8 scorebug EBX -> vanilla MaddenHero quarter/clock/flag/down-distance/play-clock/team-score/timeout child widgets + FOX MH quarter/clock + MNF MN quarter/clock, 4 CBS ticker EBX -> vanilla `BottomlineTicker`/`Alert`/`TeamWidget`/`TimeWidget`. **50 remain explicitly deferred** with exact blockers in `spec_deferred_reason`: 13 scorebug EBX (10 CBS custom HUD plates/tabs/headshots/tickerbridge sub-widgets + CBS `scorehud_playerstats_mh_home` + TNF/SNF quarter-and-clock with no vanilla template), 10 quarter-card EBX + 3 FOX quarter-card textures (no vanilla PlayoffWM2/corner assets), 3 CBS ticker EBX (SuperSimObserver/GameWidget/TickerScoreBox), 12 CBS custom HUD textures, 9 FOX custom HUD textures. The per-key table, index-verified template types and unmapped reasons are pinned in `tests/fixtures/dynamic_presentation/vanilla_template_mapping_3495249.json`; `validate_manifest` rejects a `source_vanilla` repeating a recovered name and incomplete mapping metadata. `build --dry-run --json` is now **339 steps = 289 harness + 50 deferred gaps** (`ok: false`, `complete: false`, `status: "partial"`, exit 2), source_summary 176 vanilla / 50 recovered_mod / 72 template-mapped; mapped specs stage as `vanilla_structural` (no recovered payload staged or imported). No `Mu_Presentation.fbmod` was produced or installed; `Mu Base`/`production.json`/packs/saves untouched.
- **Offline P1 D52 Mu-owned replacements (`fix-dyn-pres-owned-50`, M-5644, 2026-12-17, `9c4a1e6f`; no PC run):** all 50 former D51-unmapped specs are now `source_origin: owned` with `metadata["owned_replacement"]` recipes and zero recovered-baseline payload imports: **15 owned EBX** structural clones of real vanilla 3495249 templates (13 scorebug: 10 CBS custom HUD sub-widgets, CBS `scorehud_playerstats_mh_home`, TNF/SNF quarter-and-clock; 2 CBS ticker: `BottomlineTicker_SuperSimObserver_Shared` logic + `BottomlineTicker_GameWidget` widget) and **35 owned textures** generated deterministically as BC7_UNORM mip-1 DX10 DDS by `tools/presentation_builder/owned.py`'s pure-Python mode-6 encoder (12 CBS HUD, 9 FOX HUD, 3 FOX quarter-card; plus 11 reclassified TextureAsset-EBX rows — 10 PlayoffWM2 corners + CBS `scorehud_mh_tickerscorebox_cbs` — whose recovered payloads are TextureAsset EBX, dims 960x220 / 276x224 preserved). Each owned texture clones a real vanilla 3495249 BC7_UNORM TextureAsset template and imports the generated DDS; `metadata["owned_replacement"]` pins template/template_type/rule, recovered provenance, art recipe, dims/format/mips, `asset_sha256` and PC evidence; `owned_replacements_3495249.json` pins all 50 recipes/templates/SHAs; D51 fixture summary is mapped 72 / unmapped 0. `stage` generates 35 DDS (`owned_generated_count: 35`, `converted_count: 33`, 99 baseline + 35 generated = 134 staged files, `deferred_count: 0`); `build.py` validates owned pins and does not auto-rewire owned recipes into vanilla roots. `build --dry-run --json` is now a complete offline plan: **226 specs, 374 harness steps, 0 deferred** (`ok: true`, `complete: true`, `status: "complete"`, exit 0; `source_summary` 176 vanilla / 50 owned / 72 template-mapped; `template_mapping` mapped 72 / unmapped 0). D35's 17-path allow-list, owned-prefix gates, readback and 25 known media gaps are unchanged. No `Mu_Presentation.fbmod` was produced or installed; `Mu Base`/`production.json`/packs/saves untouched.
- **Remaining P1 before export (PC):** (1) live P1 build on the PC (`stage` + `build`, expecting `complete: true`, preflight `MATCH`); (2) PC MmcHarness evidence/authoring still needed for owned replacements with no vanilla graph counterpart — `ebx-dump` readback and/or authored root-graph wiring for the 10 CBS custom sub-widgets + home playerstats, TNF/SNF quarter-and-clock (vanilla `ScoreHud_QuarterAndClock_TN`/`_SN` absent), and the CBS ticker SuperSimObserver logic/GameWidget (vanilla has no counterpart); (3) Seat-1 P2 visual acceptance. Until then P1 cannot produce an acceptance-ready `Mu_Presentation.fbmod`.
- **P2 Seat-1 acceptance is OWED** — the §6 matrix rows are unchanged and no PASS is claimed. Exact JR steps are posted in the QUESTION accompanying this result.
- **P4 config note:** `data/presentation/production.json` still records `game_build: 3491796`, `version: 1.0-b3491796` (committed mode `packs`); P4 must update `game_build` to 3495249, `version` to the built header version (`build.py` exports `--version 1.0`), plus `header_hash`, `sha256` and the acceptance fields from the actual build.

### P0 — Current-build refresh and probes (no production pack write)

1. `bash tools/mmc_harness/build.sh` on the WSL PC (record the compile receipt for `MmcHarness.exe`).
2. Run `MmcHarness.exe info` (or `tools/mod_builder/harness.py` `run(["info"])`); record `editor_version`, `game_build`, `cache_build`, `fingerprint`, `ebx_count`, `ebx_readable`. Expect **3491796** or newer; a 3487906-stamped mod is refused.
3. Run `ebx-diag` on `ScoreHudWrapper`, `ScoreHud_MH`, `ScoreHud_MN`, `GameScoreSmallBannerWidget_MH` on the current build, saving diagnostics (`--out`). Run `hud-conference-route <project> <mu/presentation/afc-hud> <16 AFC ids> --wrapper-shape-check` and record any topology change (3487906 baseline: 25 components, 86 property connections, 130 event connections).
4. Rebuild and run **Probes A/B/C** on the current build (primary + fallback variants) under isolated research packs only; record bundle-placement and cloned-font answers. They are stamped 3487906 and must not be run unchanged on 3491796.
5. If a newer build changed any owned manifest source asset, refresh the manifest/stage receipts in a follow-up offline unit (or record the blocker on the board) before P1. Record P0 evidence paths in §6.

### P1 — Live owned build (`Mu Test`/isolated pack only)

1. `python3 -m tools.presentation_builder stage` — verify staged payloads (`converted_count: 33`, `owned_generated_count: 35`, `deferred_count: 0`, 134 staged files = 99 baseline + 35 owned generated), deterministic DX10 DDS files, and `work/staging_receipt.json`; D51-mapped and owned EBX specs are `vanilla_structural` with no staged recovered bytes.
2. `python3 -m tools.presentation_builder build --dry-run --json` — as of D52 (`9c4a1e6f`) expect `226` specs, **`374` harness steps, `0` deferred**, `complete: true`, `status: "complete"`, `source_summary` 176 vanilla / 50 owned / 72 template-mapped, and CLI exit `0`.
3. `python3 -m tools.presentation_builder build --json` on the PC — only when the dry-run is complete: must complete with `complete: true`, `status: "complete"`, `deferred_step_count: 0`, post-export preflight `MATCH`; writes `mu_presentation.fbmod`, `build_receipt.json`, `qa.csv`, `ACCEPTANCE.md`. A partial live run skips deferred specs and is not acceptance-ready.
4. Verify `python3 -m tools.presentation_builder check-stamp --mod data/mod_builds/mu_presentation/mu_presentation.fbmod --json` is `MATCH`; inspect the header with `python3 -m tools.fbmod_inspect data/mod_builds/mu_presentation/mu_presentation.fbmod --json` (record game_version, fingerprint/header hash, version, SHA-256).
5. Verify `qa.csv` lists all **17** D35 original-identity overwrites as `written` (5 font RES + 12 textures), the allow-list has **17** exact lines, all 50 font `res-clone` steps carry `--register-font --in --in-sha256` with staged TTF bytes (`work/staging_receipt.json` pins their SHA-256; no `FontAssetPath` target points at a missing EBX), `build_receipt.json` shows zero deferred steps and 25 `known_media_gaps` (media cleanup pending JR's D35 question). Record receipt paths.
6. Install into `Mu Test` with MMC closed: `python3 -m tools.presentation_builder install-brief --mod data/mod_builds/mu_presentation/mu_presentation.fbmod --pack "Mu Test" --apply` (refuses unless preflight `MATCH`; never touches `Mu Base`; backs up the manager config). Record install receipt/backup.

### P2 — Seat-1 acceptance matrix (JR observes/operates Madden)

Execute the matrix in §6, using one Madden process where a row requires it, and fill the acceptance record template. Capture screenshots/clips and paths for every row; an excluded item is recorded as a **known gap**, never silently passed. Include:
1. Cold-start stability (`Mu_Presentation.fbmod` alone reaches `FRANCHISE_LANDING` and holds; two launches in `Mu Test`).
2. Same-stadium AFC → NFC → AFC (`DEN at CAR` → `CAR at NO` → `BAL at CAR`) with no reload; keep JR's Quick Play / Advanced Settings `First Choice = Receive` rule on any Quick Play control.
3. Five networks (`CBS`/`FOX`/`TNF`/`SNF`/`MNF`) plus AFC-away night precedence; record native context and resolve/record the Monday/Thursday and Week-12 holiday-precedence observations.
4. Holiday bypass (Halloween `CAR at GB`, Thanksgiving `CAR at TB`) with ordinary afternoon fallback afterward.
5. Full **and** skipped halftime for Texans at Browns (CBS) and Panthers at Saints (FOX) in one process: one appropriate intro, correct report/outro on full playback (no mixed CBS/FOX outro), correct wipe on skip, ordinary replay-in/out control. Fold in the owed v0.43 halftime diagnostic per Q6 (or note it as historical/P3-conditional).
6. Low-quality movie lookup, day/dusk and postgame rows only if Build 1 includes them; otherwise record them as known gaps.

### P3 — Research-stack halftime diagnostic disposition (conditional; not started)

Only if still needed and cheap: check whether the old research pack can be rebuilt for the current build; if yes, run the owed full-vs-skipped v0.43 test under an isolated pack and record the cause; if not practical, fold the question into P2 and record the research stack as historical evidence. Do not spend a PC slot resurrecting old research mods.

### P4 — Cut-over (JR's explicit go-ahead; production pack write)

1. Fill `data/presentation/production.json`: `mode: "static"`, `mod.file: "Mu_Presentation.fbmod"`, `mod.version` from the built header/receipt, `mod.game_build` from `MmcHarness info`, `mod.header_hash` from the build receipt if available, `mod.sha256` (the built `.fbmod` SHA-256), `mod.acceptance_report` (repo-relative path to the filled acceptance record, e.g. `docs/reference/DYNAMIC_PRESENTATION_PRODUCTION.md`), `accepted_by: "JR"`, `accepted_on` (date).
2. `python3 -m tools.presentation_builder.release check --mod data/mod_builds/mu_presentation/mu_presentation.fbmod --config data/presentation/production.json --json` — must exit `0` (`PASS`).
3. `python3 -m tools.presentation_builder.release install --mod data/mod_builds/mu_presentation/mu_presentation.fbmod --config data/presentation/production.json` — dry run; read the planned `Mu Base` changes, backup path and rollback before applying.
4. With MMC closed and JR's approval: add `--apply`. Confirm the printed backup/receipt, post the `NOTICE` that `Mu Base` changed, and inspect `Mu Base` in `manager_config.json`: `Mu_Presentation.fbmod` enabled, legacy presentation/music/scorebug/logo entries off, other entries/order preserved.
5. `python3 -m pipeline.presentation check --config data/presentation/production.json --mods-dir <manager_dir>/Mods` — must exit `0`.
6. Launch one game through `pipeline.game_launch`/the pilot (from `Mu Base` static config the launched pack will be `Mu Static <window> <tier> <ball>`), verify `ModData/<pack>/Data/mods.json` lists `Mu_Presentation.fbmod` and no legacy presentation mod, and run one real league game. Record the result.
7. Rollback path if anything regresses: §4.4 (`manager_config` backup restore, mod restore/remove, `production.json` mode `"packs"`); packs remains available at all times.

### P5 — Build 2 (conditional; not started)

Only if Q1 keeps Team Logos and/or Broadcast Music in P8-13 scope: a separate plan/units for the global logo slots (446 shared keys / 127 differing payloads) and audio (239 shared keys / 202 differing payloads, 102 primetime `sound/` conflicts) plus same-session audio verification. Not part of Build 1 and not started by this plan.

---

## 6. Seat-1 acceptance matrix and record template

**No row is filled yet; nothing below is a live acceptance claim.** Fill one row per criterion, attach captures/command output paths, and mark the overall verdict in the acceptance record. Verdicts: `PASS`, `FAIL`, `OWED` (not run/blocked), or `GAP` (excluded and documented).

| Build / fingerprint | Fixture / matchup | Requested / expected vs observed | Capture / evidence path | Verdict | Notes |
|---|---|---|---|---|---|
| `☐ TBD` (current `3491796`/newer, fingerprint) | **P0 refresh:** `MmcHarness info`, `hud-conference-route --wrapper-shape-check`, Probes A/B/C rebuild + answers | Expected: current build read, `ebx_readable`, wrapper topology and Probe A/B/C answers recorded; observed: `☐ TBD` | `☐ TBD` | `☐ TBD` | 3487906 probes must be rebuilt; record any manifest refresh or blocker |
| `☐ TBD` | **Cold-start stability (mod alone):** `Mu_Presentation.fbmod` alone in an isolated pack | Expected: reaches `FRANCHISE_LANDING` and holds >90 s; observed: `☐ TBD` | `☐ TBD` | `☐ TBD` | No reload/crash; `crashlog.txt` untouched |
| `☐ TBD` | **Cold-start stability (Mu Test):** two consecutive launches in `Mu Test` | Expected: 2 clean launches without presentation-related crash; observed: `☐ TBD` | `☐ TBD` | `☐ TBD` | Treat one isolated crash as base noise unless repeated twice in a row |
| `☐ TBD` | **Same-stadium AFC → NFC → AFC:** `DEN at CAR` → `CAR at NO` → `BAL at CAR` | Requested/expected: CBS → FOX → CBS native switching in one process, no pack change/reload; Quick Play controls keep `First Choice = Receive`. Observed: `☐ TBD` | `☐ TBD` | `☐ TBD` | Verify scorebug, watermark and fonts switch with no stale network leakage |
| `☐ TBD` | **Five networks:** `CBS`, `FOX`, `TNF`, `SNF`, `MNF` | Expected: each scorebug/watermark/opening renders its network; observed: `☐ TBD` | `☐ TBD` | `☐ TBD` | Record each fixture/save in notes |
| `☐ TBD` | **AFC-away night precedence:** AFC road team in a night slot | Expected: `TNF`/`SNF`/`MNF` wins over afternoon conference rule; observed: `☐ TBD` | `☐ TBD` | `☐ TBD` | Record native context and expected window |
| `☐ TBD` | **Monday/Thursday observation** | Expected: `Mon` → `MNF`, `Thu < 18:00` → afternoon rule, `Thu ≥ 18:00` → `TNF`; observed: `☐ TBD` | `☐ TBD` | `☐ TBD` | Record any Monday/Thursday discrepancy |
| `☐ TBD` | **Week-12 holiday-precedence observation** | Expected: record native holiday/network context and whether weekday/time predicate wins; observed: `☐ TBD` | `☐ TBD` | `☐ TBD` | Research cause remains open until captured here |
| `☐ TBD` | **Holiday bypass — Halloween:** `CAR at GB` | Expected: native Halloween theme retained; weekday/time predicates route broadcast graphics cleanly; observed: `☐ TBD` | `☐ TBD` | `☐ TBD` | Check opening, HUD, watermark |
| `☐ TBD` | **Holiday bypass — Thanksgiving + fallback:** `CAR at TB`, then an ordinary afternoon control | Expected: Thanksgiving theme retained and ordinary afternoon fallback works after; observed: `☐ TBD` | `☐ TBD` | `☐ TBD` | Fallback can be a separate afternoon control |
| `☐ TBD` | **Halftime full + skipped — Texans at Browns (CBS):** full playback in one process | Expected: one appropriate CBS intro, CBS report/outro on full playback, no mixed-network outro; observed: `☐ TBD` | `☐ TBD` | `☐ TBD` | Run with Panthers–Saints rows in one process |
| `☐ TBD` | **Halftime full + skipped — Texans at Browns (CBS):** skipped | Expected: correct CBS wipe on skip, no mixed-network outro; observed: `☐ TBD` | `☐ TBD` | `☐ TBD` | Same process as full row |
| `☐ TBD` | **Halftime full + skipped — Panthers at Saints (FOX):** full playback in one process | Expected: one appropriate FOX intro, FOX report/outro on full playback, no CBS report outro around the FOX wipe; observed: `☐ TBD` | `☐ TBD` | `☐ TBD` | Run with Texans–Browns rows in one process |
| `☐ TBD` | **Halftime full + skipped — Panthers at Saints (FOX):** skipped | Expected: correct FOX wipe on skip, no mixed-network outro; observed: `☐ TBD` | `☐ TBD` | `☐ TBD` | Same process as full row |
| `☐ TBD` | **Ordinary replay-in/out control** | Expected: ordinary replay-in and replay-out wipes match the network; observed: `☐ TBD` | `☐ TBD` | `☐ TBD` | Keep stock fallback working |
| `☐ TBD` | **Owed v0.43 halftime diagnostic** (folded per Q6) | Expected: full-vs-skipped halftime verified here where possible; old research marker run is historical unless P3 runs cheaply; observed: `☐ TBD` | `☐ TBD` | `☐ TBD` | Do not claim from old research receipts |
| `☐ TBD` | **Low-quality movie lookup** (conditional — only if Build 1 includes it) | Expected: if included, renders correct network clip; if excluded record known gap; observed: `☐ TBD` | `☐ TBD` | `☐ TBD` | Default manifest targets `_high` movie records |
| `☐ TBD` | **Day/dusk movie variants** (conditional) | Expected: if included, correct network/time variant; otherwise known gap; observed: `☐ TBD` | `☐ TBD` | `☐ TBD` | Default manifest has no day/dusk rows |
| `☐ TBD` | **Postgame flows** (conditional) | Expected: if included, correct network postgame; otherwise known gap; observed: `☐ TBD` | `☐ TBD` | `☐ TBD` | TNF halftime remains vanilla fallback unless recovered |

### Acceptance record template

Copy and fill one record after P2; link evidence files from the repo or an approved external evidence path:

```markdown
### Acceptance record — seat 1

- **Date:** ☐ TBD
- **Operator:** ☐ TBD (JR observed/operated Madden)
- **Session / board claims:** ☐ TBD
- **Build / game_build / fingerprint:** ☐ TBD (from MmcHarness info)
- **Mod:** Mu_Presentation.fbmod
- **Mod SHA-256:** ☐ TBD (from fbmod_inspect / build_receipt.json)
- **Mod version:** ☐ TBD (as built header)
- **Mod header game_version:** ☐ TBD
- **Pack used:** ☐ TBD (e.g. Mu Test or Mu Static <window> <tier> <ball>)
- **Fixture / save:** ☐ TBD
- **Requested / expected window:** ☐ TBD
- **Observed network / scorebug / watermark / font:** ☐ TBD
- **Capture / evidence path:** ☐ TBD
- **Per-row verdicts:** ☐ TBD (§6 matrix: PASS / FAIL / OWED / GAP)
- **Overall verdict:** ☐ TBD (PASS / FAIL / OWED)
- **Notes / known gaps:** ☐ TBD
- **Rollback / next action:** ☐ TBD (packs fallback or follow-up unit)
```

**Coverage statement for the record:** Build 1 covers the owned visual broadcast stack only. Team Logos and Broadcast Music/Audio are Build-2 residuals (separate plan; P8-13 remains partial/open if JR keeps them in P8-13 scope). The research stack is not layered or shipped. No live acceptance is claimed until this record and every required row are filled with evidence.

---

## 7. References

- Production config: `data/presentation/production.json`; policy/validator `pipeline/presentation.py`; pack selection `pipeline/mod_packs.py`; callers `pipeline/game_launch.py`, `pipeline/watch_save.py`.
- Owned builder: `tools/presentation_builder/` (`manifest.py`, `stage.py`, `build.py`, `preflight.py`, `release.py`, `__main__.py`), `tools/mmc_harness/README.md`, `tools/mod_builder/harness.py`.
- Plans and evidence: [`DYNAMIC_PRESENTATION_PRODUCTION_PLAN.md`](../done/DYNAMIC_PRESENTATION_PRODUCTION_PLAN.md), [`OWNED_PRESENTATION_MOD_PLAN.md`](../in_progress/OWNED_PRESENTATION_MOD_PLAN.md), [`MOD_INSTALL.md`](../MOD_INSTALL.md) §4, [`MADDEN_FAILURES.md`](MADDEN_FAILURES.md) §6, [`MOD_BUILDING.md`](MOD_BUILDING.md), [`MOD_APPLIED_ASSET_RECOVERY.md`](MOD_APPLIED_ASSET_RECOVERY.md).
