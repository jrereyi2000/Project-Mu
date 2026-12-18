# W2.7 brief — swapforge-body-scale

The first full-body test shows the headshot-scale fixtures hid the real problems:
the pack hair matte pastes as a black rectangle, the transparent target loses its
alpha, the head is oversized, and QA fails at body scale (neck ΔE 10.36, jaw seam
0.0148). Fix the body-scale integration before any video.

Source output: `data/swapforge/body_scale/baddie_on_body.png`.

## Deliver

1. **Alpha:** preserve the target's exact alpha channel. Background, edge and
   final save must be RGBA; compare alpha hash before/after as a QA field.
2. **Hair matte:** stop using the raw pack alpha as a paste mask. Build a hair
   matte from the pack alpha, dilate/feather the outer edge, test whether the
   pack hair actually covers the target hairline; if coverage is poor, fall back
   to the target hair (`hair_transferred=false` with reason). No black fill.
3. **Scale:** compute the target face box and the pack front face box; fit the
   swap with an explicit scale cap (default 1.35x target box). `--head-scale`
   override. Head must not exceed the target shoulders in width.
4. **Composite:** run the W2.6 contour mask and Poisson blend at the final target
   resolution; never downscale the full body to the pack resolution.
5. **QA at body scale:** run identity/seam/skin/beard/hair on the full-body
   output, with the existing thresholds; add `alpha_preserved`, `head_scale`,
   `hair_coverage`. A body-scale pass is required in addition to close crop.
6. **Fixture:** three full-body targets — natural, anime_max, short-heavy — with
   generated female packs. Outputs and reports under git-ignored
   `data/swapforge/body_scale/`; tracked summary JSON only.
7. Tests: alpha preservation, scale cap, hair fallback, no black matte, QA at
   body resolution. Existing 100 forge tests stay green.

## Acceptance

- alpha hash identical on all three outputs;
- no black rectangle behind the head;
- head width <= shoulder width and within scale cap;
- neck ΔE <= 5, jaw seam <= 0.010, identity >= 0.60;
- all three body-scale outputs pass, not just headshot fixtures.

Commit owned paths only; spec via `tools.commit_paths`. No video.
