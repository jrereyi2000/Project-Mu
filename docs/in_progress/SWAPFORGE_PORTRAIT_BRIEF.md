# W2.8 brief — swapforge-portrait (close-up quality)

Close-ups are required for player profiles. W2.7 is good at body scale but
`inswapper_128` leaves a 128 px face: blurry, patchy and seam-visible at 100%.
Add a high-resolution identity-preserving restoration stage.

GFPGAN 1.4 is installed in `.venv`; weights are at
`.venv/lib/python3.14/site-packages/gfpgan/weights/GFPGANv1.4.pth`. Keep it
optional and configurable (`SWAPFORGE_GFPGAN_MODEL`).

## Deliver

1. `swapforge/restore_hd.py`: align the target face with InsightFace norm-crop,
   restore at 512², and return the restored crop plus its inverse transform.
2. Pipeline: swap raw → restore crop → fidelity blend (default 0.65 restored /
   0.35 raw, `--restore-fidelity`) → existing surface pass → contour composite.
   Preserve the target alpha exactly.
3. Restore only the face region, not hair, ears or background. The mask is the
   face contour minus the outer 8%.
4. `--restore auto|always|off` (default auto: always for face width >= 200 px,
   off below 120 px, auto between).
5. QA: `sharpness` (Laplacian variance) improves over the raw swap;
   `restore_fidelity`, `identity_after_restore`; identity must stay >= 0.60;
   sharpness floor set from the measured fixture.
6. Fixtures: three close-up targets with generated female packs, plus one
   body-scale regression pair. Close crops at 100% and outputs under
   `data/swapforge/portrait/`; tracked summary JSON only.
7. Tests: alignment round-trip, fidelity clamp, auto/off, identity and sharpness
   gates, alpha preservation. All existing forge tests stay green.

## Acceptance — parity with a studio headshot

The target is **close parity with the project's own studio headshots**, not merely
"better than W2.6". A swap is accepted only when a 100% close crop holds up beside
the source pack front at the same crop size: same eye sharpness, visible skin
pores/texture, natural hair edge, natural neck/jaw transition, no patch plate.

Measured requirements on every fixture:

- Laplacian sharpness in the face region >= 80% of the source pack front's;
- high-frequency energy in the eye + skin bands >= 75% of the source pack's;
- identity >= 0.65 (tighter than the 0.60 general floor);
- jaw/neck seam metrics at or below the W2.6 measured values, no new plate edge;
- skin texture variance above a floor set from the headshot reference;
- hair/ear/background untouched except the pack hair matte;
- an A/B sheet: source headshot, W2.7 baseline, W2.8 output at identical crops.

Eyeball review is the final gate: if the A/B sheet still reads as a pasted face,
it fails even when the numbers pass. Body-scale regression must still pass all
W2.7 gates; alpha byte-identical; no video.

Commit owned paths only; spec via `tools.commit_paths`.
