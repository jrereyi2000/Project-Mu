"""The newsroom's article-writer model, in one place.

JR's decision (2026-12-18): every article — national slate, Mu Fantasy, custom commissions,
the offseason magazine — writes on `muse-ember-1.1` through OpenCode Go. That came from the
model-cast blind test (`docs/in_progress/MODEL_CAST_BLIND_TEST_2026-12-17.md` §7): JR ranked
Muse Ember 1.1 1st of the four Go candidates (structure PASS, fastest and cheapest of the
cast), Hy4 Flash 2nd, and the previous default `glm-5.3-flash` 4th. It replaces the 2026-11-12
pick of `glm-5.3-flash` (the measured Week 18 comparison, NEWSROOM_MODEL_SIDE_BY_SIDE_PLAN,
CLOSE_OUT_CHECKLIST P8-05).

Agent Wire posts, season memories and press conferences are **not** articles and stay on their
own models (`glm-5.3-flash`, D3); see PROJECT_SPEC §7.3 and §7.12. Every article path takes
`DEFAULT_WRITER_MODEL` (or `NEWSROOM_MODEL`, which still overrides it).
"""
import os

DEFAULT_WRITER_MODEL = os.environ.get("NEWSROOM_MODEL") or "muse-ember-1.1"
