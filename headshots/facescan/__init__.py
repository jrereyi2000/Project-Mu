"""Tier T cyberface pipeline (docs/in_progress/CYBERFACE_TIER_T_PLAN.md §2).

Texture-only faces on shipped Madden heads: a base-head library and its `_color` textures
(`base_heads.py`), matching a Mu player's AI headshot to one base head (`match.py`), painting the
headshot into the base's UV layout (`warp.py`, `compose.py`), and the cohort/manifest layer.

Nothing here touches a PC, a database, a network or a GPU at import time: the harness is resolved
lazily inside `base_heads.build_library`, an ArcFace-family embedder is injected into
`match.choose_base`, and the landmark detector is injected into `base_heads.canonical_landmarks`.
"""
