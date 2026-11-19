"""Project Mu's voice cast (docs/in_progress/VOICE_CAST_SCAFFOLDING_PLAN.md).

The machinery that designs and uses the speaking cast's voices, without designing a voice until the sim league
reaches a season whose people are real:

- `cast.py` — who speaks in a season, derived from the database, with the 200-voice cap arithmetic (U1).
- `brief.py` — one deterministic, hashed design brief per person (U2).
- `registry.py` — person key -> `voice_...`, brief hash, TTL and spend ledger (U3).
- `design.py` — Voice Design calls, idempotent and capped (U4).
- `render.py` — one cached line in a person's voice, with timeout, retry and filler (U5).
- `__main__.py` / `listen.py` — the CLI, the report and JR's per-voice listen page (U6).
- `probe.py` — the two Live-API questions (U7).

The package imports nothing eagerly, so one missing module cannot break the others while the plan is built in
waves.
"""
