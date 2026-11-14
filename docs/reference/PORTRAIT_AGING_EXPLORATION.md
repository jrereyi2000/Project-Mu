# Portrait Aging — Design Exploration

> Written 2026-11-13 by `claude-opus-5-5 (portrait-aging)` at JR's request (board M-1400 item 1, M-1401).
> This is research only. It is not a plan, and no code, PC or database was touched.
> Sources: [`MADDEN_COACH_RECORDS.md`](MADDEN_COACH_RECORDS.md) §4.2, [`V2_MASTER_PLAN.md`](../in_progress/V2_MASTER_PLAN.md) §10,
> `PROJECT_SPEC.md` §2.20 (headshots) and the coach portrait pack note, [`OPEN_DECISIONS.md`](OPEN_DECISIONS.md) P8-15.

**The question:** can a player's headshot or portrait be aged as he gets older, as part of the season-beginning flow?

**Short answer:** yes on the **web**, and that can start now. **In game** it is technically the same pipeline, but it waits behind two things. First, the one-portrait spike has never been run. Second, JR pinned in-game portrait work to **post-2034** (P8-15, decided 2026-11-12). The route that works is **Route B**: age the player's existing headshot with an identity-preserving image edit, then write it back into the **same** portrait slot. Route A, swapping portrait IDs, doesn't age anyone, because the bank holds only one portrait per person. Route C, generating a new portrait from scratch, turns into Route B as soon as you require the face to stay the same man.

---

## 1. What exists today

| Thing | What it really is | Consequence for aging |
|---|---|---|
| `Player.PLYR_PORTRAIT` | An **integer ID** into the texture bank `library_icons_brt`, not an image. 3,325 live players, 3,038 unique IDs, real IDs cluster ≤ 11,484 (outliers 14,374 and 30,000). | Changing the field changes **which** texture is shown. Changing what that texture *looks like* means replacing the texture in a mod. |
| Coach `Portrait` | Same field, **same numeric space, same bank**. 29 IDs are used by both a coach and a player (e.g. 385 = Patrick Bailey and Justin Jefferson). | Any new ID we allocate must be free in **both** tables. Coaches already own `5324-5484`, with fallbacks listed in `COACH_PORTRAIT_FALLBACKS`. |
| Generic portraits | Madden-generated players share about 600 generic IDs (around 3,300–3,950), and 92 players have ID 0. | A generic face is shared by many players. Retexturing it would age all of them at once. Aging needs a **unique** slot per player. |
| Mu headshots | `static/players/{id}.webp` (700×508 cutout) for the web. `data/headshots/dds/**/{id}.dds` (512×512 BC3) for the game, made by `headshots/portrait_converter/`. Real veterans use ESPN media-day cutouts. Fictional players and rookies are inpainted onto team donor plates with RealVisXL on the 5070 Ti, at about 6 s each. | The source image for aging already exists for every player. |
| Age already in the generator | `headshot_appearance_generator.py` already has **age-dependent hairline recession and micro-aging lines**. Its seed is `name + team + version`. | Re-running the generator at a new age, or after a **trade**, draws a **different person** (see Route C). |
| In-game portrait writes | **None.** `PLYR_PORTRAIT` is unwritten, and the V2 §10 one-portrait spike has never run. Nobody has yet proved that a Mu DDS shows on a player card. | Every in-game route rests on that unproven step. The coach portrait pack (`tools/coach_portrait_pack.py`: allocate ID → copy DDS → `portrait_manifest.csv` → PACKED/INSTALLED) is the pattern to copy once it is proven. |
| Decision | **P8-15: in-game portraits post-2034** (JR, 2026-11-12). | In-game aging is post-2034 too. Web aging isn't covered by P8-15, but needs JR's word. |

---

## 2. The three routes

### Route A — Swap the portrait ID per age band
**Idea:** at season start, point `PLYR_PORTRAIT` at an "older" texture for players who crossed an age band.

- **Pure form isn't possible.** No older texture of the *same* person exists anywhere in the bank: each real player has exactly one portrait. Swapping to another ID shows **someone else**. For generic players that is just a different generic face.
- **Variant A′ — pre-generate the bands:** at draft time, generate *k* aged variants per player (for example the bands ≤26, 27–30, 31–33, 34+), give each its own ID, and swap the ID at season start.
  - *Needs:* *k* IDs per player, and 2,847 × 4 ≈ 11,400 is more than the known free space below 11,484. That only fits if the bank accepts IDs it doesn't already contain (open question R4). It also needs a `PLYR_PORTRAIT` save write every season and a mod pack that keeps growing.
  - *Upside:* the textures are made once, the season-start step is a cheap field write, and the faces are deterministic.
  - *Downside:* it ages players on a guess made at draft time, it burns ID space, and it needs Route B's aging model anyway to make the variants.
- **Verdict:** only worth it if per-season generation turns out too slow, which §4 says it isn't.

### Route B — Age the source headshot, re-import into the same slot  ← recommended
**Idea:** take the player's current headshot, run an **identity-preserving age edit** (for example +4 years), and write the result to the web WebP and to the **same** portrait ID's DDS.

- *Needs:*
  1. An aging model that keeps identity. Candidates: SDXL img2img at low denoise (0.25–0.4) with an age prompt, plus an IP-Adapter FaceID or InstantID reference of the current face; or a dedicated face-age model (an SAM/HRFAE-style latent age shift) as the first pass, with SDXL cleanup. Everything runs locally on the existing RealVisXL stack.
  2. An identity check after each image: ArcFace cosine against the previous season's image, with a floor. Reject and retry, or keep the old image.
  3. A **skin-tone lock**: compare the cheek-patch ΔE before and after, and reject drift (§5).
  4. Age state per player: `last_aged_age` and an image version, so a player is aged once per band and never twice.
  5. For in-game use, which is post-2034: the one-portrait spike passed, and each player on a **unique** ID. Real players already have one. Mu-generated players and rookies get one from a free range kept apart from the coach range, as in V2 §10 step 2.
- *Key property:* the **ID never changes**, so after the initial ID assignment there is **no per-season save write**. Only the texture in the mod pack changes.

#### Head only, then splice again — not the whole picture (JR, 2026-11-13)
A Mu headshot is a generated head spliced into a real jersey plate: the head and neck are inpainted inside the tier's collar aperture mask, and the plate (jersey, collar, NFL shield) is kept bit-exact. Aging follows the same path. **Age only the head and re-run the splice.** Don't push the finished picture through the aging model.
- **Why not the whole picture:** any image-wide diffusion pass also repaints the jersey. The mesh, the collar stitching and the shield start to drift, which throws away the bit-exact plate the pipeline was built for, and the fabric could pick up the "older" look too.
- **How:** run the existing inpaint (same tier mask, same plate) with the original head as the identity reference (IP-Adapter FaceID / InstantID) and an age term in the prompt. Equivalently, run img2img at low denoise **inside the mask only**. Everything outside the mask stays the original plate's pixels.
- **What comes for free:**
  - A trade is just the same run on the **new team's** plate.
  - If the player's weight has crossed a tier, the run picks up the new tier's plate and mask (an aging lineman who got heavier gets the heavier neck plate).
  - The identity, skin-tone and hair checks only need to look inside the mask.
- **Real veterans with ESPN photos** have no separate plate, because their photo is one image. Two options: mask the head with a face-parsing model and age inside that mask, keeping their real jersey; or move them onto the team donor plate the first time they age, so the rest of their career goes through the same splice as everyone else. The first keeps their photo; the second is simpler. The experiment below should try the first.
- *Upside:* the same man gets older, both web and game come from one output, and the cost scales with the number of players crossing a band, not with the league size.
- *Downside:* errors compound when you age an already-aged image. The fix is to always age from the **original** draft or 2026 image with the **total** years added, never in a chain.

### Route C — Generate new aged portraits
**Idea:** re-run `make_headshot` / the local generator with the player's new age in the appearance line.

- The current generator draws a new face whenever the prompt changes, and its seed includes **team**, so any trade also changes the face. To keep the identity you have to condition on the existing face (IP-Adapter or InstantID), and at that point you are running Route B with extra steps.
- **Still useful for two cases:** players whose source image is unusable (a low-quality ESPN cutout, an occluded face), and a planned "fresh media-day photo" when a player changes team. That case wants a new jersey plate anyway, so it is identity-conditioned inpainting onto the new team's donor plate at the current age.
- *Needs:* the seed decoupled from team (use `players.id`), and the identity reference above.

---

## 3. Where it hooks the season-start flow

Madden advances ages at its season rollover. Mu already runs a headshot step there:

```
watch_save season rollover / weekly_capture --mode season
  └─ step_load
  └─ step_rookie_headshots(season)        # exists: new rookies → WebP + DDS
  └─ step_portrait_aging(season)          # NEW: players whose age crossed a band since last_aged_age
        ├─ select: age ≥ first band edge AND band(age) > band(last_aged_age)
        ├─ age from ORIGINAL image by (age − original_age) years   (Route B)
        ├─ identity + skin-tone gate → accept / keep old
        ├─ write static/players/{id}.webp (+ per-player version for cache bust)
        └─ write data/headshots/dds/aging/season_<N>/{portrait_id}.dds
  └─ OFFSEASON_START writes → coach_portrait_pack (exists)
  └─ player portrait pack builder (post-2034, mirrors coach_portrait_pack: manifest + PACKED/INSTALLED)
```

- It goes on the GPU job queue as **Tier 2 (headshots)**, after rookies, so a big draft class finishes first.
- It is **never fatal**. A failure keeps last season's image, the same rule the OFFSEASON_START steps follow.
- The web cache-bust needs a **per-player** `?v=`. Bumping the global `HEADSHOT_VERSION` would make every client re-download all 2,847 images.

---

## 4. Per-season cost (2,847 players)

The cost depends on **how many players cross a band edge**, not on the league size. Band edges at 27 / 30 / 33 / 36 are an assumption to settle in the experiment.

| Quantity | Estimate | Basis |
|---|---|---|
| Players crossing a band edge per season | **about 300–600**. Under 3-year bands, roughly a third of players aged 27 and up cross one each year. | Estimate. Measure it with one `player_seasons` age histogram before building. |
| Local GPU time, Route B | **about 0.5–1.5 h per season** at roughly 6–10 s per image (img2img + FaceID adds a few seconds over the 6 s inpaint), plus retries for rejects. | Measured RealVisXL speed in §2.20 |
| Full-league regeneration, worst case | 2,847 × about 8 s ≈ **6.3 h** | Same |
| Cloud alternative (Gemini image edit, batch) | On the order of **tens of dollars** per season at a few cents per image. Check the current price before relying on it. | Assumption, not checked |
| DDS size | 512×512 BC3 = 256 KiB (about 341 KiB with mips). Per-season delta about 75–200 MB; a full pack about 0.7–1 GB. | Format arithmetic |
| Save writes per season | **0** under Route B, once IDs are assigned. **About 300–600** under Route A′. | — |
| Human review | A contact-sheet glance at the gate's rejects and a random 2–3 %. | — |

The cost doesn't decide anything here. Every route is cheap enough. Quality and the in-game proof decide it.

---

## 5. Risks

1. **Uncanny valley and compounding drift.** Repeated aging piles up artefacts (waxy skin, misplaced wrinkles), and the identity slides. *Mitigation:* always age from the original image; use the ArcFace floor; cap the visible aging at about +12 years (few players play past 36).
2. **Wrong-ethnicity aging.** Generic "old man" priors in SDXL lighten skin, thin and straighten hair, or add stereotyped features, and the risk is highest for darker skin tones and textured hair. Grey and recession patterns also differ by hair type. *Mitigation:* a skin-tone ΔE gate on a fixed cheek patch; carry the generator's `TONE_W` bracket and hair-texture traits into the age prompt; stratify the experiment across all 5 tone brackets; reject rather than accept a lightened face.
3. **Licensing and likeness.** Real veterans' sources are **ESPN media-day photos of real people**. Aging them makes derivative images of copyrighted photos and of real people's likenesses. It is acceptable only for **local, offline, personal** use, which matches the "mod loaded offline only" rule in V2 §10. Never publish them outside Mu or ship them in a shared mod. Mu-generated players carry no third-party likeness, but their donor plates are ESPN photos too, so the same rule applies.
4. **Cache and staleness.**
   - Web: browsers and service workers keep the old face unless each player's URL changes.
   - Game: Madden loads the texture from the installed pack, so an aged DDS appears only after the pack is rebuilt and reinstalled through MMC. A stale install shows last season's face, which is harmless but confusing. The pack's PACKED/INSTALLED states (as in the coach pack) make that visible.
5. **Shared-ID collisions.** Retexturing an ID that a coach also uses (29 overlaps) or that is a shared generic ages someone else's face. *Mitigation:* the builder refuses any ID that has more than one owner across the Player and Coach tables.
6. **Unproven foundation.** The texture-replacement route is proven only "in principle", by community portrait mods. Mu's DDS has never been seen on a card, and whether the bank takes **new** IDs is unknown (R4). Nothing in-game should be built before the one-portrait spike.
7. **Trades.** A team change with an aged face still in the old jersey looks wrong. That is a Route C "new media day" decision, separate from aging. Note it and leave it for now.

---

## 6. Recommendation

1. **Adopt Route B.** Same ID, age from the original image, an identity gate and a skin-tone gate. Route A′ stays a fallback only if per-season GPU time ever becomes a problem. Route C is limited to unusable sources and team-change media days.
2. **Do the web side first.** It needs no Madden, no save write and no mod, and the season-start hook (`step_portrait_aging` after `step_rookie_headshots`) is the same one the game would later use. Whether web-only aging is wanted before 2034 is **JR's call**: P8-15 covers in-game portraits only.
3. **In-game aging stays post-2034**, behind the one-portrait spike. Once that passes, aging adds nothing new: the aged DDS goes into the same player portrait pack the spike unlocks.

### The cheapest experiment that would settle it (offline, about 1 h, GPU only, no Madden)
- **Sample:** 15 existing headshots: 3 per skin-tone bracket, mixing ESPN veterans and Mu-generated players, including QBs and specialists (the long careers).
- **Run:** Route B at **+4, +8 and +12 years** from the original image, giving 45 images (about 5–10 min on the 5070 Ti). Run two variants: img2img + FaceID, and a dedicated face-age model + SDXL cleanup.
- **Measure:**
  - ArcFace cosine against the original. Pass if ≥ 0.6 at +12.
  - Cheek-patch ΔE. Pass if < 5 on every image.
  - A **blind JR contact sheet**: for each pair, "same man, older?" and "anything off about skin or hair?".
- **Decides:** all three pass in at least 13 of 15 → write the `/propose` plan for web aging. Skin or identity failures concentrated in one tone bracket → stop, because the model's priors aren't fit for the purpose. Everything fails → park aging, and the "new media day" Route C becomes the only freshness mechanism.
- **Doesn't need:** the PC session, a save, MMC, or a decision on P8-15.

### Open questions for JR
- Q1: Is web-only aging wanted before 2034, or does all portrait work, web included, wait for P8-15?
- Q2: Which band edges (proposed 27/30/33/36), or smooth aging every season?
- Q3: Do real veterans age too, given the likeness point in §5.3, or only Mu-generated players?

### The one-portrait spike — JR wants it run (2026-11-13)
JR: "we should also do the one portrait test, it's definitely possible because the MyFranchiseTool does it." This is JR's word to schedule the spike, which P8-15 (2026-11-12) had left unscheduled. **The P8-15 decision record is still stale** (`OPEN_DECISIONS.md:176-178` still says the spike is not scheduled); `orchestrator-3` owns that edit (audit-16 M1).
- **Route 1, MyFranchise Tool custom-portrait import (try first):** import one Mu WebP→PNG/DDS headshot for one player, keyed by Portrait ID. Then check it on **Madden's own** player card, roster screen and presentation, not only inside MFT. V2 §10 leaves open whether Madden itself shows it, and that is the one thing to prove. If it does, MFT may replace the converter + MMC texture steps (V2 §10 steps 3–4).
- **Route 2, MMC texture replace (if Route 1 only shows in MFT):** export one `library_icons_brt` portrait to learn its exact size and format, replace it with a `headshots/portrait_converter/` DDS, and load it in the Mu Test pack (`/build-mod`).
- **Also record:** whether the bank accepts an ID it doesn't already contain (R4), which decides Mu-generated players' IDs and Route A′.
- **Needs:** the Madden PC (claim `Madden PC` after `p4-06-tune` releases it), a scratch copy of a save, and JR at the in-game check. This doc's aging changes nothing about the spike: an aged image goes into the same slot the spike proves.
