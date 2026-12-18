# W2.6 brief — swapforge-composite

W2.5 gates pass but the eyeball review fails: rectangular face patch, visible jaw
and neck seams, stubble shadow, target hair survives, and skin is still two
tones. Replace the rectangular compositor with a contour/matte one before video.

## Deliver

1. **Mask:** build the paste mask from the target's own face landmarks — jaw,
   chin, ears, neck sides — with a distance-transform feather. No rectangle.
   The mask must cover hairline to upper neck, not the chest.
2. **Blend:** use `cv2.seamlessClone` (or an equivalent Poisson/Laplacian blend)
   plus grain/noise match. Plain alpha feather is no longer acceptable.
3. **Skin:** sample target neck ring and lower cheek on both sides; transfer both
   the swapped face and the surrounding target neck toward a shared LAB target,
   with a vertical gradient. QA must compare neck-left, neck-right and chin.
4. **Beard:** build a beard mask on the target from the lower-face region, inpaint
   it from clean cheek/neck samples, and blend the pack's jaw over it. No visible
   stubble patch on a female pack.
5. **Hair:** use the pack PNG alpha as a hair matte (outside the face contour) and
   paste it over the target hair/cap, feathered. `--keep-hat` still keeps the cap;
   `--keep-target-hair` is a new escape hatch. QA measures hair coverage and edge
   discontinuity, not just 0.
6. **QA:** replace `hair_seam = 0` with a real boundary-gradient metric; add
   `jaw_seam`, `neck_de_left`, `neck_de_right`, `chin_de`, `hair_transferred`;
   tighten thresholds. Existing fields remain.
7. **Fixture:** re-run the three existing pairs plus a dark-head/light-body pair;
   include a close crop of the jaw/neck seam per output. All local under
   `data/swapforge/composite/`, tracked summary only.
8. Tests for mask shape, blend determinism, beard/hair gates, keep flags. Existing
   tests stay green.

## Acceptance

- No straight vertical or horizontal face-box edge in any output close crop.
- Neck ΔE <= 5 on both sides, chin ΔE <= 5.
- No visible stubble patch on female-pack outputs; hair from the pack appears, not
  target hair, unless `--keep-target-hair`.
- `jaw_seam` <= a threshold set from the measured fixture, not guessed.
- Identity stays >= 0.60.
- All tests pass, no video, no FaceForge change.

Commit owned paths only; spec via `tools.commit_paths`.
