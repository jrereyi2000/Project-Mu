"""The portrait review sheet and its verdict command
(DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN.md §2.9, §4, U7).

Everything here is offline: the portrait tree is a `tmp_path` (`MU_PORTRAIT_DIR`), the portraits are
tiny PIL images, and the CLI runs as a subprocess against the same scratch tree. No test reads or
writes a database, and the sheet must never reach the network — so no `<link>`, no CDN script and no
`src` other than an inline `data:` image.
"""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

from headshots.portraits import review, store

REPO_ROOT = Path(__file__).resolve().parents[1]


# --- fixtures -------------------------------------------------------------------------------------
@pytest.fixture
def portrait_root(tmp_path, monkeypatch):
    """An empty portrait tree, through the environment the store reads on every call."""
    root = tmp_path / "portraits"
    monkeypatch.setenv("MU_PORTRAIT_DIR", str(root))
    return root


def make_portrait(root, key, *, name=None, position="QB", season=2030, route="browser",
                  passes=(2, 4), qa=None, approved=False, source_kind="photo",
                  source=True, normalized=True, result=True, mode="RGB"):
    """One portrait folder: `source.*`, `normalized.png` and `portrait.png` as asked, then its row."""
    folder = root / key
    folder.mkdir(parents=True, exist_ok=True)
    colour = (90, 110, 140)
    if source:
        Image.new(mode, (64, 82), colour + (255,) if mode == "RGBA" else colour).save(folder / "source.png")
    if normalized:
        Image.new("RGB", (64, 82), (70, 90, 120)).save(folder / "normalized.png")
    if result:
        Image.new("RGB", (64, 82), (40, 60, 90)).save(folder / "portrait.png")
    store.save(key, store.new_manifest(
        name=name or key, position=position, class_season=season, route=route, passes=list(passes),
        qa=qa or {"eyeball": None, "note": ""}, approved=approved,
        source_kind=source_kind, photo_year=2026 if source_kind == "photo" else None,
    ))
    return folder


@pytest.fixture
def class_2030(portrait_root):
    """Three portraits: one approved, one rejected with a note, one still unreviewed."""
    make_portrait(portrait_root, "pg1", name="John Smith", position="QB", qa={"eyeball": "ok", "note": ""})
    make_portrait(portrait_root, "pg2", name="Marcus Reed", position="WR",
                  route="openai", passes=(4, 8), mode="RGBA",
                  qa={"eyeball": "reject", "note": "too old"}, approved=False)
    make_portrait(portrait_root, "mu3", name="Émile D'Angelo", position="LB",
                  source_kind="generated", route="agy", passes=())
    return portrait_root


# --- the sheet ------------------------------------------------------------------------------------
def test_sheet_names_every_portrait_and_embeds_its_images(class_2030, tmp_path):
    sheet = review.build_sheet(2030, tmp_path / "sheet.html")
    text = sheet.read_text(encoding="utf-8")

    assert sheet.exists() and sheet.name == "sheet.html"
    for key in ("pg1", "pg2", "mu3"):
        assert key in text, key
        assert f'id="{key}"' in text
        assert f"mark --key {key} --ok" in text
        assert f"mark --key {key} --reject --note" in text
    for name in ("John Smith", "Marcus Reed", "Émile D&#x27;Angelo"):
        assert name in text
    for detail in ("QB", "WR", "LB", "browser", "openai", "agy", "2 → 4", "4 → 8", "none",
                   "photo 2026", "generated"):
        assert detail in text, detail
    assert "too old" in text
    assert '<b>1</b> ok' in text and '<b>1</b> rejected' in text and '<b>1</b> unreviewed' in text

    # Three cards, each with a source and a result: six inlined images, nothing fetched.
    assert text.count("data:image/jpeg;base64,") >= 6
    sources = re.findall(r'src="([^"]*)"', text)
    assert sources and all(src.startswith("data:image/") for src in sources)
    assert "<link" not in text and "cdn" not in text.lower() and "http://" not in text \
        and "https://" not in text


def test_sheet_is_one_file_that_survives_being_moved(class_2030, tmp_path):
    sheet = review.build_sheet(2030, tmp_path / "sheet.html")
    moved = tmp_path / "elsewhere" / "copied.html"
    moved.parent.mkdir()
    moved.write_text(sheet.read_text(encoding="utf-8"), encoding="utf-8")

    text = moved.read_text(encoding="utf-8")
    assert "pg1" in text and text.count("data:image/jpeg;base64,") >= 6
    assert "file:" not in text and "src=\"./" not in text


def test_sheet_defaults_beside_the_class_and_notes_a_missing_image(portrait_root):
    make_portrait(portrait_root, "pg9", name="No Photos", source=False, normalized=False, result=False)

    sheet = review.build_sheet(2030)

    assert sheet == (portrait_root / "review" / "class_2030.html").resolve()
    text = sheet.read_text(encoding="utf-8")
    assert "pg9" in text
    assert text.count('class="missing"') == 2


def test_sheet_of_an_empty_class_says_so(portrait_root, tmp_path):
    sheet = review.build_sheet(2031, tmp_path / "empty.html")

    text = sheet.read_text(encoding="utf-8")
    assert "No portraits in the 2031 class" in text
    assert "<article" not in text


def test_sheet_of_a_root_with_no_tree_at_all_says_so(tmp_path):
    sheet = review.build_sheet(2032, tmp_path / "none.html", root=tmp_path / "absent")

    assert "No portraits in the 2032 class" in sheet.read_text(encoding="utf-8")


def test_sheet_reads_an_explicit_root_without_touching_the_environment(tmp_path, monkeypatch):
    other = tmp_path / "scratch"
    monkeypatch.setenv("MU_PORTRAIT_DIR", str(other))
    make_portrait(other, "pg7", name="Scratch Class")
    monkeypatch.setenv("MU_PORTRAIT_DIR", str(tmp_path / "empty"))

    sheet = review.build_sheet(2030, tmp_path / "root.html", root=other)

    assert "Scratch Class" in sheet.read_text(encoding="utf-8")
    assert os.environ["MU_PORTRAIT_DIR"] == str(tmp_path / "empty")


# --- the verdict ----------------------------------------------------------------------------------
def test_mark_ok_writes_qa_eyeball(portrait_root):
    make_portrait(portrait_root, "pg1")

    manifest = review.mark("pg1", "ok")

    assert manifest["qa"] == {"eyeball": "ok", "note": ""}
    assert store.load("pg1")["qa"]["eyeball"] == "ok"


def test_mark_reject_writes_the_note(portrait_root):
    make_portrait(portrait_root, "pg1")

    manifest = review.mark("pg1", "reject", note="too old")

    assert manifest["qa"] == {"eyeball": "reject", "note": "too old"}
    assert store.load("pg1")["qa"]["note"] == "too old"


def test_mark_refuses_an_unknown_key_and_writes_nothing(portrait_root):
    make_portrait(portrait_root, "pg1")

    with pytest.raises(FileNotFoundError):
        review.mark("pg404", "ok")

    assert not (portrait_root / "pg404").exists()
    assert store.load("pg1")["qa"]["eyeball"] is None


def test_mark_refuses_an_invalid_verdict_and_leaves_the_manifest_alone(portrait_root):
    make_portrait(portrait_root, "pg1")
    before = store.manifest_path("pg1").read_text(encoding="utf-8")

    for verdict in ("maybe", "", None, "OK", "approved"):
        with pytest.raises(ValueError):
            review.mark("pg1", verdict)

    assert store.manifest_path("pg1").read_text(encoding="utf-8") == before


# --- CLI ------------------------------------------------------------------------------------------
def _run(*args, root, tmp_path):
    env = dict(os.environ)
    env["MU_PORTRAIT_DIR"] = str(root)
    env["PYTHONPATH"] = str(REPO_ROOT)
    return subprocess.run([sys.executable, "-m", "headshots.portraits.review", *args],
                          cwd=str(REPO_ROOT), env=env, capture_output=True, text=True, timeout=120)


def test_cli_writes_a_sheet_and_records_a_rejection(class_2030, tmp_path):
    out = tmp_path / "cli.html"
    sheet = _run("sheet", "--class-season", "2030", "--out", str(out), root=class_2030, tmp_path=tmp_path)

    assert sheet.returncode == 0, sheet.stderr
    assert out.exists()
    text = out.read_text(encoding="utf-8")
    for key in ("pg1", "pg2", "mu3"):
        assert key in text

    marked = _run("mark", "--key", "mu3", "--reject", "--note", "eyes closed",
                  root=class_2030, tmp_path=tmp_path)

    assert marked.returncode == 0, marked.stderr
    assert store.load("mu3")["qa"] == {"eyeball": "reject", "note": "eyes closed"}


def test_cli_mark_needs_a_verdict(class_2030, tmp_path):
    failed = _run("mark", "--key", "pg1", root=class_2030, tmp_path=tmp_path)

    assert failed.returncode != 0
    assert store.load("pg1")["qa"]["eyeball"] == "ok"


def test_cli_help_exits_zero(class_2030):
    for args in (("--help",), ("sheet", "--help"), ("mark", "--help")):
        result = _run(*args, root=class_2030, tmp_path=class_2030)
        assert result.returncode == 0, result.stderr
    assert "sheet" in _run("--help", root=class_2030, tmp_path=class_2030).stdout
