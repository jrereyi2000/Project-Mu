"""tests/test_presentation_policy.py: offline tests for pipeline/presentation.py and the
production presentation config (DYNAMIC_PRESENTATION_PRODUCTION_PLAN §2.1, §2.6, §4).
No database, MMC or Madden process is touched."""
import hashlib
import json

import pytest

from pipeline import mod_packs as mp
from pipeline import presentation as pres

REPORT_REL = "reports/acceptance.md"
MOD_BYTES = b"owned presentation mod bytes"
MOD_SHA = hashlib.sha256(MOD_BYTES).hexdigest()
OTHER_SHA = "0" * 64

CLEAN_BASE = [
    ("Mu_Presentation.fbmod", True),
    ("m27_FOX_Presentation_mod_2.3.fbmod", False),
    ("RealBroadcastMusicFOXPrimetime1.4.fbmod", False),
    ("M27_NFLScorebugs_FOX_v3.fbmod", False),
    ("Fox NFL Team Logos 1.4.fbmod", False),
    ("Dynamic Crowd Density - Tier 2 (70%).fbmod", True),
    ("Mudded Wilson NFL BALL.fbmod", True),
]

LEGACY_NAMES = [
    "m27_CBS_presentation_mod_2.3.1.fbmod",
    "RealBroadcastMusicCBSPrimetime1.4.fbmod",
    "M27_NFLScorebugs_CBS_v3.fbmod",
    "Cbs NFL Team Logos 1.4.fbmod",
]


def static_mod(**overrides):
    mod = {
        "file": "Mu_Presentation.fbmod",
        "version": "1.0-b3491796",
        "game_build": 3491796,
        "header_hash": None,
        "sha256": MOD_SHA,
        "acceptance_report": REPORT_REL,
        "accepted_by": "JR",
        "accepted_on": "2026-12-16",
    }
    mod.update(overrides)
    return mod


def static_config(**overrides):
    cfg = {
        "schema_version": 1,
        "mode": "static",
        "mod": static_mod(),
        "pack_prefix": "Mu Static",
    }
    cfg.update(overrides)
    return cfg


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A temp repo root with an existing acceptance report, so repo-relative validation works."""
    report = tmp_path / REPORT_REL
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text("# acceptance\n")
    monkeypatch.setattr(pres, "ROOT", str(tmp_path))
    return tmp_path


def write_cfg(path, cfg):
    path.write_text(json.dumps(cfg))
    return path


# ------------------------------------------------------------------------------------ config loading ---
def test_committed_default_config_is_packs_mode():
    cfg = pres.load_config()
    assert cfg["schema_version"] == 1
    assert cfg["mode"] == "packs"
    assert cfg["pack_prefix"] == "Mu Static"
    assert cfg["mod"] == {
        "file": "Mu_Presentation.fbmod",
        "version": "1.0-b3491796",
        "game_build": 3491796,
        "header_hash": None,
        "sha256": None,
        "acceptance_report": None,
        "accepted_by": None,
        "accepted_on": None,
    }
    assert pres.active_mode() == "packs"


def test_missing_default_config_means_packs(tmp_path, monkeypatch):
    monkeypatch.setattr(pres, "ROOT", str(tmp_path))
    assert not pres.default_config_path().exists()
    cfg = pres.load_config()
    assert cfg["mode"] == "packs"
    assert pres.active_mode() == "packs"


def test_explicit_missing_config_raises(tmp_path):
    missing = tmp_path / "absent.json"
    with pytest.raises(pres.PresentationConfigError):
        pres.load_config(missing)
    with pytest.raises(pres.PresentationConfigError):
        pres.active_mode(missing)


def test_unreadable_or_invalid_json_raises(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    with pytest.raises(pres.PresentationConfigError):
        pres.load_config(bad)
    directory = tmp_path / "a_dir"
    directory.mkdir()
    with pytest.raises(pres.PresentationConfigError):
        pres.load_config(directory)


@pytest.mark.parametrize("raw", [
    [],
    {"schema_version": 2, "mode": "packs"},
    {"schema_version": True, "mode": "packs"},
    {"schema_version": 1, "mode": "dynamic"},
    {"schema_version": 1},
    {"schema_version": 1, "mode": "packs", "mod": "not-an-object"},
    {"schema_version": 1, "mode": "packs", "pack_prefix": ""},
    {"schema_version": 1, "mode": "packs", "mod": {"header_hash": 123}},
])
def test_invalid_schema_or_mode_raises(tmp_path, raw):
    path = write_cfg(tmp_path / "cfg.json", raw)
    with pytest.raises(pres.PresentationConfigError):
        pres.load_config(path)


def test_valid_packs_config_without_mod_block_loads(tmp_path):
    path = write_cfg(tmp_path / "cfg.json", {"schema_version": 1, "mode": "packs"})
    assert pres.active_mode(path) == "packs"


@pytest.mark.parametrize("mod_overrides", [
    {"file": None},
    {"file": ""},
    {"version": ""},
    {"version": None},
    {"game_build": None},
    {"game_build": "3491796"},
    {"game_build": 0},
    {"sha256": None},
    {"sha256": "abc"},
    {"sha256": "z" * 64},
    {"acceptance_report": None},
    {"acceptance_report": ""},
    {"acceptance_report": "reports/missing.md"},
    {"acceptance_report": "/etc/passwd"},
    {"acceptance_report": "../outside.md"},
    {"accepted_by": None},
    {"accepted_by": "someone"},
    {"accepted_on": None},
    {"accepted_on": ""},
])
def test_static_required_fields_raise(repo, mod_overrides):
    cfg = static_config(mod=static_mod(**mod_overrides))
    path = write_cfg(repo / "production.json", cfg)
    with pytest.raises(pres.PresentationConfigError):
        pres.load_config(path)


def test_static_missing_mod_block_raises(repo):
    cfg = static_config()
    del cfg["mod"]
    path = write_cfg(repo / "production.json", cfg)
    with pytest.raises(pres.PresentationConfigError):
        pres.load_config(path)


def test_valid_static_config_loads_and_header_hash_is_optional(repo):
    path = write_cfg(repo / "production.json", static_config())
    cfg = pres.load_config(path)
    assert cfg["mode"] == "static"
    assert pres.active_mode(path) == "static"
    path2 = write_cfg(repo / "production2.json",
                      static_config(mod=static_mod(header_hash="ab" * 16)))
    assert pres.load_config(path2)["mod"]["header_hash"] == "ab" * 16


# --------------------------------------------------------------------------------- base validation ---
def test_validate_base_entries_packs_mode_is_always_clean(tmp_path):
    legacy_on = [("m27_FOX_presentation_mod_2.3.fbmod", True), ("Mudded Wilson NFL BALL.fbmod", True)]
    packs_cfg = {"schema_version": 1, "mode": "packs"}
    assert pres.validate_base_entries(legacy_on, packs_cfg) == []
    assert pres.validate_base_entries(legacy_on, packs_cfg, mods_dir=tmp_path / "missing") == []


def test_validate_base_entries_packs_mode_refuses_enabled_static_mod():
    packs_cfg = {"schema_version": 1, "mode": "packs",
                 "mod": {"file": "Mu_Presentation.fbmod"}}
    enabled = [("Mu_Presentation.fbmod", True),
               ("m27_FOX_presentation_mod_2.3.fbmod", True)]
    errors = pres.validate_base_entries(enabled, packs_cfg)
    assert errors and "Mu_Presentation.fbmod" in errors[0] and "packs" in errors[0]
    disabled = [("Mu_Presentation.fbmod", False),
                ("m27_FOX_presentation_mod_2.3.fbmod", True)]
    assert pres.validate_base_entries(disabled, packs_cfg) == []
    # A packs config without a mod block (e.g. a minimal fixture) keeps legacy packs behavior.
    assert pres.validate_base_entries(enabled, {"schema_version": 1, "mode": "packs"}) == []


def test_validate_base_entries_accepts_clean_static_base():
    assert pres.validate_base_entries(CLEAN_BASE, static_config()) == []
    assert pres.validate_base_entries(list(reversed(CLEAN_BASE)), static_config()) == []


@pytest.mark.parametrize("legacy", LEGACY_NAMES)
def test_validate_base_entries_rejects_enabled_legacy_group(legacy):
    entries = CLEAN_BASE + [(legacy, True)]
    errors = pres.validate_base_entries(entries, static_config())
    assert any(legacy in e for e in errors), errors


def test_validate_base_entries_rejects_missing_or_disabled_static_mod():
    without = [e for e in CLEAN_BASE if e[0] != "Mu_Presentation.fbmod"]
    errors = pres.validate_base_entries(without, static_config())
    assert any("Mu_Presentation.fbmod" in e for e in errors), errors
    disabled = [(name, False if name == "Mu_Presentation.fbmod" else on) for name, on in CLEAN_BASE]
    errors = pres.validate_base_entries(disabled, static_config())
    assert any("Mu_Presentation.fbmod" in e and "disabled" in e for e in errors), errors


def test_validate_base_entries_checks_mod_file_and_sha(tmp_path):
    good_mods = tmp_path / "Mods"
    good_mods.mkdir()
    (good_mods / "Mu_Presentation.fbmod").write_bytes(MOD_BYTES)
    assert pres.validate_base_entries(CLEAN_BASE, static_config(), mods_dir=good_mods) == []

    # nested Mods/Madden27 copy is found too
    nested = tmp_path / "ModsNested" / "Madden27"
    nested.mkdir(parents=True)
    (nested / "Mu_Presentation.fbmod").write_bytes(MOD_BYTES)
    assert pres.validate_base_entries(CLEAN_BASE, static_config(), mods_dir=nested.parent) == []

    # mismatch
    bad_sha = static_config(mod=static_mod(sha256=OTHER_SHA))
    errors = pres.validate_base_entries(CLEAN_BASE, bad_sha, mods_dir=good_mods)
    assert errors and any("SHA-256 mismatch" in e for e in errors), errors

    # missing mod file
    empty = tmp_path / "EmptyMods"
    empty.mkdir()
    errors = pres.validate_base_entries(CLEAN_BASE, static_config(), mods_dir=empty)
    assert errors and any("not found" in e for e in errors), errors

    # missing mods directory
    errors = pres.validate_base_entries(CLEAN_BASE, static_config(), mods_dir=tmp_path / "NoSuchDir")
    assert errors and any("does not exist" in e for e in errors), errors


# ---------------------------------------------------------------------------------------- check_live ---
def _manager_config(path, base_entries):
    path.write_text(json.dumps({"Games": {"Madden27": {
        "Options": {"SelectedPack": "Default"},
        "Packs": {
            mp.BASE_PACK: mp.format_pack(base_entries),
            "Default": "a.fbmod:True",
        },
    }}}))
    return path


def _mods_dir(path, content=MOD_BYTES):
    nested = path / "Madden27"
    nested.mkdir(parents=True)
    (nested / "Mu_Presentation.fbmod").write_bytes(content)
    return path


def test_check_live_static_clean(repo, monkeypatch, capsys):
    cfg_path = write_cfg(repo / "production.json", static_config())
    mmc_path = _manager_config(repo / "manager_config.json", CLEAN_BASE)
    monkeypatch.setenv("MMC_CONFIG", str(mmc_path))
    mods = _mods_dir(repo / "Mods")
    report = pres.check_live(config_path=cfg_path, mods_dir=mods)
    assert report["ok"] is True
    assert report["mode"] == "static"
    assert report["config_errors"] == []
    assert report["base_pack_errors"] == []
    assert report["validation_errors"] == []
    examples = report["expected_pack_names"]["examples"]
    assert "Mu Static FOX Tier2 Mudded" in examples
    assert "Mu Static SNF Full BCA" in examples
    assert report["expected_pack_names"]["prefix"] == "Mu Static"

    assert pres.main(["check", "--config", str(cfg_path), "--mods-dir", str(mods)]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["ok"] is True and printed["mode"] == "static"


def test_check_live_packs_mode_ignores_legacy_base(repo, monkeypatch):
    cfg_path = write_cfg(repo / "packs.json", {"schema_version": 1, "mode": "packs"})
    base = [("Mu_Presentation.fbmod", False)] + [(n, True) for n in LEGACY_NAMES]
    mmc_path = _manager_config(repo / "manager_config.json", base)
    monkeypatch.setenv("MMC_CONFIG", str(mmc_path))
    report = pres.check_live(config_path=cfg_path)
    assert report["ok"] is True
    assert report["mode"] == "packs"
    assert report["validation_errors"] == []
    examples = report["expected_pack_names"]["examples"]
    assert examples == ["Mu FOX Tier2 Mudded", "Mu SNF Full BCA"]


def test_check_live_static_reports_validation_errors(repo, monkeypatch):
    cfg_path = write_cfg(repo / "production.json", static_config())
    bad_base = [(name, True) for name, _ in CLEAN_BASE]  # legacy mods on
    mmc_path = _manager_config(repo / "manager_config.json", bad_base)
    monkeypatch.setenv("MMC_CONFIG", str(mmc_path))
    report = pres.check_live(config_path=cfg_path, mods_dir=_mods_dir(repo / "Mods"))
    assert report["ok"] is False
    assert report["validation_errors"]
    assert any("m27_FOX_Presentation_mod_2.3.fbmod" in e for e in report["validation_errors"])


def test_check_live_missing_mmc_config_is_reported_not_raised(repo, monkeypatch):
    cfg_path = write_cfg(repo / "packs.json", {"schema_version": 1, "mode": "packs"})

    def fail():
        raise SystemExit("set MMC_CONFIG: found 0 manager_config.json files")

    monkeypatch.setattr(mp, "config_path", fail)
    report = pres.check_live(config_path=cfg_path)
    assert report["ok"] is False
    assert report["base_pack_errors"]
    assert "MMC_CONFIG" in " ".join(report["base_pack_errors"])
    assert report["mode"] == "packs"


def test_check_live_missing_base_pack_is_reported(repo, monkeypatch):
    cfg_path = write_cfg(repo / "packs.json", {"schema_version": 1, "mode": "packs"})
    mmc_path = repo / "manager_config.json"
    mmc_path.write_text(json.dumps({"Games": {"Madden27": {"Packs": {"Default": "a.fbmod:True"}}}}))
    monkeypatch.setenv("MMC_CONFIG", str(mmc_path))
    report = pres.check_live(config_path=cfg_path)
    assert report["ok"] is False
    assert any(mp.BASE_PACK in e for e in report["base_pack_errors"])


def test_check_live_invalid_config_is_reported(repo, monkeypatch):
    cfg_path = write_cfg(repo / "bad.json", {"schema_version": 1, "mode": "bogus"})
    mmc_path = _manager_config(repo / "manager_config.json", CLEAN_BASE)
    monkeypatch.setenv("MMC_CONFIG", str(mmc_path))
    report = pres.check_live(config_path=cfg_path)
    assert report["ok"] is False
    assert report["mode"] is None
    assert report["config_errors"]
    assert "bogus" in " ".join(report["config_errors"])


# ----------------------------------------------------------------------------------------------- CLI ---
def test_cli_show_prints_active_config(repo, capsys):
    path = write_cfg(repo / "production.json", static_config())
    assert pres.main(["show", "--config", str(path)]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["mode"] == "static"
    assert printed["mod"]["file"] == "Mu_Presentation.fbmod"


def test_cli_show_invalid_config_exits_nonzero_with_error(tmp_path, capsys):
    path = write_cfg(tmp_path / "bad.json", {"schema_version": 1, "mode": "nope"})
    assert pres.main(["show", "--config", str(path)]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "presentation:" in captured.err
    assert "nope" in captured.err


def test_cli_check_invalid_config_exits_2_and_prints_report(repo, monkeypatch, capsys):
    cfg_path = write_cfg(repo / "bad.json", {"schema_version": 1, "mode": "nope"})
    mmc_path = _manager_config(repo / "manager_config.json", CLEAN_BASE)
    monkeypatch.setenv("MMC_CONFIG", str(mmc_path))
    assert pres.main(["check", "--config", str(cfg_path)]) == 2
    captured = capsys.readouterr()
    printed = json.loads(captured.out)
    assert printed["ok"] is False and printed["config_errors"]
    assert "presentation:" in captured.err


def test_cli_check_missing_mmc_config_exits_1(repo, monkeypatch, capsys):
    cfg_path = write_cfg(repo / "packs.json", {"schema_version": 1, "mode": "packs"})

    def fail():
        raise SystemExit("set MMC_CONFIG: found 0 manager_config.json files")

    monkeypatch.setattr(mp, "config_path", fail)
    assert pres.main(["check", "--config", str(cfg_path)]) == 1
    printed = json.loads(capsys.readouterr().out)
    assert printed["ok"] is False and printed["base_pack_errors"]
