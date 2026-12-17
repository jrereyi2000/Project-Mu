"""Tests for appearance_packets ingest route/model provenance and character_sheets record (F4)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest import mock

from PIL import Image

import tools.appearance_packets as ap
import tools.character_sheets as cs


def build_tree(tmp_path: Path):
    app = tmp_path / "appearances"
    prompts = app / "prompts"
    prompts.mkdir(parents=True)
    (prompts / "01_base.txt").write_text("plain prompt\n", encoding="utf-8")
    character = app / "characters" / "tester"
    (character / "inputs").mkdir(parents=True)
    (character / "inputs" / "base.png").write_bytes(b"x")
    manifest = {
        "slug": "tester",
        "display_name": "Tester",
        "scope": "portrait",
        "base": "inputs/base.png",
        "base_label": "20s",
        "ages": [{"label": "20s", "age": 22}],
    }
    (character / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    drops = app / "_drops"
    drops.mkdir(parents=True)
    Image.new("RGBA", (8, 8), (255, 0, 0, 255)).save(
        drops / "tester_base_20s.png", format="PNG"
    )
    return app, prompts, character, drops


def _record_cmd(calls):
    assert len(calls) == 1
    cmd, kwargs = calls[0]
    assert cmd[:4] == [sys.executable, "-m", "tools.character_sheets", "record"]
    assert kwargs["check"] is False
    run = cmd[cmd.index("--run") + 1]
    model = cmd[cmd.index("--model") + 1]
    return cmd, run, model


def test_ingest_route_comfyui_records_comfyui_route_and_not_nano_banana(tmp_path, monkeypatch):
    app, prompts, character, drops = build_tree(tmp_path)
    monkeypatch.setattr(cs, "APP", app)
    monkeypatch.setattr(cs, "PROMPTS", prompts)
    monkeypatch.setattr(ap, "ROOT", app.parent)
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append((cmd, kwargs))
        return mock.Mock(returncode=0)

    monkeypatch.setattr(ap.subprocess, "run", fake_run)
    rc = ap.main(["ingest", "--dir", str(drops), "--route", "comfyui"])
    assert rc == 0
    _cmd, run, model = _record_cmd(calls)
    assert run == "comfyui"
    assert model == "local-comfyui-edit"
    assert model != "nano-banana-3"
    assert (character / "sheet" / "tester_base_20s.png").exists()


def test_ingest_route_defaults_to_comfyui(tmp_path, monkeypatch):
    app, prompts, _character, drops = build_tree(tmp_path)
    monkeypatch.setattr(cs, "APP", app)
    monkeypatch.setattr(cs, "PROMPTS", prompts)
    monkeypatch.setattr(ap, "ROOT", app.parent)
    calls = []
    monkeypatch.setattr(
        ap.subprocess, "run",
        lambda cmd, **kwargs: calls.append((cmd, kwargs)) or mock.Mock(returncode=0),
    )
    assert ap.main(["ingest", "--dir", str(drops)]) == 0
    _cmd, run, model = _record_cmd(calls)
    assert (run, model) == ("comfyui", "local-comfyui-edit")


def test_ingest_route_maps_agy_and_codex_models(tmp_path, monkeypatch):
    for route, expected_model in (("agy", "nano-banana-3"), ("codex", "codex-image")):
        case_dir = tmp_path / route
        app, prompts, _character, drops = build_tree(case_dir)
        monkeypatch.setattr(cs, "APP", app)
        monkeypatch.setattr(cs, "PROMPTS", prompts)
        monkeypatch.setattr(ap, "ROOT", app.parent)
        calls = []
        monkeypatch.setattr(
            ap.subprocess, "run",
            lambda cmd, **kwargs: calls.append((cmd, kwargs)) or mock.Mock(returncode=0),
        )
        assert ap.ingest(drops, route=route) == 0
        _cmd, run, model = _record_cmd(calls)
        assert (run, model) == (route, expected_model)


def test_ingest_rejects_unknown_route(tmp_path, monkeypatch):
    app, prompts, _character, drops = build_tree(tmp_path)
    monkeypatch.setattr(cs, "APP", app)
    monkeypatch.setattr(cs, "PROMPTS", prompts)
    monkeypatch.setattr(ap.subprocess, "run", mock.Mock(side_effect=AssertionError("called")))
    try:
        ap.ingest(drops, route="web")
    except SystemExit as exc:
        assert "unknown ingest route" in str(exc)
    else:
        raise AssertionError("unknown route should fail")


def test_record_uses_route_model_and_preserves_existing_status_entries(tmp_path, monkeypatch):
    app, prompts, character, _drops = build_tree(tmp_path)
    monkeypatch.setattr(cs, "APP", app)
    monkeypatch.setattr(cs, "PROMPTS", prompts)
    sheet = character / "sheet"
    sheet.mkdir(parents=True)
    Image.new("RGBA", (8, 8), (255, 0, 0, 255)).save(sheet / "tester_base_20s.png", format="PNG")
    existing = {
        "old_job": {
            "model": "nano-banana-3",
            "run": "wave-1",
            "output_sha256": "abc123",
            "recorded_at": "2026-12-14T01:28:44+00:00",
        }
    }
    status_path = character / "status.json"
    status_path.write_text(json.dumps(existing, indent=2) + "\n", encoding="utf-8")
    before_old = json.dumps(existing["old_job"], sort_keys=True)

    assert cs.main(["record", "--character", "tester", "--job", "base_20s",
                    "--run", "comfyui"]) == 0
    status = json.loads(status_path.read_text(encoding="utf-8"))
    assert json.dumps(status["old_job"], sort_keys=True) == before_old
    assert status["base_20s"]["run"] == "comfyui"
    assert status["base_20s"]["model"] == "local-comfyui-edit"

    assert cs.main(["record", "--character", "tester", "--job", "base_20s",
                    "--run", "agy"]) == 0
    assert json.loads(status_path.read_text(encoding="utf-8"))["base_20s"]["model"] == "nano-banana-3"

    assert cs.main(["record", "--character", "tester", "--job", "base_20s",
                    "--run", "codex", "--model", "codex-custom"]) == 0
    assert json.loads(status_path.read_text(encoding="utf-8"))["base_20s"]["model"] == "codex-custom"

    try:
        cs.main(["record", "--character", "tester", "--job", "base_20s",
                 "--run", "web"])
    except SystemExit as exc:
        assert "--model" in str(exc)
    else:
        raise AssertionError("unknown run without --model should fail")
