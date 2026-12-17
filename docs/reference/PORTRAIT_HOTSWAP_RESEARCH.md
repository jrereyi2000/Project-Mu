# Portrait Hot-Swap and Preloaded Seasonal Slots — Research

**Status:** RESEARCH ONLY, 2026-12-16, session `portrait-hotswap-research` (deepseek-v4.1-flash), brief HANDOFF M-5269. Offline only: no PC, no Madden, no save write, no DB write, no paid API call. All claims come from repository docs and the committed portrait library map (`docs/reference/player_portrait_library.json`) plus a read-only 2026 save capture (`captures/2026-11-13_111756/save.json`, `CAREER-MU2026`). Nothing here was executed on the PC.

**Question asked by JR (Q-Restart):** "is a hot swap possible? Or is there space to save all of the portraits we will use in slots that arent used so we dont have to restart madden entirely, whole point of the dynamic presentation mod."

**Short answer:**

1. **The dynamic presentation mod does not hot-swap textures.** It is one static `.fbmod` installed before launch that ships every network/theme variant as pre-existing distinct assets; Madden's native graphs select among those already-loaded assets per game from native context. No file, pack or texture is replaced while Madden runs. Loading a newly installed pack still needs a full Madden restart.
2. **A true runtime portrait hot-swap** (replace the installed `.fbmod`/applied `ModData` texture or a slot's DDS while Madden runs and have the player card/roster reload it) is **not proven and has no supported mechanism** in MMC/Frosty or Madden. A save edit to `PLYR_PORTRAIT` is likewise ignored while a franchise is loaded; the proven boundary is exit to Franchise List + reload the tile (about 30 s, process stays up). A minimal safe `CAREER-TUNE-*` clone PC experiment is specified in §4.
3. **Preloading all seasonal variants into unused portrait slots cannot fit.** The library has 5,365 BRT entries (5,364 positive IDs; 4,955 distinct asset paths in the committed map), of which 1,111 are generic/shared (never allocatable, Q7), 76 are blocked (75 coach-used + 1 coach-block collision), leaving **4,177 usable named IDs**. On the 2026 save only **≈1.3–1.45k usable IDs are free** (1,454 free usable / 1,341 allocator-eligible unambiguous on the local `CAREER-MU2026` capture). With Q-Pop regenerating **every player every season**, one season for everyone already needs ≈3,038 unique slots (~3,325 live players), 2 seasons needs ≈6.1–6.7k IDs (> the entire library), and 4 seasons ≈11.4k. New IDs are unsupported today (R4: duplicate texture + blueprint/bundle + AssetMetaList). Retired-player slots can be reused once the save points elsewhere, but turnover frees only hundreds per year, not thousands.
4. **Alternating slots + `PLYR_PORTRAIT` save write + reload** could avoid a *full* restart only for a **small capped subset** whose alternate seasonal textures were already preloaded in the installed pack (≈670 players × 2 seasons at best). It still requires a save write, exiting to the Franchise List and reloading the tile, and it does **not** remove the per-season pack install/restart for everyone-every-season.
5. **Recommendation:** keep the per-season pack + full Madden restart (same-slot Route B) for Q-Pop; do not promise a hot swap; optionally run one bounded PC proof (§4) if JR wants hot-swap or capped preloading settled. Q-Restart is recorded in `docs/done/SEASONAL_PORTRAIT_PLAN.md` §2.8/§3/§8 as **answered by JR 2026-12-16 (board M-5274): accepted per-season pack + full Madden restart (same-slot Route B); no hot-swap/preload PC experiment needed**.

---

## 1. How the dynamic presentation mod actually achieves no-restart (and why it is not texture hot-swap)

**Sources:** `docs/in_progress/DYNAMIC_PRESENTATION_HANDOFF.md`, `docs/in_progress/DYNAMIC_PRESENTATION_RESEARCH.md`, `docs/in_progress/DYNAMIC_PRESENTATION_RESOURCE_AUDIT.md`, `docs/done/DYNAMIC_PRESENTATION_PRODUCTION_PLAN.md`, `docs/reference/MADDEN_MEMORY_HOOKS_RESEARCH.md`.

### 1.1 Mechanism

- One static `.fbmod` is installed into `ModData` before Madden launches (MMC/Frosty data-folder staging; `MADDEN_MEMORY_HOOKS_RESEARCH.md` §2.2: Frosty generates a `ModData` directory containing the modded Ebx/Res/Chunk entries and the game is started with `-dataPath`). The **initial process restart is still required to load a new mod** (`DYNAMIC_PRESENTATION_RESEARCH.md:126`: "The initial process restart is required to load the new mod").
- Inside that one static pack, every network/theme variant exists as its own **pre-existing distinct asset**: v0.5.1 uses independent native HUD/scorebug identities; v0.35/v0.36/v0.37 register CBS/FOX matchup and replay movie aliases in existing bundles (`DYNAMIC_PRESENTATION_HANDOFF.md:49-55`, `DYNAMIC_PRESENTATION_RESOURCE_AUDIT.md:137-167`).
- The **native game graph selects** which asset plays at runtime from native context already in the match: `CurrentTheme` (`THEME_THURSDAY_NIGHT`, `THEME_SUNDAY_NIGHT`, `THEME_MONDAY_NIGHT`, holiday/normal), weekday/kickoff-time predicates, and the away-team ID used to derive AFC→CBS / NFC→FOX for ordinary afternoons (`DYNAMIC_PRESENTATION_RESEARCH.md:43-52, 106-124`; `DYNAMIC_PRESENTATION_HANDOFF.md:29-32, 38-45`). No verified in-process transport lets Mu supply an arbitrary override between games; the accepted route is native-only and schedule-deterministic (`DYNAMIC_PRESENTATION_PRODUCTION_PLAN.md` §0 S6, §2.6).
- Verified live: v0.5.1 switched AFC→NFC→AFC and NFC→AFC→NFC in one process, same stadium, no franchise reload between the games; v0.36/v0.37 played CBS/FOX matchup and replay wipes in one session (`DYNAMIC_PRESENTATION_HANDOFF.md` verified table; `DYNAMIC_PRESENTATION_RESEARCH.md:254-280`). The pack, `.fbmod` and applied texture files never changed during those switches.

### 1.2 What it is NOT

- It is **not** runtime texture replacement, file hot-reload, a plugin hook, or an asset swap while Madden runs. MMC/Frosty `.fbmod` mods are data-only files applied to `ModData`; there is no in-game C# plugin or reload API (`MADDEN_MEMORY_HOOKS_RESEARCH.md` §2.2, §4). Mod Manager installs require the manager and game closed (`SEASONAL_PORTRAIT_PLAN.md` S13; `tools/mod_builder/install.py` / `tools/presentation_builder/release.py` enforce MMC-closed).
- It is **not** "the game shows whatever file you put in the folder." The asset set is loaded at launch into engine objects/asset libraries. Nothing in the research shows a texture reload after a screen change.

### 1.3 Can portrait textures be hot-swapped while Madden runs?

| Candidate route | What is proven | Status for portraits | Why |
|---|---|---|---|
| Replace the `.fbmod` / rebuild the applied `ModData` while Madden runs | MMC/Frosty stage files into `ModData` before launch (`MADDEN_MEMORY_HOOKS_RESEARCH.md` §2.2); MMC install requires manager closed | **Not supported / unproven** | Game already loaded the asset set at start; a new pack takes effect after a full restart. No runtime reload path is documented or implemented. |
| Replace one texture's DDS/chunk in the applied `ModData` folder while Madden runs, then reopen the player card / screen | Nothing tested for portraits; texture assets are loaded into engine asset objects; only static pack replacement was exercised for HUD | **Unknown — needs a safe PC test (§4)** | It might show old texture until process restart, or it might crash/invalidate memory; no basis to rely on it. Even a pass would be an unsupported file patching trick, fragile across builds. |
| Write `PLYR_PORTRAIT` in the save and continue playing | **Proven:** loaded franchise lives in RAM; external file edits are ignored while loaded, and RAM overwrites `<save>-AUTOSAVE` on exit to Franchise List; must exit to Franchise List (~30 s) and reload the tile to pick up a save edit (`MADDEN_MEMORY_HOOKS_RESEARCH.md` §1 R4) | **Save + reload route works in principle; portrait field itself needs a small in-game proof (§4)** | No full Madden restart is needed **if the texture for the new ID is already in the installed pack** (loaded at launch). Requires a batch save write with the normal receipt/expect-guard protocol and a franchise tile reload. |
| Memory hook / injected DLL to swap texture in RAM | No public Madden 27 franchise-memory editor or asset-swap hook exists; only generic Cheat Engine value edits and FC Live Editor on FC (C++ injected DLL) (`MADDEN_MEMORY_HOOKS_RESEARCH.md` §2–4) | **Not recommended; research project only** | High ToS/anti-tamper exposure, breaks on title updates, no known texture-swap or franchise-object map; production should not depend on it. |
| Change a shared/generic slot to affect many players at once | Generic IDs are shared by many players | **Forbidden (Q7)** and does not give per-player seasonal portraits | Retexturing a shared generic changes every player using it; `tools/portrait_slots.is_generic_asset` excludes them. |

**Conclusion for §1:** There is no proven portrait hot swap. The dynamic presentation mod is a static multi-variant pack with native selection. For portraits, the scalable proven path remains same-slot DDS overwrite + a new season pack + full Madden restart; the only "no full restart" path would be preloaded distinct slots in the existing pack plus a `PLYR_PORTRAIT` save edit + Franchise List reload, and that is bounded by slot space (§2).

---

## 2. Slot-space math for preloading seasonal variants

**Library data:** `docs/reference/player_portrait_library.json` (game build 3491796; SHA-256 `4cb46d89e9e05250ca6b29e990e21ff8f3ba19d0f8182d024e1ba3aec201885e`, documented in `docs/reference/PORTRAIT_WAVE0_MEASUREMENTS.md` §2). Code: `tools/portrait_slots.py`, `tools/portrait_pack.py` (`COACH_PORTRAIT_RANGE` = 5324–5484).

### 2.1 The pool

| Quantity | Count | Notes / computation |
|---|---:|---|
| BRT `AssetMetaList` entries | **5,365** | `AssetId` 0..14597; `0` = `plpo_Blank` (omitted from JSON `assets`) |
| Positive IDs in JSON (`assets`) | **5,364** | all positive IDs, 1..14597; JSON omits `0` |
| Distinct asset paths in `assets` | **4,955** computed (Wave-0 doc says 4,956 across all 5,365 names; difference is 1 counting convention) | 278 paths shared by >1 ID, 687 IDs on those paths; 119 IDs point at `plpo_Blank` |
| Generic/shared IDs (`is_generic_asset`: `generic`, `morphed`, `blank`, `placeholder`, `default` tokens or `generic` substring) | **1,111** | includes 119 `plpo_Blank` IDs + 992 `generic/morphed` IDs; never allocatable (Q7); a shared generic cannot be retextured per player |
| Blocked IDs (`blocked_ids`) | **76** | 75 coach-used IDs that exist in `PlayerPortraits` + collision `5355` (`plpo_McQuaideJake`, inside coach block 5324–5484; Wave-0 §2) |
| Coach-block collision IDs in library | **1** | `5355`; the rest of 5324–5484 are not player-portrait assets but are excluded by range anyway |
| **Usable named IDs** = library − generic − blocked ∩ library − coach block | **4,177** | IDs that satisfy the static library rules before considering live holders |
| Usable IDs with an unambiguous path (only one ID maps to that path; `portrait_slots` refuses duplicated paths) | **3,995** | 182 usable IDs have duplicated paths and are excluded by the allocator; 4,086 unique paths among usable IDs |

### 2.2 Live holders and free slots on the 2026 save

The brief's 2026 save has ~3,325 live players on 3,038 unique portrait IDs; coaches share the same numeric space. I also measured the committed 2026 capture `captures/2026-11-13_111756/save.json` (`CAREER-MU2026`, reader v10) directly, read-only:

| Quantity (local `CAREER-MU2026` capture) | Count |
|---|---:|
| Live players | 3,238 |
| Unique positive player `portrait_id`s | 2,951 (94 players have 0/blank; some share generics) |
| Coaches | 127 (118 unique portrait IDs) |
| Coach IDs overlapping player IDs | 29 |
| Unique live holder IDs (players ∪ coaches, positive) | **3,040** |
| Live holder IDs that are generic | 198 |
| Live holder IDs that are blocked | 75 |
| Live holder IDs outside the portrait library (>14597 or other) | 44 |
| Live holder IDs that are usable named IDs | **2,723** |
| **Free usable named IDs** = 4,177 − 2,723 | **1,454** |
| Free usable IDs with unambiguous path (allocator-eligible) | **1,341** |
| Free usable IDs with duplicated path (excluded by `portrait_slots`) | 113 |
| Free usable IDs ≥ 10,000 | 433 |
| Free usable IDs that are legends assets | 662 |

For the brief's 3,325-player / 3,038-unique-ID 2026 save the same arithmetic gives roughly **≈1.3–1.45k free usable named IDs** (4,177 usable − live usable holders; the exact value depends on how many of those unique IDs are generic/outside-library; the local capture is the directly computed anchor: **1,454 free usable / 1,341 allocator-eligible**). Any reserved IDs from stored manifests / class pack manifests / future seasonal packs reduce this further.

### 2.3 What every-season-everyone needs

Each `assetlibrary_playerportraits_brt` ID owns **one** texture (512×512 BC7/BC3; one DDS per ID). Two different seasonal images cannot share one ID. Therefore preloading S seasons for N individually portraited players needs **N × S distinct existing IDs** (generic/shared players cannot be individually textured at all without first allocating a free named slot and writing `PLYR_PORTRAIT`).

Under **Q-Pop = regenerate every season for everyone**:

| Preload target | Distinct IDs needed | Fits? (free usable ≈1.3–1.45k; usable total 4,177; library 5,364) |
|---|---:|---|
| One season, every unique live player (~2,951–3,038 unique IDs; ~3,238–3,325 live players where generic-sharers are excluded or reallocated) | **≈2,950–3,325** | **No** — already ≈2× the free pool (and even all 4,177 usable named IDs cannot cover 3,038 unique players plus rookies/new allocation; some live players share generics and must be re-pointed to free named slots first) |
| One extra season (2 total) for everyone | **≈5,900–6,650** | **No** — exceeds the entire 5,364-ID library |
| 4 seasonal variants for 2,847–3,038 players (prior Route A′ estimate) | **≈11,400–12,150** | **No** — matches `PORTRAIT_AGING_EXPLORATION.md` Route A′ (2,847 × 4 ≈ 11,400 > free space below 11,484) |
| All 10 seasons to 2036 for ~3,000 players | **≈30,000** | **No** — ~5.6× the whole library |
| Free pool alone, 1 season | max **~1,341–1,454 players** | Fits ~40–45% of the league for one season, leaving zero slots for new players and no second season |
| Free pool alone, 2 seasons (A/B alternating subset) | max **~670 players** (1,341/2; ~727 with the 1,454 including ambiguous paths but allocator refuses them) | Technically fits a capped subset only |
| Free pool alone, 4 seasons for a subset | max **~335 players** (1,341/4) | Capped showcase only |

**Retired-player slots:** per Q7 and `tools/portrait_slots.py`, a retired real player's named slot becomes eligible once **no live player or coach points at it**, it is not generic/shared, and it is not reserved by a stored manifest/pack. So yes, retired-player slots are reusable once the save points the player elsewhere (or the player is gone and the save no longer references the ID). But:
- Under Q-Pop each season replaces every live player's variant; roster size stays ≈3,000–3,325 and every season needs ≈3,000+ textures. Retired slots freed per year are on the order of **hundreds** (not ~3,000/year; even 400–800/year needs 4–8 years to free one full-league season's worth of slots, while Q-Pop needs another ≈3,000 *every year*).
- Those freed slots are also the allocation pool for new draft-class players and the current `portrait_slots` allocator. Using them for preloaded seasonal variants competes with new-player allocation.
- Old historical real-player slots are also the blocked/named pool that must not collide with coaches (coaches share the numeric space; 29 player/coach overlaps on the 2026 capture).

**Pack size (secondary constraint):** one 512×512 BC3/DXT5 DDS is ~256 KiB (BC7 export from the spike is 262,292 bytes with mips; ~341 KiB with mips). A full league one-season pack is roughly 0.8–1 GB; preloading 2 seasons for ~3,000 players would roughly double that, and multi-season preloading grows linearly with IDs. That is storage-manageable but the ID count is the hard blocker.

### 2.4 Alternating slot scheme + `PLYR_PORTRAIT` save edit + reload

Could a per-season alternating A/B scheme work? Mechanically:

1. Give a player two existing IDs (slot A for season N, slot B for season N+1); include both textures in the already-installed pack at launch (native card shows whichever ID `PLYR_PORTRAIT` holds).
2. At rollover, batch-write `PLYR_PORTRAIT` for those players from A to B in the save (same `save_writer.mjs` receipt/expect-guard protocol), then **exit to Franchise List and reload the tile** (RAM ignores external edits while loaded; `MADDEN_MEMORY_HOOKS_RESEARCH.md` §1 R4). No full Madden process restart if the pack was already installed before launch.

Limits:
- **Slot budget:** 2 slots × all ~3,000 unique players = ~6,000–6,650 IDs → **impossible** with 5,364 total IDs / 4,177 usable / ~1.3–1.45k free. Only a capped subset fits (~670 players for 2 seasons, ~335 for 4).
- **Q-Pop everyone-every-season still needs a new pack every season** for all players' new textures. Even if a subset's next seasons are preloaded, the rest of the league's new textures require a new pack install + full Madden restart each season. So the alternation does **not** eliminate the per-season restart for Q-Pop; it only gives the capped subset one/more seasons without needing the pack change (and the pack reset still restarts the process every season for the rest).
- **Pack preload/time:** to switch N→N+1 without any pack change, the N+1 images must be generated and packed **ahead of time** into the same pack. You still need to generate everyone's N+1 images before building that pack; the only saving is the restart for preloaded players in a season where no pack change is otherwise needed.
- **Q7 policy:** a player's slot is fixed for life after allocation; alternation would need an explicit policy change for the capped subset.
- **Generic/shared-ID players** cannot be individually altered without changing other players' portraits; they need a unique allocated named slot first.
- **R4:** new IDs remain unsupported; duplicating ImageLibraryTexture + ImageLibraryBlueprint/Bundle + AssetMetaList entry is documented as needing PortraitManagerPlugin-style work and is deferred (`P8_15_ONE_PORTRAIT_SPIKE.md` §1, §4).

**Answer to JR's slot question:** there is not enough unused slot space to save all seasonal portraits. Only ~1,341–1,454 usable named IDs are free, while one season for everyone needs ~3,000+ IDs and multiple seasons several thousand more; the full library has 5,364 positive IDs total (including re-usable retired slots only as they churn in over years). Preloading can cover at most a capped subset, not the league.

---

## 3. Recommendation

**What is proven / what is not:**

| Claim | Status |
|---|---|
| Dynamic presentation switches broadcast/theme variants in one Madden process without pack change or restart | **Proven** (v0.5.1, v0.36/v0.37; `DYNAMIC_PRESENTATION_HANDOFF.md`, `DYNAMIC_PRESENTATION_RESEARCH.md`) — via **native selection among assets already in one static pack**, not texture hot-swap |
| A portrait DDS replaced in an existing slot shows in `ROSTER_LIST`/`PLAYER_CARD` | **Proven** (P8-15 one-portrait spike, `P8_15_ONE_PORTRAIT_SPIKE.md` §4, `CAREER-TUNE-PORT1`, Mu Test) — after pack install + restart |
| A loaded franchise ignores external save edits until exit to Franchise List + reload tile | **Proven** (`MADDEN_MEMORY_HOOKS_RESEARCH.md` §1 R4, 2026-11-02) |
| Changing the portrait texture file / ModData while Madden runs and seeing it reload on screen change | **Unproven — PC test needed (§4)**; no supported hook; do not plan on it |
| Preloading all seasonal variants into unused slots | **Disproved by arithmetic** for everyone-every-season (see §2); works only for a capped subset with 2+ slots each |
| Alternating A/B slots + `PLYR_PORTRAIT` save write + Franchise List reload (no full process restart) for a capped subset | **Mechanically sound but unproven in game for the portrait field;** depends on pre-installed pack carrying both IDs; needs a small clone proof (§4) |
| New portrait IDs via R4 | **Unsupported today** (needs duplicated ImageLibraryTexture + blueprint/bundle + AssetMetaList; deferred) |

**Recommendation to JR:**

1. **Keep the per-season pack + full Madden restart (same-slot Route B)** as the production plan for Q-Pop (everyone, every season). It is the only proven path and it does not require `PLYR_PORTRAIT` save writes or per-season slot juggling. The current Q4 acceptance of the per-season restart stands.
2. **Do not rely on a true hot swap.** It is not how the dynamic presentation mod works, MMC/Frosty has no runtime reload API, and any file-swap-in-ModData trick is unsupported and could break on the next title update. If JR wants it settled, run the bounded experiment in §4.1 on a `CAREER-TUNE-*` clone; treat a fail as the answer, and a pass as a fragile research result, not a production dependency.
3. **Do not plan full-league preloaded seasonal slots.** Slot math rules it out. If JR wants a capped "no restart for showcase players" option after seeing §2, a small A/B subset experiment (§4.2) can prove the save-edit + reload path on a clone; cap it at roughly ≤600–700 players for 2 seasons (or fewer as free slots are reserved for new players), and note that a full pack install still restarts Madden each season for the rest of the league.
4. **Q-Restart remains pending JR's choice** between: (a) keep per-season pack + full restart (recommended), (b) authorize the hot-swap experiment (§4.1), (c) authorize the capped preloaded A/B experiment (§4.2), or both (b)+(c). No production code or pack change is made by this research.

---

## 4. Minimal safe PC experiment briefs (future PC session; no PC now)

**Common safety rules (from `P8_15_ONE_PORTRAIT_SPIKE.md` §4–5 and `MADDEN_MEMORY_HOOKS_RESEARCH.md` §7):** offline only; disposable `CAREER-TUNE-*` clone of CAREER-MU2026, never a production save; claim `Madden PC`; stop `pipeline.watch_save`; back up `manager_config.json` and any save copy with SHA-256; back up/restore the `SelectedPack`; no `Mu Base`, no production DB, no save edits outside the clone; MMC closed for installation; a crash/instability ends the test and restores everything; JR approves the PC slot and observes in game.

### 4.1 Experiment A — can a portrait texture be hot-replaced while Madden runs? (settles "hot swap")

1. Prepare a research pack (in `Mu Test` or an isolated research pack, never `Mu Base`) with one known player's slot replaced by a visually unmistakable Mu portrait (e.g. the P8-15 Coker slot `10036` pattern, on a clone where Coker is visible/rostered).
2. Launch Madden (MMC closed after apply), load the clone, open the player's `ROSTER_LIST`/`PLAYER_CARD`; screenshot and verify texture **T1** is shown.
3. Keep Madden in the running franchise. Replace **only that one slot's texture** in the applied `ModData\<pack>\...` (or swap in a second prepared `.fbmod`/ModData file set by direct file copy — not via MMC install while the game runs) with a distinct texture **T2**; note the exact file(s) changed and restore backup ready.
4. Exercise the reload boundaries one at a time with a screenshot after each: (i) navigate away from the card and back; (ii) open another player's card and return; (iii) exit to Franchise List and reload the same save tile (without restarting the Madden process); (iv) if unchanged, fully restart Madden and reopen — expect T2 only after process restart.
5. Also observe whether the game crashes, the asset cache/memory shows stale data, or the card renders T1 vs T2. Record the result (`HOTSWAP=T1|T2|crash`, screen, boundary) and restore the pack/save.
6. **Pass/fail interpretation:** T2 showing after any in-process screen change would be an unexpected positive requiring repeat runs and crash checks; T1 persisting until full restart (the expected result) means **no runtime hot swap** — per-season pack + restart remains required. Do not use a pass to add file-swap automation to production without a separate plan; it remains build-fragile and unsupported.

### 4.2 Experiment B — preloaded A/B slot + `PLYR_PORTRAIT` save edit + Franchise List reload (capped subset proof)

1. Pick one test player on the `CAREER-TUNE-*` clone, currently holding a normal named slot A. Pick one **free usable unambiguous** ID B from `portrait_slots inventory --library docs/reference/player_portrait_library.json --snapshot <clone snapshot>` (not live-held by any player/coach, not blocked/generic/coach-block, not in any pack manifest; e.g. a retired named slot; Q7-compliant).
2. Build an isolated research pack containing two distinct Mu textures for that player: texture A1 in slot A, texture B1 in slot B (both in the same installed pack; no `Mu Base`).
3. Launch Madden, load the clone, verify the card shows A1. Exit to Franchise List. On the saved clone (game now not loading that save), use the guarded save-writer flow to write only that player's `PLYR_PORTRAIT` = B with an expect guard and receipt, producing the edited save copy (keep original clone hash backup).
4. Reload the edited save tile in the **same Madden process** (no process restart). Verify the card shows **B1**. This proves the preloaded-slot + save-edit + tile-reload mechanism (no full restart) for portraits.
5. Negative/control: (i) a second edit written while the franchise is loaded with no exit should NOT take effect (RAM authority); (ii) a player holding a shared generic ID must not be re-pointed without a unique allocated slot; (iii) record that switching to a *third* seasonal texture not present in the installed pack would still need a new pack + restart, or an A/B alternation after a new pack install.
6. **Pass/fail interpretation:** B1 showing after tile reload proves the capped-subset mechanism; it does **not** change the slot-space conclusion or provide a full-league solution. Any save-writer or card mismatch stops the test and restores the clone.

**What either experiment would settle:** Experiment A answers whether "no restart at all" is possible today; Experiment B answers whether the bounded alternate-slot path works for showcase players. Neither can make all seasonal variants fit in the existing slot library; that is a counting limit (5,364 positive IDs; ~1.3–1.45k free usable vs ~3,000+ new unique textures every season), unless R4 (new IDs) is implemented later and even then it would still be a static pack loaded at startup.

### 4.1 Result — Experiment A executed on PC-1, build 3495249 (2026-12-17, `resume-intro-probe`)

**Outcome: `HOTSWAP=T2` at boundary (ii) (open another player's card and return) — an unexpected in-process positive, reproduced both directions.** The brief expected T1 to persist until a full process restart; the measurement disagrees, so this is recorded as a fragile research result, not a production mechanism, and no automation was added off it.

**Setup (never `Mu Base`, manager_config backed up/restored):**
- Two isolated research mods built with `tools.mod_builder` + `MmcHarness.exe` on build 3495249:
  - **T1** `data/mod_builds/portrait_hotswap_t1/` — replaces `plpo_CokerJalen` (portrait ID `10036`) with a red/white striped 512×512 texture labelled `T1`; chunk `data_size` 2,360, `range_end` 2,302.
  - **T2** `data/mod_builds/portrait_hotswap_t2/` — same geometry/text label, **purple** palette (160,30,230) so its applied record has the same metadata: chunk `data_size` 2,360, `range_end` 2,302. (T2's changed colour makes it visually unmistakable vs T1; keeping `range_end` identical is what made the applied record size/metadata byte-identical.)
- Research pack **`Mu Test`** = `Mu Base` + one mod (never `Mu Base` itself; `Mu Base` config/ModData untouched; `SelectedPack` restored to `Mu Base`; original `ModData\Mu Test` moved aside and restored; `Mu_PortraitHotswapT1/T2.fbmod` removed from `Mods\Madden27`; disposable clone `CAREER-TUNE-HOTSWP` removed). Applied via the existing elevated task `Mu Madden Launch Mu Test`. `manager_config.json` SHA-256 before/after: `401dec80f896c7cda728ae306d7794335942b78cf08ca3b8b8811f9c803891dc`.
- Clone: `CAREER-TUNE-HOTSWP` from `CAREER-MU2026` (sha256 `5f2a3225428e9d82f3c621b3682c3ab23cd178b62ae3fe7aee85657c36590c99`), user team Carolina; player Jalen Coker visible at `ROSTER_LIST` → `PLAYER_CARD`.

**Applied record files (only these changed for the slot):**
- T1 applied: `ModData\Mu Test\Data\win32\superbundlelayout\football_installpackage_00\cas_135.cas` (5,500 B, sha256 `5b0609cc…75be`) and `Data\win32\imageassetlibrarysb.toc` (7,556,082 B, sha256 `76c87538…a09d64`).
- T2 applied (separate fresh MMC apply): `cas_135.cas` (5,500 B, sha256 `88aa541f…80ebc`); `imageassetlibrarysb.toc` is **byte-identical** to T1's (`76c87538…a09d64`). Evidence saved under `data/mod_builds/portrait_hotswap_t{1,2}/applied_*` (git-ignored).

**Timeline (run dirs `data/pilot_runs/2026-12-17_183000_hotswap_final`, `…_184900_hotswap_repeat`; proof PNGs in each `proof/`):**
1. T1 pack applied, clone loaded, Coker `PLAYER_CARD` showed red **T1** (`01_t1_card.png`).
2. While Madden stayed running on the card, **only `cas_135.cas` was overwritten** with T2's 5,500-byte record at 18:34:11-0500 (no toc change; no MMC install while running). Same-card look with no key: still **T1** (`02_after_swap_same_card_no_key.png`).
3. **Boundary (i)** — Back to `ROSTER_LIST` and reopen Coker card: still **T1** (`03_b1_back_on_card.png`). The same-card round trip did not reload the texture.
4. **Boundary (ii)** — Back to `ROSTER_LIST`, select J. Brooks (`PLAYER_CARD` showed his own portrait, `04_b2_other_player_card.png`), Back, reopen J. Coker: **T2 purple shown** (`05_b2_coker_after.png`, pixel check red 0 / purple 865 vs T1 red 868 / purple 0). **`HOTSWAP=T2`.**
5. **Boundary (iii)** — Back to `HUB_ROSTER`, quit to `FRANCHISE_LIST` (writes `CAREER-TUNE-HOTSWP-AUTOSAVE`; screenshot `06_b3_franchise_list.png`), reload the same `TUNE-HOTSWP` tile in the **same Madden process** (PID 53524): **T2 purple** (`07_b3_after_reload_card.png`).
6. **Boundary (iv)** — Graceful Madden close, then scheduled-task launch `Mu Madden Launch Mu Test`; MMC reused the applied tree (`cas_135.cas` stayed `88aa541f…`), new Madden PID 6836; loaded clone and opened Coker: **T2 purple** (`08_b4_after_restart_card.png`, red 0 / purple 865). **T2 persisted across a full process restart.**

**Repeat runs / crash checks (required for an unexpected positive):**
- **Reverse swap (T2→T1)** in the same process while on the card: same card stayed purple T2; forward-after-other-player return to J. Brooks then J. Coker showed **T1 red** (`repeat_01_coker_after_other_card.png`, red 868 / purple 0), and away/back also red (`repeat_03_coker_after_away_back.png`). Applied `cas_135.cas` hash `5b0609cc…`.
- **Forward swap again (T1→T2)** in the same process: same card stale red (`repeat_04`), boundary (i) away/back stale red (`repeat_06`), boundary (ii) other card J. Brooks (`repeat_07`) and return to Coker showed **T2 purple again** (`repeat_08_coker_after_other_card_swapped.png`, red 0 / purple 865). So the forward hot-swap was observed twice and the reverse once.
- **Crash checks:** no crash and no Madden crash dump (`*.dmp` / crash logs) written under the game or AppData trees during 17:45–18:55; `MMC_Modding_Tools…\crashlog.txt` untouched (mtime 2026-12-14 05:02:55, 1,450 B); one Madden PID throughout all in-process boundaries; `CAREER-TUNE-HOTSWP` main file sha256 unchanged (`5f2a3225…`). No screenshots during any sim; all in-game presses were HELD presses via `navigate.Pilot`.

**Caveat measured on the way (why metadata-compatible bytes matter):** an earlier swap with a differently sized T2 record (blue-dots texture; applied `cas_135.cas` 8,348 B, toc sizes 4,622+3,726 instead of 3,198+2,302) also reloaded at boundary (ii) rather than staying T1, but rendered the **generic Panthers team-logo placeholder** (not T2) — the running process's cached metadata expected the T1 sizes, so the mismatched chunk could not decode; after a restart the patched toc/cas would be read fresh. The clean result above therefore depends on the replacement chunk being compressed to the **same applied metadata sizes** (`range_end`/toc) as the original; a general hot-swap would have to produce such an exactly sized record (or update whatever metadata cache the game keeps), which is an unsupported, build-fragile file-patching trick.

**Verdict for JR:** in this bounded test, replacing only the Coker slot's applied `cas_135.cas` with a size-identical second texture **did** change the portrait inside a running Madden process once another player's card was opened and Coker's card reopened (`HOTSWAP=T2`, boundary ii), and the swap survived same-process tile reload and full restart. The experiment does **not** make runtime texture swaps a supported production mechanism (unsupported ModData file editing, build-fragile, requires exact record-size matching), and it does not change the slot-space limit (§2) or the per-season pack + full restart plan for Q-Pop. Per the brief, do not add automation off this pass; a separate plan/JR decision would be required to repeat it or rely on it.

**Restore left clean:** `manager_config.json` restored byte-for-byte (`401dec80…`), `SelectedPack` `Mu Base`; `Mu Test` pack shows its original `Mu_PortraitSpikeCoker.fbmod` and original `ModData\Mu Test` tree restored; `Mu_PortraitHotswapT1/T2.fbmod` removed from `Mods\Madden27`; `CAREER-TUNE-HOTSWP` and its `-AUTOSAVE` removed; Madden and MMC closed (MMC closed gracefully); `EADesktop.exe` was never killed by this session (it was absent on arrival and ended absent after the direct-exe attempt; the final launch used the normal scheduled task and MMC closed).

---

## 5. Files and references

- `docs/done/SEASONAL_PORTRAIT_PLAN.md` — seasonal design, Q-Base/Q-Comfy, Q-Pop, Q-Jewelry, Q-Age, Q5, Q2, Q-Restart (§2.8, §3 R13, §8).
- `docs/reference/OPEN_DECISIONS.md` — D8 P8-15 portrait decision record (to carry this research's Q-Restart summary).
- `docs/reference/player_portrait_library.json` — 5,364 positive IDs + `blocked_ids` (Wave-0, build 3491796).
- `docs/reference/PORTRAIT_WAVE0_MEASUREMENTS.md` — library map and vanilla framing measurements.
- `docs/reference/P8_15_ONE_PORTRAIT_SPIKE.md` — one-portrait spike proof, R4 status, MMC texture replace.
- `docs/reference/PORTRAIT_AGING_EXPLORATION.md` — Route A′ slot arithmetic and Route B head-only splice.
- `docs/reference/MADDEN_MEMORY_HOOKS_RESEARCH.md` — RAM authority, exit-to-Franchise-List boundary, MMC data staging, memory-hook risk.
- `docs/in_progress/DYNAMIC_PRESENTATION_HANDOFF.md`, `DYNAMIC_PRESENTATION_RESEARCH.md`, `DYNAMIC_PRESENTATION_RESOURCE_AUDIT.md`, `docs/done/DYNAMIC_PRESENTATION_PRODUCTION_PLAN.md` — how dynamic presentation achieves no-restart by native selection among assets already in one static pack.
- `tools/portrait_slots.py`, `tools/portrait_pack.py`, `headshots/portrait_converter/framing.py` — allocator rules (generic/blocked/coach block/ambiguity/reserve) and framing gate.
