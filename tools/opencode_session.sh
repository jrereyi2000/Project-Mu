#!/usr/bin/env bash
# The one OpenCode Go launcher (OPENCODE_DEEPSEEK_ROUTE_PLAN §2.3; D56 primary-auditor routes).
#
# DeepSeek agent sessions run in OpenCode on JR's OpenCode Go subscription instead of Claude Code
# pointed at DeepSeek's paid API. This wrapper exists so every such session starts the same way: it
# refuses to start outside a checkout that carries the project OpenCode config, exports the route
# markers the rest of Project Mu reads (the spawn guard, /audit's refusal, /context-check's harness
# choice, the /builder model string), mints one session id and passes it as `--session` so the window
# has a stable id `/context-check` can export, prints the route line, then hands the terminal to
# OpenCode. `tools/spawn_agent.sh <label> deepseek` and JR's `~/bin/mu` window both call it; nothing
# else starts an OpenCode DeepSeek session. The D56 primary-auditor routes (`kimi`, `qwen`,
# `minimax`, `glm53`) reuse this wrapper through `tools/spawn_agent.sh`, which passes their
# `MU_AGENT_CLASS`, `MU_AGENT_MODEL` and `MU_OPENCODE_MODEL` markers in the environment; the
# DeepSeek defaults below apply only when those variables are unset. No key lives here or in the
# repo — OpenCode uses its own stored Console credential.
#
#   tools/opencode_session.sh [--session-only] [--title TEXT] [--prompt TEXT] [any opencode arguments]
#
# --session-only records the session (same minted id, same model, the title you give) and prints
# `session: <id>` instead of handing the terminal to OpenCode. `tools/spawn_agent.sh <label> deepseek`
# uses it so a DeepSeek session belongs to the shared OpenCode window instead of getting a tmux window
# of its own (JR, 2026-11-12). The service cannot open a TUI tab from outside, so the launcher prints
# how to open it; the session is live either way.
#
# MU_OPENCODE_MODEL overrides the pinned model and MU_OPENCODE_SESSION reuses an existing session (a
# resume); both are exported so a session can be continued. MU_OPENCODE_BIN exists for the tests.
set -euo pipefail
# JR's authority token must never leak into a spawned or directly-launched OpenCode session (audit-c1 N2).
unset MU_COORD_JR_TOKEN

session_only=0
run_prompt=''
title='Project Mu DeepSeek session'
args=()
while [ $# -gt 0 ]; do
  case "$1" in
    --session-only) session_only=1; shift ;;
    --run) run_prompt="${2:?--run needs a prompt}"; shift 2 ;;
    --title) title="${2:?--title needs a value}"; shift 2 ;;
    *) args+=("$1"); shift ;;
  esac
done

if ! root="$(git rev-parse --show-toplevel 2>/dev/null)"; then
  echo "opencode_session: not inside a git checkout (git rev-parse --show-toplevel failed)" >&2
  exit 2
fi
if [ ! -f "$root/.opencode/opencode.json" ]; then
  echo "opencode_session: $root has no .opencode/opencode.json; start this session from the Project Mu checkout" >&2
  exit 2
fi

export MU_AGENT_CLASS="${MU_AGENT_CLASS:-deepseek}"
export MU_AGENT_HARNESS=opencode
export MU_AGENT_MODEL="${MU_AGENT_MODEL:-deepseek-v4.1-flash}"
# Route history: JR added a DeepSeek API token on 2026-11-13 and told builders to use it while the
# OpenCode Go weekly quota was out, so the default was the direct provider `deepseek`
# (model `deepseek/deepseek-flash`). That token is now empty (`Insufficient Balance` on the first
# request, 2026-11-16) and the Go allowance is live again, so the default is back on
# `opencode-go/deepseek-v4.1-flash` (JR, 2026-11-16). Set MU_OPENCODE_MODEL to take either route;
# `tools/spawn_agent.sh` scrubs it for a child, so a spawned session always gets this default.
export MU_OPENCODE_MODEL="${MU_OPENCODE_MODEL:-opencode-go/deepseek-v4.1-flash}"

if [ -z "${MU_OPENCODE_SESSION:-}" ]; then
  MU_OPENCODE_SESSION="ses_mu_$(date +%s)_$(printf '%05d' $((RANDOM % 100000)))"
fi
export MU_OPENCODE_SESSION

# Any session whose model is not the project's DeepSeek pin must pin its model through the OpenCode
# API on every launch (mirroring tools/muse_session.sh, spike S-M1): the OpenCode TUI has no
# `--model` in v2.2.7 and .opencode/opencode.json pins DeepSeek, so a direct TUI, a resumed session
# or a `--run` without the pin would silently run DeepSeek and misattribute an auditor's work. The
# default DeepSeek route keeps its graceful --session-only fallback; `opencode/*-free` models run
# unsessioned with `run --model` and need no pin.
needs_pin=1
if [ "$MU_AGENT_CLASS" = deepseek ]; then
  case "$MU_OPENCODE_MODEL" in
    opencode-go/deepseek-v4.1-flash|opencode/*-free) needs_pin=0 ;;
  esac
fi

bin="${MU_OPENCODE_BIN:-opencode}"
provider="${MU_OPENCODE_MODEL%%/*}"
model_id="${MU_OPENCODE_MODEL#*/}"

pin_failed() {
  echo "opencode_session: could not pin $MU_OPENCODE_MODEL on session $MU_OPENCODE_SESSION ($1)." >&2
  echo "opencode_session: refusing to start — the OpenCode TUI has no --model and the project pin is DeepSeek, so this window would run the wrong model. Check 'opencode service status'." >&2
  exit 3
}

# Create the session with its model (idempotent: an existing id is returned unchanged), then re-pin
# the model so a resumed session follows MU_OPENCODE_MODEL too.
if [ "$needs_pin" = 1 ]; then
  "$bin" api post /api/session \
    --data "{\"id\":\"$MU_OPENCODE_SESSION\",\"title\":\"$title\",\"model\":{\"id\":\"$model_id\",\"providerID\":\"$provider\"},\"location\":{\"directory\":\"$root\"}}" \
    >/dev/null 2>&1 || pin_failed "session create failed"
  "$bin" api post "/api/session/$MU_OPENCODE_SESSION/model" \
    --data "{\"model\":{\"id\":\"$model_id\",\"providerID\":\"$provider\"}}" \
    >/dev/null 2>&1 || pin_failed "model pin failed"
fi

if [ "$MU_AGENT_CLASS" = deepseek ]; then
  echo "Project Mu DeepSeek route: $MU_OPENCODE_MODEL (harness opencode, session $MU_OPENCODE_SESSION)" >&2
else
  echo "Project Mu $MU_AGENT_CLASS route: $MU_OPENCODE_MODEL (harness opencode, model $MU_AGENT_MODEL, session $MU_OPENCODE_SESSION)" >&2
fi

if [ "$run_prompt" != '' ]; then
  # The headless way agents start each other (JR, 2026-11-12): the session runs in OpenCode, not in
  # a tmux window the caller would have to own.
  # Free-tier models (`opencode/<model>-free`, JR's 2026-11-13 quota switch) are refused on a minted
  # session ("Free usage limit reached") but answer a bare `run --model`, so run those unsessioned.
  if [ "$MU_AGENT_CLASS" = deepseek ]; then
    case "$MU_OPENCODE_MODEL" in
      opencode/*-free)
        exec "$bin" run --model "$MU_OPENCODE_MODEL" --format default "$run_prompt" ;;
    esac
  fi
  if [ "$needs_pin" = 1 ]; then
    exec "$bin" run --model "$MU_OPENCODE_MODEL" --session "$MU_OPENCODE_SESSION" --format default "$run_prompt"
  fi
  exec "$bin" run --session "$MU_OPENCODE_SESSION" --format default "$run_prompt"
fi

if [ "$session_only" = 1 ]; then
  if [ "$needs_pin" = 0 ]; then
    "$bin" api post /api/session --data \
      "{\"id\":\"$MU_OPENCODE_SESSION\",\"title\":\"$title\",\"model\":{\"id\":\"$model_id\",\"providerID\":\"$provider\"},\"location\":{\"directory\":\"$root\"}}" \
      >/dev/null 2>&1 ||
      echo "opencode_session: the shared service did not answer; $MU_OPENCODE_SESSION will be created when a client opens it." >&2
  fi
  echo "session: $MU_OPENCODE_SESSION"
  exit 0
fi

exec "$bin" --session "$MU_OPENCODE_SESSION" ${args[@]+"${args[@]}"}
