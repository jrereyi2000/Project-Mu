"""Context watchdog for agent sessions (CLAUDE.md; /context-check).

Reads this session's token use and reports the context used by its last request, as tokens and
as a percentage of the model's window. Builders run it every couple of board messages; at the
threshold (default 60%) they post the hand-over NOTICE, release their claims, stop the listener
and stop, so the next builder session starts from the hand-over instead of a blown-up context.

    python3 -m tools.context_check [--limit N] [--threshold PCT] [--harness auto|claude|opencode]
                                   [--session ID] [--transcript PATH] [--json]

Two harnesses are supported. Sources are chosen in this order: --transcript (a Claude Code
transcript); an explicit --harness (it beats the environment); --session (a Claude Code session
id, or an OpenCode session when it starts ses_); then an Antigravity session (MU_AGENT_CLASS
hydrogen/argon on the first account, hydrogen2/argon2 on the second, or a gemini-helium-*/gemini-4-* MU_AGENT_MODEL)
is refused, because there is no transcript reader for it on either account; MU_OPENCODE_SESSION;
MU_AGENT_HARNESS
(opencode or claude-code); and finally auto. In auto, a bare OpenCode session identifies itself
through OPENCODE_SESSION_ID (or OPENCODE=1) and reads that exact session; otherwise a Claude Code
session wins over an `opencode` binary found on PATH. A session counts as Claude Code when
CLAUDE_CODE_SESSION_ID or CLAUDECODE is set, or when this directory already has a transcript under
~/.claude/projects (its own Claude Code session), so an OpenCode install on PATH can no longer
hijack it.

Claude Code: context is input_tokens + cache_read_input_tokens + cache_creation_input_tokens of
the newest assistant entry with a usage block. The transcript is found by CLAUDE_CODE_SESSION_ID
under ~/.claude/projects/*/; --session or --transcript override it.

OpenCode: context is input + cache.read + cache.write of the newest message with type
"assistant" carrying a tokens object in `opencode session export <id>`. The id is --session, else
MU_OPENCODE_SESSION, else the newest entry of `opencode session list --format json` with a
warning (every session in the shared service reports the same directory, so that fallback is
ambiguous). A session with no assistant usage yet is exit 1, not 0.

Exit 0 under the threshold, 2 at or above it, 1 when there is no usable source or no usage yet.

Env: MU_CONTEXT_LIMIT (tokens, default 1,000,000 for the DeepSeek v4.1 Flash routing),
MU_CONTEXT_THRESHOLD (percent, default 60), MU_OPENCODE_BIN (default opencode),
MU_OPENCODE_SESSION, MU_AGENT_HARNESS, MU_AGENT_CLASS, MU_AGENT_MODEL.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

DEFAULT_LIMIT = 1_000_000
DEFAULT_THRESHOLD = 60.0
PROJECTS = Path.home() / ".claude" / "projects"
HARNESSES = ("auto", "claude", "opencode")


class SourceError(Exception):
    """No usable context source: a missing transcript, OpenCode session or export."""


def find_transcript(session_id=None, transcript=None):
    if transcript:
        return Path(transcript)
    sid = session_id or os.environ.get("CLAUDE_CODE_SESSION_ID")
    if sid:
        hits = list(PROJECTS.glob(f"*/{sid}.jsonl"))
        if hits:
            return max(hits, key=lambda p: p.stat().st_mtime)
        raise FileNotFoundError(f"no transcript for session {sid} under {PROJECTS}")
    slug = re.sub(r"[^A-Za-z0-9]", "-", str(Path.cwd().resolve()))
    candidates = list((PROJECTS / slug).glob("*.jsonl"))
    if not candidates:
        raise FileNotFoundError(
            f"no session id and no transcripts in {PROJECTS / slug}; pass --transcript"
        )
    return max(candidates, key=lambda p: p.stat().st_mtime)


def last_usage(path):
    usage = None
    with Path(path).open(encoding="utf-8") as f:
        for line in f:
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            found = (entry.get("message") or {}).get("usage")
            if found:
                usage = found
    return usage


def context_tokens(usage):
    return sum(
        int(usage.get(key) or 0)
        for key in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
    )


def opencode_bin():
    return os.environ.get("MU_OPENCODE_BIN") or "opencode"


def run_opencode(argv):
    """Run the OpenCode CLI and return its stdout, or raise SourceError."""
    cmd = [opencode_bin(), *argv]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    except OSError as exc:
        raise SourceError(f"cannot run {cmd[0]}: {exc}") from exc
    if result.returncode != 0:
        lines = (result.stderr or result.stdout or "").strip().splitlines()
        detail = lines[-1] if lines else f"exit {result.returncode}"
        raise SourceError(f"opencode {' '.join(argv)} failed: {detail}")
    return result.stdout


def newest_opencode_session():
    out = run_opencode(["session", "list", "--format", "json"])
    try:
        sessions = json.loads(out or "[]")
    except json.JSONDecodeError as exc:
        raise SourceError(f"opencode session list returned invalid JSON: {exc}") from exc
    if not isinstance(sessions, list) or not sessions:
        raise SourceError(
            "no OpenCode sessions to read; pass --session ses_… or set MU_OPENCODE_SESSION"
        )
    session_id = (sessions[0] or {}).get("id")
    if not session_id:
        raise SourceError("the newest OpenCode session has no id")
    return session_id


def opencode_session_id(session=None, accept_any=False):
    """The OpenCode session to export: --session ses_…, else the env id, else the newest."""
    if session and (accept_any or session.startswith("ses_")):
        return session
    for name in ("MU_OPENCODE_SESSION", "OPENCODE_SESSION_ID"):
        value = os.environ.get(name)
        if value:
            return value
    session_id = newest_opencode_session()
    print(
        "context_check: warning: no --session or MU_OPENCODE_SESSION; using the newest "
        f"OpenCode session {session_id} (the shared service gives every session the same "
        "directory, so this may be another window's)",
        file=sys.stderr,
    )
    return session_id


def opencode_export(session_id):
    out = run_opencode(["session", "export", session_id])
    try:
        data = json.loads(out)
    except json.JSONDecodeError as exc:
        raise SourceError(
            f"opencode session export {session_id} returned invalid JSON: {exc}"
        ) from exc
    if not isinstance(data, dict):
        raise SourceError(
            f"opencode session export {session_id} returned {type(data).__name__}, not an object"
        )
    return data


def last_opencode_tokens(export):
    """Tokens of the newest assistant message that carries usage."""
    usage = None
    for message in export.get("messages") or []:
        if message.get("type") == "assistant" and isinstance(message.get("tokens"), dict):
            usage = message["tokens"]
    return usage


def opencode_context_tokens(tokens):
    cache = tokens.get("cache")
    if not isinstance(cache, dict):
        cache = {}
    return sum(
        int(value or 0) for value in (tokens.get("input"), cache.get("read"), cache.get("write"))
    )


def has_own_transcript():
    """True when this directory already has a Claude Code transcript (its own session)."""
    slug = re.sub(r"[^A-Za-z0-9]", "-", str(Path.cwd().resolve()))
    return any((PROJECTS / slug).glob("*.jsonl"))


# The Antigravity classes, by account: `agy` is the first account and `agy2` the second (JR,
# 2026-11-20; Neon added 2026-11-28). Neither account has a context reader — an interactive Antigravity
# session exposes no conversation id, and a print-mode turn's id carries no context figure — so both are
# refused rather than reported from some other session's transcript.
ANTIGRAVITY_CLASSES = {"hydrogen": 1, "argon": 1, "neon": 1, "hydrogen2": 2, "argon2": 2, "neon2": 2}
# JR 2026-12-18, D58: Gemini Helium is the default Antigravity model; `gemini-helium-*` is account 1
# and its account-2 alias `gemini-helium2-*` is account 2, beside the older gemini-4-* ids.
ANTIGRAVITY2_MODEL = re.compile(r"gemini-(?:4-)?(?:argon|hydrogen|neon|helium)2", re.IGNORECASE)


def antigravity_route():
    """The Antigravity route (label, account) this environment names, or None.

    The class is resolved first, so an account-2 session with only `MU_AGENT_CLASS=hydrogen2` set is
    still known to be Antigravity; the model ids `gemini-4-{argon,hydrogen,neon}2*` and
    `gemini-helium2*` name the second account, and the bare ids stay with the first.
    """
    agent_class = os.environ.get("MU_AGENT_CLASS", "").strip().lower()
    if agent_class in ANTIGRAVITY_CLASSES:
        return f"MU_AGENT_CLASS={agent_class}", ANTIGRAVITY_CLASSES[agent_class]
    model = os.environ.get("MU_AGENT_MODEL", "").strip()
    if ANTIGRAVITY2_MODEL.match(model):
        return f"MU_AGENT_MODEL={model}", 2
    if model.lower().startswith("gemini-4-") or model.lower().startswith("gemini-helium-"):
        return f"MU_AGENT_MODEL={model}", 1
    return None


def choose_harness(args):
    """Return (harness, strict). strict means a source was named, so there is no auto fallback."""
    if args.harness != "auto":
        return args.harness, True
    if args.session:
        return ("opencode" if args.session.startswith("ses_") else "claude"), True
    # An Antigravity session (Hydrogen or Argon, on either account) has no transcript reader, so it
    # must not fall through to some Claude Code transcript for this directory and report a plausible,
    # wrong number with exit 0. Refuse plainly, before any other auto hint (M-0957 F9).
    route = antigravity_route()
    if route:
        label, account = route
        if account == 2:
            # The account-2 CLI (`agy2`) is the same shape as `agy`: no transcript, and the print-mode
            # conversation id tools/agy_batch.sh records carries no context figure. Measured as "not
            # available", never guessed at (builder-93 named this gap; M-2326).
            raise SourceError(
                f"no context reader for Antigravity account 2 ({label}): a `agy2` session's context "
                "is not measurable from this box (no transcript, and the print-mode conversation id "
                "in agy_batch.json carries no context figure); hand over on judgement"
            )
        raise SourceError(
            f"no context reader for Antigravity ({label}): /context-check cannot report a Gemini 4 "
            "session's context; hand over on judgement"
        )
    if os.environ.get("MU_OPENCODE_SESSION"):
        return "opencode", True
    env = os.environ.get("MU_AGENT_HARNESS", "").strip().lower()
    if env == "opencode":
        return "opencode", True
    if env in ("claude", "claude-code"):
        return "claude", True
    # A bare `opencode` session exports no MU_* marker, but the CLI does export its own session id,
    # which names the exact session to read. It outranks the directory hint: an OpenCode session run
    # from a directory that also has Claude Code transcripts must not read one of those.
    if os.environ.get("OPENCODE_SESSION_ID") or os.environ.get("OPENCODE") == "1":
        return "opencode", False
    # A Claude Code session never sets the MU_* markers, so its own signals come before the
    # binary probe: an `opencode` on PATH must not make it read another window's session.
    if os.environ.get("CLAUDE_CODE_SESSION_ID") or os.environ.get("CLAUDECODE"):
        return "claude", False
    if has_own_transcript():
        return "claude", False
    if shutil.which(opencode_bin()):
        return "opencode", False
    return "claude", False


def resolve_source(args):
    """Return (harness, source label, usage or None) for the source this session should read."""
    if args.transcript:
        path = find_transcript(args.session, args.transcript)
        return "claude", str(path), last_usage(path)
    harness, strict = choose_harness(args)
    if harness == "opencode":
        try:
            session_id = opencode_session_id(args.session, accept_any=args.harness == "opencode")
            export = opencode_export(session_id)
        except SourceError:
            if strict:
                raise
            # auto found the binary but it has no session to serve: use Claude instead.
        else:
            return "opencode", f"opencode {session_id}", last_opencode_tokens(export)
    path = find_transcript(args.session, None)
    return "claude", str(path), last_usage(path)


def report(tokens, limit, threshold):
    percent = 100.0 * tokens / limit if limit else 0.0
    return {
        "tokens": tokens,
        "limit": limit,
        "threshold": threshold,
        "percent": round(percent, 1),
        "over": percent >= threshold,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="python3 -m tools.context_check",
        description="Report this session's context use, and trip at the hand-over threshold.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=int(os.environ.get("MU_CONTEXT_LIMIT", DEFAULT_LIMIT)),
        help=f"model context window in tokens (default {DEFAULT_LIMIT:,})",
    )
    parser.add_argument(
        "--threshold",
        type=float,
        default=float(os.environ.get("MU_CONTEXT_THRESHOLD", DEFAULT_THRESHOLD)),
        help=f"hand-over threshold in percent (default {DEFAULT_THRESHOLD:g})",
    )
    parser.add_argument(
        "--harness",
        choices=HARNESSES,
        default="auto",
        help="context source: auto, claude or opencode (default auto)",
    )
    parser.add_argument(
        "--session",
        help="Claude Code session id, or an OpenCode ses_… id",
    )
    parser.add_argument("--transcript", help="Claude Code transcript .jsonl path")
    parser.add_argument("--json", action="store_true", help="one JSON object on stdout")
    args = parser.parse_args(argv)

    try:
        harness, source, usage = resolve_source(args)
    except (OSError, ValueError, SourceError) as exc:
        print(f"context_check: {exc}", file=sys.stderr)
        return 1
    if usage is None:
        if harness == "opencode":
            print(f"context_check: no usage yet in {source}", file=sys.stderr)
        else:
            print(f"context_check: no usage block in {source}", file=sys.stderr)
        return 1

    tokens = opencode_context_tokens(usage) if harness == "opencode" else context_tokens(usage)
    result = report(tokens, args.limit, args.threshold)
    result["source"] = source
    result["harness"] = harness
    if harness == "claude":
        result["transcript"] = source
    if args.json:
        print(json.dumps(result))
    elif result["over"]:
        print(
            f"context: {result['tokens']:,} / {result['limit']:,} tokens "
            f"({result['percent']}%) - OVER {result['threshold']:g}%: hand over now ({source})"
        )
    else:
        print(
            f"context: {result['tokens']:,} / {result['limit']:,} tokens "
            f"({result['percent']}%) - under {result['threshold']:g}% ({source})"
        )
    return 2 if result["over"] else 0


if __name__ == "__main__":
    sys.exit(main())
