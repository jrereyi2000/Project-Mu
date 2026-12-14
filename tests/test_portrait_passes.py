"""The portrait passes and their prompt templates (DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN.md §2.7, §2.8, §4).

Everything here is offline: the portrait tree is a `tmp_path` (`MU_PORTRAIT_DIR`), the "generator" is a fake
that records its arguments and returns a tiny PIL PNG, and no test loads a backend, a model or a database.
"""

import hashlib
import io
import json
from pathlib import Path

import pytest
from PIL import Image

from headshots.portraits import passes, prompts, store


# --- fixtures and fakes ---------------------------------------------------------------------------
@pytest.fixture
def portrait_root(tmp_path, monkeypatch):
    """An empty portrait tree, through the environment the store reads on every call."""
    root = tmp_path / "portraits"
    monkeypatch.setenv("MU_PORTRAIT_DIR", str(root))
    return root


def tiny_png(color=(30, 90, 200), size=8):
    """A valid, tiny PNG, so the runner's bytes are a real image."""
    image = Image.new("RGB", (size, size), color)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


class FakeGenerate:
    """A generator with `generate_headshot`'s interface: records each call, returns a distinct PNG."""

    def __init__(self, fail_on=None, output=None):
        self.calls = []
        self.outputs = []
        self.fail_on = fail_on
        self.output = output

    def __call__(self, *, prompt, ref_image=None, backend=None, config=None):
        self.calls.append({"prompt": prompt, "ref_image": ref_image, "backend": backend, "config": config})
        index = len(self.calls)
        if self.fail_on == index:
            raise RuntimeError("the browser command timed out")
        image = self.output if self.output is not None else tiny_png(color=(10 * index % 255, 90, 200))
        self.outputs.append(image)
        return image


def make_portrait(key, *, normalized=True, source=True, **fields):
    """One portrait folder: a manifest, plus the canonical crop and/or the raw source image."""
    folder = store.portrait_dir(key)
    folder.mkdir(parents=True, exist_ok=True)
    if normalized:
        (folder / passes.NORMALIZED_NAME).write_bytes(tiny_png(color=(100, 100, 100)))
    if source:
        (folder / "source.png").write_bytes(tiny_png(color=(50, 50, 50)))
    fields.setdefault("class_season", 2026)
    fields.setdefault("photo_year", 2026)
    fields.setdefault("name", "John Smith")
    fields.setdefault("position", "QB")
    store.save(key, store.new_manifest(**fields))
    return folder


# --- age_delta ------------------------------------------------------------------------------------
def test_age_delta_is_the_class_past_the_photo_year():
    assert passes.age_delta(2026) == 0
    assert passes.age_delta(2027) == 1
    assert passes.age_delta(2028) == 2
    assert passes.age_delta(2030) == 4
    assert passes.age_delta(2034) == 8
    # A class at or before the photo's year is never aged negatively.
    assert passes.age_delta(2024) == 0
    assert passes.age_delta(2026, 2026) == 0
    assert passes.age_delta(2032, 2029) == 3


def test_age_delta_accepts_stored_strings_and_refuses_junk():
    assert passes.age_delta("2030", "2026") == 4
    with pytest.raises(ValueError):
        passes.age_delta(None)
    with pytest.raises(ValueError):
        passes.age_delta("sophomore")


# --- age_plan -------------------------------------------------------------------------------------
def test_age_plan_boundaries():
    assert passes.age_plan(0) == []
    assert passes.age_plan(1) == [1]
    assert passes.age_plan(2) == [2]
    assert passes.age_plan(4) == [4]
    assert passes.age_plan(8) == [4, 4]


def test_age_plan_splits_greedily_and_honours_the_cap():
    assert passes.age_plan(3) == [3]
    assert passes.age_plan(5) == [4, 1]
    assert passes.age_plan(6) == [4, 2]
    assert passes.age_plan(9) == [4, 4, 1]
    assert passes.age_plan(5, cap=2) == [2, 2, 1]
    assert passes.age_plan(-2) == []


def test_age_plan_refuses_a_cap_that_never_progresses():
    with pytest.raises(ValueError):
        passes.age_plan(4, cap=0)
    with pytest.raises(ValueError):
        passes.age_plan("four")


# --- the prompts ----------------------------------------------------------------------------------
def test_the_base_prompt_is_the_white_tee_look_and_leaves_no_slot():
    text = prompts.build_pass_prompt("base", {"name": "John Smith", "position": "QB"})
    assert text == prompts.BASE_TEE_LOOK
    assert "white t shirt" in text
    assert "{" not in text and "}" not in text
    # The look the review sheets already measured, from the appearance prompt file.
    source = Path(__file__).resolve().parents[1] / "docs/canonical_profiles/appearances/prompts/01_base.txt"
    assert text == source.read_text(encoding="utf-8").strip()


def test_the_age_prompt_fills_the_delta_and_names_the_subject():
    one = prompts.build_pass_prompt("age", {"name": "John Smith", "position": "QB"}, delta_years=1)
    four = prompts.build_pass_prompt("age", {"name": "John Smith", "position": "QB"}, delta_years=4)
    assert "John Smith (QB)" in one
    assert "1 years older" in one
    assert "4 years older" in four
    assert one != four
    assert "{" not in one and "}" not in one
    with pytest.raises(ValueError):
        prompts.build_pass_prompt("age", {"name": "John Smith"})          # no delta_years
    with pytest.raises(ValueError):
        prompts.build_pass_prompt("age", {"name": "John Smith"}, delta_years=0)


def test_the_swap_uses_the_tee_without_a_team_and_the_jersey_with_one():
    tee = prompts.build_pass_prompt("swap", {"name": "John Smith"})
    assert tee == prompts.SWAP_TEE_TEMPLATE
    assert "{" not in tee

    jersey = prompts.build_pass_prompt("swap", {"name": "John Smith"}, team="LSU",
                                       colors=["#461D7C", "#FDD023"])
    assert "LSU" in jersey
    assert "#461D7C and #FDD023" in jersey
    assert "{" not in jersey and "}" not in jersey

    # A manifest's own team and colours are used when the caller gives none.
    manifest = {"name": "John Smith", "team": "Ohio State", "team_colors": {"primary": "#BB0000",
                                                                           "secondary": "#666666"}}
    from_manifest = prompts.build_pass_prompt("swap", manifest, team=prompts.manifest_team(manifest),
                                              colors=prompts.manifest_colors(manifest))
    assert "Ohio State" in from_manifest
    assert "#BB0000 and #666666" in from_manifest


def test_the_swap_refuses_half_a_team():
    with pytest.raises(ValueError) as half:
        prompts.build_pass_prompt("swap", {"name": "John Smith"}, team="LSU")
    assert "colours" in str(half.value)
    with pytest.raises(ValueError):
        prompts.build_pass_prompt("swap", {"name": "John Smith"}, colors=["#000000"])


def test_an_unknown_kind_is_refused_and_the_aliases_resolve():
    with pytest.raises(ValueError):
        prompts.build_pass_prompt("recolour", {"name": "John Smith"})
    assert prompts.build_pass_prompt("tee", {"name": "John Smith"}) == prompts.SWAP_TEE_TEMPLATE
    assert prompts.build_pass_prompt("jersey", {"name": "John Smith"}, team="LSU",
                                     colors="#461D7C") == prompts.build_pass_prompt(
        "swap", {"name": "John Smith"}, team="LSU", colors="#461D7C")


def test_render_raises_rather_than_leaving_an_unfilled_slot():
    assert prompts.render("age by {DELTA_YEARS}", {"DELTA_YEARS": 4}) == "age by 4"
    with pytest.raises(ValueError) as missing:
        prompts.render("age by {DELTA_YEARS} for {SUBJECT}", {"DELTA_YEARS": 4})
    assert "SUBJECT" in str(missing.value)
    with pytest.raises(ValueError):
        prompts.render("age by {DELTA_YEARS}", {"DELTA_YEARS": "  "})
    with pytest.raises(ValueError) as leftover:
        prompts.render("age by {DELTA_YEARS}", {"DELTA_YEARS": "{YEARS}"})
    assert "YEARS" in str(leftover.value)


def test_the_prompt_digest_is_stable_and_tracks_the_wording():
    first = prompts.prompt_digest(["a", "b"])
    assert first == prompts.prompt_digest(["a", "b"])
    assert len(first) == 64
    assert first != prompts.prompt_digest(["a", "c"])
    assert first != prompts.prompt_digest(["b", "a"])
    assert prompts.prompt_digest([]) != first
    assert prompts.PROMPT_VERSION


# --- run_passes: a real photo ----------------------------------------------------------------------
def test_a_photo_with_a_two_year_delta_runs_one_age_pass_then_the_swap(portrait_root):
    key = "pg4192"
    folder = make_portrait(key, source_kind="photo", class_season=2028, photo_year=2026)
    start = (folder / passes.NORMALIZED_NAME).read_bytes()
    fake = FakeGenerate()

    result = passes.run_passes(key, generate=fake)

    assert [step["kind"] for step in result["plan"]] == ["age", "swap"]       # no base pass for a photo
    assert [entry["kind"] for entry in result["passes"]] == ["age", "swap"]
    assert result["passes"][0]["years"] == 2
    assert "years" not in result["passes"][1]
    assert result["age_delta"] == 2
    assert len(fake.calls) == 2
    # The age pass starts from the canonical crop; the swap starts from the age pass's output.
    assert fake.calls[0]["ref_image"] == start
    assert fake.calls[1]["ref_image"] != start
    assert "2 years older" in fake.calls[0]["prompt"]
    assert "white t shirt" in fake.calls[1]["prompt"]
    assert fake.calls[0]["prompt"] != fake.calls[1]["prompt"]

    # Every pass is recorded with its route and the sha256 of the image it produced.
    assert result["passes"][0]["sha256"] == hashlib.sha256(fake.outputs[0]).hexdigest()
    final = (folder / passes.PORTRAIT_NAME).read_bytes()
    assert final == fake.outputs[1]
    assert result["passes"][1]["sha256"] == hashlib.sha256(final).hexdigest()
    assert all(entry["route"] == "browser" for entry in result["passes"])

    # The manifest on disk carries the record, and `store.load` reads it back.
    stored = store.load(key)
    assert stored["passes"] == result["passes"]
    assert stored["prompt_sha256"] == result["prompt_sha256"] == prompts.prompt_digest(
        [call["prompt"] for call in fake.calls])
    assert len(stored["prompt_sha256"]) == 64
    assert stored["route"] == "browser"


def test_each_pass_is_recorded_with_the_image_that_pass_wrote(portrait_root):
    key = "pg77"
    folder = make_portrait(key, source_kind="photo", class_season=2034, photo_year=2026)
    fake = FakeGenerate()

    result = passes.run_passes(key, generate=fake)

    # An eight-year delta is two four-year edits.
    assert [step["years"] for step in result["plan"] if step["kind"] == "age"] == [4, 4]
    assert [entry["kind"] for entry in result["passes"]] == ["age", "age", "swap"]
    # Each call's reference is the image the previous call returned.
    assert [entry["sha256"] for entry in result["passes"]] == [
        hashlib.sha256(image).hexdigest() for image in fake.outputs]
    assert fake.calls[1]["ref_image"] == fake.outputs[0]
    assert fake.calls[2]["ref_image"] == fake.outputs[1]
    assert (folder / passes.PORTRAIT_NAME).read_bytes() == fake.outputs[2]
    assert "4 years older" in fake.calls[0]["prompt"]
    assert "4 years older" in fake.calls[1]["prompt"]


# --- run_passes: an invented face ----------------------------------------------------------------
def test_a_generated_source_runs_the_base_pass_then_the_swap(portrait_root):
    key = "pg5000"
    folder = make_portrait(key, source_kind="generated", class_season=2026, photo_year=2026)
    start = (folder / passes.NORMALIZED_NAME).read_bytes()
    fake = FakeGenerate()

    result = passes.run_passes(key, generate=fake)

    assert result["age_delta"] == 0
    assert [step["kind"] for step in result["plan"]] == ["base", "swap"]
    assert [entry["kind"] for entry in result["passes"]] == ["base", "swap"]
    assert fake.calls[0]["prompt"] == prompts.BASE_TEE_LOOK
    assert fake.calls[0]["ref_image"] == start
    assert fake.calls[1]["ref_image"] == fake.outputs[0]                            # the base pass's output
    assert (folder / passes.PORTRAIT_NAME).is_file()


def test_a_generated_source_with_a_later_class_is_aged_between_the_base_and_the_swap(portrait_root):
    key = "pg5001"
    make_portrait(key, source_kind="generated", class_season=2029, photo_year=2026)
    result = passes.run_passes(key, generate=FakeGenerate())
    assert [entry["kind"] for entry in result["passes"]] == ["base", "age", "swap"]
    assert result["passes"][1]["years"] == 3


# --- run_passes: routes ---------------------------------------------------------------------------
def test_the_route_is_recorded_per_pass_and_a_caller_overrides_every_pass(portrait_root):
    key = "pg4193"
    make_portrait(key, source_kind="photo", class_season=2028, photo_year=2026)
    result = passes.run_passes(key, route="agy", generate=FakeGenerate())
    assert [entry["route"] for entry in result["passes"]] == ["agy", "agy"]
    assert store.load(key)["route"] == "agy"

    # A manifest that names a team gets the jersey swap, not the tee.
    other = "pg4194"
    make_portrait(other, source_kind="photo", class_season=2028, team="LSU",
                  team_colors=["#461D7C", "#FDD023"])
    fake = FakeGenerate()
    passes.run_passes(other, generate=fake)
    assert "LSU" in fake.calls[-1]["prompt"]


# --- run_passes: dry run --------------------------------------------------------------------------
def test_a_dry_run_returns_the_plan_and_writes_nothing(portrait_root):
    key = "pg4195"
    folder = make_portrait(key, source_kind="photo", class_season=2030, photo_year=2026)
    manifest_before = (folder / store.MANIFEST_NAME).read_bytes()
    fake = FakeGenerate()

    result = passes.run_passes(key, dry_run=True, generate=fake)

    assert fake.calls == []
    assert result["dry_run"] is True
    assert result["age_delta"] == 4
    assert [step["kind"] for step in result["plan"]] == ["age", "swap"]
    assert result["passes"] == []
    assert "4 years older" in result["plan"][0]["prompt"]
    assert len(result["prompt_sha256"]) == 64
    assert (folder / store.MANIFEST_NAME).read_bytes() == manifest_before
    assert not (folder / passes.PORTRAIT_NAME).exists()


def test_a_dry_run_of_a_generated_face_plans_the_base_pass_first(portrait_root):
    make_portrait("pg4196", source_kind="generated", class_season=2027)
    result = passes.run_passes("pg4196", dry_run=True)
    assert [step["kind"] for step in result["plan"]] == ["base", "age", "swap"]


# --- run_passes: failures -------------------------------------------------------------------------
def test_a_failing_pass_leaves_the_manifest_and_the_portrait_untouched(portrait_root):
    key = "pg4197"
    folder = make_portrait(key, source_kind="photo", class_season=2028, photo_year=2026)
    previous_portrait = tiny_png(color=(1, 2, 3))
    (folder / passes.PORTRAIT_NAME).write_bytes(previous_portrait)
    manifest_before = (folder / store.MANIFEST_NAME).read_bytes()

    with pytest.raises(passes.PortraitPassError) as failure:
        passes.run_passes(key, generate=FakeGenerate(fail_on=2))

    message = str(failure.value)
    assert key in message and "swap" in message
    assert isinstance(failure.value.__cause__, RuntimeError)
    assert (folder / store.MANIFEST_NAME).read_bytes() == manifest_before
    assert store.load(key)["passes"] == []
    assert (folder / passes.PORTRAIT_NAME).read_bytes() == previous_portrait


def test_a_failed_first_pass_leaves_no_new_portrait(portrait_root):
    key = "pg4198"
    folder = make_portrait(key, source_kind="generated", class_season=2026)
    with pytest.raises(passes.PortraitPassError):
        passes.run_passes(key, generate=FakeGenerate(fail_on=1))
    assert not (folder / passes.PORTRAIT_NAME).exists()
    assert store.load(key)["passes"] == []


def test_a_pass_that_returns_nothing_is_a_named_failure(portrait_root):
    key = "pg4199"
    folder = make_portrait(key, source_kind="photo", class_season=2026)
    with pytest.raises(passes.PortraitPassError) as failure:
        passes.run_passes(key, generate=FakeGenerate(output=b""))
    assert "swap" in str(failure.value)
    assert not (folder / passes.PORTRAIT_NAME).exists()


# --- run_passes: the manifest it needs -------------------------------------------------------------
def test_a_manifest_without_a_class_season_is_refused(portrait_root):
    key = "pg4200"
    make_portrait(key, source_kind="photo", class_season=None)
    with pytest.raises(ValueError) as bad:
        passes.run_passes(key, generate=FakeGenerate())
    assert "class_season" in str(bad.value)


def test_a_manifest_with_an_unknown_source_kind_is_refused(portrait_root):
    make_portrait("pg4201", source_kind="scan", class_season=2028)
    with pytest.raises(ValueError):
        passes.run_passes("pg4201", generate=FakeGenerate())


def test_a_missing_manifest_is_a_file_not_found(portrait_root):
    with pytest.raises(FileNotFoundError):
        passes.run_passes("pg9999", generate=FakeGenerate())


def test_a_missing_stage_input_is_a_file_not_found(portrait_root):
    make_portrait("pg4202", source_kind="photo", class_season=2028, normalized=False, source=False)
    with pytest.raises(FileNotFoundError):
        passes.run_passes("pg4202", generate=FakeGenerate())


def test_a_raw_source_is_the_stage_input_when_there_is_no_canonical_crop(portrait_root):
    key = "pg4203"
    folder = make_portrait(key, source_kind="generated", class_season=2026, normalized=False)
    start = (folder / "source.png").read_bytes()
    fake = FakeGenerate()
    passes.run_passes(key, generate=fake)
    assert fake.calls[0]["ref_image"] == start


def test_a_backend_config_on_the_manifest_reaches_the_generator(portrait_root):
    key = "pg4204"
    make_portrait(key, source_kind="photo", class_season=2026,
                  backend_config={"command": "run-browser", "out_dir": "/tmp/out"})
    fake = FakeGenerate()
    passes.run_passes(key, backend="browser", generate=fake)
    assert fake.calls[0]["backend"] == "browser"
    assert fake.calls[0]["config"] == {"command": "run-browser", "out_dir": "/tmp/out"}


def test_the_run_result_is_json_safe(portrait_root):
    key = "pg4205"
    make_portrait(key, source_kind="photo", class_season=2028)
    result = passes.run_passes(key, generate=FakeGenerate())
    json.dumps(result)                                     # the record a CLI or a review sheet may print
    assert result["manifest"]["player_key"] == key
