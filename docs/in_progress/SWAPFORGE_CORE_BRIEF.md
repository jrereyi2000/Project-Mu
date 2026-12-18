# W2 brief — swapforge-core (launch after W1 freezes the IdentityPack contract)

Read `docs/in_progress/FORGEFORGE_SWAPFORGE_SPLIT_PLAN.md`. SwapForge consumes an
IdentityPack and a target image; it does not import `faceforge`, `tools` or the
board.

## Deliver

1. `swapforge/` package: `identity` loader (forgecore pack + gate), `detect`,
   `track` stub, `crop`, `swap` adapter, `restore`, `composite`, `qa`, `cli`.
2. One local image backend behind an interface: InsightFace/FaceFusion if
   installed, otherwise a deterministic mock backend with recorded output.
3. `python3 -m swapforge.cli pack-check|swap-image|qa`:
   - `pack-check` validates a generated or captured pack and names every gate
     failure;
   - `swap-image --pack P --target IMG --out OUT --backend local|mock`;
   - `qa` scores identity, seam, colour and occlusion.
4. Enforce the gate before any swap; a bad pack never reaches the backend.
5. A fixture run: one captured five-photo pack + one target image, output and QA
   report committed under `data/swapforge/` (git-ignored) with a small JSON
   summary in docs.
6. Tests: pack rejection reasons, deterministic mock swap, QA threshold logic,
   no forbidden imports.

## Acceptance

- captured pack works with no FaceForge import;
- generated pack works via the same path;
- failed packs rejected with named reasons;
- fixture QA summary recorded; seams/colour within stated thresholds;
- core imports stdlib only, backend deps optional.

Commit owned paths only; spec via `tools.commit_paths`. No video yet, no batch.
