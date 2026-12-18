#!/usr/bin/env bash
# Starts a new agent session in its own tmux window (CLAUDE.md § "Starting other sessions").
# Any agent, or JR, may run it. It only ever OPENS a new window; it never types into an existing one
# (agents must never `tmux send-keys` into another agent's window).
#
#   tools/spawn_agent.sh [--dry-run] <label> <claude|opus|claude-personal|opus-personal|claude-auto|opus-auto|deepseek|deepseek-u|muse|codex|argon|hydrogen|neon|argon2|hydrogen2|neon2|kimi|qwen|minimax|glm53> [prompt]
#   e.g. tools/spawn_agent.sh builder-2 opus "/builder"
#        tools/spawn_agent.sh gm-hiring codex "Pick up the HANDOFF addressed to gm-hiring on the board."
#
# Opus, Codex and Argon sessions may spawn a DeepSeek session for builder or task-implementation work
# (`... <label> deepseek "/builder"`), coordinating on the board to run the fewest DeepSeek sessions.
# A DeepSeek-routed session may spawn another DeepSeek session itself (JR, 2026-11-11; the rule said
# "never" from 2026-11-10 and "only when JR says so" earlier on 2026-11-11): for a hand-off or a
# successor — context or quota nearly out, or passing a plan to a fresh session — it sets
# MU_ALLOW_DEEPSEEK_SPAWN=1, says why on the board first and gives the new label. The flag is the
# caller's declaration that it is following that rule; without it the script refuses the attempt.
#
# - The window is named after the label, in tmux session $MU_TMUX_SESSION (default `mu`; created detached
#   if it doesn't exist). A window with that name already open is refused.
# - The agent runs in $MU_REPO (default: the main checkout this script belongs to) inside `bash -lic`, so
#   nvm and ~/bin are on PATH; when the agent exits, the window drops to a shell instead of closing.
# - A prompt that starts with `/` (a skill such as /builder or /audit) is passed unchanged, since skills
#   choose their own label. Any other prompt, or none, is prefixed with "Your session label is <label>."
#   so the new session signs the board with it.
# - deepseek starts an OpenCode Go session through tools/opencode_session.sh, the one DeepSeek launcher
#   (it sets the route markers and the session id, then runs `opencode`). The old deepseek-claude
#   Claude Code wrapper fallback was retired 2026-11-26.
# - DeepSeek, Muse and the D56 primary-auditor routes (`kimi`, `qwen`, `minimax`, `glm53`) get **no
#   tmux window** (JR, 2026-11-12: new windows are only for codex, claude and agy routes). They are
#   started inside OpenCode instead: the wrapper creates the session, then a background
#   `opencode run` drives it, and the launcher prints the session id and the log path
#   (`$MU_AGENT_LOG_DIR`, default /tmp/opencode/<label>.log). That is how the activity sessions have
#   been started all day; the session is visible in OpenCode while it works.
# - kimi, qwen, minimax and glm53 are the **primary-auditor tier on OpenCode Go** (JR, 2026-12-18,
#   D56): Kimi K3.1 Pro (`kimi-k3.1-pro`, class `kimi`), Qwen4 Max (`qwen4-max`, class `qwen`),
#   MiniMax M4 (`minimax-m4`, class `minimax`, max reasoning), and GLM-5.3 (`glm-5.3`, class
#   `glm53`). They reuse tools/opencode_session.sh with their route env passed in, never open a tmux
#   window, and their model pins are overridable with `MU_KIMI_MODEL` / `MU_QWEN_MODEL` /
#   `MU_MINIMAX_MODEL` / `MU_GLM53_MODEL` (bare Go ids; `opencode-go/` is added unless the override
#   already names a provider). Their `MU_AGENT_CLASS` is not deepseek, so the DeepSeek spawn guard
#   lets a seeded Qwen/Kimi/MiniMax/GLM-5.3 auditor spawn a fresh DeepSeek builder for a fix round.
# - muse starts an OpenCode session on a Muse model through tools/muse_session.sh; the model is
#   whatever MU_MUSE_MODEL says (Spark by default, Ember for the benchmark's second step).
# - claude-personal and opus-personal open a normal Claude/Opus tmux window on JR's secondary Claude
#   account. tools/claude_personal.sh sets CLAUDE_CONFIG_DIR=~/.claude-secondary (override with
#   MU_CLAUDE_PERSONAL_CONFIG_DIR) and execs the Claude Code binary (MU_CLAUDE_PERSONAL_BIN, default
#   `claude`). MU_CLAUDE_PERSONAL_CMD instead names a whole command for the personal route — it must be
#   an executable or a wrapper script (for example tools/claude_personal.sh), never JR's shell alias:
#   the route runs it with `env`, and `env` cannot run an alias. When a caller on the secondary account
#   spawns a primary route, CLAUDE_CONFIG_DIR is scrubbed from the child (M-0823 B-4).
#   claude-auto and opus-auto run tools/claude_account.py choose first: it compares the primary and
#   personal usage files and starts whichever account is under its quota with more headroom. Model
#   attribution is unchanged; the account is not a model class.
# - argon, hydrogen and neon start a Google Antigravity CLI session (`agy`), the Gemini 4 routes that
#   serve this repo. argon runs MU_ARGON_MODEL (default gemini-4-argon-medium); hydrogen runs
#   MU_HYDROGEN_MODEL (default gemini-helium-high, JR 2026-12-18 D58: Gemini Helium is the go-to
#   Antigravity model on both accounts) with MU_AGENT_CLASS=hydrogen; neon runs MU_NEON_MODEL
#   (default gemini-4-neon-high) with MU_AGENT_CLASS=neon (JR, 2026-11-28: first-class agent with
#   auditor-class rights on both accounts, same as Hydrogen). All three export MU_AGENT_MODEL, which
#   is how the audit skill tells the route and how /context-check knows it cannot read an Antigravity
#   session, and use `agy -i` so the prompt opens an interactive session, as an interactive session
#   does (the bare `gemini -i` route was retired 2026-12-16, Q6; JR, 2026-11-12: Hydrogen is a
#   first-class agent with auditor-class rights, after the blind trial in
#   docs/reference/GEMINI_4_HYDROGEN_EVALUATION.md §3.5). The `hydrogen`/`hydrogen2` names stay as the
#   route and inbox labels; the model they run is Helium, and MU_HYDROGEN_MODEL /
#   MU_HYDROGEN2_MODEL still override it (including the older `gemini-4-hydrogen-*` ids).
# - argon2, hydrogen2 and neon2 are the **second Antigravity account** (JR, 2026-11-20; neon2 added
#   2026-11-28): the CLI is `agy2`, which takes the same arguments and serves the same models, so the
#   only differences are the binary, the account's plan quota, the class exported and the model
#   override. argon2 runs MU_ARGON2_MODEL (default gemini-4-argon-medium) with MU_AGENT_CLASS=argon2;
#   hydrogen2 runs MU_HYDROGEN2_MODEL (default gemini-helium-high, D58) with MU_AGENT_CLASS=hydrogen2;
#   neon2 runs MU_NEON2_MODEL (default gemini-4-neon-high) with MU_AGENT_CLASS=neon2 (stripping any
#   account-2 `gemini-4-neon2` suffix before `--model` so `agy2` gets the real model id). Same window
#   rules, same allow-lists, same auditor-class rights as their `agy` twins. `agy2` may not be
#   installed yet: the real spawn then stops before opening a window with one plain line naming `agy2`.
# - The new session still does the full session start itself (spec, board, listener, NOTICE) and stops at
#   its first permission prompt until someone answers it in that window.
# - Every route this script starts carries MU_AGENT_MODEL so the switchboard records the actor that threw a
#   switch (personality/features.py _actor), not an assumed JR: the route's own model pin for opus, codex,
#   argon, hydrogen and neon; the OpenCode wrappers export it for deepseek, muse and the primary-auditor
#   routes kimi/qwen/minimax/glm53; bare `claude` has no pinned model, so it records `unknown`
#   (CLAUDE.md: never guess a model) unless MU_CLAUDE_MODEL names it. The bare `gemini` CLI route and
#   GEMINI.md were retired 2026-12-16 (Q6); Antigravity gemini-4-* routes stay.
set -euo pipefail

caller_is_deepseek() {
  local cls
  cls="$(printf '%s' "${MU_AGENT_CLASS:-}" | tr '[:upper:]' '[:lower:]' | tr -d '[:space:]')"
  if [ -n "$cls" ]; then
    [ "$cls" = deepseek ] || [ "$cls" = deepseek-u ]
    return
  fi
  if [[ "${MU_AGENT_MODEL:-}" == deepseek-* ]] ||
     [[ "${MU_OPENCODE_MODEL:-}" == *deepseek* ]] ||
     [[ "${ANTHROPIC_BASE_URL:-}" == *deepseek* ]] ||
     [[ "${ANTHROPIC_MODEL:-}" == deepseek-* ]]; then
    return 0
  fi
  # A bare `opencode` session (started without tools/opencode_session.sh) exports no MU_* marker,
  # but the CLI sets these for the session it runs, and it is the DeepSeek route (R3 F3).
  [ "${OPENCODE:-}" = 1 ] || [ -n "${OPENCODE_SESSION_ID:-}" ]
}

dry=0
if [ "${1:-}" = "--dry-run" ]; then dry=1; shift; fi
usage="usage: spawn_agent.sh [--dry-run] <label> <claude|opus|claude-personal|opus-personal|claude-auto|opus-auto|deepseek|deepseek-u|muse|codex|argon|hydrogen|neon|argon2|hydrogen2|neon2|kimi|qwen|minimax|glm53> [prompt]"
label="${1:?$usage}"
agent="${2:?$usage}"
prompt="${3:-}"

if ! [[ "$label" =~ ^[a-z0-9][a-z0-9-]*$ ]]; then
  echo "spawn_agent: label must be short kebab-case (got '$label')" >&2; exit 2
fi

S="${MU_TMUX_SESSION:-mu}"
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
R="${MU_REPO:-$(git -C "$here" worktree list --porcelain 2>/dev/null | awk 'NR==1 { print $2 }')}"
R="${R:-$(dirname "$here")}"

if [ -n "$prompt" ] && [ "${prompt:0:1}" != "/" ]; then
  prompt="Your session label is $label. $prompt"
elif [ -z "$prompt" ]; then
  prompt="Your session label is $label. Do the session start in CLAUDE.md, then wait for JR."
fi

personal_cmd() {
  printf '%s' "${MU_CLAUDE_PERSONAL_CMD:-$here/claude_personal.sh}"
}

choose_account() {
  PYTHONPATH="$R" python3 -m tools.claude_account choose
}

primary_class=""
primary_model=""
case "$agent" in
  claude)          model="${MU_CLAUDE_MODEL:-unknown}"; cmd=(claude "$prompt") ;;
  claude-personal) model="${MU_CLAUDE_MODEL:-unknown}"; cmd=("$(personal_cmd)" "$prompt") ;;
  claude-auto)     model="${MU_CLAUDE_MODEL:-unknown}"
                   account="$(choose_account)" || exit 3
                   if [ "$account" = personal ]; then cmd=("$(personal_cmd)" "$prompt")
                   else cmd=(claude "$prompt"); fi ;;
  opus)            model="${MU_OPUS_MODEL:-claude-opus-5-5}"; cmd=(claude --model "$model" --effort medium "$prompt") ;;
  opus-personal)   model="${MU_OPUS_MODEL:-claude-opus-5-5}"
                   cmd=("$(personal_cmd)" --model "$model" --effort medium "$prompt") ;;
  opus-auto)       model="${MU_OPUS_MODEL:-claude-opus-5-5}"
                   account="$(choose_account)" || exit 3
                   if [ "$account" = personal ]; then
                     cmd=("$(personal_cmd)" --model "$model" --effort medium "$prompt")
                   else
                     cmd=(claude --model "$model" --effort medium "$prompt")
                   fi ;;
  deepseek)        model=""; cmd=("$here/opencode_session.sh") ;;
  deepseek-u)      model=""; cmd=("$here/venice_session.sh") ;;
  muse)            model=""; cmd=("$here/muse_session.sh") ;;
  codex)           model="${MU_CODEX_MODEL:-gpt-6.2-sol}"; effort="${MU_CODEX_REASONING_EFFORT:-high}"; cmd=(codex --model "$model" -c "model_reasoning_effort=\"$effort\"" "$prompt") ;;
  argon)           model="${MU_ARGON_MODEL:-gemini-4-argon-medium}"; cmd=(agy --model "$model" -i "$prompt") ;;
  hydrogen)        model="${MU_HYDROGEN_MODEL:-gemini-helium-high}"
                   cmd=(agy --model "$model" -i "$prompt") ;;
  neon)            model="${MU_NEON_MODEL:-gemini-4-neon-high}"
                   cmd=(agy --model "$model" -i "$prompt") ;;
  argon2)          model="${MU_ARGON2_MODEL:-gemini-4-argon-medium}"
                   model="${model//gemini-4-argon2/gemini-4-argon}"
                   cmd=(agy2 --model "$model" -i "$prompt") ;;
  hydrogen2)       model="${MU_HYDROGEN2_MODEL:-gemini-helium-high}"
                   model="${model//gemini-4-hydrogen2/gemini-4-hydrogen}"
                   model="${model//gemini-helium2/gemini-helium}"
                   cmd=(agy2 --model "$model" -i "$prompt") ;;
  neon2)           model="${MU_NEON2_MODEL:-gemini-4-neon-high}"
                   model="${model//gemini-4-neon2/gemini-4-neon}"
                   cmd=(agy2 --model "$model" -i "$prompt") ;;
  kimi)            primary_class="kimi"; primary_model="${MU_KIMI_MODEL:-kimi-k3.1-pro}"; model=""; cmd=("$here/opencode_session.sh") ;;
  qwen)            primary_class="qwen"; primary_model="${MU_QWEN_MODEL:-qwen4-max}"; model=""; cmd=("$here/opencode_session.sh") ;;
  minimax)         primary_class="minimax"; primary_model="${MU_MINIMAX_MODEL:-minimax-m4}"; model=""; cmd=("$here/opencode_session.sh") ;;
  glm53)           primary_class="glm53"; primary_model="${MU_GLM53_MODEL:-glm-5.3}"; model=""; cmd=("$here/opencode_session.sh") ;;
  *) echo "spawn_agent: unknown agent '$agent' (claude, opus, claude-personal, opus-personal, claude-auto, opus-auto, deepseek, deepseek-u, muse, codex, argon, hydrogen, neon, argon2, hydrogen2, neon2, kimi, qwen, minimax, glm53)" >&2; exit 2 ;;
esac

# The route marker the switchboard reads. deepseek and muse set it inside their own wrappers.
env_args=()
case "$agent" in
  hydrogen)  env_args+=("MU_AGENT_CLASS=hydrogen") ;;
  neon)      env_args+=("MU_AGENT_CLASS=neon") ;;
  argon2)    env_args+=("MU_AGENT_CLASS=argon2") ;;
  hydrogen2) env_args+=("MU_AGENT_CLASS=hydrogen2") ;;
  neon2)     env_args+=("MU_AGENT_CLASS=neon2") ;;
esac
if [ -n "$model" ]; then env_args+=("MU_AGENT_MODEL=$model"); fi
if [ ${#env_args[@]} -gt 0 ]; then
  cmd=(env "${env_args[@]}" "${cmd[@]}")
fi

case "$agent" in
  deepseek|deepseek-u)
    if [ "${MU_ALLOW_DEEPSEEK_SPAWN:-0}" != "1" ] && caller_is_deepseek; then
      echo "spawn_agent: a DeepSeek-routed session may spawn another DeepSeek session for a hand-off or successor (JR's standing rule, CLAUDE.md)." >&2
      echo "Rerun with MU_ALLOW_DEEPSEEK_SPAWN=1, after saying why on the board and giving the new label." >&2
      exit 3
    fi
    ;;
esac

# A child route must not inherit the caller's route markers (R3 F2). A Claude Code, Codex or
# Antigravity child started from a DeepSeek session would otherwise look DeepSeek-routed (the spawn
# guard, /audit's refusal, /context-check's harness) and a DeepSeek child would reserve the parent's
# MU_OPENCODE_SESSION instead of minting its own. The child's own route re-sets what it needs
# (opencode_session.sh and muse_session.sh export their markers; the hydrogen/argon2/hydrogen2 routes set
# MU_AGENT_CLASS above).
# CLAUDE_CONFIG_DIR is scrubbed too when it points at the secondary account (M-0823 B-4): a personal
# caller's `claude`/`opus`/`*-auto` child would otherwise start on the secondary account, and the tmux
# global environment is cleared of it as well so later windows do not inherit it either.
# Also scrub MU_COORD_JR_TOKEN (audit-c1 N2): JR's authority secret must never be inherited by any spawned agent.
scrub=(env -u MU_AGENT_CLASS -u MU_AGENT_HARNESS -u MU_AGENT_MODEL -u MU_OPENCODE_MODEL \
           -u MU_OPENCODE_SESSION -u MU_ALLOW_DEEPSEEK_SPAWN -u MU_COORD_JR_TOKEN \
           -u OPENCODE -u OPENCODE_SESSION_ID -u OPENCODE_TERMINAL)
scrub_vars=(MU_AGENT_CLASS MU_AGENT_HARNESS MU_AGENT_MODEL MU_OPENCODE_MODEL MU_OPENCODE_SESSION \
            MU_ALLOW_DEEPSEEK_SPAWN MU_COORD_JR_TOKEN OPENCODE OPENCODE_SESSION_ID OPENCODE_TERMINAL CLAUDE_CONFIG_DIR)
same_dir() { [ -n "$1" ] && [ -n "$2" ] && [ "$(readlink -f -- "$1" 2>/dev/null)" = "$(readlink -f -- "$2" 2>/dev/null)" ]; }
if same_dir "${CLAUDE_CONFIG_DIR:-}" "${MU_CLAUDE_PERSONAL_CONFIG_DIR:-$HOME/.claude-secondary}"; then
  scrub+=(-u CLAUDE_CONFIG_DIR)
fi

# DeepSeek, Muse and the primary-auditor routes belong to the shared OpenCode window (JR,
# 2026-11-12; D56): no tmux window, no window name to collide with. The wrapper mints/pins the
# session and prints its id. The primary-auditor routes pass their class, bare model id and
# provider-qualified OpenCode model to opencode_session.sh in the environment.
shared_env=()
case "$agent" in
  deepseek) shared_wrapper="$here/opencode_session.sh" ;;
  deepseek-u) shared_wrapper="$here/venice_session.sh" ;;
  muse)     shared_wrapper="$here/muse_session.sh" ;;
  kimi|qwen|minimax|glm53)
    shared_wrapper="$here/opencode_session.sh"
    primary_bare="${primary_model##*/}"
    if [[ "$primary_model" == */* ]]; then primary_full="$primary_model"; else primary_full="opencode-go/$primary_model"; fi
    shared_env=("MU_AGENT_CLASS=$primary_class" "MU_AGENT_MODEL=$primary_bare" "MU_OPENCODE_MODEL=$primary_full")
    ;;
  *)        shared_wrapper="" ;;
esac

if [ -n "$shared_wrapper" ]; then
  create=("${scrub[@]}" "${shared_env[@]}" "$shared_wrapper" --session-only --title "Mu $label ($agent)")
  log="${MU_AGENT_LOG_DIR:-/tmp/opencode}/$label.log"
else
  create=()
  log=""
  inner="$(printf '%q ' "${scrub[@]}" "${cmd[@]}")"
  inner="${inner% }; exec bash"
fi

if [ "$dry" = 1 ]; then
  if [ -n "$shared_wrapper" ]; then
    printf 'session=%s no_window=1 dir=%s (started in OpenCode)\ncreate: %s\nthen: %s --run %s\nlog: %s\n' \
      "$S" "$R" "$(printf '%q ' "${create[@]}")" "$shared_wrapper" "$(printf '%q' "$prompt")" "$log"
  else
    printf 'session=%s window=%s dir=%s\nruns (in bash -lic): %s\n' "$S" "$label" "$R" "$inner"
  fi
  exit 0
fi

# The second Antigravity account's CLI may not exist yet (JR, 2026-11-20): say which command is missing in one
# plain line, before tmux is touched, instead of opening a window that can only fail. A dry run still prints its
# command, so the built line can be checked without the binary installed.
if [ "$agent" = argon2 ] || [ "$agent" = hydrogen2 ] || [ "$agent" = neon2 ]; then
  command -v agy2 >/dev/null ||
    { echo "spawn_agent: agy2 is not installed (the $agent route needs the agy2 command on PATH)" >&2; exit 1; }
fi

if [ -n "$shared_wrapper" ]; then
  # JR, 2026-11-12: a DeepSeek/Spark session is started inside OpenCode and owns no tmux window. The
  # wrapper mints the session, then `opencode run` drives that session headlessly; the log is the
  # agent's console and the session is visible in OpenCode while it works.
  out="$("${create[@]}")" || { echo "spawn_agent: could not create the $agent session" >&2; exit 1; }
  sid="$(printf '%s\n' "$out" | sed -n 's/^session: //p' | tail -1)"
  [ -n "$sid" ] || { echo "spawn_agent: $agent session id was not printed" >&2; exit 1; }
  mkdir -p "$(dirname "$log")"
  nohup "${scrub[@]}" env MU_OPENCODE_SESSION="$sid" "${shared_env[@]}" "$shared_wrapper" --run "$prompt" > "$log" 2>&1 &
  printf 'started %s as '\''%s'\'' in OpenCode (no tmux window): session %s\nlog: %s\n' "$agent" "$label" "$sid" "$log"
  exit 0
fi

command -v tmux >/dev/null || { echo "spawn_agent: tmux is not installed" >&2; exit 1; }
created=0
if ! tmux has-session -t "=$S" 2>/dev/null; then
  tmux new-session -d -s "$S" -n shell -c "$R"
  created=1
fi
if [ "$created" = 1 ]; then
  # Creating the session copied this caller's environment into tmux's global environment, which
  # every later window inherits. Drop the route markers a child must never see (R3 F2).
  for var in "${scrub_vars[@]}"; do
    tmux set-environment -g -u "$var" 2>/dev/null || true
  done
fi
if tmux list-windows -t "=$S" -F '#{window_name}' | grep -qxF "$label"; then
  echo "spawn_agent: window '$label' already exists in tmux session '$S'" >&2; exit 1
fi

tmux new-window -d -t "=$S:" -n "$label" -c "$R" bash -lic "$inner"
echo "spawned $agent as '$label' in tmux window $S:$label (switch to it with Ctrl-b w)"
