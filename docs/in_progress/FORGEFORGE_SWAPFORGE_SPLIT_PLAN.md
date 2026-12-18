# FaceForge / SwapForge split — implementation plan

Approved by JR 2026-12-17. Personal tool, licensing not a gate. Two independent
pipelines joined only by the IdentityPack contract.

## Products

**Phase F — `faceforge/` (person generation).** Traits, baddie types, signatures,
races, ages, angles, expressions, hair, skin, prompt compiler and head rendering.
Produces IdentityPacks. Never imports `swapforge`, `tools/` or Project Mu.

**Phase S — `swapforge/` (image and video swapping).** Consumes an IdentityPack
and target images/videos. Detect, track, crop, swap, restore, colour-match, seam,
temporal pass, QA. Never imports `faceforge`, `tools/` or Project Mu.

**`forgecore/`** is the only shared package: IdentityPack schema, validation,
quality-gate primitives and errors. No rendering or swapping logic.

Project Mu keeps thin adapters: `tools/likeness.py` becomes a compatibility shim;
later a Mu adapter maps identity IDs to phone/Madden people.

## Hard rules

1. Prompt-facing strings live in data files (`faceforge/beauty.py`,
   `faceforge/fragments.json`). Builders may edit code, not string content,
   without a reviewed diff.
2. Golden tests assert the exact beauty phrases and prompt bytes survive.
3. No uncensored model is required; builders implement, JR/owner does visual
   acceptance.
4. FaceForge behavior is unchanged in wave 1: extraction only.
5. Every identity pack carries provenance (`generated` | `captured`), renderer,
   model, seed and a QA block.
6. Captured packs (real five-photo packs) pass the same identity gate as
   generated ones.

## IdentityPack (v1)

```
identity_id, schema_version, provenance
faces/{front,three_quarter,left,right,up,down}.png
expressions/{neutral,slight_smile,open_smile}.png
skin.json, hair.json, head_manifest.json
qa.json (face boxes, sharpness, ArcFace self-consistency, pass/fail)
optional body.json, persona.json
renderer, model, seed, created_at
```

Gate: front plus at least one 3/4 and one profile, face >= 512 px, no occlusion,
self-cosine >= 0.6, sharpness floor. A pack failing the gate is rejected before
SwapForge sees it.

## SwapRun (v1)

```
run_id, identity_id, target (image|video), backend, settings
outputs, per-item QA, drift, seam, colour, occlusion flags
```

## Files

```
forgecore/{__init__,identity,qa,errors}.py
faceforge/{__init__,beauty,traits,hair,style,compiler,render,identity,cli}.py
swapforge/{__init__,image,video,track,restore,composite,qa,cli}.py
tests/test_faceforge_*.py, tests/test_swapforge_*.py
pyproject.toml
```

## Waves

- **W1 `faceforge-extract`** — DONE `569a284e` (builder): `forgecore` schema and
  `faceforge/` extraction, shims, golden prompts, no behavior change. 230 targeted
  tests pass; CLI byte-identical; contract frozen.
- **W2 `swapforge-core`** (builder, launched 2026-12-17): image swap on local
  InsightFace `inswapper_128`, identity gate enforcement, QA, CLI, one captured
  fixture identity/target pair.
- **W2.5 `swapforge-quality`** — DONE `b37b5932`: skin/beard/headwear/jewellery QA.
  Gates pass; eyeball fails on rectangular seams, stubble and surviving target hair.
- **W2.6 `swapforge-composite`** — LANDED `5bcb11c0`: contour mask, Poisson blend,
  two-sided skin, beard/hair matte, 100 forge tests pass. QA passes; **eyeball
  still marginal**; body-scale test then exposed a black hair matte, lost alpha
  and an oversized head.
- **W2.7 `swapforge-body-scale`** (launched 2026-12-18, Codex because the Go 5-hour
  allowance is out): alpha preservation, real hair matte/fallback, scale cap,
  body-resolution composite and QA, three full-body fixtures.
- **W2.7 `swapforge-body-scale`** — DONE `7952493e`: alpha, hair fallback, head-scale
  cap and body-scale QA pass on three full-body fixtures. Body/feed scale is good;
  close-up is still blurred/patched.
- **W2.8 `swapforge-portrait`** (launched 2026-12-18): GFPGAN local restoration,
  aligned 512 crop, fidelity blend, sharpness + identity gates, close-up fixtures
  and a body-scale regression.
- **W3** video: shot split, tracking, temporal pass, occlusion repair.
- **W4** Mu adapter: profile/phone mapping and repository hooks.

## Acceptance

W1: existing likeness tests pass, golden prompts byte-identical, no forbidden
imports, CLI unchanged and working.
W2: fixture swap passes identity/seam/colour gates; a captured five-photo pack
works without FaceForge; failed packs rejected with named reasons.

## Ownership

W1 builder owns `forgecore/**`, `faceforge/**`, `pyproject.toml`, the two shims,
its tests. W2 builder owns `swapforge/**`, its tests, `docs/reference/SWAPFORGE.md`.
`PROJECT_SPEC.md` through `tools.commit_paths` only.
