# W2.5 brief — swapforge-quality

W2 geometry works and QA passes, but the surface layer does not: skin tone is not
transferred, a male beard survives a female face, headwear/hair stay from the
target, and jewellery is retained. Fix the surface before video.

## Deliver

1. **Skin transfer:** sample skin from the target neck/upper chest, convert to
   LAB, shift the swapped face patch to match at the neck ring, feather the
   transition. Record `skin_de` (mean ΔE at the ring) in SwapRun.
2. **Beard/jaw cleanup:** detect beard/jaw-shadow coverage from the target;
   mask the lower face/chin/jaw and inpaint/blend skin for identity packs marked
   female. Record `beard_coverage` and `beard_removed`.
3. **Headwear/hair:** detect hats/caps and target hair over the forehead and
   sides; mask them, keep hair from the identity pack instead. A deliberate
   `--keep-hat` option retains the target hat. Record `headwear` and `hair_seam`.
4. **Jewellery:** flag target earrings/necklace; default keep for men, optional
   `--keep-jewellery` for women. Record `jewellery`.
5. **QA:** add `skin_de`, `beard_coverage`, `hair_seam`, `headwear`,
   `jewellery`; fail thresholds: skin_de > 8, beard coverage > 0.15 on a female
   pack, hair seam > 0.2.
6. **Fixture:** repeat the existing pair plus one hatless woman target and one
   dark-skin/light-skin pair to prove transfer. Store under git-ignored
   `data/swapforge/quality/`; tracked JSON summary only.
7. Tests for each new gate and for keep flags; existing 80 tests stay green.

## Must not change

- IdentityPack contract or gate;
- swap order/gate before backend;
- existing CLI commands or QA semantics (add, don't rename).

## Acceptance

- skin_de <= 8 on both fixture pairs; beard coverage <= 0.15 for the female pack;
- no beard visible on the female outputs;
- hair seam <= 0.2; hatless targets have no hat; `--keep-hat` works;
- all tests pass; no faceforge/tools/board imports.

Commit owned paths only; spec via `tools.commit_paths`. No video.
