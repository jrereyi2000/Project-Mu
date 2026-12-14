import json

import pytest

import tools.character_sheets as cs


PROMPTS = [
    "01_base.txt",
    "02_deage_face.txt",
    "03_age_face.txt",
    "04_physique.txt",
    "05_deage_body.txt",
    "06_nfl_portrait.txt",
    "07_uniform.txt",
    "08_college_portrait.txt",
]


def build_tree(tmp_path):
    app = tmp_path / "appearances"
    prompts = app / "prompts"
    prompts.mkdir(parents=True)
    for name in PROMPTS:
        if name == "07_uniform.txt":
            text = "The jersey number is {NUMBER}."
        elif name in ("02_deage_face.txt", "03_age_face.txt"):
            text = "target {TARGET_AGE}"
        else:
            text = "plain prompt"
        (prompts / name).write_text(text + "\n")
    for team in ("ulm", "oregon", "osu", "usc", "panthers"):
        folder = app / "references" / "teams" / team
        folder.mkdir(parents=True)
        for kind, ext in (("jersey", "jpg"), ("home", "webp"), ("away", "webp"),
                          ("college", "png")):
            (folder / f"{kind}.{ext}").write_bytes(b"x")
    character = app / "characters" / "tester"
    (character / "inputs").mkdir(parents=True)
    (character / "inputs" / "base.png").write_bytes(b"x")
    (character / "inputs" / "body_ref.png").write_bytes(b"x")
    return app, prompts, character


def manifest_for(character, scope="principal"):
    manifest = {
        "slug": "tester",
        "display_name": "Tester",
        "scope": scope,
        "base": "inputs/base.png",
        "body_ref": "inputs/body_ref.png",
        "base_label": "20s",
        "jersey": "../../references/teams/panthers/jersey.jpg",
        "ages": [
            {"label": "10s", "age": 18, "college_team": "ULM", "college_number": "22"},
            {"label": "20s", "age": 22, "college_team": "Oregon",
             "college_number": "22", "nfl_team": "Panthers", "nfl_number": "26"},
            {"label": "30s", "age": 30, "nfl_team": "Panthers", "nfl_number": "26"},
        ],
        "_dir": character,
    }
    return manifest


def test_principal_jobs(tmp_path, monkeypatch):
    app, prompts, character = build_tree(tmp_path)
    monkeypatch.setattr(cs, "APP", app)
    monkeypatch.setattr(cs, "PROMPTS", prompts)

    jobs = cs.jobs_for(manifest_for(character))
    ids = {job["id"] for job in jobs}

    assert len(jobs) == 15
    assert "tester/base_20s" in ids
    assert "tester/base_10s" in ids
    assert "tester/base_30s" in ids
    assert "tester/full_body_10s" in ids
    assert "tester/full_body_30s" not in ids
    assert "tester/nfl_portrait_30s" in ids
    assert "tester/college_portrait_20s" in ids
    assert "tester/ulm_home_uniform_base_10s" in ids
    assert not any("uniform_base_30s" in job["id"] for job in jobs)

    uniforms = [job for job in jobs if job["id"].endswith("uniform_base_20s")]
    assert len(uniforms) == 4  # oregon + panthers, home and away
    college = next(job for job in jobs if job["id"] == "tester/college_portrait_10s")
    assert college["prompt"].endswith("Image 2 -> the ULM college uniform.")
    assert "The jersey number is 22." in next(
        job for job in jobs if job["id"] == "tester/ulm_home_uniform_base_10s"
    )["prompt"]
    assert "jersey number" not in next(
        job for job in jobs if job["id"] == "tester/nfl_portrait_20s"
    )["prompt"]
    assert "18" in next(
        job for job in jobs if job["id"] == "tester/base_10s"
    )["prompt"]


def test_side_scope_skips_portraits_and_uniforms(tmp_path, monkeypatch):
    app, prompts, character = build_tree(tmp_path)
    monkeypatch.setattr(cs, "APP", app)
    monkeypatch.setattr(cs, "PROMPTS", prompts)

    jobs = cs.jobs_for(manifest_for(character, scope="side"))
    ids = {job["id"] for job in jobs}

    assert len(jobs) == 6  # base + 2 age variants + 3 physiques
    assert not any("nfl_portrait" in job_id for job_id in ids)
    assert not any("uniform" in job_id for job_id in ids)
    assert "tester/full_body_10s" in ids


def test_portrait_scope_is_base_only(tmp_path, monkeypatch):
    app, prompts, character = build_tree(tmp_path)
    monkeypatch.setattr(cs, "APP", app)
    monkeypatch.setattr(cs, "PROMPTS", prompts)

    jobs = cs.jobs_for(manifest_for(character, scope="portrait"))
    assert len(jobs) == 1
    assert jobs[0]["id"] == "tester/base_20s"
