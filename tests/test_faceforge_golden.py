"""Golden tests for the FaceForge extraction (W1).

The fixture ``test_faceforge_golden.json`` was captured from the pre-extraction
implementation (tools/likeness.py + headshots/style.py + headshots/beauty_types.py
+ headshots/likeness_hair.py) before any file moved. The tests assert the
prompt bytes, beauty phrases/weights and hair tables survived unchanged.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from faceforge import beauty, compiler, hair, style
from faceforge import cli as faceforge_cli
from tools import likeness as shim_likeness

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = json.loads(Path(__file__).with_name("test_faceforge_golden.json").read_text(
    encoding="utf-8"))


def test_beauty_phrases_and_weights_are_byte_identical():
    assert beauty.TYPES == FIXTURE["beauty_types"]
    for name, spec in FIXTURE["beauty_types"].items():
        for field in ("phrase", "symmetry", "expression", "makeup", "weight", "bias"):
            assert beauty.TYPES[name][field] == spec[field]


def test_hair_tables_are_byte_identical():
    assert hair.HAIR_STYLES == FIXTURE["hair_styles"]
    assert {key: list(value) for key, value in hair.HAIR_AGE_GATE.items()} == \
        FIXTURE["hair_age_gate"]
    assert sorted(hair.BALD_STYLES) == FIXTURE["bald_styles"]


def test_style_settings_line_unchanged():
    assert style.settings_line() == FIXTURE["settings_line"]


@pytest.mark.parametrize("case", FIXTURE["style_cases"], ids=lambda c: c["name"])
def test_style_prompt_bytes_identical(case):
    assert style.build_prompt(case["subject"], **case["kwargs"]) == case["expected"]


@pytest.mark.parametrize("case", FIXTURE["cases"], ids=lambda c: c["name"])
def test_golden_prompt_bytes_identical(case):
    meta = compiler.draw(**case["draw"])
    for field, expected in case["expected_fields"].items():
        assert meta[field] == expected, field
    assert meta["anchors"] == case["expected_anchors"]
    assert compiler.subject(
        meta,
        role=case["prompt"].get("role"),
        race_in_prompt=case["prompt"].get("race_in_prompt", True),
    ) == case["expected_subject"]
    assert compiler.prompt(meta, **case["prompt"]) == case["expected_prompt"]


def test_compatibility_shim_shares_compiler_state():
    assert shim_likeness is compiler
    assert shim_likeness.draw("crawford", persona="man", age=27) == \
        compiler.draw("crawford", persona="man", age=27)


def _cli(module: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", module, *args],
                          capture_output=True, text=True, cwd=ROOT)


CLI_CASES = [
    ["prompt", "--slug", "crawford", "--persona", "man", "--age", "27"],
    ["prompt", "--slug", "sadie", "--persona", "woman", "--age", "24",
     "--beauty", "soft_pretty"],
    ["prompt", "--slug", "lin", "--persona", "woman", "--age", "20",
     "--race", "east-asian", "--beauty", "east_asian"],
    ["prompt", "--slug", "baddie4_07", "--persona", "woman", "--age", "20",
     "--race", "latino", "--beauty", "latina", "--framing", "collarbone"],
    ["prompt", "--slug", "tonya", "--persona", "woman", "--age", "43",
     "--attr", "8", "--pin", "hair_length=long", "--pin", "hair_style=a sleek low ponytail",
     "--pin", "hair_color=auburn", "--race", "black-american"],
    ["prompt", "--slug", "v", "--persona", "woman", "--age", "30",
     "--race", "black-american", "--variants", "3", "--vary", "hair_style"],
    ["draft", "--slug", "crawford", "--persona", "man", "--age", "27"],
]


@pytest.mark.parametrize("args", CLI_CASES, ids=lambda a: "-".join(a[:5]))
def test_faceforge_cli_and_tools_likeness_agree_byte_for_byte(args):
    new = _cli("faceforge.cli", *args)
    old = _cli("tools.likeness", *args)
    assert new.returncode == 0, new.stderr
    assert old.returncode == 0, old.stderr
    assert new.stdout == old.stdout


def test_faceforge_cli_prompt_matches_pre_move_golden():
    case = next(c for c in FIXTURE["cases"] if c["name"] == "sadie-soft-pretty")
    result = _cli("faceforge.cli", "prompt", "--slug", "sadie", "--persona", "woman",
                  "--age", "24", "--beauty", "soft_pretty")
    assert result.returncode == 0, result.stderr
    assert result.stdout == case["expected_prompt"] + "\n"


def test_cli_help_lists_beauty_and_identity_pack():
    result = _cli("faceforge.cli", "draft", "--help")
    assert result.returncode == 0
    assert "--beauty" in result.stdout
    assert "--identity-pack" in result.stdout


def test_identity_pack_flag_writes_metadata_and_keeps_draft_output(tmp_path):
    out_dir = tmp_path / "pack"
    with_flag = _cli("faceforge.cli", "draft", "--slug", "sadie", "--persona", "woman",
                     "--age", "24", "--beauty", "soft_pretty",
                     "--identity-pack", str(out_dir))
    plain = _cli("faceforge.cli", "draft", "--slug", "sadie", "--persona", "woman",
                 "--age", "24", "--beauty", "soft_pretty")
    assert with_flag.returncode == 0, with_flag.stderr
    assert with_flag.stdout == plain.stdout
    manifest = json.loads((out_dir / "identity.json").read_text())
    assert manifest["identity_id"] == "sadie"
    assert manifest["schema_version"] == 1
    assert manifest["provenance"] == "generated"
    assert manifest["renderer"] == "faceforge"
    assert manifest["seed"] == "sadie"
    assert manifest["created_at"].endswith("Z")
    for name in ("skin.json", "hair.json", "head_manifest.json"):
        assert (out_dir / name).is_file()
        json.loads((out_dir / name).read_text())


def test_no_forbidden_imports_in_standalone_packages():
    pattern = re.compile(
        r"^\s*(?:from|import)\s+(headshots|tools|swapforge|newsroom|pipeline|"
        r"engines|server|db|MuPhone)\b", re.MULTILINE)
    for package in ("faceforge", "forgecore"):
        for path in sorted((ROOT / package).glob("*.py")):
            text = path.read_text(encoding="utf-8")
            match = pattern.search(text)
            assert not match, f"{path.relative_to(ROOT)}: {match.group(0).strip()}"
