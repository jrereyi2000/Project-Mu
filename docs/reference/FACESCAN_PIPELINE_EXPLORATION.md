# Headshot → Face Scan Pipeline: Exploration and Cost Model

Design exploration, 2026-11-13, `claude-opus-5-5 (facescan-pipeline)`, from M-1400 item 2 / M-1401. **Not a plan.** No code, PC or database work was done. Every price below is an estimate. Each one gives its source and date. Where no number is known, the text says **unknown**.

Inputs read: `MOD_BUILDING.md` (§1, §3, §8), `MOD_REVERSE_ENGINEERING.md` (§2.3, §4, §5, §6), `MADDEN_COACH_RECORDS.md` (§3.12, §4.2, §6), and `PROJECT_SPEC.md` (headshots/, gpu_queue/, mod tooling).

---

## 0. Answer in one paragraph

A full cyberface per player is **technically plausible but not buildable today**, and three facts about Madden that nobody has measured yet decide whether it can be built at all (§6). The cheap part is the per-player compute. A local pipeline on the PC's 16 GB GPU costs well under **$0.05 per player** in electricity. The expensive part is a **one-time engineering effort**:
- a fixed-topology "conform" from a face model to Madden's head mesh;
- a new mesh-import path, because the harness does not import meshes (§2);
- slot assignment, meaning how each player points at his own head.

**Recommendation:** don't build generic photo→3D followed by retopology. Build a **fixed-topology deformation pipeline** instead. A parametric face model (FLAME family) is fitted to each headshot, and those parameters deform *one* Madden head template whose vertex order, UVs and skin weights never change. Retopology and rigging then become a one-time job, not a per-player job. Ship it in two tiers:
- **Tier T (texture-only)** works through today's harness: a projected face texture on the nearest generic head.
- **Tier M (mesh)** follows only if the decisive experiment in §5 passes.

---

## 1. What already exists (and what doesn't)

| Have | Where | Relevance |
|---|---|---|
| AI headshots for every generated player (front view, one image) | `headshots/local/` (SDXL/Flux/ComfyUI backends), `rookie_headshots.py`, `coach_headshots.py` | These are the pipeline's input photos. All synthetic, one view only, no profile shots |
| Portrait DDS pipeline (BC1/BC3) and a portrait-ID bank | `headshots/portrait_converter/`, `tools/coach_portrait_pack.py`, `MADDEN_COACH_RECORDS.md` §4.2 | A 2D portrait is a separate asset from a 3D head. Portrait IDs are a texture bank, not heads |
| Harness: 2D texture export/import, ebx dump/set, `.fbproject` → encrypted `.fbmod` | `tools/mmc_harness/`, `tools/mod_builder/` (MOD_BUILDING §3) | Texture stages work today. The initfs key works (`key_source: editor_builtin`, MOD_BUILDING §3), so ebx reads work too |
| Nightly GPU queue, 16 GB VRAM, Madden-idle guard | `engines/gpu_queue/` | Where bulk reconstruction runs (Tier 2 "headshots" priority) |
| Head selection fields | `GenericHeadAssetName` (string), `FaceShape`/`CoachFace` enum, 53 generic `coachhead_M_####_HS` heads (COACH_RECORDS §3.12) | Coaches pick a head **by asset name**. The equivalent player field is **not documented**. We know only that player `CharacterVisuals.RawData` is plain JSON (COACH_RECORDS §6) |
| Proof that third parties replace player heads | *Hair Fix and Faces* mod: player-head **MeshSet** + textures + 12 `*_playerhead_brt` **bundle** records (MOD_REVERSE_ENGINEERING §2.3, §4) | Head replacement is possible in principle. It took bundle records, which our harness has never written |

**Missing:**
- The harness has **no mesh command**. MOD_BUILDING §8: "Meshes, audio, animation and face scans are out of scope." MeshSet import exists only in MMC Editor's window, through the MeshSet plugin plus `libfbxsdk.dll` (MOD_REVERSE_ENGINEERING §5). The brief's "mesh import needs the key" is half right. The key is solved for ebx, so the real gap is that nobody has written an `import-mesh` harness command. That command needs the key, because a MeshSet is an ebx asset plus a res and chunks, so it is buildable in principle.
- Asset *duplication* (a new head asset rather than a replaced one) and *bundle* records are also window-only today (MOD_REVERSE_ENGINEERING §6).

---

## 2. The stages

| # | Stage | What it does | Tool path in Project Mu | Works today? |
|---|---|---|---|---|
| 1 | **Photo normalisation** | Crop and align (5-point landmarks), remove the background, de-light toward flat albedo, mask out the helmet, cap or headband. Reject any image where the face is under ~256 px | `headshots/process_headshots.py` (background removal) + a landmark detector (MediaPipe / InsightFace) | Mostly. Landmarks and de-lighting are new code |
| 2 | **3D head reconstruction** | Single image → FLAME shape (+ expression set to neutral) + albedo estimate | Local: **SMIRK / EMOCA v2 / MICA / DECA** (open research FLAME fitters, ~1–5 s each on a GPU). Optional reference: a generic image→3D model (Hunyuan3D-2.x, TRELLIS) for hair and shape cross-checks only | New, offline, WSL + GPU queue |
| 3 | **Retopo / decimate to the game's mesh budget** | **Not done per player.** One time: wrap FLAME topology onto the Madden head template (a correspondence map), with a vertex count matched to each LOD. Per player: FLAME params → displacement → the template's own vertices. LODs come from the same map | One-time: Blender + a wrap tool (R3DS Wrap, or a scripted non-rigid ICP). Per player: numpy | New. The one-time job needs the template exported first (§5) |
| 4 | **UV / texture projection** | Project the aligned photo into the **template's UV space**. Inpaint the sides and back of the head with a UV-space diffusion pass. Write diffuse; reuse the template's normal/spec maps, or bake a light normal map | Projection: numpy / nvdiffrast. Inpaint: the SDXL/Flux backend already in `headshots/local/backends.py`, using a UV-mask prompt. DDS: `portrait_converter` or the harness's own encoder | Projection and inpaint are new. DDS encoding exists |
| 5 | **Rig / skeleton conform** | Keep the template's vertex order and skin weights, so the skeleton fit is inherited. Check that the deformed head still sits on the neck joint (fix the neck seam ring) | Falls out of stage 3's design. Blendshapes/morphs on Madden heads: **unknown** | Free *if* the template keeps its weights after FBX export and re-import (§5) |
| 6 | **Export to the game's format** | FBX (mesh + LODs) → MeshSet import. Textures go in through `import-texture` | **Tier T:** harness `import-texture` (works). **Tier M:** MMC Editor window (MeshSet plugin) by hand or through the pilot, or a new harness `import-mesh` command that wraps the MeshSet plugin's FBX importer | Tier T yes. Tier M is window-only |
| 7 | **Install as a cyberface** | Point the player at the new head: either replace an existing head asset in place (a "slot" model, like portrait IDs), or duplicate one into a new asset + bundle. Then write the player's head field in the save. Build one `.fbmod`, install it into a pack, check in game | Harness `export-mod` + `mod_builder install`. Save write through `save_writer` (player head field **unknown**) | The slot model probably works for textures. Duplication and bundle records do not work today |

**Tier T (texture-only cyberface).** Stages 1, 2 and 4 pick the nearest of the generic heads by FLAME shape and project a texture onto it. Stage 6 is `texture-replace` on that slot's face diffuse. It needs no mesh work at all, so most of it could be built today. Its limit is that the head *shape* is generic. Because textures are shared per head asset, it also needs one head slot per player (risk 1, §6).

**Tier M (full mesh).** All seven stages. It is blocked on the mesh import path.

---

## 3. Model choices

### 3.1 Which agent tier designs the pipeline

- **Prototype and design on Claude Opus 5.5 (Medium), or on Gemini 4 Hydrogen if the Claude windows are short** (M-1400's lesson). Why: the hard part is a cross-cutting design across three layers: Frostbite MeshSet internals, 3D geometry, and our harness. It runs on scarce evidence, and one wrong assumption costs a PC session. That is the kind of work where the strongest reasoner saves the most. One spike brief plus one design doc is enough. This is not a long session.
- **Build units on DeepSeek** (per CLAUDE.md `/execute-plan`): landmarks, projection, DDS, the queue handler, recipe ops. They are well specified once the template facts are known.
- **Audit on Codex / Argon / Hydrogen.** The never-call list in `test_mmc_harness.py` must stay intact for any new `import-mesh` command.
- The window-route MeshSet import, if needed, is **pilot / computer-use** work. A Muse session may do it under its limits (CLAUDE.md).

### 3.2 Which 3D/vision models to run per stage

| Stage | Prototype on (local, $0 marginal) | Money-no-object alternative |
|---|---|---|
| 1 Normalise | MediaPipe FaceMesh or InsightFace landmarks. Existing background removal. A de-lighting pass, e.g. the IC-Light family or a simple shading-ratio estimate | The same. This stage doesn't gain from money |
| 2 Reconstruct | **SMIRK or MICA** (FLAME shape from one image; research licences, so **check the licence terms**), with DECA/EMOCA as fallbacks | Commercial head generators: Hyper3D Rodin, Meshy, Tripo, or Hunyuan3D-2.x hosted. These give arbitrary topology, so they work only as a shape reference that is then wrapped |
| 3 Conform | Scripted non-rigid ICP / wrap in Blender (one time) | R3DS Wrap licence + a contract 3D artist for the template wrap and LODs |
| 4 Texture | Photo projection + SDXL/Flux UV inpainting on the existing backend | Hunyuan3D-Paint / commercial texturing, then an artist touch-up per head |
| 5 Rig | Inherited from the template | An artist re-weights per head (only if the morphs need it) |

**Prototype on local, open models.** It costs nothing per run, it is reproducible, it runs on the GPU queue overnight, and FLAME's fixed topology is what makes stages 3 and 5 one-time jobs. Generic image→3D models give an unordered mesh that has to be retopologised every time, so they are the wrong backbone. Keep them as a reference only.

---

## 4. Cost model, 2,847 players

**Scope note:** 2,847 is the upper bound. Players carried over from the real 2026 roster probably already have EA cyberfaces. The pipeline only *needs* to cover generated players (rookie classes, created players), and their count is **unknown** (it is not in the snapshot docs read here). A realistic yearly load is one rookie class plus undrafted signings, roughly **300–500 new faces a season (estimate)**.

### 4.1 Unit prices used

The prices below come from my own knowledge, cut off June 2026. **None were checked live in this session, so check them before spending anything.**

| Item | Estimate | Source / date |
|---|---|---|
| PC electricity | ~$0.15–0.20 per kWh; PC under load ~0.4–0.5 kW | US residential average, recalled (EIA, 2025). JR's actual tariff is **unknown** |
| Local per-player compute | ~1–3 GPU-min (fit ~5 s + UV inpaint ~30–90 s + encode) | Estimate from SDXL inpaint speeds on a 16 GB card. **Not measured** |
| Cloud GPU (RTX 4090 class) | ~$0.35–0.70 per hour | RunPod / Vast.ai list prices as recalled, 2025–H1 2026 |
| Cloud GPU (H100) | ~$2–3 per hour | The same sources, same dates |
| Hosted image→3D API | ~$0.02–0.50 per generation (TRELLIS low end; Hunyuan3D / Tripo middle; Rodin high end) | fal.ai / vendor pricing pages as recalled, H1 2026. **Quality per price for heads is unknown** |
| Meshy / Tripo subscriptions | ~$20–60 per month for a few hundred to ~1,000 generations | Vendor plans as recalled, 2025–H1 2026 |
| Contract 3D artist, head cleanup | ~$50–300 per head | Freelance market estimate, **highly uncertain** |
| R3DS Wrap licence | **unknown** (it has been a few hundred dollars a year) | Recalled, not checked |
| Agent time (Claude / Codex / DeepSeek) | $0 marginal: subscription quota, not metered | Project Mu runs on plans (CLAUDE.md). Quota is the real limit |
| JR's in-game QA | **unknown**: hours, not dollars | Sample-check only. 2,847 heads can't all be checked by eye |

### 4.2 (a) Money is no object

| Line | Per player | 2,847 players (first build) | Per season refresh (~400 new + aging pass on everyone) |
|---|---|---|---|
| Hosted top-tier image→3D (shape reference) | ~$0.50 | ~$1,400 | ~$200 + aging re-gens ~$1,400 |
| H100 cloud for fit + texture at high resolution (~5 min) | ~$0.20 | ~$600 | ~$80 + ~$600 |
| Artist cleanup and texture touch-up | ~$50–300 | **~$140k–850k** | ~$20k–120k (new faces) + aging texture passes **unknown** |
| One-time: artist template wrap + LODs, Wrap licence, an engineer for `import-mesh` | — | ~$5k–20k (estimate) | — |
| **Total** | **~$50–300** (artist-dominated) | **~$150k–870k** | **~$22k–125k** |

What the money buys is mainly artist QA on every head, not compute. Without artists, the money-no-object line falls to about $2–3k, and quality is then limited by single-image reconstruction, not by spend.

### 4.3 (b) Realistic monthly budget

This assumes the local pipeline on the PC's GPU queue overnight, with cloud only for a backlog burst.

| Line | Per player | 2,847 players (first build) | Per season refresh (~400 new; aging = texture-only re-project of ~2,847) |
|---|---|---|---|
| Local GPU, electricity (~2 min × 0.45 kW) | ~$0.003 | ~$8–10, ~95 GPU-hours ≈ 8–12 nights | ~$1 new + ~$4 aging (texture pass ~1 min) |
| Optional cloud burst (4090, to finish in a weekend) | ~$0.02 | ~$35–70 | ~$5 + ~$20 |
| Optional hosted 3D for the top ~100 stars | ~$0.30 | ~$30 | ~$10 |
| **Per player** | **~$0.003 local, ~$0.03 with the burst** | | |
| **Total** | | **~$10 local, ~$110 with every option** | **~$5 local, ~$35 with every option** |

**Monthly budget recommendation: $25 a month** (electricity plus an occasional cloud burst), and **$50–100 a month** for one or two months during the first build if JR wants it finished in a weekend rather than over two weeks of nights. The real costs are the **one-time engineering** (§5 experiment, conform, `import-mesh`, which is Opus/DeepSeek/auditor quota) and **JR's in-game QA time**. Neither is in dollars.

---

## 5. The cheapest decisive experiment

**One head, round-tripped, no AI involved.** It costs about one PC session and $0. It decides between Tier M and Tier T and fixes the template facts every later stage needs.

1. In MMC Editor, find one generated-player head asset (`*_playerhead*` / `coachhead_M_####_HS` for a coach equivalent) with `tools.mod_builder find playerhead`. Export its MeshSet to FBX and its textures to PNG.
2. **Record:** vertex and triangle count per LOD, number of LODs, UV layout, bones and skin weights in the FBX, whether there are blendshapes, and the texture sizes and formats (diffuse / normal / spec).
3. In Blender, make one obvious edit (scale the nose by 1.5×) and keep vertex order. Re-import through the MeshSet plugin. Repaint the diffuse (a red forehead) and import it through the harness's `import-texture`.
4. Export the mod, install it into Mu Test, and have JR (or the pilot, through `/madden-spike`) look at that player in game.
5. Also read the player's head field from a snapshot to see whether a player selects his head by asset name the way coaches do (`GenericHeadAssetName`).

**What each outcome means:**
- Nose and paint both show: Tier M is viable. Next, design the conform.
- Only the paint shows: Tier T only, until mesh import is understood.
- The game crashes: mesh import needs bundle or LOD handling we don't have, so stop at Tier T.
- The paint shows on *every* player using that generic head: textures are per asset, and slot assignment (risk 1) becomes the critical path.

Write the result up as a spike brief for `/madden-spike`, plus a short entry in `MOD_REVERSE_ENGINEERING.md`.

---

## 6. Top three things that could make it infeasible

1. **Per-player head slots.** A unique face needs a unique head asset, or at least a unique texture set, for each player. If a player can only pick from a fixed set of existing heads, the options are: replace existing heads in place, which limits us to however many named player heads ship in the game (count **unknown**) and overwrites real players' faces; or duplicate assets and write new `*_playerhead_brt` bundle records, which only the window can do and which has never been done here. If neither works at scale, the pipeline caps at "nearest generic head + texture", shared across players.
2. **Mesh import constraints.** The MeshSet importer may need exact vertex counts, LOD counts or bone sets. Madden heads may also carry facial morphs or blendshapes that a deformed mesh breaks. And there is no headless path: a 2,847-head build through a GUI window is not realistic without a new harness `import-mesh` command, which is new C# against MMC's MeshSet plugin and needs a never-call review. Hair Fix (built for game build 3235055) crashing on the current build (MOD_INSTALL §4) shows how fragile head mods are across patches.
3. **Mod size and patch churn.** Rough sizes per player: a 1024² BC7 diffuse is ~1.4 MB with mips, and diffuse + normal + spec is ~4 MB. At 2048² it is ~16 MB. That puts a full league at **~11–45 GB** of mod. Real head texture sizes are **unknown** until the §5 experiment. Mod Manager apply time and game memory at that scale are **unknown**. Every game patch forces a full rebuild (MOD_BUILDING §8: "Rebuild after a game patch"), at 13–47 s per harness call.

**Smaller risks:**
- Licences of FLAME and the research fitters (non-commercial terms are fine for JR's personal, offline use, but check them).
- Single-view synthetic portraits make for uncanny 3D. The back of the head and the profile are guessed.
- In-game QA can't scale to 2,847 heads, so it has to rely on automated pilot screenshots compared against the source headshot.

---

## 7. Recommendation

1. Run the §5 experiment first ($0, one PC session). Don't design further until it reports.
2. If Tier M passes: design the FLAME → template conform (Opus or Hydrogen design session), then a harness `import-mesh` command and the per-stage units (DeepSeek), audited by Codex, Argon or Hydrogen. Build on local models only. Budget **$25 a month**.
3. If only Tier T passes: build the texture-only cyberface for **new generated players only** (~300–500 a season, ~$5 a season), and keep the portrait-ID work (`portrait-aging`) as the 2D counterpart.
4. Don't pay for commercial image→3D or artists until a Tier M head has been seen in game. Single-image reconstruction, not budget, limits the quality.
