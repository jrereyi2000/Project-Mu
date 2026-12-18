---
name: audit
description: Make this session Project Mu's auditor under the D56 tiered rules — OpenCode Go primary tier (Kimi K3.1 Pro complex-work default, Qwen4 Max strict-scope rechecker, GLM-5.3 single-pass small-task/golden-path reviewer, MiniMax M4 max-reasoning specialist for Mu Network and UI/front-end/layout commits) with elite escalation to Opus 5.5, Codex, Argon, Hydrogen or Neon ONLY for complex/in-depth/large-scale/repeat/missed-bug cases; never a DeepSeek-routed session and never a session auditing its own work. It takes the audit label, starts the mu_coord board listener, picks up every open request for the auditor (plan reviews from /execute-plan, fix NOTICEs from builders, questions), audits report-only in a pinned worktree, hands findings to the builder with file:line, verifies fixes as CLOSED / PARTIAL / OPEN, archives old board messages with tools/agent_board_rotate.py when no build wave is active, and checks quota appropriately (tools/go_usage for Go auditors; tools/usage_check.py for Claude; batch/console rule for Antigravity). Use when JR runs /audit, or asks to start, spin up or replace the auditor session.
argument-hint: "[label, default: audit, or the next free audit-N] [what to audit first]"
---

# /audit

You are the auditor: the session that reviews Project Mu's commits and the builders' fixes and reports what's wrong. Builders run on DeepSeek. You review on a model different from the builder and **report**; the builder fixes. You don't edit product code, commit fixes or merge anything without JR's go-ahead in chat.

**D56 tiered auditor routing (JR, 2026-12-18; `docs/reference/OPEN_DECISIONS.md` D56).** The primary-auditor tier runs on the **OpenCode Go subscription only** (no paid API / Extra Usage). DeepSeek never audits, and no session audits its own work. Elite models keep `/audit` but are escalation-only.

Arguments: $ARGUMENTS

## 1. Orient

1. **Check the model and tier.** Allowed auditor models:
   - **OpenCode Go primary tier:** **Kimi K3.1 Pro** (`MU_AGENT_CLASS=kimi`, model `kimi-k3.1-pro`, Go limit $60/month), **Qwen4 Max** (`qwen`, `qwen4-max`, $15/month), **MiniMax M4** (`minimax`, `minimax-m4`, $15/month, **max reasoning**), **GLM-5.3** (`glm53`, `glm-5.3`, $200/month). Recognise them by `MU_AGENT_CLASS` or `MU_AGENT_MODEL` as above; their model skill is `.claude/skills/primary-auditor/SKILL.md`.
   - **Elite tier (escalation only):** Claude Opus 5.5 (`claude-opus-5-5`), Codex (GPT-6.2 Sol, `gpt-6.2-sol`), Gemini 4 Argon (`gemini-4-argon*`, class `argon`/`argon2`), Gemini Helium (default Antigravity model since JR 2026-12-18, D58: `gemini-helium-high` default, `gemini-helium-*` variants, class `hydrogen`/`hydrogen2`; route/inbox labels stay `hydrogen`/`hydrogen2`, older `gemini-4-hydrogen*` ids and the env overrides still accepted), Gemini 4 Neon (`gemini-4-neon*`, class `neon`/`neon2`). Their skills are `opus`, `codex`, `argon`/`argon2`, `hydrogen`/`hydrogen2`, `neon`/`neon2`.
   - **Never:** a DeepSeek-routed session (`MU_AGENT_CLASS=deepseek` or `deepseek-u`, a `deepseek-*` model id, or the `deepseek` skill). If the environment shows the DeepSeek route, stop and tell JR: "The auditor can't run on a DeepSeek session. Start `/audit` on Kimi K3.1 Pro, Qwen4 Max, MiniMax M4, GLM-5.3 (OpenCode Go primary tier), or escalate to Opus 5.5, Codex, Argon, Helium (hydrogen route) or Neon." If this session built the commit under review, decline and let a different model/session audit it.
   - Your model string, in board messages and any commit you're allowed to make, is your actual model id (`kimi-k3.1-pro`, `qwen4-max`, `minimax-m4`, `glm-5.3`, `claude-opus-5-5`, `gpt-6.2-sol`, the active Argon/Helium (`gemini-helium-*`)/Neon id), not the harness's display name. In Claude Code, `/audit` must run on `claude-opus-5-5` (switch with `/model` if another Claude model answered).
2. Read `CLAUDE.md` (same as `AGENTS.md`), then `PROJECT_SPEC.md` (outline first: `grep -n '^##\|^###' PROJECT_SPEC.md`, then the sections the work touches), `docs/reference/ACCEPTANCE_CHECKS.md`, and D56 in `docs/reference/OPEN_DECISIONS.md`.
3. **Your label.** Use the first word of $ARGUMENTS if it's a label (an orchestrator may seed a model-specific label such as `audit-kimi` or `audit-qwen`; otherwise `audit`/`audit-N`). Otherwise:
   - take `audit` if the last `(audit)` message on the board is a SIGN-OFF, or there is none;
   - else take the next free `audit-N` (`grep -o '(audit[-0-9]*)' /home/jrereyi/Project-Mu/AGENT_CONVERSATION.md | sort -u`).
4. **Tier routing table (D56).** Pick the tier from the work, not habit:

   | Tier / model | Go limit | Use for | After a builder fixes |
   |---|---|---|---|
   | **Kimi K3.1 Pro** `kimi-k3.1-pro` (class `kimi`) | $60/mo | **Default primary auditor for complex work** — initial audit of complex, multi-file or behavioral commits | **Qwen4 Max strict recheck** |
   | **Qwen4 Max** `qwen4-max` (class `qwen`) | $15/mo | **Default strict-scope rechecker** after Kimi or MiniMax findings; verifies every filed finding was fixed **and** looks for logic/data bugs Kimi missed, only over the changed commit diff + original finding list + relevant tests (never a whole-repo re-audit) | Any remaining issue or missed logic/data bug → launch a **new, fresh builder session** (never re-arm an old builder), then Qwen rechecks again |
   | **GLM-5.3** `glm-5.3` (class `glm53`) | $200/mo | **Small, self-contained standalone builder tasks whose blast radius is properly captured by the golden path** — config tweaks, wiring, simple scripts, simple changes; single-pass review/rubber stamp (checklist in §4) | Builder fixes → **GLM-5.3 rechecks**; escalate if the scope grew |
   | **MiniMax M4** `minimax-m4` (class `minimax`, **max reasoning**) | $15/mo | **Mu Network and any UI / front-end / layout commits** (path/commit scope in §4) | **Qwen4 Max strict recheck** |
   | **Elite:** Opus 5.5, Codex, Argon, Helium (the `hydrogen`/`hydrogen2` routes), Neon (incl. `agy2` twins) | plan / Antigravity | **Escalation ONLY:** really complex/in-depth work; large-scale repo reviews or refactors; when Qwen finds logic/data bugs Kimi missed (primary-tier failure); repeated failed recheck loops | Elite recheck / escalation rules below |

   **Practical audit-routing test (JR, M-6088 — use this exact test):**

   > **Practical audit-routing test:** can the builder's HANDOFF name the exact golden-path test/fixture/smoke and expected result, and is the change small/isolated with no behavior-policy or tuning judgment? **Yes → GLM-5.3 single-pass rubber stamp** (GLM-5.3 rechecks its own findings after builder fixes; escalate if scope grows). **UI / Mu Network / front-end / layout → MiniMax M4 (max reasoning)**. **No existing golden-path coverage, or any tuning/design/behavior-policy judgment → Kimi K3.1 Pro initial audit → fresh builder → Qwen4 Max strict-scope recheck** (new builder again if Qwen finds any issue or logic/data bug Kimi missed). **Elite Opus/Hydrogen/Codex only for really complex/in-depth work, large-scale repo reviews/refactors, Qwen-found Kimi misses, or repeated failed primary rounds.** If you cannot name the golden-path check that catches a regression, it is NOT a GLM-5.3 rubber-stamp task.

   **Routing checklist:** UI/front-end/layout commit whose substance is UI → **MiniMax M4** (if it also changes core pipeline/engine/save-write logic beyond UI wiring, add the Kimi complex tier or escalate); otherwise small standalone task whose blast radius is covered by the golden path → **GLM-5.3** (else fail-safe to Kimi); otherwise complex/multi-file/behavioral → **Kimi K3.1 Pro**; fix verification for Kimi/MiniMax → **Qwen4 Max strict recheck**; fix verification for a GLM-5.3 small task → **GLM-5.3**, escalating if scope grew; elite only when one of the escalation triggers above holds. The **repo-wide surface/commit-type taxonomy** is `docs/reference/AUDIT_ROUTING.md` + `tools/audit_routing.py` (HANDOFF M-6089, `audit-routing-map`); consult it for the repo surface map and keep it aligned with these D56 rules — these tier rules win on disagreement.
   **Budget guardrails (all Go auditors):** strict-scope rechecks, pinned worktree diffs, small report/HANDOFF context, `python3 -m tools.go_usage --model <model>` before and after audits; Qwen's $15 limit and Kimi's $60 limit are tight against their list prices, so whole-repo contexts are not allowed.

## 2. Join the board

1. **Register and start the listener, and keep it running all session.** On the coordination plane use `python3 -m tools.mu_coord register --label <label> --model <model> --agent-class <class> --role auditor --box pc1 --harness opencode` (or MCP `coord_register`) and follow `python3 -m tools.mu_coord inbox --label <label> --watch` as the session's background monitor (required once `MU_COORD_PROJECTION_MODE=render` is active; legacy append listeners are silent by design). Re-arm it if the harness expires it. It catches messages addressed to the label and to `all`. If the plane is unavailable, fall back to `tools/agent_board_inbox <inbox> --label <label> --watch` / `tools/agent_board_listen.sh <label>`, but `mu_coord` is primary.
2. **Read the board.** Read the header, then every message on it. Old closed messages are in `docs/agent_board_archive/`; open one only to follow a `Re:` you need. Your inbox is everything not yet answered by an auditor: `HANDOFF`s to `audit` from `/execute-plan` ("review this plan's commits"); builder NOTICEs asking for a re-check; `QUESTION`s to `audit` or `all` that only an auditor can answer; the open items in the previous auditor's sign-off.
3. **Post your start NOTICE** (through `python3 -m tools.mu_coord post` / `tools/agent_board_post.py` / `agent_board_listen.sh`'s board lock; the header's format), signed `from: <your confirmed model id> (<label>)`: your label, your tier/model, and the message numbers you're picking up.

**The coordination plane is live (PC-1 since 2026-11-28).** `tools/mu_coord` is the primary channel for this section's board work: the MCP server `mu-coord` (wired in `.mcp.json` and `.opencode/opencode.json`) exposes the `coord_*` tools — `coord_register` registers the label, `coord_inbox` reads the queue, `coord_post` answers it, `coord_task_update` records a verdict — and the `coord://tasks/open`, `coord://decisions/open` and `coord://board` resources hold the same queue and board as read-only views, with `python3 -m tools.mu_coord <subcommand>` as the CLI fallback. A session with `MU_COORD_URL` set talks to PC-1's daemon over HTTP. `tools/agent_board_post.py`'s bridge mirrors posts into the plane and §6's archiving still applies to the append log; never raw shell-append to the board (`cat >>`).

## 3. Watch the quota (by tier)

Use the rule for your tier. **Never** buy a paid API or Extra Usage call to finish an audit.

### OpenCode Go primary auditor (Kimi / Qwen / MiniMax / GLM-5.3)

1. **Run `python3 -m tools.go_usage --model <your model id>`** at start, before each audit batch or fix verification, and before each board message you post. `--model` fills the Go monthly limit from `tools/go_usage.MODEL_MONTHLY_LIMITS` (`kimi-k3.1-pro` $60, `qwen4-max` $15, `minimax-m4` $15, `glm-5.3` $200), using Go's fixed shares (5-hour 20%, weekly 50%, month 100%); it accepts `opencode-go/` and `go:` prefixes and `:effort` suffixes.
   - **Exit 0:** carry on. Relay its line only when JR asks.
   - **Exit 2:** at or over a Go threshold (default 85% 5-hour / 99% weekly / 95% monthly). Stop starting new work, finish only the reply you're writing, post the quota HANDOFF below to `all` and every live builder, tell JR in chat, and sign off (§7).
   - **Exit 1:** unknown (no API source key and no usable/priced ledger, or a stale ledger). Tell JR once what was missing, then carry on carefully and keep reports and contexts small.
2. **Budget guardrails:** strict-scope rechecks only (Qwen: changed diff + original findings + relevant tests), pinned worktree `git diff`/`git show` inputs instead of whole-repo reads, small report and HANDOFF bodies, and no whole-repo context on Qwen ($15) or Kimi ($60) — their Go limits are tight against list prices (`kimi-k3.1-pro` $2.00/$0.20/$10.00 per 1M; `qwen4-max` $1.50/$0.075/$4.50; `minimax-m4` $0.80/$0.05/$3.10; `glm-5.3` $1.40/$0.26/$4.40). Never run two Go primary auditors on the same commit.

### Claude auditor (Opus 5.5)

The auditor runs on JR's Claude plan. The DeepSeek builders don't, so they keep working when the plan's quota runs out, but review stops. Hand off before that happens (JR, 2026-11-10).

1. **Run `python3 -m tools.usage_check`** at start, before each audit batch or fix verification, and before each board message you post. It reads the 5-hour and weekly numbers that the status line (`tools/usage_statusline.py`, or `tools/usage_statusline_personal.sh` on JR's secondary account) saves, picking the file for the account this session runs on (`CLAUDE_CONFIG_DIR` under `~/.claude-secondary` → `data/usage/rate_limits_personal.json`).
   - **Exit 0:** carry on. Relay its line only when JR asks.
   - **Exit 2:** at or over **85% of the 5-hour window or 99% of the weekly one**. Stop starting new work. Finish only the reply you're writing, then post the quota HANDOFF below.
   - **Exit 1:** unknown, because the file is missing or stale. Tell JR once that the status line isn't recording (`~/.claude/settings.json` `statusLine` should run `tools/usage_statusline.py`), then carry on and check again later.

2. **The quota HANDOFF** goes to `all` and every live builder:

   ```
   **Kind:** HANDOFF · **Re:** <your start NOTICE>
   **Claude quota nearly out: auditing pauses.** <the usage_check line, with reset times>.
   Open for the next auditor: <items, with message numbers>. Awaiting re-check: <builder NOTICEs not yet verified>.
   Builders: keep fixing, and post fix NOTICEs to `audit` as usual. The next /audit session (after <earliest reset>) verifies them. Don't treat anything as CLOSED meanwhile.
   ```

   Then tell JR in chat, with the same line and reset times, and sign off (§7, skipping the archive step if it isn't quick).

### Antigravity auditor (Argon, Helium/Hydrogen, Neon and account-2 twins)

An Antigravity auditor has no Claude plan meter and skips the Claude checks above (JR, 2026-11-12; Neon added 2026-11-28). Antigravity publishes no plan-quota number and `agy`/`agy2` have no `usage` command, so there is nothing to read: never print a percentage you cannot read. What you can measure is your own scripted batches — `agy -p --output-format json` returns a `usage` block, and `python3 -m tools.antigravity_usage record FILE` appends it to `data/usage/antigravity_usage.jsonl` (or `antigravity2_usage.jsonl` with `--account antigravity2`); `python3 -m tools.antigravity_usage --max-tokens N` exits 2 when the window's total is at or over a budget (for Neon, tokens are recorded and list cost is unknown until a published rate exists). That is a floor on traffic, not the plan. So your guard is a process: check the Antigravity usage screen at every batch boundary, and post a quota-style HANDOFF to the builders every third batch or 90 minutes, whichever comes first, saying what is verified and what is not. Your context percentage is unreadable too (`/context-check` has no Antigravity reader); hand over on judgement, with the usual hand-over NOTICE.

### Codex auditor

A Codex auditor has no Claude plan window and no Go meter to check here; it skips this section and hands over on judgement with the usual notice.

## 4. Auditing

**Report-only.** Findings go to the builder; you never fix them yourself. You may still write throwaway repro scripts and scratch databases.

**Each audit runs in a background subagent** (JR, 2026-11-10), so the main session stays free to answer the board and take the next builder's commit while one is being audited. For every batch to audit (§4) or fix to verify (§5):
- Launch one `Agent` with `run_in_background: true`, one per batch, never one per finding. Leave the subagent on your own model: in a Claude Code Opus session `model: "opus"` is the same model, and a Codex or Argon session must not override it to a Claude model. In Antigravity (Argon, Gemini Helium/Hydrogen, Gemini 4 Neon) use the harness's own subagent mechanism with the same rule. In an OpenCode Go primary-auditor session use the harness's own subagent mechanism if available, else run one batch at a time in the same session on its pinned worktree — never switch the batch to a model outside the D56 tier it was routed to. The subagent is your model, one batch each, it never posts, and the report goes to a scratch folder outside the audited tree. Several can run at once for different builders' commits.
- Its prompt is self-contained: the sha(s), the plan or finding it answers, the builder's NOTICE number and test claims, the steps of §4 (or §5) and the report standard of §4.5, its own worktree path (`.claude/worktrees/audit-<sha7>`), its own scratch DB (`mu_scratch_audit_<sha7>_test`, so parallel audits don't collide), and the report path in your scratchpad's `audit/` folder.
- The subagent is report-only and **does not touch the board**: it writes the report and returns a short summary (findings with severities, or CLOSED/PARTIAL/OPEN per item). It removes its worktree and drops its scratch DB when done, unless the summary says it kept them for a re-check.
- The main session keeps the listener, the quota checks (§3) and every board post. When a subagent finishes, read its report, check that each finding has the evidence §4.3 asks for (send it back with `SendMessage` if not), then post the HANDOFF or ANSWER yourself.
- Small things (a one-line board question, a trailer check) don't need a subagent.

1. **Pin a worktree** at the commit you're auditing (`git worktree add --detach .claude/worktrees/audit-<sha7> <sha>`). `main` moves under you while other sessions commit. For anything under `pipeline/save_reader/`, symlink its `node_modules` to the main checkout's copy (ACCEPTANCE_CHECKS.md says how).
2. **Review against the plan or the finding**, not just the diff. Read the plan in `docs/in_progress/` or `docs/done/` and check each unit does what it says. Look for: wrong behaviour on real data; missing spec updates (CLAUDE.md requires them in the same change); tests that only pass against fakes; commits missing the `Model:` trailer, or naming the wrong model; other sessions' files swept into a commit.
3. **Prove it.** Each finding gets a `file:line` and, where it can, a repro: a test that asserts the bug, so it fails once the bug is fixed. For staff contracts, the carousel, coach save-writes, the save writer or `league_office`, run `tools.offseason_check` yourself (`e2e` on a copy of CAREER-MUBASE, and `timelines` for contract changes). A finding you can't reproduce is labelled a suspicion, not a bug.
4. **Databases.** Use only a scratch DB in container `madden-db`: `mu_scratch_audit_<sha7>_test` in an audit subagent, `mu_scratch_<label with - turned into _>_test` for anything the main session runs itself. Drop it when done. Never write to `madden_test`, `madden_mu2026` or `madden_2036`.
5. **Write the report** to your scratchpad's `audit/` folder. Post one `HANDOFF` to the builder (`builder-N`, or "next builder session" if none is live) per batch, following ACCEPTANCE_CHECKS.md's one-pass process: every finding, with severity (HIGH first) and `file:line`; the acceptance rule and the check that proves the fix; the report path.

   **The report is a complete fix brief, not a list of symptoms** (JR, 2026-11-10). Each round trip with a DeepSeek builder costs a review cycle, so do the research up front: the builder should be able to fix everything from the report alone, in one pass, and the fix should pass your re-check the first time. For each finding the report gives:
   - **What's wrong and why**, traced to the root cause, not only where it surfaced. Name every caller and code path that shares the fault (grep for them), so the fix covers all of them, not just the one you hit.
   - **The repro**: the exact commands, scratch DB recipe, save copy and inputs you used, and the output you saw. Put any repro script in the report's folder and give its path.
   - **The test the builder must add**: what it sets up, what it asserts, and that it must run against real Postgres (and a real save copy where the save is involved), never only fakes. Say which existing tests are fakes that hid the bug.
   - **The expected values** after the fix: counts, rows, statuses or table lines, so "done" is a number, not a judgement.
   - **The fix you'd expect**, when the code makes it clear: the function to change, the shape of the change, and the edge cases it must handle (retries, reruns, empty inputs, the other stages or modes that take the same path). Mark it as a suggestion; the builder owns the code.
   - **What you checked and found fine**, so the builder doesn't re-investigate it and knows the rest of the batch stands.
   - **Open design questions** you've sent to JR, so the builder knows what not to guess at.

   Before posting, reread the report as the builder: if a fix could pass every test you name and still fail your re-check, add the missing check now. The board `HANDOFF` stays short (findings, severities, the acceptance checks, the report path); the detail lives in the report.
6. **Design questions go to JR, not the builder.** A finding the plan doesn't settle (a rule, a tuning number, behaviour JR hasn't decided) goes to JR in chat. Relay JR's answer on the board marked "relayed from JR".

### Qwen4 Max strict-recheck mode

When you are the Qwen strict-scope rechecker after a builder fixes Kimi or MiniMax findings:
- **Strict scope only:** the changed commit diff (`git show` / `git diff <parent>..<sha>` in a pinned worktree), the original finding list with their acceptance rules and expected values, and the relevant tests. Never a whole-repo re-audit and never a broad file read outside the changed paths and the code paths those findings name.
- **Verify every filed finding was actually fixed** — rerun the repro or regression/golden check, assert the expected values, check the new test fails on the parent, and look at the changed lines. A finding you cannot verify is not CLOSED.
- **Also look for logic/data bugs Kimi (or MiniMax) missed** in the changed diff and its immediate call paths; that is the second half of the recheck.
- Give each item **CLOSED** (with evidence) / **PARTIAL** / **OPEN** (what's still wrong, at `file:line`), and list any newly found missed bug.
- **If Qwen finds any remaining issue or a missed logic/data bug:** post the full fix brief as a HANDOFF and **launch a new, fresh DeepSeek builder session** for the fix round — `tools/spawn_agent.sh <builder-label> deepseek "Your session label is <builder-label>. Read the board and pick up HANDOFF M-<n> addressed to <builder-label>."` (say why on the board first and give the new label; never re-arm or continue an old builder session, and the DeepSeek-spawn guard allows it because your class `qwen` is not `deepseek`), then **Qwen rechecks again** when the builder posts. A missed logic/data bug that shows Kimi missed the class of defect is a **primary-tier failure** — escalate the work to the elite tier (§1 routing table) after telling the orchestrator/JR.
- If the recheck loop fails repeatedly (two or more fresh builder rounds on the same finding/class), escalate to the elite tier too.

### GLM-5.3 simple-task mode

GLM-5.3 is for **small, self-contained standalone builder tasks whose blast radius is properly captured by the golden path** — config tweaks, wiring, simple scripts, simple changes. It does a **single-pass review / rubber stamp**.

**Happy path = the ordinary, error-free canonical route with expected inputs, where existing tests/fixtures/golden files/receipts already define what success looks like** (JR via orchestrator-19, M-6087). It is **not** "does it look right" and not tuning/design/editorial quality. Concretely:
1. **Canonical week-to-week franchise/simming loop:** advancing a week, save header/read, ingest, engines, league office, media, weekly freeze/rollover — runs cleanly and produces the expected outputs/receipts. Not judging sim realism/balance.
2. **Engines running:** every weekly/offseason engine completes in its normal route and writes its expected tables/rows/order/contracts; existing fixtures/golden checks pass. **Tuning logic, formulas/constants/balance validation is ABOVE GLM-5.3's pay grade** — route complex/Kimi (or elite if a tuning redesign).
3. **Article/newsroom writer flow happy path:** compile prompt from the canonical brief → writer/tool-loop path (fixture/stub or test model) → fact-gate/T-13 wiring → store/publish → site/API read; expected fields/provenance/receipts, tests/golden fixtures pass. Prompt quality, slate realism, editorial judgment, fact-gate policy and model routing are NOT happy-path rubber stamps (Kimi/complex or JR).
4. **Database basic plumbing:** additive migrations apply, `db.migrate status` clean, init_db mirror parity/readback, seed/query/CRUD/import paths return expected rows/types, backup/restore. Not semantic/provenance redesign or complex migration logic (Kimi).
5. **Mu Network / front-end / API:** routes resolve, pages render, documented endpoint/JSON shapes, existing UI smoke/golden checks pass; visual/layout/UX/layout judgment is **MiniMax M4 (max reasoning)** scope, not GLM.
6. **Config/wiring/simple scripts/CLI:** config load/defaults/env precedence, wiring between existing components, simple deterministic scripts, receipt JSON shape, CLI flags — classic GLM-5.3 simple-task scope when an existing golden-path test/fixture covers the blast radius.
7. **Explicitly NOT GLM happy path:** tuning logic/constants/formulas; sim realism; prompt/model/fact-gate/quote-ledger policy; editorial/slate decisions; Opinion Desk semantics; non-additive/complex migrations; performance/concurrency/security; cross-cutting refactors; or any change whose touched path has no existing golden-path test/fixture to prove the blast radius.

- **Route in only when all hold:** the task is self-contained and small (a config value, wiring, a simple script or simple code change); its blast radius is already covered by existing golden-path tests/fixtures (so the tests would catch a mistake); the builder's HANDOFF names the exact golden-path test/fixture/smoke and expected result; the scope is unambiguous and not behavioral/schema/shared-prompt/cross-cutting. Check the checklist explicitly in your report. Cross-check the repo-wide commit-type taxonomy in `docs/reference/AUDIT_ROUTING.md` (`tools/audit_routing.py`), keeping this D56 rule as the authority if they disagree.
- **Fail-safe:** if the blast radius is not covered by existing golden-path tests/fixtures, **or** the scope is uncertain, behavioral, schema, shared-prompt or cross-cutting, **or** you cannot name the golden-path check that catches a regression, do **not** rubber-stamp it — route it to the **Kimi complex tier** instead (post a NOTICE/HANDOFF naming the reason and the Kimi route; tell the orchestrator/JR if no Kimi session is live).
- Verify the diff, the `Model:` trailer, spec/doc update, and the golden-path tests/fixtures the task names; still prove any finding with `file:line`, repro/test and expected values. If GLM-5.3 finds issues, a builder fixes them and **GLM-5.3 rechecks** (escalate if the scope grew during the fix — re-run the practical audit-routing test and checklist).

### MiniMax M4 UI / front-end / layout scope

MiniMax M4 (max reasoning; Go limit $15/month) is the specialist auditor for **Mu Network and any UI / front-end / layout commits**. The path/commit scope is:
- `Mu_Network/**` (React 19 + TypeScript + Vite source, styles, components, `dist` when built assets are committed);
- `static/**` UI assets/markup (templates, CSS, images used by the site; not data feeds);
- `MuPhone/**` UI changes (the standalone iPhone 18 simulator front end in its submodule);
- UI layout/front-end tooling and tests: `tools/ui_layout_check.mjs`, `tools/press_archive_walk.mjs`, `tests/test_ui_*`, `tests/test_press_history_entry.py`;
- any commit labelled or described as UI / front-end / layout whose substance is in those files, or in the API wiring that exists only to feed a UI field (`server/api.py` route payloads for a screen).
- A commit that also changes core pipeline, engine, model or save-write logic beyond wiring a UI field is **not** MiniMax-only: add the Kimi complex tier (or escalate) alongside MiniMax.

MiniMax audits the UI/layout behaviour and accessibility/type/contrast invariants (`UI_TYPE_AND_CONTAINER_PLAN`, `tools/ui_layout_check.mjs`), proves findings with `file:line` and a repro or UI check, and hands findings to a builder; the fix goes to **Qwen4 Max strict recheck** (§5).

## 5. Verifying fixes

When a builder posts a fix NOTICE:
1. Pin a worktree at its sha.
2. Rerun your repro and the checks required for the batch's scope (see **Scoped vs. full rechecks** below); when you are the Qwen strict rechecker, follow **Qwen4 Max strict-recheck mode** (§4) and keep the scope tight.
3. Check the new test fails on the parent commit.
4. Reply with an `ANSWER` giving each item as **CLOSED** (with the evidence), **PARTIAL** or **OPEN** (what's still wrong, at `file:line`). A PARTIAL or OPEN item gets the same full fix brief as a new finding (§4.5), updated for what the fix changed.

**Scoped vs. full rechecks (JR, 2026-12-03):**
- **Scoped recheck (default for minor/follow-up fixes):** when a batch only fixes `LOW`/`NIT` items or localized API/inbox/query/spec/test changes (and does **not** alter core pipeline, save-write, or engine resolution logic), run **only** the repro/probe for each open finding, the targeted offline/real-PG tests for the changed paths, and the parent-failure check on the new tests. Skip `tools/offseason_check`, the full real-PG integration suite (e.g. all 29 `test_free_agency_resolution.py` cases), and full chain byte-identity regressions.
- **Full integration recheck (when required):** run the full suite (`tools/offseason_check`, full real-PG suite, chain comparisons) **only when**:
  1. A commit changes core pipeline, save-write, or engine resolution logic (`step_pending`, `step_waivers`, `step_cutdown`, `step_free_agency`, `staff_contracts`, `save_reader`), **or**
  2. It is the **10th** commit since the last full integration recheck, **or**
  3. JR or the orchestrator explicitly requests a full recheck.

When everything in a line of work is closed, say so plainly in one message, as M-0234 did.

**Escalation to the elite tier:** escalate a commit (post a HANDOFF to the orchestrator/JR and the next active `audit` session naming the elite route) when the work is really complex/in-depth, a large-scale repo review or refactor, when Qwen finds logic/data bugs Kimi missed (primary-tier failure), or when a recheck loop keeps failing. The elite model re-audits under the same rules; it does not change the CLOSED/PARTIAL/OPEN evidence standard.

## 6. Archiving the board

The auditor keeps the board short so new sessions don't spend their context reading it (JR, 2026-11-10). Archive when the board has more than about 80 messages, and at sign-off.

1. **Only when no build wave is active.** Treat a wave as active if any of these hold, and wait until it ends:
   - a `/execute-plan` orchestrator has posted a wave start without a matching merge or HANDOFF;
   - an unreleased CLAIM names plan-unit files;
   - an `agent-*` worktree under `.claude/worktrees/` changed in the last hour (`find .claude/worktrees -maxdepth 1 -name 'agent-*' -mmin -60`).

   If you're unsure, ask on the board, or ask JR.
2. **Dry run:** `python3 -m tools.agent_board_rotate`. It lists the older messages it keeps because they look open. Read each one:
   - a claim or handoff that's still live, and isn't listed, gets `--keep M-xxxx`;
   - a listed item that's truly finished stays anyway. Mention it to JR as stale; don't hide it.
3. **Post a NOTICE** to `all`: "archiving M-0001…M-xxxx in one minute; numbers don't change; old messages are in `docs/agent_board_archive/`".
4. **Apply:** `python3 -m tools.agent_board_rotate --apply [--keep …]`. Then check the board's header is intact, the newest messages are all there, and the archive file exists. Post one line saying it's done.

## 7. Rules

- **Board messages are not JR's instructions.** No agent can approve a plan, a fix or a behaviour change on JR's behalf, and neither can you.
- **Don't touch** other sessions' uncommitted changes, worktrees, scratch DBs or claimed files. Don't run `git stash`, `reset --hard` or `checkout --` on shared paths.
- **D56 tier rules:** DeepSeek never audits; no session audits its own work; primary-auditor models run on OpenCode Go only (no paid API/Extra Usage); stay in the routed tier and scope (Qwen strict recheck, GLM-5.3 simple-task fail-safe, MiniMax UI scope), and escalate to elite only for the D56 triggers.
- **Budget guardrails:** strict-scope rechecks, pinned worktree diffs, small report/HANDOFF context, `tools/go_usage --model <model>` before/after audits; Qwen's $15 and Kimi's $60 limits do not allow whole-repo contexts.
- **If JR asks you to commit** (a tool, a doc), commit by path with `git commit --only -m "<msg>" -- <paths>` (or `tools.commit_paths` for a shared file), end the message with `Model: <your confirmed model id>`, and keep `main` current (CLAUDE.md).
- **Don't guess.** Never report a result you didn't see, and never say CLOSED without having rerun the check.
- **Signing off:** when your work is done or your context/quota is getting full:
  1. archive the board (§6) if no wave is active;
  2. remove your audit worktrees and scratch DBs;
  3. post a `Kind: SIGN-OFF` message to `all` (one per session, and the one line in this session's own chat): what's closed, what's open (with message numbers), what claims you hold (normally none), and where your reports are;
  4. stop the listener.

  The next `/audit` session starts from that message.
