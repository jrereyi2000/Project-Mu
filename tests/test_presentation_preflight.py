"""Unit tests for tools/presentation_builder/preflight.py (OWNED_PRESENTATION_MOD_PLAN U3).

Builds synthetic format-9 .fbmod files in tmp_path via tests.test_fbmod_inspect.build_fbmod
(patched with real build stamps and 20-byte layout fingerprints: 3487906 / ea4ac90b... and
3468304 / f7fd7b7b...) and exercises check_stamp, parse_ea_installed_version, and the CLI
without touching real Madden files or MmcHarness.exe.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from tests.test_fbmod_inspect import build_fbmod, record
from tools.fbmod_inspect import ENCRYPTED_MAGIC, parse_fbmod
from tools.mod_builder import harness as mod_harness
from tools.presentation_builder import preflight

BUILD_3487906 = 3487906
FINGERPRINT_3487906 = "ea4ac90ba4ada460f8e9837e0b5d757a39e359a6"

BUILD_3468304 = 3468304
FINGERPRINT_3468304 = "f7fd7b7b82ebb659d33809e907f61fd38a3df855"

EA_VERSION_3487906 = "v-1.0.141.28472"
EA_VERSION_NEXT = "v-1.0.142.30100"


def _write_synthetic_fbmod(
    path: Path,
    *,
    game_version: int = BUILD_3487906,
    header_hash: str = FINGERPRINT_3487906,
    title: str = "Mu Presentation",
) -> Path:
    """Create a synthetic format-9 .fbmod with a controlled build stamp and 20-byte header_hash."""
    raw = bytearray(
        build_fbmod(
            payloads=[ENCRYPTED_MAGIC + b"\x00" * 32],
            records=[
                record(
                    1,
                    0,
                    "ui/screen/ingame/scorehud/scorehudwrapper",
                    size=1024,
                    bundles=(1513049150,),
                )
            ],
            title=title,
            game_version=game_version,
        )
    )
    # Format-9 layout from build_fbmod: 24-byte header + 1-byte profile len + "Madden27" (8) + u32 build (4)
    # -> 20-byte header_hash occupies bytes [37:57].
    hash_bytes = bytes.fromhex(header_hash)
    assert len(hash_bytes) == 20
    raw[37:57] = hash_bytes
    path.write_bytes(bytes(raw))
    parsed = parse_fbmod(path)
    assert parsed["game_version"] == game_version
    assert parsed["header_hash"] == header_hash.lower()
    return path


def _make_info(
    *,
    game_build: int = BUILD_3487906,
    cache_build: int | None = BUILD_3487906,
    fingerprint: str | None = FINGERPRINT_3487906,
    ebx_readable: bool = True,
) -> dict:
    info: dict = {
        "ok": True,
        "profile": "Madden27",
        "game_build": game_build,
        "ebx_readable": ebx_readable,
        "key_source": "editor_builtin" if ebx_readable else "none",
        "editor_version": "1.1.0.7",
    }
    if cache_build is not None:
        info["cache_build"] = cache_build
    if fingerprint is not None:
        info["fingerprint"] = fingerprint
    return info


class TestCheckStampVerdicts:
    def test_match_exit_0(self, tmp_path: Path):
        mod = _write_synthetic_fbmod(tmp_path / "mu_presentation.fbmod")
        exe = tmp_path / "Madden27.exe"
        exe.write_bytes(b"MZ")
        mtime = 1763494562.0
        os.utime(exe, (mtime, mtime))

        log_dir = tmp_path / "Logs"
        log_dir.mkdir()
        (log_dir / "EADesktop.log").write_text(
            json.dumps({"event": "game.sess.exit", "game_installed_version": EA_VERSION_3487906}) + "\n",
            encoding="utf-8",
        )

        res = preflight.check_stamp(
            mod,
            info=_make_info(fingerprint=FINGERPRINT_3487906.upper()),
            madden_exe=exe,
            ea_log_dir=log_dir,
            expected_installed_version=EA_VERSION_3487906,
            expected_exe_mtime=mtime,
        )
        assert res["verdict"] == preflight.VERDICT_MATCH
        assert res["exit_code"] == 0
        assert res["ok"] is True
        assert res["reasons"] == []
        assert res["action"] is None
        assert res["mod"]["title"] == "Mu Presentation"
        assert res["mod"]["game_version"] == BUILD_3487906
        assert res["mod"]["header_hash"] == FINGERPRINT_3487906
        assert res["mod"]["resource_count"] == 1
        assert res["markers"]["installed_version"] == EA_VERSION_3487906
        assert res["markers"]["installed_version_drifted"] is False
        assert res["markers"]["exe_mtime_drifted"] is False

    def test_stale_mod_build_mismatch_exit_2(self, tmp_path: Path):
        mod = _write_synthetic_fbmod(
            tmp_path / "old_3468304.fbmod",
            game_version=BUILD_3468304,
            header_hash=FINGERPRINT_3468304,
        )
        res = preflight.check_stamp(mod, info=_make_info())
        assert res["verdict"] == preflight.VERDICT_STALE_MOD
        assert res["exit_code"] == 2
        assert res["ok"] is False
        assert preflight.REBUILD_CMD in (res["action"] or "")
        assert res["rebuild_command"] == preflight.REBUILD_CMD
        assert any("3468304" in r and "3487906" in r for r in res["reasons"])
        assert any(FINGERPRINT_3468304 in r and FINGERPRINT_3487906 in r for r in res["reasons"])

    def test_stale_mod_fingerprint_mismatch_only_exit_2(self, tmp_path: Path):
        mod = _write_synthetic_fbmod(
            tmp_path / "wrong_hash.fbmod",
            game_version=BUILD_3487906,
            header_hash=FINGERPRINT_3468304,
        )
        res = preflight.check_stamp(mod, info=_make_info())
        assert res["verdict"] == preflight.VERDICT_STALE_MOD
        assert res["exit_code"] == 2
        assert preflight.REBUILD_CMD in (res["action"] or "")
        assert len(res["reasons"]) == 1
        assert "header_hash" in res["reasons"][0]

    def test_cache_stale_on_cache_build_mismatch_exit_2(self, tmp_path: Path):
        mod = _write_synthetic_fbmod(tmp_path / "mu_presentation.fbmod")
        info = _make_info(
            game_build=BUILD_3487906,
            cache_build=BUILD_3468304,
            fingerprint=FINGERPRINT_3468304,
        )
        res = preflight.check_stamp(mod, info=info)
        assert res["verdict"] == preflight.VERDICT_CACHE_STALE
        assert res["exit_code"] == 2
        assert res["ok"] is False
        assert any("cache_build" in r for r in res["reasons"])
        assert "madden27.cache" in (res["action"] or "")

    def test_cache_stale_on_ea_log_version_drift_exit_2(self, tmp_path: Path):
        mod = _write_synthetic_fbmod(tmp_path / "mu_presentation.fbmod")
        log_dir = tmp_path / "ea_logs"
        log_dir.mkdir()
        (log_dir / "EADesktop.log").write_text(
            '2026-11-19T00:40:00Z INFO {"event":"title_close","game_installed_version":"'
            + EA_VERSION_NEXT
            + '"}\n',
            encoding="utf-8",
        )
        res = preflight.check_stamp(
            mod,
            info=_make_info(),
            ea_log_dir=log_dir,
            expected_installed_version=EA_VERSION_3487906,
        )
        assert res["verdict"] == preflight.VERDICT_CACHE_STALE
        assert res["exit_code"] == 2
        assert res["markers"]["installed_version"] == EA_VERSION_NEXT
        assert res["markers"]["installed_version_drifted"] is True
        assert any(EA_VERSION_NEXT in r for r in res["reasons"])

    def test_cache_stale_on_exe_mtime_drift_exit_2(self, tmp_path: Path):
        mod = _write_synthetic_fbmod(tmp_path / "mu_presentation.fbmod")
        exe = tmp_path / "Madden27.exe"
        exe.write_bytes(b"MZ")
        os.utime(exe, (1763500000.0, 1763500000.0))

        res = preflight.check_stamp(
            mod,
            info=_make_info(),
            madden_exe=exe,
            expected_exe_mtime="2026-11-18T19:36:02Z",
        )
        assert res["verdict"] == preflight.VERDICT_CACHE_STALE
        assert res["exit_code"] == 2
        assert res["markers"]["exe_mtime_drifted"] is True
        assert any("Madden27.exe mtime" in r for r in res["reasons"])

    def test_writer_blocked_exit_3(self, tmp_path: Path):
        mod = _write_synthetic_fbmod(tmp_path / "mu_presentation.fbmod")
        res = preflight.check_stamp(mod, info=_make_info(ebx_readable=False))
        assert res["verdict"] == preflight.VERDICT_WRITER_BLOCKED
        assert res["exit_code"] == 3
        assert res["ok"] is False
        assert any("ebx_readable" in r for r in res["reasons"])

    def test_no_game_data_missing_mod_exit_1(self, tmp_path: Path):
        res = preflight.check_stamp(tmp_path / "missing.fbmod", info=_make_info())
        assert res["verdict"] == preflight.VERDICT_NO_GAME_DATA
        assert res["exit_code"] == 1
        assert res["mod"] is None

    def test_no_game_data_corrupt_mod_exit_1(self, tmp_path: Path):
        bad = tmp_path / "corrupt.fbmod"
        bad.write_bytes(b"NOT_A_FROSTY_MOD_FILE")
        res = preflight.check_stamp(bad, info=_make_info())
        assert res["verdict"] == preflight.VERDICT_NO_GAME_DATA
        assert res["exit_code"] == 1
        assert res["mod"] is None

    def test_no_game_data_harness_error_exit_1(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        mod = _write_synthetic_fbmod(tmp_path / "mu_presentation.fbmod")

        def _fail_harness(_cmd):
            raise mod_harness.HarnessError("MmcHarness not found at /mnt/c/.../MmcHarness.exe")

        monkeypatch.setattr(mod_harness, "run", _fail_harness)
        res = preflight.check_stamp(mod)
        assert res["verdict"] == preflight.VERDICT_NO_GAME_DATA
        assert res["exit_code"] == 1
        assert res["game"] is None
        assert any("MmcHarness" in r for r in res["reasons"])

    def test_no_game_data_info_ok_false_and_empty(self, tmp_path: Path):
        mod = _write_synthetic_fbmod(tmp_path / "mu_presentation.fbmod")
        res_err = preflight.check_stamp(mod, info={"ok": False, "error": "game dir unreadable"})
        assert res_err["verdict"] == preflight.VERDICT_NO_GAME_DATA
        assert res_err["exit_code"] == 1

        res_empty = preflight.check_stamp(mod, info={})
        assert res_empty["verdict"] == preflight.VERDICT_NO_GAME_DATA
        assert res_empty["exit_code"] == 1

    def test_cache_stale_when_cache_missing_from_info(self, tmp_path: Path):
        mod = _write_synthetic_fbmod(tmp_path / "mu_presentation.fbmod")
        res = preflight.check_stamp(mod, info=_make_info(cache_build=None, fingerprint=None))
        assert res["verdict"] == preflight.VERDICT_CACHE_STALE
        assert res["exit_code"] == 2
        assert any("cache_build" in r for r in res["reasons"])


class TestParseEaInstalledVersion:
    def test_newest_log_and_last_event_wins(self, tmp_path: Path):
        old_log = tmp_path / "EADesktop_20261117.log"
        old_log.write_text(
            '{"event":"game.sess.exit","game_installed_version":"v-1.0.140.10000"}\n',
            encoding="utf-8",
        )
        new_log = tmp_path / "EADesktop_20261118.log"
        new_log.write_text(
            "\n".join(
                [
                    '100 [INFO] {"event":"game.cloud.strt","payload":{"game_installed_version":"v-1.0.140.99999"}}',
                    '101 [INFO] {"event":"unrelated.ping","game_installed_version":"v-9.9.9.9"}',
                    '102 [INFO] {"event":"game.sess.exit","sdur":31,"game_installed_version":"'
                    + EA_VERSION_3487906
                    + '"}',
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        os.utime(old_log, (1700000000.0, 1700000000.0))
        os.utime(new_log, (1700001000.0, 1700001000.0))

        assert preflight.parse_ea_installed_version(tmp_path) == EA_VERSION_3487906
        rec = preflight.read_ea_installed_version(tmp_path)
        assert rec is not None
        assert rec["version"] == EA_VERSION_3487906
        assert rec["event"] == "game.sess.exit"
        assert rec["file"] == str(new_log)

    def test_falls_back_to_previous_log_when_newest_has_no_version(self, tmp_path: Path):
        prev_log = tmp_path / "EADesktop_prev.log"
        prev_log.write_text(
            'prefix {"event":"game.cloud.strt","game_installed_version":"' + EA_VERSION_3487906 + '"}\n',
            encoding="utf-8",
        )
        fresh_log = tmp_path / "EADesktop.log"
        fresh_log.write_text("startup only, no telemetry yet\n", encoding="utf-8")
        os.utime(prev_log, (1700000000.0, 1700000000.0))
        os.utime(fresh_log, (1700002000.0, 1700002000.0))

        assert preflight.parse_ea_installed_version(tmp_path) == EA_VERSION_3487906

    def test_missing_or_empty_dir_returns_none(self, tmp_path: Path):
        assert preflight.parse_ea_installed_version(None) is None
        assert preflight.parse_ea_installed_version(tmp_path / "does_not_exist") is None
        assert preflight.parse_ea_installed_version(tmp_path) is None


class TestCli:
    def test_cli_json_match_and_stale(self, tmp_path: Path):
        mod_ok = _write_synthetic_fbmod(tmp_path / "ok.fbmod")
        mod_old = _write_synthetic_fbmod(
            tmp_path / "old.fbmod",
            game_version=BUILD_3468304,
            header_hash=FINGERPRINT_3468304,
        )
        info_path = tmp_path / "info.json"
        info_path.write_text(json.dumps(_make_info()), encoding="utf-8")

        proc_ok = subprocess.run(
            [
                sys.executable,
                "-m",
                "tools.presentation_builder.preflight",
                "--mod",
                str(mod_ok),
                "--info-json",
                str(info_path),
                "--json",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc_ok.returncode == 0
        payload_ok = json.loads(proc_ok.stdout)
        assert payload_ok["verdict"] == "MATCH"
        assert payload_ok["ok"] is True

        proc_stale = subprocess.run(
            [
                sys.executable,
                "-m",
                "tools.presentation_builder.preflight",
                "--mod",
                str(mod_old),
                "--info-json",
                str(info_path),
                "--json",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc_stale.returncode == 2
        payload_stale = json.loads(proc_stale.stdout)
        assert payload_stale["verdict"] == "STALE_MOD"
        assert preflight.REBUILD_CMD in payload_stale["action"]

    def test_cli_json_writer_blocked_and_missing_info_json(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]):
        mod = _write_synthetic_fbmod(tmp_path / "ok.fbmod")
        blocked_info = tmp_path / "blocked.json"
        blocked_info.write_text(json.dumps(_make_info(ebx_readable=False)), encoding="utf-8")

        rc_blocked = preflight.main(["--mod", str(mod), "--info-json", str(blocked_info), "--json"])
        assert rc_blocked == 3
        out_blocked = json.loads(capsys.readouterr().out)
        assert out_blocked["verdict"] == "WRITER_BLOCKED"

        rc_missing = preflight.main(
            ["--mod", str(mod), "--info-json", str(tmp_path / "nope.json"), "--json"]
        )
        assert rc_missing == 1
        out_missing = json.loads(capsys.readouterr().out)
        assert out_missing["verdict"] == "NO_GAME_DATA"

    def test_cli_human_report_output(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]):
        mod = _write_synthetic_fbmod(
            tmp_path / "old.fbmod",
            game_version=BUILD_3468304,
            header_hash=FINGERPRINT_3468304,
        )
        info_path = tmp_path / "info.json"
        info_path.write_text(json.dumps(_make_info()), encoding="utf-8")

        rc = preflight.main(["--mod", str(mod), "--info-json", str(info_path)])
        assert rc == 2
        text = capsys.readouterr().out
        assert "verdict: STALE_MOD (exit 2)" in text
        assert preflight.REBUILD_CMD in text

    def test_cli_ea_log_and_madden_exe_drift(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]):
        mod = _write_synthetic_fbmod(tmp_path / "ok.fbmod")
        info_path = tmp_path / "info.json"
        info_path.write_text(json.dumps(_make_info()), encoding="utf-8")
        exe = tmp_path / "Madden27.exe"
        exe.write_bytes(b"MZ")
        os.utime(exe, (1763494562.0, 1763494562.0))
        log_dir = tmp_path / "Logs"
        log_dir.mkdir()
        (log_dir / "EADesktop.log").write_text(
            '2026-11-19T01:00:00Z {"event":"game.sess.exit","game_installed_version":"'
            + EA_VERSION_NEXT
            + '"}\n',
            encoding="utf-8",
        )

        rc = preflight.main(
            [
                "--mod",
                str(mod),
                "--info-json",
                str(info_path),
                "--ea-log-dir",
                str(log_dir),
                "--madden-exe",
                str(exe),
                "--expected-installed-version",
                EA_VERSION_3487906,
                "--expected-exe-mtime",
                "1763494562",
                "--json",
            ]
        )
        assert rc == 2
        out = json.loads(capsys.readouterr().out)
        assert out["verdict"] == "CACHE_STALE"
        assert out["markers"]["installed_version"] == EA_VERSION_NEXT
        assert out["markers"]["installed_version_drifted"] is True
        assert out["markers"]["exe_mtime_drifted"] is False

