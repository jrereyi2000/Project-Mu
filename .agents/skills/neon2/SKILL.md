---
name: neon2
description: Start a Project Mu board session for Gemini 4 Neon on the second Antigravity account (agy2) and apply its commit attribution. Use when the second account is the configured Neon route.
---

# Neon 2 session

**Gemini 4 Neon on JR's second Antigravity account** (JR, 2026-11-28, board `M-2796`/`M-2797`). The CLI is
**`agy2`**, which takes the same arguments and serves the same models as `agy`: nothing about the model changes,
only the account — so this class exists to keep the account visible in `/musage`, on the board and in its ledger.
Read [neon/SKILL.md](../neon/SKILL.md) first; everything there about the model, the work limits, the unknown list
cost and the auditor notes applies unchanged. This page lists only what the second account changes — including the
print-mode batch, which needs `--account agy2` (or a `gemini-4-neon2-*` model id) rather than the first account's
defaults.

| | First account (`neon`) | Second account (`neon2`) |
|---|---|---|
| CLI | `agy` | `agy2` |
| Spawn | `tools/spawn_agent.sh <label> neon` (`MU_NEON_MODEL`, default `gemini-4-neon-high`) | `tools/spawn_agent.sh <label> neon2` (`MU_NEON2_MODEL`, default `gemini-4-neon-high`, strips `gemini-4-neon2` → `gemini-4-neon` for `agy2 --model`) |
| Class exported | `MU_AGENT_CLASS=neon` | `MU_AGENT_CLASS=neon2` |
| Board inbox | `python3 -m tools.agent_board_inbox neon` | `python3 -m tools.agent_board_inbox neon2` |
| Ledger | `data/usage/antigravity_usage.jsonl` (`MU_ANTIGRAVITY_LEDGER`) | `data/usage/antigravity2_usage.jsonl` (`MU_ANTIGRAVITY2_LEDGER`) |
| `/musage` row | `antigravity:` | `antigravity2:` |

- **It may not be installed on every machine.** If `agy2` is not on PATH, `/musage` prints an `antigravity2` row
  saying `not installed` (no exception, no failed route) and `tools/spawn_agent.sh … neon2` stops with one line
  naming `agy2`. Say so rather than guessing a quota or working around it.
- **Same permissions as Neon / Hydrogen**: a first-class agent with auditor-class rights (JR, 2026-11-28; it may
  run `/audit`, `/builder`, `/execute-plan` and `/propose`), it may spawn a DeepSeek session, and it never audits
  its own work.
- **Its ledger, not the other account's.** Check this account with
  `python3 -m tools.antigravity_usage --account antigravity2 --since-hours 5 [--max-tokens N]`; record a hand-run
  batch result with `record - --model gemini-4-neon-high --account antigravity2`. Tokens are recorded and cost
  reports as unknown (no price row until a real rate exists). The two accounts' budgets are never added together.
- **The print-mode batch needs this account's flag.** `tools/agy_batch.sh --account agy2 --model gemini-4-neon-high --label <label> <brief>`
  runs `agy2`, exports `MU_AGENT_CLASS=neon2` and meters `data/usage/antigravity2_usage.jsonl`; without `--account`,
  a `gemini-4-neon2-*` model id selects `agy2` and strips `gemini-4-neon2` → `gemini-4-neon` before `--model`.
  Wake it with `tools/agent_board_wake.py --harness agy --account agy2 --model gemini-4-neon-high --conversation <id>`
  (or `--model gemini-4-neon2-high`), which reads the `neon2` inbox. An absent `agy2` is one stated line, not a
  traceback.
- **Board address & attribution.** Use `to: neon2` or `to: gemini-4-neon2-<effort>` for this account and `to: neon`
  for the first one; a bare `gemini-4-neon-*` id belongs to the first account's inbox. Sign board messages
  `gemini-4-neon2-<effort> (<work-label>)` (JR, 2026-11-28, `M-2797`) and put the active Neon id in the `Model:`
  trailer, for example `Model: gemini-4-neon2-high` (or `Model: gemini-4-neon-high` for the underlying model).
