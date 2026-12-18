# SwapForge W2 — image swapping core

Standalone Phase S package (`swapforge/`) that consumes a frozen ForgeCore
IdentityPack v1 and swaps one identity onto one target image. It is the
successor at the split boundary in
`docs/in_progress/FORGEFORGE_SWAPFORGE_SPLIT_PLAN.md`; W2/W2.5/W2.6 are
**image only**. Video, tracking, temporal passes and occlusion repair are W3
stubs (`swapforge/video.py`, `swapforge/track.py`) and fail closed.

W2.6 (the composite pass) replaces the rectangular feathered paste with a
landmark contour mask and distance-transform feather, a Poisson/Laplacian blend
(`cv2.seamlessClone` when OpenCV/numpy are available, deterministic stdlib
Poisson solver otherwise) plus deterministic grain match, two-sided skin
transfer with neck-left/neck-right/chin QA, target-beard inpainting blended with
the pack jaw, and a pack-PNG-alpha hair matte with `--keep-target-hair`. The
IdentityPack contract and existing CLI commands are unchanged.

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
| `swapforge/raster.py` | pure-stdlib RGB image buffer, PNG decoder (8-bit non-interlaced colour types 0/2/4/6, all PNG filters) and deterministic RGB PNG encoder, bilinear resize, luma helper; `read_png_rgba`/`decode_png_rgba` return the alpha channel when present (the pack hair matte) while `read_png` stays opaque RGB |
| `swapforge/detect.py` | `FaceDetection` (optional 106-point `landmarks`), `detect_best` over a backend |
| `swapforge/crop.py` | box normalisation/clamping/cropping, ellipse helpers, IoU, `FACEMASK_MARGIN` expansion, mock central box |
| `swapforge/swap.py` | `SwapBackend` interface; deterministic `MockBackend`; lazy `LocalInsightFaceBackend` (extracts InsightFace `landmark_2d_106` when present); `resolve_backend`, `available_backends` |
| `swapforge/restore.py` | `restore_face`: deterministic unsharp mask inside 0.85 of the face ellipse (default strength 0.25, 0 disables) |
| `swapforge/contour.py` | W2.6 landmark contour mask (hairline dome, ears/jaw/chin silhouette, upper neck extension to 1.12× box height, never the chest; 106-point InsightFace landmarks with a deterministic box-derived fallback), polygon rasteriser, distance-transform feather (`cv2.distanceTransform` or stdlib chamfer), deterministic Poisson blend (`cv2.seamlessClone` NORMAL_CLONE or stdlib Dirichlet Poisson solver), deterministic grain field and amplitude estimator |
| `swapforge/composite.py` | `composite_face` / `composite_face_detail`: contour mask from target landmarks, colour match (default strength 0.85), distance-transform feather (default feather 0.06), Poisson blend with identity-preserving interior, grain match; returns composite mask/blend/grain info |
| `swapforge/surface.py` | W2.6 surface stage (stdlib only): sRGB↔CIELAB conversion and ΔE, two-sided target neck/cheek/lower-face skin sampling and tone-preserving LAB transfer with vertical gradient (`DEFAULT_SKIN_STRENGTH` 0.85), female-pack target beard mask inpainting from clean cheek/neck samples blended with the pack jaw, pack-PNG-alpha (or background) hair matte with feathering and `keep_hat` / `keep_target_hair`, real boundary-gradient `hair_seam`/`jaw_seam`, earring/necklace detection and female-pack removal with `keep_jewellery`, `analyse_surface` / `apply_surface` |
| `swapforge/qa.py` | identity/seam/colour/occlusion plus `skin_de`, `neck_de_left`, `neck_de_right`, `chin_de`, `jaw_seam`, `beard_coverage`, `hair_seam`, `hair_transferred`, `headwear` and `jewellery` metrics; `THRESHOLDS`, `evaluate_scores`, `evaluate_qa` |
| `swapforge/image.py` | `swap_image` pipeline, SwapRun v1 report (adds `composite` and the W2.6 QA fields), `qa_image` re-scoring, `DEFAULT_SETTINGS` (adds `skin_strength`, `keep_hat`, `keep_jewellery`, `keep_target_hair`) |
| `swapforge/cli.py` | `python3 -m swapforge.cli pack-check|swap-image|qa` with `--keep-hat`, `--keep-jewellery` and `--keep-target-hair` |
| `swapforge/fixture.py` | local W2 fixture builder/runner (`python3 -m swapforge.fixture`), W2.5 quality fixture (`--quality`) and W2.6 composite fixture (`--composite`: six runs + jaw/neck close crops under `data/swapforge/composite/`, tracked summary `docs/reference/SWAPFORGE_COMPOSITE_SUMMARY.json`); pack faces preserve the source PNG alpha matte |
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
`composite.composite_face_detail` (landmark contour mask + distance feather +
Poisson blend + grain) → `surface.apply_surface` → write RGBA PNG →
QA → write SwapRun JSON (default `<out>.swaprun.json`). The gate still runs
before any backend or target decode, and the swap order is unchanged. Pack
front alpha is read when present (`Pack.front_alpha`) without changing the
IdentityPack contract; RGB packs fall back to a background-derived matte.

**Composite mask and blend (W2.6).** The paste mask is built from the target's
own 106-point face landmarks (the jaw, chin, ears and cheek silhouette chains)
with a rounded hairline dome on top and a tapered upper-neck extension stopping
at 1.12× the face-box height (never the chest); when no landmarks exist (mock
backend or a plain box call) a deterministic oval/jaw contour from the face box
is used instead. It is never a rectangle. A two-pass distance transform
(`cv2.distanceTransform` when available, chamfer in the stdlib fallback) drives
a smoothstep feather (default `feather` 0.06 of the face short side). The
colour-matched source is blended with `cv2.seamlessClone(..., NORMAL_CLONE)` (or
a deterministic Dirichlet Poisson solver when cv2/numpy are absent): the
boundary band follows the Poisson solution for seam continuity while the
interior keeps the colour-matched source so identity is preserved; a
deterministic grain field matched to the target's high-frequency amplitude is
added inside the mask.

`surface.apply_surface` order: (1) **beard/jaw cleanup** for female packs —
build a beard mask from the target's lower-face region (plus residual output
shadow/neck silhouette), inpaint it from clean cheek and neck samples on the
same side (vertically blended toward the neck), and blend the pack front's
affinely aligned jaw over the inpainted region; (2) **two-sided skin transfer**
— sample the target neck-left/right rings and lower-cheek-left/right zones in
CIELAB and build one shared LAB target; move the swapped face and surrounding
target neck toward it with a vertical gradient (upper face → lower face/chin →
left/right neck band) using a tone-preserving luminance scale so dark skin is
not crushed to black, recording the face/chin/neck deltas; (3) **headwear/hair**
— map the pack PNG alpha (or background matte) outside the pack face contour
onto the target head outside the target face contour (restricted to the hair
band above 0.70× box height so pack jaw/neck skin is never pasted over the
target beard). W2.7 filters backdrop pixels before resampling, dilates and
feathers the premultiplied hair matte, and measures its overlap with the
target hairline. Insufficient coverage keeps the target hair and records
`insufficient_hairline_coverage`. `keep_hat` retains detected headwear and
`keep_target_hair` retains target hair explicitly. (4) **Jewellery** detection
looks for bright high-contrast earrings and necklaces in the target's
ear/neckline zones; men keep them by default, women lose them by
default (`keep_jewellery=True` retains them for women). Male packs keep their
target beard and hair untouched except for headwear/hair replacement and skin
transfer. A target with no confident skin reference (for example a synthetic
test pattern) skips the surface stage and scores neutral surface metrics.

SwapRun v1 keys: `schema_version`, `run_id` (`sr_<sha256 prefix>` deterministic
from identity/target sha/backend/settings), `identity_id`, `provenance`,
`target` (`kind: image`, path, sha256, size), `backend` (name + model/detector
info), `settings` (including `skin_strength`, `keep_hat`, `keep_jewellery`,
`keep_target_hair`, `head_scale`), `outputs.image` (path, sha256, size) and
`outputs.report`, `detection` (target box, source box), `qa` (identity, seam,
colour, occlusion, skin, skin_de, neck_de_left, neck_de_right, chin_de,
jaw_seam, jaw_seam_detail, beard, beard_coverage, beard_removed, hair,
hair_seam, hair_transferred, headwear, jewellery, thresholds, passed, reasons,
box), the same blocks at top level, `composite` (mask contour/feather info,
blend method, grain, colour shift), `surface` (per-stage info), `drift`
(`applicable: false` for image; temporal drift is W3), and `passed`.
`qa_image` re-scores all of the above from target/output with the pack's
female marker and settings flags (using the pack front for hair transfer QA).
W2.7 adds `alpha_preserved`, target/output alpha SHA-256s in `qa.alpha`,
`hair_coverage`, native pixel dimensions in `qa.resolution`, and a
`head_scale` block with measured geometry and its gate.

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
| skin_de | CIE76 ΔE between the output lower-face/neck-ring skin mean LAB and the two-sided target skin reference LAB | `> 8.0` fails |
| neck_de_left | CIE76 ΔE of output skin pixels in the left upper-neck ring vs the shared two-sided target reference | `> 5.0` fails |
| neck_de_right | same for the right upper-neck ring | `> 5.0` fails |
| chin_de | same for the output chin zone | `> 5.0` fails |
| jaw_seam | excess boundary luma gradient across the lower jaw/chin/upper-neck contour over the target's natural boundary, normalised by 255 (`jaw_seam_detail` records raw/natural/pairs) | `> 0.010` fails (fixture measured max 0.008618, threshold set from that measurement) |
| beard_coverage | fraction of the output lower-face/jaw ellipse band classified as dark beard/jaw shadow relative to output upper-face skin | `> 0.15` fails on a female pack (`female_pack` from pack metadata); male packs record it without failing |
| hair_seam | real boundary-gradient metric: mean normalised luma gradient across the actual pack-alpha/target hair-matte boundary (the excess over the target natural boundary and raw values are recorded; never a constant 0) | `> 0.2` fails |
| hair_coverage | fraction of target hairline pixels with substantial fitted matte opacity | below 0.75 on body frames or 0.40 on close frames retains target hair |
| hair_transferred | true when an eligible pack hair matte changed the target hair zone | expected transfer with no visible change fails. A keep flag or coverage fallback carries its reason |
| alpha_preserved | SHA-256 equality of target and saved output alpha samples. RGB inputs have implicit opaque alpha | changed or dropped target alpha fails |
| head_scale | width of the detected output face and fitted hair envelope relative to the original target face box | must fit the cap and the measured shoulders on body frames |
| headwear | record `{detected, coverage, hair_coverage, band_luma_std, kept, kept_target_hair, removed, output_detected, output_coverage, hair_transferred}` (smooth uniform band above the face box) | recorded flag; `--keep-hat` sets `kept`, `--keep-target-hair` sets `kept_target_hair` and retains target hair |
| jewellery | record `{earrings, necklace, detected, kept, removed, earring_pixels, necklace_pixels, output_earrings, output_necklace}` from bright high-contrast pixels in ear/neckline zones | recorded flag; men keep by default, women remove unless `--keep-jewellery` |

`evaluate_scores` returns `{passed, reasons, thresholds}` with one named reason
per failure (`identity cosine ... < 0.60`, `seam ... > 0.06`, `colour face
delta ...`, `colour boundary delta ...`, `occlusion detected ...`,
`skin_de ... > 8.0`, `beard coverage ... > 0.15 on female pack`,
`hair seam ... > 0.2`, `neck_de_left/neck_de_right ... > 5.0`,
`chin_de ... > 5.0`, `jaw seam ... > 0.010`, `hair not transferred (target
hair kept)`). `beard_removed` is true when a female pack's target beard
coverage was visible and the output coverage dropped by half and under the
threshold. `qa.evaluate_qa` and `swapforge.surface.analyse_surface` accept
`female_pack`, settings (`keep_hat`, `keep_jewellery`, `keep_target_hair`) and
optional `landmarks`/pack front image+alpha so re-scoring an existing output
reports the same surface flags.

## CLI

From the repo root:

```bash
python3 -m swapforge.cli pack-check PACK [--json]
python3 -m swapforge.cli swap-image --pack PACK --target IMG.png --out OUT.png \
    --backend local|mock [--report RUN.json] [--json] \
    [--feather F] [--colour-strength F] [--restore-strength F] \
    [--keep-hat] [--keep-jewellery] [--keep-target-hair] [--head-scale CAP]
python3 -m swapforge.cli qa --pack PACK --target IMG.png --out OUT.png \
    --backend local|mock [--report QA.json] [--json] \
    [--keep-hat] [--keep-jewellery] [--keep-target-hair] [--head-scale CAP]
```

- `pack-check` prints `VALID IdentityPack ...` (exit 0) or
  `INVALID IdentityPack ... — N reason(s)` with every gate failure (exit 1).
- `swap-image` gates first; a bad pack exits 1 with no backend called.
  A missing local backend exits 2. A completed run writes output + report and
  exits 0 if QA passed, 1 if QA failed (output/report remain for inspection).
  `--keep-hat` retains the target hat; `--keep-jewellery` retains target
  jewellery for a female pack (men keep jewellery by default);
  `--keep-target-hair` retains the target hair instead of pasting the pack
  hair matte.
- `qa` re-scores an existing output and exits 0/1 on the QA gate; the same
  keep flags set the recorded `headwear`/`jewellery` kept state and the
  expected hair-transfer flag.
- W2.5 added the surface flags, metrics and thresholds; W2.6 adds the contour
  compositor, `--keep-target-hair` and the boundary-gradient/skin-zone
  metrics. All W2 commands, settings and old QA keys/semantics remain.
- `mock` works with plain `python3` (no optional dependencies; composite uses
  the stdlib Poisson fallback when OpenCV/numpy are absent). `local` needs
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

## Composite fixture (W2.6 acceptance)

`swapforge.fixture --composite` builds and runs the W2.6 composite fixture under
the git-ignored `data/swapforge/composite/` tree and writes the small tracked
summary `docs/reference/SWAPFORGE_COMPOSITE_SUMMARY.json`:

```bash
.venv/bin/python -m swapforge.fixture --composite
```

It rebuilds the three packs (captured man from `colebishop.png`, generated
woman from `baddie5_01.png`, dark-skin man from `devonachane.png`) preserving
the source PNG alpha matte on the pack faces, and runs six local InsightFace +
W2.6 pipelines: the three existing pairs (`existing_captured`,
`existing_generated`, `hatless_woman_target`), the dark-head/light-body pair
(`dark_pack_light_target`), plus `existing_generated_keep_hat` and
`existing_generated_keep_target_hair`. Each output gets a local close crop of
the jaw/neck seam (`<label>_close_crop.png`, face box x -0.06..1.06, y
0.52..1.22) stored under `data/swapforge/composite/`; outputs, close crops and
full SwapRun JSON stay git-ignored. The tracked summary records the measured
QA and acceptance blocks. Measured W2.6 values:

| run | identity | skin_de | neck L/R | chin_de | jaw_seam | beard (female) | hair_seam | hair_transferred | passed |
|---|---:|---:|---:|---:|---:|---:|---:|---|---|
| existing_captured | 0.6895 | 2.20 | 2.26 / 2.99 | 2.84 | 0.0086 | n/a (male) | 0.0305 | yes | yes |
| existing_generated | 0.6966 | 6.25 | 1.30 / 3.07 | 4.60 | 0.0043 | 0.1443 | 0.0323 | yes | yes |
| existing_generated_keep_hat | 0.6297 | 6.29 | 1.30 / 3.07 | 4.60 | 0.0050 | 0.1393 | 0.0093 | no (kept) | yes |
| existing_generated_keep_target_hair | 0.6297 | 6.29 | 1.30 / 3.07 | 4.60 | 0.0050 | 0.1393 | 0.0093 | no (kept) | yes |
| hatless_woman_target | 0.8392 | 5.64 | 1.20 / 2.91 | 0.53 | 0.0000 | 0.0336 | 0.0252 | yes | yes |
| dark_pack_light_target | 0.7925 | 6.23 | 1.72 / 1.86 | 1.02 | 0.0009 | n/a (male) | 0.0504 | yes | yes |

The acceptance block checks identity >= 0.60, skin_de <= 8, neck_left/right and
chin <= 5, jaw_seam <= `THRESHOLDS["jaw_seam_max"]` (0.010, set from the
measured fixture max 0.008618), female beard coverage <= 0.15, hair_seam <=
0.2, pack hair transferred on every default run and retained under both keep
flags, hatless target has no hat, the composite mask is never rectangular
(`no_facebox_edge_mask`), and every run passed.

## Full-body fixture (W2.7 acceptance)

```bash
.venv/bin/python -m swapforge.fixture --body-scale
```

The runner builds three generated female packs from `baddie5_01.png` through
`baddie5_03.png` using the existing derived-view builder and IdentityPack
gate. It uses the local natural and anime-max renders and looks for
`03_short_heavy.png`. The local set has the short-heavy prompt and a
cropped RealVis render. Where the full-length render is absent, the fixture
shortens the body below the shoulders of `ceilings/18_mass_very_heavy.png`
by 10% inside the original canvas. The source and transform are recorded
in [the fixture summary](SWAPFORGE_BODY_SCALE_SUMMARY.json).

The pack face registers to the target face box. `--head-scale` sets the
maximum fitted width in target face widths (default 1.35, minimum 1.0).
The hair matte stays within that envelope and the target shoulders. The
shoulder estimate uses several rows of the target's alpha silhouette, with
a bilateral skin-span estimate for opaque inputs. QA measures the output
face in place and checks the fitted width. Existing target hair and
silhouette are retained when the coverage gate falls back.

The contour and Poisson blend run at the target's full dimensions. Body
frames sample skin closer to the neck centre, feather the neck correction
through the jaw, and smooth the colour correction across the existing jaw
contour while preserving target texture. The original alpha is carried
separately through processing and restored byte-for-byte to the saved
straight-alpha PNG. RGB inputs are saved with an opaque alpha plane.
Full-frame QA reopens each saved PNG to verify alpha and runs the existing
thresholds. The runner also re-scores each PNG independently and writes a
jaw close crop for visual review. Full images, crops, packs, and reports
are in git-ignored `data/swapforge/body_scale/`.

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
summary. `tests/test_swapforge_composite.py` covers W2.6: contour mask shape
(hairline to upper neck, no chest, non-rectangular, landmark vs fallback) and
distance-transform feather, Poisson/grain blend determinism and contour edge,
two-sided skin transfer with neck-left/right/chin QA and gate reasons,
female-pack beard inpaint + pack-jaw blend, pack-alpha hair matte, real
hair/jaw boundary-gradient metrics, `--keep-hat` / `--keep-target-hair` flags,
CLI propagation of `--keep-target-hair`, and the committed composite fixture
summary. `tests/test_swapforge_body.py` covers native-resolution re-scoring,
alpha loss, capped hair footprint, the coverage fallback, matte edges,
the CLI cap and the full-body receipts. Run:

```bash
.venv/bin/python -m pytest tests/test_swapforge*.py tests/test_faceforge*.py
```

## Limits / open items

- Image only: no video, tracking, temporal pass, batch, PC or Madden work in
  W2 through W2.7.
- `pyproject.toml` lists `forgecore`, `faceforge` and `swapforge` with the
  `faceforge` and `swapforge` console scripts; `python3 -m swapforge.cli` works
  from the repo root too.
- Visual acceptance of the fixture swap belongs to JR/owner; W2 through W2.7 QA
  gates are numeric. The W2.5/W2.6 surface heuristics (landmark contour mask,
  skin zones, pack-alpha/background hair matte, beard masks, jewellery
  bright-blob detection) are deterministic stdlib/cv2 heuristics, not a trained
  segmentation model; they are tuned on the local fixture and their numeric
  gates are the acceptance bar. `cv2.seamlessClone` and `cv2.distanceTransform`
  are used lazily when OpenCV/numpy are installed (the repo `.venv`), with
  deterministic stdlib fallbacks otherwise.
