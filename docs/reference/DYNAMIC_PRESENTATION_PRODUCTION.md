# Dynamic Presentation Production Runbook (P8-13)

**Status:** offline production integration is merged; **no live PC acceptance has run and no acceptance row is PASS yet.** The committed production mode stays `"packs"` until the Seat-1 acceptance matrix in §6 is filled and JR flips `data/presentation/production.json` to `"static"` in PC track P4. This document is the production runbook and the acceptance record template. Plan: [`DYNAMIC_PRESENTATION_PRODUCTION_PLAN.md`](../in_progress/DYNAMIC_PRESENTATION_PRODUCTION_PLAN.md); owned builder plan: [`OWNED_PRESENTATION_MOD_PLAN.md`](../in_progress/OWNED_PRESENTATION_MOD_PLAN.md); research history: [`DYNAMIC_PRESENTATION_HANDOFF.md`](../in_progress/DYNAMIC_PRESENTATION_HANDOFF.md) and [`DYNAMIC_PRESENTATION_RESEARCH.md`](../in_progress/DYNAMIC_PRESENTATION_RESEARCH.md).

**Scope of Build 1 (covered by this runbook):** the owned visual broadcast stack in `Mu_Presentation.fbmod` — 5-network scorebugs (`CBS`, `FOX`, `TNF`, `SNF`, `MNF`), the 5-link font chain, watermarks, quarter cards, banners, and high-quality matchup/replay/halftime movies plus the merged `prg_sizzle_flow_p` pregame flow.

**Out of Build 1 (residuals):**
- **Team Logos** (`CBS/FOX NFL Team Logos`, 446 shared keys / 127 differing payloads) and **Broadcast Music / Audio** (239 shared keys / 202 differing payloads, 102 primetime `sound/` conflicts; same-session audio switching unverified) are deferred to a separate **Build 2** plan, not started (Q1).
- The three research mods are **not** the production path; they cannot be layered (121 of 126 shared names conflict, 0 shared visual textures are safe to layer). Research evidence is reference/historical (Q2, Q6).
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
- `validate_base_entries(entries, config, mods_dir=None)` returns `[]` in `packs` mode. In `static` mode it requires `(mod.file, True)` in the base pack, **no enabled entry matching any legacy broadcast group** (`PRESENTATION`, `MUSIC`, `SCOREBUG`, `LOGOS` in `pipeline/mod_packs.py`), and — when `mods_dir` is supplied — the mod file resolving under that Mods tree (`Mods/Madden27/<file>` first) with SHA-256 matching `mod.sha256` (case-insensitive).

### 1.2 CLI and exit codes

```bash
python3 -m pipeline.presentation show [--config PATH]
python3 -m pipeline.presentation check [--config PATH] [--mods-dir DIR]
```

- `show` prints the active config JSON. Exit `0`; `2` on config error.
- `check` prints a JSON report (`mode`, `config_path`, `config_errors`, `mmc_config`, `base_pack_errors`, `validation_errors`, `expected_pack_names`, `ok`). It checks the config and the live MMC `manager_config.json` `Mu Base` pack read through `pipeline/mod_packs.py`; `--mods-dir` adds the mod-file existence/SHA check. Exit `0` when `ok`; `2` on any config error; `1` on any other failed check (missing MMC config, missing `Mu Base`, base-pack validation error). In `packs` mode it performs no base-entry validation.

### 1.3 Static mode in `pipeline/mod_packs.py`

- `Choice(mode=...)` accepts `"packs"` (default, preserves every existing caller/test) or `"static"`. `pack_name` is:
  - `packs`: `Mu <window> <tier> <ball>` (unchanged);
  - `static`: `Mu Static <window> <tier> <ball>` — a fresh namespace so MMC cannot reuse a stale applied `ModData/<pack>` tree under an old name.
  - `<tier>` is `Full` or `Tier1..Tier4`; `<ball>` is `BCA` or `Mudded`.
- `choose(g, mode="packs")` passes the mode through.
- `switched(name, choice)`: when `choice.mode == "static"`, any name matching `PRESENTATION`, `MUSIC`, `SCOREBUG` or `LOGOS` returns `False` (switched **off** in every generated pack). `CROWD`, `BALL_BCA`, `BALL_MUDDED` and all unmatched entries keep today's pack-mode behavior. `Mu_Presentation.fbmod` is unmatched, so its enabled state in `Mu Base` is preserved.
- `build_pack(base_entries, choice)` remains the single pack builder.
- `mod_packs plan`/`write` load `presentation.active_mode()`: `plan` prints the mode and expected window; `write` validates static base entries (without `mods_dir`) before writing. Config errors exit via `SystemExit("presentation: …")`; `write` still refuses while `MMCModManager.exe` is open.

### 1.4 Caller wiring (`pipeline/game_launch.py`, `pipeline/watch_save.py`)

- **`game_launch`:** loads `presentation.active_mode()` / `load_config()` (an invalid config refuses with `presentation: …`), builds `choose(g, mode=mode)`, and in static mode checks the built entries with `validate_base_entries(..., mods_dir=<manager_dir>/Mods)` before any write/launch (dry-run included). The result carries `presentation: {"mode": ..., "expected_window": ..., "mod": <mod.file in static mode else null>}`; refusals after config load carry the same metadata (early refusals carry `None`).
- **`watch_save.prepare_next_week_mod_pack`:** loads the same mode/config once; a config error logs a skip and writes nothing. In static mode the plan log line is `<pack> | Presentation: static <file> (native expected <window>), Music: static/owned, Crowd: <tier> (score: <score>), Ball: <ball>`; packs-mode logging is unchanged. Static base validation runs once before writing any pack (`mods_dir=<manager_dir>/Mods`); on errors it logs a skip and writes nothing. Packs use the mode-bearing `Choice` (`Mu Static …` in static mode).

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

**Artifact:** `Mu_Presentation.fbmod` built offline by `tools/presentation_builder/` (MMC Frosty libraries through `MmcHarness.exe`; no third-party decryptor). Config default records build `3491796`, version `1.0-b3491796`. The current live game is build **3491796** (2026-12-08 update from 3487916); older probes/models are stamped **3487906** and a 3487906-stamped mod is refused on 3491796 — the P0 refresh risk in §5.

> **Version note (as merged):** `tools/presentation_builder/build.py` currently passes `--version 1.0` (`MOD_VERSION = "1.0"`) to `export-mod`, while `production.json`'s default `mod.version` is `1.0-b3491796`. Before P4, record the built header version from `fbmod_inspect`/`build_receipt.json` in `production.json` (the release gate checks SHA-256, config fields and preflight, not the version string).

### 3.1 Default manifest and step completeness

The default Build-1 manifest is **275 specs**; `build --dry-run --json` plans **433 harness steps** with **zero deferred steps** (`complete: true`, `status: "complete"`). No `manual_or_deferred_step` remains. Step counts: `ebx-clone` 116, `import-texture` 58, `texture-clone` 57, `ebx-set` 53, `import-cas` 48, `res-clone` 45, `ebx-rewire` 40, `ebx-dump` 8, `import-res` 6, `hud-conference-route` 1, `export-mod` 1.

Verb mapping for the previously deferred specs and font payloads:

- `flow_res` (`shared.prg_sizzle_flow_p`) → **`import-res`** (`--res-type 0xE113D4B1` = 3776173233, `res_rid` `e278ecd629eae539`, zero metadata, staged raw `IBX1` payload `merged_primetime_candidate.bin`, 17,948 B, SHA-256 `161d7c03b1bed52b9409428452e0b235fea6d183d8420834f58bd94a71905e8d`).
- 5 original-identity CBS `hud_selective` Font RES rows (`content/ui/fonts/cbs*_cbs`) → **`import-res`** (`--res-type 0x063994C5` = 104436933) from the staged **TTF bytes** in `work/staged/<network>/font_ttf/`; the manifest and staging receipt pin each payload's SHA-256. (45 other cloned font rows use `res-clone`.)
- 24 raw movie `ebx_edit` specs → **`import-cas --kind ebx`**, 24 `movie_chunk` specs → **`import-cas --kind chunk`** (`<owner>#chunk:<guid>` / `--chunk-guid`), each with a staged `.casrecord` file.

`import-res`/`import-cas` are MmcHarness write verbs implemented in `tools/mmc_harness/MmcHarness.cs` (documented in `tools/mmc_harness/README.md`), wired through `tools/mod_builder/harness.py` path/option conversion. They read back before save and never decrypt third-party payloads.

### 3.2 `.casrecord` format survey (summary)

A `.casrecord` is plain block-compressed record bytes: concatenated **8-byte big-endian block headers** (`u32 decompressed_size & 0x00FFFFFF`, `u16 code` whose codec is bits 15..8 masked `0x7F` with the compressed-size high nibble in bits 3..0, `u16` compressed-size low 16 bits) followed by each body; decoded bodies concatenate to the logical payload. `MmcHarness.CasRecord.Decode` bounds-checks headers/bodies and supports stored (`0x00`), zlib (`0x02`) and Oodle (`0x11`/`0x15`/`0x19`) blocks; Oodle decompression uses the game's own `oo2core_9_win64.dll` (block decompression, not decryption). Unsupported codecs fail explicitly rather than writing raw bytes.

The 48 retained `r5/primetime_pregame/{mnf,snf,tnf}_media_cas/*.casrecord` files split cleanly into **25 single-Oodle-block RIFF EBX** records (decoded 534–662 B) and **23 stored-block WebM/EBML chunk** records (blocks up to 65,536 B; payload starts `1A 45 DF A3`). The manifest's 24 `ebx_edit` + 24 `movie_chunk` specs reference these records (some specs share a record). Committed fixtures under `tests/fixtures/dynamic_presentation/` (`merged_primetime_candidate.bin`, `mnf.bin`, `snf.bin`, `tnf.bin`) are raw `IBX1` payloads, not CAS records.

### 3.3 D35 write allow-list

Every write-capable harness verb may write only under `mu/presentation/` or `mu/research/`, **or** to an exact path in a generated D35 enumerated allow-list (`--allow-original-file PATH`). The build writes `data/mod_builds/mu_presentation/work/original_identity_allow_list.txt` with **42 exact paths** — D35's **17** original-identity overwrites (5 Font RES + 12 CBS textures, recorded in `qa.csv`) plus **25** distinct in-place media owner paths (flow RES, 24 movie EBX/chunk owners). One path per line, sorted, comments allowed; **no wildcards, no prefix rule**; wildcards, leading `/`, empty segments and `.`/`..` are refused before execution. `qa.csv` columns: `spec,kind,file,original_path,status` (`written` or `deferred`); the build receipt also records `original_identity_overwrites` and `in_place_media_overwrites`.

### 3.4 Build commands and receipts

```bash
python3 -m tools.presentation_builder manifest [--out PATH] [--assets-root DIR] [--json]
python3 -m tools.presentation_builder stage [--manifest PATH] [--work-dir DIR] [--assets-root DIR] [--json]
python3 -m tools.presentation_builder build --dry-run --json
python3 -m tools.presentation_builder build [--json]
python3 -m tools.presentation_builder check-stamp --mod data/mod_builds/mu_presentation/mu_presentation.fbmod [--json]
python3 -m tools.presentation_builder install-brief [--mod PATH] [--pack "Mu Test"] [--apply] [--json]
```

- **`stage`** verifies pinned SHA-256s (or `swap_override`s) and copies payloads into `data/mod_builds/mu_presentation/work/staged/`, writing `work/staging_receipt.json` (`total_specs`, `staged_files`, `baseline_count`, `override_count`, `structural_count`, per-entry `staged_path`, `sha256`, `bytes`, and `font_family`/`sfnt_embedded_family` for TTFs).
- **`build --dry-run --json`** must report `manifest_count: 275`, `step_count: 433`, `harness_step_count: 433`, `deferred_step_count: 0`, `deferred_spec_kinds: {}`, `complete: true`, `status: "complete"`, `original_identity_overwrites` length 17, `in_place_media_overwrites` length 25; it writes nothing and exits `0` (`2` if partial).
- **`build`** runs `MmcHarness info` (must report `ebx_readable: true` unless `--skip-preflight` for offline debugging only), stages, writes the allow-list, runs all 433 steps against a fresh `mu_presentation.fbproject`, exports via `export-mod`, verifies the exported header through `fbmod_inspect` and requires post-export preflight **`MATCH`**. It writes `mu_presentation.fbmod`, `build_receipt.json`, `ACCEPTANCE.md`, `qa.csv`, `work/original_identity_allow_list.txt` and `work/staging_receipt.json`. Any deferred step makes the build `partial`/`ok: false`; a harness refusal writes a refusal receipt and exits `2`.
- **`check-stamp`** delegates to `tools/presentation_builder/preflight.py`: verdicts `MATCH` (0), `NO_GAME_DATA` (1), `STALE_MOD` (2), `CACHE_STALE` (2), `WRITER_BLOCKED` (3), checking header `game_version`/header hash against `MmcHarness info` (`game_build`, `cache_build`, fingerprint, `ebx_readable`) and optional Windows install markers (`Madden27.exe` mtime, `EADesktop*.log` installed version).
- **`install-brief`** always refuses `--pack "Mu Base"`; dry run prints the preflight command, the `Mu Test` install command and acceptance brief. `--apply` requires preflight `MATCH`, then installs into `Mu Test` (the first install target) through `tools.mod_builder.install` with MMC closed.

**Live PC build is still owed.** The repo currently has no built `data/mod_builds/mu_presentation/mu_presentation.fbmod` (the directory is created by the build in PC track P1); the offline plan is complete but an actual encrypted `.fbmod` export, readback, preflight and in-game run must happen on JR's PC under P0/P1.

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

Exit codes (both subcommands): **0** all gates pass / applied; **1** gate refusal (missing mod, SHA mismatch, preflight not `MATCH`, MMC running, unsafe target, missing `Mu Base`/manager config, etc.); **2** presentation config invalid/missing or fails static validation (including missing acceptance report or `accepted_by != "JR"`).

### 4.2 Gates (read-only `check`)

1. Config loads and validates; `mode == "static"`; acceptance report exists repo-relatively; `accepted_by == "JR"`; `accepted_on` present; `mod.file` is a safe `Mu_*.fbmod` basename (no path separators/traversal, longer than bare prefix/suffix).
2. Built mod file exists and its SHA-256 matches `mod.sha256`.
3. `preflight.check_stamp(mod)` returns **`MATCH`**.
4. `MMCModManager.exe` is not running.
5. Live `manager_config.json` is readable and has `Mu Base`; planned `Mu Base` entries (via `plan_pack_entries`/`plan_pack_changes`) keep every other entry and order, enable the configured `mod.file` in place (or append it enabled), and turn off any other legacy `PRESENTATION`/`MUSIC`/`SCOREBUG`/`LOGOS` entry. `validate_base_entries` on those planned entries must be clean.

`check` prints a text report (or `--json`); `install` is a **dry run by default** and prints the target/planned `Mu Base` changes, backup path patterns, receipt path, verification commands, inspect notes, notice text and rollback instructions, changing nothing. `--apply` refuses before any write if any gate fails, if the destination exists as a symlink/non-file, or if `Mods/Madden27` is missing.

### 4.3 What `--apply` writes

Only after all gates pass and JR has given the explicit acceptance word, with `MMCModManager.exe` closed:

1. Backs up `manager_config.json` as `manager_config.backup-<YYYYMMDD-HHMMSS>-before-mu-base.json`.
2. If `Mods/Madden27/<mod.file>` already exists, backs it up beside itself as `<mod-stem>.backup-<timestamp>-before-mu-base.fbmod`.
3. Copies the built `.fbmod` to `Mods/Madden27/<mod.file>` (default `Mu_Presentation.fbmod`).
4. Writes `Mu Base` with the planned entries and selects it (`Options.SelectedPack = "Mu Base"`); all other entries and order are preserved.
5. Writes the validated config back with `"mode": "static"` (all accepted fields must already be filled before `check`/`install`).
6. Writes `data/mod_builds/mu_presentation/release_receipt.json` (override with `--receipt PATH`) with backup paths, target path, mod SHA-256, version, game build, header hash, acceptance report, `accepted_by`/`accepted_on`, config path/manager config, `pack_changes` (entries before/after), `preflight_verdict`, `qa_csv` evidence (read from a sibling `build_receipt.json`/`qa.csv`), `notice_text`, verification commands, inspect notes and rollback instructions.

Receipt/inspect notice text: `NOTICE: pack 'Mu Base' changed: added/replaced Mu_Presentation.fbmod (version …, receipt …); notify JR on the board that Mu Base changed.` Post it on the board after applying. Post-install verification commands printed by the gate are `python3 -m pipeline.presentation check --config <cfg> --mods-dir <manager>/Mods` and `release check --mod <mod> --config <cfg>`.

> **Cut-over ordering note:** filling `production.json` with `mode: "static"` while `Mu Base` does not yet have `Mu_Presentation.fbmod` makes `pipeline.game_launch`/`watch_save` refuse static-mode base validation (`presentation: base pack has no 'Mu_Presentation.fbmod' entry…`). Do the P4 sequence in one JR-approved window (fill config → `release check` → `install` dry run → `install --apply`), or return the config to `"packs"` if stopping before `--apply`.

### 4.4 Rollback

Rollback is documented and tested as an instruction; the packs fallback is always available:

1. Restore the backed-up `manager_config.json`: `cp manager_config.backup-<timestamp>-before-mu-base.json manager_config.json`.
2. Restore the replaced mod backup if one exists (`cp <mod-backup> Mods/Madden27/<mod-file>`), otherwise remove the added `Mods/Madden27/Mu_Presentation.fbmod`.
3. Set `data/presentation/production.json` back to `"mode": "packs"` (restore the committed packs config or edit the mode).
4. Optionally clear stale `ModData/Mu Static …` trees only with JR's explicit PC approval; launch again from the packs path.

`packs` mode returns `pipeline/mod_packs.py` to its original `Mu <window> <tier> <ball>` pack names and legacy broadcast group switching; crowd/ball behavior is unchanged in both modes.

---

## 5. PC track runbook (P0 → P5, each with JR's approval)

**No PC work is done by the offline U6 session.** Every PC step needs **JR's explicit approval** and a fresh session posting `CLAIM · Madden PC (Seat 1)` on the board before touching the PC. Researcher/P0 work must use **`Mu Test`** (or an isolated research pack) first; **`Mu Base` is only for the P4 release gate after JR's explicit acceptance** and a filled static config. Never write `Mu Base` with the generic installer.

### P0 — Current-build refresh and probes (no production pack write)

1. `bash tools/mmc_harness/build.sh` on the WSL PC (record the compile receipt for `MmcHarness.exe`).
2. Run `MmcHarness.exe info` (or `tools/mod_builder/harness.py` `run(["info"])`); record `editor_version`, `game_build`, `cache_build`, `fingerprint`, `ebx_count`, `ebx_readable`. Expect **3491796** or newer; a 3487906-stamped mod is refused.
3. Run `ebx-diag` on `ScoreHudWrapper`, `ScoreHud_MH`, `ScoreHud_MN`, `GameScoreSmallBannerWidget_MH` on the current build, saving diagnostics (`--out`). Run `hud-conference-route <project> <mu/presentation/afc-hud> <16 AFC ids> --wrapper-shape-check` and record any topology change (3487906 baseline: 25 components, 86 property connections, 130 event connections).
4. Rebuild and run **Probes A/B/C** on the current build (primary + fallback variants) under isolated research packs only; record bundle-placement and cloned-font answers. They are stamped 3487906 and must not be run unchanged on 3491796.
5. If a newer build changed any owned manifest source asset, refresh the manifest/stage receipts in a follow-up offline unit (or record the blocker on the board) before P1. Record P0 evidence paths in §6.

### P1 — Live owned build (`Mu Test`/isolated pack only)

1. `python3 -m tools.presentation_builder stage` — verify staged TTF/flow payloads and inspect `work/staging_receipt.json`.
2. `python3 -m tools.presentation_builder build --dry-run --json` — confirm `275` specs, `433` harness steps, `deferred_step_count: 0`, `complete: true`.
3. `python3 -m tools.presentation_builder build --json` on the PC — must complete with `complete: true`, `status: "complete"`, `deferred_step_count: 0`, post-export preflight `MATCH`; writes `mu_presentation.fbmod`, `build_receipt.json`, `qa.csv`, `ACCEPTANCE.md`.
4. Verify `python3 -m tools.presentation_builder check-stamp --mod data/mod_builds/mu_presentation/mu_presentation.fbmod --json` is `MATCH`; inspect the header with `python3 -m tools.fbmod_inspect data/mod_builds/mu_presentation/mu_presentation.fbmod --json` (record game_version, fingerprint/header hash, version, SHA-256).
5. Verify `qa.csv` lists all **17** D35 original-identity overwrites as `written` (5 font RES + 12 textures), the allow-list has **42** exact lines, `work/staging_receipt.json` carries the five staged TTF proofs, and `build_receipt.json` shows zero deferred steps. Record receipt paths.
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
- Plans and evidence: [`DYNAMIC_PRESENTATION_PRODUCTION_PLAN.md`](../in_progress/DYNAMIC_PRESENTATION_PRODUCTION_PLAN.md), [`OWNED_PRESENTATION_MOD_PLAN.md`](../in_progress/OWNED_PRESENTATION_MOD_PLAN.md), [`MOD_INSTALL.md`](../MOD_INSTALL.md) §4, [`MADDEN_FAILURES.md`](MADDEN_FAILURES.md) §6, [`MOD_BUILDING.md`](MOD_BUILDING.md), [`MOD_APPLIED_ASSET_RECOVERY.md`](MOD_APPLIED_ASSET_RECOVERY.md).
