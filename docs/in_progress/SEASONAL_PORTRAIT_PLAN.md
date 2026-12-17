# Project Mu: Seasonal Portrait Regeneration & Year-Keyed Headshot Storage Plan

**Status:** built and on main (2026-12-17), offline waves U1–U5 merged (U6 PC/JR sample run and the gated pack build/install remain owed to JR; Q2 gate: no pack build/install until ALL portrait work is done and JR approves). **As built:** U1 `season_store.py` year-keyed storage + immutable-year promotion + `appearance_state_v1` migration; U2 `season_context.py`/`season_policy.py` pure planner; U3 `season_prompts.py`/`season_backends.py` (Codex subscription primary, Antigravity + Nano Banana 3 fallback, optional local ComfyUI, paid routes refused); U4 `season_runner.py`/`season_review.py`/`tools/portrait_season.py` CLI (`plan|run|review|mark|status|migrate`); U5 `install_season` (`--season-source`, `pack_season_<N>` with season CSV column, `release_eligible`/`--local-only` gate, fixed slot validation, legacy framing default/madden refusal) and `portrait_pack build --source season` (`season_source`, distinct slug). Runner records prior state from prior approved `appearance_after` else base `appearance_state_v1`; failed attempt records use the last valid fallback PNG; `--reject` leaves prior approved year byte-identical. All tests synthetic/offline; no live generation, paid API, PC/Madden/save/DB write, or pack build/install. **JR's 2026-12-16 answers to §8 Q-Base/Q-Comfy, Q-Pop, Q-Jewelry, Q-Age, Q5, Q2 and Q-Restart (accepted per-season portrait pack + full Madden restart, same-slot Route B; no hot-swap/preload experiment needed) are recorded below and in the design sections**; built on JR's 2026-12-16 answers to `PORTRAIT_PIPELINE_PLAN` Q1–Q8 (recorded in [`PORTRAIT_PIPELINE_PLAN.md`](../in_progress/PORTRAIT_PIPELINE_PLAN.md) §8 and [`OPEN_DECISIONS.md`](../reference/OPEN_DECISIONS.md) D8).
**Builds on:** `PROJECT_SPEC.md` §2.20 (portraits/headshots), [`PORTRAIT_PIPELINE_PLAN.md`](../in_progress/PORTRAIT_PIPELINE_PLAN.md) (P8-15 production chain, U1–U6 built, Wave 0 and U8 PC owed), [`DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN.md`](../done/DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN.md) (photo-first class portraits), [`PORTRAIT_AGING_EXPLORATION.md`](../reference/PORTRAIT_AGING_EXPLORATION.md) / [`PORTRAIT_AGING_EXPERIMENT.md`](../reference/PORTRAIT_AGING_EXPERIMENT.md), [`P8_15_ONE_PORTRAIT_SPIKE.md`](../reference/P8_15_ONE_PORTRAIT_SPIKE.md), [`OPEN_DECISIONS.md`](../reference/OPEN_DECISIONS.md) D8/D35, and the canonical appearance sheets under `docs/canonical_profiles/appearances/` (`README.md`, `prompts/`, `characters/*/manifest.json`).

**Goal:** After the one-shot production chain puts the first correct face in each in-game portrait slot, keep every **eligible** player's headshot alive across the life of the league instead of freezing him at his entry photo: once each season, regenerate a season-specific portrait from the player's immutable base headshot by applying only the changes that actually happened that year — a **jersey/donor-plate splice** when his team changes (Q5 head-only splice), a **continuity-aware hair or facial-hair change** (never a buzz cut turning into shoulder-length dreads in one offseason), a **jewelry reroll** gated primarily by personality (silver = gold; tiers by size/complexity/quality; Q-Jewelry), and the **single early-30s age-up** (Q-Age). Every year's portrait is stored and approved independently, the approved set rolls into a season pack, and the game loads the new pack after a normal Madden restart (JR accepted the per-season restart; Q-Restart research confirms no proven hot-swap and that preloaded slots cannot fit everyone-every-season).

**Delivers:**
- `headshots/portraits/season_store.py` — year-keyed storage (`data/portraits/<player_key>/seasons/<season>/...` plus `data/portraits/seasons/<season>/plan.json`), immutable approval ledger, migration/adoption of the existing base tree.
- `headshots/portraits/season_context.py` — pure read of one season's player context (team, jersey number, age, position, overall, popularity, personality, base image); no DB write.
- `headshots/portraits/season_policy.py` — pure, deterministic, seeded planner: jersey / hair / facial-hair transition rules, jewelry gating tables, canonical age-up eligibility, per-player plan.
- `headshots/portraits/season_backends.py` — generation adapter: **Codex subscription image tool primary** (`gpt-image-2.5-sunburst`, the `tools/headshot_batch_codex.py` pattern; no paid API keys/tokens), **Antigravity subscription + Nano Banana 3 fallback** (an offline `agy` command/session, never the paid Gemini Developer API and never another paid token route), and **local ComfyUI optional later** (not primary).
- `headshots/portraits/season_runner.py` — resumable per-season runner (plan → attempts → promoted/current attempt; never approves; records route/backend/prompt hashes and failures per player).
- `headshots/portraits/season_review.py` — season review sheet (prior season vs. this attempt beside the planned changes) + CLI `mark --ok/--reject` (human gate stays JR's).
- `tools/portrait_season.py` — CLI orchestrating `plan`, `run`, `review`, `mark`, `status`, `migrate`; thin over the modules above.
- Seasonal extensions to `headshots/portraits/install.py` and `tools/portrait_pack.py` (`--season-source` / `--season` pack source) producing `data/headshots/dds/players/pack_season_<season>/portrait_manifest.csv` and a pack recipe for `mod_builder`; pack build/install remains gated by JR (Q2).
- `docs/reference/SEASONAL_PORTRAIT_PIPELINE.md` — the run report once a real season is run (section, pack receipt, in-game proof, restart step).

**JR's answers to this plan (2026-12-16, board M-5269) applied to this plan:**
- **Q-Base + Q-Comfy = answered (JR, 2026-12-16):** **no CFB-save appearance seeding.** Base headshots are generated with the recent Headshot generator session approach: prompt profiles + `tools/headshot_batch_codex.py` using the **Codex subscription image tool** (`gpt-image-2.5-sunburst`; no paid API keys/tokens), RGBA PNG outputs/manifests and picker review. CFB 27 draft classes supply the players; their base headshots can be generated ahead of the canonical Madden franchise or while it sims through 2033. **Primary backend = Codex subscription image tool for now; Antigravity + Nano Banana 3 subscription fallback; local ComfyUI optional later (not primary).** Canonical cast uses its approved appearance sheets.
- **Q-Pop = answered (JR, 2026-12-16):** "Regenerate every season for everyone this is my local project." Every live player — canonical cast, generated/fictional, CFB draft classes and real veterans — is regenerated each season in this local project. The **Q6 real-photo local-only constraint still stands** for any shared/released pack: real people's ESPN photos never enter a released `.fbmod` (those rows stay `release_eligible=false` and local-only). The per-season pack/restart path remains the baseline (see Q-Restart below).
- **Q-Jewelry = answered (JR, 2026-12-16):** **silver is in the SAME tier as gold** — the metal/material is not a tier. Tiers are about **size/complexity/quality** (basic chain → specced-out custom piece, Johnny Dang-style in plain description only, no brand names in data). **Jewelry is gated primarily by player personality**; position/overall/popularity remain secondary caps/weights, not the main gate (§2.4).
- **Q-Age = answered (JR, 2026-12-16):** **only ONE age-up** is needed — around the **early 30s** for now (a single configurable transition around age 30–32, not 22/30 bands). Canonical cast uses its approved `30s` sheet at that transition; D8 experimental aging bands stay held (§2.5).
- **Q5 = answered (JR, 2026-12-16):** the framing difference comes from the reference images' jersey proportions. Decision: **use the base heads and try swapping them onto the donor images from the original approach** (head-only splice onto the donor jersey plates/collar aperture, plate kept bit-exact — see `PORTRAIT_AGING_EXPLORATION.md` Route B, `headshots/data/headshots/donors` and the existing passes) rather than choosing a rescale framing constant. **`legacy` stays the install default and explicit `madden_portrait` stays refused until this is implemented and measured.**
- **Q2 gate = confirmed (JR, 2026-12-16):** no portrait pack build/install until **ALL** portrait work is done and JR approves installation; every `Mu Base` install needs JR's word.
- **Q1 = YES:** activate the production portrait pipeline now; aging bands Q2/Q3 of D8 (Q8) stay held as previously answered.
- **Q3 = YES:** if the first real class import does not set `PLYR_PORTRAIT` correctly, use the guarded `expect`-guard queue and prove it on a `CAREER-TUNE-*` clone first; prefer replace-in-slot when the import sets a stable ID. (Unchanged by this plan.)
- **Q4 = expanded scope:** regenerate portraits **every season** — jersey swap + hair/facial-hair continuity swaps + jewelry reroll (personality-gated) + the single early-30s age-up; base headshots are generated as in Q-Base/Q-Comfy (no CFB-save appearance seeding); generation is Codex subscription primary, Antigravity + Nano Banana 3 fallback, local ComfyUI optional later (no paid API tokens); restarting Madden each season to load that season's pack is acceptable; design a better headshot file structure tracking portraits by year. **This plan is that design.** (The Q-Restart research below shows preloaded-slot/hot-swap cannot replace that per-season restart for everyone-every-season, and leaves the final Q-Restart choice to JR.)
- **Q6 = local only:** real people's ESPN photos never enter a released `.fbmod`; the every-season regeneration for everyone runs local-only.
- **Q7 = real-player slots:** only retired real-player slots are reused; never shared generic slots. Existing `tools/portrait_slots.py` enforces this; a player's slot is fixed for life after allocation.
- **Q8 = answered already:** D8 aging bands Q2/Q3 stay held. The single early-30s age-up in §2.5 is the canonical appearance-sheet policy, not a reopening of D8's experimental aging bands.
- **Q-Restart = answered (JR, 2026-12-16, board M-5274):** JR accepted the per-season portrait pack + full Madden restart (same-slot Route B): *"Honestly thinking about it thats totally fine, thats infrequent enough"*. No hot-swap or preloaded-slot PC experiment is needed; the `PORTRAIT_HOTSWAP_RESEARCH.md` §4 briefs stay optional research notes only. See §2.8, §3 R13 and §8; full research in [`PORTRAIT_HOTSWAP_RESEARCH.md`](../reference/PORTRAIT_HOTSWAP_RESEARCH.md). Short answer: true runtime hot-swap is **not proven and not how the dynamic presentation mod works** (that mod is a static pack whose native game graphs select among pre-existing assets loaded at startup); preloading seasonal variants into unused portrait slots also **cannot fit** the everyone-every-season plan (≈1.3–1.45k free usable named slots vs ≈3,000–3,300 unique players × every season; the whole library is 5,364 positive IDs and new IDs are unsupported, R4). The per-season pack + Madden restart is the baseline for Q-Pop; preloaded alternate slots could only cover a small capped subset via a `PLYR_PORTRAIT` save write + exit to Franchise List + reload (no full restart), not all players.

---

## 0. Survey (code facts that set the scope)

| # | Fact (file:line) | Consequence |
|---|---|---|
| S1 | Base portrait tree: `headshots/portraits/store.py:72` `portrait_root()` (`MU_PORTRAIT_DIR`, default `data/portraits`), `:118` `key_for` (`pg<pgid>` / `mu<player_id>` / `s<season>-<slug>-<position>`), `:154` `new_manifest`, `:165` `load`, `:178` `save` (atomic, unknown keys survive), `:205` `iter_class(season)` reads only class manifests with `manifest.json` under folders at the root. Base manifest fields (`player_key,name,position,pgid,class_season,source_kind,photo_year,source_url/note,route,passes,prompt_sha256,qa,portrait_id,approved,updated_at`). | A year-keyed layer can live under each player's folder without breaking `store.iter_class`, `portrait_slots`, `review` or `install`; a root folder without `manifest.json` (e.g. `data/portraits/seasons/`) is ignored. All new state must be written atomically and tolerated as unknown keys by the old store. |
| S2 | Entry passes: `headshots/portraits/normalize.py:47` crops to 896×1152 RGBA (face landmarks else alpha box); `passes.py:68` `age_delta`/`:81` `age_plan` (cap 4 years per edit) and `:169` `run_passes` run `base` → `age` edits → `swap` (jersey/tee) through the injected generator, record `{kind,years?,route,sha256}` in `passes`, restore `portrait.png` and manifest on failure. | The entry chain already produces a canonical 896×1152 base identity; seasonal edits must start from that base/normalized image (or the last approved season image for short-horizon changes) and must never mutate the base manifest's identity fields. |
| S3 | Human gate: `headshots/portraits/review.py:249` `build_sheet` (static HTML, base64 JPEG) and `:290` `mark` (writes `qa.eyeball`/`qa.note` via `store.set_qa`); `install.py:119` `installable` accepts only `qa.eyeball=="ok"` or strict `approved is True`. | Seasonal generation follows the same human gate: the runner never sets `approved`; a year's portrait is installable only after `mark --ok` on that season. |
| S4 | DDS install: `headshots/portraits/install.py:114` `pack_dir(season)` → `data/headshots/dds/players/pack_<N>`, `:697` `install` converts approved `portrait.png` through `to_portrait` (512×512 BC3/DXT5) and writes `portrait_manifest.csv` (`portrait_id,dds_file,player_key,name`); library/slots modes require `--library` + `--snapshot` and validate every ID against live holders, coach block 5324–5484 and generic assets. Framing defaults to `legacy`; `madden_portrait` is PROVISIONAL and refused while `framing.measured` is False (`headshots/portrait_converter/framing.py:80`). | Seasonal install should reuse the same conversion/allocation/validation code paths and the same fail-closed framing rule (Q5 answered 2026-12-16: base heads swapped head-only onto donor jersey plates/collar aperture, plate bit-exact, instead of a rescale framing constant; `legacy` stays default and `madden_portrait` refused until implemented/measured). A seasonal pack needs its own pack folder name starting with `pack_` so existing slot-reservation scans see it. |
| S5 | Pack bridge: `tools/portrait_pack.py:55` `PLAYERS_DDS_SUBPATH`, `:58` `COACH_PORTRAIT_RANGE`, `:68` `pack_dir`, `:87` `load_library`, `:181` `build_pack` reads `pack_<season>/portrait_manifest.csv`, validates every DDS (512² BC3/DXT5, header+payload), library membership and duplicates, stores `"season"` + `"generator":"tools.portrait_pack"` in `<build_root>/<slug>/recipe.json`, copies `work/<id>.dds`, refuses cross-season/no-season recipe overwrite; it never builds/installs an `.fbmod`. | The seasonal pack can reuse `portrait_pack.build_pack` unchanged if seasonal install writes its CSV in the matching shape at a `pack_*` folder; the recipe must carry the league season and a season-pack marker. Pack build/install stays manual and gated (Q2). |
| S6 | Slot allocation: `tools/portrait_slots.py:613` `candidate_ids` picks existing `assetlibrary_playerportraits_brt` AssetIds not referenced by any live player/coach, outside coach block, not `blocked_ids`, not generic/shared by asset metadata (`:262` `is_generic_asset`), not reserved (`stored_portrait_owners`, `pack_manifest_owners:523` scanning `pack_*/portrait_manifest.csv`). Snapshot requires `players[].appearance.portrait_id`, `coaches[].portrait`, `meta.reader_version >= 8`. | A player's `portrait_id` is fixed for life once allocated; seasonal regeneration reuses the same slot (Route B), never allocates a new ID per season. Because `pack_manifest_owners` scans `pack_*`, naming the seasonal folder `pack_season_<season>` keeps cross-pack ownership checks automatic. Slot-space limits (4,177 usable named IDs, ≈1.3–1.45k free on the 2026 save) are computed in `PORTRAIT_HOTSWAP_RESEARCH.md`; they rule out preloading everyone's seasonal variants (Q-Restart). |
| S7 | Batch runner: `tools/portrait_batch.py:179` `is_canonical_cast` / `:194` `is_done` skip completed portraits; `:275` validates route/backend against `headshots.local.backends._BACKEND_REGISTRY` and refuses `openai`/`agy` because they have no registered backend; `:312` `run_batch` records per-key failures without aborting and writes `<portrait root>/review/batch_<season>_<UTC>.json`. | Resume semantics and per-key failure isolation are already proven for the entry chain; the seasonal runner should mirror them but operate on year-keyed records and use its own edit-backend registry (`comfyui`, `antigravity`), leaving the existing `portrait_batch` tests/refusals untouched. |
| S8 | Local image backends: `headshots/local/backends.py:35` `HeadshotBackend`, `:539` `ComfyUIBackend` (REST at `COMFYUI_HOST`, default `http://localhost:8188`: optional `/upload/image`, POST `/prompt`, history poll, GET `/view`; graph currently a default SDXL/ControlNet/IP-Adapter prompt builder), `:781` `BrowserBackend` (external command + `out_dir` + optional `MU_BROWSER_REF_PATH`), `:1001` `_BACKEND_REGISTRY` (`mock`, `diffusers`, `comfyui`, `browser`); `headshots/local/generator.py:15` `generate_headshot(prompt,ref_image,seed,size,backend,config)`. | No instruction-editing workflow (jersey/hair/jewelry/age edit with reference images) exists yet for ComfyUI; U3 adds a seasonal adapter with configurable workflow JSON/template + node mapping, reusing the REST mechanics, and an Antigravity subscription adapter modeled on the existing command-session runner. No paid API client enters this path. |
| S9 | Old headshot generation paths still call the paid Gemini path: `headshots/make_headshot.py:14` `IMAGE_MODEL = "gemini-nano-banana-2.1"`, `headshots/rookie_headshots.py:135` `generate_player_headshot`, `:239` `generate_rookie_headshots`, wired into `pipeline/weekly_engines.py:830` `step_rookie_headshots` (`:894/:898`) and `pipeline/watch_save.py:1772-1773`; `HANDOFF M-5233` (`retire-gemini-api`) owns the retirement audit/plan for those files. | The seasonal pipeline must not call `make_headshot`/`rookie_headshots`/`adapter` or the Gemini API; it uses `season_backends` only. Do not edit the Gemini-retirement files in this plan's units; coordinate any later removal with that plan. The seasonal step is deliberately not wired into `watch_save` in early waves. |
| S10 | CFB and canonical base material: `pipeline/save_reader/cfb_save_reader.mjs` (v4) reads player identity, position, team, ratings, `SchoolYear`, stats and schedule; it exposes **no** hair/facial-hair/jewelry/portrait appearance fields (grep confirms). **JR Q-Base (2026-12-16): no CFB-save appearance seeding.** Base headshots come from prompt profiles + `tools/headshot_batch_codex.py` on the Codex subscription image tool (`gpt-image-2.5-sunburst`), RGBA PNG/manifests + picker review; CFB 27 draft classes supply players and bases can be generated ahead of the franchise or while it sims through 2033. Phase 1 `DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN` photo-first entries for real players stay local-only (Q6); the portrait tree keeps `source.*`, `normalized.png`, `portrait.png`. Canonical cast appearance sheets: `docs/canonical_profiles/appearances/README.md` ages `10s`=18, `20s`=22, `30s`=30; prompts `02_deage_face.txt` / `03_age_face.txt` / `06_nfl_portrait.txt` / `07_uniform.txt`; per-character bibles lock visual anchors (e.g. Crawford's "same cut at every age", goatee from his twenties). | The **immutable base headshot** is the player's generated/canonical base portrait in the portrait tree (`normalized.png`, or the last approved entry image), not a new AI-created stranger each year; a missing base is generated first by the base generator (never from a CFB save render/appearance extraction). Canonical principals' locked hair/facial-hair anchors override random seasonal changes, and their approved `30s` sheet is used at the single early-30s age-up. |
| S11 | Likeness data: `headshots/headshot_appearance_generator.py:66` `TEXTURE_W`, `:74` `HAIR_STYLES`, `:255` `pick_hair`, `:326` `pick_coach_hair`; `headshots/likeness_hair.py:18` `HAIR_STYLES` (four textures × persona styles), `:135` `HAIR_AGE_GATE`; `headshots/likeness_pools.json` named pools (`men-short`, `men-fades`, `locs`, `twists`, `braids`, etc.). `tools/likeness.py` explicitly does not draw wardrobe/props and its negative list includes "no jewelry" (`:460`); no jewelry system exists in the repo. | Hair continuity can reuse the existing texture/length/style/Age-gate vocabulary. Jewelry needs a new, explicit tiered pool and gating policy (no existing code to inherit); keep jewelry out of the generic headshot prompts/negative lists except when the seasonal pass explicitly adds it. |
| S12 | DB context sources: `players` (name, position, age/team via `player_seasons`), `player_seasons.overall_rating`, `player_seasons.popularity_index` (0–100, `PROJECT_SPEC` §2.5, also `spike_index`/`r_rating` etc.), persona sliders in `db/migrations/2027_01_09_personas.sql` (`persona_type='player'`, `temperament+sociability+confidence+openness+warmth+drive = 30`) and `persona_traits`; roster snapshot carries `players[].appearance.portrait_id`, team, jersey number and age. | The planner is pure: a small read-only context builder resolves player/team/age/position/overall/popularity/personality into a JSON record; missing persona rows fall back to neutral personality (never invents or writes a persona). |
| S13 | Presentation/game loading and install: textures are read from the installed `.fbmod` at game launch; `tools/mod_builder/install.py` and the presentation release gate (`pipeline/presentation.py` / `tools/presentation_builder/release.py`) enforce `Mu Base` approval and MMC-closed rules. JR accepted restarting Madden each season to load that season's pack (Q4). | A season pack takes effect only after a full Madden restart; install only with MMC closed. No hot swap, no automatic install. Pack build/install waits until all portrait work is complete and JR approves (Q2). Q-Restart research (`PORTRAIT_HOTSWAP_RESEARCH.md`, 2026-12-16) confirms dynamic presentation's no-restart is native selection among pre-existing assets, not runtime texture swap; preloaded seasonal slots cannot fit everyone-every-season; per-season restart remains for Q-Pop pending JR's Q-Restart choice. |
| S14 | Real-people rule: Q6 (local only) and the existing `DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN` R6 say real photos/real people's likenesses stay local and out of distributed packs; `tools/portrait_slots.py` refuses generic/shared slots (Q7). | Every portrait record needs a `release_eligible` flag (`generated`/`fictional`/`canonical` = true; real person photo/real rookie = false and local-only). The seasonal pack builder refuses non-eligible rows unless explicitly building a local-only pack (which is never a released `.fbmod`). |
| S15 | On-disk state today: `data/portraits/` holds only `review/` (no base manifests yet in this checkout); `data/headshots/` has `college_women/`, `dds/`, `donors/`; the real portrait tree stays git-ignored (`data/*` in `.gitignore` with explicit exceptions). | The year-keyed design must work from an empty tree and be tested with synthetic manifests; nothing large is committed. |

---

## 1. Scope

**In:**
- Year-keyed storage and approval history for player portraits, layered on the existing `<player_key>/` base tree without breaking `store`, `review`, `install`, `portrait_slots` or `portrait_pack`.
- A pure, deterministic per-season planner: jersey swap (team), hair / facial-hair continuity transitions, jewelry tier reroll gated by position/overall/popularity/personality, canonical age-up eligibility, and fixed canonical anchors.
- A generation backend abstraction: local ComfyUI edit workflow first; Antigravity subscription + Nano Banana 3 fallback; no paid image API.
- Resumable batch execution, attempts history, route/backend provenance, human review sheet per season, review mark commands.
- Seasonal DDS install and pack generation (`pack_season_<YYYY>`) reusing the existing fail-closed library/slot validation and pack recipe bridge; the restart step documented.
- Migration/adoption of existing base and class-entry portraits into the year-keyed layer (read-only where possible; no ID reallocation).
- Tests for every rule and refusal; wave ownership; risks; decisions for JR.

**Out (non-goals):**
- Building or installing a portrait pack now (Q2). This plan only designs the pack path.
- Re-running the one-shot production chain / Wave 0 PC work (library dump, vanilla framing comparison, first real draft import) — owned by `PORTRAIT_PIPELINE_PLAN` and `portrait-wave0-pc`.
- Flipping the framing default (Q5 answered 2026-12-16: donor-plate head-only splice direction): `legacy` stays the default and `madden_portrait` stays refused until the splice is implemented and measured.
- Paid Gemini/OpenAI image APIs and the Gemini retirement itself (`retire-gemini-api` owns that removal).
- Changing `pipeline/watch_save.py` / `weekly_engines.py` season hooks in this plan (a later wiring unit waits until seasonal work and JR's approval; `step_rookie_headshots` remains as-is for now).
- 3D cyberface/head-mesh generation, on-field crowd, broadcast, or real-veteran likeness generation beyond local-only use.

---

## 2. Design

### 2.1 Populations and eligibility

| Population | Base source | Seasonal regeneration | Release in a pack |
|---|---|---|---|
| Canonical principals (Crawford, Davis, Franklin, Whitfield via approved appearances) | Approved canonical appearance sheets (`docs/canonical_profiles/appearances/characters/<slug>/...`), base 20s/10s/30s by age band | **Yes** (every season); locked visual anchors from the character's bible override random hair/facial-hair changes; jewelry only if the bible/JR approves | **Yes** (fictional cast, Q6) |
| CFB-derived / imported draft classes and Mu-generated / fictional players | **Generated base headshot** in the portrait tree: prompt profiles + `tools/headshot_batch_codex.py` on the **Codex subscription image tool** (`gpt-image-2.5-sunburst`; no paid API keys/tokens), RGBA PNG outputs/manifests and picker review; CFB 27 draft classes supply the players (no CFB-save appearance seeding, Q-Base). Bases can be generated ahead of the canonical Madden franchise or while it sims through 2033. Real college photo (local-only) or generated fill for misses. | **Yes** (every season; Q-Pop = everyone) | **Yes only** for generated/fictional; real-person entries flagged `release_eligible=false` and kept local-only (Q6) |
| Existing real NFL veterans (2026 base save / inherited real people) | EA official portraits already in game; `static/players` web headshots; local-only generated/reference base for seasonal edits | **Yes** in this local personal project (Q-Pop: every season for everyone); still local-only | **No** (release_eligible=false; Q6 real photos/likenesses never in a shared/released `.fbmod`) |
| Shared generic portrait slots | Library generic/morphed assets | Never regenerated per player (would change every player sharing the slot); `portrait_slots.is_generic_asset` excludes them. Players on shared generics need an individually allocated free named slot before they can have per-player seasonal portraits (never a generic retexture) | Never (Q7) |

A manifest with no base source and no base portrait cannot run; it is reported `needs_base` and never gets a generated stranger — for a player without a base, the base generator (Codex subscription, prompt profiles, picker review) creates the entry base first. Every record carries `person_kind` (`canonical_cast`, `generated`, `cfb_fictional`, `real_photo`, `real_veteran`) and `release_eligible` (bool). **Q-Pop is answered (2026-12-16): regenerate every season for every player in this local project; only the shared/released-pack boundary keeps Q6's real-person exclusion** (the seasonal pack builder refuses non-eligible rows unless explicitly building a local-only pack, which is never a released `.fbmod`).

### 2.2 Year-keyed storage

Keep the existing base tree intact; add the year layer inside each player folder and one global ledger per season.

```
data/portraits/
├── <player_key>/                              # base identity (existing store.py schema, unchanged)
│   ├── manifest.json                          # base manifest; may gain optional appearance_state_v1
│   ├── source.* / normalized.png / portrait.png
│   └── seasons/
│       └── <YYYY>/
│           ├── manifest.json                  # approved season record (immutable once approved)
│           ├── portrait.png                   # approved 896x1152 RGBA result for that season
│           └── attempts/
│               ├── 001/portrait.png
│               ├── 001/attempt.json           # route/backend/prompt/state/sha/qa/error; never deleted
│               └── 002/...
└── seasons/                                   # reserved root name (no manifest.json; ignored by iter_class)
    └── <YYYY>/
        ├── plan.json                          # immutable plan for the season (see 2.4)
        └── run_<UTC>.json                     # live run log per invocation (resume ledger)
```

**Why inside `<player_key>/seasons/<YYYY>/`:** existing base tools stay byte-compatible (`store.load/save` still operate on the base manifest, `store.iter_class` still reads class manifests, `portrait_slots.stored_portrait_ids()` still sees one base manifest per player and ignores folders without a root `manifest.json`). The global `seasons/<YYYY>/plan.json` gives the season-wide planning/review/run record; `store.iter_class` never treats `seasons/` as a player because it has no `manifest.json`.

**Approved season manifest (`seasons/<YYYY>/manifest.json`) schema v1:**
```json
{
  "schema_version": 1,
  "kind": "season_portrait",
  "season": 2035,
  "player_key": "pg1325",
  "pgid": 1325,
  "name": "Jalen Coker",
  "position": "WR",
  "person_kind": "generated",
  "release_eligible": true,
  "team": {"abbr": "CAR", "jersey_number": 18},
  "age": 27,
  "portrait_id": 6001,
  "base": {"path": "data/portraits/pg1325/normalized.png", "sha256": "...", "source_kind": "generated"},
  "prior": {"season": 2034, "portrait_sha256": "...", "manifest": "seasons/2034/manifest.json"},
  "appearance_before": {"hair_texture": "coily", "hair_length": "short", "hair_style": "short locs",
                        "hair_color": "black", "facial_hair": "short trimmed beard",
                        "jewelry": ["thin silver chain"], "age": 26},
  "appearance_after":  {"hair_texture": "coily", "hair_length": "short", "hair_style": "short locs",
                        "hair_color": "black", "facial_hair": "stubble",
                        "jewelry": ["thin silver chain"], "age": 27},
  "plan": {
    "jersey": {"changed": false, "from_team": "CAR", "to_team": "CAR", "number": 18},
    "hair": {"action": "keep", "rule": "HOLD", "reason": "..."},
    "facial_hair": {"action": "step_down", "rule": "FACIAL_STEP", "from": "short trimmed beard", "to": "stubble"},
    "jewelry": {"action": "keep", "tier": 1, "gate": {"position": "skill", "overall": 84,
                  "popularity": 58, "swagger": 0.55, "allowed_max_tier": 1}, "from": ["thin silver chain"], "to": ["thin silver chain"]},
    "age_up": {"action": "none", "from_age": 26, "to_age": 27, "threshold_age": 32, "reason": "below_threshold"}
  },
  "prompt_sha256": "...",
  "passes": [{"kind": "facial_hair", "rule": "FACIAL_STEP", "route": "comfyui", "sha256": "..."}],
  "route": "comfyui",
  "backend": "comfyui",
  "attempt": 1,
  "approval": {"eyeball": "ok", "note": "", "approved": true, "at": "2026-...Z"},
  "portrait_sha256": "...",
  "updated_at": "2026-...Z"
}
```
Unknown/future fields survive a load/save round trip (reuse `store`'s style). The approved `seasons/<YYYY>/manifest.json` is replaced only on a deliberate re-review (a new attempt + `mark --ok`); a later season never edits an earlier year's folder. `attempts/<NN>/attempt.json` keeps prompt, seed, route/backend, backend config hash, input hashes, output sha and error/qa so every approval has a complete trail.

**Migration/adoption (U1):**
- Existing base folders with `manifest.json` need no rewrite. On the first seasonal plan for season `N`, `season_store.base_reference(key)` returns the immutable base image: `normalized.png` if present, else the entry-approved `portrait.png`, else `source.*`, else `needs_base`. It never modifies `source.*`.
- A base manifest's optional `appearance_state_v1` is adopted as `appearance_before` for the first planned season. If absent, U2 initializes it deterministically from the base manifest + context (using `headshot_appearance_generator`/`likeness_hair` vocabulary and the existing `pick_hair`/style tables where possible) and records `state_source: "inferred_from_base"` in the plan. Nothing is written to the base manifest by default; only an explicit `migrate --write-state` may add `appearance_state_v1`.
- Existing `portrait_id`, `class_season` and `slots_<season>.json` stay authoritative; the base slot never changes between seasons. Existing class packs (`pack_<class_season>`) and the new seasonal packs (`pack_season_<YYYY>`) are separate; `portrait_slots.pack_manifest_owners` already scans all `pack_*` folders, so both reserve IDs.

### 2.3 The immutable base, and what seasonal regeneration is

Seasonal regeneration is **not** "generate a new face". It is an edit chain over the previous approved year (for hair/jewelry/jersey) and the immutable base (for age-up), with every change planned and logged:

```
base (immutable normalized image, generated by Codex subscription base generator or canonical sheet)
  + donor jersey plate / collar aperture (Q5 head-only splice, plate bit-exact)
  + previous approved season (year N-1)                     [if none, base]
  + season context (team, age, position, OVR, popularity, personality)
        │
        ▼  season_policy.plan_player(...)   [pure, deterministic seed]
  SeasonPlan {jersey, hair, facial_hair, jewelry, age_up, prompts, seed}
        │
        ▼  season_runner -> season_backends (codex subscription primary, antigravity fallback, comfyui optional later)
  attempts/NN/portrait.png (+ attempt.json)
        │
        ▼  human review sheet -> mark --ok / --reject
  seasons/<YYYY>/manifest.json + portrait.png (approved, immutable)
        │
        ▼  seasonal install (gated) -> pack_season_<YYYY> -> portrait_pack recipe
  mod_builder build/check -> Mu Test proof -> Mu Base only when JR approves (Q2)
        │
        ▼  full Madden restart loads that season's pack (JR accepted, Q4; Q-Restart research: no proven hot-swap and preloaded slots cannot cover everyone every season — see PORTRAIT_HOTSWAP_RESEARCH.md and §2.8)
```

**Edit passes** (ordered per player, each a separate prompt/attempt record so a failure resumes at the pass):
1. **jersey / base splice (Q5 direction):** the framing difference in the Wave-0 comparison comes from the reference images' jersey proportions. Use the player's **base head** and try swapping it head-only onto the **donor jersey plate/collar aperture** from the original approach (the existing `data/headshots/donors/` plates and passes; see `PORTRAIT_AGING_EXPLORATION.md` Route B "Head only, then splice again" — plate pixels bit-exact, head/neck inpainted inside the collar mask), instead of choosing a rescale framing constant. On a team change, splice the same head onto the new team's donor plate. `legacy` remains the converter default and explicit `madden_portrait` stays refused until this splice is implemented and measured (Q5). Team colors/jersey number come from the snapshot, not guessed.
2. **hair** (optional; only if allowed and drawn by continuity rules): identity-preserving hair edit inside the head region; never changes facial structure or skin tone; keeps texture invariant.
3. **facial_hair** (optional): add/step/trim/remove facial hair within continuity rules; greying only via age-up/grey progression.
4. **jewelry** (optional reroll): add/step jewelry by **size/complexity/quality tier** (silver and gold are the same tier; chains/pendants/wristbands/sleeve; no brand names/logos in data; not over the face; keep collar/NFL shield untouched), gated primarily by personality per §2.4.
5. **age_up** (only when the single early-30s transition fires, §2.5): full identity-preserving age edit from the **immutable base**, using the canonical `03_age_face.txt` prompt with `{TARGET_AGE}` = current age and total delta (never chained incremental aging; `PORTRAIT_AGING_EXPLORATION.md` §2 Route B "always age from the original"). When age-up runs, it is the last pass and replaces the hair/facial-hair baseline only where the age edit is allowed to show age-appropriate greying; the locked canonical anchors still apply. For canonical principals, use the approved `30s` sheet instead of generating a new face.

If no pass fires (same team, hair/facial-hair hold, jewelry keep, same age band), the player is reported `unchanged` and the prior approved image is reused for the season (no wasted GPU calls); an approved season manifest is still recorded as `carry_forward: true` with a pointer to the prior sha so the season's roster is complete. If only jewelry changes and the player is ineligible/never allowed jewelry, no generation call is made.

### 2.4 Seasonal planner (`season_policy.py`) — deterministic and continuity-aware

**Determinism/resume:** every player's draw uses
`seed = int.from_bytes(sha256(f"portrait-season:{PLAN_VERSION}:{season}:{player_key}:{CONFIG_HASH}").digest()[:8], "big")`.
Planning is pure (no file/network/db writes) and idempotent; `plan.json` records `plan_version`, `config_hash`, `season` and per-player `seed` + rule ids. Re-running `plan` with the same inputs produces byte-identical decisions; `--replan-reason` requires an explicit `--new-attempt` (no silent change).

**Initial appearance state (when no `appearance_state_v1` and no prior season):**
- Prefer the base manifest's recorded state if present (added by `migrate`/entry).
- Else infer deterministically from the base image metadata/source if available; else use a small seeded draw from existing hair/skin vocabulary (`hair_texture` from skin-tone-weighted tables, `hair_length`/`style` from age- and texture-appropriate styles, `facial_hair` from age-gated table, `jewelry: []`). Record `state_source` and never treat it as a face change.

**Hair continuity rules** (axis-separated; **texture is immutable**, like the likeness compiler's per-axis streams):
- Axes: `hair_texture` ∈ `{straight, wavy, curly, coily}` (never changes across seasons); `hair_length` ∈ `{bald, buzz, cropped, short, medium, long}`; `hair_style` (a style within the texture/length family, vocabulary from `likeness_hair`/`likeness_pools.json`, e.g. `short locs`, `tapered afro`, `short crew cut`, `shoulder-length locs`); `hair_color` (natural color; grey progression only with age).
- **Max one length step per season**, and only with probability `P_HAIR_CHANGE` (default 0.12), from a transition matrix: `buzz ↔ cropped` (one step), `cropped ↔ short`, `short ↔ medium`, `medium ↔ long`; **no jump > 1 step**, so buzz→shoulder-length dreads (buzz→cropped→short→medium→long is five steps) is impossible in one offseason. Style changes within the same length family are allowed at the same probability (e.g. short locs → short twists is a family-adjacent style, but locs never become straight hair or braids overnight); a style family lock (`locs`/`twists`/`braids`) only changes within its own family or starts over from buzz/cropped (shave) — never straight to another texture.
- **Hold is the default:** if the RNG draw is above the gate, `action: keep`. Optional clamps: `--no-hair-change`, `--lock-canonical-anchors`.
- **Age gates:** styles filtered through `HAIR_AGE_GATE`/`likeness_hair.styles_for`; from age 30+, a low-probability `hairline: receding` / greying progression may apply during age-up only (never a full style reset); under 22 no hereditary balding forced.
- **Canonical principals:** if the character bible declares a locked hair anchor (e.g., Crawford "the same cut at every age"), the planner returns `keep` with `rule: CANONICAL_ANCHOR` unless the age-up sheet stage is the explicit change.

**Facial-hair continuity rules:**
- States in order: `clean` → `stubble` → `mustache`/`goatee` → `short_beard` → `full_beard` (with `goatee`/`mustache` as the intermediate of `short_beard`; `clean` and `stubble` at the bottom). **At most one step up or down per season**, probability `P_FACIAL_HAIR` (default 0.18); no `full_beard → clean` in one year (`full_beard → short_beard → stubble/clean` needs at least three seasons). Under 18: `clean` (age gate). Hold default. Grey flecks only via age-up or age>=33 slow fade; canonical bible anchors override (Crawford clean-shaven in Book One, goatee/mustache from twenties).
- A `facial_hair` change and a `hair` change are independent draws (different sub-streams of the same player seed), so one can change while the other holds.

**Jewelry gating and reroll (JR answered 2026-12-16, Q-Jewelry):**
No jewelry exists in the current repo (S11). **Material/metal is NOT a tier: silver is in the same tier as gold.** Tiers are about **size / complexity / quality** — from a basic chain up to a specced-out custom piece (Johnny Dang style described plainly in prompts; no brand names or logos in data). **The gate is primarily player personality**; position/overall/popularity remain secondary caps/weights, not the main gate.

| Tier | Pool (starter set, metal-neutral; config data) | Meaning |
|---|---|---|
| 0 | `[]` | none |
| 1 | `thin chain` (silver or gold), `black wristband`, `white wrist tape` | subtle, basic chain / simple accessory |
| 2 | `chain with small pendant` (silver or gold, e.g. small cross), `team-color wristband`, `arm sleeve`, `medium chain (silver or gold)` | visible, more presence/complexity |
| 3 | `thick chain (silver or gold)`, `layered chains (any metal mix)`, `medallion pendant`, `statement/custom pendant piece` | statement/iconic, highest size/complexity/quality; custom pieces welcome, no brand names |

**Gate components — personality is the primary gate; the rest are secondary caps/weights:**
- **Personality gate (PRIMARY):** if persona rows exist (`persona_sliders` + `persona_traits`), `swagger = ((sociability + confidence) / 12) + trait bonus` (bonus for flashy/spotlight traits such as SPOTLIGHT_SEEKER/DIVA/HYPE_MAN/FLAMBOYANT as named by the personality catalog; missing persona → `swagger = 0.35` neutral). **Personality decides whether jewelry is wanted and the tier ceiling**: recommended starter `swagger < 0.40` → cap 1 (basic chain/accessory only, or none by draw); `0.40–0.59` → cap 2; `0.60+` → cap 3 (custom statement piece). Never write persona data.
- **Secondary caps/weights (bound extremes, do not drive the gate):**
  - **Position weight** (by `position_group` from `engines/gm_direction.py`): `QB`/`WR`/`RB`/`CB` weight toward showing off (no hard block at tier 3 for a high-personality player); `TE`/`EDGE`/`LB`/`S` modest weight; `OT`/`IOL`/`DT`/`K`/`P`/`LS` conservative weight (may lower the chance of high tiers, not a blanket tier-1 cap when personality is high).
  - **Overall weight** (from `player_seasons.overall_rating`): below ~70 slightly reduces the upper-tier chance; 80+ no penalty except keeping the gate mostly personality-driven.
  - **Popularity weight** (from `player_seasons.popularity_index`, 0–100; null low): low popularity slightly reduces high-tier chance; 60+ supports the statement tiers.
  - These secondary inputs are multiplicative/soft caps on the draw or max tier, **never the primary reason** a player has or lacks jewelry; the plan log records them separately as `secondary_*` weights so a reviewer sees personality drove the choice.
- **Allowed max tier** = personality cap, adjusted by secondary weights (config data), capped by canonical override if any. `jewelry_roll`: if `allowed_max == 0` → `to = []`; else with probability `P_JEWELRY_REROLL` (default 0.25) pick a new subset from tiers ≤ allowed (1–2 items, seeded); otherwise keep current jewelry when still within the cap, else step down to the highest allowed tier. Continuity: a player does not jump from nothing to tier 3 in one year unless the draw fires with tier 3 allowed; recommended `P_JEWELRY_JUMP` cap (new tier ≤ current tier + 1 per season). Metal (silver vs gold vs mixed) is chosen within the tier by a free seeded draw (no gate on metal). Canonical principals only receive jewelry if their character bible/JR records it; otherwise `[]`.

All gate inputs (personality primary, secondary weights), caps, rule ids and RNG draws are recorded in `plan.jewelry.gate` so a review sheet explains why a player got a chain (or did not).

**Jersey rule:** swap when `team_abbr` or jersey identity changed vs. `appearance_state`/prior season, or when the base portrait's jersey differs from the current team (entry). Same team/number → `changed: false`, no pass unless another pass runs (then the prompt still locks the current jersey). A trade therefore changes the jersey in the new season's portrait; a later trade back changes again.

### 2.5 Canonical age-up policy (JR answered 2026-12-16, Q-Age)

**Only ONE age-up is needed, around the early 30s for now** — a single configurable transition around **age 30–32** (starter default `AGE_UP_AGE = 32`, config data; not the earlier 22/30 sheet bands and not multiple bands). The canonical appearance sheets still exist at `10s` (18), `20s` (22) and `30s` (30) and supply the canonical principals' approved base and `30s` images (`02_deage_face.txt`/`03_age_face.txt` are prompt building blocks, not a multi-band schedule):

- **Trigger**: `age_up.action = "full"` once, when the player's current season age crosses the configured early-30s threshold (`age >= AGE_UP_AGE`, default 32, configurable 30–32) **and** he has no prior approved post-transition state (`appearance_after.age_up_done` false / no approved aged variant). `age_up` is never applied twice; after the single age-up the face stays at that approved aged state (hair/jewelry/jersey remain season-specific). New players entering at or above the threshold get their first base portrait at current age (their own one transition is already behind them) rather than a generated age edit from a stranger's base.
- **No incremental chaining:** when `full`, generate from the immutable base image using the canonical `03_age_face.txt` prompt with `{TARGET_AGE}` = current season age and total years (`age - base_age`), exactly Route B of `PORTRAIT_AGING_EXPLORATION.md`; do not feed last year's aged output back as the age source. Identity/skin-tone checks recorded in that exploration are optional gates; the human review gate is the acceptance bar.
- **Canonical principals:** their approved sheet already includes a `30s` variant (e.g. `crawford_base_30s`, `davis_base_30s`, `franklin_base_30s`); when a canonical cast player crosses the threshold, prefer staging/selecting the approved `nfl_portrait_30s`/`base_30s` sheet rather than generating a new face (`tools/portrait_cast.py` owns sheet ingest), and still record the year's manifest. This preserves "approved reference image is canon" (cast README).
- **Q8/D8 note:** this single early-30s canonical appearance-sheet policy is **not** a reopening of D8's experimental aging-band question (Q2/Q3), which stays held.
- **Population (Q-Pop):** in this local personal project every player is regenerated every season and ages through the one transition; real-person rows stay `release_eligible=false` and local-only (Q6), never in a shared/released `.fbmod`.

### 2.6 Generation backend adapters (Codex subscription primary, subscription fallback, ComfyUI optional later, no paid tokens)

**JR answered 2026-12-16 (Q-Base/Q-Comfy):** base headshots are **not** seeded from the CFB save; they are generated with the recent Headshot generator session approach — prompt profiles + `tools/headshot_batch_codex.py` using the **Codex subscription image tool** (`gpt-image-2.5-sunburst`; no paid API keys/tokens), RGBA PNG outputs/manifests and picker review. CFB 27 draft classes supply the players, and their base headshots can be generated ahead of the canonical Madden franchise or while it sims through 2033. **Primary backend for now = Codex subscription image tool; fallback = Antigravity subscription + Nano Banana 3; local ComfyUI optional later (not primary).** `headshots/portraits/season_backends.py` owns the adapter layer; it does **not** reuse `headshots/local/backends.py`'s paid/legacy paths or `generate_headshot` default route. Proposed interface:

```python
@dataclass(frozen=True)
class PortraitRequest:
    kind: str                 # "jersey" | "hair" | "facial_hair" | "jewelry" | "age_up"
    prompt: str
    ref_images: list[bytes]   # ordered: base/previous portrait, optional team jersey ref
    size: tuple[int, int] = (896, 1152)
    seed: int | None = None
    config: Mapping[str, Any] = field(default_factory=dict)

class PortraitBackend(Protocol):
    name: str
    def available(self, config) -> bool: ...
    def generate(self, request: PortraitRequest) -> bytes: ...

BACKEND_REGISTRY = {"codex": CodexSubscriptionBackend, "antigravity": AntigravityEditBackend, "comfyui": ComfyUIEditBackend}
PAID_OR_UNSUPPORTED_ROUTES = {"openai", "gemini", "gemini_api", "google", "paid"}
```

- **`codex` (`CodexSubscriptionBackend`, PRIMARY for now):** the Codex subscription image-tool route (`tools/headshot_batch_codex.py` pattern, model `gpt-image-2.5-sunburst`): a configured external command/session wrapper writes the reference image(s), prompt profile and output directory, returns one RGBA PNG, and records route/backend provenance; it never uses a paid OpenAI/Gemini API key or token (only the subscription route's own quota). RGBA PNG outputs + manifests + picker review are the same conventions as the recent Headshot generator session. Also used for base headshot generation when a player has no base (Q-Base: no CFB-save appearance seeding; bases can be generated ahead of the franchise or while it sims through 2033; canonical cast uses approved appearance sheets).
- **`antigravity` (`AntigravityEditBackend`, fallback):** runs the offline Antigravity subscription route used for the canonical appearance sheets and college-women batch: a configured external command (like `BrowserBackend`'s `command` + `out_dir` + `MU_BROWSER_REF_PATH` pattern or a dedicated wrapper around `tools/agy_batch.sh` / an Antigravity session using the built-in image edit with model `nano-banana-3`), writes the reference image(s) to `out_dir`/`ref_path`, waits for one new image, returns bytes; `seed` may be accepted/ignored as the subscription session is non-deterministic, and the review gate is the acceptance bar (D6 of the done plan). It never invokes `GEMINI_API_KEY`, `google.genai`, `gemini-nano-banana-2.1`, OpenAI or any paid image API; configs naming a paid route are refused before any call. Route/backend provenance records `antigravity` + `nano-banana-3`.
- **`comfyui` (`ComfyUIEditBackend`, OPTIONAL LATER, not primary):** talks to local ComfyUI (`COMFYUI_HOST`, default `http://localhost:8188`) using the same REST calls as `headshots/local/backends.py:539` (`/upload/image`, `POST /prompt`, history poll, `GET /view`), taking a **configured edit workflow** (config supplies `workflow` JSON/template with node-id mappings for prompt/positive, input image(s), mask if used, seed, output node, `host`, `timeout`, `poll`, optional `negative_prompt`). The workflow must be an instruction/identity-preserving edit or inpainting graph; it stays an optional later route per JR's Q-Comfy answer, not the default. The adapter validates response bytes decode as an image, enforces timeouts, and never writes outside the attempt folder. A missing config or unavailable server raises `SeasonBackendError` and the runner falls back per route policy.
- **Fallback policy:** default route order per pass `("codex", "antigravity", "comfyui")` — Codex subscription primary, Antigravity + Nano Banana 3 subscription fallback, local ComfyUI only if enabled/configured later. Fallback happens on backend unavailable/error/timeout/invalid image, or when `--backend` is explicit; a human `qa: reject` re-runs the attempt on the same route by default (one retry on the next backend with `--fallback-on-reject`), never silently. All routes are subscription/local cost only ($0 paid API tokens); usage ledgers follow `tools/agy_batch.sh` / the Codex subscription quota rules.
- **Prompt templates:** `headshots/portraits/season_prompts.py` (U3) holds the pass prompt templates (base headshot prompt profiles, head-only donor-plate splice/jersey, hair edit, facial-hair edit, jewelry edit by tier, single early-30s age-up using the canonical `03_age_face.txt` semantics) with strict “preserve face, skin tone, expression, background/alpha, jersey/NFL shield, plate pixels bit-exact” language and negative lists (no logos/brands/brand names, no extra jewelry unless asked, no hair change unless asked, no face change). Prompts include explicit `from`/`to` appearance state so a reviewer can read the exact intent.

### 2.7 Runner, attempts and resume (`season_runner.py`)

- **`plan`**: builds `data/portraits/seasons/<YYYY>/plan.json` (write atomic once; refuses overwriting an existing plan unless `--force-replan` with a new plan id); contains per-player context hash, state before/after planned, passes, prompts, seed, route order, eligibility and `needs_base`/`needs_pgid`/`blocked` flags. `--dry-run` prints without writing; `--only` filters.
- **`run`**: reads the plan (or plans in memory with `--no-plan`), loops players in plan order. For each player:
  - skip if the approved season manifest already exists and `carry_forward`/current (`skipped_approved`) unless `--rerun` / new attempt requested;
  - skip if `attempts/<NN>/attempt.json` has a successful prior attempt for the same plan hash + route and `--resume` (default) — resume never repeats a completed pass; a failed attempt is retried only with `--retry-failed` or on an explicit `--rerun`;
  - for each pass, call backend with the current image as reference (plus base/jersey ref), write `attempts/<NN>/pass_<k>.png` atomically, record sha/router/prompt; on completion promote the newest successful attempt as the current candidate for review (write `seasons/<YYYY>/<key>`? No — keep attempts; review reads latest successful attempt; approval writes `seasons/<YYYY>/portrait.png` + manifest);
  - per-player failure is logged, does not abort the season (exit 1 if any failed); live runs write `seasons/<YYYY>/run_<UTC>.json` with counts and per-key results (planned/ran/skipped/failed), never approvals, never `portrait_id` changes.
- **`review`**: builds static HTML sheet `data/portraits/seasons/<YYYY>/review.html` with one card per player: prior approved portrait (or base) beside the latest candidate attempt, context/state before/after, planned change reasons, gate numbers for jewelry, pass provenance (route/backend/prompt sha) and exact `mark` command/IDs. Missing images labelled; no server.
- **`mark`**: `python3 -m tools.portrait_season mark --season N --key K --ok|--reject [--note ...] [--attempt NN]`. `ok` promotes that attempt's image + approved season manifest atomically (and only then is it installable); `reject` records `qa.eyeball="reject"` on the attempt only, leaving prior approved season manifest untouched and making the candidate re-runnable with a new attempt number. Invalid key/verdict changes nothing. Human gate stays JR's (the runner/CLI never auto-approves).
- **Status**: prints season ledger counts and per-key state (planned/attempted/approved/rejected/missing base) for resuming.

### 2.8 Seasonal DDS install and pack (`install.py` / `portrait_pack.py` extensions, gated)

- Seasonal install (`headshots/portraits/install.py` extension, e.g. `install_season(season, *, dds_root, library, snapshot, ...)` and CLI `--season-source`):
  - reads all approved `seasons/<season>/manifest.json` (or for an as-of-season cumulative pack, latest approved ≤ season per `portrait_id`), requires `installable(manifest)` (approved season manifest), `portrait_id` already assigned by the base slot allocator (never assigns a new slot per season, Q7);
  - for each, converts approved `seasons/<season>/portrait.png` through `to_portrait(..., frame_profile=...)` with the same default `legacy` and measured-gate rules (Q5 direction: base head swapped head-only onto donor jersey plates/collar aperture, plate bit-exact, instead of a rescale framing constant; `legacy` stays default and explicit `madden_portrait` stays refused until that splice is implemented and measured), writes `data/headshots/dds/players/pack_season_<season>/<portrait_id>.dds` and `portrait_manifest.csv` with the existing columns `portrait_id,dds_file,player_key,name,season` in `pack_season_<season>` (starts with `pack_` so `portrait_slots.pack_manifest_owners` and `install._pack_manifest_ids` see it automatically);
  - refuses any row whose `release_eligible` is false unless `--local-only` is explicit (local-only pack is never a released `.fbmod`; Q-Pop's every-season everyone regeneration is the local personal project, and Q6's real-photo/shared-pack exclusion still applies), validates duplicates/coach block/generic/reserved exactly as existing install modes; dry-run writes nothing; idempotent;
  - **does not build or install an `.fbmod`**.
- Pack recipe (`tools/portrait_pack.py` extension): `build_pack(..., source="season")` (CLI `--source season`) reads `pack_season_<season>/portrait_manifest.csv`, records `"season_source": "season"` (plus existing `"season": N`) in the recipe and uses a distinct default slug `portrait_pack_season_<season>` so it can never overwrite the class pack recipe; all existing validation (512² BC3 DDS, library, duplicates, blocked, cross-season recipe refusal, no pack call) unchanged.
- Release/restart runbook: `portrait_pack build` → `mod_builder build` → `check` → install `Mu Test` → in-game proof on `ROSTER_LIST`/`PLAYER_CARD` → **only after ALL portrait work is complete and JR approves (Q2)** install to `Mu Base`; then **fully restart Madden** so it reloads the current `assetlibrary_playerportraits_brt` texture set. Every pack write posts a NOTICE with sha256/version; manager closed requirement unchanged.
- **Q-Restart research result (2026-12-16, [`PORTRAIT_HOTSWAP_RESEARCH.md`](../reference/PORTRAIT_HOTSWAP_RESEARCH.md); pending JR's final choice in §8):**
  - **Dynamic presentation's no-restart is not runtime texture hot-swapping.** That static `.fbmod` ships all network/theme variants as pre-existing distinct assets at launch; Madden's native graphs (`CurrentTheme`, away-team ID, weekday/time holiday predicates) select among the assets already loaded at startup. No pack, `.fbmod` or texture file is replaced while Madden runs. Initial process restart is still required to load a newly installed pack (`DYNAMIC_PRESENTATION_RESEARCH.md`; `DYNAMIC_PRESENTATION_HANDOFF.md`; `MADDEN_MEMORY_HOOKS_RESEARCH.md` §1–2.2).
  - **True portrait hot-swap** (replace the installed `.fbmod`/applied `ModData` texture or a slot's DDS while Madden runs and have the card reload it on a screen change) is **unproven**, has no supported hook in MMC/Frosty (data-only staging loaded by the game at launch; MMC install requires the manager/game closed), and external save edits are ignored while a franchise is loaded (RAM authority; exit to Franchise List + reload is the proven file-edit boundary, ~30 s, no full process restart). A minimal `CAREER-TUNE-*` clone PC experiment is specified in `PORTRAIT_HOTSWAP_RESEARCH.md` §4 to settle it.
  - **Preloading seasonal variants into unused portrait slots cannot hold everyone-every-season.** Library: 5,365 BRT entries incl. `plpo_Blank` (5,364 positive IDs), 1,111 generic/shared IDs (never allocatable, Q7), 76 blocked IDs, 1 coach-block collision → **4,177 usable named IDs** (3,995 unambiguous paths for `portrait_slots`). On the 2026-11-13 `CAREER-MU2026` capture (3,238 players / 2,951 unique player IDs; coaches share the numeric space; 3,040 unique live IDs), **1,454 usable IDs are free (1,341 allocator-eligible unambiguous)**, ~1.3–1.45k on the brief's 3,325-player/3,038-unique-ID 2026 save. One unique texture per (player, season) is required because each BRT ID holds one texture; **one season for everyone (≈3,038 unique players / 3,325 players) needs ≈3k distinct slots — already ~2× the free pool — and 2 seasons for everyone needs ≈6.1–6.7k > the entire 5,364-ID library**; 4 seasons ≈ 11.4k (matches prior Route A′ math). Only a small subset fits (e.g. ~1,341 players × 1 extra slot, ~670 × 2 seasons, ~335 × 4). Retired-player slots can be reused once no live player/coach points at them and they are not reserved, but turnover frees only hundreds/year (not ~3,000/year) and those slots are also the new-player/class allocation pool; generic/shared-ID players cannot get a unique seasonal face without an allocated named slot (never a generic retexture, Q7); new IDs remain unsupported (R4).
  - **Alternating slot scheme + `PLYR_PORTRAIT` save edit + reload:** technically possible only for a capped subset with spare named slots preloaded in the already-installed pack (A/B alternation; season N→N+1 switches the save field and exits to Franchise List + reloads the tile, no full restart). It **does not eliminate the per-season restart for Q-Pop everyone-every-season**, because every season's new textures for everyone still require a new pack install/restart; it can at best preload 2 (or a few) seasons for a small subset. Also conflicts with the current Q7 policy "a player's slot is fixed for life after allocation" if adopted for those players.
  - **Decision (JR, 2026-12-16, board M-5274; accepted the recommendation):** keep the **per-season portrait pack + full Madden restart (same-slot Route B)** as the baseline for Q-Pop; treat true hot-swap as unproven/not supported; no hot-swap or preloaded-slot PC experiment is needed (`PORTRAIT_HOTSWAP_RESEARCH.md` §4 stays optional research notes). The recommendation is recorded in `PORTRAIT_HOTSWAP_RESEARCH.md` §3 and §8 Q-Restart is **answered**.
- **Q2 gate (confirmed 2026-12-16):** U5 builds the mechanisms and tests with synthetic data; it must not build or install a real pack or touch `Mu Base` until JR gives the go-ahead after **all** portrait work is done. Every `Mu Base` install needs JR's word. No seasonal pack is generated in this proposal session.

---

## 3. Risks and unknowns

| # | Risk or unknown | How we find out | If it goes wrong |
|---|---|---|---|
| R1 | **Base source / Q-Base — answered 2026-12-16:** no CFB-save appearance seeding. Base headshots are generated with prompt profiles + `tools/headshot_batch_codex.py` (Codex subscription `gpt-image-2.5-sunburst`), RGBA PNG/manifests + picker review; CFB 27 draft classes supply players and their bases can be generated ahead of the franchise or while it sims through 2033; canonical cast uses approved sheets. | Generate entry bases per that flow before the seasonal run; verify generated bases exist for every target (`needs_base` otherwise). | Generate the missing base first with the base generator; never substitute a CFB save render or a generated stranger in a seasonal pass. |
| R2 | **Identity drift across edits** (each year's hair/jewelry/jersey edit subtly changes the face or skin tone). | Human review sheet every year + optional identity/skin-tone gate later; keep base/previous images as references and explicit preserve prompts; limit single-step changes. | Reviewer rejects the attempt; re-run from the immutable base/prior approved image with a simpler pass; the prior approved year remains installed. |
| R3 | **Continuity looks mechanical or unrealistic** (probabilities feel like a slot machine, or players change every year). | Default probabilities low (hair 0.12, facial hair 0.18, jewelry 0.25) with hold default; deterministic seed; plan logs reasons; JR tweaks config after one class/season sample. | Config values are data; set `P_*` to 0 to freeze a dimension; canonical anchors always override. |
| R4 | **Jewelry style/realism** has no existing pool and could look uncanny or clash with the jersey/NFL shield or real-world brands. | **JR answered 2026-12-16:** material is not a tier (silver = gold); tiers by size/complexity/quality, personality-primary gate, position/OVR/popularity secondary; starter pools in §2.4; prompt keeps collar/shield untouched, no logos/brand names; review gate. | Drop jewelry (`--no-jewelry`), adjust config pools/tiers, or remove from canonical cast; regenerate only affected attempts. |
| R5 | **Codex subscription image tool availability/quota and Antigravity fallback** (local ComfyUI optional later). | **JR answered Q-Base/Q-Comfy:** Codex subscription image tool primary (`gpt-image-2.5-sunburst`); Antigravity + Nano Banana 3 subscription fallback; record route/quota metering; local ComfyUI only if configured later. | Fall back to Antigravity subscription (or ComfyUI later) for that batch; stop on quota exhaustion and resume next window; never call a paid API. |
| R6 | **Antigravity fallback is subscription-session based and non-deterministic/unmetered by seed**; batch quota/session limits. | Use `tools/agy_batch.sh` metering; one image per isolated session as in the appearance sheets; record route; review gate. | Run smaller batches; stop on quota exhaustion and resume next window; fall back to Codex subscription or optional ComfyUI when available. |
| R7 | **Per-season pack size / game launch regressions** (a full league pack grows; EA build updates move portrait textures). | Wave-0 library map and build update checks; `mod_builder check`; pack test in `Mu Test`; restart test. | Rebuild library/pack at the new build; keep previous season pack receipt; do not install `Mu Base` without JR's approval. |
| R8 | **Q2 gate confirmed; Q5 direction recorded:** no pack build/install until all portrait work is done and JR approves; Q5 directs base heads swapped head-only onto donor jersey plates/collar aperture (plate bit-exact) instead of a rescale framing constant; `legacy` stays install default and `madden_portrait` stays refused until the splice is implemented and measured. | Enforce code-level gates (`--dry-run`, release checks, `framed_profile` refusal) and board NOTICE; implement/measure donor-plate splice before changing defaults. | No accidental pack; keep `legacy` output and refuse explicit provisional framing (tests pin). |
| R9 | **Real-people likeness / Q6:** Q-Pop regenerates every season for everyone in this local project, so real players' photos/likenesses could accidentally enter a shared/released pack. | `person_kind`/`release_eligible` required field; seasonal install refuses non-eligible rows by default; pack builder refuses unknown eligibility; local-only mode clearly marked and never released. | Strip non-eligible rows from release pack; keep real persons local-only. |
| R10 | **Old Gemini paths retired 2026-12-16** (`GEMINI_API_RETIREMENT_PLAN`, D49); keep seasonal code off any paid route. | Seasonal code never imports paid clients; tests assert `season_backends` has no paid route/key; Codex subscription/Antigravity/Nano Banana 3/ComfyUI only. | Refuse paid-route configs before any call; keep runner CLI-only until wired by a later approved unit. |
| R11 | **Storage/migration collision** with existing `store.iter_class`/`portrait_slots` when adding `seasons/` under `data/portraits`. | Root `seasons/` has no `manifest.json`; tests create a scratch `MU_PORTRAIT_DIR` and run existing `review`/`install`/`slots` against a tree with seasonal folders; `pack_season_*` is scanned by `pack_*` prefix. | Keep year data under `<player_key>/seasons/`; if any scanner trips, adjust only `season_store`/ignore guard without changing existing base files. |
| R12 | **Approval history / regeneration destroys an approved year.** | Approved season manifests are immutable; rejected attempts never overwrite them; promotion only via `mark --ok`; tests assert byte-identity of prior approved year after rerun/reject. | Restore from the approved `seasons/<YYYY>/portrait.png`; attempt files keep rejected history. |

| R13 | **Per-season restart vs hot-swap/preloaded slots (Q-Restart):** true runtime texture/ModData hot-swap is unproven/unsupported; preloaded distinct slots cannot fit everyone-every-season (≈1.3–1.45k free usable named IDs vs ≈3k unique players per season; 5,364 positive IDs total; new IDs R4 unsupported; generic/shared forbidden Q7). | Research complete in `PORTRAIT_HOTSWAP_RESEARCH.md`; **JR answered 2026-12-16 (board M-5274): accepted per-season pack + full Madden restart (same-slot Route B); no hot-swap/preload PC experiment needed.** | Per-season pack + full Madden restart is the baseline; no no-restart swap is promised. |

**Spike first (offline, no PC/paid API):** build `season_policy.plan_player` + `season_store` against synthetic fixtures and one synthetic test season plan; review the deterministic rules table with JR before any PC generation. Wave 0/PC check: base generation via Codex subscription (`tools/headshot_batch_codex.py`, `gpt-image-2.5-sunburst`) for the first sample; Antigravity + Nano Banana 3 fallback; ComfyUI optional later. Q-Base/Q-Comfy answered (no CFB-save appearance seeding); Q-Restart PC test brief is in `PORTRAIT_HOTSWAP_RESEARCH.md` §4 if JR authorizes it.

---

## 4. Tests (synthetic, no live DB, no network/GPU/model)

- `tests/test_portrait_season_store.py` — year-keyed paths/manifest round trip, attempt numbering, rejected attempt never overwrites approved year, atomic promotion, `seasons/` root ignored by `store.iter_class`/`portrait_slots`, base reference selection, `appearance_state_v1` migration, invalid/escaping keys and seasons refused.
- `tests/test_portrait_season_policy.py` — deterministic seed/plan idempotence; hair texture invariant and max ±1 length step (buzz→long impossible in one year; holds by default); style family lock; facial-hair ±1 step and age gates/clean under 18; canonical anchors override; **personality-primary jewelry gate** (silver/gold same tier; tier = size/complexity/quality; high-personality low-OVR player can reach statement tier; low-personality high-OVR star is capped; missing persona neutral); no brand names in data; **single early-30s age-up** (configurable threshold 30–32, default 32; fires once only from immutable base, no 22/30 band edges, no chain); jersey/donor-plate splice change on trade/same-team non-change; carry-forward no-pass path; `--no-*` toggles; every-season playable for every population kind under Q-Pop.
- `tests/test_portrait_season_backends.py` — fake command/HTTP adapters for Codex subscription primary (gpt-image-2.5-sunburst, RGBA PNG return, no paid key/token use), Antigravity + Nano Banana 3 fallback (newest image, metering), optional ComfyUI edit workflow (upload/prompt/history/view, timeout, invalid image, missing server → fallback error); rejects paid route names (`openai`, `gemini`, `gemini_api`), never touches `GEMINI_API_KEY`/`genai`; fallback order codex→antigravity→comfyui (only if enabled) on failure; explicit backend selection; provenance fields.
- `tests/test_portrait_season_runner.py` — plan/run/dry-run writes nothing; resume skips approved and completed attempts, retries failed with `--retry-failed`; per-player failure doesn't abort season and exit codes; review sheet contains both images and planned reasons; `mark --ok` promotes, `--reject` leaves prior approved untouched, invalid key/verdict no-op; runner never approves.
- `tests/test_portrait_season_install.py` — approved season manifest → DDS `pack_season_<N>/<id>.dds` + CSV with season column, 512² BC3; unapproved/rejected skipped; `release_eligible=false` refused unless `--local-only`; slot validated against library/snapshot (coach block/generic/live ID refused), never reallocates slot; legacy default and explicit `madden_portrait` refused while the Q5 donor-plate splice is unmeasured; idempotent second run byte-identical; `--dry-run` writes nothing.
- `tests/test_portrait_pack.py` (extended) — `--source season` reads `pack_season_<N>`, distinct default slug/recipe season_source, all existing fail-closed checks retained; no build/install call.
- Existing portrait suites remain green (`tests/test_portrait_*.py` + `tests/test_portrait_pack.py` etc.); run `pytest -m "not integration" tests/test_portrait_season_*.py tests/test_portrait_*.py`.

---

## 5. Work breakdown

Shared files (orchestrator only): `PROJECT_SPEC.md`, `CLAUDE.md`, this plan. Each unit owns its files exclusively; no two units edit the same file in a wave.

### U1: Year-keyed season store and migration

- **Owns:** `headshots/portraits/season_store.py` (new), `tests/test_portrait_season_store.py` (new)
- **Reads:** `headshots/portraits/store.py`, `normalize.py`, `passes.py`, `tools/portrait_slots.py`, `tools/portrait_cast.py`
- **Depends on:** none
- **Done when:** `player_season_dir(key, season)`, `season_dir(season)`, `load_manifest`, `save_attempt`, `promote_approved`, `latest_approved(key, season)`, `base_reference(key)`, `iter_season(season)`, and `appearance_state_v1` migration helpers implemented; paths and schemas match §2.2; existing `store.iter_class`/`stored_portrait_ids` ignore `seasons/`; tests green.

### U2: Pure seasonal planner (continuity, jewelry, age-up)

- **Owns:** `headshots/portraits/season_policy.py` (new), `headshots/portraits/season_context.py` (new), `tests/test_portrait_season_policy.py` (new)
- **Reads:** `headshots/likeness_hair.py`, `headshots/likeness_pools.json`, `headshots/headshot_appearance_generator.py`, `docs/canonical_profiles/appearances/README.md` + `characters/*/manifest.json`, `docs/reference/PORTRAIT_AGING_EXPLORATION.md`, `PROJECT_SPEC` §2.5, `db/migrations/2027_01_09_personas.sql`
- **Depends on:** U1 (`season_store` types only)
- **Done when:** `plan_player(context, prior_state, *, season, config)` returns the exact `SeasonPlan` JSON shape in §2.2/§2.4; deterministic seed; all rule tables (hair/facial-hair/jewelry/age-up/jersey) implemented and tested; context loader handles missing persona/snapshot fields fail-soft with recorded reasons; no writes.

### U3: Seasonal prompts and backend adapters

- **Owns:** `headshots/portraits/season_prompts.py` (new), `headshots/portraits/season_backends.py` (new), `tests/test_portrait_season_backends.py` (new)
- **Reads:** `headshots/local/backends.py` (ComfyUI REST mechanics at `:539`, `BrowserBackend` pattern at `:781`), `headshots/local/generator.py`, `tools/agy_batch.sh`, `docs/canonical_profiles/appearances/prompts/03_age_face.txt`/`06_nfl_portrait.txt`/`07_uniform.txt`, `docs/canonical_profiles/appearances/README.md`
- **Depends on:** U2 (`PortraitRequest`/pass kinds)
- **Done when:** `ComfyUIEditBackend` configures workflow JSON/template and talks to local ComfyUI with timeout/error handling; `AntigravityEditBackend` runs a configured subscription command/session and returns one new image; `PAID_OR_UNSUPPORTED_ROUTES` refused; prompts build per pass; tests use a fake HTTP server/command only.

### U4: Runner, review sheet, CLI

- **Owns:** `headshots/portraits/season_runner.py` (new), `headshots/portraits/season_review.py` (new), `tools/portrait_season.py` (new), `tests/test_portrait_season_runner.py` (new)
- **Reads:** `headshots/portraits/review.py`, `tools/portrait_batch.py`, U1–U3 interfaces
- **Depends on:** U1, U2, U3
- **Done when:** CLI supports `plan`, `run`, `review`, `mark`, `status` with `--season`, `--snapshot`/context, `--only`, `--limit`, `--backend`, `--backend-config`, `--dry-run`, `--resume`, `--retry-failed`, `--rerun`; resume/attempts/immutability tests pass; review sheet HTML static; no approvals written except explicit `mark --ok`.

### U5: Seasonal DDS install and pack source (gated)

- **Owns:** `headshots/portraits/install.py`, `tools/portrait_pack.py`, `tests/test_portrait_season_install.py` (new), `tests/test_portrait_pack.py` (extend)
- **Reads:** existing `install.py` / `portrait_pack.py` tests, `tools/portrait_slots.py` `pack_manifest_owners`, framing rules (`framing.py`)
- **Depends on:** U1 (season manifests), U4 (`mark --ok` approved output); existing base tests must remain green
- **Done when:** `install --season-source` writes `pack_season_<season>` DDS/CSV with `release_eligible` and slot validation; `portrait_pack build --source season` recipe path works on synthetic DDS; Q5 legacy default/madden refusal intact; no pack/harness call; tests green.

### U6: PC sample run and release runbook (PC/JR — not in this offline proposal)

- **Owns:** `docs/reference/SEASONAL_PORTRAIT_PIPELINE.md` (new run report), `docs/CLOSE_OUT_CHECKLIST.md` P8-15 notes (only after JR approval)
- **Reads:** `docs/reference/MOD_BUILDING.md`, `MADDEN_PILOT.md`, `DYNAMIC_PRESENTATION_HANDOFF.md` install conventions, `P8_15_ONE_PORTRAIT_SPIKE.md`
- **Depends on:** U1–U5, JR's answered Q5/Q-Base/Q-Jewelry/Q-Comfy/Q-Age/Q2 items (recorded 2026-12-16), Wave-0 `player_portrait_library.json` + framing sheet, first real class base portraits, and JR's Q-Restart choice (default per-season pack/restart; optional PC experiment in `PORTRAIT_HOTSWAP_RESEARCH.md` §4)
- **Done when:** one real season's plan/run/review approved by JR; for the first real trial no pack build/install until JR says all portrait work is done (Q2); then `Mu Test` proof, restart note, `Mu Base` only with JR's explicit approval; report records pack sha/version/receipt/restart.

---

## 6. Waves

| Wave | Units | Needs merged first | Why together |
|---|---|---|---|
| 1 (offline) | U1, U2 | — | Store and pure planner are independent except shared plan shape; can merge in parallel then wire |
| 2 (offline) | U3, U4 | U2 for U3; U1+U2+U3 for U4 | Backends only need the planner's pass kinds; runner ties store/policy/backends together |
| 3 (offline) | U5 | U1, U4 | Install/pack source consumes approved season manifests and review marks; touches existing tested install/pack files sequentially |
| 4 (PC/JR) | U6 | U1–U5 + Wave-0 + JR answers (`Q5`, `Q-Base`, `Q-Jewelry`, `Q-Comfy`, `Q-Age`, Q2 gate; Q-Restart default per-season restart, optional PC test per `PORTRAIT_HOTSWAP_RESEARCH.md` §4) | One reviewed real season sample and later a gated pack/restart proof |

**File ownership check (no two units share a path in the same wave):**

| File | Unit |
|---|---|
| `headshots/portraits/season_store.py`, `tests/test_portrait_season_store.py` | U1 |
| `headshots/portraits/season_policy.py`, `headshots/portraits/season_context.py`, `tests/test_portrait_season_policy.py` | U2 |
| `headshots/portraits/season_prompts.py`, `headshots/portraits/season_backends.py`, `tests/test_portrait_season_backends.py` | U3 |
| `headshots/portraits/season_runner.py`, `headshots/portraits/season_review.py`, `tools/portrait_season.py`, `tests/test_portrait_season_runner.py` | U4 |
| `headshots/portraits/install.py`, `tools/portrait_pack.py`, `tests/test_portrait_season_install.py`, `tests/test_portrait_pack.py` | U5 |
| `docs/reference/SEASONAL_PORTRAIT_PIPELINE.md`, `docs/CLOSE_OUT_CHECKLIST.md` | U6 |

No unit edits `docs/in_progress/PORTRAIT_PIPELINE_PLAN.md`, `OPEN_DECISIONS.md`, `PROJECT_SPEC.md`, `CLAUDE.md`, the canonical appearance tree, `headshots/make_headshot.py`/`rookie_headshots.py`/Gemini retirement files, `pipeline/watch_save.py`/`weekly_engines.py`, or `tools/portrait_batch.py`/`portrait_slots.py`/`portrait_cast.py` unless a later approved unit explicitly claims them.

---

## 7. Spec changes when built

- `PROJECT_SPEC.md` §2.20 (portraits/headshots): after implementation add the seasonal regeneration architecture (year-keyed portrait tree, single early-30s age-up, hair/facial-hair continuity, personality-primary jewelry gating, Codex subscription primary/Antigravity + Nano Banana 3 fallback/ComfyUI optional later, donor-plate head-only splice for Q5, seasonal install/pack and restart; Q-Restart research pointer to `PORTRAIT_HOTSWAP_RESEARCH.md`).
- Repository Layout: add `headshots/portraits/{season_store,season_policy,season_context,season_prompts,season_backends,season_runner,season_review}.py`, `tools/portrait_season.py`, `tests/test_portrait_season_*.py`, `docs/reference/SEASONAL_PORTRAIT_PIPELINE.md`, and the plan row for `docs/not_started/SEASONAL_PORTRAIT_PLAN.md` (currently the only layout change made by this plan session).
- `docs/in_progress/PORTRAIT_PIPELINE_PLAN.md` §8 / `OPEN_DECISIONS.md` D8: already updated in this session with JR's 2026-12-16 Q1–Q8 answers and the Q4 seasonal plan pointer; update once seasonal waves land.

---

## 8. Decisions for JR

| # | Question | Status / JR's answer (2026-12-16, board M-5269) |
|---|---|---|
| Q-Base | What exactly does "base headshots from the CFB saves already discussed" mean: CFB-save appearance seeding/render, or generated/given base headshots in the portrait tree? | **Answered (JR, 2026-12-16):** **no CFB-save appearance seeding.** Base headshots are generated with the recent Headshot generator session approach — prompt profiles + `tools/headshot_batch_codex.py` on the **Codex subscription image tool** (`gpt-image-2.5-sunburst`; no paid API keys/tokens), RGBA PNG outputs/manifests and picker review. CFB 27 draft classes supply the players; their base headshots can be generated ahead of the canonical Madden franchise or while it sims through 2033. Canonical cast uses its approved appearance sheets. |
| Q-Pop | Does "every season" cover real NFL veterans and real college draftees, or only canonical/generated/imported fictional players? | **Answered (JR, 2026-12-16):** "Regenerate every season for everyone this is my local project." Every player is regenerated every season in this local personal project. The Q6 real-photo local-only constraint still stands for any shared/released pack: real people's ESPN photos/likenesses never enter a released `.fbmod` (`release_eligible=false`, local-only). |
| Q-Jewelry | Confirm or replace the starter jewelry pools/tiers and gate caps. | **Answered (JR, 2026-12-16):** **silver is in the SAME tier as gold** — material is not a tier; tiers are by **size/complexity/quality** (basic chain → specced-out custom piece, Johnny Dang style in plain description, no brand names in data). **Gate primarily by player personality**; position/overall/popularity remain secondary caps/weights, not the main gate. Official starter pools/gate updated in §2.4; tune constants in config, not code; canonical cast gets jewelry only if its bible/JR records it. |
| Q-Comfy | Which backend(s) generate the portraits? | **Answered (JR, 2026-12-16, with Q-Base):** Codex subscription image tool (`gpt-image-2.5-sunburst`) is primary for now; Antigravity + Nano Banana 3 subscription is the fallback; local ComfyUI is optional later (not primary). No paid API keys/tokens. |
| Q-Age | Confirm the age-up policy / band edges and canonical cast 30s sheet. | **Answered (JR, 2026-12-16):** **only ONE age-up** is needed — around the **early 30s** for now (single configurable transition ~age 30–32; not 22/30 bands). Canonical cast uses its approved `30s` sheet at that transition; D8 experimental aging bands (Q2/Q3) stay held. §2.5 updated. |
| Q5 (open from `PORTRAIT_PIPELINE_PLAN`) | Framing: vanilla-framing option vs. current smaller framing (Wave-0 comparison sheet `docs/reference/PORTRAIT_WAVE0_MEASUREMENTS.md`, `C:\Users\jrere\Documents\MuPortraits\framing_vanilla_vs_smaller.png`). | **Answered (JR, 2026-12-16):** the framing difference comes from the reference images' jersey proportions. Use the **base heads** and try **swapping them onto the donor images from the original approach** — head-only splice onto the donor jersey plates/collar aperture, plate kept bit-exact (`PORTRAIT_AGING_EXPLORATION.md` Route B "Head only, then splice again", `data/headshots/donors/` and existing passes) — instead of choosing a rescale framing constant. `legacy` stays the install default and explicit `madden_portrait` stays refused until this is implemented and measured. |
| Q2 gate | Confirm no portrait pack build/install until ALL portrait work is done and you approve installation, and every `Mu Base` install still needs your word. | **Confirmed (JR, 2026-12-16):** no portrait pack build/install until **ALL** portrait work is done and JR approves installation; every `Mu Base` install needs JR's word. Enforced in U5/U6 runbook, release gate and NOTICE; seasonal mechanism built and tested offline only. |

---

## 9. Build log

| Unit | Wave | Branch | Worktree | Result | Merge |
|---|---|---|---|---|---|
| U1 year-keyed season store + migration | 1 | seasonal-u1 | .claude/worktrees/seasonal-u1 | merged (152 passed) | a239bf7c |
| U2 pure seasonal planner + context | 1 | seasonal-u2 | .claude/worktrees/seasonal-u2 | merged (36 passed; 107 with U1 on main) | 903eaaff |
| U3 seasonal prompts + backends | 2 | seasonal-u3 | .claude/worktrees/seasonal-u3 | merged (19 passed; 126 with U1-U2) | 137e72a1 |
| U4 runner + review + CLI | 2 | seasonal-u4 | .claude/worktrees/seasonal-u4 | merged (152 passed) | 36cb1480 |
| U5 seasonal DDS install + pack source | 3 | seasonal-u5 | .claude/worktrees/seasonal-u5 | merged (108 passed; 176 with U1; all portrait suites 457 passed) | ab457337 |
| Q-Restart | Is a hot swap possible, or can all seasonal variants be preloaded into unused portrait slots so Madden need not restart each season? | **Answered (JR, 2026-12-16, board M-5274): ACCEPT per-season portrait pack + full Madden restart (same-slot Route B)** — *"Honestly thinking about it thats totally fine, thats infrequent enough"*. No hot-swap or preloaded-slot PC experiment needed. Research in [`PORTRAIT_HOTSWAP_RESEARCH.md`](../reference/PORTRAIT_HOTSWAP_RESEARCH.md): **(1)** Dynamic presentation's no-restart is native context selection among pre-existing assets inside one static pack loaded at startup, **not** runtime texture/file hot-swapping. **(2)** True hot-swap of a portrait texture/ModData/pack while Madden runs is **unproven/unsupported** (MMC is data-only staging loaded at launch; MMC install needs manager/game closed; loaded franchise ignores external save edits until exit to Franchise List + reload); a minimal `CAREER-TUNE-*` clone PC test brief is in `PORTRAIT_HOTSWAP_RESEARCH.md` §4. **(3)** Preloading seasonal variants into unused slots **cannot fit everyone-every-season**: 5,364 positive portrait IDs, 1,111 generic/shared (forbidden Q7), 76 blocked, 1 coach-block collision → 4,177 usable named IDs; only **≈1.3–1.45k free usable** on the 2026 save (1,454 / 1,341 allocator-eligible on the local `CAREER-MU2026` capture). One season for everyone needs ≈3,038 unique slots (~3,325 players); 2 seasons ≈6.1–6.7k > the whole library; 4 seasons ≈11.4k; retired-slot recycling frees only hundreds/year and new IDs are unsupported (R4). Alternating A/B slots + `PLYR_PORTRAIT` save edit + exit to Franchise List + reload could work only for a capped subset (~670 players × 2 seasons), not the whole league and it still needs a new pack/restart each season for everyone else. **Recommendation (accepted by JR 2026-12-16, M-5274):** keep the per-season pack + full Madden restart (same-slot Route B) for Q-Pop; treat true hot-swap as not supported; the `PORTRAIT_HOTSWAP_RESEARCH.md` §4 PC experiments stay optional notes, not needed. |
