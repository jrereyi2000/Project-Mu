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
| `swapforge/identity.py` | `pack_check`, `load_pack`, `require_pack`, `Pack`: calls `forgecore.identity.validate_pack`/`validate_or_raise` and decodes the front face PNG before any backend exists; names every gate failure |
| `swapforge/raster.py` | pure-stdlib RGB image buffer, PNG decoder (8-bit non-interlaced colour types 0/2/4/6, all PNG filters) and deterministic RGB PNG encoder, bilinear resize, luma helper |
| `swapforge/detect.py` | `FaceDetection`, `detect_best` over a backend |
| `swapforge/crop.py` | box normalisation/clamping/cropping, ellipse helpers, IoU, `FACEMASK_MARGIN` expansion, mock central box |
| `swapforge/swap.py` | `SwapBackend` interface; deterministic `MockBackend`; lazy `LocalInsightFaceBackend`; `resolve_backend`, `available_backends` |
| `swapforge/restore.py` | `restore_face`: deterministic unsharp mask inside 0.85 of the face ellipse (default strength 0.25, 0 disables) |
| `swapforge/composite.py` | `composite_face`: colour match (strength 0.85) + feathered mask over the face box expanded by 15% (`FACEMASK_MARGIN`) with feather 0.10 |
| `swapforge/qa.py` | identity/seam/colour/occlusion metrics, `THRESHOLDS`, `evaluate_scores`, `evaluate_qa` |
| `swapforge/image.py` | `swap_image` pipeline, SwapRun v1 report, `qa_image` re-scoring, `DEFAULT_SETTINGS` |
| `swapforge/cli.py` | `python3 -m swapforge.cli pack-check|swap-image|qa` |
| `swapforge/fixture.py` | local fixture builder/runner for a captured and a generated five-view pack + real target |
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
`composite.composite_face` → write RGB PNG → QA → write SwapRun JSON (default
`<out>.swaprun.json`).

SwapRun v1 keys: `schema_version`, `run_id` (`sr_<sha256 prefix>` deterministic
from identity/target sha/backend/settings), `identity_id`, `provenance`,
`target` (`kind: image`, path, sha256, size), `backend` (name + model/detector
info), `settings`, `outputs.image` (path, sha256, size) and
`outputs.report`, `detection` (target box, source box), `qa` (identity, seam,
colour, occlusion, thresholds, passed, reasons, box), the same
`identity`/`seam`/`colour`/`occlusion` blocks at top level, `drift`
(`applicable: false` for image; temporal drift is W3), and `passed`.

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

`evaluate_scores` returns `{passed, reasons, thresholds}` with one named reason
per failure (`identity cosine ... < 0.60`, `seam ... > 0.06`, `colour face
delta ...`, `colour boundary delta ...`, `occlusion detected ...`).

## CLI

From the repo root:

```bash
python3 -m swapforge.cli pack-check PACK [--json]
python3 -m swapforge.cli swap-image --pack PACK --target IMG.png --out OUT.png \
    --backend local|mock [--report RUN.json] [--json] \
    [--feather F] [--colour-strength F] [--restore-strength F]
python3 -m swapforge.cli qa --pack PACK --target IMG.png --out OUT.png \
    --backend local|mock [--report QA.json] [--json]
```

- `pack-check` prints `VALID IdentityPack ...` (exit 0) or
  `INVALID IdentityPack ... — N reason(s)` with every gate failure (exit 1).
- `swap-image` gates first; a bad pack exits 1 with no backend called.
  A missing local backend exits 2. A completed run writes output + report and
  exits 0 if QA passed, 1 if QA failed (output/report remain for inspection).
- `qa` re-scores an existing output and exits 0/1 on the QA gate.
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

## Tests

`tests/test_swapforge_core.py` covers good generated/captured packs, a bad pack
naming every gate failure and never reaching the backend (failing spy factory),
deterministic mock swap byte equality and SwapRun QA, QA threshold failures,
hard-seam/dark-occlusion metrics, backend contract and W3 stubs, no forbidden
imports, stdlib-only top-level imports, and the committed fixture summary
thresholds. Run:

```bash
.venv/bin/python -m pytest tests/test_swapforge_core.py
```

## Limits / open items

- Image only: no video, tracking, temporal pass, batch, PC or Madden work in W2.
- `pyproject.toml` still lists only `forgecore` and `faceforge` with the
  `faceforge` console script; it is owned by the W1 builder, so registering
  `swapforge` as a package/console script is left to that owner or a later
  wave. `python3 -m swapforge.cli` works from the repo root without it.
- Visual acceptance of the fixture swap belongs to JR/owner; W2 QA gates are
  numeric.
