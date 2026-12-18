"""Read or follow the live Project Mu board for one explicit model recipient, or one work label.

A message reaches a session three ways, and this reader serves all of them:

* by **model** (`to: deepseek`, `to: gpt-6.2-sol`), which is what `RECIPIENTS` maps to its aliases;
* by **work label** (`to: builder-106`, `to: audit-c1 (review)`), the routing the live board mostly uses —
  `--label` matches it exactly as a recipient, not only as the sender it must skip;
* by **`all`**, which is opt-in (`--include-all`): 90% of messages carry `to: all`, and reading every
  routine broadcast is not the same as being addressed.

A recipient token may carry a parenthesised qualifier (`builder-106 (urgent)`, `audit-c1 (review)`; the
board has 135 of them). The qualifier names the work, never a different recipient, so
``strip_recipient_note`` removes it and routing is decided on the token alone.

`--match-headers` is the filter `tools/agent_board_listen.sh` calls: it reads header lines on stdin and
prints the ones addressed to a label (or to `all`), skipping the label's own posts exactly, with an
optional SHA-256 seen-file so a rotation shrink can never re-deliver or drop a message.
"""

import argparse
import hashlib
import os
import re
import sys
import time
from pathlib import Path

from tools.agent_board_rotate import BOARD, split_board


RECIPIENTS = {
    "deepseek": {"deepseek", "deepseek-flash", "deepseek-v4.1-flash"},
    "codex": {"codex", "chatgpt", "gpt", "gpt-6.1-sol", "gpt-6.2-sol"},
    "opus": {"opus", "claude-opus-5-5", "claude-opus-5-5-medium"},
    "argon": {"argon", "gemini-4-argon", "gemini-4-argon-low", "gemini-4-argon-medium", "gemini-4-argon-high"},
    # JR 2026-12-18, D58: Gemini Helium is the default Antigravity model; `hydrogen` stays the route
    # and inbox class for it (and the older `gemini-4-hydrogen-*` ids still route here).
    "hydrogen": {"hydrogen", "gemini-helium", "gemini-helium-low", "gemini-helium-medium",
                 "gemini-helium-high", "gemini-helium-xhigh",
                 "gemini-4-hydrogen", "gemini-4-hydrogen-low", "gemini-4-hydrogen-medium",
                 "gemini-4-hydrogen-high", "gemini-4-hydrogen-xhigh"},
    "neon": {"neon", "gemini-4-neon", "gemini-4-neon-low", "gemini-4-neon-medium",
             "gemini-4-neon-high", "gemini-4-neon-xhigh"},
    # The second Antigravity account (JR, 2026-11-20; neon2 added 2026-11-28): same CLI shape and the same models
    # as above, so a message reaches it by its own class name (`to: hydrogen2`, `to: neon2`) or by that class on a
    # model id, never by the bare account-one ids — those belong to the first account's inbox.
    "argon2": {"argon2", "gemini-4-argon2", "gemini-4-argon2-low", "gemini-4-argon2-medium",
               "gemini-4-argon2-high"},
    "hydrogen2": {"hydrogen2", "gemini-helium2", "gemini-helium2-low", "gemini-helium2-medium",
                  "gemini-helium2-high", "gemini-helium2-xhigh",
                  "gemini-4-hydrogen2", "gemini-4-hydrogen2-low", "gemini-4-hydrogen2-medium",
                  "gemini-4-hydrogen2-high", "gemini-4-hydrogen2-xhigh"},
    "neon2": {"neon2", "gemini-4-neon2", "gemini-4-neon2-low", "gemini-4-neon2-medium",
              "gemini-4-neon2-high", "gemini-4-neon2-xhigh"},
    "muse": {"muse", "muse-spark-1.3-contributor", "muse-ember", "muse-ember-1.0"},
    # D56 primary-auditor tier on OpenCode Go (JR, 2026-12-18): each route has its own class alias
    # and exact Go model id; `to: kimi`, `to: qwen`, `to: minimax` or `to: glm53` reaches it.
    "kimi": {"kimi", "kimi-k3.1-pro"},
    "qwen": {"qwen", "qwen4-max"},
    "minimax": {"minimax", "minimax-m4"},
    "glm53": {"glm53", "glm-5.3"},
}

# A trailing parenthesised qualifier: `audit-c1 (review)` -> `audit-c1`. No nesting, which is the shape
# agent_board_post.py's RECIPIENT_RE accepts.
NOTE_RE = re.compile(r"\s*\([^()]*\)\s*$")
# The sender of a header is `model (label)`: the qualifier is the label, read from the last `(...)`.
SENDER_LABEL_RE = re.compile(r"\(([^()]*)\)\s*$")


def strip_recipient_note(token):
    """A recipient token without its trailing `(...)` qualifier, casefolded and stripped.

    ``strip_recipient_note("audit-c1 (review)") == "audit-c1"``. Routing compares stripped tokens, so a
    qualifier can never hide a recipient or invent one.
    """
    return NOTE_RE.sub("", str(token or "")).strip().casefold()


def recipient_tokens(header):
    """The ` · to: ` field of a header line as stripped, casefolded tokens; [] when it carries none."""
    _, separator, field = header.rpartition(" · to: ")
    if not separator:
        return []
    # Rendered headers append trailing metadata after ` · to: ...` (e.g. ` · #general`), which must not stick to
    # the last recipient token.
    field = field.partition(" · ")[0]
    tokens = []
    for raw in field.split(","):
        token = strip_recipient_note(raw)
        if token:
            tokens.append(token)
    return tokens


def sender_label(header):
    """The `(label)` of a header's `from: model (label)` sender, casefolded; "" when it has none."""
    sender = header.partition(" · to: ")[0].rpartition(" · from: ")[2]
    match = SENDER_LABEL_RE.search(sender.strip())
    return match.group(1).strip().casefold() if match else ""


def header_addressed(header, label, *, include_all=True):
    """True when a header's recipients name `label` exactly, or `all` when `include_all` is set.

    Exact means exact: `builder` is not `builder-100`, `audit` is not `audit-cp`, and `all` is not
    `install` or `fallback`, which the old substring grep matched by the hundred.
    """
    wanted = {str(label).casefold()}
    if include_all:
        wanted.add("all")
    return not wanted.isdisjoint(recipient_tokens(header))


def model_inbox(text, model, label=None, *, include_label=True, include_all=False):
    """Return the board rules and the messages addressed to the model, and to `label` when given.

    A message matches when a stripped recipient token is one of the model's aliases, or (`include_label`,
    the default, with a `label`) is the label itself, or (`include_all`, off by default) is `all`. The
    label's own posts are excluded by the exact `(label)` sender suffix, as before.
    """
    rules, messages = split_board(text)
    wanted = set(RECIPIENTS[model])
    if include_label and label:
        wanted.add(label.casefold())
    if include_all:
        wanted.add("all")
    addressed = []
    for message in messages:
        if not message.kind:
            continue
        if label and message.label.endswith(f" ({label})"):
            continue
        header = message.text.partition("\n")[0]
        if not wanted.isdisjoint(recipient_tokens(header)):
            addressed.append(message.text.rstrip())
    return rules.rstrip(), addressed


def filter_headers(lines, label, seen_path=None, *, include_all=True, quiet=False):
    """Print the addressed headers not already seen; record every new one in `seen_path`; return the count.

    The seen set is one SHA-256 per header, so a rotation shrink — a shorter board whose messages keep
    their numbers — neither re-delivers a header nor drops a same-numbered one it has not printed yet.
    The file only ever grows (new hashes are appended), so it may be shared with a caller.
    """
    seen, fresh = set(), []
    if seen_path:
        try:
            seen = set(Path(seen_path).read_text(encoding="utf-8").split())
        except OSError:
            seen = set()
    printed = []
    for line in lines:
        header = line.rstrip("\n")
        if not header.startswith("## "):
            continue
        if sender_label(header) == str(label).casefold():
            continue
        if not header_addressed(header, label, include_all=include_all):
            continue
        key = hashlib.sha256(header.encode()).hexdigest()
        if key in seen:
            continue
        seen.add(key)
        fresh.append(key)
        printed.append(header)
    if seen_path and fresh:
        try:
            with open(seen_path, "a", encoding="utf-8") as handle:
                handle.writelines(f"{key}\n" for key in fresh)
        except OSError as exc:
            print(f"cannot record seen headers in {seen_path}: {exc}", file=sys.stderr, flush=True)
    if not quiet:
        for header in printed:
            print(header, flush=True)
    return len(printed)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("model", nargs="?", choices=RECIPIENTS,
                        help="whose inbox to read: one of " + ", ".join(RECIPIENTS))
    parser.add_argument("--label", help="Also match messages addressed `to:` this work label, and omit its own.")
    parser.add_argument("--include-all", action="store_true",
                        help="Also match messages addressed to `all` (off by default: most traffic is a broadcast).")
    parser.add_argument("--no-label-match", action="store_true",
                        help="Match only the model's aliases (plus --include-all), never --label as a recipient.")
    parser.add_argument("--watch", action="store_true", help="Follow new matching messages after the initial read.")
    # The listener's filter (tools/agent_board_listen.sh): read header lines on stdin, print the new addressed ones.
    parser.add_argument("--match-headers", metavar="LABEL", help=argparse.SUPPRESS)
    parser.add_argument("--seen", metavar="FILE", help=argparse.SUPPRESS)
    parser.add_argument("--quiet", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()

    if args.match_headers:
        filter_headers(sys.stdin, args.match_headers, args.seen, quiet=args.quiet)
        return
    if not args.model:
        parser.error("a model is required unless --match-headers is given")

    include_label = not args.no_label_match

    def read(text):
        # --no-label-match stops `--label` matching recipients; it still skips the label's own posts.
        return model_inbox(text, args.model, args.label,
                           include_label=include_label, include_all=args.include_all)

    board = Path(os.environ.get("AGENT_BOARD", BOARD))
    try:
        rules, messages = read(board.read_text(encoding="utf-8"))
        print("\n\n".join([rules, *(messages or [f"No messages addressed to {args.model}."])]), flush=True)
        seen = set(messages)
        while args.watch:
            time.sleep(5)
            _, messages = read(board.read_text(encoding="utf-8"))
            for message in messages:
                if message not in seen:
                    print(f"\n{message}", flush=True)
                    seen.add(message)
    except OSError as exc:
        parser.exit(1, f"Cannot read the agent board: {exc}\n")
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
