# SwapForge W2 — image swapping core

Standalone Phase S package (`swapforge/`) that consumes a frozen ForgeCore
IdentityPack v1 and swaps one identity onto one target image. It is the
successor at the split boundary in
`docs/in_progress/FORGEFORGE_SWAPFORGE_SPLIT_PLAN.md`; W2 is **image only**.
Video, tracking, temporal passes and occlusion repair are W3 stubs
(`swapforge/video.py`, `swapforge/track.py`) and fail closed.

SwapForge never imports `faceforge`, `tools`, `headshots`, `newsroom`,
`pipeline`, `engines`, `server`, `db` or `MuPhone`. Every core module imports
the Python standard library (and `forgecore` / `swapforge`) at module import
time; optional image/swap dependencies are loaded lazily only by the local
backend and the fixture builder.

## Package layout

| module | role |
|---|---|
| `swapforge/__init__.py` | package marker |
| `swapforge/identity.py` | `pack_check`, `load_pack`, `require_pack`, `Pack`: calls `forgecore.identity.validate_pack`/`validate_or_raise` and decodes the front face PNG before any backend exists; names every gate failure; `pack_is_female(Pack)` reads existing optional metadata (`head_manifest.json` sex, `persona.json`/`body.json`/`identity.json` persona/gender) without changing IdentityPack v1 |
| `swapforge/raster.py` | pure-stdlib RGB image buffer, PNG decoder (8-bit non-interlaced colour types 0/2/4/6, all PNG filters) and deterministic RGB PNG encoder, bilinear resize, luma helper |
| `swapforge/detect.py` | `FaceDetection`, `detect_best` over a backend |
| `swapforge/crop.py` | box normalisation/clamping/cropping, ellipse helpers, IoU, `FACEMASK_MARGIN` expansion, mock central box |
| `swapforge/swap.py` | `SwapBackend` interface; deterministic `MockBackend`; lazy `LocalInsightFaceBackend`; `resolve_backend`, `available_backends` |
| `swapforge/restore.py` | `restore_face`: deterministic unsharp mask inside 0.85 of the face ellipse (default strength 0.25, 0 disables) |
| `swapforge/composite.py` | `composite_face`: colour match (strength 0.85) + feathered mask over the face box expanded by 15% (`FACEMASK_MARGIN`) with feather 0.10 |
| `swapforge/surface.py` | W2.5 surface stage (stdlib only): sRGB↔CIELAB conversion and ΔE, target neck/upper-chest skin sampling, LAB skin transfer (`DEFAULT_SKIN_STRENGTH` 0.85), beard/jaw-shadow detection and female-pack skin inpainting, headwear/hair detection and pack-hair replacement with `keep_hat`, earring/necklace detection and female-pack removal with `keep_jewellery`, `analyse_surface` / `apply_surface` |
| `swapforge/qa.py` | identity/seam/colour/occlusion plus `skin_de`, `beard_coverage`, `hair_seam`, `headwear` and `jewellery` metrics; `THRESHOLDS`, `evaluate_scores`, `evaluate_qa` |
| `swapforge/image.py` | `swap_image` pipeline, SwapRun v1 report, `qa_image` re-scoring, `DEFAULT_SETTINGS` (adds `skin_strength`, `keep_hat`, `keep_jewellery`) |
| `swapforge/cli.py` | `python3 -m swapforge.cli pack-check|swap-image|qa` with `--keep-hat` and `--keep-jewellery` |
| `swapforge/fixture.py` | local W2 fixture builder/runner (`python3 -m swapforge.fixture`) and W2.5 quality fixture builder/runner (`python3 -m swapforge.fixture --quality`) |
| `swapforge/track.py`, `swapforge/video.py` | W3 stubs; raise `NotImplementedError` / `BackendUnavailableError` |
| `swapforge/errors.py` | `SwapError`, `ImageDecodeError`, `DetectionError`, `SwapRunError` |

## Strict pack gate

`swapforge.image.swap_image` calls `identity.load_pack(pack)` **first**, before
decoding the target or resolving any backend. `load_pack` uses the frozen
`forgecore.identity` gate (front + at least one 3/4 `three_quarter` + one
profile `left`/`right`; face box short side >= 512 px; no occlusion; ArcFace
self-cosine >= 0.6; sharpness >= 50; `passed=true`; required metadata/files)
and then decodes `faces/front.png` with the core PNG reader. Any failure raises
`IdentityPackError` with every named reason and the backend factory is never
called. `swapforge.cli` prints the same reasons and exits 1.

## Backends

Both implement `SwapBackend` (`info`, `detect`, `embed`, `swap`):

- **`local` — `LocalInsightFaceBackend`.** Uses the cached local InsightFace
  models under `~/.insightface/models` (override with
  `SWAPFORGE_INSIGHTFACE_ROOT` or `INSIGHTFACE_ROOT`):
  - `models/buffalo_l/` (detector `det_10g.onnx` + ArcFace `w600k_r50.onnx`)
    through `insightface.app.FaceAnalysis(name="buffalo_l", providers=["CPUExecutionProvider"], det_size=640)`;
  - `models/inswapper_128.onnx` through `insightface.model_zoo.get_model`.
  The optional `numpy` and `insightface` packages are imported lazily on
  construction; missing packages or model files raise
  `BackendUnavailableError` naming what is missing. No download is attempted.
  CPU execution is deterministic for the same inputs/models.
- **`mock` — `MockBackend`.** Dependency-free deterministic backend for tests
  and offline pipelines: fixed square central face box, 16x16 zero-mean RGB
  inner-face embedding, source face crop resized and pasted into the target
  box. Same input bytes and settings produce byte-identical output PNGs,
  run ids and QA blocks.

## Pipeline and SwapRun v1

`swap_image(pack, target, out, backend="local|mock", report_path=..., settings=...)`
runs: pack gate → decode target PNG → resolve backend → detect target face →
`backend.swap` (pack front face onto target) → `restore.restore_face` →
`composite.composite_face` → `surface.apply_surface` (W2.5) → write RGB PNG
→ QA → write SwapRun JSON (default `<out>.swaprun.json`). The gate still runs
before any backend or target decode, and the W2 swap order is unchanged; the
surface stage runs after composite.

`surface.apply_surface` order: (1) **beard/jaw cleanup** for female packs —
detect dark beard/jaw-shadow pixels in the target's lower face/jaw silhouette
and inpaint them from clean skin/tone; (2) **skin transfer** — sample target
neck/upper-chest skin in CIELAB (preferring the lit upper chest when the neck
is deeply shadowed), shift the swapped face patch in LAB by
`skin_strength * (target_skin - face_skin)` with a feathered ellipse edge;
(3) **headwear/hair** — mask hats/caps/headbands and target hair over the
forehead and sides and replace them with the IdentityPack front's hair region
using a piecewise face-box mapping and feathered alpha, unless `keep_hat`
retains the target hat; (4) **jewellery** — detect bright high-contrast
earrings/necklace in the target's ear/neckline zones; men keep them by
default, women lose them by default (`keep_jewellery=True` retains them for
women). Male packs keep their target beard and hair untouched except for
headwear/hair replacement and skin transfer. A target with no confident
neck/chest skin reference (for example a synthetic test pattern) skips the
surface stage and scores neutral surface metrics.

SwapRun v1 keys: `schema_version`, `run_id` (`sr_<sha256 prefix>` deterministic
from identity/target sha/backend/settings), `identity_id`, `provenance`,
`target` (`kind: image`, path, sha256, size), `backend` (name + model/detector
info), `settings` (including `skin_strength`, `keep_hat`, `keep_jewellery`),
`outputs.image` (path, sha256, size) and `outputs.report`, `detection` (target
box, source box), `qa` (identity, seam, colour, occlusion, skin, skin_de,
beard, beard_coverage, beard_removed, hair, hair_seam, headwear, jewellery,
thresholds, passed, reasons, box), the same blocks at top level, `surface`
(per-stage info), `drift` (`applicable: false` for image; temporal drift is
W3), and `passed`. `qa_image` re-scores all of the above from target/output
with the pack's female marker and settings flags.

## QA metrics and thresholds

All thresholds live in `swapforge.qa.THRESHOLDS` and are copied into every
report:

| metric | definition | threshold |
|---|---|---|
| identity | cosine of pack-front reference embedding vs output face embedding (`w600k_r50` local; 16x16 zero-mean mock) | `< 0.60` fails |
| seam | excess luma step across the four edges of the expanded face mask: `max(0, output_boundary_delta - target_natural_delta)`, normalised by 255 | `> 0.06` fails |
| colour face | mean RGB difference of the output face ellipse (0.70 radius) vs the original target face ellipse, normalised by 255 | `> 0.10` fails |
| colour boundary | mean RGB step across the mask-boundary edges, normalised by 255 | `> 0.10` fails |
| occlusion | dark-pixel fraction (luma < 12) and luma contrast inside the 0.90 face ellipse | dark fraction `> 0.35` or contrast `< 4.0` fails |
| skin_de | CIE76 ΔE between the output lower-face/neck-ring skin mean LAB and the target neck/upper-chest skin reference LAB | `> 8.0` fails |
| beard_coverage | fraction of the output lower-face/jaw ellipse band classified as dark beard/jaw shadow relative to output upper-face skin | `> 0.15` fails on a female pack (`female_pack` from pack metadata); male packs record it without failing |
| hair_seam | excess luma step across the headwear/hair mask boundary over the target's natural boundary, normalised by 255 | `> 0.2` fails |
| headwear | record `{detected, coverage, hair_coverage, band_luma_std, kept, removed, output_detected, output_coverage}` (smooth uniform band above the face box) | recorded flag; `--keep-hat` sets `kept` and retains the target hat |
| jewellery | record `{earrings, necklace, detected, kept, removed, earring_pixels, necklace_pixels, output_earrings, output_necklace}` from bright high-contrast pixels in ear/neckline zones | recorded flag; men keep by default, women remove unless `--keep-jewellery` |

`evaluate_scores` returns `{passed, reasons, thresholds}` with one named reason
per failure (`identity cosine ... < 0.60`, `seam ... > 0.06`, `colour face
delta ...`, `colour boundary delta ...`, `occlusion detected ...`,
`skin_de ... > 8.0`, `beard coverage ... > 0.15 on female pack`,
`hair seam ... > 0.2`). `beard_removed` is true when a female pack's target
beard coverage was visible and the output coverage dropped by half and under
the threshold. `qa.evaluate_qa` and `swapforge.surface.analyse_surface` accept
`female_pack` and settings (`keep_hat`, `keep_jewellery`) so re-scoring an
existing output reports the same surface flags.

## CLI

From the repo root:

```bash
python3 -m swapforge.cli pack-check PACK [--json]
python3 -m swapforge.cli swap-image --pack PACK --target IMG.png --out OUT.png \
    --backend local|mock [--report RUN.json] [--json] \
    [--feather F] [--colour-strength F] [--restore-strength F] \
    [--keep-hat] [--keep-jewellery]
python3 -m swapforge.cli qa --pack PACK --target IMG.png --out OUT.png \
    --backend local|mock [--report QA.json] [--json] \
    [--keep-hat] [--keep-jewellery]
```

- `pack-check` prints `VALID IdentityPack ...` (exit 0) or
  `INVALID IdentityPack ... — N reason(s)` with every gate failure (exit 1).
- `swap-image` gates first; a bad pack exits 1 with no backend called.
  A missing local backend exits 2. A completed run writes output + report and
  exits 0 if QA passed, 1 if QA failed (output/report remain for inspection).
  `--keep-hat` retains the target hat; `--keep-jewellery` retains target
  jewellery for a female pack (men keep jewellery by default).
- `qa` re-scores an existing output and exits 0/1 on the QA gate; the same
  keep flags set the recorded `headwear`/`jewellery` kept state.
- W2.5 adds the surface flags, metrics and thresholds; all W2 commands,
  settings and old QA semantics are unchanged.
- `mock` works with plain `python3` (no optional dependencies). `local` needs
  `numpy` + `insightface` (available in the repo `.venv`) and the cached models.

## Fixture (W2 acceptance)

`swapforge.fixture` builds the local fixture under the git-ignored
`data/swapforge/fixture/` and writes the small tracked summary
`docs/reference/SWAPFORGE_FIXTURE_SUMMARY.json`:

```bash
.venv/bin/python -m swapforge.fixture
```

- Target: one real ESPN public NFL headshot from the local calibration set
  (`data/facescan/calibration/real/davanteadams.png`), copied to the
  git-ignored fixture root.
- Captured five-photo pack (`fixture-captured-01`, provenance `captured`):
  front derived from the real local calibration photo `colebishop.png`
  (tight square crop upscaled to 1408 px so the face box is >= 512 px);
  `three_quarter`, `left`, `right` and `up` are deterministic yaw/pitch remaps
  of that captured photo (one public headshot per subject is available
  locally). Gate: self-cosine 0.9555, min gate face short side 572.7 px,
  min gate sharpness 88.96, no occlusion, `passed=true`. No expressions folder
  (the captured gate path accepts that).
- Generated pack (`fixture-generated-01`, provenance `generated`): same view
  builder on the existing local generated headshot
  `data/headshots/college_women/baddie5_01.png`; gate self-cosine 0.9064,
  min gate short side 707.7 px, sharpness >= 228.
- Local InsightFace `inswapper_128` runs on both packs against the same target;
  outputs and full SwapRun JSON stay local/uncommitted under
  `data/swapforge/fixture/`. The tracked summary records the measured QA:

| run | identity cosine | seam | colour face / boundary | occlusion | passed |
|---|---:|---:|---:|---|---|
| captured | 0.8749 | 0.0000 | 0.0054 / 0.0034 | clear (dark 0.022, contrast 30.6) | yes |
| generated | 0.8292 | 0.0000 | 0.0037 / 0.0034 | clear (dark 0.032, contrast 32.0) | yes |

The summary deliberately excludes the face images and full local paths; only
the JSON summary is committed because `data/*` is git-ignored and real photos
should not enter git history.

## Quality fixture (W2.5 acceptance)

`swapforge.fixture` also builds and runs the W2.5 surface-quality fixture under
the git-ignored `data/swapforge/quality/` tree and writes the small tracked
summary `docs/reference/SWAPFORGE_QUALITY_SUMMARY.json`:

```bash
.venv/bin/python -m swapforge.fixture --quality
```

It repeats the existing W2 pair (captured male pack and generated female pack
onto `davanteadams.png`), adds a hatless woman target (`alexanzalone.png`) for
the generated woman pack, and adds a dark-skin pack (`devonachane.png`) onto a
light-skin target (`colebishop.png`) to prove skin transfer in both
directions. It also runs the female pack with `--keep-hat` (`keep_hat=True`)
to prove the target hat is retained. Every run is local InsightFace + the
W2.5 surface stage; the tracked summary records identity/seam/colour/occlusion
and the new `skin_de`, `beard_coverage`, `beard_removed`, `hair_seam`,
`headwear` and `jewellery` blocks plus an `acceptance` block (skin_de <= 8 on
all pairs, female beard coverage <= 0.15, hair seam <= 0.2, hatless target has
no hat, keep-hat works). Outputs and full SwapRun JSON stay git-ignored.

## Tests

`tests/test_swapforge_core.py` covers good generated/captured packs, a bad pack
naming every gate failure and never reaching the backend (failing spy factory),
deterministic mock swap byte equality and SwapRun QA, QA threshold failures,
hard-seam/dark-occlusion metrics, backend contract and W3 stubs, no forbidden
imports, stdlib-only top-level imports, and the committed fixture summary
thresholds. `tests/test_swapforge_quality.py` covers the W2.5 surface stage:
LAB roundtrip and skin transfer/`skin_de` gate, beard cleanup and the
female-pack coverage gate, headwear/hair replacement, hair seam gate,
`--keep-hat`, hatless targets, jewellery flags and `--keep-jewellery`, female
marker metadata, CLI flag propagation, and the committed quality fixture
summary. Run:

```bash
.venv/bin/python -m pytest tests/test_swapforge_core.py tests/test_swapforge_quality.py
```

## Limits / open items

- Image only: no video, tracking, temporal pass, batch, PC or Madden work in
  W2/W2.5.
- `pyproject.toml` lists `forgecore`, `faceforge` and `swapforge` with the
  `faceforge` and `swapforge` console scripts; `python3 -m swapforge.cli` works
  from the repo root too.
- Visual acceptance of the fixture swap belongs to JR/owner; W2/W2.5 QA gates
  are numeric. The W2.5 surface heuristics (skin zones, beard/hair masks,
  jewellery bright-blob detection) are deterministic stdlib heuristics, not a
  trained segmentation model; they are tuned on the local fixture and their
  numeric gates are the acceptance bar.
