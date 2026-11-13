# Cyberface Tutorial Review — what "Madden 25 – Cyberface Tutorial" actually teaches

Review of the tutorial video **"Madden 25 – Cyberface Tutorial"** from its captions, for the headshot → cyberface pipeline.
Written 2026-11-13 by `deepseek-v4.1-flash (facescan-video-review)` under board brief **M-1429** item 4. **It is an evidence note, not a plan, and nothing was built** (no code, no PC, no GPU, no database, no mod).

Sources read: `data/reference/cyberface_tutorial_en.txt` (7,558 words, de-duplicated) and the raw `data/reference/cyberface_tutorial_en.vtt` (2,325 cues, rolling captions). Citations `[vtt mm:ss]` resolve in the `.vtt`; the tutorial runs about 55 minutes. Compared against `FACESCAN_PIPELINE_EXPLORATION.md` §2–§4 (stages, model choices, cost model). Cross-checks against facts already in the repo are marked, because they decide whether a video about Madden 25 transfers to our Madden 27 toolchain: `MMC_MOD_SURVEY.md` §1/§4, `MOD_REVERSE_ENGINEERING.md` §5–§6, `MOD_BUILDING.md` §8.

---

## 0. Answer in one paragraph

The video **does not teach photo → 3D reconstruction**. It teaches **base-swap**: pick the EA-scanned head that already looks most like the target, export that head's two files (a colour texture as PNG and the mesh as FBX), AI-swap the target's photo onto the texture in a browser tool and clean it up in Paint.NET, import the mesh into Blender, paint the new texture on it, and **sculpt the existing head with a grab brush** until it reads as the new person; then import texture and mesh back over the same head asset in the mod editor, **duplicate that face asset** under a new name, export a `.fbmod`, apply it in the mod manager, and **paste the new asset name into the player's `AssetName` field** in a franchise editor before launching the game. There is no reconstruction, no retopology, no UV unwrap, no rigging, no normal or specular map, and no hair work. One diffuse PNG at **2048×2048**. About **one hour per face** (the harder one he had just finished took 1 h 15 m) `[vtt 00:01:19]` `[vtt 00:55:00]`. That is the same *fixed-topology* thesis `FACESCAN_PIPELINE_EXPLORATION.md` §7 recommends, done by hand — and it settles the **slot mechanism** (§2 stage 7's "player head field: unknown") and the **mesh import shape** (§2 stage 6) that the doc lists as unknown.

---

## 1. Evidence and its limits

- **Captions only. I have not seen a frame.** Every "he clicks X" below means *the captions say he clicks X*. Where a conclusion needs the picture, it is tagged **[inferred]** and the words it rests on are quoted.
- The transcript is a **rolling-caption stream**: each cue repeats the previous line, which is why the de-duplicated `.txt` exists and why the `.vtt` looks 4× longer than the speech. Word timings are usable to ±1 s; phrase timings below are first-spoken.
- **The game is Madden 25**, inside the 1994 mod. He says 26 is "a minor change" and that the Discord has the 26 tutorials; **he never mentions 27** `[vtt 00:00:19]` `[vtt 00:00:23]`.
- **The tools are the Frosty family.** Our MMC Editor is *a Frosty Editor fork* (`MOD_REVERSE_ENGINEERING.md` §5, line 178) and MMC Modding Tools v1.1.0.7 is advertised for Madden 27 with "textures, **mesh and face duplication**" (`MMC_MOD_SURVEY.md` §1, line 11). So the tutorial's tool class exists on 27 — but no step of his is proven on 27, which is the whole of §5 below.
- The author is a working face maker in the community ("my classic faces"), and numbers in this doc are his, not measurements on our PC.

---

## 2. The actual method, step by step

### 2.1 The ten steps

| # | Step | Where | What he actually does |
|---|---|---|---|
| 1 | Pick the target | Discord "players needed" list | Choose a player with no cyberface. The whole video is one player: Leon Lett, defensive tackle, 1990s Cowboys `[vtt 00:02:00]` |
| 2 | Reference photos | Google / Getty Images, snipping tool | A **frontal, well-lit, neutral-expression** photo, not too old; **plus a profile or near-profile shot** to check proportions later. Saved to the desktop `[vtt 00:03:06]`–`[vtt 00:04:53]` |
| 3 | Choose the base head | Frosty Editor | `Content → Characters → Player → Players`, the list of every player *and generic* head. Filter by position, look for a head with similar **shape, hair and facial hair**, then confirm that player actually **has an EA face scan** `[vtt 00:01:46]` `[vtt 00:05:40]`–`[vtt 00:07:18]` |
| 4 | Export the base head's two files | Frosty Editor | (a) the **colour texture** → `Export` → **PNG**; (b) the **mesh** → right panel `Compute graph` → ⋯ → **Clear assigned object** → `Export` with **character skeleton, FBX 2012, scale centimetres, "flatten hierarchy" the only box ticked** `[vtt 00:08:06]`–`[vtt 00:09:05]` |
| 5 | Clean the texture | **Paint.NET** | Clone-stamp the base player's beard off (Ctrl+click sets the source; brush ~65 px, low hardness), so the AI step does not carry the beard onto the new face `[vtt 00:12:37]`–`[vtt 00:16:00]` |
| 6 | AI face swap | **aifaceswap.io** (browser) | Base = the cleaned game texture, target = the photo → swap → upscale → download; **may need re-running** (it times out, and re-uses an old chat) `[vtt 00:12:03]` `[vtt 00:17:13]` |
| 7 | Optional upscale | **ChatGPT** | Upload the swapped texture, "make this higher quality, keep all proportions exactly, do not change mouth size/position, eyes, nose or lips"; files renamed `custom not real` / `original texture` so the model does not refuse it as a deepfake `[vtt 00:17:59]`–`[vtt 00:18:40]` |
| 8 | Composite and align | Paint.NET | Resize the exported game texture to **2048×2048** → `Layers → Import from File` the AI texture → **erase with a big soft eraser down to the original layer** at mouth corners, **whole lips**, **ears** and the **eye/lid region**, keeping the AI texture for skin and cheeks. Save as **PNG (flatten)** `[vtt 00:21:36]`–`[vtt 00:24:20]` |
| 9 | Sculpt | **Blender** | Delete camera/cube/light → `Import FBX` → close the **skeleton** under *reference*, keep only the **head LOD 0** (`head load zero match load 00` in the captions) `[vtt 00:11:03]` → add a material, `Shift+A → Texture → Image Texture`, wire **Color → Base Color**, open the PNG → `Sculpt` mode, **Grab** brush, **X mirror on/off** per feature; start with the big shapes (jaw, cheeks, chin), then nose, lips, brows, ears, always checking against both photos `[vtt 00:25:00]`–`[vtt 00:44:00]` |
| 10 | Export the sculpt | Blender | Object mode, **all LODs visible and every LOD plus the collection selected**, `File → Export → FBX`: **Select Objects = armature + mesh only**; `Geometry → Triangulate Faces` + `Tangent Space`; the rest as the import settings `[vtt 00:47:04]`–`[vtt 00:47:20]` |
| 11 | Duplicate the face asset | Frosty Editor | Select the base player's **object blueprint** (first entry in the player file) → **`Tools → Duplicate Face`** → new name in **LastFirst** form (`Let Leon`) plus a number suffix → then place it under `Content → Characters → Player → Players → L` (the letter folder) and **Save**, which writes the duplicated asset `[vtt 00:44:59]`–`[vtt 00:46:30]` |
| 12 | Import over the new asset | Frosty Editor | **Import the PNG** over the asset's colour file; **Import the FBX** over the player mesh (the EA mesh); the viewport shows the new model `[vtt 00:46:40]`–`[vtt 00:47:40]` |
| 13 | Export the mod | Frosty Editor | `File → Export to mod`: title, author (`Kmac`), version 1, mod icon, and the **asset name** written into the mod text for users to copy `[vtt 00:48:05]`–`[vtt 00:48:45]` |
| 14 | Install | Mod Manager | `Mods → Madden 25`, name the mod, **apply**, and **order it above/below** other mods as the pack needs (in the 1994 mod it must come after the splash-screen mod) `[vtt 00:48:50]`–`[vtt 00:50:33]` |
| 15 | Point the player at it | **MyFranchise Tool** | Open the offline franchise → Dallas roster → the player → `Edit` → the **`AssetName`** field, which currently holds an **autogenerated** name → paste the new name → `Save`, `Save`, `Close` `[vtt 00:49:18]`–`[vtt 00:50:20]` |
| 16 | Check in game | Madden 25 | Launch, franchise → roster → Cowboys → the player → look at him `[vtt 00:50:40]`–`[vtt 00:51:30]` |
| 17 | Iterate | Blender → Frosty → Mod Manager → game | Tweak the cheek/eyebrow, re-export FBX, re-import over the mesh, re-export the mod (`Overwrite`), **restart the game**. The mechanical loop is minutes; the judging is his eye `[vtt 00:54:00]`–`[vtt 00:54:50]` |

### 2.2 The artifacts — how many, what format, what size

| Artifact | Format | Size | Produced by | Consumed by |
|---|---|---|---|---|
| Base head **colour texture** | **PNG** (Frosty `Export`) | exported as-is; re-authored at **2048×2048** `[vtt 00:21:36]` | Frosty Editor | Paint.NET |
| Cleaned texture | PNG | 2048² after resize | Paint.NET | aifaceswap.io |
| AI-swapped texture | PNG/JPG (site download) | unknown, upscaled on site | aifaceswap.io | Paint.NET |
| Composed texture | **PNG**, flattened | **2048×2048** | Paint.NET | Frosty import |
| Base head **mesh** | **FBX 2012**, cm, flatten hierarchy | unknown vertex count; the head is exported with its LOD chain and its armature | Frosty Editor | Blender |
| Sculpted mesh | **FBX**, armature + mesh, triangulated, tangents | same topology as the base — **he only moves vertices** | Blender | Frosty import |
| New face asset | a Frosty **asset** named `Let_Leon_2500`-style, duplicated from the base | carries its own texture + mesh | `Tools → Duplicate Face` | the mod |
| Mod | `.fbmod` | not stated | Frosty `Export to mod` | Mod Manager |
| Save edit | one **`AssetName` string** on one player row | n/a | MyFranchise Tool | the game |

**Only one texture file is touched.** The asset has more than one ("*the color file is a texture file*" `[vtt 00:08:31]`), and he exports only the colour one: no normal map, no specular/roughness, no masks. This one fact changes the mod-size arithmetic in §4.3 of the exploration (see §3.3 row 6).

### 2.3 The exact settings (the transferable part)

- **Frosty → FBX (base head):** right panel `Compute graph` → ⋯ → **Clear assigned object**; then `Export` with **character skeleton**, **version FBX 2012**, **scale centimetres**, **flatten hierarchy = the only item checked** `[vtt 00:08:44]`–`[vtt 00:09:05]`.
- **Blender → FBX (the sculpt):** `Select Objects` = **armature + mesh only**; `Geometry` = **Triangulate Faces** + **Tangent Space**; everything else as above `[vtt 00:47:04]`–`[vtt 00:47:20]`; every LOD and the collection **visible and highlighted** before export `[vtt 00:47:00]`.
- **Texture:** author at **2048×2048**, save **PNG**, flatten on save; import it over the asset's colour file.
- **Asset name:** `LastFirst` + digits, e.g. `Let_Leon_2500`; he says he does not know whether the number matters but does it anyway `[vtt 00:45:20]`.

### 2.4 Who does what

| Tool | Its job in his flow | What it does **not** do |
|---|---|---|
| **Frosty Editor** | browse the asset tree, export the base head's texture and mesh, **duplicate the face asset**, import texture and mesh, export the mod | no sculpting, no texture painting beyond import |
| **Paint.NET** | beard removal, resize, layer composite, eraser alignment, flatten to PNG | no 3D |
| **aifaceswap.io** | identity transfer onto the texture | no alignment; produces something that must be corrected by hand |
| **ChatGPT** | optional texture upscale, prompt-constrained | unreliable; produces nonsense when the chat context is wrong `[vtt 00:19:40]` |
| **Blender** | put the texture on the head, **sculpt the shape**, export the FBX | no asset knowledge, no LOD generation |
| **Mod Manager** | apply the pack, set load order | nothing else |
| **MyFranchise Tool** | write the **`AssetName`** into the franchise save | nothing in 3D |
| **The game** | the only check | he never assigns a face inside the game |

### 2.5 What the method deliberately does not do

- **No retopology, no UV unwrap, no rigging.** He edits an existing head and keeps its topology, UVs and skinning.
- **No normal/spec/mask maps.** One diffuse.
- **No hair, beard or brow mesh.** "Your hair meshes are going to be separate files. So the more you mess with the head, the more it's going to look wonky" `[vtt 00:43:10]` — so he avoids changing the skull outline much.
- **No in-game face assignment and no engine-side "face scan" feature.** The link between player and face is a **save field**.
- **No batch anything.** One player, one hour, one asset.

---

## 3. Comparison with `FACESCAN_PIPELINE_EXPLORATION.md` §2–§4

### 3.1 The comparison table

Verdicts: **SETTLES** = the video answers a question the doc leaves open (or confirms a recommendation with a working example). **CONTRADICTS** = the video's working method disagrees with the doc's stated design. **OPEN** = the video neither answers it nor is answered by it.

| # | Question | What the video does | What the doc says (§2–§4) | Verdict |
|---|---|---|---|---|
| 1 | Where does the 3D shape come from? | A **chosen EA-scanned head**, sculpted to the target `[vtt 00:05:40]`–`[vtt 00:06:00]` | Stage 2: a FLAME fit **generates** the shape, then a one-time conform (§2 line 44) | **CONTRADICTS** the shape *source*; **SETTLES** that fixed topology is the working model |
| 2 | Is retopology needed per player? | Never. Only vertices move in sculpt mode | Stage 3: one-time FLAME→template wrap, vertex count matched **per LOD** (§2 line 45) | **CONTRADICTS** — if you start from a game head, the wrap is not a stage at all |
| 3 | Does the FBX carry a rig? | Yes: `reference → skeleton`, and the export requires **armature + mesh** `[vtt 00:11:03]` `[vtt 00:47:04]` | Stage 5: keep vertex order + skin weights; "free *if* the template keeps its weights after FBX round-trip" (§2 line 47) | **SETTLES** that the asset is skinned and the FBX must contain the armature; **leaves open** whether weights survive the MMC importer |
| 4 | What does a mesh import need? | One `Import` over the player mesh; the FBX carries the **whole LOD chain**; only **LOD 0** is sculpted `[vtt 00:47:00]`–`[vtt 00:48:00]` | Stage 6: FBX (mesh + LODs) → MeshSet import, "window-only", risk that it needs exact vertex/LOD counts (§2 line 48, §6 risk 2) | **SETTLES** the input's shape (armature + full LOD chain, triangulated, tangents); **OPEN** whether MMC 27's importer takes it |
| 5 | What FBX dialect? | FBX **2012**, **centimetres**, **flatten hierarchy**, triangulate + tangents (§2.3) | Not specified | **SETTLES** — a concrete recipe to try first |
| 6 | How many texture maps? | **One diffuse.** Other maps untouched `[vtt 00:08:31]` | Stage 4 writes diffuse, "reuse the template's normal/spec maps"; but §4.3 sizes the mod as **diffuse + normal + spec ≈ 4 MB at 1024², ≈16 MB at 2048²**, → 11–45 GB a league (line 153) | **CONTRADICTS** the §4.3 size model: one 2048² BC7 diffuse + mips ≈ **5.3 MB/head**, so ~**15 GB** for 2,847, ~**2 GB** for a 400-player class. Whole-league mod size is not the blocker §4.3 implies |
| 7 | What resolution? | **2048×2048** working size `[vtt 00:21:36]` | "Unknown until §5" (line 153) | **SETTLES** the working size; **OPEN** what the game's own texture is before resize |
| 8 | Is projection + inpainting enough for the texture? | No: the AI texture is **composited over the game texture and erased back to the original** at **eyelids, eyes, ears, mouth corners and lips** `[vtt 00:22:10]`–`[vtt 00:24:20]` | Stage 4: project the aligned photo into the template's UV space and **inpaint the sides and back** (line 46) | **CONTRADICTS** "projection is the texture stage": feature *alignment* between texture and mesh is the quality-critical step, and the eye region must stay the asset's own or **the blink breaks** ("*when he blinks … there's not an open eye as an eyelid*" `[vtt 00:24:07]`) |
| 9 | How is a player pointed at his face? | Duplicate the face asset under a new name, then paste that name into the player's **`AssetName`** in a franchise editor `[vtt 00:44:59]` `[vtt 00:49:18]` | Stage 7: "write the player's head field in the save (**unknown**)"; either replace in place or duplicate + bundle records (§2 line 49, §6 risk 1) | **SETTLES** the mechanism: **one duplicated asset per player + an `AssetName` string in the save**. It also matches what our own survey already recorded — *"Portrait ID and AssetName are the two fields that tie a player to his portrait and cyberface"* (`MMC_MOD_SURVEY.md` §4, line 50) |
| 10 | Is duplication a hard blocker? | One menu action: `Tools → Duplicate Face` `[vtt 00:44:59]` | §1: "asset *duplication* … window-only today"; §6 risk 1 calls it the thing that may cap the pipeline (line 35, line 151) | **CONTRADICTS** the implied difficulty: duplication is a shipped, one-click tool in this editor family, and MMC v1.1.0.7 advertises **"mesh and face duplication"** for M27 (`MMC_MOD_SURVEY.md` §1, line 11). The open part is only whether M27's duplicate writes the bundle records the Hair Fix mod needed |
| 11 | How is the mod installed and ordered? | `Export to mod` → Mod Manager → **apply**, and **order matters** (after the splash-screen mod) `[vtt 00:48:50]`–`[vtt 00:50:33]` | Stage 7: harness `export-mod` + `mod_builder install` | **SETTLES** — our install flow already matches; load order is a real constraint we already handle (`MOD_INSTALL.md` §3) |
| 12 | Where is the head field written? | In **MyFranchise Tool** on the offline franchise file, offline, before launch `[vtt 00:49:18]` | Stage 7: `save_writer`, field unknown | **SETTLES** that it is a plain **save-table string write**, not an engine or mod action — the same class of write Mu already does for coaches (`GenericHeadAssetName`) |
| 13 | How is quality judged? | By eye on the roster screen, then iterate | §4: "JR's in-game QA — unknown hours, sample-check only" | **SETTLES** the loop's shape (screenshot + eye), not its scalability |
| 14 | How long does a face take? | **~1 hour**; the hard one **1 h 15 m**; "the really good ones can take some time" `[vtt 00:01:19]` `[vtt 00:55:00]` | §4.1: contract artist **$50–300/head**, "highly uncertain" (line 96); local compute 1–3 GPU-min | **SETTLES** the human line: **1 h/face at the bottom of that band** (≈$30–75 at $30–75/h). It also prices the scale plainly: 400 faces a season ≈ **400 hours of sculpting** |
| 15 | What makes a good input photo? | Frontal, **well lit**, neutral expression, not too old, **plus a profile** for proportions `[vtt 00:03:06]`–`[vtt 00:04:53]` | Stage 1 normalises, de-lights, rejects <256 px; §6: synthetic single-view portraits make for uncanny 3D, "the profile is guessed" | **SETTLES** his criteria and **confirms** the profile gap: Mu's generated headshots satisfy the frontal/lighting criteria outright (no background, no helmet, even light) but **have no profile** |
| 16 | Lower LODs? | Exports the whole chain but sculpts only LOD 0 **[inferred]** — so LOD 1..n stay the *base player's* geometry | not addressed | **OPEN**, and a trap worth naming: the face likely reverts to the base head at distance unless the LODs are regenerated or sculpted too |
| 17 | Hair and facial hair? | Separate mesh files, not touched; head edits make hair sit wrong `[vtt 00:43:10]` | not in §2–§4 (`COACH_DONOR_PHOTOS`, portrait work are 2D) | **OPEN** — for generated players with arbitrary hair this is unsolved |
| 18 | Madden 27? | never mentioned; 26 called "a minor change" `[vtt 00:00:19]` | our target | **OPEN** |
| 19 | Blendshapes / facial morphs? | not mentioned | §6 risk 2: heads may carry morphs a deformed mesh breaks | **OPEN** |
| 20 | Tool and likeness policy? | Public face-swap site + ChatGPT; files renamed to get past safety checks `[vtt 00:17:59]` | not addressed | **OPEN** — and much less pressing for Mu, whose inputs are already synthetic |

### 3.2 What it SETTLES for our pipeline

1. **The slot mechanism is a save field, and it is per player.** `AssetName` on the player row, written offline by a franchise editor. This is the answer §2 stage 7 calls unknown, and it matches `MMC_MOD_SURVEY.md` §4 independently. For Mu it means the "install as a cyberface" stage is **a `save_writer` string write plus a mod that carries the asset**, not an engine feature.
2. **Per-player unique heads come from duplicating the asset, not from replacing shipped ones.** The doc offered "replace in place" (limited to shipped heads, overwrites real players) or "duplicate + bundle records" (window-only, never done here). The video shows duplicate-and-point is the community's normal route, in one menu action. MMC 27 advertises the same facility.
3. **The mesh import's input is now a recipe, not a research question:** FBX 2012, centimetres, flatten hierarchy, armature + mesh only, triangulate + tangent space, full LOD chain, and `Clear assigned object` on the source mesh before export. That is the first thing to try in MMC 27's MeshSet importer.
4. **The sculpt is vertex displacement on a fixed topology** — no retopo, no unwrap, no re-rig. This confirms §7's "fixed-topology deformation" recommendation from the manual side, and it means a *machine* version (FLAME params → displacement field on the chosen head) is deform-the-template, exactly as the doc proposes.
5. **A cyberface is one diffuse texture.** No normal/spec authoring. The mod-size argument in §4.3 shrinks by ~3× and stops being a feasibility risk.
6. **Feature alignment beats projection fidelity.** The eye/lid, ear and mouth-corner regions must come from the asset's own texture or the face animates wrong (the blink). Any automated texture stage needs a **UV-region keep-mask**, not a blanket projection.
7. **The scale anchor:** ~1 h skilled labour per face, and a minutes-long mechanical loop (re-export → re-import → rebuild → restart).

### 3.3 What it CONTRADICTS in the exploration doc

1. **§2 stage 2 (3D reconstruction as the shape source).** The working method needs no photo→3D at all: shape comes from *choosing a base head* and *displacing it*. FLAME/MICA stay useful as a **similarity measure and a displacement generator**, not as a mesh factory. As written, the doc's stage 2 would build a head from scratch and then throw its topology away in stage 3 — the video's order is the reverse and cheaper.
2. **§2 stage 3 (retopo/decimate per LOD).** There is no retopology in the real workflow. The "hard one-time job" the doc budgets (R3DS Wrap or scripted non-rigid ICP) disappears if the template is a game head, because the game head already *is* the wrap target.
3. **§2 stage 4 (projection + inpaint).** Insufficient on its own: the video's quality comes from compositing with a **keep-mask over the asset's own eye/lid, ear and lip regions**, and from re-using the game's own texture wherever the AI texture lands wrong. Projection without feature alignment produces a face that blinks wrong.
4. **§4.3's mod-size model** (diffuse + normal + spec, 4 MB at 1024², 16 MB at 2048², 11–45 GB a league). One diffuse at 2048² BC7 + mips ≈ **5.3 MB/head** → **~15 GB** for 2,847 players, **~2 GB** for a 400-player class. The blocker is not size.
5. **§1 / §6 risk 1's framing of duplication** as the thing that may cap the pipeline. Duplication is a shipped one-click tool in this editor family (and M27's MMC advertises face duplication). The residual unknown is narrower: bundle records, and whether a duplicate survives a game patch.
6. **The implicit assumption that a face-scan pipeline needs a "mesh command" designed from scratch.** Half of it — the shape, the topology, the UVs, the skinning — comes free by starting from a game head.

### 3.4 What it leaves OPEN

- **Everything about Madden 27.** No step is shown on 27; 26 is asserted to be a minor change and 27 is not mentioned. Our MMC is a Frosty fork (good sign) but a different game build, a different importer and different bundle behaviour.
- **Whether MMC 27's importer accepts the same FBX** (weights, LOD chain, tangents, triangulation), and whether the sculpt survives as a skinned deformation there.
- **Whether M27's Duplicate Face writes the `*_playerhead_brt` bundle records** that the Hair Fix mod needed (`MOD_REVERSE_ENGINEERING.md` §2, line 71, line 173). If it does not, per-player unique faces go back to being a bundle-record problem.
- **Which save table/field holds the player's `AssetName`** on 27, and whether `save_writer` can write it safely (the coach analogue is `GenericHeadAssetName`).
- **The actual 27 head-mesh facts** the doc's §5 experiment already asks for: vertex/triangle count per LOD, number of LODs, whether weights are in the FBX, blendshapes, and the shipped texture size/format.
- **Lower LODs and distance** (§3.1 row 16): the video's faces may revert to the base player's low-poly head at a distance. Needs a measurement, not a guess.
- **Hair.** Separate meshes, untouched, and head edits break their fit. Mu's generated players have arbitrary hair, and nothing here covers it.
- **Whether an automated sculpt can reach his quality.** The video sets the bar (an hour of judgement per face) and shows what the judgement consists of: proportions against two photos, symmetry on/off per feature, "always check the top of the lip to the nose distance". None of that is a measured target yet.

---

## 4. The three questions for JR (the rediscussion)

**Q1 — Is the first proof a Madden 27 equivalence spike, or Tier T first?**
The video makes the doc's §5 experiment much cheaper to specify (it is now "follow the recipe"), but it also moves the decisive unknown **off** mesh import and **onto** the slot mechanism: **Tier T needs duplication too**, because a texture belongs to the asset, so a unique texture per player means a duplicated asset per player either way. That makes one PC session — duplicate a face on 27, import a *deliberately trivial* mesh change, import a texture, export the mod, write `AssetName`, look at the player in game — worth more than either tier alone. Options: (a) that spike first (recommended, it settles rows 4, 9, 10 and 12 at once and needs JR's go-ahead for the MMC window and the PC); (b) build Tier T first and defer the mesh.

**Q2 — One face asset per player, or a small shared set?**
The video duplicates a fresh asset per player. Our survey shows 27 has the same duplication and a **bulk `AssetName`/cyberface CSV assignment** tool (`MMC_MOD_SURVEY.md` §4, line 52). Unique per-player faces cost ~5.3 MB each (~2 GB per rookie class, ~15 GB a league) and depend on bundle records we have never written; a shared set costs almost nothing and gives the league a handful of faces shared across players. This is a coverage-versus-uniqueness call for JR, and it decides whether the pipeline is one asset per generated player at all.

**Q3 — Where does the human stop and the machine start?**
At an hour a face, a 300–500-player rookie class is 300–500 hours of sculpting — the doc's "artist clean-up" line is the real budget, not the $25 of compute. The choice is between (a) a **tool-assisted artist route**: automate photo prep, base-head choice and the texture composite with the keep-mask, and leave sculpting to a human for a *small featured cohort*; (b) an **automated fixed-topology conform**: FLAME parameters → displacement on the chosen head, accepting visibly lower quality at scale; (c) scope the whole idea to a named set of players (stars, starters) rather than the league. Everything downstream — `import-mesh`, the queue, the QA loop — is sized by this answer.

---

## 5. What this review did not do

- No frame analysis: the captions carry no visual evidence, and every click described is a *reported* click.
- No PC, no MMC window, no Blender, no GPU, no database, no mod build, no save write. Nothing in this document is measured on Madden 27.
- No edit to `FACESCAN_PIPELINE_EXPLORATION.md`: it is another session's design doc, and whether §2, §4.3 and §6 get amended is for the rediscussion (Q1–Q3), not for this note.
- No estimate of what the community's better faces cost in effort beyond the author's own two data points.
