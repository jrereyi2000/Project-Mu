# Project Mu: Seasonal Portrait Regeneration & Year-Keyed Headshot Storage Plan

**Status:** proposal / research plan — awaiting JR's approval on the Decisions table in §8; built on JR's 2026-12-16 answers to `PORTRAIT_PIPELINE_PLAN` Q1–Q8 (recorded in [`PORTRAIT_PIPELINE_PLAN.md`](../in_progress/PORTRAIT_PIPELINE_PLAN.md) §8 and [`OPEN_DECISIONS.md`](../reference/OPEN_DECISIONS.md) D8). **No code, pack, save or PC work in this session — offline only.**
**Builds on:** `PROJECT_SPEC.md` §2.20 (portraits/headshots), [`PORTRAIT_PIPELINE_PLAN.md`](../in_progress/PORTRAIT_PIPELINE_PLAN.md) (P8-15 production chain, U1–U6 built, Wave 0 and U8 PC owed), [`DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN.md`](../done/DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN.md) (photo-first class portraits), [`PORTRAIT_AGING_EXPLORATION.md`](../reference/PORTRAIT_AGING_EXPLORATION.md) / [`PORTRAIT_AGING_EXPERIMENT.md`](../reference/PORTRAIT_AGING_EXPERIMENT.md), [`P8_15_ONE_PORTRAIT_SPIKE.md`](../reference/P8_15_ONE_PORTRAIT_SPIKE.md), [`OPEN_DECISIONS.md`](../reference/OPEN_DECISIONS.md) D8/D35, and the canonical appearance sheets under `docs/canonical_profiles/appearances/` (`README.md`, `prompts/`, `characters/*/manifest.json`).

**Goal:** After the one-shot production chain puts the first correct face in each in-game portrait slot, keep every **eligible** player's headshot alive across the life of the league instead of freezing him at his entry photo: once each season, regenerate a season-specific portrait from the player's immutable base headshot by applying only the changes that actually happened that year — a **jersey swap** when his team changes, a **continuity-aware hair or facial-hair change** (never a buzz cut turning into shoulder-length dreads in one offseason), a **jewelry reroll** gated by position, overall, popularity and personality, and the **canonical age-up** when he crosses a canonical age band. Every year's portrait is stored and approved independently, the approved set rolls into a season pack, and the game loads the new pack after a normal Madden restart (JR accepted the per-season restart).

**Delivers:**
- `headshots/portraits/season_store.py` — year-keyed storage (`data/portraits/<player_key>/seasons/<season>/...` plus `data/portraits/seasons/<season>/plan.json`), immutable approval ledger, migration/adoption of the existing base tree.
- `headshots/portraits/season_context.py` — pure read of one season's player context (team, jersey number, age, position, overall, popularity, personality, base image); no DB write.
- `headshots/portraits/season_policy.py` — pure, deterministic, seeded planner: jersey / hair / facial-hair transition rules, jewelry gating tables, canonical age-up eligibility, per-player plan.
- `headshots/portraits/season_backends.py` — generation adapter: **local ComfyUI primary** (edit workflow over the local REST API) and **Antigravity subscription + Nano Banana 3 fallback** (an offline `agy` command/session, never the paid Gemini Developer API and never another paid token route).
- `headshots/portraits/season_runner.py` — resumable per-season runner (plan → attempts → promoted/current attempt; never approves; records route/backend/prompt hashes and failures per player).
- `headshots/portraits/season_review.py` — season review sheet (prior season vs. this attempt beside the planned changes) + CLI `mark --ok/--reject` (human gate stays JR's).
- `tools/portrait_season.py` — CLI orchestrating `plan`, `run`, `review`, `mark`, `status`, `migrate`; thin over the modules above.
- Seasonal extensions to `headshots/portraits/install.py` and `tools/portrait_pack.py` (`--season-source` / `--season` pack source) producing `data/headshots/dds/players/pack_season_<season>/portrait_manifest.csv` and a pack recipe for `mod_builder`; pack build/install remains gated by JR (Q2).
- `docs/reference/SEASONAL_PORTRAIT_PIPELINE.md` — the run report once a real season is run (section, pack receipt, in-game proof, restart step).

**JR's answers (2026-12-16) applied to this plan:**
- **Q1 = YES:** activate the production portrait pipeline now; aging bands Q2/Q3 of D8 (Q8) stay held as previously answered.
- **Q2:** the portrait pack is generated only when **all portrait work is finished**; Mu then tells JR it is done and JR approves its installation. No pack build/install until then; every `Mu Base` install needs JR's approval.
- **Q3 = YES:** if the first real class import does not set `PLYR_PORTRAIT` correctly, use the guarded `expect`-guard queue and prove it on a `CAREER-TUNE-*` clone first; prefer replace-in-slot when the import sets a stable ID. (Unchanged by this plan.)
- **Q4 = expanded scope:** regenerate portraits **every season** — jersey swap + hair/facial-hair continuity swaps + jewelry reroll gated by position/overall/popularity/personality + potential age-up; base headshots come from the CFB saves already discussed; generation is local ComfyUI preferred, else Antigravity subscription with Nano Banana 3 (no paid API tokens); restarting Madden each season to load that season's pack is acceptable; design a better headshot file structure tracking portraits by year. **This plan is that design.**
- **Q5 = PENDING JR visual choice:** show both framings (vanilla vs. smaller/current). `portrait-wave0-pc` has finished the Wave-0 export and comparison (`docs/reference/PORTRAIT_WAVE0_MEASUREMENTS.md`, `docs/reference/player_portrait_library.json`, contact sheet `C:\Users\jrere\Documents\MuPortraits\framing_vanilla_vs_smaller.png`, landed `eaeea63d`); Q5 awaits JR's visual choice. **Keep `legacy` as the install default and refuse explicit `madden_portrait` while unmeasured.**
- **Q6 = local only:** real people's ESPN photos never enter a released `.fbmod`.
- **Q7 = real-player slots:** only retired real-player slots are reused; never shared generic slots. Existing `tools/portrait_slots.py` enforces this; a player's slot is fixed for life after allocation.
- **Q8 = answered already:** D8 aging bands Q2/Q3 stay held. The canonical age-up policy in §2.6 is the canonical appearance-sheet policy, not a reopening of D8's experimental aging bands.

---

## 0. Survey (code facts that set the scope)

| # | Fact (file:line) | Consequence |
|---|---|---|
| S1 | Base portrait tree: `headshots/portraits/store.py:72` `portrait_root()` (`MU_PORTRAIT_DIR`, default `data/portraits`), `:118` `key_for` (`pg<pgid>` / `mu<player_id>` / `s<season>-<slug>-<position>`), `:154` `new_manifest`, `:165` `load`, `:178` `save` (atomic, unknown keys survive), `:205` `iter_class(season)` reads only class manifests with `manifest.json` under folders at the root. Base manifest fields (`player_key,name,position,pgid,class_season,source_kind,photo_year,source_url/note,route,passes,prompt_sha256,qa,portrait_id,approved,updated_at`). | A year-keyed layer can live under each player's folder without breaking `store.iter_class`, `portrait_slots`, `review` or `install`; a root folder without `manifest.json` (e.g. `data/portraits/seasons/`) is ignored. All new state must be written atomically and tolerated as unknown keys by the old store. |
| S2 | Entry passes: `headshots/portraits/normalize.py:47` crops to 896×1152 RGBA (face landmarks else alpha box); `passes.py:68` `age_delta`/`:81` `age_plan` (cap 4 years per edit) and `:169` `run_passes` run `base` → `age` edits → `swap` (jersey/tee) through the injected generator, record `{kind,years?,route,sha256}` in `passes`, restore `portrait.png` and manifest on failure. | The entry chain already produces a canonical 896×1152 base identity; seasonal edits must start from that base/normalized image (or the last approved season image for short-horizon changes) and must never mutate the base manifest's identity fields. |
| S3 | Human gate: `headshots/portraits/review.py:249` `build_sheet` (static HTML, base64 JPEG) and `:290` `mark` (writes `qa.eyeball`/`qa.note` via `store.set_qa`); `install.py:119` `installable` accepts only `qa.eyeball=="ok"` or strict `approved is True`. | Seasonal generation follows the same human gate: the runner never sets `approved`; a year's portrait is installable only after `mark --ok` on that season. |
| S4 | DDS install: `headshots/portraits/install.py:114` `pack_dir(season)` → `data/headshots/dds/players/pack_<N>`, `:697` `install` converts approved `portrait.png` through `to_portrait` (512×512 BC3/DXT5) and writes `portrait_manifest.csv` (`portrait_id,dds_file,player_key,name`); library/slots modes require `--library` + `--snapshot` and validate every ID against live holders, coach block 5324–5484 and generic assets. Framing defaults to `legacy`; `madden_portrait` is PROVISIONAL and refused while `framing.measured` is False (`headshots/portrait_converter/framing.py:80`). | Seasonal install should reuse the same conversion/allocation/validation code paths and the same fail-closed framing rule (Q5 pending). A seasonal pack needs its own pack folder name starting with `pack_` so existing slot-reservation scans see it. |
| S5 | Pack bridge: `tools/portrait_pack.py:55` `PLAYERS_DDS_SUBPATH`, `:58` `COACH_PORTRAIT_RANGE`, `:68` `pack_dir`, `:87` `load_library`, `:181` `build_pack` reads `pack_<season>/portrait_manifest.csv`, validates every DDS (512² BC3/DXT5, header+payload), library membership and duplicates, stores `"season"` + `"generator":"tools.portrait_pack"` in `<build_root>/<slug>/recipe.json`, copies `work/<id>.dds`, refuses cross-season/no-season recipe overwrite; it never builds/installs an `.fbmod`. | The seasonal pack can reuse `portrait_pack.build_pack` unchanged if seasonal install writes its CSV in the matching shape at a `pack_*` folder; the recipe must carry the league season and a season-pack marker. Pack build/install stays manual and gated (Q2). |
| S6 | Slot allocation: `tools/portrait_slots.py:613` `candidate_ids` picks existing `assetlibrary_playerportraits_brt` AssetIds not referenced by any live player/coach, outside coach block, not `blocked_ids`, not generic/shared by asset metadata (`:262` `is_generic_asset`), not reserved (`stored_portrait_owners`, `pack_manifest_owners:523` scanning `pack_*/portrait_manifest.csv`). Snapshot requires `players[].appearance.portrait_id`, `coaches[].portrait`, `meta.reader_version >= 8`. | A player's `portrait_id` is fixed for life once allocated; seasonal regeneration reuses the same slot (Route B), never allocates a new ID per season. Because `pack_manifest_owners` scans `pack_*`, naming the seasonal folder `pack_season_<season>` keeps cross-pack ownership checks automatic. |
| S7 | Batch runner: `tools/portrait_batch.py:179` `is_canonical_cast` / `:194` `is_done` skip completed portraits; `:275` validates route/backend against `headshots.local.backends._BACKEND_REGISTRY` and refuses `openai`/`agy` because they have no registered backend; `:312` `run_batch` records per-key failures without aborting and writes `<portrait root>/review/batch_<season>_<UTC>.json`. | Resume semantics and per-key failure isolation are already proven for the entry chain; the seasonal runner should mirror them but operate on year-keyed records and use its own edit-backend registry (`comfyui`, `antigravity`), leaving the existing `portrait_batch` tests/refusals untouched. |
| S8 | Local image backends: `headshots/local/backends.py:35` `HeadshotBackend`, `:539` `ComfyUIBackend` (REST at `COMFYUI_HOST`, default `http://localhost:8188`: optional `/upload/image`, POST `/prompt`, history poll, GET `/view`; graph currently a default SDXL/ControlNet/IP-Adapter prompt builder), `:781` `BrowserBackend` (external command + `out_dir` + optional `MU_BROWSER_REF_PATH`), `:1001` `_BACKEND_REGISTRY` (`mock`, `diffusers`, `comfyui`, `browser`); `headshots/local/generator.py:15` `generate_headshot(prompt,ref_image,seed,size,backend,config)`. | No instruction-editing workflow (jersey/hair/jewelry/age edit with reference images) exists yet for ComfyUI; U3 adds a seasonal adapter with configurable workflow JSON/template + node mapping, reusing the REST mechanics, and an Antigravity subscription adapter modeled on the existing command-session runner. No paid API client enters this path. |
| S9 | Old headshot generation paths still call the paid Gemini path: `headshots/make_headshot.py:14` `IMAGE_MODEL = "gemini-nano-banana-2.1"`, `headshots/rookie_headshots.py:135` `generate_player_headshot`, `:239` `generate_rookie_headshots`, wired into `pipeline/weekly_engines.py:830` `step_rookie_headshots` (`:894/:898`) and `pipeline/watch_save.py:1772-1773`; `HANDOFF M-5233` (`retire-gemini-api`) owns the retirement audit/plan for those files. | The seasonal pipeline must not call `make_headshot`/`rookie_headshots`/`adapter` or the Gemini API; it uses `season_backends` only. Do not edit the Gemini-retirement files in this plan's units; coordinate any later removal with that plan. The seasonal step is deliberately not wired into `watch_save` in early waves. |
| S10 | CFB and canonical base material: `pipeline/save_reader/cfb_save_reader.mjs` (v4) reads player identity, position, team, ratings, `SchoolYear`, stats and schedule; it exposes **no** hair/facial-hair/jewelry/portrait appearance fields (grep confirms). Phase 1 `DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN` supplies photo-first bases: ESPN college photo for real players (local-only, Q6) or generated base for CFB fictional recruits/misses; the portrait tree keeps `source.*`, `normalized.png`, `portrait.png`. Canonical cast appearance sheets: `docs/canonical_profiles/appearances/README.md` ages `10s`=18, `20s`=22, `30s`=30; prompts `02_deage_face.txt` / `03_age_face.txt` / `06_nfl_portrait.txt` / `07_uniform.txt`; per-character bibles lock visual anchors (e.g. Crawford's "same cut at every age", goatee from his twenties). | The **immutable base headshot** in this plan is the player's CFB-sourced/canonical base portrait already in the portrait tree (`normalized.png`, or the last approved entry image), not a new AI-created stranger each year. CFB 27's in-game render is still not treated as a photograph (S17 of the done plan); whether the CFB save can/should supply appearance traits is a Wave-0 check and JR question (§8 Q-Base). Canonical principals' locked hair/facial-hair anchors override random seasonal changes. |
| S11 | Likeness data: `headshots/headshot_appearance_generator.py:66` `TEXTURE_W`, `:74` `HAIR_STYLES`, `:255` `pick_hair`, `:326` `pick_coach_hair`; `headshots/likeness_hair.py:18` `HAIR_STYLES` (four textures × persona styles), `:135` `HAIR_AGE_GATE`; `headshots/likeness_pools.json` named pools (`men-short`, `men-fades`, `locs`, `twists`, `braids`, etc.). `tools/likeness.py` explicitly does not draw wardrobe/props and its negative list includes "no jewelry" (`:460`); no jewelry system exists in the repo. | Hair continuity can reuse the existing texture/length/style/Age-gate vocabulary. Jewelry needs a new, explicit tiered pool and gating policy (no existing code to inherit); keep jewelry out of the generic headshot prompts/negative lists except when the seasonal pass explicitly adds it. |
| S12 | DB context sources: `players` (name, position, age/team via `player_seasons`), `player_seasons.overall_rating`, `player_seasons.popularity_index` (0–100, `PROJECT_SPEC` §2.5, also `spike_index`/`r_rating` etc.), persona sliders in `db/migrations/2027_01_09_personas.sql` (`persona_type='player'`, `temperament+sociability+confidence+openness+warmth+drive = 30`) and `persona_traits`; roster snapshot carries `players[].appearance.portrait_id`, team, jersey number and age. | The planner is pure: a small read-only context builder resolves player/team/age/position/overall/popularity/personality into a JSON record; missing persona rows fall back to neutral personality (never invents or writes a persona). |
| S13 | Presentation/game loading and install: textures are read from the installed `.fbmod` at game launch; `tools/mod_builder/install.py` and the presentation release gate (`pipeline/presentation.py` / `tools/presentation_builder/release.py`) enforce `Mu Base` approval and MMC-closed rules. JR accepted restarting Madden each season to load that season's pack (Q4). | A season pack takes effect only after a full Madden restart; install only with MMC closed. No hot swap, no automatic install. Pack build/install waits until all portrait work is complete and JR approves (Q2). |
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
- Flipping the framing default (Q5 pending): `legacy` stays the default and `madden_portrait` stays refused while `measured` is False.
- Paid Gemini/OpenAI image APIs and the Gemini retirement itself (`retire-gemini-api` owns that removal).
- Changing `pipeline/watch_save.py` / `weekly_engines.py` season hooks in this plan (a later wiring unit waits until seasonal work and JR's approval; `step_rookie_headshots` remains as-is for now).
- 3D cyberface/head-mesh generation, on-field crowd, broadcast, or real-veteran likeness generation beyond local-only use.

---

## 2. Design

### 2.1 Populations and eligibility

| Population | Base source | Seasonal regeneration | Release in a pack |
|---|---|---|---|
| Canonical principals (Crawford, Davis, Franklin, Whitfield via approved appearances) | Approved canonical appearance sheets (`docs/canonical_profiles/appearances/characters/<slug>/...`), base 20s/10s/30s by age band | **Yes**; locked visual anchors from the character's bible override random hair/facial-hair changes; jewelry only if the bible/JR approves | **Yes** (fictional cast, Q6) |
| CFB-derived / imported draft classes and Mu-generated / fictional players | CFB-save-derived base in the portrait tree (`source.*` / `normalized.png` / entry `portrait.png`); real college photo local-only or generated for fictional recruits/misses (S10) | **Yes** (every season) | **Yes only** for generated/fictional; real-person entries flagged `release_eligible=false` and kept local-only (Q6) |
| Existing real NFL veterans (2026 base save / inherited real people) | EA official portraits already in game; `static/players` web headshots | **No by default**; optional local-only preview if JR asks | **No** (release_eligible=false; Q6) |
| Shared generic portrait slots | Library generic/morphed assets | Never regenerated per player (would change every player sharing the slot); `portrait_slots.is_generic_asset` excludes them | Never (Q7) |

A manifest with no CFB/base source and no base portrait cannot run; it is reported `needs_base` and never gets a generated stranger. Every record carries `person_kind` (`canonical_cast`, `generated`, `cfb_fictional`, `real_photo`, `real_veteran`) and `release_eligible` (bool). This is where §8 Q-Pop/Q6 asks JR to confirm the population boundary (especially real veterans and real college draftees).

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
    "age_up": {"action": "none", "from_age": 26, "to_age": 27, "band": "20s", "reason": "same_band"}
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
base (immutable normalized image, CFB-derived / canonical)
  + previous approved season (year N-1)                     [if none, base]
  + season context (team, age, position, OVR, popularity, personality)
        │
        ▼  season_policy.plan_player(...)   [pure, deterministic seed]
  SeasonPlan {jersey, hair, facial_hair, jewelry, age_up, prompts, seed}
        │
        ▼  season_runner -> season_backends (comfyui primary, antigravity fallback)
  attempts/NN/portrait.png (+ attempt.json)
        │
        ▼  human review sheet -> mark --ok / --reject
  seasons/<YYYY>/manifest.json + portrait.png (approved, immutable)
        │
        ▼  seasonal install (gated) -> pack_season_<YYYY> -> portrait_pack recipe
  mod_builder build/check -> Mu Test proof -> Mu Base only when JR approves (Q2)
        │
        ▼  full Madden restart loads that season's pack (JR accepted, Q4)
```

**Edit passes** (ordered per player, each a separate prompt/attempt record so a failure resumes at the pass):
1. **jersey** (only when `team` or jersey identity changed; or at entry to a new season to put the current team's jersey on the base if different): identity-preserving jersey swap using the existing `06_nfl_portrait.txt` / `07_uniform.txt` templates adapted to the seasonal prompt set; preserve face, hair, skin and transparent background exactly. Team colors/jersey number come from the snapshot, not guessed.
2. **hair** (optional; only if allowed and drawn by continuity rules): identity-preserving hair edit inside the head region; never changes facial structure or skin tone; keeps texture invariant.
3. **facial_hair** (optional): add/step/trim/remove facial hair within continuity rules; greying only via age-up/grey progression.
4. **jewelry** (optional reroll): add/step jewelry per gating tier (chains/pendants/wristbands/sleeve; no brand logos; not over the face; keep collar/NFL shield untouched).
5. **age_up** (only when the canonical band rule fires): full identity-preserving age edit from the **immutable base**, using the canonical `03_age_face.txt` prompt with `{TARGET_AGE}` = current age and total delta (never chained incremental aging; `PORTRAIT_AGING_EXPLORATION.md` §2 Route B "always age from the original"). When age-up runs, it is the last pass and replaces the hair/facial-hair baseline only where the age edit is allowed to show band-appropriate greying; the locked canonical anchors still apply.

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

**Jewelry gating and reroll:**
No jewelry exists in the current repo (S11). Define a tiered pool and a max-tier gate from four inputs; exact pool/tiers are a JR decision (§8 Q-Jewelry), with this recommended starter set:

| Tier | Pool (starter proposal) | Meaning |
|---|---|---|
| 0 | `[]` | none |
| 1 | `thin silver chain`, `black wristband`, `white wrist tape` | subtle |
| 2 | `silver chain with small cross`, `gold chain`, `team-color wristband`, `arm sleeve` | visible |
| 3 | `thick gold chain`, `gold chain with medallion pendant`, `layered silver chains`, `statement pendant` | statement/iconic |

**Gate components (any one cap applies; result = min of all caps):**
- **Position cap** (by `position_group` from `engines/gm_direction.py`): `QB` = 3 (skill showcase); `WR`/`RB`/`CB` = 3 (stars only via other gates); `TE`/`EDGE`/`LB`/`S` = 2; `OT`/`IOL`/`DT` = 1 (a random lineman gets no big chain; only an elite/popular lineman can reach 2 via override? default cap 1); `K`/`P`/`LS` = 1.
- **Overall cap** (from `player_seasons.overall_rating`): `<70` → 0; `70–79` → 1; `80–89` → 2; `90+` → 3.
- **Popularity cap** (from `player_seasons.popularity_index`, 0–100; null treated as 0/low): `<40` → 0; `40–59` → 1; `60–79` → 2; `80+` → 3. (This is where a Jalen Hurts-like face gets the big chain: high OVR + high popularity + QB/WR + high swagger.)
- **Personality cap**: if persona rows exist (`persona_sliders` + `persona_traits`), `swagger = ((sociability + confidence) / 12) + trait bonus` (bonus for flashy/spotlight traits such as SPOTLIGHT_SEEKER/DIVA/HYPE_MAN/FLAMBOYANT as named by the personality catalog; missing persona → `swagger = 0.35` neutral). `<0.40` → cap 1; `0.40–0.59` → 2; `0.60+` → 3. Never write persona data.
- **Allowed max tier** = min(all caps, canonical override). `jewelry_roll`: if `allowed_max == 0` → `to = []`; else with probability `P_JEWELRY_REROLL` (default 0.25) pick a new subset from tiers ≤ allowed (1–2 items, seeded); otherwise keep current jewelry when still within the cap, else step down to the highest allowed tier. Continuity: a player does not jump from nothing to a tier-3 chain in one year unless his rating/popularity/swagger gates already allow tier 3 and the draw fires; recommended separate `P_JEWELRY_JUMP` cap (new tier ≤ current tier + 1 per season). Canonical principals only receive jewelry if their character bible/JR records it; otherwise `[]`.

All gate inputs, caps, rule ids and RNG draws are recorded in `plan.jewelry.gate` so a review sheet explains why a player got a chain (or did not).

**Jersey rule:** swap when `team_abbr` or jersey identity changed vs. `appearance_state`/prior season, or when the base portrait's jersey differs from the current team (entry). Same team/number → `changed: false`, no pass unless another pass runs (then the prompt still locks the current jersey). A trade therefore changes the jersey in the new season's portrait; a later trade back changes again.

### 2.5 Canonical age-up policy

The canonical appearance manifests define the age anchors (S10): `10s` = 18, `20s` = 22, `30s` = 30, with `02_deage_face.txt` for younger and `03_age_face.txt` for older labels; `base_label` is normally `20s`. The canonical policy is band-based, not yearly smoothing:

- **Band function**: `canonical_band(age)` maps age to the canonical sheet band: `age < 22` → `10s` (sheet anchor 18, de-aged/young face); `22 <= age < 30` → `20s` (base adult); `age >= 30` → `30s` (veteran). (These edges come directly from the three labels/ages in every character manifest; §8 Q-Age asks JR to confirm 22/30 vs. the earlier exploration's 27/30/33/36, and whether a finer late-30s `40s` label is wanted later.)
- **Trigger**: `age_up.action = "full"` when the player's band for the season is **later** than the band of his last approved state (`appearance_after.band`) or when no approved portrait for the current band exists (e.g. a canonical principal promoted from `20s` to `30s`, or a new player entering at 30+). Otherwise `action: none`; a minor age change within a band is **not** a full age-up (the face remains the approved band image; hair/jewelry/jersey are still season-specific).
- **No incremental chaining:** when `full`, generate from the immutable base image using the `03_age_face.txt` prompt with `{TARGET_AGE}` = current season age and total years (`age - base_age`), exactly Route B of `PORTRAIT_AGING_EXPLORATION.md`; do not feed last year's aged output back as the age source. The pass uses the same identity/skin-tone guard ideas recorded in that exploration as optional checks (not blocking offline downloads; the human review gate is the acceptance bar).
- **Canonical principals:** their approved sheet already includes a 30s variant (e.g. `crawford_base_30s`, `davis_base_30s`, `franklin_base_30s`); for a canonical cast player crossing into `30s`, prefer staging/selecting the approved `nfl_portrait_30s`/`base_30s` sheet rather than generating a new face (`tools/portrait_cast.py` owns sheet ingest), and still record the year's manifest. This preserves "approved reference image is canon" (cast README).
- **Q8 note:** this is the canonical principal appearance policy (band anchors on the sheet), not the held D8 experimental aging-band question (Q2/Q3) and not permission to reopen that experiment. Real veterans remain excluded by default (Q6/Q-Pop).

### 2.6 Generation backend adapters (local primary, subscription fallback, no paid tokens)

`headshots/portraits/season_backends.py` owns the adapter layer; it does **not** reuse `headshots/local/backends.py`'s paid/legacy paths or `generate_headshot` default route. Proposed interface:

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

BACKEND_REGISTRY = {"comfyui": ComfyUIEditBackend, "antigravity": AntigravityEditBackend}
PAID_OR_UNSUPPORTED_ROUTES = {"openai", "gemini", "gemini_api", "google", "paid"}
```

- **`comfyui` (`ComfyUIEditBackend`, primary):** talks to local ComfyUI (`COMFYUI_HOST`, default `http://localhost:8188`) using the same REST calls as `headshots/local/backends.py:539` (`/upload/image`, `POST /prompt`, history poll, `GET /view`), but takes a **configured edit workflow** rather than the built-in SDXL generation graph: config supplies `workflow` (a JSON API-format workflow or a small template with node-id mappings for prompt/positive, input image(s), mask if used, seed, output node), `host`, `timeout`, `poll`, optional `negative_prompt`. The workflow must be an instruction/identity-preserving edit or inpainting graph (e.g. SDXL img2img/inpaint with IP-Adapter/FaceID/ControlNet, or an installed instruction-edit model); which workflows/models are actually installed is an open question (§8 Q-Comfy). The adapter validates response bytes decode as an image, enforces timeouts, and never writes outside the attempt folder. A missing config or unavailable server raises `SeasonBackendError` (the runner records it and may fall back per route policy).
- **`antigravity` (`AntigravityEditBackend`, fallback):** runs the offline Antigravity subscription route used for the canonical appearance sheets and college-women batch: a configured external command (like `BrowserBackend`'s `command` + `out_dir` + `MU_BROWSER_REF_PATH` pattern or a dedicated wrapper around `tools/agy_batch.sh` / an Antigravity session using the built-in image edit with model `nano-banana-3`), writes the reference image(s) to `out_dir`/`ref_path`, waits for one new image, returns bytes; `seed` may be accepted/ignored as the subscription session is non-deterministic, and the review gate is the acceptance bar (D6 of the done plan). It never invokes `GEMINI_API_KEY`, `google.genai`, `gemini-nano-banana-2.1`, OpenAI or any paid image API; configs naming a paid route are refused before any call. Route/backend provenance records `antigravity` + `nano-banana-3`.
- **Fallback policy:** default route order per pass `("comfyui", "antigravity")`. Fallback happens on backend unavailable/error/timeout/invalid image, or when `--backend antigravity` is explicit; a human `qa: reject` re-runs the attempt on the same route by default (one retry on the next backend with `--fallback-on-reject`), never silently. Both routes are local/subscription cost only ($0 API tokens); the usage ledger for any Antigravity batch follows the existing `tools/agy_batch.sh` metering rules.
- **Prompt templates:** `headshots/portraits/season_prompts.py` (U3) holds the pass prompt templates (jersey swap, hair edit, facial-hair edit, jewelry edit, age-up using the canonical `03_age_face.txt` semantics) with strict “preserve face, skin tone, expression, background/alpha, jersey/NFL shield” language and negative lists (no logos/brands, no extra jewelry unless asked, no hair change unless asked, no face change). Prompts include explicit `from`/`to` appearance state so a reviewer can read the exact intent.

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
  - for each, converts approved `seasons/<season>/portrait.png` through `to_portrait(..., frame_profile=...)` with the same default `legacy` and measured-gate rules (Q5), writes `data/headshots/dds/players/pack_season_<season>/<portrait_id>.dds` and `portrait_manifest.csv` with the existing columns `portrait_id,dds_file,player_key,name,season` in `pack_season_<season>` (starts with `pack_` so `portrait_slots.pack_manifest_owners` and `install._pack_manifest_ids` see it automatically);
  - refuses any row whose `release_eligible` is false unless `--local-only` is explicit (local-only pack is never a released `.fbmod`), validates duplicates/coach block/generic/reserved exactly as existing install modes; dry-run writes nothing; idempotent;
  - **does not build or install an `.fbmod`**.
- Pack recipe (`tools/portrait_pack.py` extension): `build_pack(..., source="season")` (CLI `--source season`) reads `pack_season_<season>/portrait_manifest.csv`, records `"season_source": "season"` (plus existing `"season": N`) in the recipe and uses a distinct default slug `portrait_pack_season_<season>` so it can never overwrite the class pack recipe; all existing validation (512² BC3 DDS, library, duplicates, blocked, cross-season recipe refusal, no pack call) unchanged.
- Release/restart runbook: `portrait_pack build` → `mod_builder build` → `check` → install `Mu Test` → in-game proof on `ROSTER_LIST`/`PLAYER_CARD` → **only after ALL portrait work is complete and JR approves (Q2)** install to `Mu Base`; then **fully restart Madden** so it reloads the current `assetlibrary_playerportraits_brt` texture set (a hot swap or in-process reload is not assumed). Every pack write posts a NOTICE with sha256/version; manager closed requirement unchanged.
- **Q2 gate:** U5 builds the mechanisms and tests with synthetic data; it must not build or install a real pack or touch `Mu Base` until JR gives the go-ahead. No seasonal pack is generated in this proposal session.

---

## 3. Risks and unknowns

| # | Risk or unknown | How we find out | If it goes wrong |
|---|---|---|---|
| R1 | **Base source ambiguity:** "base headshots from the CFB saves already discussed" could mean extracting CFB save appearance data/render (S10: reader exposes no appearance fields; 2026-12-14 note says CFB's in-game render is not a photo source) vs. using the CFB-class portrait tree bases (`normalized.png`/photo/generated). | Wave-0 offline check of `cfb_save_reader.mjs` schema/fields and the existing `data/portraits` bases; ask JR Q-Base. | Proceed with the immutable portrait-tree base (`normalized.png`/entry portrait) as default; add a CFB appearance-field extractor only if JR confirms the literal save route; never block seasonal planning on it. |
| R2 | **Identity drift across edits** (each year's hair/jewelry/jersey edit subtly changes the face or skin tone). | Human review sheet every year + optional identity/skin-tone gate later; keep base/previous images as references and explicit preserve prompts; limit single-step changes. | Reviewer rejects the attempt; re-run from the immutable base/prior approved image with a simpler pass; the prior approved year remains installed. |
| R3 | **Continuity looks mechanical or unrealistic** (probabilities feel like a slot machine, or players change every year). | Default probabilities low (hair 0.12, facial hair 0.18, jewelry 0.25) with hold default; deterministic seed; plan logs reasons; JR tweaks config after one class/season sample. | Config values are data; set `P_*` to 0 to freeze a dimension; canonical anchors always override. |
| R4 | **Jewelry style/realism** has no existing pool and could look uncanny or clash with the jersey/NFL shield or real-world brands. | Starter tiers in §2.4, JR picks the pool (Q-Jewelry); prompt keeps collar/shield untouched, no logos; review gate. | Drop jewelry (`--no-jewelry`), keep only tier 1–2, or remove from canonical cast; regenerate only affected attempts. |
| R5 | **ComfyUI edit workflows not installed/configured** (S8 currently has only the default generation graph; exact models/workflows unknown). | Wave-0/PC check of ComfyUI host workflows/models (§8 Q-Comfy); config discovery; fallback to Antigravity on unavailability. | Fall back to Antigravity subscription for that batch (slower, still $0 API tokens); do not silently call paid APIs. |
| R6 | **Antigravity fallback is subscription-session based and non-deterministic/unmetered by seed**; batch quota/session limits. | Use `tools/agy_batch.sh` metering; one image per isolated session as in the appearance sheets; record route; review gate. | Run smaller batches; fall back to local ComfyUI when available; stop on quota exhaustion and resume next window. |
| R7 | **Per-season pack size / game launch regressions** (a full league pack grows; EA build updates move portrait textures). | Wave-0 library map and build update checks; `mod_builder check`; pack test in `Mu Test`; restart test. | Rebuild library/pack at the new build; keep previous season pack receipt; do not install `Mu Base` without JR's approval. |
| R8 | **Q2 gate/Q5 pending:** no pack build/install until all portrait work done; framing default still legacy and `madden_portrait` refused while unmeasured. | Enforce code-level gates (`--dry-run`, release checks, `framed_profile` refusal) and board NOTICE; JR answers Q5 after Wave-0 contact sheet. | No accidental pack; keep `legacy` output and refuse explicit provisional framing (tests pin). |
| R9 | **Real-people likeness / Q6:** seasonal regeneration could accidentally include real players' photos in a released pack. | `person_kind`/`release_eligible` required field; seasonal install refuses non-eligible rows by default; pack builder refuses unknown eligibility; local-only mode clearly marked and never released. | Strip non-eligible rows from release pack; keep real persons local-only. |
| R10 | **Old Gemini paths still exist** until `retire-gemini-api` lands (`make_headshot`/`rookie_headshots`/`weekly` hook). | Seasonal code never imports them; tests assert `season_backends` has no paid route/key; coordinate file ownership (S9). | Do not wire seasonal step into the old hook; keep seasonal runner CLI-only until retirement lands. |
| R11 | **Storage/migration collision** with existing `store.iter_class`/`portrait_slots` when adding `seasons/` under `data/portraits`. | Root `seasons/` has no `manifest.json`; tests create a scratch `MU_PORTRAIT_DIR` and run existing `review`/`install`/`slots` against a tree with seasonal folders; `pack_season_*` is scanned by `pack_*` prefix. | Keep year data under `<player_key>/seasons/`; if any scanner trips, adjust only `season_store`/ignore guard without changing existing base files. |
| R12 | **Approval history / regeneration destroys an approved year.** | Approved season manifests are immutable; rejected attempts never overwrite them; promotion only via `mark --ok`; tests assert byte-identity of prior approved year after rerun/reject. | Restore from the approved `seasons/<YYYY>/portrait.png`; attempt files keep rejected history. |

**Spike first (offline, no PC/paid API):** build `season_policy.plan_player` + `season_store` against synthetic fixtures and one synthetic test season plan; review the deterministic rules table with JR before any PC generation. Wave 0/PC check: one ComfyUI edit workflow available or confirm Antigravity fallback; confirm CFB save vs portrait-tree base interpretation (R1/Q-Base).

---

## 4. Tests (synthetic, no live DB, no network/GPU/model)

- `tests/test_portrait_season_store.py` — year-keyed paths/manifest round trip, attempt numbering, rejected attempt never overwrites approved year, atomic promotion, `seasons/` root ignored by `store.iter_class`/`portrait_slots`, base reference selection, `appearance_state_v1` migration, invalid/escaping keys and seasons refused.
- `tests/test_portrait_season_policy.py` — deterministic seed/plan idempotence; hair texture invariant and max ±1 length step (buzz→long impossible in one year; holds by default); style family lock; facial-hair ±1 step and age gates/clean under 18; canonical anchors override; jewelry caps table (position/OVR/popularity/personality matrix plus Jalen-Hurts-like gate passes tier 3, random low-OVR lineman tier 0/1); no jewelry when persona missing beyond neutral cap; canonical band edges (22/30), age-up only on band crossing/from immutable base, no chain; jersey change on trade/same-team non-change; carry-forward no-pass path; `--no-*` toggles.
- `tests/test_portrait_season_backends.py` — fake local HTTP/command ComfyUI edit workflow (upload/prompt/history/view, timeout, invalid image, missing server → fallback error); Antigravity command adapter returns newest image, rejects paid route names (`openai`, `gemini`, `gemini_api`), never touches `GEMINI_API_KEY`/`genai`; fallback order comfyui→antigravity on failure; explicit backend selection; provenance fields.
- `tests/test_portrait_season_runner.py` — plan/run/dry-run writes nothing; resume skips approved and completed attempts, retries failed with `--retry-failed`; per-player failure doesn't abort season and exit codes; review sheet contains both images and planned reasons; `mark --ok` promotes, `--reject` leaves prior approved untouched, invalid key/verdict no-op; runner never approves.
- `tests/test_portrait_season_install.py` — approved season manifest → DDS `pack_season_<N>/<id>.dds` + CSV with season column, 512² BC3; unapproved/rejected skipped; `release_eligible=false` refused unless `--local-only`; slot validated against library/snapshot (coach block/generic/live ID refused), never reallocates slot; framing legacy default and explicit `madden_portrait` refused while unmeasured; idempotent second run byte-identical; `--dry-run` writes nothing.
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
- **Depends on:** U1–U5, Q5/Q-Base/Q-Jewelry/Q-Comfy answers, Wave-0 `player_portrait_library.json` + framing sheet, first real class base portraits
- **Done when:** one real season's plan/run/review approved by JR; for the first real trial no pack build/install until JR says all portrait work is done (Q2); then `Mu Test` proof, restart note, `Mu Base` only with JR's explicit approval; report records pack sha/version/receipt/restart.

---

## 6. Waves

| Wave | Units | Needs merged first | Why together |
|---|---|---|---|
| 1 (offline) | U1, U2 | — | Store and pure planner are independent except shared plan shape; can merge in parallel then wire |
| 2 (offline) | U3, U4 | U2 for U3; U1+U2+U3 for U4 | Backends only need the planner's pass kinds; runner ties store/policy/backends together |
| 3 (offline) | U5 | U1, U4 | Install/pack source consumes approved season manifests and review marks; touches existing tested install/pack files sequentially |
| 4 (PC/JR) | U6 | U1–U5 + Wave-0 + JR answers (`Q5`, `Q-Base`, `Q-Jewelry`, `Q-Comfy`, Q2 gate) | One reviewed real season sample and later a gated pack/restart proof |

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

- `PROJECT_SPEC.md` §2.20 (portraits/headshots): after implementation add the seasonal regeneration architecture (year-keyed portrait tree, canonical age-up band policy, hair/facial-hair continuity, jewelry gating, local ComfyUI primary/Antigravity fallback, seasonal install/pack and restart).
- Repository Layout: add `headshots/portraits/{season_store,season_policy,season_context,season_prompts,season_backends,season_runner,season_review}.py`, `tools/portrait_season.py`, `tests/test_portrait_season_*.py`, `docs/reference/SEASONAL_PORTRAIT_PIPELINE.md`, and the plan row for `docs/not_started/SEASONAL_PORTRAIT_PLAN.md` (currently the only layout change made by this plan session).
- `docs/in_progress/PORTRAIT_PIPELINE_PLAN.md` §8 / `OPEN_DECISIONS.md` D8: already updated in this session with JR's 2026-12-16 Q1–Q8 answers and the Q4 seasonal plan pointer; update once seasonal waves land.

---

## 8. Decisions for JR

| # | Question | Recommendation |
|---|---|---|
| Q-Base | What exactly does "base headshots from the CFB saves already discussed" mean: (a) the CFB-derived base headshots already in the portrait tree (`data/portraits/<key>/normalized.png` / entry `portrait.png`, photo-first or generated; CFB saves supply the players), or (b) a new extractor reading CFB save appearance fields / in-game face render (not present in `cfb_save_reader.mjs`; 2026-12-14 note said CFB's render is not a photograph)? | Recommend (a) for the seasonal base (immutable portrait-tree base), with a Wave-0 read-only check of whether CFB save appearance fields can seed initial hair/facial-hair state (b) without treating the render as a photo. |
| Q-Pop | Does "every season" cover real NFL veterans and real college draftees, or only canonical/generated/imported fictional players? | Default: regenerate canonical cast + generated/fictional/CFB-fictional players; real veterans and real-photo players stay on EA official/local-only and are never in a released `.fbmod` (Q6). Local-only seasonal preview possible if you want it. |
| Q-Jewelry | Confirm or replace the starter jewelry pools/tiers in §2.4 (thin silver chain/wristband/wrist tape → gold chain/cross/arm sleeve → thick gold chain/medallion/layered/statement) and the gate caps (position/OVR/popularity/personality table). | Use the starter tables for a first sample review; tune constants in config, not code; canonical cast gets jewelry only if its bible/JR records it. |
| Q-Comfy | Which ComfyUI workflows/models are installed on the local box for identity-preserving edits (jersey/hair/facial-hair/jewelry/age)? | Wave-0 PC check; default local ComfyUI with configured workflow template, Antigravity + Nano Banana 3 fallback; if no edit workflow fits, use Antigravity for the first sample and add a workflow later. |
| Q-Age | Confirm the canonical age-up band edges 22 (`20s`) and 30 (`30s`) from the appearance manifests as the seasonal full age-up trigger (versus the older 27/30/33/36 exploration bands), and whether canonical cast uses their approved 30s sheet rather than generating a new age edit. | Recommend yes: use the manifest 22/30 bands, canonical cast from approved 30s sheet; Q8 D8 aging bands stay held. |
| Q5 (open from `PORTRAIT_PIPELINE_PLAN`) | Framing: vanilla-framing option vs. current smaller framing — the Wave-0 comparison sheet is ready (`docs/reference/PORTRAIT_WAVE0_MEASUREMENTS.md`; contact sheet `C:\Users\jrere\Documents\MuPortraits\framing_vanilla_vs_smaller.png`); keep `legacy` default until JR chooses and refuse explicit `madden_portrait` while unmeasured. | Keep as recorded; seasonal install passes `frame_profile` through so the choice applies at DDS install time. |
| Q2 gate | Confirm no portrait pack build/install until ALL portrait work is done and you approve installation, and every `Mu Base` install still needs your word. | Enforce in U5/U6 runbook and release gate; seasonal mechanism is built and tested offline only. |
| Q-Restart | Confirm the per-season Madden restart to load the new portrait pack (already accepted in Q4). | Document in runbook; pack install requires MMC closed; no hot swap. |
