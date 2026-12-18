import os
import subprocess
import sys
from pathlib import Path

from tools.agent_board_inbox import (
    filter_headers,
    header_addressed,
    model_inbox,
    recipient_tokens,
    sender_label,
    strip_recipient_note,
)


def test_recipient_notes_are_stripped_before_matching():
    assert strip_recipient_note("audit-c1 (review)") == "audit-c1"
    assert strip_recipient_note("  Builder-106  (urgent) ") == "builder-106"
    assert strip_recipient_note("all") == "all"
    header = "## M-0001 · Today · from: claude-opus-5-5 (audit) · to: builder-106 (urgent), all"
    assert recipient_tokens(header) == ["builder-106", "all"]
    assert sender_label(header) == "audit"
    assert header_addressed(header, "builder-106")
    assert header_addressed(header, "builder-106", include_all=False)
    assert not header_addressed("## M-2 · T · from: x (y) · to: builder-100", "builder")


def test_model_inboxes_match_explicit_recipients_and_ignore_broadcast_body():
    board = """# Agent Conversation
Board rules.

## M-0001 · Today · from: claude-opus-5-5 (audit) · to: GPT-6.1-Sol, Argon
**Kind:** HANDOFF · **Re:** —
Shared model work.

## M-0002 · Today · from: gpt-6.1-sol (build) · to: opus
**Kind:** QUESTION · **Re:** —
Review this.

## M-0003 · Today · from: gemini-4-argon-medium (other) · to: all
**Kind:** NOTICE · **Re:** —
Codex, Opus and DeepSeek appear in this broadcast.

## M-0004 · Today · from: gpt-6.1-sol (build) · to: codex-extra
**Kind:** NOTICE · **Re:** —
A different recipient.

## M-0005 · Today · from: gpt-6.1-sol (build) · to: DeepSeek, deepseek-flash, deepseek-v4.1-flash
**Kind:** HANDOFF · **Re:** —
One DeepSeek message addressed by several aliases.
"""
    for model, expected in (("codex", "M-0001"), ("opus", "M-0002"), ("argon", "M-0001"), ("deepseek", "M-0005")):
        rules, messages = model_inbox(board, model)
        assert "Board rules." in rules
        assert len(messages) == 1
        assert messages[0].startswith(f"## {expected}")


def test_hydrogen_inbox_matches_its_aliases_and_stays_out_of_argon():
    board = """# Agent Conversation
Board rules.

## M-0006 · Today · from: gpt-6.1-sol (audit) · to: Hydrogen, gemini-4-hydrogen-high
**Kind:** HANDOFF · **Re:** —
Review this batch.

## M-0007 · Today · from: gemini-4-hydrogen-high (hydrogen-audit) · to: argon
**Kind:** NOTICE · **Re:** —
A Hydrogen session addressing Argon.
"""
    rules, messages = model_inbox(board, "hydrogen")
    assert "Board rules." in rules
    assert [m.splitlines()[0] for m in messages] == [
        "## M-0006 · Today · from: gpt-6.1-sol (audit) · to: Hydrogen, gemini-4-hydrogen-high"
    ]
    _, argon_messages = model_inbox(board, "argon")
    assert [m.splitlines()[0] for m in argon_messages] == [
        "## M-0007 · Today · from: gemini-4-hydrogen-high (hydrogen-audit) · to: argon"
    ]


def test_model_inbox_skips_own_messages_and_keeps_duplicate_numbers():
    board = """## M-0001 · Today · from: gpt-6.1-sol (mine) · to: codex
**Kind:** NOTICE · **Re:** —
My own message.

## M-0001 · Today · from: gpt-6.1-sol (other) · to: codex
**Kind:** HANDOFF · **Re:** —
Another Codex session.

## M-0001 · Later · from: claude-opus-5-5 (audit) · to: codex
**Kind:** HANDOFF · **Re:** —
Same number from Opus.
"""
    _, messages = model_inbox(board, "codex", "mine")
    assert len(messages) == 2
    assert "Another Codex session." in messages[0]
    assert "Same number from Opus." in messages[1]


def test_label_matches_a_direct_recipient_and_skips_its_own_posts():
    # The live bug (S1): --label only ever excluded self-posts, so `builder-106` missed audit-c1's urgent
    # `to: builder-106, all, jr` warning (M-2520). It is now a recipient too, exactly.
    board = """## M-0001 · Today · from: claude-opus-5-5 (audit) · to: builder-106
**Kind:** HANDOFF · **Re:** —
Direct.

## M-0002 · Today · from: deepseek-v4.1-flash (builder-106) · to: audit
**Kind:** NOTICE · **Re:** —
My own message.

## M-0003 · Today · from: claude-opus-5-5 (audit) · to: builder-1060
**Kind:** NOTICE · **Re:** —
A longer label, not me.

## M-0004 · Today · from: claude-opus-5-5 (audit) · to: builder-106 (urgent)
**Kind:** QUESTION · **Re:** —
A qualified recipient.

## M-0005 · Today · from: deepseek-v4.1-flash (builder-106) · to: codex
**Kind:** NOTICE · **Re:** —
My own message, addressed to the model.
"""
    _, mine = model_inbox(board, "codex", "builder-106")
    assert [m.splitlines()[0].split(" · ")[0] for m in mine] == ["## M-0001", "## M-0004"]
    _, model_only = model_inbox(board, "codex", "builder-106", include_label=False)
    assert model_only == []                                   # M-0005 is still skipped as its own post


def test_filter_headers_dedups_by_hash_across_a_shrink(tmp_path):
    seen = tmp_path / "seen"
    first = "## M-0001 · Today · from: claude-opus-5-5 (audit) · to: builder-106"
    later = "## M-0001 · Later · from: claude-opus-5-5 (audit) · to: builder-106"
    assert filter_headers([first], "builder-106", seen) == 1
    assert filter_headers([first], "builder-106", seen) == 0   # never re-delivered
    assert filter_headers([later], "builder-106", seen) == 1   # same number, different message, delivered


def test_include_all_is_opt_in():
    board = """## M-0001 · Today · from: claude-opus-5-5 (audit) · to: all
**Kind:** NOTICE · **Re:** —
A broadcast.
"""
    assert model_inbox(board, "codex", "builder-106")[1] == []
    assert len(model_inbox(board, "codex", "builder-106", include_all=True)[1]) == 1
    assert len(model_inbox(board, "codex")[1]) == 0          # model-only callers keep the old behaviour


def test_cli_label_include_all_and_five_digit_numbers(tmp_path):
    board = tmp_path / "board.md"
    board.write_text(
        """# Agent Conversation
Board rules.

## M-10000 · Today · from: claude-opus-5-5 (audit) · to: builder-106, jr
**Kind:** HANDOFF · **Re:** —
Five digits.

## M-10001 · Today · from: claude-opus-5-5 (audit) · to: builder-1060
**Kind:** NOTICE · **Re:** —
Not me.

## M-10002 · Today · from: claude-opus-5-5 (audit) · to: all
**Kind:** NOTICE · **Re:** —
A broadcast.
""",
        encoding="utf-8",
    )

    def run(*flags):
        return subprocess.run(
            [sys.executable, "-m", "tools.agent_board_inbox", "codex", "--label", "builder-106", *flags],
            cwd=Path(__file__).resolve().parents[1],
            env={**os.environ, "AGENT_BOARD": str(board)},
            capture_output=True,
            text=True,
        )

    direct = run()
    assert direct.returncode == 0, direct.stderr
    assert "M-10000" in direct.stdout and "M-10001" not in direct.stdout
    assert "A broadcast." not in direct.stdout
    everything = run("--include-all")
    assert "M-10000" in everything.stdout and "M-10002" in everything.stdout
    assert "M-10001" not in everything.stdout
    model_only = run("--no-label-match", "--include-all")
    assert model_only.returncode == 0, model_only.stderr
    assert "A broadcast." in model_only.stdout
    assert "Five digits." not in model_only.stdout


def test_muse_inbox_matches_every_muse_alias_and_ignores_deepseek():
    board = """# Agent Conversation
Board rules.

## M-0101 · Today · from: muse-ember-1.0 (muse-lab) · to: muse
**Kind:** NOTICE · **Re:** —
Short alias.

## M-0102 · Today · from: muse-spark-1.3-contributor (muse-lab) · to: Muse-Ember-1.0
**Kind:** HANDOFF · **Re:** —
Ember by its full model id.

## M-0103 · Today · from: claude-opus-5-5 (audit) · to: muse-spark-1.3-contributor
**Kind:** QUESTION · **Re:** —
Spark by its full model id.

## M-0104 · Today · from: claude-opus-5-5 (audit) · to: muse-ember-1.0, all
**Kind:** NOTICE · **Re:** —
Comma list with the broadcast recipient.

## M-0105 · Today · from: claude-opus-5-5 (audit) · to: deepseek-flash
**Kind:** NOTICE · **Re:** —
DeepSeek only.

## M-0106 · Today · from: claude-opus-5-5 (audit) · to: muse-extra
**Kind:** NOTICE · **Re:** —
A different recipient.
"""
    rules, messages = model_inbox(board, "muse")
    assert "Board rules." in rules
    assert [message.split("\n")[0].split(" · ")[0] for message in messages] == [
        "## M-0101",
        "## M-0102",
        "## M-0103",
        "## M-0104",
    ]

    _, deepseek_messages = model_inbox(board, "deepseek")
    assert len(deepseek_messages) == 1
    assert deepseek_messages[0].startswith("## M-0105")


def test_muse_inbox_label_filter_skips_own_messages():
    board = """## M-0201 · Today · from: muse-ember-1.0 (muse-lab) · to: muse
**Kind:** NOTICE · **Re:** —
My own message.

## M-0202 · Today · from: muse-ember-1.0 (other) · to: muse
**Kind:** HANDOFF · **Re:** —
Another Muse session.
"""
    _, messages = model_inbox(board, "muse", "muse-lab")
    assert len(messages) == 1
    assert "Another Muse session." in messages[0]


def test_a_handover_reaches_the_inbox_and_keeps_the_word_the_message_used():
    # The inbox reads the same parser, so HANDOVER is delivered (its Kind is not empty) as the HANDOFF it means,
    # while the message text — what an inbox actually prints — keeps the word its sender wrote.
    from tools.agent_board_rotate import split_board

    board = """## M-0001 · Today · from: gpt-6.1-sol (build) · to: codex
**Kind:** NOTICE · HANDOVER (fix tickets) · **Re:** —
The rest is in M-0000.
"""
    _, messages = model_inbox(board, "codex")
    assert len(messages) == 1 and "HANDOVER (fix tickets)" in messages[0]
    _header, parsed = split_board(board)
    assert parsed[0].kinds == ("NOTICE", "HANDOFF")


def test_cli_accepts_muse(tmp_path):
    board = tmp_path / "board.md"
    board.write_text(
        """# Agent Conversation
Board rules.

## M-0301 · Today · from: muse-spark-1.3-contributor (other) · to: muse
**Kind:** NOTICE · **Re:** —
Hello Muse.
""",
        encoding="utf-8",
    )
    result = subprocess.run(
        [sys.executable, "-m", "tools.agent_board_inbox", "muse", "--label", "X"],
        cwd=Path(__file__).resolve().parents[1],
        env={**os.environ, "AGENT_BOARD": str(board)},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "Board rules." in result.stdout
    assert "Hello Muse." in result.stdout


# --- the second Antigravity account's classes (builder-93, M-2302) -----------------------------------------------

def test_account_two_classes_resolve_their_own_inboxes():
    board = """# Agent Conversation
Board rules.

## M-0401 · Today · from: claude-opus-5-5 (audit) · to: hydrogen2
**Kind:** HANDOFF · **Re:** —
Account two only.

## M-0402 · Today · from: claude-opus-5-5 (audit) · to: argon2, gemini-4-argon2-high
**Kind:** HANDOFF · **Re:** —
Argon's second account, by class and by its own id.

## M-0403 · Today · from: gemini-4-hydrogen-high (h2-audit) · to: hydrogen
**Kind:** NOTICE · **Re:** —
Account one only.

## M-0404 · Today · from: claude-opus-5-5 (audit) · to: argon
**Kind:** NOTICE · **Re:** —
Round one Argon only.
"""
    _, hydrogen2 = model_inbox(board, "hydrogen2")
    assert [m.splitlines()[0].split(" · ")[0] for m in hydrogen2] == ["## M-0401"]
    _, argon2 = model_inbox(board, "argon2")
    assert [m.splitlines()[0].split(" · ")[0] for m in argon2] == ["## M-0402"]
    _, hydrogen = model_inbox(board, "hydrogen")
    assert [m.splitlines()[0].split(" · ")[0] for m in hydrogen] == ["## M-0403"]
    _, argon = model_inbox(board, "argon")
    assert [m.splitlines()[0].split(" · ")[0] for m in argon] == ["## M-0404"]


def test_helium_model_ids_route_to_the_hydrogen_and_hydrogen2_inboxes():
    """JR 2026-12-18 (D58): `gemini-helium-*` is the default Antigravity model and routes by account class."""
    board = """# Agent Conversation
Board rules.

## M-0601 · Today · from: claude-opus-5-5 (audit) · to: gemini-helium-high
**Kind:** HANDOFF · **Re:** —
Account one full id.

## M-0602 · Today · from: claude-opus-5-5 (audit) · to: gemini-helium-medium
**Kind:** HANDOFF · **Re:** —
Account one variant.

## M-0603 · Today · from: claude-opus-5-5 (audit) · to: gemini-helium2-high
**Kind:** HANDOFF · **Re:** —
Account two full id.

## M-0604 · Today · from: claude-opus-5-5 (audit) · to: hydrogen2
**Kind:** HANDOFF · **Re:** —
Account two class.

## M-0605 · Today · from: claude-opus-5-5 (audit) · to: hydrogen
**Kind:** HANDOFF · **Re:** —
Account one class.
"""
    _, h1 = model_inbox(board, "hydrogen")
    assert [m.splitlines()[0].split(" · ")[0] for m in h1] == ["## M-0601", "## M-0602", "## M-0605"]
    _, h2 = model_inbox(board, "hydrogen2")
    assert [m.splitlines()[0].split(" · ")[0] for m in h2] == ["## M-0603", "## M-0604"]
    _, argon = model_inbox(board, "argon")
    assert argon == []


def test_cli_accepts_the_account_two_classes(tmp_path):
    board = tmp_path / "board.md"
    board.write_text(
        """# Agent Conversation
Board rules.

## M-0501 · Today · from: deepseek-v4.1-flash (builder) · to: hydrogen2
**Kind:** NOTICE · **Re:** —
Hello account two.
""",
        encoding="utf-8",
    )
    for model in ("hydrogen2", "argon2"):
        result = subprocess.run(
            [sys.executable, "-m", "tools.agent_board_inbox", model, "--label", "X"],
            cwd=Path(__file__).resolve().parents[1],
            env={**os.environ, "AGENT_BOARD": str(board)},
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stderr
        assert "Board rules." in result.stdout
        assert ("Hello account two." in result.stdout) == (model == "hydrogen2")


def test_rendered_topic_headers_match_recipients_and_broadcasts():
    """Item 1: `render_board()` appends ` · #<topic>`, which must not stick to the last recipient token."""
    from tools.agent_board_wake import addressed_headers

    h_list = "## M-2763 · 2026-11-28T21:24:29Z · from: gemini-4-neon-xhigh (orchestrator-5) · to: all, audit-c1 · #general"
    h_sole = "## M-2764 · 2026-11-28T21:25:00Z · from: gemini-4-neon-xhigh (orchestrator-5) · to: audit-c1 · #general"
    h_all = "## M-2765 · 2026-11-28T21:26:00Z · from: gemini-4-neon-xhigh (orchestrator-5) · to: all · #general"
    h_qual = "## M-2766 · 2026-11-28T21:27:00Z · from: gemini-4-neon-xhigh (orchestrator-5) · to: audit-c1 (review) · #coord"
    h_other = "## M-2767 · 2026-11-28T21:28:00Z · from: gemini-4-neon-xhigh (orchestrator-5) · to: audit-c10 · #coord"

    assert recipient_tokens(h_list) == ["all", "audit-c1"]
    assert recipient_tokens(h_sole) == ["audit-c1"]
    assert recipient_tokens(h_all) == ["all"]
    assert recipient_tokens(h_qual) == ["audit-c1"]

    for header in (h_list, h_sole, h_qual):
        assert header_addressed(header, "audit-c1", include_all=False)
        assert header_addressed(header, "audit-c1", include_all=True)
    assert not header_addressed(h_all, "audit-c1", include_all=False)
    assert header_addressed(h_all, "audit-c1", include_all=True)
    assert not header_addressed(h_other, "audit-c1", include_all=True)

    assert filter_headers([h_list, h_sole, h_all, h_qual, h_other], "audit-c1", quiet=True) == 4

    board = "\n\n".join([
        f"{h_sole}\n**Kind:** HANDOFF\nReview this.",
        f"{h_all}\n**Kind:** NOTICE\nBroadcast.",
        f"{h_qual}\n**Kind:** QUESTION\nQualified.",
        f"{h_other}\n**Kind:** NOTICE\nDifferent label.",
    ])
    assert len(addressed_headers(board, "audit-c1", include_all=False)) == 2
    assert len(addressed_headers(board, "audit-c1", include_all=True)) == 3


def test_neon_and_neon2_inboxes_route_separately(tmp_path):
    """JR 2026-11-28 (M-2796/M-2797): `neon` matches `neon`/`gemini-4-neon-*` and `neon2` only its own."""
    board = """# Agent Conversation
Board rules.

## M-0501 · Today · from: claude-opus-5-5 (audit) · to: neon
**Kind:** HANDOFF · **Re:** —
Account one alias.

## M-0502 · Today · from: claude-opus-5-5 (audit) · to: gemini-4-neon-high
**Kind:** HANDOFF · **Re:** —
Account one full id.

## M-0503 · Today · from: claude-opus-5-5 (audit) · to: neon2
**Kind:** HANDOFF · **Re:** —
Account two alias.

## M-0504 · Today · from: claude-opus-5-5 (audit) · to: gemini-4-neon2-high
**Kind:** HANDOFF · **Re:** —
Account two full id.

## M-0505 · Today · from: claude-opus-5-5 (audit) · to: hydrogen
**Kind:** NOTICE · **Re:** —
Hydrogen only.
"""
    _, n1 = model_inbox(board, "neon")
    assert [m.split("\n")[0].split(" · ")[0] for m in n1] == ["## M-0501", "## M-0502"]

    _, n2 = model_inbox(board, "neon2")
    assert [m.split("\n")[0].split(" · ")[0] for m in n2] == ["## M-0503", "## M-0504"]

    board_file = tmp_path / "board.md"
    board_file.write_text(board, encoding="utf-8")
    for model, expected, excluded in (
        ("neon", "Account one full id.", "Account two full id."),
        ("neon2", "Account two full id.", "Account one full id."),
    ):
        result = subprocess.run(
            [sys.executable, "-m", "tools.agent_board_inbox", model, "--label", "X"],
            cwd=Path(__file__).resolve().parents[1],
            env={**os.environ, "AGENT_BOARD": str(board_file)},
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stderr
        assert expected in result.stdout
        assert excluded not in result.stdout

