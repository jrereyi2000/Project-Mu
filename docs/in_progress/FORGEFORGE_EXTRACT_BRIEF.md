# W1 brief — faceforge-extract

Read `docs/in_progress/FORGEFORGE_SWAPFORGE_SPLIT_PLAN.md` first. Wave 1 is a
behavior-preserving extraction, not a redesign.

## Deliver

1. `forgecore/identity.py`: IdentityPack v1 validation/gate defined in the plan.
   `forgecore/qa.py`: face-box, sharpness and self-cosine gate primitives.
   `forgecore/errors.py`.
2. `faceforge/` standalone: move the core of `tools/likeness.py` into
   `faceforge/compiler.py`; `headshots/style.py` -> `faceforge/style.py`;
   `headshots/likeness_hair.py` -> `faceforge/hair.py`;
   `headshots/beauty_types.py` -> `faceforge/beauty.py`; string tables to
   `faceforge/fragments.json` where practical. No `from headshots`, `from tools`
   or board imports inside `faceforge` or `forgecore`.
3. `faceforge/cli.py` with the same `draft|prompt|dist|suggest|pools|check`
   surface as today, plus `--beauty` and `--identity-pack`.
4. `tools/likeness.py` and `headshots/style.py` become compatibility shims that
   re-export the new modules; existing imports must keep working.
5. `pyproject.toml` describing `forgecore`, `faceforge`; stdlib core, renderers
   optional.
6. Golden tests: capture prompts for at least 10 seeds/beauty types/races before
   moving, assert byte-identical prompts after. Existing likeness and headshot
   tests must pass.

## Must not change

- any beauty phrase, feature weight, symmetry/expression/makeup string;
- prompt order or style wording;
- CLI defaults or flag behavior;
- the parent's `data/headshots/college_women/` folder.

## Acceptance

- all existing likeness/style/headshot tests pass;
- golden prompts identical;
- `python3 -m faceforge.cli prompt ...` and `python3 -m tools.likeness prompt ...`
  agree byte-for-byte;
- `grep -R "from headshots\|from tools" faceforge forgecore` is empty;
- `python3 -m forgecore.identity` can validate a good pack and name every failure
  in a bad one.

Commit only owned paths; `PROJECT_SPEC.md` through `tools.commit_paths`. No image
batch, no PC.
