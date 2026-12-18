# Madden Update Watcher + Mod/SDK Maintenance Agent

**Plan status:** designed and implemented offline-first as `tools/mod_update_watch/` (HANDOFF M-5392, session `mod-update-watcher`, `deepseek-v4.1-flash`), then hardened at `cca4152a` by `fix-mod-watcher` (`deepseek-v4.1-flash`) after audit M-5417/M-5470: PC-busy checks now gate every live probe/post, invalid receipts never act as authority, swap writes re-verify replacement bytes and reject unsafe ModData targets, target coverage is per-kind explicit, failed audits never report ready, and the vanilla precheck compares the prior unmodified vanilla export. Audit M-5470 is CLOSED scoped offline at `cca4152a` (audit-codex-5 M-5643; no live authorization), but the later M-5542 review (M-5567) closed only findings 2–4 and 6 and left HIGH 1 (missing/unavailable coord clearance could still reach a mocked probe), HIGH 5 (filtered `find` marked out-of-scope targets BROKEN), MED 7 (negative build value accepted as authority), and MED 8 (same-prefix ops borrowed the first vanilla export) open. Those four are now fixed offline by `fix-watcher-m5542` (`deepseek-v4.1-flash`, 2026-12-17; 33/33 tests pass, five new regressions): the live probe requires an explicit available free coord clearance and every missing/unavailable snapshot fails closed with zero probe/send/report/state writes, a filtered find checks only in-scope glob targets and leaves out-of-scope targets unchecked (listing coverage incomplete), build ids must be positive integers (no `-1`/zero/signed values), and each legacy-replace op must resolve its own distinct vanilla baseline (a second same-prefix op blocks the plan with `commands: []`). Build 3495249 is recorded in `known_builds.json` from board-measured MmcHarness facts (no live probe and no `state.json` baseline invented). Audit recheck of M-5542 is pending, so live use stays **HOLD LIVE USE**. No live PC work, no Madden/MMC/pilot launch, no network or paid API was used. The live scheduler/PC hooks stay behind explicit opt-in and JR approval; Q1–Q4 remain open JR decisions (updated by `fix-watcher-m5542`, `deepseek-v4.1-flash`, 2026-12-17).
**Why:** Madden 27 patches re-issue legacy collector chunk GUIDs and break rebuilt mods at apply time; the recovery was done by hand three times before this plan (`2026-11-18`, `2026-11-24`, `2026-12-08`) and again on `2026-12-17` (HANDOFF M-5390, in progress by `new-build-recovery-dec17`). JR's request: *"something that should also be worked on the side or while the franchise is running, is a mod updater / watcher agent that checks for madden updates, if sure, makes sure the sdk and mods are all updated so we dont have to keep dealing with this."*

## 1. Survey: what the prior recoveries measured

Sources: `docs/reference/MOD_BUILDING.md` §8, `docs/MOD_INSTALL.md` §4, `docs/reference/MADDEN_FAILURES.md` §6, `docs/in_progress/OWNED_PRESENTATION_MOD_PLAN.md` §2.4 (`CACHE_STALE`), `tools/presentation_builder/preflight.py`, `tools/mod_builder/` (`asset_index.py`, `harness.py`, `install.py`), `tools/mmc_harness/README.md`, `tools/madden_pilot/jobs.py` (`task_launch_command`, `applied_mods`), and `docs/in_progress/PRE_CANONICAL_WORK.md` §1a.

- **Authoritative build identity is `MmcHarness info`:** `game_build` (file-system head), `cache_build`, the 20-byte layout `fingerprint`, `ebx_readable`, `ebx_count`, `editor_version`. `MmcHarness.exe` processes a patch on its first call (3–4 min measured, then ~13 s), so it is the only exact build read.
- **Local markers are hints, not proof:**
  - `Madden27.exe` mtime moved on `2026-11-19` while the build stayed `3487906` (EA's anti-cheat launcher touches it). A bare mtime move must be `TOUCH_ONLY`.
  - EA's `game_installed_version` (`v-1.0.141.28472`) stayed the same across `3487906 → 3487916`; it can miss an update and must not be trusted alone.
  - `Game build number` is not the EA version; `MmcHarness info` `head=` is what separates two patches.
  - A pre-update MMC `madden27.cache` can hide a patch for one apply; `cache_build != game_build` is `CACHE_STALE` (`preflight.py`).
- **What a patch breaks:**
  - Legacy-file mods (`legacy-replace`, merged collector chunks) carry a `ChunkFileCollector` GUID keyed by the build. `2026-11-18` moved `Gamemode_Common`, `Presentation_Common`, `uipreload_blackbox`; `2026-12-08` moved `Presentation_Common` (`68cd7d82…` → `955b4f17-2cdb-6e10-b0d3-56ff65ebdf41`) while vanilla `corenode.ast` stayed byte-identical (`54,255` B, sha256 `4cf0a1c6…48de1`). A plain rebuild under a new slug fixes vanilla-identical legacy mods; a changed vanilla file needs re-authoring.
  - Non-legacy asset targets can disappear (`NO Bootflow Video` lost `madden_bootflow_cameo06`) — found offline with `find "*" --kind ebx|res|chunk --limit 5000000` listings compared with non-added records.
  - A mod can still apply and crash/hang the game; only live launch finds that.
  - Face packs (`Mu_Buf12*`) had an apply NRE on `3487906` and stale `ModData\<pack>` can cause an apply NRE; stale `ModData` was cleared before verified launches on `12-08`.
- **What needs JR/a person:** MMC's **Update Profile SDK** window (launch Madden once vanilla via EA Desktop, then click Next; `TMPProfiles/MADDEN27SDK.dll` appears and MMC cache rebuilds), UAC/elevated symlink step (JR's elevated Task Scheduler tasks are the click-free route; `Register-ScheduledTask`/`Set-ScheduledTask` refuse unelevated), third-party mod replacement/disable decisions, and live acceptance of the rebuilt pack.
- **Coordination plane:** `mu_coord` leases hold PC work (`Madden PC`, `pc:pc1`, kinds `madden_launch`/`harness`; live DB `data/coord/mu_coord.db`). Only one PC session at a time; `pipeline.watch_save` must not overlap sims/PC work.
- **Existing reusable tools:** `MmcHarness info` via `tools/mod_builder/harness.py`; `tools/fbmod_inspect.parse_fbmod` (headers only, never decrypts); `tools/mod_builder` recipes/build/check/install; `pipeline/mod_packs` (`manager_config.json` pack format `<file>:True|…` lowest→highest priority, `-launch <pack>` overwrites `SelectedPack`, `ModData/<pack>/Data/mods.json` is the applied receipt); `tools/presentation_builder/preflight.read_ea_installed_version`; `pipeline/notify.notify` for ntfy; `tools/agent_board_post` for board messages.

## 2. Design

### 2.1 Detection signals and false-positive control

`tools/mod_update_watch/signals.py`:

| Signal | Source | Authority |
|---|---|---|
| `game_build`, `cache_build`, `fingerprint`, `ebx_readable`, `ebx_count` | injected `MmcHarness info` JSON (`--info-json` or opt-in `--probe-harness`) | **authoritative** |
| `Madden27.exe` size/mtime (optional sha256) | local stat (default path or fixture dir) | hint only; mtime alone = `TOUCH_ONLY` |
| `game_installed_version` | newest `EADesktop*.log` (`preflight.read_ea_installed_version`) | hint only |
| MMC SDK/cache/TmpProfiles/crashlog metadata | `Profiles/MADDEN27SDK.dll`, `Caches/madden27.cache` header (magic/version/build/20-byte fingerprint), `TmpProfiles/MADDEN27SDK.dll`, `crashlog.txt` tail refusal check | hint (`crashlog` refusal is an early warning) |
| `manager_config.json` size/sha256 | local file hash | hint (config drift vs game update) |

Classification (`classify(signals, baseline)`):

- **`NO_BASELINE`** — no state baseline: ask for `init --info-json`.
- **`UPDATE_CONFIRMED`** — harness `game_build` differs from baseline (reasons include cache stale/fingerprint move).
- **`WRITER_BLOCKED`** — harness `ebx_readable` not true; cache/SDK refresh or JR SDK update needed.
- **`CACHE_STALE`** — harness `cache_build != game_build`.
- **`LAYOUT_FINGERPRINT_CHANGED`** — same build but 20-byte layout fingerprint moved.
- **`UPDATE_HINT`** — only local hints moved (exe size, EA version, SDK/cache, config, crashlog refusal) with no harness receipt; never triggers rebuild/swap, only asks for a harness refresh when the PC is free.
- **`TOUCH_ONLY`** — only `Madden27.exe` mtime moved with unchanged size and no other marker; ignored (also `TOUCH_ONLY` when harness confirms the same build).
- **`UNCHANGED`** — harness build matches; local hints ignored/report-only.

Baseline moves only through `init` or `accept-baseline` (explicit, after recovery); a tick never overwrites it. State schema: `baseline` (builds, fingerprint, exe/MMC/config fingerprints, `recorded_at`, `source`), `last_tick`, `last_swap`, capped `history` events; default `data/mod_update_watch/state.json` (atomic temp+replace; `data/mod_update_watch/state.example.json` documents the shape).

### 2.2 Cadence and scheduling while the franchise runs

Two levels, both safe beside a running franchise and neither touching saves/DBs:

1. **Cheap local poll (no PC process, default):** stat/read-only `Madden27.exe`, EA log tail, SDK/cache headers, `manager_config.json` hash. Can run every few minutes (or once per hour via a Windows scheduled task / tmux loop / orchestrator tick). It only classifies; it never launches anything.
2. **Harness confirmation (PC, gated):** only when local hints say `UPDATE_HINT`/`CACHE_STALE`, or a periodic daily check, and **only after the PC-busy check is clear**: run `MmcHarness info` with a long timeout (first call after a patch 3–5 min), or prefer an already-produced `--info-json` receipt from a PC session. `tick` checks PC-busy **before** any opt-in `--probe-harness` call (a missing baseline never probes; injected receipts stay offline; the live probe requires an explicit available free coord clearance — a missing source or any unavailable snapshot fails closed and returns `DEFERRED_PC_BUSY` with zero probe calls, sends, report writes and state writes; `check-pc` uses the same fail-closed check). A probe timeout is reported as `cache processing` with its reason retained, not authority. This is the only step that touches Windows interop; the watcher never launches Madden, MMC or the pilot.

Cadence rules:

- While any coordination lease holds the PC (`Madden PC`, `pc:pc1`, `madden_launch`, `harness` held by another label) or a process in `{Madden27.exe, MMCModManager.exe, MmcHarness.exe, pipeline.watch_save, madden_pilot}` runs: **defer** (`DEFERRED_PC_BUSY` with reasons), do not run harness, do not audit live, do not notify loudly. Re-check on the next tick.
- If no coordination source is supplied or its snapshot is unavailable (missing/unreadable DB, or `available: false`), fail closed (busy) rather than guess; `check_pc_busy` sets `coord_available: false`, `busy: true` and a `fail closed` reason for every such snapshot. The busy gate runs before the live probe and before any hint notice is posted (busy/deferred ticks are deferred with zero sends and zero report/state writes).
- A live hook that does need the PC takes a short `mu_coord` lease (`python3 -m tools.mu_coord claim --resource pc:pc1 --kind harness --purpose "mod-update-watch info" --ttl 600`) owned by the watcher label, and releases it; the read-only checker here ignores its own label's lease.
- At most one harness call per tick; first-call-after-patch timeouts are reported as `cache processing` (reason retained) and are never treated as authority. Receipts are validated: `ok=false`, a missing/non-integer/non-positive `game_build` (including `-1`, `0` and signed strings), or invalid field types are `INVALID_RECEIPT` and never promote a baseline; `init`, `accept-baseline`, `audit` and `plan-rebuild` reject them explicitly while an explicit local-only baseline still needs `--allow-local`.
- Scheduling options (JR picks one): (a) manual/cron master loop on PC-1 `python3 -m tools.mod_update_watch tick --coord-db data/coord/mu_coord.db --save-state` every N minutes; (b) a Windows Task Scheduler task at low privilege for the local poll (no elevation needed for stat reads; **JR must create/edit** any elevated task); (c) an orchestrator automation prompt that runs `tick --json` and acts on `UPDATE_CONFIRMED_READY`. The watcher itself never registers/edits a scheduled task (needs elevation: `Set-ScheduledTask` returns `0x80070005` unelevated per MADDEN_FAILURES §6.3).
- The canonical franchise runs from `CAREER-MU*` through `pipeline.watch_save`; the watcher never opens saves, never writes Postgres, and defers whenever `pipeline.watch_save` is among the passed processes.

### 2.3 Safe automation vs JR steps

| Automate offline (implemented, dry-run default) | Needs JR / PC hand or explicit approval |
|---|---|
| Classify build/fingerprint/cache/SDK signals; `TOUCH_ONLY` ignore | Launch Madden once vanilla via EA Desktop and click **Next** in MMC's **Update Profile SDK** window (U1) |
| Record state/history/telemetry (atomic JSON) | Allow `MmcHarness info` live probe on PC (`--probe-harness`) if no session provides `--info-json` |
| Offline pack audit across config packs (headers, legacy collectors, targets) | Decide third-party mods: replace, disable, or test live |
| Plan rebuilds under new slugs + vanilla pre-check + build/check command list | Run `tools.mod_builder build/check` on the PC/harness and accept built `.fbmod` |
| Plan in-place pack swap with backup path, order/flag preservation, invariant check, fingerprints | Apply swap on PC (`--apply`, MMC closed); clear only verified stale `ModData/<pack>` (`--clear-moddata --moddata-dir`) |
| Rollback record + restore from backup | Live launch verification through JR's elevated Task Scheduler task (`\Mu Madden Launch <pack>`); confirm `ModData/<pack>/Data/mods.json`, `crashlog.txt` untouched, `FRANCHISE_LANDING` |
| Compose board QUESTION + ntfy preview (gated send through `agent_board_post` / `pipeline.notify`) | Approve recovery and new baseline (`accept-baseline`); approve any pack/config change |
| Fail closed / defer on PC-busy leases/processes | Create/edit scheduled tasks; UAC/elevated steps |

### 2.4 Mod compatibility audit (`tools/mod_update_watch/compat.py`)

- Reads `Games.Madden27.Packs` from `manager_config.json` (same `name:True|name:False` lowest→highest format as `pipeline/mod_packs.py`), dedupes enabled mods across packs, resolves files under `mods_dir` (`Mods/Madden27/` preferred over root, mirroring `pipeline/mod_packs.pack_fingerprint`).
- Parses each header with `tools/fbmod_inspect.parse_fbmod`; never decrypts payloads.
- Listings normalize the real `MmcHarness find` output (`matches` records carrying `name`/`kind`, `pattern`, `truncated`/`count`) and keep coverage **per kind**: an explicit mapping key with a list (even empty) is complete coverage for that kind; an unfiltered find (`pattern` `*`/`**`/empty/absent) covers only returned kinds and nothing when truncated; a **filtered find** (e.g. `pattern: "a*"`) never claims whole-kind coverage (`listing_coverage` is `incomplete`): only targets matching that glob are checked as in-scope evidence (and only when the filtered result is complete), and every out-of-scope target stays unchecked, never `BROKEN` (`target_presence` `PARTIAL` when some targets were checked, `UNCHECKED` when none were); a read-only SQLite `asset_index` covers only kinds actually present in its rows (`asset_index` never emits chunks, so chunk targets are `absent`/unchecked rather than falsely missing from an initialized empty list). Reports carry `listing_coverage` per kind and `target_presence` `CHECKED`/`PARTIAL`/`UNCHECKED`; unavailable, truncated or filtered kinds make zero missing claims outside their scope.
- Issues and verdicts:
  - `STALE_BUILD` (`game_version` != target build) → `STALE_UNVERIFIED` unless a stronger issue.
  - `LEGACY_REBUILD_REQUIRED` (legacy-file mod built for another build with no expected collector map) → `REBUILD_REQUIRED`.
  - `LEGACY_COLLECTOR_STALE` (collector chunk GUID != expected new-build GUID from `--expected-collectors` or `data/mod_update_watch/known_builds.json`) → `BROKEN`.
  - `MISSING_TARGET` (non-added `ebx`/`res`/`chunk`/legacy target absent from an optional JSON or read-only SQLite `asset_index` listing; `flags & 0x08` added records ignored) → `BROKEN`; only asserted for kinds with complete coverage evidence.
  - `MISSING_FILE` / `UNREADABLE` → `BROKEN`; no `mods_dir` given → `UNCHECKED_FILE` (not counted broken).
- Reports per-pack counts, broken/rebuild/stale lists, unique Mu-owned vs third-party mods, and the `Mu Test = Mu Base + one mod` invariant (`extra_enabled ≤ 1`, no Base enabled mod missing from Test).
- Known historical collector expectations live in `data/mod_update_watch/known_builds.json` (full GUIDs only where measured; the `2026-12-17` build `3495249` row records the board-measured `MmcHarness info` facts — fingerprint `343073c30899681b4b3abb55820c6d7968178361`, 1,456,894 ebx, `ebx_readable: true`, editor 1.1.0.7, Presentation_Common collector unchanged `955b4f17-2cdb-6e10-b0d3-56ff65ebdf41` — without a watcher live probe or `state.json` baseline).

### 2.5 Rebuild and swap planning (`planner.py`, `swap.py`)

- `planner.scan_recipes` reads `data/mod_builds/*/recipe.json`; `plan_rebuilds` matches each stale/broken **Mu-owned** mod to its recipe by installed filename (`mod_file_name(slug)`), and proposes a new slug replacing appending `_b<newbuild>` (`franchise_only_b3491796` → `franchise_only_b3500000`) with a new filename (`Mu_FranchiseOnlyB3500000.fbmod`) and version suffix (`1.0-b3500000`). The old `.fbmod` and folder are never overwritten; an existing new build folder marks the plan `blocked` (inspect/reuse instead of rebuild).
- Legacy recipes get a `vanilla_precheck` step plus one `harness_precheck` per op (`export-legacy` + `cmp` against the **previous unmodified vanilla export** resolved from the old recipe folder's work directory, never the recipe's edited `file`; explicit `vanilla_file`/`vanilla_sha256` baseline evidence is supported, and every op must resolve its own **distinct** vanilla path — a second same-prefix op that would borrow an already-claimed vanilla export is blocked, as are absent/changed/edited-equal baselines, with `commands: []`). A changed vanilla file on the new build stops the plain rebuild (`stop_on_mismatch`). Build commands are emitted as strings only (`python3 -m tools.mod_builder build <slug> --route harness`, `check`); the watcher never executes them.
- Third-party broken/stale mods and Mu-owned mods with no readable recipe go to `manual` with options for JR (never auto-modified).
- `swap.plan_swap` replaces old filenames **in place** in every affected pack: same position, same enabled flag, every other entry untouched; it records per-pack fingerprints before/after (own manifest fingerprint over entries + resolved file sha256/size), backup path (`manager_config.backup-<stamp>-before-mod-update-watch.json`), missing-new-file checks, invariant before/after, ModData clear plan, verification steps and rollback instructions. Planning writes nothing.
- `swap.apply_swap` and `swap.rollback_swap` both default to dry-run (`dry_run=True`) at the Python API as well as the CLI: omitting the flag leaves config, backups, rollback files and ModData byte-identical. `apply_swap` honours `dry_run=False` (`--apply`) only after refusing an empty plan, a config changed since planning, missing replacement files (unless `--allow-missing-new` explicitly) or replacement bytes changed/removed since planning (re-resolved and sha256-verified before any backup/write; a plan without `mods_dir` refuses unless missing is explicitly allowed), then writes the exact-byte backup first, swaps atomically (`temp + os.replace`), optionally clears only listed packs' verified direct-child `ModData/<pack>` directories when `clear_moddata=True` **and** `moddata_dir` is given (pack names with separators/absolute/`.`/`..` or symlink/non-directory targets are rejected before any write, all targets are validated before the first deletion, and a failure restores config from the backup), and returns/writes a rollback record. Old `.fbmod` files stay untouched.
- `swap.rollback_swap` verifies the backup sha against the rollback record and restores the exact bytes atomically; dry-run by default.

### 2.6 PC defer / lease check (`coord.py`)

Reads `leases` read-only from the SQLite coordination store (`file:...?mode=ro`, no DB creation). Busy reasons: unexpired lease on `Madden PC`/`pc:*`/`madden_pc`, any `madden_launch`/`harness` lease held by another label, or processes matching `Madden27.exe`, `MMCModManager.exe`, `MmcHarness.exe`, `pipeline.watch_save`, `madden_pilot`. An explicitly configured but unreadable coord DB is fail-closed busy. The watcher ignores its own label's lease. No writes/claims here; the live hook claims/releases its own short lease through `mu_coord`.

### 2.7 Verify, notify, rollback

- **Verify (offline now, live gated):** `check.json` ok + `game_version == new build` + `header_hash == live fingerprint`; `manager_config` backup exists and entries/order/flags preserved; `Mu Test` invariant; live: `ModData/<pack>/Data/mods.json` lists enabled mods in pack order with rebuilt version, `crashlog.txt` unchanged, `FRANCHISE_LANDING` reached via the elevated task. A face-pack apply must clear stale `ModData\<pack>` before launch.
- **Failed assessment is not ready:** in a confirmed tick, a missing/invalid/wrong-profile `manager_config.json` (or planning error) sets `report.incomplete=True`, retains `report.assessment_error` and `report.audit={"error": ...}`, leaves `rebuild_plan`/`swap_plan` `None`, returns `UPDATE_CONFIRMED_AUDIT_FAILED` (detection stays distinct from assessment) and suppresses ready notices/posts (zero sends).
- **Notify:** `notify.compose_detection_message` produces a board `QUESTION` to `jr, orchestrator-19` (old→new build, signals, audit verdicts, rebuild commands, third-party decisions, swap plan, safe/JR steps, explicit question) and an ntfy payload. `send_board_message` goes through `tools.agent_board_post` (never raw append); `send_ntfy` through `pipeline.notify.notify`. Both are dry-run/composed only; `tick` sends only with `--apply --post` (and tests inject runners).
- **Rollback:** rollback record JSON (`config_path`, `backup_path`, before/after sha, changes, packs, cleared ModData); `rollback --record FILE --apply` restores config; old `.fbmod` files were never touched; stale `ModData` is rebuilt on next launch; baseline stays on the old build until `accept-baseline`.

## 3. Offline implementation map

| File | Role |
|---|---|
| `tools/mod_update_watch/__init__.py` | Constants, defaults (paths, labels, model trailer `deepseek-v4.1-flash`) |
| `tools/mod_update_watch/signals.py` | Local metadata + injected harness info validation (`INVALID_RECEIPT`; probe timeout as `cache processing`), cache header parser, crashlog refusal check, classification, baseline builder |
| `tools/mod_update_watch/state.py` | Atomic state JSON, baseline init/accept, history, tick telemetry |
| `tools/mod_update_watch/compat.py` | Pack audit, mod header/legacy collector/target checks, normalized JSON/find/SQLite listing loader with explicit per-kind coverage, Mu Test invariant |
| `tools/mod_update_watch/planner.py` | Recipe scan, new-slug rebuild plan, legacy pre-check, manual third-party decisions |
| `tools/mod_update_watch/swap.py` | In-place swap plan, backup/apply/rollback, fingerprints, gated ModData clear |
| `tools/mod_update_watch/coord.py` | Read-only coord leases + process busy check, defer reasons |
| `tools/mod_update_watch/notify.py` | Board QUESTION/ntfy composition + gated send hooks |
| `tools/mod_update_watch/tick.py` | Tick orchestration: classify → defer or offline audit/plans → notification preview |
| `tools/mod_update_watch/__main__.py` | CLI (`init`, `accept-baseline`, `tick`, `audit`, `plan-rebuild`, `plan-swap`, `apply-swap`, `rollback`, `check-pc`, `status`) |
| `data/mod_update_watch/known_builds.json` | Measured build facts (full collector GUIDs only where documented; build 3495249 recorded from the 2026-12-17 board-measured MmcHarness facts) |
| `data/mod_update_watch/state.example.json` | State shape example (live `state.json` written by `init`/`accept-baseline`/`tick --save-state`) |
| `tests/test_mod_update_watch.py` | Synthetic offline fixtures for signals, audit, planner, swap/rollback, coord defer, tick, notify, CLI |

CLI defaults are dry-run: `tick` never writes state unless `--save-state` with `--apply`, never posts unless `--post` with `--apply`, never probes harness unless `--probe-harness` (or an `--info-json` receipt is supplied); `apply-swap`/`rollback` write only with `--apply`; `audit`/`plan-*`/`check-pc`/`status` are read-only. Path flags (`--game-dir`, `--ea-log-dir`, `--manager-dir`, `--editor-dir`, `--config`, `--mods-dir`, `--builds-dir`, `--coord-db`, `--state`) point tests at fixtures and let a live run use the Windows WSL paths.

## 4. Tests and verification (offline)

Run: `PYTHONPATH=. .venv/bin/python -m pytest -q tests/test_mod_update_watch.py` (33 tests, all passing; no live PC/network/paid API). Covered:

- cache header parsing and local signal collection; exe mtime-only touch → `TOUCH_ONLY`; local hint-only → `UPDATE_HINT` without harness; harness confirmed build move → `UPDATE_CONFIRMED`; `CACHE_STALE`, `WRITER_BLOCKED`, `LAYOUT_FINGERPRINT_CHANGED`, `UNCHANGED`.
- audit across fixture packs: legacy collector stale GUID, target missing vs random added record ignored, JSON + read-only SQLite listing, no-mods-dir `UNCHECKED_FILE`, `Mu Test = Mu Base + one mod` violation.
- rebuild plan: new slug/name/version, vanilla pre-check steps, commands, existing folder blocks overwrite, third-party manual decision.
- swap: in-place order/flag preservation, dry-run no-write, apply writes backup + config, old `.fbmod` untouched, rollback exact-byte restore, stale-plan and missing-file refusals, gated ModData clearing and refusal-before-write, path containment.
- coord: unexpired PC/harness busy reasons, expired and file leases ignored, own lease ignored, process detection, missing coord DB fail-closed.
- tick: no baseline, unchanged, touch-only, deferred on busy lease with no report/notification, confirmed ready offline audit/rebuild/swap/notification preview, dry-run and `--apply --post` runner gating, state persistence without automatic baseline move, explicit `accept-baseline`.
- CLI end-to-end in-process for `audit` (exit 2 on issues), `plan-swap`, `apply-swap` dry-run/apply, `rollback`, `init`, `tick` read-only with `--save-state --post`, `accept-baseline` refusal without harness info and success with it.
- M-5542/M-5567 regressions: missing coord source or unavailable snapshot fails closed with zero mocked probe calls, zero board/ntfy sends, zero report/state writes, while an available free snapshot still allows one probe; filtered find `a*` leaves out-of-scope targets unchecked (incomplete coverage, PARTIAL/UNCHECKED) while an unfiltered `*` find still flags missing and in-scope absent targets are checkable; `-1`/`0`/signed/non-int build ids are `INVALID_RECEIPT` rejected by classify/baseline/CLI init+accept-baseline/tick with zero state writes and valid positives preserved; a second same-prefix legacy-replace op borrowing the first op's vanilla blocks the plan with `commands: []` while distinct per-op vanilla paths plan normally; `known_builds.json` carries the measured 3495249 row with no `state.json` baseline.
- M-5417/M-5470 hardening regressions: live probe gated by missing coord DB, foreign lease and process (zero probe/sends) versus one probe on free opt-in and none by default; timeout reason as cache processing; API `apply_swap`/`rollback_swap` default dry-run leaving every byte untouched; replacement removal/changed bytes/no-mods-dir refused before backup/write; unsafe ModData aliases/separators/absolute/symlink/outside/mixed-batch targets refused before writes, direct-child success and rmtree failure restoring config; real `find` records, truncated results, absent JSON kinds, production-shaped SQLite index without chunks and explicit empty chunk evidence; missing/invalid/wrong-profile config tick as `UPDATE_CONFIRMED_AUDIT_FAILED` with zero sends and retained error; invalid/failed receipt rejected across classify, baseline, init, accept-baseline, tick, audit and plan-rebuild (valid local-only preserved); vanilla precheck on prior vanilla export with multiple ops, absent/changed/edited-equal/explicit-sha mismatch blocked.

## 5. Risks, limits, and open decisions

1. **Live hook wiring is intentionally not run.** The watcher does not yet call `MmcHarness info` from a scheduler loop, post to the board, or claim a coord lease by itself. Recommended next integration after `new-build-recovery-dec17` lands: a thin live runner (or orchestrator automation) calls `tick --coord-db data/coord/mu_coord.db --save-state --apply --post` when PC-busy is clear, and runs `tools.mod_builder build` commands only after JR approves; `--probe-harness` should carry the 5-min timeout.
2. **Asset target presence needs a listing** from the new build (`find --kind ebx|res|chunk` JSON or `asset_index` SQLite). Without it, audit reports `UNCHECKED` targets and flags only header/legacy staleness.
3. **SDK update remains a JR/PC hand** when MMC shows *Update Profile SDK* (vanilla launch + Next). The watcher detects it (SDK file hashes/cache/profiles/madden crashlog refusals) and notifies; it does not click MMC or launch Madden.
4. **Live behavior of non-legacy mods** (apply crashes/hangs) still needs a live launch per pack; the watcher reports and plans, JR/PC verifies through the elevated Task Scheduler task.
5. **Build 3495249 is recorded in `known_builds.json`** from the board-measured 2026-12-17 recovery facts (fingerprint `343073c3…81978361`, 1,456,894 ebx, `ebx_readable: true`, editor 1.1.0.7, Presentation_Common collector unchanged), requiring no watcher live probe. No `data/mod_update_watch/state.json` baseline exists or was invented; `accept-baseline --info-json <info.json>` still needs a JR/PC-supplied valid harness receipt after recovery/approval.
6. **Scheduling choice for JR:** local cron/tmux loop vs Windows Task Scheduler vs orchestrator automation; elevated task creation/editing stays JR's hand.
7. **`asset_index.py` cache-layout recognition** on a new `madden27.cache` (it fell back to heuristic scanning on `3491796`) is a recovery-session repair; the watcher can surface the harness/index warning and should record `cache_build`/fingerprint even when the index falls back.

## 6. Decisions for JR

- **Q1:** approve the live cadence: local poll interval + when a harness probe is allowed (daily vs only on hints), using `tick --probe-harness` with a long timeout or an orchestrator-run `--info-json` receipt.
- **Q2:** approve the live hook to post the composed board QUESTION and ntfy notice automatically on `UPDATE_CONFIRMED` (and whether hint-only notices should post or stay local).
- **Q3:** for a confirmed update, should the watcher auto-run the Mu-owned rebuild commands (offline harness build) once the PC is free and JR has cleared the SDK update, or only list them for JR/a `new-build-recovery` session? Current implementation only lists them.
- **Q4:** third-party mod policy when a patch breaks one: always ask JR (current plan), or pre-approved default (e.g. disable broken third-party mods in packs with a backup and notify)?
