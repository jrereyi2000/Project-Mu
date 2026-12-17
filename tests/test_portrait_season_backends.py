"""Offline synthetic tests for seasonal portrait prompts and backend adapters
(SEASONAL_PORTRAIT_PLAN.md §4, U3).

No live DB, no external network, no paid API, no live image generation: fake
command scripts in tmp dirs and a local ThreadingHTTPServer on 127.0.0.1 only.
"""
from __future__ import annotations

import ast
import base64
import hashlib
import io
import json
import os
import re
import socket
import sys
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from PIL import Image

from headshots.portraits import season_backends as sb
from headshots.portraits import season_prompts as sp

BRAND_TOKENS = [
    "nike", "adidas", "gucci", "louis vuitton", "rolex", "cartier", "patek",
    "tiffany", "chanel", "hermes", "versace", "dior", "puma", "jordan", "gatorade",
    "johnny dang", "johnny", "dang",
]


def png_bytes(size=(64, 64), color=(200, 40, 40, 255), mode="RGBA") -> bytes:
    img = Image.new(mode, size, color if mode == "RGBA" else color[:3])
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def image_info(data: bytes):
    img = Image.open(io.BytesIO(data))
    img.load()
    return img.format, img.mode, img.size, img.getpixel((0, 0))


# --- prompt fixtures ------------------------------------------------------------------------------
def full_prompt_specs():
    return [
        {
            "kind": "jersey",
            "rule": "JERSEY_CHANGE",
            "reason": "team_changed",
            "pass_seed": 11,
            "lock_jersey": {"team": "PHI", "number": 11},
            "preserve": ["face", "skin_tone", "expression", "background_or_alpha",
                         "donor_plate_pixels_bit_exact"],
            "negative": ["no logos or brand names", "no face change unless requested"],
            "template": "jersey_splice",
            "mode": "head_only_donor_plate_splice",
            "from_team": "CAR",
            "from_number": 18,
            "to_team": "PHI",
            "to_number": 11,
        },
        {
            "kind": "hair",
            "rule": "HAIR_LENGTH_STEP",
            "reason": "probability_gate_hit",
            "pass_seed": 12,
            "lock_jersey": {"team": "PHI", "number": 11},
            "preserve": ["face", "skin_tone", "expression", "background_or_alpha",
                         "hair_texture"],
            "negative": ["no extra jewelry unless requested"],
            "template": "hair_edit",
            "from": {"hair_texture": "coily", "hair_length": "short",
                     "hair_style": "short locs", "hair_color": "black"},
            "to": {"hair_texture": "coily", "hair_length": "medium",
                   "hair_style": "locs pulled back", "hair_color": "black"},
        },
        {
            "kind": "facial_hair",
            "rule": "FACIAL_STEP",
            "reason": "probability_gate_hit",
            "pass_seed": 13,
            "lock_jersey": {"team": "PHI", "number": 11},
            "preserve": ["face", "skin_tone", "expression", "background_or_alpha"],
            "negative": ["no hair change unless requested"],
            "template": "facial_hair_edit",
            "from": "stubble",
            "to": "short_beard",
        },
        {
            "kind": "jewelry",
            "rule": "JEWELRY_REROLL",
            "reason": "reroll_drawn",
            "pass_seed": 14,
            "lock_jersey": {"team": "PHI", "number": 11},
            "preserve": ["face", "skin_tone", "expression", "background_or_alpha",
                         "collar", "NFL shield", "plate_pixels"],
            "negative": ["no extra jewelry unless requested"],
            "template": "jewelry_edit",
            "tier": 2,
            "from": ["thin silver chain"],
            "to": ["gold chain with small pendant", "team-color wristband"],
        },
        {
            "kind": "age_up",
            "rule": "AGE_UP_FULL",
            "reason": "threshold_crossed",
            "pass_seed": 15,
            "lock_jersey": {"team": "PHI", "number": 11},
            "preserve": ["face", "skin_tone", "expression", "background_or_alpha"],
            "negative": ["no chained incremental aging", "no face replacement"],
            "template": "03_age_face.txt",
            "from_base": True,
            "base_reference": "data/portraits/pg1325/normalized.png",
            "target_age": 32,
            "total_delta": 10,
            "base_age": 22,
        },
    ]


def full_plan():
    before = {
        "hair_texture": "coily", "hair_length": "short", "hair_style": "short locs",
        "hair_color": "black", "facial_hair": "stubble", "jewelry": ["thin silver chain"],
        "age": 31,
    }
    after = {
        "hair_texture": "coily", "hair_length": "medium", "hair_style": "locs pulled back",
        "hair_color": "black", "facial_hair": "short_beard",
        "jewelry": ["gold chain with small pendant", "team-color wristband"], "age": 32,
    }
    specs = full_prompt_specs()
    passes = []
    for order, spec in enumerate(specs, start=1):
        entry = {key: value for key, value in spec.items() if key not in (
            "pass_seed", "lock_jersey", "preserve", "negative", "template",
        )}
        entry["order"] = order
        passes.append(entry)
    return {
        "season": 2035,
        "player_key": "pg1325",
        "seed": 12345,
        "appearance_before": before,
        "appearance_after": after,
        "plan": {
            "jersey": {"changed": True, "from_team": "CAR", "to_team": "PHI",
                       "from_number": 18, "number": 11},
            "hair": {"action": "length_step",
                     "from": specs[1]["from"], "to": specs[1]["to"]},
            "facial_hair": {"action": "step_up", "from": "stubble", "to": "short_beard"},
            "jewelry": {"action": "reroll", "tier": 2,
                        "from": ["thin silver chain"],
                        "to": ["gold chain with small pendant", "team-color wristband"]},
            "age_up": {"action": "full", "rule": "AGE_UP_FULL", "from_age": 31,
                       "to_age": 32, "threshold_age": 32, "from_base": True,
                       "base_age": 22, "target_age": 32, "total_delta": 10,
                       "base_reference": "data/portraits/pg1325/normalized.png",
                       "prompt_template": "03_age_face.txt"},
        },
        "passes": passes,
        "prompts": specs,
        "route_order": ["codex", "antigravity", "comfyui"],
    }


CONTEXT = {
    "player_key": "pg1325",
    "name": "Jalen Coker",
    "position": "WR",
    "team": "PHI",
    "jersey_number": 11,
    "team_colors": "midnight green and silver",
    "age": 32,
    "base_age": 22,
}


# --- prompt tests ---------------------------------------------------------------------------------
def test_all_pass_prompts_render_with_preserve_negative_and_no_unfilled_slots():
    plan = full_plan()
    rendered = sp.render_pass_prompts(plan, context=CONTEXT)
    assert [entry["kind"] for entry in rendered] == [
        "jersey", "hair", "facial_hair", "jewelry", "age_up",
    ]
    assert len(rendered) == len(plan["passes"])
    for entry in rendered:
        assert set(entry) == {"kind", "template", "prompt", "prompt_sha256"}
        prompt = entry["prompt"]
        assert not sp.SLOT_RE.search(prompt), f"unfilled slot in {entry['kind']} prompt"
        assert "{" not in prompt and "}" not in prompt
        assert entry["prompt_sha256"] == sp.prompt_sha256(prompt)
        assert entry["prompt_sha256"] == hashlib.sha256(prompt.encode("utf-8")).hexdigest()
        low = prompt.lower()
        # Strict preserve language.
        assert "preserve the face, skin tone, expression, and transparent background/alpha" in low
        # Negative list language.
        assert "no logos, brand names" in low
        assert "no extra jewelry unless explicitly requested" in low
        assert "no hair change unless explicitly requested" in low
        assert "no facial-hair change unless explicitly requested" in low
        assert "no face change" in low
        assert "no text" in low and "watermark" in low
    rendered_again = sp.render_pass_prompts(plan, context=CONTEXT)
    assert rendered_again == rendered


def test_pass_specific_prompt_content_from_to_and_templates():
    plan = full_plan()
    rendered = {entry["kind"]: entry for entry in sp.render_pass_prompts(plan, context=CONTEXT)}

    jersey = rendered["jersey"]
    assert jersey["template"] == "jersey_splice"
    p = jersey["prompt"]
    assert "head-only" in p.lower()
    assert "donor jersey plate" in p.lower()
    assert "bit-exact" in p.lower()
    assert "collar" in p.lower() and "NFL shield" in p
    assert "from jersey CAR number 18 to jersey PHI number 11" in p
    assert "midnight green and silver" in p
    assert "never guess" in p.lower()
    assert "number 11" in p

    hair = rendered["hair"]
    assert hair["template"] == "hair_edit"
    p = hair["prompt"]
    assert "from texture: coily; length: short; style: short locs; color: black" in p
    assert "to texture: coily; length: medium; style: locs pulled back; color: black" in p
    assert "hair texture invariant at coily" in p

    facial = rendered["facial_hair"]
    assert facial["template"] == "facial_hair_edit"
    p = facial["prompt"]
    assert "from stubble to short_beard" in p
    assert "grey" in p.lower() and "age-up pass" in p.lower()
    assert "preserve the face" in p.lower()

    jewelry = rendered["jewelry"]
    assert jewelry["template"] == "jewelry_edit"
    p = jewelry["prompt"]
    assert "tier 2" in p.lower()
    assert "thin silver chain" in p
    assert "gold chain with small pendant" in p
    assert "team-color wristband" in p
    assert "silver and gold are the same tier" in p.lower()
    assert "metal is not a tier" in p.lower()
    assert "collar, nfl shield, and donor plate pixels untouched" in p.lower()
    assert "no brand names, logos" in p.lower()

    age = rendered["age_up"]
    assert age["template"] == "03_age_face.txt"
    p = age["prompt"]
    assert "age 22" in p
    assert "approximately 32 years old" in p
    assert "total age delta of 10 years from the immutable base" in p
    assert "never chain or stack incremental aging" in p
    assert "facial structure, eye shape and spacing, nose, jawline, expression, and skin tone" in p
    assert "31 years" not in p


def test_canonical_sheet_age_up_references_approved_sheet_not_new_face():
    sheet = "docs/canonical_profiles/appearances/characters/crawford/previews/crawford_base_30s.webp"
    plan = {
        "appearance_before": {},
        "appearance_after": {"age": 32},
        "plan": {"age_up": {
            "action": "canonical_sheet", "rule": "AGE_UP_CANONICAL_SHEET",
            "from_age": 31, "to_age": 32, "threshold_age": 32,
            "base_age": 22, "target_age": 32, "total_delta": 10,
            "sheet": sheet, "sheet_label": "30s",
        }},
        "passes": [{
            "kind": "age_up", "rule": "AGE_UP_CANONICAL_SHEET", "action": "canonical_sheet",
            "target_age": 32, "total_delta": 10, "from_base": True, "order": 1,
        }],
        "prompts": [{
            "kind": "age_up", "rule": "AGE_UP_CANONICAL_SHEET",
            "template": "canonical_sheet_stage", "sheet": sheet, "sheet_label": "30s",
        }],
    }
    rendered = sp.render_pass_prompts(plan, context={"name": "George Crawford", "position": "QB"})
    assert len(rendered) == 1
    entry = rendered[0]
    assert entry["kind"] == "age_up"
    assert entry["template"] == "canonical_sheet_stage"
    p = entry["prompt"]
    assert sheet in p
    assert "do not generate a new face" in p.lower()
    assert "approved canonical appearance sheet" in p.lower()
    assert "label 30s" in p
    assert "31 years" not in p
    # Pass-only plan still derives the canonical sheet template and path.
    pass_only = {k: v for k, v in plan.items() if k != "prompts"}
    rendered_passes = sp.render_pass_prompts(pass_only, context={"age": 32})
    assert rendered_passes[0]["template"] == "canonical_sheet_stage"
    assert sheet in rendered_passes[0]["prompt"]


def test_prompts_contain_no_brand_names_in_templates_data_or_rendered():
    data = json.dumps({
        "templates": sp.TEMPLATES,
        "negative": sp.NEGATIVE_LIST,
        "tiers": sp.JEWELRY_TIER_GUIDANCE,
    }).lower()
    for token in BRAND_TOKENS:
        assert token not in data, f"brand token {token!r} leaked into prompt data"
    plan = full_plan()
    for entry in sp.render_pass_prompts(plan, context=CONTEXT):
        low = entry["prompt"].lower()
        for token in BRAND_TOKENS:
            assert token not in low, f"brand token {token!r} leaked into {entry['kind']} prompt"


def test_template_for_and_unknown_kind_and_missing_slots_refused():
    for kind in ("base", "jersey", "hair", "facial_hair", "jewelry", "age_up"):
        template = sp.template_for(kind)
        assert isinstance(template, str) and template.strip()
    assert "{SHEET}" in sp.template_for("canonical_sheet_stage")
    with pytest.raises(ValueError):
        sp.template_for("not_a_kind")
    with pytest.raises(ValueError):
        sp.build_pass_prompt("not_a_kind")
    with pytest.raises(ValueError):
        sp.build_pass_prompt({"kind": "hair", "from": {"hair_texture": "coily",
                                                       "hair_length": "short",
                                                       "hair_style": "short locs"}})
    with pytest.raises(ValueError):
        sp.build_pass_prompt({"kind": "facial_hair", "from": "stubble"})
    with pytest.raises(ValueError):
        sp.build_pass_prompt({"kind": "jewelry", "tier": 1, "from": []})
    with pytest.raises(ValueError):
        sp.build_pass_prompt({"kind": "jewelry", "tier": 1, "to": ["thin silver chain"]})
    with pytest.raises(ValueError):
        sp.build_pass_prompt({"kind": "age_up"})
    with pytest.raises(ValueError):
        sp.build_pass_prompt({"kind": "age_up", "target_age": 32})  # no delta/base
    with pytest.raises(ValueError):
        sp.build_pass_prompt({"kind": "age_up", "target_age": 32, "total_delta": 10,
                              "base_age": 22, "from_age": 31, "template": "canonical_sheet_stage"})
    with pytest.raises(ValueError):
        sp.build_pass_prompt({"kind": "jersey", "to_team": "PHI"})  # missing number
    with pytest.raises(ValueError):
        sp.build_pass_prompt({"kind": "hair", "from": {"hair_texture": "coily", "hair_length": "short",
                                                       "hair_style": "short locs"},
                              "to": {"hair_texture": "straight", "hair_length": "short",
                                     "hair_style": "short"}})  # texture invariant
    with pytest.raises(ValueError):
        sp.render_pass_prompts({"passes": [{"kind": "bogus"}]})


def test_explicit_kind_string_with_context_before_after_and_optional_base_profile():
    hair = sp.build_pass_prompt(
        "hair",
        before={"hair_texture": "wavy", "hair_length": "short",
                "hair_style": "short wavy hair", "hair_color": "brown"},
        after={"hair_texture": "wavy", "hair_length": "medium",
               "hair_style": "medium wavy hair", "hair_color": "brown"},
    )
    assert "short wavy hair" in hair and "medium wavy hair" in hair
    assert "hair texture invariant at wavy" in hair

    facial = sp.build_pass_prompt("facial_hair", before="clean", after="stubble")
    assert "from clean to stubble" in facial

    jewelry = sp.build_pass_prompt("jewelry", tier=1, before=[], after=["thin gold chain"])
    assert "from none to thin gold chain" in jewelry

    age = sp.build_pass_prompt("age_up", context={"age": 32, "base_age": 22})
    assert "approximately 32 years old" in age
    assert "total age delta of 10 years" in age
    assert "immutable base portrait at age 22" in age

    jersey = sp.build_pass_prompt(
        "jersey",
        context={"team": "PHI", "jersey_number": 11, "team_colors": ["#004C54", "#A5ACAF"]},
    )
    assert "PHI" in jersey and "number 11" in jersey
    assert "#004C54 and #A5ACAF" in jersey
    # No colors in context: donor plate is authoritative, colors never invented.
    jersey_no_colors = sp.build_pass_prompt("jersey", context={"team": "PHI", "jersey_number": 11})
    assert "never guessed" in jersey_no_colors
    assert "exact team colors shown on the donor jersey plate" in jersey_no_colors

    base_default = sp.build_pass_prompt("base", context={"name": "Jalen Coker", "position": "WR"})
    assert "Jalen Coker (WR)" in base_default
    assert "Profile notes: none provided" in base_default
    base_profile = sp.build_pass_prompt(
        "base",
        context={"name": "Jalen Coker", "position": "WR"},
        profile={"look": "short coily hair", "skin": "deep brown"},
    )
    assert "look: short coily hair; skin: deep brown" in base_profile
    assert sp.SLOT_RE.search(base_profile) is None


# --- fake command scripts -------------------------------------------------------------------------
def write_script(tmp_path: Path, name: str, body: str) -> Path:
    path = tmp_path / name
    path.write_text(body, encoding="utf-8")
    return path


def script_command(script: Path) -> list[str]:
    return [sys.executable, str(script)]


CODEX_SUCCESS_BODY = """
import base64, json, os, pathlib, sys, time
out_dir = pathlib.Path(os.environ["MU_PORTRAIT_OUT_DIR"])
work_dir = pathlib.Path(os.environ["MU_PORTRAIT_WORK_DIR"])
# Dump metering info for assertions.
meter = {
    "model": os.environ.get("MU_PORTRAIT_MODEL"),
    "args": sys.argv[1:],
    "prompt": (work_dir / "prompt.txt").read_text(encoding="utf-8"),
    "refs": [p for p in os.environ.get("MU_PORTRAIT_REF_PATHS", "").split(os.pathsep) if p],
    "env_has_paid": any(k in os.environ for k in ("GEMINI_API_KEY", "OPENAI_API_KEY", "GOOGLE_API_KEY")),
}
(work_dir / "meter.json").write_text(json.dumps(meter), encoding="utf-8")
# An older image then the newest chosen output.
(out_dir / "older.png").write_bytes(base64.b64decode("__OLD_B64__"))
time.sleep(0.02)
newest = pathlib.Path(os.environ.get("MU_PORTRAIT_OUTPUT_PATH") or (out_dir / "newest.png"))
newest.write_bytes(base64.b64decode("__NEW_B64__"))
"""


def codex_script(tmp_path: Path, *, new_png: bytes | None = None, old_png: bytes | None = None) -> Path:
    old_b64 = base64.b64encode(old_png or png_bytes(color=(1, 2, 3, 255))).decode()
    new_b64 = base64.b64encode(new_png or png_bytes(color=(9, 8, 7, 255))).decode()
    return write_script(
        tmp_path,
        "fake_codex.py",
        CODEX_SUCCESS_BODY.replace("__OLD_B64__", old_b64).replace("__NEW_B64__", new_b64),
    )


def make_request(tmp_path: Path, *, ref: bytes | None = None, seed: int | None = 77,
                 kind: str = "hair") -> sb.PortraitRequest:
    refs = [ref if ref is not None else png_bytes(color=(50, 60, 70, 255))]
    return sb.PortraitRequest(
        kind=kind,
        prompt="Edit only the hair. Preserve the face, skin tone, expression, and background alpha.",
        ref_images=refs,
        size=(896, 1152),
        seed=seed,
    )


# --- Codex primary tests --------------------------------------------------------------------------
def test_codex_primary_fake_command_returns_rgba_newest_and_meters(tmp_path):
    out_dir = tmp_path / "codex_out"
    out_dir.mkdir()
    # Pre-existing old image must be ignored.
    (out_dir / "pre_existing.png").write_bytes(png_bytes(color=(250, 250, 250, 255)))
    old = png_bytes(color=(11, 11, 11, 255))
    new = png_bytes(color=(22, 33, 44, 255))
    script = codex_script(tmp_path, new_png=new, old_png=old)
    config = {"command": script_command(script), "out_dir": str(out_dir), "timeout": 10}
    backend = sb.CodexSubscriptionBackend(config)
    assert backend.name == "codex"
    assert backend.available(config) is True
    assert backend.model_for(config) == "gpt-image-2.5-sunburst"
    request = make_request(tmp_path, kind="base")
    data, provenance = sb.generate_with_fallback(
        request, route_order=["codex"], configs={"codex": config})
    fmt, mode, size, pixel = image_info(data)
    assert fmt == "PNG" and mode == "RGBA"
    assert pixel == (22, 33, 44, 255)
    assert data == new  # already RGBA PNG, exact bytes returned
    assert provenance["route"] == "codex"
    assert provenance["backend"] == "codex"
    assert provenance["model"] == "gpt-image-2.5-sunburst"
    assert provenance["seed"] == 77
    assert provenance["prompt_sha256"] == sp.prompt_sha256(request.prompt)
    assert provenance["ref_image_sha256"] == hashlib.sha256(request.ref_images[0]).hexdigest()
    assert provenance["size"] == [896, 1152]
    assert provenance["config_sha256"] == sb.config_sha256(config)
    assert provenance["attempts"] == [{"route": "codex", "ok": True}]
    meter = json.loads(next(out_dir.rglob("meter.json")).read_text())
    assert meter["model"] == "gpt-image-2.5-sunburst"
    assert meter["args"][-2:] == ["--prompt", request.prompt]
    assert len(meter["refs"]) == 1 and Path(meter["refs"][0]).read_bytes() == request.ref_images[0]
    assert meter["prompt"].strip() == request.prompt
    assert meter["env_has_paid"] is False


def test_codex_exact_output_path_and_resize_option(tmp_path):
    out_dir = tmp_path / "codex_out"
    out_dir.mkdir()
    rgb = png_bytes(size=(32, 40), color=(120, 30, 200, 255), mode="RGB")
    script = codex_script(tmp_path, new_png=rgb)
    config = {
        "command": script_command(script),
        "out_dir": str(out_dir),
        "output_path": "exact.png",
        "resize_to_request": True,
        "timeout": 10,
    }
    request = sb.PortraitRequest(
        kind="base", prompt="Create a clean media-day headshot.", ref_images=[], size=(64, 80), seed=5,
    )
    data, prov = sb.generate_with_fallback(
        request, route_order=["codex"], configs={"codex": config})
    fmt, mode, size, pixel = image_info(data)
    assert fmt == "PNG" and mode == "RGBA"
    assert size == (64, 80)
    assert prov["model"] == "gpt-image-2.5-sunburst"


def test_codex_timeout_error_invalid_image_and_missing_config(tmp_path):
    out_dir = tmp_path / "codex_out"
    out_dir.mkdir()
    request = make_request(tmp_path, kind="base")

    missing = sb.CodexSubscriptionBackend({})
    assert missing.available({}) is False
    with pytest.raises(sb.SeasonBackendError):
        missing.generate(request)

    missing_out = sb.CodexSubscriptionBackend({"command": script_command(codex_script(tmp_path))})
    assert missing_out.available({}) is False
    with pytest.raises(sb.SeasonBackendError):
        missing_out.generate(request)

    # Nonzero exit.
    fail_script = write_script(tmp_path, "fail.py", "import sys\nsys.stderr.write('boom')\nsys.exit(3)\n")
    fail_cfg = {"command": script_command(fail_script), "out_dir": str(out_dir), "timeout": 5}
    with pytest.raises(sb.SeasonBackendError) as exc:
        sb.CodexSubscriptionBackend(fail_cfg).generate(request)
    assert "boom" in str(exc.value) or "status 3" in str(exc.value)

    # Timeout.
    sleep_script = write_script(tmp_path, "sleep.py", "import time\ntime.sleep(5)\n")
    timeout_cfg = {"command": script_command(sleep_script), "out_dir": str(out_dir), "timeout": 0.25}
    with pytest.raises(sb.SeasonBackendError) as exc:
        sb.CodexSubscriptionBackend(timeout_cfg).generate(request)
    assert "timed out" in str(exc.value)

    # Invalid image bytes.
    invalid_script = write_script(
        tmp_path, "invalid.py",
        "import os, pathlib\n"
        "p = pathlib.Path(os.environ['MU_PORTRAIT_OUT_DIR']) / 'bad.png'\n"
        "p.write_bytes(b'not an image at all')\n",
    )
    invalid_cfg = {"command": script_command(invalid_script), "out_dir": str(out_dir), "timeout": 5}
    with pytest.raises(sb.SeasonBackendError):
        sb.CodexSubscriptionBackend(invalid_cfg).generate(request)

    # Non-PNG output refused.
    jpeg_script = write_script(
        tmp_path, "jpeg.py",
        "import os, pathlib, io\nfrom PIL import Image\n"
        "buf = io.BytesIO(); Image.new('RGB', (8, 8), (1, 2, 3)).save(buf, format='JPEG')\n"
        "p = pathlib.Path(os.environ['MU_PORTRAIT_OUT_DIR']) / 'out.jpg'\n"
        "p.write_bytes(buf.getvalue())\n",
    )
    jpeg_cfg = {"command": script_command(jpeg_script), "out_dir": str(out_dir), "timeout": 5}
    with pytest.raises(sb.SeasonBackendError):
        sb.CodexSubscriptionBackend(jpeg_cfg).generate(request)


class GuardedEnv:
    """Environment proxy that tracks item access and raises if a paid key is read."""

    def __init__(self, data: dict[str, str], paid_names: set[str]):
        self._data = dict(data)
        self._paid = {name.upper() for name in paid_names}
        self.accessed: list[str] = []

    def __iter__(self):
        return iter(self._data)

    def __len__(self):
        return len(self._data)

    def __contains__(self, key):
        return key in self._data

    def __getitem__(self, key):
        self.accessed.append(key)
        if str(key).upper() in self._paid:
            raise AssertionError(f"paid env var {key} was read")
        return self._data[key]

    def __setitem__(self, key, value):
        self._data[key] = value

    def __delitem__(self, key):
        del self._data[key]

    def get(self, key, default=None):
        return self[key] if key in self._data else default

    def setdefault(self, key, default=None):
        return self._data.setdefault(key, default)


def test_no_paid_env_keys_read_used_or_forwarded(tmp_path, monkeypatch):
    out_dir = tmp_path / "codex_out"
    out_dir.mkdir()
    script = codex_script(tmp_path)
    config = {"command": script_command(script), "out_dir": str(out_dir), "timeout": 10}
    paid = {"GEMINI_API_KEY": "sentinel-gemini", "OPENAI_API_KEY": "sentinel-openai",
            "GOOGLE_API_KEY": "sentinel-google"}
    env_data = dict(os.environ)
    env_data.update(paid)
    guard = GuardedEnv(env_data, set(paid))
    monkeypatch.setattr(os, "environ", guard)
    data, prov = sb.generate_with_fallback(
        make_request(tmp_path, kind="base"), route_order=["codex"], configs={"codex": config},
    )
    assert prov["route"] == "codex"
    # The sentinel values are untouched and were never indexed/read.
    for name, value in paid.items():
        assert guard._data[name] == value
        assert name not in guard.accessed
    # The fake command did not see the paid variables.
    meter = json.loads(next(out_dir.rglob("meter.json")).read_text())
    assert meter["env_has_paid"] is False
    assert meter["model"] == "gpt-image-2.5-sunburst"


# --- Antigravity fallback tests -------------------------------------------------------------------
def antigravity_script(tmp_path: Path, *, new_png: bytes | None = None) -> Path:
    new_b64 = base64.b64encode(new_png or png_bytes(color=(77, 88, 99, 255))).decode()
    body = f"""
import base64, json, os, pathlib, time
out_dir = pathlib.Path(os.environ["MU_PORTRAIT_OUT_DIR"])
work_dir = pathlib.Path(os.environ["MU_PORTRAIT_WORK_DIR"])
meter = {{
    "model": os.environ.get("MU_PORTRAIT_MODEL"),
    "antigravity_model": os.environ.get("MU_ANTIGRAVITY_MODEL"),
    "seed": os.environ.get("MU_PORTRAIT_SEED"),
    "browser_ref": os.environ.get("MU_BROWSER_REF_PATH"),
    "browser_ref_exists": bool(os.environ.get("MU_BROWSER_REF_PATH")) and pathlib.Path(os.environ["MU_BROWSER_REF_PATH"]).exists(),
    "args": [],
}}
(work_dir / "meter.json").write_text(json.dumps(meter), encoding="utf-8")
(out_dir / "old_antigravity.png").write_bytes(base64.b64decode({base64.b64encode(png_bytes(color=(1, 1, 1, 255))).decode()!r}))
time.sleep(0.02)
(out_dir / "new_antigravity.png").write_bytes(base64.b64decode({new_b64!r}))
"""
    return write_script(tmp_path, "fake_antigravity.py", body)


def test_antigravity_fallback_nano_banana_3_newest_image_and_provenance(tmp_path):
    agy_out = tmp_path / "agy_out"
    agy_out.mkdir()
    (agy_out / "stale.png").write_bytes(png_bytes(color=(200, 200, 200, 255)))
    new = png_bytes(color=(13, 57, 99, 255))
    script = antigravity_script(tmp_path, new_png=new)
    config = {
        "command": script_command(script),
        "out_dir": str(agy_out),
        "ref_dir": str(tmp_path / "agy_refs"),
        "timeout": 10,
        "model": "nano-banana-3",
    }
    backend = sb.AntigravityEditBackend(config)
    assert backend.name == "antigravity"
    assert backend.available(config) is True
    assert sb.AntigravityEditBackend().available({}) is False
    request = make_request(tmp_path, seed=99)
    data, prov = sb.generate_with_fallback(
        request, route_order=["antigravity"], configs={"antigravity": config},
    )
    fmt, mode, size, pixel = image_info(data)
    assert fmt == "PNG" and pixel == (13, 57, 99, 255)
    assert prov["route"] == "antigravity"
    assert prov["model"] == "nano-banana-3"
    assert prov["seed"] == 99
    assert prov["attempts"] == [{"route": "antigravity", "ok": True}]
    assert prov["ref_image_sha256"] == hashlib.sha256(request.ref_images[0]).hexdigest()
    meter = json.loads(next(agy_out.rglob("meter.json")).read_text())
    assert meter["model"] == "nano-banana-3"
    assert meter["antigravity_model"] == "nano-banana-3"
    assert meter["seed"] == "99"
    assert meter["browser_ref_exists"] is True
    refs = list((tmp_path / "agy_refs").glob("*.png"))
    assert refs and refs[0].read_bytes() == request.ref_images[0]
    with pytest.raises(sb.SeasonBackendError):
        sb.AntigravityEditBackend({}).generate(request)


def test_antigravity_failure_invalid_image_and_timeout(tmp_path):
    out_dir = tmp_path / "agy_out"
    out_dir.mkdir()
    request = make_request(tmp_path)
    fail_script = write_script(tmp_path, "agy_fail.py", "import sys\nsys.exit(2)\n")
    with pytest.raises(sb.SeasonBackendError):
        sb.AntigravityEditBackend(
            {"command": script_command(fail_script), "out_dir": str(out_dir), "timeout": 5}
        ).generate(request)
    invalid_script = write_script(
        tmp_path, "agy_invalid.py",
        "import os, pathlib\npathlib.Path(os.environ['MU_PORTRAIT_OUT_DIR'], 'bad.png').write_bytes(b'nope')\n",
    )
    with pytest.raises(sb.SeasonBackendError):
        sb.AntigravityEditBackend(
            {"command": script_command(invalid_script), "out_dir": str(out_dir), "timeout": 5}
        ).generate(request)
    sleep_script = write_script(tmp_path, "agy_sleep.py", "import time\ntime.sleep(5)\n")
    with pytest.raises(sb.SeasonBackendError):
        sb.AntigravityEditBackend(
            {"command": script_command(sleep_script), "out_dir": str(out_dir), "timeout": 0.25}
        ).generate(request)


# --- ComfyUI optional-later fake server tests -----------------------------------------------------
class FakeComfyState:
    def __init__(self, *, view_bytes: bytes | None = None, history_mode: str = "ready",
                 output_node: str = "5"):
        self.uploads: list[dict] = []
        self.prompts: list[dict] = []
        self.history_requests = 0
        self.view_requests: list[dict] = []
        self.view_bytes = view_bytes if view_bytes is not None else png_bytes(color=(4, 5, 6, 255))
        self.history_mode = history_mode  # ready | pending | error
        self.output_node = output_node


class FakeComfyHandler(BaseHTTPRequestHandler):
    state: FakeComfyState

    def log_message(self, fmt, *args):
        return

    def _json(self, payload, status=200):
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        if self.path == "/upload/image":
            text = body.decode("latin-1")
            match = re.search(r'filename="([^"]+)"', text)
            filename = match.group(1) if match else "upload.png"
            # Good enough for the multipart body our adapter sends.
            marker = b"\r\n\r\n"
            start = body.find(marker) + len(marker)
            end = body.find(b"\r\n--", start)
            image_bytes = body[start:end]
            self.state.uploads.append({"filename": filename, "bytes": image_bytes})
            self._json({"name": f"uploaded_{filename}", "subfolder": "", "type": "input"})
            return
        if self.path == "/prompt":
            payload = json.loads(body.decode("utf-8"))
            self.state.prompts.append(payload)
            self._json({"prompt_id": "pid-1", "number": 1, "node_errors": {}})
            return
        self.send_error(404)

    def do_GET(self):
        if self.path.startswith("/history/"):
            self.state.history_requests += 1
            if self.state.history_mode == "pending":
                self._json({})
                return
            if self.state.history_mode == "error":
                self._json({"pid-1": {"status": {"status_str": "error", "messages": ["boom"]}}})
                return
            self._json({
                "pid-1": {
                    "status": {"status_str": "success", "completed": True},
                    "outputs": {
                        self.state.output_node: {
                            "images": [{"filename": "out.png", "subfolder": "", "type": "output"}]
                        }
                    },
                }
            })
            return
        if self.path.startswith("/view"):
            from urllib.parse import parse_qs, urlparse
            parsed = urlparse(self.path)
            params = {k: v[0] for k, v in parse_qs(parsed.query, keep_blank_values=True).items()}
            self.state.view_requests.append(params)
            raw = self.state.view_bytes
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        self.send_error(404)


@contextmanager
def fake_comfy_server(state: FakeComfyState):
    class Handler(FakeComfyHandler):
        pass
    Handler.state = state
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def comfy_workflow(output_node: str = "5"):
    return {
        "1": {"class_type": "LoadImage", "inputs": {"image": "{{image}}"}},
        "2": {"class_type": "CLIPTextEncode", "inputs": {"text": "{{prompt}}"}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"text": "{{negative_prompt}}"}},
        "4": {"class_type": "KSampler", "inputs": {
            "seed": "{{seed}}", "positive": ["2", 0], "negative": ["3", 0],
            "latent_image": ["1", 0],
        }},
        output_node: {"class_type": "SaveImage", "inputs": {"images": ["4", 0]}},
    }


def test_comfyui_edit_workflow_fake_server_upload_prompt_history_view(tmp_path):
    state = FakeComfyState(view_bytes=png_bytes(color=(8, 8, 8, 255)))
    ref = png_bytes(color=(3, 3, 3, 255))
    request = sb.PortraitRequest(
        kind="jewelry",
        prompt="Jewelry edit only. Add a thin silver chain.",
        ref_images=[ref],
        size=(896, 1152),
        seed=4242,
    )
    with fake_comfy_server(state) as host:
        config = {
            "host": host,
            "workflow": comfy_workflow(),
            "node_map": {
                "positive": "2",
                "negative": "3",
                "seed": "4",
                "input_image": "1",
                "output": "5",
            },
            "negative_prompt": "no logos, no text",
            "timeout": 3,
            "poll": 0.02,
        }
        backend = sb.ComfyUIEditBackend(config)
        assert backend.name == "comfyui"
        assert backend.available(config) is True
        data, prov = sb.generate_with_fallback(
            request, route_order=["comfyui"], configs={"comfyui": config},
        )
    fmt, mode, size, pixel = image_info(data)
    assert fmt == "PNG" and pixel == (8, 8, 8, 255)
    assert prov["route"] == "comfyui"
    assert prov["model"]
    assert prov["attempts"] == [{"route": "comfyui", "ok": True}]
    # Upload
    assert len(state.uploads) == 1
    assert state.uploads[0]["filename"] == "ref_00.png"
    assert state.uploads[0]["bytes"] == ref
    # Prompt payload and node mapping / seed / placeholders
    assert len(state.prompts) == 1
    workflow = state.prompts[0]["prompt"]
    assert workflow["1"]["inputs"]["image"] == "uploaded_ref_00.png"
    assert workflow["2"]["inputs"]["text"] == request.prompt
    assert workflow["3"]["inputs"]["text"] == "no logos, no text"
    assert workflow["4"]["inputs"]["seed"] == 4242
    assert state.prompts[0]["client_id"]
    # History poll + view
    assert state.history_requests >= 1
    assert state.view_requests == [{"filename": "out.png", "subfolder": "", "type": "output"}]


def test_comfyui_workflow_path_and_prompt_placeholder_mapping(tmp_path):
    workflow_path = tmp_path / "edit_workflow.json"
    workflow_path.write_text(json.dumps({
        "10": {"class_type": "LoadImage", "inputs": {"image": "{{IMAGE}}"}},
        "20": {"class_type": "CLIPTextEncode", "inputs": {"text": "{PROMPT}"}},
        "30": {"class_type": "KSampler", "inputs": {"noise_seed": "{{SEED}}"}},
        "40": {"class_type": "SaveImage", "inputs": {"images": ["30", 0]}},
    }), encoding="utf-8")
    state = FakeComfyState(output_node="40")
    with fake_comfy_server(state) as host:
        config = {
            "host": host,
            "workflow": str(workflow_path),
            "node_map": {
                "prompt": {"node": "20", "input": "text"},
                "seed": {"node": "30", "input": "noise_seed"},
                "input_images": {"node": "10", "input": "image"},
                "output": "40",
            },
            "enabled": True,
            "timeout": 3,
            "poll": 0.02,
        }
        request = sb.PortraitRequest(
            kind="hair", prompt="Hair edit only.", ref_images=[png_bytes()], seed=7,
        )
        data, prov = sb.generate_with_fallback(
            request, route_order=["comfyui"], configs={"comfyui": config},
        )
    assert prov["route"] == "comfyui"
    workflow = state.prompts[0]["prompt"]
    assert workflow["10"]["inputs"]["image"] == "uploaded_ref_00.png"
    assert workflow["20"]["inputs"]["text"] == "Hair edit only."
    assert workflow["30"]["inputs"]["noise_seed"] == 7
    assert image_info(data)[0] == "PNG"


def test_comfyui_timeout_invalid_image_history_error_and_missing_server(tmp_path):
    request = sb.PortraitRequest(kind="hair", prompt="Hair edit only.", ref_images=[])
    with fake_comfy_server(FakeComfyState(history_mode="pending")) as host:
        config = {
            "host": host, "workflow": comfy_workflow(),
            "node_map": {"positive": "2", "output": "5"}, "timeout": 0.2, "poll": 0.02,
        }
        with pytest.raises(sb.SeasonBackendError) as exc:
            sb.ComfyUIEditBackend(config).generate(request)
        assert "timed out" in str(exc.value)
    with fake_comfy_server(FakeComfyState(view_bytes=b"not-an-image")) as host:
        config = {
            "host": host, "workflow": comfy_workflow(),
            "node_map": {"positive": "2", "output": "5"}, "timeout": 2, "poll": 0.02,
        }
        with pytest.raises(sb.SeasonBackendError):
            sb.ComfyUIEditBackend(config).generate(request)
    with fake_comfy_server(FakeComfyState(history_mode="error")) as host:
        config = {
            "host": host, "workflow": comfy_workflow(),
            "node_map": {"positive": "2", "output": "5"}, "timeout": 2, "poll": 0.02,
        }
        with pytest.raises(sb.SeasonBackendError):
            sb.ComfyUIEditBackend(config).generate(request)
    # Missing config -> unavailable / error.
    assert sb.ComfyUIEditBackend().available({}) is False
    with pytest.raises(sb.SeasonBackendError):
        sb.ComfyUIEditBackend().generate(request)
    assert sb.ComfyUIEditBackend({"workflow": comfy_workflow(), "enabled": False}).available(
        {"workflow": comfy_workflow(), "enabled": False}
    ) is False
    # Unreachable server -> SeasonBackendError falls back.
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    dead_port = sock.getsockname()[1]
    sock.close()
    config = {
        "host": f"http://127.0.0.1:{dead_port}",
        "workflow": comfy_workflow(),
        "node_map": {"positive": "2", "output": "5"},
        "timeout": 1,
        "poll": 0.02,
    }
    with pytest.raises(sb.SeasonBackendError):
        sb.ComfyUIEditBackend(config).generate(request)


# --- fallback order, explicit backend and paid route refusals -------------------------------------
def test_fallback_order_codex_to_antigravity_to_comfyui_only_when_enabled(tmp_path):
    codex_out = tmp_path / "codex_out"
    agy_out = tmp_path / "agy_out"
    codex_out.mkdir()
    agy_out.mkdir()
    fail_script = write_script(tmp_path, "fail.py", "import sys\nsys.exit(4)\n")
    codex_cfg = {"command": script_command(fail_script), "out_dir": str(codex_out), "timeout": 5}
    agy_script = write_script(
        tmp_path, "agy_ok.py",
        "import os, pathlib, base64\n"
        "p = pathlib.Path(os.environ['MU_PORTRAIT_OUT_DIR']) / 'out.png'\n"
        f"p.write_bytes(base64.b64decode({base64.b64encode(png_bytes(color=(66, 77, 88, 255))).decode()!r}))\n",
    )
    agy_cfg = {"command": script_command(agy_script), "out_dir": str(agy_out), "timeout": 5}
    # 0) Default edit policy is local comfyui -> antigravity; codex is never tried for a hair edit.
    data0, prov0 = sb.generate_with_fallback(
        make_request(tmp_path), configs={"codex": codex_cfg, "antigravity": agy_cfg},
    )
    assert prov0["route"] == "antigravity"
    assert [a["route"] for a in prov0["attempts"]] == ["comfyui", "antigravity"]
    assert prov0["attempts"][0]["ok"] is False and prov0["attempts"][0].get("error")
    # 1) an edit pass can never route to codex, even with an explicit route_order.
    with pytest.raises(sb.SeasonBackendError, match="codex"):
        sb.generate_with_fallback(
            make_request(tmp_path), route_order=["codex", "antigravity"],
            configs={"codex": codex_cfg, "antigravity": agy_cfg},
        )
    # Non-codex explicit route_order still works for edits.
    data, prov = sb.generate_with_fallback(
        make_request(tmp_path), route_order=["antigravity"],
        configs={"codex": codex_cfg, "antigravity": agy_cfg},
    )
    assert image_info(data)[3] == (66, 77, 88, 255)
    assert prov["route"] == "antigravity"
    assert prov["model"] == "nano-banana-3"
    assert prov["attempts"] == [{"route": "antigravity", "ok": True}]

    # 2) default edit pass with local comfyui configured succeeds via comfyui; codex/antigravity untouched.
    state = FakeComfyState(view_bytes=png_bytes(color=(9, 9, 8, 255)))
    agy_fail_cfg = {"command": script_command(fail_script), "out_dir": str(agy_out), "timeout": 5}
    with fake_comfy_server(state) as host:
        comfy_cfg = {
            "host": host, "workflow": comfy_workflow(),
            "node_map": {"positive": "2", "output": "5"}, "timeout": 2, "poll": 0.02,
        }
        data_default, prov_default = sb.generate_with_fallback(
            make_request(tmp_path),
            configs={"codex": codex_cfg, "antigravity": agy_fail_cfg, "comfyui": comfy_cfg},
        )
        assert prov_default["route"] == "comfyui"
        assert [a["route"] for a in prov_default["attempts"]] == ["comfyui"]
        assert state.prompts  # comfyui actually called
        # explicit non-codex route_order falls back antigravity -> comfyui; codex refused for edits.
        with pytest.raises(sb.SeasonBackendError, match="codex"):
            sb.generate_with_fallback(
                make_request(tmp_path), route_order=["codex", "antigravity", "comfyui"],
                configs={"codex": codex_cfg, "antigravity": agy_fail_cfg, "comfyui": comfy_cfg},
            )
        data2, prov2 = sb.generate_with_fallback(
            make_request(tmp_path), route_order=["antigravity", "comfyui"],
            configs={"codex": codex_cfg, "antigravity": agy_fail_cfg, "comfyui": comfy_cfg},
        )
        assert prov2["route"] == "comfyui"
        assert [a["route"] for a in prov2["attempts"]] == ["antigravity", "comfyui"]
        # 3) comfyui disabled via enabled gate -> never called; antigravity fail -> error, no codex fallback.
        state.prompts.clear()
        with pytest.raises(sb.SeasonBackendError) as exc:
            sb.generate_with_fallback(
                make_request(tmp_path),
                configs={"codex": codex_cfg, "antigravity": agy_fail_cfg, "comfyui": comfy_cfg},
                enabled={"comfyui": False},
            )
        assert not state.prompts
        assert {a["route"]: a for a in exc.value.attempts}["comfyui"]["error"] == "disabled"
        assert not any(a["route"] == "codex" for a in exc.value.attempts)
        # 4) comfyui without config is unavailable and never called; codex not tried for an edit.
        with pytest.raises(sb.SeasonBackendError) as exc2:
            sb.generate_with_fallback(
                make_request(tmp_path), configs={"codex": codex_cfg, "antigravity": agy_fail_cfg},
            )
        assert {a["route"]: a for a in exc2.value.attempts}["comfyui"]["error"] == "backend unavailable"
        assert not any(a["route"] == "codex" for a in exc2.value.attempts)

    # 5) comfyui configured but disabled by default? A config with workflow is enabled
    # unless enabled: False. An explicitly false config is skipped.
    with fake_comfy_server(state) as host:
        disabled_cfg = {
            "host": host, "workflow": comfy_workflow(), "enabled": False,
            "node_map": {"positive": "2", "output": "5"}, "timeout": 2, "poll": 0.02,
        }
        with pytest.raises(sb.SeasonBackendError):
            sb.generate_with_fallback(
                make_request(tmp_path), configs={"comfyui": disabled_cfg},
            )
        assert not state.prompts


def test_explicit_backend_selection_honored_and_no_fallback(tmp_path):
    codex_out = tmp_path / "codex_out"
    agy_out = tmp_path / "agy_out"
    codex_out.mkdir()
    agy_out.mkdir()
    meter = tmp_path / "codex_called.txt"
    codex_script_path = write_script(
        tmp_path, "codex_mark.py",
        "import os, pathlib, sys\n"
        f"pathlib.Path({str(meter)!r}).write_text('called')\n"
        "sys.exit(5)\n",
    )
    codex_cfg = {"command": script_command(codex_script_path), "out_dir": str(codex_out), "timeout": 5}
    agy_success = write_script(
        tmp_path, "agy_ok2.py",
        "import os, pathlib, base64\n"
        "p = pathlib.Path(os.environ['MU_PORTRAIT_OUT_DIR']) / 'out.png'\n"
        f"p.write_bytes(base64.b64decode({base64.b64encode(png_bytes(color=(1, 2, 1, 255))).decode()!r}))\n",
    )
    agy_cfg = {"command": script_command(agy_success), "out_dir": str(agy_out), "timeout": 5}
    configs = {"codex": codex_cfg, "antigravity": agy_cfg}
    data, prov = sb.generate_with_fallback(
        make_request(tmp_path), configs=configs, backend="antigravity",
    )
    assert prov["route"] == "antigravity"
    assert prov["attempts"] == [{"route": "antigravity", "ok": True}]
    assert not meter.exists()  # codex was never invoked
    # Edit passes can never use codex, even via an explicit backend selection.
    with pytest.raises(sb.SeasonBackendError, match="codex"):
        sb.generate_with_fallback(make_request(tmp_path), configs=configs, backend="codex")
    # Explicit base backend failure does not silently fall back.
    with pytest.raises(sb.SeasonBackendError) as exc:
        sb.generate_with_fallback(
            make_request(tmp_path, kind="base"), configs=configs, backend="codex")
    assert {a["route"] for a in exc.value.attempts} == {"codex"}
    assert meter.exists()
    # Explicit backend instance.
    backend_instance = sb.AntigravityEditBackend(agy_cfg)
    data2, prov2 = sb.generate_with_fallback(
        make_request(tmp_path), configs=configs, backend=backend_instance,
    )
    assert prov2["route"] == "antigravity"
    # Explicit paid/unknown backend refused before any call.
    for bad in ("openai", "gemini", "gemini_api", "google", "paid", "unknown-route"):
        with pytest.raises(sb.SeasonBackendError):
            sb.validate_backend_name(bad)
        with pytest.raises(sb.SeasonBackendError):
            sb.generate_with_fallback(make_request(tmp_path), configs=configs, backend=bad)


def test_paid_route_names_and_configs_refused_before_any_call(tmp_path):
    assert sb.PAID_OR_UNSUPPORTED_ROUTES == {"openai", "gemini", "gemini_api", "google", "paid"}
    assert sb.DEFAULT_ROUTE_ORDER == ("comfyui", "antigravity")
    assert sb.DEFAULT_BASE_ROUTE_ORDER == ("codex", "antigravity")
    assert set(sb.BACKEND_REGISTRY) == {"codex", "antigravity", "comfyui"}
    marker = tmp_path / "marker.txt"
    script = write_script(
        tmp_path, "marker.py",
        f"import pathlib; pathlib.Path({str(marker)!r}).write_text('called')\n",
    )
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    good_cfg = {"command": script_command(script), "out_dir": str(out_dir), "timeout": 5}
    request = make_request(tmp_path)
    for paid_name in sb.PAID_OR_UNSUPPORTED_ROUTES:
        with pytest.raises(sb.SeasonBackendError):
            sb.generate_with_fallback(request, route_order=[paid_name], configs={"codex": good_cfg})
        with pytest.raises(sb.SeasonBackendError):
            sb.generate_with_fallback(request, configs={paid_name: good_cfg})
    assert not marker.exists()

    bad_configs = [
        {"api_key": "sk-x"},
        {"openai_api_key": "sk-x"},
        {"gemini_api_key": "x"},
        {"google_api_key": "x"},
        {"token": "x"},
        {"access_token": "x"},
        {"secret": "x"},
        {"route": "openai"},
        {"backend": "gemini"},
        {"model": "gemini-nano-banana-2.1"},
        {"nested": {"api-key": "x"}},
    ]
    for bad in bad_configs:
        cfg = {**good_cfg, **bad}
        with pytest.raises(sb.SeasonBackendError):
            sb.generate_with_fallback(request, configs={"codex": cfg})
        with pytest.raises(sb.SeasonBackendError):
            sb.CodexSubscriptionBackend(cfg)
        with pytest.raises(sb.SeasonBackendError):
            sb.ComfyUIEditBackend({"host": "http://127.0.0.1:1", "workflow": comfy_workflow(), **bad})
    assert not marker.exists()
    # Paid config inside request.config also refused before calls.
    bad_request = sb.PortraitRequest(
        kind="hair", prompt="Edit hair only.", ref_images=[], config={"api_key": "x"},
    )
    with pytest.raises(sb.SeasonBackendError):
        sb.generate_with_fallback(bad_request, configs={"codex": good_cfg})
    assert not marker.exists()


def test_source_level_no_paid_imports_and_no_legacy_generator():
    source_path = Path(sb.__file__)
    source = source_path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    forbidden_prefixes = (
        "google", "openai", "headshots.local.generator", "headshots.make_headshot",
        "headshots.rookie_headshots", "headshots.local.backends",
    )
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.append(node.module or "")
    for module in imported:
        for prefix in forbidden_prefixes:
            assert module != prefix and not module.startswith(prefix + "."), (
                f"season_backends must not import {module!r}"
            )
    # No paid API key env reads in source.
    for name in ("GEMINI_API_KEY", "OPENAI_API_KEY", "GOOGLE_API_KEY"):
        assert f'os.environ.get("{name}"' not in source
        assert f"os.environ['{name}'" not in source
    # No paid client calls or legacy generator entry points.
    assert "generativelanguage" not in source
    assert "genai" not in source.lower()
    assert "generate_headshot" not in source
    assert "make_headshot" not in source
    assert "generate_rookie_headshots" not in source


# --- Amendment B: per-pass route policy (Q-Comfy; base -> codex, edits -> comfyui) ---------------
def test_default_route_policy_uses_codex_only_for_base_and_comfyui_for_all_edits(tmp_path):
    assert sb.DEFAULT_ROUTE_ORDER == ("comfyui", "antigravity")
    assert sb.DEFAULT_BASE_ROUTE_ORDER == ("codex", "antigravity")
    assert sb.DEFAULT_ROUTE_POLICY["base"] == ("codex", "antigravity")
    for kind in ("jersey", "hair", "facial_hair", "jewelry", "age_up"):
        assert sb.DEFAULT_ROUTE_POLICY[kind] == ("comfyui", "antigravity")
        assert sb.route_order_for(kind) == ["comfyui", "antigravity"]
    assert sb.route_order_for("base") == ["codex", "antigravity"]

    codex_out = tmp_path / "codex_out"
    agy_out = tmp_path / "agy_out"
    codex_out.mkdir()
    agy_out.mkdir()
    fail_script = write_script(tmp_path, "fail.py", "import sys\nsys.exit(4)\n")
    codex_fail = {"command": script_command(fail_script), "out_dir": str(codex_out), "timeout": 5}
    agy_script = write_script(
        tmp_path, "agy_ok.py",
        "import os, pathlib, base64\n"
        "p = pathlib.Path(os.environ['MU_PORTRAIT_OUT_DIR']) / 'out.png'\n"
        f"p.write_bytes(base64.b64decode({base64.b64encode(png_bytes(color=(11, 22, 33, 255))).decode()!r}))\n",
    )
    agy_cfg = {"command": script_command(agy_script), "out_dir": str(agy_out), "timeout": 5}
    configs = {"codex": codex_fail, "antigravity": agy_cfg}

    # Base headshot generation: codex primary fails -> antigravity fallback.
    base_request = sb.PortraitRequest(
        kind="base", prompt="Create a clean media-day headshot.", ref_images=[],
    )
    _, base_prov = sb.generate_with_fallback(base_request, configs=configs)
    assert base_prov["route"] == "antigravity"
    assert [a["route"] for a in base_prov["attempts"]] == ["codex", "antigravity"]

    # Edit passes never try codex by default: comfyui unavailable -> antigravity.
    for kind in ("jersey", "hair", "facial_hair", "jewelry", "age_up"):
        edit_request = sb.PortraitRequest(
            kind=kind, prompt=f"Edit {kind} only.", ref_images=[png_bytes()],
        )
        _, prov = sb.generate_with_fallback(edit_request, configs=configs)
        assert prov["route"] == "antigravity", kind
        assert [a["route"] for a in prov["attempts"]] == ["comfyui", "antigravity"], kind
        assert not any(a["route"] == "codex" for a in prov["attempts"])

    # Explicit route_policy override per pass is honored (backcompat/custom config).
    _, custom = sb.generate_with_fallback(
        sb.PortraitRequest(kind="hair", prompt="Edit hair only.", ref_images=[png_bytes()]),
        configs=configs, route_policy={"edits": ["antigravity"], "base": ["antigravity"]},
    )
    assert custom["route"] == "antigravity"
    assert [a["route"] for a in custom["attempts"]] == ["antigravity"]
    # Paid route in route_policy is refused before any call.
    with pytest.raises(sb.SeasonBackendError):
        sb.generate_with_fallback(
            base_request, configs=configs, route_policy={"base": ["openai"]})
