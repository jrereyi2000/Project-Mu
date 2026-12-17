"""Unit tests for headshots/rookie_headshots.py."""

import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

import headshots.rookie_headshots as rh


def _png_bytes(size=(1200, 896), color=(255, 0, 0, 255)) -> bytes:
    img = Image.new("RGBA", size, color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class TestRookieHeadshots(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.static_dir = os.path.join(self.tmp, "static", "players")
        self.backup_dir = os.path.join(self.tmp, "backup")
        self.dds_dir = os.path.join(self.tmp, "dds")
        os.makedirs(self.static_dir, exist_ok=True)
        os.makedirs(self.backup_dir, exist_ok=True)

    def test_get_rookies_needing_headshots(self):
        mock_rows = [
            (101, "Rookie One", "Rams", "QB", "6'2\"", 215, 22, 1, 1001),
            (102, "Rookie Two", "Panthers", "WR", "6'0\"", 195, 21, 2, 1002),
        ]
        # Simulate Rookie One already has a headshot file
        open(os.path.join(self.static_dir, "101.webp"), "w").close()

        mock_cur = mock.MagicMock()
        mock_cur.fetchall.return_value = mock_rows
        mock_cur.__enter__.return_value = mock_cur

        mock_conn = mock.MagicMock()
        mock_conn.cursor.return_value = mock_cur
        mock_conn.__enter__.return_value = mock_conn

        with mock.patch("psycopg.connect", return_value=mock_conn):
            needing, total = rh.get_rookies_needing_headshots(
                season=2036,
                drafted_only=False,
                static_dir=self.static_dir,
            )

        self.assertEqual(total, 2)
        self.assertEqual(len(needing), 1)
        self.assertEqual(needing[0]["id"], 102)
        self.assertEqual(needing[0]["full_name"], "Rookie Two")

    def test_generate_player_headshot_existing_file_skipped(self):
        target = os.path.join(self.static_dir, "101.webp")
        open(target, "w").close()

        player = {
            "id": 101,
            "full_name": "Rookie One",
            "team": "Rams",
            "position": "QB",
            "height": "6'2\"",
            "weight": 215,
            "age": 22,
        }
        res = rh.generate_player_headshot(
            player=player,
            static_dir=self.static_dir,
            backup_dir=self.backup_dir,
        )
        self.assertEqual(res, target)

    def test_generate_player_headshot_local_generator_success(self):
        fake_img = Image.new("RGBA", (1200, 896), (255, 0, 0, 255))
        mock_rembg_session = mock.MagicMock()
        with mock.patch(
            "headshots.rookie_headshots.generate_headshot_bytes",
            return_value=_png_bytes(),
        ) as mock_generate, \
                mock.patch("headshots.rookie_headshots.get_thread_rembg_session", return_value=mock_rembg_session), \
                mock.patch("rembg.remove", return_value=fake_img), \
                mock.patch.dict(os.environ, {"MADDEN_PORTRAITS_DIR": self.dds_dir}):
            player = {
                "id": 105,
                "full_name": "Test Player",
                "team": "Vikings",
                "position": "WR",
                "height": "6'3\"",
                "weight": 205,
                "age": 23,
            }
            out = rh.generate_player_headshot(
                player=player,
                static_dir=self.static_dir,
                backup_dir=self.backup_dir,
                ref_image_bytes=b"ref-bytes",
            )

        mock_generate.assert_called_once()
        call_kwargs = mock_generate.call_args.kwargs
        self.assertIn("Vikings", call_kwargs["prompt"])
        self.assertEqual(call_kwargs["ref_image"], b"ref-bytes")
        self.assertIsNone(call_kwargs["backend"])

        self.assertTrue(os.path.exists(out))
        saved_im = Image.open(out)
        self.assertEqual(saved_im.size, (700, 508))
        self.assertEqual(saved_im.format, "WEBP")

        backup_out = os.path.join(self.backup_dir, "105.webp")
        self.assertTrue(os.path.exists(backup_out))

        dds_out = os.path.join(self.dds_dir, "105.dds")
        self.assertTrue(os.path.exists(dds_out))
        with open(dds_out, "rb") as f:
            self.assertEqual(f.read(4), b"DDS ")

    def test_missing_local_backend_raises_clear_error(self):
        player = {
            "id": 106,
            "full_name": "No Backend",
            "team": "Rams",
            "position": "QB",
            "height": "6'2\"",
            "weight": 215,
            "age": 22,
        }
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(RuntimeError) as ctx:
                rh.generate_player_headshot(
                    player=player,
                    static_dir=self.static_dir,
                    backup_dir=self.backup_dir,
                    max_retries=1,
                    backend="does-not-exist",
                )
        msg = str(ctx.exception)
        self.assertIn("Local headshot backend 'does-not-exist'", msg)
        self.assertIn("No paid API fallback", msg)
        self.assertFalse(os.path.exists(os.path.join(self.static_dir, "106.webp")))

    def test_max_retries_is_honoured_with_backoff(self):
        fake_img = Image.new("RGBA", (1200, 896), (255, 0, 0, 255))
        mock_rembg_session = mock.MagicMock()
        player = {
            "id": 108,
            "full_name": "Retry Player",
            "team": "Rams",
            "position": "QB",
            "height": "6'2\"",
            "weight": 215,
            "age": 22,
        }
        with mock.patch(
            "headshots.rookie_headshots.generate_headshot_bytes",
            side_effect=[RuntimeError("transient"), _png_bytes()],
        ) as mock_generate, \
                mock.patch("headshots.rookie_headshots.time.sleep") as mock_sleep, \
                mock.patch("headshots.rookie_headshots.get_thread_rembg_session", return_value=mock_rembg_session), \
                mock.patch("rembg.remove", return_value=fake_img), \
                mock.patch.dict(os.environ, {"MADDEN_PORTRAITS_DIR": self.dds_dir}):
            out = rh.generate_player_headshot(
                player=player,
                static_dir=self.static_dir,
                backup_dir=self.backup_dir,
                max_retries=3,
            )
        self.assertEqual(mock_generate.call_count, 2)
        self.assertEqual(mock_sleep.call_args_list, [mock.call(1.5)])
        self.assertTrue(os.path.exists(out))

    def test_max_retries_caps_attempts_and_fails_after_last(self):
        player = {
            "id": 109,
            "full_name": "Always Fails",
            "team": "Rams",
            "position": "QB",
            "height": "6'2\"",
            "weight": 215,
            "age": 22,
        }
        with mock.patch(
            "headshots.rookie_headshots.generate_headshot_bytes",
            side_effect=RuntimeError("comfyui down"),
        ) as mock_generate, \
                mock.patch("headshots.rookie_headshots.time.sleep") as mock_sleep:
            with self.assertRaisesRegex(RuntimeError, "comfyui down"):
                rh.generate_player_headshot(
                    player=player,
                    static_dir=self.static_dir,
                    backup_dir=self.backup_dir,
                    max_retries=2,
                )
        self.assertEqual(mock_generate.call_count, 2)
        self.assertEqual(mock_sleep.call_args_list, [mock.call(1.5)])
        self.assertFalse(os.path.exists(os.path.join(self.static_dir, "109.webp")))

    def test_no_gemini_api_seams(self):
        source = Path(rh.__file__).read_text(encoding="utf-8")
        for forbidden in ("google.genai", "GEMINI_API_KEY", "genai", "get_thread_client", "ensure_api_key"):
            self.assertNotIn(forbidden, source)
        self.assertFalse(hasattr(rh, "ensure_api_key"))
        self.assertFalse(hasattr(rh, "get_thread_client"))

    @mock.patch("headshots.rookie_headshots.generate_player_headshot")
    @mock.patch("headshots.rookie_headshots.get_rookies_needing_headshots")
    def test_generate_rookie_headshots_batch_report(self, mock_needing, mock_generate):
        item = {"id": 105, "full_name": "Rookie Five", "team": "Vikings", "position": "WR", "actual_pick": 5}
        mock_needing.return_value = ([item], 3)
        mock_generate.return_value = os.path.join(self.static_dir, "105.webp")
        logs = []
        report = rh.generate_rookie_headshots(
            season=2036,
            static_dir=self.static_dir,
            backup_dir=self.backup_dir,
            log_fn=logs.append,
        )
        self.assertEqual(report["season"], 2036)
        self.assertEqual(report["total_rookies"], 3)
        self.assertEqual(report["already_had"], 2)
        self.assertEqual(report["generated"], 1)
        self.assertEqual(report["failed"], 0)
        self.assertEqual(report["errors"], [])
        self.assertTrue(logs)

    @mock.patch("headshots.rookie_headshots.generate_player_headshot", side_effect=RuntimeError("local backend unavailable"))
    @mock.patch("headshots.rookie_headshots.get_rookies_needing_headshots")
    def test_generate_rookie_headshots_records_failures(self, mock_needing, mock_generate):
        item = {"id": 107, "full_name": "Rookie Seven", "team": "Rams", "position": "QB"}
        mock_needing.return_value = ([item], 1)
        logs = []
        report = rh.generate_rookie_headshots(
            season=2036,
            static_dir=self.static_dir,
            backup_dir=self.backup_dir,
            log_fn=logs.append,
        )
        self.assertEqual(report["generated"], 0)
        self.assertEqual(report["failed"], 1)
        self.assertEqual(report["already_had"], 0)
        self.assertEqual(len(report["errors"]), 1)
        self.assertIn("local backend unavailable", report["errors"][0])
        self.assertTrue(logs)

    @mock.patch("headshots.rookie_headshots.get_rookies_needing_headshots")
    def test_generate_rookie_headshots_dry_run(self, mock_needing):
        mock_needing.return_value = ([{"id": 1}], 5)
        report = rh.generate_rookie_headshots(
            season=2036,
            dry_run=True,
            static_dir=self.static_dir,
        )
        self.assertEqual(report["total_rookies"], 5)
        self.assertEqual(report["already_had"], 4)
        self.assertEqual(report["generated"], 0)


if __name__ == "__main__":
    unittest.main()
