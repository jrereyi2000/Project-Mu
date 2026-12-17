#!/usr/bin/env bash
# The Venice-hosted DeepSeek launcher for the body-reference work (route `deepseek-u`).
#
# Same OpenCode session machinery as tools/opencode_session.sh, but the route marker and model id
# say what this actually is, and the model can be pointed at a web-session shim instead of the metered
# Venice API (`MU_VENICE_MODEL=venice-web/deepseek-v4-1-flash-uncensored`).
#
#   tools/venice_session.sh [--session-only|--run ...|any opencode arguments]
#   tools/spawn_agent.sh <label> deepseek-u "<prompt>"
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

export MU_AGENT_CLASS=deepseek-u
export MU_AGENT_HARNESS=opencode
export MU_AGENT_MODEL=deepseek-v4-1-flash-uncensored
export MU_UNCENSORED=1
export MU_OPENCODE_MODEL="${MU_VENICE_MODEL:-venice/deepseek-v4-1-flash-uncensored}"

echo "Project Mu uncensored body-reference route: $MU_OPENCODE_MODEL" >&2
exec "$here/opencode_session.sh" "$@"
