"""
tests/test_u_channel.py: the U-channel tool (docs/reference/U_CHANNEL.md) — label and suffix rules,
membership by registry entry plus handshake, recipient guards, unread inbox and twin visibility, the
public-wording scanner and the pointer default. `MU_U_DRY_RUN=1` keeps every case off the plane and
`MU_U_CHANNEL_DIR` points at a temp directory, so the real registry is never touched.
"""
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from tools import u_channel


class UChannelCase(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.env = mock.patch.dict(os.environ, {u_channel.DIR_ENV: str(self.dir), "MU_U_DRY_RUN": "1"})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.addCleanup(self.tmp.cleanup)
        self.run_cli("init")

    def run_cli(self, *argv):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                code = u_channel.main(list(argv))
            except SystemExit as exc:  # argparse
                code = exc.code
        return code, out.getvalue(), err.getvalue()

    def assert_refused(self, *argv, needle=""):
        code, out, err = self.run_cli(*argv)
        self.assertEqual(code, 2, out + err)
        if needle:
            self.assertIn(needle, err)
        return err

    def join_pair(self, parent="pair-a", peer="pair-b"):
        self.run_cli("join", f"{parent}-u", "--by", "jr")
        self.run_cli("join", f"{peer}-u", "--by", f"{parent}-u")
        return f"{parent}-u", f"{peer}-u"

    # ------------------------------------------------------------------ names

    def test_label_must_end_in_suffix(self):
        self.assert_refused("register", "plain-label", needle="does not carry the channel suffix")

    def test_jr_is_built_in(self):
        code, out, _ = self.run_cli("status")
        self.assertEqual(code, 0)
        self.assertIn("joined (jr)", out)

    def test_unknown_label_names_the_fix(self):
        self.assert_refused("post", "ghost-u", "--body", "x", needle="register ghost-u")

    # ------------------------------------------------------------------ membership

    def test_pending_cannot_post(self):
        self.run_cli("join", "pair-a-u")
        self.assert_refused("post", "pair-a-u", "--body", "x", needle="pending, not joined")

    def test_pending_sender_is_blocked_too(self):
        self.run_cli("join", "pair-a-u")
        self.assert_refused("post", "pair-a", "--body", "x", needle="pending, not joined")

    def test_registered_peer_receives_before_it_joins(self):
        a, _ = self.join_pair()
        self.run_cli("register", "pair-z-u")
        code, _, err = self.run_cli("post", a, "--to", "pair-z", "--body", "handshake first")
        self.assertEqual(code, 0, err)
        code, out, _ = self.run_cli("inbox", "pair-z", "--full")
        self.assertIn("handshake first", out)

    def test_joined_member_can_post(self):
        self.join_pair()
        code, out, _ = self.run_cli("post", "pair-a-u", "--body", "hello")
        self.assertEqual(code, 0)
        self.assertIn("stored", out)

    def test_no_self_approval(self):
        self.run_cli("join", "pair-a-u")
        self.assert_refused("join", "pair-a-u", "--by", "pair-a-u", needle="does not approve itself")

    def test_peer_approves_its_own_pair(self):
        self.run_cli("join", "pair-a-u")           # pending
        code, _, err = self.run_cli("join", "pair-a-u", "--by", "pair-a")
        self.assertEqual(code, 0, err)
        self.assertEqual(u_channel.load_registry(self.dir)["members"]["pair-a-u"]["status"], "joined")

    def test_peer_approves_after_jr_approves_the_first(self):
        self.join_pair()
        code, _, err = self.run_cli("join", "pair-c-u", "--by", "pair-b-u")
        self.assertEqual(code, 0, err)
        self.assertEqual(u_channel.load_registry(self.dir)["members"]["pair-c-u"]["status"], "joined")

    def test_non_peer_non_member_cannot_approve(self):
        self.run_cli("join", "pair-a-u")
        self.assert_refused("join", "pair-a-u", "--by", "pair-z-u", needle="neither the peer")

    def test_leave_blocks_posting_and_keeps_history(self):
        a, _ = self.join_pair()
        self.run_cli("post", a, "--body", "kept")
        self.run_cli("leave", a, "--quiet")
        self.assert_refused("post", a, "--body", "x", needle="not joined")
        code, out, _ = self.run_cli("inbox", "pair-a", "--all", "--full")
        self.assertIn("kept", out)

    def test_handshake_is_recorded(self):
        self.run_cli("join", "pair-a-u", "--by", "jr", "--note", "because")
        entry = u_channel.load_registry(self.dir)["members"]["pair-a-u"]
        self.assertEqual(entry["handshake"]["via"], "jr")
        self.assertEqual(entry["handshake"]["note"], "because")

    # ------------------------------------------------------------------ routing

    def test_non_registered_recipient_refused(self):
        a, _ = self.join_pair()
        self.assert_refused("post", a, "--to", "ghost-u", "--body", "x", needle="not in the registry")

    def test_default_recipient_is_the_peer(self):
        a, _ = self.join_pair()
        self.run_cli("post", a, "--body", "to peer")
        record = u_channel._merge_records(u_channel.read_records(self.dir))[-1]
        self.assertEqual(record["to"], ["pair-a"])

    def test_sender_cannot_be_recipient(self):
        a, _ = self.join_pair()
        self.assert_refused("post", a, "--to", f"{a},jr", "--body", "x", needle="also a recipient")

    def test_all_expands_to_members_and_jr(self):
        a, b = self.join_pair()
        self.run_cli("post", a, "--to", "all", "--body", "everyone")
        record = u_channel._merge_records(u_channel.read_records(self.dir))[-1]
        self.assertEqual(sorted(record["to"]), sorted([b, "jr"]))

    def test_pointer_defaults_to_first_line_and_truncates(self):
        a, _ = self.join_pair()
        long_line = "x" * (u_channel.POINTER_MAX + 50)
        self.run_cli("post", a, "--body", long_line)
        record = u_channel._merge_records(u_channel.read_records(self.dir))[-1]
        self.assertLessEqual(len(record["pointer"]), u_channel.POINTER_MAX)
        self.assertTrue(record["pointer"].endswith("…"))

    def test_body_reads_a_file(self):
        a, _ = self.join_pair()
        path = self.dir / "body.md"
        path.write_text("from a file", encoding="utf-8")
        code, _, err = self.run_cli("post", a, "--body", str(path))
        self.assertEqual(code, 0, err)
        self.assertIn("from a file", u_channel.read_body(self.dir, "U-0003"))

    def test_reply_to_must_exist(self):
        a, _ = self.join_pair()
        self.assert_refused("post", a, "--reply-to", "U-9999", "--body", "x", needle="to reply to")

    # ------------------------------------------------------------------ unread inbox

    def test_inbox_is_unread_only_and_the_peer_twin_sees_it(self):
        a, b = self.join_pair()
        self.run_cli("post", a, "--body", "one and only", "--to", b)
        code, out, _ = self.run_cli("inbox", "pair-b", "--full")
        self.assertIn("one and only", out)
        code, out, _ = self.run_cli("inbox", "pair-b")
        self.assertIn("nothing unread", out)

    def test_sibling_session_does_not_see_the_dm(self):
        a, b = self.join_pair("pair-a", "pair-z")
        self.run_cli("inbox", b, "--all")  # drain the handshake record
        self.run_cli("post", a, "--body", "private")
        code, out, _ = self.run_cli("inbox", b)
        self.assertIn("nothing unread", out)

    # ------------------------------------------------------------------ sanitization

    def test_scanner_finds_public_wording(self):
        hits = dict(u_channel.scan_terms("bust and hip line"))
        self.assertIn("bust", hits)
        self.assertIn("chest", hits["bust"])

    def test_post_warns_but_passes(self):
        a, _ = self.join_pair()
        code, out, _ = self.run_cli("post", a, "--body", "bust set", "--pointer", "bust set")
        self.assertEqual(code, 0)
        self.assertIn("public wording warning", out)

    def test_public_notice_strict_refuses(self):
        a, _ = self.join_pair()
        self.assert_refused("public-notice", a, "--summary", "bust and panties", "--strict", "--dry-run",
                            needle="carries channel wording")

    def test_public_notice_clean_text_passes(self):
        a, _ = self.join_pair()
        code, out, _ = self.run_cli("public-notice", a, "--summary", "chest and hip proportions",
                                    "--strict", "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("chest and hip proportions", out)


if __name__ == "__main__":
    unittest.main()
