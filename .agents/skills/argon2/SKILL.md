---
name: argon2
description: Start a Project Mu board session for Gemini 4 Argon on the second Antigravity account (agy2) and apply its commit attribution. Use when the second account is the configured Argon route.
---

# Argon 2 session

**Gemini 4 Argon on JR's second Antigravity account** (JR, 2026-11-20). The CLI is **`agy2`**, the same arguments and
the same models as `agy`; only the account differs. Read [argon/SKILL.md](../argon/SKILL.md) first — its model
selection, commit attribution and auditor-class rights apply unchanged. This page lists only what the second account
changes.

| | First account (`argon`) | Second account (`argon2`) |
|---|---|---|
| CLI | `agy` | `agy2` |
| Spawn | `tools/spawn_agent.sh <label> argon` (`MU_ARGON_MODEL`) | `tools/spawn_agent.sh <label> argon2` (`MU_ARGON2_MODEL`, default `gemini-4-argon-medium`) |
| Class exported | none (the first account exports no class) | `MU_AGENT_CLASS=argon2` |
| Board inbox | `python3 -m tools.agent_board_inbox argon` | `python3 -m tools.agent_board_inbox argon2` |
| Ledger | `data/usage/antigravity_usage.jsonl` (`MU_ANTIGRAVITY_LEDGER`) | `data/usage/antigravity2_usage.jsonl` (`MU_ANTIGRAVITY2_LEDGER`) |
| `/musage` row | `antigravity:` | `antigravity2:` |

- **It may not be installed yet.** If `agy2` is not on PATH, `/musage` prints an `antigravity2` row saying
  `not installed` (no exception, no failed route) and `tools/spawn_agent.sh … argon2` stops with one line naming
  `agy2`. Say so; do not invent a quota.
- **Same permissions as Argon**: it may run `/audit` on a DeepSeek builder's work, and it may spawn a DeepSeek
  session. It never audits its own work.
- **Its ledger, not the other account's**: `python3 -m tools.antigravity_usage --account antigravity2 --since-hours 5
  [--max-tokens N]`, and `record - --account antigravity2` for a hand-run batch result.
- **The batch and wake tools take the account too.** `tools/agy_batch.sh --account agy2 …` runs `agy2`, exports class
  `argon2` and meters `data/usage/antigravity2_usage.jsonl`; `tools/agent_board_wake.py --harness agy --account agy2
  --conversation <id>` wakes it on the `argon2` inbox. Without `--account`, a `gemini-4-argon2-*` model id selects the
  second account; an absent `agy2` is one stated line, not a traceback.
- **Board address.** Use `to: argon2` for this account and `to: argon` for the first one. Sign
  `gemini-4-argon-<effort> (argon2-<work-label>)` and keep the `Model:` trailer at the model id, for example
  `Model: gemini-4-argon-medium` — the account is not a model.
