"""The tuning build's version stamp — the freshness proof of M-2433/M-2434/M-2435 (D41, amended `674b05a5`).

A tuning recipe declares where it came from:

    {"slug": "mu_tune_sb22", …, "version": "iter7-1f2e3d4c", "tuning": {"iter": 7}, "ops": [...]}

`tuning_version(n, ops)` is then the version: `iter<N>-<sha8>`, the first eight hex digits of a SHA-256 over the
recipe's ops in a canonical order (sorted by asset then field path, `json.dumps` with no insignificant space), so
**the same values always give the same stamp and any change to a value changes it**.

`stamp(recipe)` applies it to a loaded recipe and returns the version, or None for a recipe that is not a tuning
build (no `tuning` block) — those keep the author's own version exactly as before. `tools/mod_builder build` (and
therefore `check`, `install`) goes through `stamp`, so a hand-edited or stale `version` in the JSON cannot reach the
.fbmod: the stamp is recomputed from the ops at build time.

Why it exists: MMC does not re-copy a pack whose name already matches (`b20790bd`, M-2405) and `--direct-exe` never
regenerates `ModData` (M-2367 F1), so an iteration can play the previous tree. The loop therefore reads the applied
tree's own `Data/mods.json` after the apply — MMC lists every applied mod with `file_name` and `version` — and voids
an iteration that does not list this stamp (engines/tuning/supersim_loop.py).
"""
import hashlib
import json

SHA8 = 8


def ops_sha8(ops):
    """The eight hex digits of a SHA-256 over the ops, canonicalised: the same values always give the same sha."""
    canon = sorted(({"asset": op.get("asset") if op.get("asset") is not None else op.get("path"),
                     "path": op.get("path"), "value": op.get("value")} for op in ops),
                   key=lambda o: (str(o["asset"]), str(o["path"])))
    return hashlib.sha256(json.dumps(canon, sort_keys=True, separators=(",", ":"), default=str)
                          .encode("utf-8")).hexdigest()[:SHA8]


def tuning_version(iter_n, ops):
    """`iter<N>-<sha8>` — the version a tuning build carries and the applied tree must list."""
    return f"iter{int(iter_n)}-{ops_sha8(ops)}"


def tuning_iter(recipe):
    """The `tuning.iter` a recipe declares, or None when it is not a tuning build."""
    block = (getattr(recipe, "raw", None) or {}).get("tuning")
    if not isinstance(block, dict):
        return None
    try:
        return int(block["iter"])
    except (KeyError, TypeError, ValueError):
        return None


def stamp(recipe):
    """The version `recipe` builds as: its recomputed stamp for a tuning build, else None (nothing changes)."""
    n = tuning_iter(recipe)
    if n is None:
        return None
    return tuning_version(n, [op.raw for op in recipe.ops])


def apply(recipe):
    """Sets `recipe.version` to its stamp when it is a tuning build; returns the version the build must carry."""
    version = stamp(recipe)
    if version is not None:
        recipe.version = version
    return recipe.version
