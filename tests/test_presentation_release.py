"""Offline unit tests for tools/presentation_builder/release.py (DYNAMIC_PRESENTATION_PRODUCTION_PLAN §2.5, §4).

Uses temp configs/dirs and fake `manager_running` / `preflight.check_stamp`; never touches the
live Madden database, MmcHarness/MMC, the real repo `data/` directory, or Mu Base/Mu Test.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from pipeline import mod_packs as mp
from pipeline import presentation as pres
from tools.mod_builder import install as mod_install
from tools.presentation_builder import preflight
from tools.presentation_builder import release

REPORT_REL = "reports/acceptance.md"
MOD_BYTES = b"owned presentation mod bytes"
OLD_MOD_BYTES = b"earlier Mu_Presentation bytes"

BASE_ENTRIES = [
    ("MUTRemover1.6.fbmod", False),
    ("No VRAM Warning.fbmod", True),
    ("m27_FOX_Presentation_mod_2.3.fbmod", True),
    ("RealBroadcastMusicFOXPrimetime1.4.fbmod", True),
    ("M27_NFLScorebugs_FOX_v3.fbmod", True),
    ("Fox NFL Team Logos 1.4.fbmod", True),
    ("Dynamic Crowd Density - Tier 2 (70%).fbmod", True),
    ("Mudded Wilson NFL BALL.fbmod", True),
]
LEGACY_NAMES = [
    "m27_FOX_Presentation_mod_2.3.fbmod",
    "RealBroadcastMusicFOXPrimetime1.4.fbmod",
    "M27_NFLScorebugs_FOX_v3.fbmod",
    "Fox NFL Team Logos 1.4.fbmod",
]


def snapshot(root: Path) -> dict[str, object]:
    out: dict[str, object] = {}
    for path in sorted(root.rglob("*")):
        rel = str(path.relative_to(root))
        out[rel] = "dir" if path.is_dir() else path.read_bytes()
    return out


def format_pack(entries) -> str:
    return "|".join(f"{name}:{on}" for name, on in entries)


class ReleaseEnv:
    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        self.tmp = tmp_path
        self.monkeypatch = monkeypatch
        self.root = tmp_path / "repo"
        self.root.mkdir()
        monkeypatch.setattr(pres, "ROOT", str(self.root))

        report = self.root / REPORT_REL
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text("# acceptance\n")

        self.manager_dir = tmp_path / "manager"
        self.mods_dir = self.manager_dir / "Mods" / "Madden27"
        self.mods_dir.mkdir(parents=True)
        self.manager_config = self.manager_dir / "manager_config.json"
        self.original_manager_config = {
            "Games": {
                "Madden27": {
                    "Packs": {
                        mp.BASE_PACK: format_pack(BASE_ENTRIES),
                        "Default": "a.fbmod:True",
                    },
                    "Options": {"SelectedPack": "Default"},
                }
            },
            "Other": 1,
        }
        self.manager_config.write_text(json.dumps(self.original_manager_config))

        self.mod_dir = self.root / "data" / "mod_builds" / "mu_presentation"
        self.mod_dir.mkdir(parents=True)
        self.mod = self.mod_dir / "mu_presentation.fbmod"
        self.mod.write_bytes(MOD_BYTES)
        self.mod_sha = hashlib.sha256(MOD_BYTES).hexdigest()

        self.config_path = self.root / "data" / "presentation" / "production.json"
        self.config_path.parent.mkdir(parents=True)
        self.write_config(self.static_config())

        self.receipt_path = tmp_path / "receipts" / "release_receipt.json"

        monkeypatch.setenv("MMC_CONFIG", str(self.manager_config))
        monkeypatch.setenv("MMC_MANAGER_DIR", str(self.manager_dir))
        monkeypatch.delenv("MMC_MOD_MANAGER_EXE", raising=False)

        self.running = False
        monkeypatch.setattr(mp, "manager_running", lambda: self.running)
        self.preflight_result = {
            "verdict": preflight.VERDICT_MATCH,
            "exit_code": 0,
            "reasons": [],
        }
        self.preflight_calls: list[str] = []

        def fake_stamp(mod_path, *args, **kwargs):
            self.preflight_calls.append(str(mod_path))
            return dict(self.preflight_result)

        monkeypatch.setattr(preflight, "check_stamp", fake_stamp)

    def static_config(self, **mod_overrides):
        mod = {
            "file": "Mu_Presentation.fbmod",
            "version": "1.0-b3491796",
            "game_build": 3491796,
            "header_hash": "ab" * 20,
            "sha256": self.mod_sha,
            "acceptance_report": REPORT_REL,
            "accepted_by": "JR",
            "accepted_on": "2026-12-16",
        }
        mod.update(mod_overrides)
        return {
            "schema_version": 1,
            "mode": "static",
            "mod": mod,
            "pack_prefix": "Mu Static",
        }

    def write_config(self, cfg, path: Path | None = None) -> Path:
        target = path or self.config_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(cfg))
        return target

    def write_manager_config(self, cfg=None, path: Path | None = None) -> Path:
        target = path or self.manager_config
        target.write_text(json.dumps(cfg if cfg is not None else self.original_manager_config))
        return target

    def manager(self) -> dict:
        return json.loads(self.manager_config.read_text())

    def base_pairs(self) -> list[tuple[str, bool]]:
        return mp.parse_pack(self.manager()["Games"]["Madden27"]["Packs"][mp.BASE_PACK])


@pytest.fixture
def env(tmp_path, monkeypatch):
    return ReleaseEnv(tmp_path, monkeypatch)


# ------------------------------------------------------------------------------------------- check ---
def test_check_passes_with_planned_install_and_text_json_cli(env, capsys):
    before = snapshot(env.tmp)
    report = release.check_release(env.mod, env.config_path)
    assert report["ok"] is True
    assert report["verdict"] == "PASS"
    assert report["reasons"] == []
    assert report["mode"] == "static"
    assert report["sha256_match"] is True
    assert report["acceptance_report_exists"] is True
    assert report["target_name"] == "Mu_Presentation.fbmod"
    assert report["target_name_safe"] is True
    assert report["preflight_verdict"] == "MATCH"
    assert report["mmc_running"] is False
    assert report["base_pack_present"] is True
    assert report["validation_errors"] == []
    assert env.preflight_calls == [str(env.mod)]

    changes = report["pack_changes"]
    assert changes["entry_action"] == "added"
    assert changes["legacy_turned_off"] == LEGACY_NAMES
    assert changes["other_entries_unchanged"] is True
    assert changes["order_preserved"] is True
    planned = [(n, e) for n, e in report["planned_entries"]]
    expected_planned = [(n, False if n in LEGACY_NAMES else e) for n, e in BASE_ENTRIES]
    expected_planned.append(("Mu_Presentation.fbmod", True))
    assert planned == expected_planned
    # planned install turns the legacy entries off and appends the static mod enabled
    assert all(not on for name, on in planned if name in LEGACY_NAMES)
    assert planned[-1] == ("Mu_Presentation.fbmod", True)
    # check never writes anything
    assert snapshot(env.tmp) == before

    # JSON CLI
    code = release.main(["check", "--mod", str(env.mod), "--config", str(env.config_path), "--json"])
    assert code == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["ok"] is True
    assert printed["verdict"] == "PASS"
    assert printed["reasons"] == []
    assert printed["planned_entries"][-1] == ["Mu_Presentation.fbmod", True]
    assert printed["pack_changes"]["legacy_turned_off"] == LEGACY_NAMES
    assert snapshot(env.tmp) == before

    # text CLI
    code = release.main(["check", "--mod", str(env.mod), "--config", str(env.config_path)])
    assert code == 0
    out = capsys.readouterr().out
    assert "Release gate check: PASS" in out
    assert "preflight" in out and "MATCH" in out
    assert "Mu Base" in out


def test_check_planned_entries_enables_existing_entry_in_place(env, capsys):
    entries = [
        ("a.fbmod", True),
        ("Mu_Presentation.fbmod", False),
        ("m27_FOX_Presentation_mod_2.3.fbmod", True),
        ("b.fbmod", False),
    ]
    cfg = env.original_manager_config
    cfg["Games"]["Madden27"]["Packs"][mp.BASE_PACK] = format_pack(entries)
    env.write_manager_config(cfg)
    report = release.check_release(env.mod, env.config_path)
    assert report["ok"] is True
    assert report["pack_changes"]["entry_action"] == "enabled"
    assert report["planned_entries"] == [
        ["a.fbmod", True],
        ["Mu_Presentation.fbmod", True],
        ["m27_FOX_Presentation_mod_2.3.fbmod", False],
        ["b.fbmod", False],
    ]
    assert report["pack_changes"]["order_preserved"] is True


@pytest.mark.parametrize("kind", ["packs_mode", "invalid_json", "invalid_schema", "non_jr",
                                  "missing_report", "missing_config"])
def test_check_reports_config_gate_failures(env, kind):
    if kind == "packs_mode":
        cfg = env.static_config()
        cfg["mode"] = "packs"
        env.write_config(cfg)
        expected_code = 1
        needle = "static"
    elif kind == "invalid_json":
        env.config_path.write_text("{not json")
        expected_code = 2
        needle = "config"
    elif kind == "invalid_schema":
        env.write_config({"schema_version": 99, "mode": "static"})
        expected_code = 2
        needle = "schema_version"
    elif kind == "non_jr":
        env.write_config(env.static_config(accepted_by="someone"))
        expected_code = 2
        needle = "accepted_by"
    elif kind == "missing_report":
        (env.root / REPORT_REL).unlink()
        expected_code = 2
        needle = "acceptance_report"
    else:
        env.config_path.unlink()
        expected_code = 2
        needle = "not found"
    import io
    import contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = release.main(["check", "--mod", str(env.mod), "--config", str(env.config_path),
                             "--json"])
    assert code == expected_code
    report = json.loads(buf.getvalue())
    assert report["ok"] is False
    assert report["verdict"] == "FAIL"
    assert any(needle in reason for reason in report["reasons"])
    if expected_code == 2:
        assert report["config_errors"]
    else:
        assert report["config_errors"] == []


def test_check_reports_sha_mismatch(env, capsys):
    env.mod.write_bytes(b"tampered bytes")
    code = release.main(["check", "--mod", str(env.mod), "--config", str(env.config_path), "--json"])
    assert code == 1
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] is False
    assert report["sha256_match"] is False
    assert any("SHA-256 mismatch" in reason for reason in report["reasons"])


def test_check_reports_preflight_not_match(env):
    env.preflight_result = {"verdict": "STALE_MOD", "exit_code": 2, "reasons": ["header mismatch"]}
    report = release.check_release(env.mod, env.config_path)
    assert report["ok"] is False
    assert report["preflight_verdict"] == "STALE_MOD"
    assert any("preflight verdict" in reason and "STALE_MOD" in reason for reason in report["reasons"])
    assert report["preflight_reasons"] == ["header mismatch"]


def test_check_reports_manager_running(env):
    env.running = True
    report = release.check_release(env.mod, env.config_path)
    assert report["ok"] is False
    assert report["mmc_running"] is True
    assert any("MMCModManager.exe" in reason for reason in report["reasons"])


def test_check_reports_missing_mod_file(env):
    env.mod.unlink()
    report = release.check_release(env.mod, env.config_path)
    assert report["ok"] is False
    assert report["mod_exists"] is False
    assert any("built mod file not found" in reason for reason in report["reasons"])
    assert env.preflight_calls == []


def test_check_reports_legacy_group_remaining_enabled_in_planned_base(env):
    # A mod.file that itself matches a legacy group is enabled by the plan and then
    # validate_base_entries refuses it: the planned base still has a legacy group enabled.
    env.write_config(env.static_config(file="m27_FOX_presentation_mod_2.3.fbmod"))
    report = release.check_release(env.mod, env.config_path)
    assert report["ok"] is False
    assert report["validation_errors"]
    assert any("legacy presentation mod is enabled" in err for err in report["validation_errors"])
    assert any("legacy presentation mod is enabled" in reason for reason in report["reasons"])
    # and planned entries kept the target enabled
    assert ["m27_FOX_presentation_mod_2.3.fbmod", True] in report["planned_entries"]


def test_check_reports_missing_base_pack_and_missing_manager_config(env):
    cfg = env.original_manager_config
    del cfg["Games"]["Madden27"]["Packs"][mp.BASE_PACK]
    env.write_manager_config(cfg)
    report = release.check_release(env.mod, env.config_path)
    assert report["ok"] is False
    assert report["base_pack_present"] is False
    assert report["base_pack_errors"]
    assert any("no 'Mu Base' pack" in reason for reason in report["reasons"])

    env.manager_config.unlink()
    report = release.check_release(env.mod, env.config_path)
    assert report["ok"] is False
    assert report["base_pack_errors"]
    assert any("cannot read MMC manager_config.json" in reason for reason in report["reasons"])


# ---------------------------------------------------------------------------------------- dry-run ---
def test_install_dry_run_changes_nothing_and_prints_plan(env, capsys):
    before = snapshot(env.tmp)
    result = release.install_release(env.mod, env.config_path, receipt_path=env.receipt_path)
    assert result["ok"] is True
    assert result["applied"] is False
    assert result["dry_run"] is True
    assert result["target_name"] == "Mu_Presentation.fbmod"
    assert result["target_path"] == str(env.mods_dir / "Mu_Presentation.fbmod")
    assert result["status"] == "would_add"
    assert result["replaced"] is False
    assert result["pack_changes"]["entry_action"] == "added"
    assert result["pack_changes"]["legacy_turned_off"] == LEGACY_NAMES
    assert "manager_config.backup-" in result["config_backup_path_pattern"]
    assert "-before-mu-base.json" in result["config_backup_path_pattern"]
    assert result["receipt_path"] == str(env.receipt_path)
    assert any("pipeline.presentation check" in c for c in result["verification_commands"])
    assert any("tools.presentation_builder.release check" in c for c in result["verification_commands"])
    assert any("ModData/<pack>/Data/mods.json" in n for n in result["inspect_notes"])
    rollback = result["rollback"]
    assert rollback["mode"] == "packs"
    assert "manager_config.backup-" in " ".join(rollback["steps"])
    assert any("packs" in step for step in rollback["steps"])
    assert "packs" in rollback["summary"]
    assert snapshot(env.tmp) == before

    code = release.main(["install", "--mod", str(env.mod), "--config", str(env.config_path),
                         "--receipt", str(env.receipt_path)])
    assert code == 0
    out = capsys.readouterr().out
    assert "[DRY RUN (nothing modified)]" in out
    assert "target=Mu_Presentation.fbmod" in out
    assert "pack changes" in out and "legacy turned off" in out
    assert "config backup pattern" in out and "manager_config.backup-" in out
    assert "verification commands" in out and "pipeline.presentation check" in out
    assert "rollback (packs)" in out
    assert snapshot(env.tmp) == before


# ------------------------------------------------------------------------------------------ apply ---
def test_install_apply_backs_up_copies_updates_pack_writes_config_and_receipt(env):
    qa_path = env.mod_dir / "qa.csv"
    qa_path.write_text("spec,kind,file,original_path,status\n")
    (env.mod_dir / "build_receipt.json").write_text(json.dumps({
        "fbmod_path": str(env.mod),
        "qa_csv_path": str(qa_path),
        "preflight": {"verdict": "MATCH"},
    }))

    result = release.install_release(env.mod, env.config_path, apply=True,
                                     receipt_path=env.receipt_path)
    assert result["ok"] is True
    assert result["applied"] is True
    assert result["dry_run"] is False
    assert result["status"] == "added"
    assert result["replaced"] is False
    assert result["target_name"] == "Mu_Presentation.fbmod"
    assert result["mod_sha256"] == env.mod_sha
    assert result["version"] == "1.0-b3491796"
    assert result["game_build"] == 3491796
    assert result["acceptance_report"] == REPORT_REL
    assert result["preflight_verdict"] == "MATCH"

    # manager_config.json backed up with the existing naming pattern and original content
    config_backup = Path(result["config_backup"])
    assert config_backup.is_file()
    assert config_backup.parent == env.manager_config.parent
    assert config_backup.name.startswith("manager_config.backup-")
    assert "-before-mu-base.json" in config_backup.name
    assert json.loads(config_backup.read_text()) == env.original_manager_config
    assert result["rollback"]["config_backup"] == str(config_backup)

    # mod copied as Mu_Presentation.fbmod into fake Mods/Madden27
    dest = env.mods_dir / "Mu_Presentation.fbmod"
    assert dest.is_file()
    assert dest.read_bytes() == MOD_BYTES
    assert result["mod_backup"] is None
    assert result["rollback"]["mod_action"] == "remove"

    # Mu Base updated: legacy off, static mod appended enabled, all other entries/order preserved
    game = env.manager()["Games"]["Madden27"]
    expected = [(name, False if name in LEGACY_NAMES else on) for name, on in BASE_ENTRIES]
    expected.append(("Mu_Presentation.fbmod", True))
    assert env.base_pairs() == expected
    assert game["Packs"][mp.BASE_PACK] == format_pack(expected)
    assert game["Packs"]["Default"] == "a.fbmod:True"
    assert game["Options"]["SelectedPack"] == mp.BASE_PACK
    assert env.manager()["Other"] == 1

    # static config still on disk and valid
    written_cfg = json.loads(env.config_path.read_text())
    assert written_cfg["mode"] == "static"
    assert pres.load_config(env.config_path)["mode"] == "static"

    # receipt written at the overridden temp path with the whole contract
    receipt_path = env.receipt_path
    assert receipt_path.is_file()
    receipt = json.loads(receipt_path.read_text())
    assert receipt["ok"] is True
    assert receipt["config_backup"] == str(config_backup)
    assert receipt["mod_sha256"] == env.mod_sha
    assert receipt["version"] == "1.0-b3491796"
    assert receipt["game_build"] == 3491796
    assert receipt["acceptance_report"] == REPORT_REL
    assert receipt["preflight_verdict"] == "MATCH"
    assert receipt["target_name"] == "Mu_Presentation.fbmod"
    assert receipt["replaced"] is False
    assert receipt["status"] == "added"
    assert receipt["pack_changes"]["legacy_turned_off"] == LEGACY_NAMES
    assert receipt["qa_csv_path"] == str(qa_path)
    assert receipt["qa_csv"]["present"] is True and receipt["qa_csv"]["exists"] is True
    assert "NOTICE: pack 'Mu Base' changed: added Mu_Presentation.fbmod" in receipt["notice_text"]
    assert "notify JR on the board that Mu Base changed" in receipt["notice_text"]
    assert receipt["rollback"]["mode"] == "packs"
    assert any("packs" in step for step in receipt["rollback"]["steps"])
    assert str(config_backup) in " ".join(receipt["rollback"]["steps"])
    assert receipt["receipt_path"] == str(receipt_path)
    assert any("pipeline.presentation check" in c for c in receipt["verification_commands"])
    assert any("ModData/<pack>/Data/mods.json" in n for n in receipt["inspect_notes"])


def test_install_apply_replaces_existing_mod_and_records_backup(env):
    dest = env.mods_dir / "Mu_Presentation.fbmod"
    dest.write_bytes(OLD_MOD_BYTES)
    result = release.install_release(env.mod, env.config_path, apply=True,
                                     receipt_path=env.receipt_path)
    assert result["applied"] is True
    assert result["replaced"] is True
    assert result["status"] == "replaced"
    assert dest.read_bytes() == MOD_BYTES
    mod_backup = Path(result["mod_backup"])
    assert mod_backup.is_file()
    assert mod_backup.read_bytes() == OLD_MOD_BYTES
    assert mod_backup.parent == dest.parent
    assert mod_backup.name.startswith("Mu_Presentation.backup-")
    assert result["rollback"]["mod_action"] == "restore"
    assert result["rollback"]["mod_backup"] == str(mod_backup)
    assert str(mod_backup) in " ".join(result["rollback"]["steps"])
    assert "replaced Mu_Presentation.fbmod" in result["notice_text"]
    receipt = json.loads(env.receipt_path.read_text())
    assert receipt["replaced"] is True
    assert receipt["status"] == "replaced"
    assert receipt["mod_backup"] == str(mod_backup)
    assert receipt["rollback"]["mod_action"] == "restore"


def test_install_apply_receipt_default_path_is_overridable_by_monkeypatch(env, monkeypatch):
    tmp_receipt = env.tmp / "override" / "release_receipt.json"
    monkeypatch.setattr(release, "DEFAULT_RECEIPT_PATH", tmp_receipt)
    result = release.install_release(env.mod, env.config_path, apply=True)
    assert result["receipt_path"] == str(tmp_receipt)
    assert tmp_receipt.is_file()
    assert json.loads(tmp_receipt.read_text())["target_name"] == "Mu_Presentation.fbmod"


def test_default_receipt_path_constant_matches_plan():
    assert release.DEFAULT_RECEIPT_PATH == Path("data/mod_builds/mu_presentation/release_receipt.json")
    assert release._resolve_receipt_path(None) == (
        release.REPO_ROOT / "data/mod_builds/mu_presentation/release_receipt.json")


def test_install_apply_refuses_scratch_config_before_any_write(env, tmp_path):
    """Audit-cp F3 repro r3: --apply only updates Mu Base from production.json, not a scratch copy."""
    scratch = tmp_path / "scratch_production.json"
    scratch.write_text(env.config_path.read_text())
    before = snapshot(env.tmp)
    with pytest.raises(release.ReleaseError) as ctx:
        release.install_release(env.mod, scratch, apply=True, receipt_path=env.receipt_path)
    assert "production presentation config" in str(ctx.value)
    assert "scratch config" in str(ctx.value)
    assert ctx.value.report["ok"] is False
    assert snapshot(env.tmp) == before
    assert not env.receipt_path.exists()
    import contextlib
    import io
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        code = release.main(["install", "--mod", str(env.mod), "--config", str(scratch),
                             "--apply", "--receipt", str(env.receipt_path)])
    assert code == 1
    assert "production presentation config" in err.getvalue()
    assert snapshot(env.tmp) == before


def test_install_apply_rolls_back_when_write_pack_fails(env, monkeypatch):
    """Audit-cp F2 repro r2: a failure replacing Mu Base restores the mod/config, writes a failed
    receipt, raises ReleaseError with backup paths, and main prints them."""
    dest = env.mods_dir / "Mu_Presentation.fbmod"
    dest.write_bytes(OLD_MOD_BYTES)
    before_config = env.manager_config.read_bytes()
    before_cfg = env.config_path.read_bytes()

    def boom(*args, **kwargs):
        raise OSError("simulated: disk full while writing manager_config.json")

    monkeypatch.setattr(mp, "write_pack", boom)
    with pytest.raises(release.ReleaseError) as ctx:
        release.install_release(env.mod, env.config_path, apply=True,
                                receipt_path=env.receipt_path)
    message = str(ctx.value)
    assert "release install failed" in message
    assert "restored the mod, manager_config.json and presentation config" in message
    assert "config_backup=" in message and "mod_backup=" in message
    assert dest.read_bytes() == OLD_MOD_BYTES
    assert env.manager_config.read_bytes() == before_config
    assert env.config_path.read_bytes() == before_cfg
    assert env.receipt_path.is_file()
    failed = json.loads(env.receipt_path.read_text())
    assert failed["ok"] is False and failed["status"] == "failed" and failed["applied"] is False
    assert "disk full" in failed["error"]
    assert failed["config_backup"] == ctx.value.report["reasons"][-1].split("config_backup=")[1].split(",")[0]

    import contextlib
    import io
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        code = release.main(["install", "--mod", str(env.mod), "--config", str(env.config_path),
                             "--apply", "--receipt", str(env.receipt_path)])
    assert code == 1
    err_text = err.getvalue()
    assert "config_backup=" in err_text and "mod_backup=" in err_text


def test_install_apply_rolls_back_added_mod_when_config_write_fails(env, monkeypatch):
    """Audit-cp F2 second case: a config-write failure removes an added mod and restores files."""
    dest = env.mods_dir / "Mu_Presentation.fbmod"
    assert not dest.exists()
    before_config = env.manager_config.read_bytes()
    before_cfg = env.config_path.read_bytes()
    real_open = open

    def failing_open(path, mode="r", *args, **kwargs):
        if str(path) == str(env.config_path) + ".tmp":
            raise OSError("simulated: no space for config tmp")
        return real_open(path, mode, *args, **kwargs)

    monkeypatch.setattr("builtins.open", failing_open)
    with pytest.raises(release.ReleaseError) as ctx:
        release.install_release(env.mod, env.config_path, apply=True,
                                receipt_path=env.receipt_path)
    monkeypatch.setattr("builtins.open", real_open)
    assert "restored the mod, manager_config.json and presentation config" in str(ctx.value)
    assert not dest.exists()
    assert env.manager_config.read_bytes() == before_config
    assert env.config_path.read_bytes() == before_cfg
    failed = json.loads(env.receipt_path.read_text())
    assert failed["status"] == "failed"
    assert "no space for config tmp" in failed["error"]


def test_install_apply_removes_config_tmp_when_replace_fails(env, monkeypatch):
    """M-5225 N1: a failed config os.replace rolls back and leaves no production.json.tmp."""
    dest = env.mods_dir / "Mu_Presentation.fbmod"
    assert not dest.exists()
    before_config = env.manager_config.read_bytes()
    before_cfg = env.config_path.read_bytes()
    cfg_tmp = str(env.config_path) + ".tmp"
    real_replace = release.os.replace

    def failing_replace(src, dst):
        if str(src) == cfg_tmp:
            raise OSError("simulated: config replace failed")
        return real_replace(src, dst)

    monkeypatch.setattr(release.os, "replace", failing_replace)
    with pytest.raises(release.ReleaseError) as ctx:
        release.install_release(env.mod, env.config_path, apply=True,
                                receipt_path=env.receipt_path)
    monkeypatch.setattr(release.os, "replace", real_replace)
    assert "config replace failed" in str(ctx.value)
    assert not Path(cfg_tmp).exists()
    assert not Path(str(env.config_path) + ".rollback.tmp").exists()
    assert not Path(str(env.receipt_path) + ".tmp").exists()
    assert not dest.exists()
    assert env.manager_config.read_bytes() == before_config
    assert env.config_path.read_bytes() == before_cfg
    failed = json.loads(env.receipt_path.read_text())
    assert failed["status"] == "failed" and "config replace failed" in failed["error"]


def test_write_json_atomic_removes_tmp_when_replace_fails(tmp_path, monkeypatch):
    path = tmp_path / "receipt.json"
    tmp = str(path) + ".tmp"

    def boom(src, dst):
        raise OSError("simulated: receipt replace failed")

    monkeypatch.setattr(release.os, "replace", boom)
    with pytest.raises(OSError, match="receipt replace failed"):
        release._write_json_atomic(path, {"ok": False})
    assert not Path(tmp).exists()


def test_install_main_catches_unexpected_exception_and_prints_it(env, monkeypatch, capsys):
    """Audit-cp F2: main never dies with a bare traceback outside ReleaseError."""
    def boom(*args, **kwargs):
        raise RuntimeError("unexpected explosion")
    monkeypatch.setattr(release, "install_release", boom)
    code = release.main(["install", "--mod", str(env.mod), "--config", str(env.config_path),
                         "--apply"])
    assert code == 1
    err = capsys.readouterr().err
    assert "unexpected explosion" in err


def test_install_apply_qa_csv_absent_is_recorded_clearly(env):
    result = release.install_release(env.mod, env.config_path, apply=True,
                                     receipt_path=env.receipt_path)
    receipt = json.loads(env.receipt_path.read_text())
    assert result["qa_csv_path"] is None
    assert receipt["qa_csv_path"] is None
    assert receipt["qa_csv"]["present"] is False
    assert receipt["qa_csv"]["exists"] is False


# ---------------------------------------------------------------------------------------- refusals ---
@pytest.mark.parametrize("case,expected_code,needle", [
    ("packs_mode", 1, "static"),
    ("invalid_config", 2, "schema_version"),
    ("missing_report", 2, "acceptance_report"),
    ("non_jr", 2, "accepted_by"),
    ("missing_mod", 1, "built mod file not found"),
    ("sha_mismatch", 1, "SHA-256 mismatch"),
    ("preflight", 1, "preflight verdict"),
    ("running", 1, "MMCModManager.exe"),
    ("missing_base_pack", 1, "Mu Base"),
    ("missing_manager_config", 1, "manager_config.json"),
])
def test_install_refuses_every_gate_before_any_write(env, case, expected_code, needle):
    # Set up each failure while keeping a config file valid enough for load_config where needed.
    if case == "packs_mode":
        cfg = env.static_config()
        cfg["mode"] = "packs"
        env.write_config(cfg)
    elif case == "invalid_config":
        env.write_config({"schema_version": 2, "mode": "static"})
    elif case == "missing_report":
        (env.root / REPORT_REL).unlink()
    elif case == "non_jr":
        env.write_config(env.static_config(accepted_by="someone"))
    elif case == "missing_mod":
        env.mod.unlink()
    elif case == "sha_mismatch":
        env.write_config(env.static_config(sha256="0" * 64))
    elif case == "preflight":
        env.preflight_result = {"verdict": "CACHE_STALE", "exit_code": 2, "reasons": ["stale cache"]}
    elif case == "running":
        env.running = True
    elif case == "missing_base_pack":
        cfg = env.original_manager_config
        cfg["Games"]["Madden27"]["Packs"].pop(mp.BASE_PACK)
        env.write_manager_config(cfg)
    else:
        env.manager_config.unlink()

    before = snapshot(env.tmp)
    with pytest.raises(release.ReleaseError) as ctx:
        release.install_release(env.mod, env.config_path, apply=True, receipt_path=env.receipt_path)
    assert needle in str(ctx.value)
    assert ctx.value.report["ok"] is False
    assert snapshot(env.tmp) == before
    assert not (env.mods_dir / "Mu_Presentation.fbmod").exists()
    assert not env.receipt_path.exists()

    # CLI refuses with a nonzero exit code, prints a clear error, and changes nothing.
    import contextlib
    import io
    out = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = release.main(["install", "--mod", str(env.mod), "--config", str(env.config_path),
                             "--apply", "--receipt", str(env.receipt_path)])
    assert code == expected_code
    assert "refused" in err.getvalue().lower() or needle in err.getvalue()
    assert snapshot(env.tmp) == before


@pytest.mark.parametrize("bad_name", [
    "../Mu_Evil.fbmod",
    "sub/Mu_Evil.fbmod",
    "sub\\Mu_Evil.fbmod",
    "Evil.fbmod",
    "Mu_Evil.txt",
    "Mu_.fbmod",
])
def test_install_refuses_unsafe_target_name(env, bad_name):
    env.write_config(env.static_config(file=bad_name))
    before = snapshot(env.tmp)
    with pytest.raises(release.ReleaseError) as ctx:
        release.install_release(env.mod, env.config_path, apply=True, receipt_path=env.receipt_path)
    assert "unsafe target name" in str(ctx.value)
    assert ctx.value.report["target_name_safe"] is False
    assert snapshot(env.tmp) == before
    assert not env.receipt_path.exists()


def test_install_refuses_non_regular_target_without_touching_it(env):
    dest = env.mods_dir / "Mu_Presentation.fbmod"
    dest.mkdir()
    before = snapshot(env.tmp)
    with pytest.raises(release.ReleaseError) as ctx:
        release.install_release(env.mod, env.config_path, apply=True, receipt_path=env.receipt_path)
    assert "isn't a plain file" in str(ctx.value)
    assert dest.is_dir()
    assert snapshot(env.tmp) == before


def test_install_refuses_missing_mods_madden27_folder(env):
    env.mods_dir.rmdir()
    before = snapshot(env.tmp)
    with pytest.raises(release.ReleaseError) as ctx:
        release.install_release(env.mod, env.config_path, apply=True, receipt_path=env.receipt_path)
    assert "Mods/Madden27" in str(ctx.value)
    assert snapshot(env.tmp) == before
    assert not env.receipt_path.exists()


# --------------------------------------------------------------------------- generic installer rule ---
def test_generic_mod_builder_install_still_refuses_unversioned_mu_base(env):
    src = env.tmp / "yellow_first_down.fbmod"
    src.write_bytes(b"not a presentation mod")
    before = snapshot(env.tmp)
    with pytest.raises(mod_install.InstallError) as ctx:
        mod_install.install(str(src), pack="Mu Base", recipe=None)
    message = str(ctx.value)
    assert "Mu Base" in message
    assert "no recipe supplied" in message
    assert "Add the version + receipt + JR freeze first" in message
    assert snapshot(env.tmp) == before

    # A version that is not a JR-frozen ledger version is still refused too.
    ledger = env.tmp / "frozen.json"
    ledger.write_text(json.dumps({"freezes": []}))
    before_second = snapshot(env.tmp)
    recipe = SimpleNamespace(version="1.0")
    with pytest.raises(mod_install.InstallError) as ctx:
        mod_install.install(str(src), pack="Mu Base", recipe=recipe, frozen_path=str(ledger))
    message = str(ctx.value)
    assert "Mu Base" in message
    assert "not a frozen ledger version" in message
    assert snapshot(env.tmp) == before_second
