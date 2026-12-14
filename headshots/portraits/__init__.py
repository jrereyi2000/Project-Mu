"""Project Mu portraits: the per-player source tree and its canonical crop
(DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN.md §2.6).

`store` owns `data/portraits/<player_key>/manifest.json` — the key, the source kind, the QA verdict and
everything the passes record. `normalize` turns any source photo into the canonical 896x1152 frame.

    from headshots.portraits import key_for, load, save, iter_class, set_qa, normalize_source_photo
    from headshots.portraits import PORTRAIT_ROOT

The later units (`passes`, `review`, `install`) add their own modules here; this file only re-exports.
"""
from headshots.portraits.normalize import normalize_source_photo
from headshots.portraits.store import (
    PORTRAIT_ROOT,
    iter_class,
    key_for,
    load,
    save,
    set_qa,
)

__all__ = [
    "PORTRAIT_ROOT",
    "iter_class",
    "key_for",
    "load",
    "normalize_source_photo",
    "save",
    "set_qa",
]
