"""The portrait store, the canonical crop and the ESPN source collection
(DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN.md §2.6, §4).

Everything here is offline: the portrait tree is a `tmp_path` (`MU_PORTRAIT_DIR`), the class is a JSON file,
and every network call is a fake fetcher over a made-up team list and roster. No test opens a database: the
`draft_prospects` reader is checked against an in-memory sqlite connection.
"""

import io
import json
import sqlite3
import subprocess
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from headshots.portraits import normalize as portrait_normalize
from headshots.portraits import store
from tools import portrait_sources as sources

REPO_ROOT = Path(__file__).resolve().parents[1]


# --- fixtures -------------------------------------------------------------------------------------
@pytest.fixture
def portrait_root(tmp_path, monkeypatch):
    """An empty portrait tree, through the environment the store reads on every call."""
    root = tmp_path / "portraits"
    monkeypatch.setenv("MU_PORTRAIT_DIR", str(root))
    return root


@pytest.fixture(autouse=True)
def clean_write_rows():
    sources.reset_write_rows()
    yield
    sources.reset_write_rows()


def save(key, **fields):
    fields.setdefault("class_season", 2030)
    fields.setdefault("name", key)
    return store.save(key, store.new_manifest(**fields))


# --- store: keys ----------------------------------------------------------------------------------
def test_key_for_uses_the_pgid_and_survives_a_rename():
    assert store.key_for({"pgid": 4192, "name": "John Smith", "position": "QB"}) == "pg4192"
    assert store.key_for({"pgid": "4192", "name": "J. Smith", "position": "QB"}) == "pg4192"
    assert store.key_for({"madden_pgid": 7}) == "pg7"
    renamed = {"pgid": 4192, "name": "Jonathan Smith", "position": "WR", "class_season": 2030}
    assert store.key_for(renamed) == "pg4192"


def test_key_for_uses_the_player_id_before_a_name():
    assert store.key_for({"player_id": 42, "name": "John Smith", "class_season": 2030}) == "mu42"
    assert store.key_for({"id": 42, "name": "John Smith"}) == "mu42"
    # The name is not part of a key that has an id, so a rename keeps the folder.
    assert store.key_for({"player_id": 42, "name": "A"}) == store.key_for({"player_id": 42, "name": "B"})


def test_key_for_falls_back_to_a_name_slug():
    assert store.key_for({"name": "A.J. Brown", "position": "WR", "class_season": 2030}) == \
        "s2030-aj-brown-wr"
    assert store.key_for({"name": "José Álvarez Jr.", "position": "SS", "draft_season": 2031}) == \
        "s2031-jose-alvarez-ss"
    # A name-only key changes when the name does; that is why it is the last resort.
    assert store.key_for({"name": "John Smith", "position": "QB", "class_season": 2030}) != \
        store.key_for({"name": "Jonathan Smith", "position": "QB", "class_season": 2030})


def test_key_for_refuses_a_player_it_cannot_key():
    with pytest.raises(ValueError):
        store.key_for({"name": "John Smith", "position": "QB"})          # no id, no season
    with pytest.raises(ValueError):
        store.key_for({"position": "QB", "class_season": 2030})          # no id, no name
    with pytest.raises(ValueError):
        store.key_for({"pgid": "not-a-number"})


def test_portrait_root_is_the_repo_tree_until_the_environment_says_otherwise(monkeypatch, tmp_path):
    monkeypatch.delenv("MU_PORTRAIT_DIR", raising=False)
    assert store.PORTRAIT_ROOT == REPO_ROOT / "data" / "portraits"
    assert store.portrait_root() == REPO_ROOT / "data" / "portraits"
    monkeypatch.setenv("MU_PORTRAIT_DIR", str(tmp_path / "elsewhere"))
    assert store.portrait_root() == tmp_path / "elsewhere"


def test_portrait_dir_refuses_a_key_that_could_escape_the_tree(portrait_root):
    for bad in ("", ".", "..", "../x", "a/b", "a\\b"):
        with pytest.raises(ValueError):
            store.portrait_dir(bad)


# --- store: manifests -----------------------------------------------------------------------------
def test_manifest_round_trip_keeps_every_field_and_unknown_keys(portrait_root):
    key = "pg1"
    manifest = store.new_manifest(
        name="John Smith", position="QB", pgid=1, class_season=2030, source_kind="photo",
        photo_year=2026, source_url="https://example.test/1.png", route="espn", passes=[2, 4],
        prompt_sha256="a" * 64, qa={"eyeball": "ok", "note": "looks right"}, portrait_id=6001, approved=True)
    manifest["later_unit_field"] = {"by": "U6", "n": 2}

    path = store.save(key, manifest)

    assert path == portrait_root / key / "manifest.json"
    loaded = store.load(key)
    assert loaded == {**manifest, "player_key": key, "updated_at": loaded["updated_at"]}
    assert loaded["later_unit_field"] == {"by": "U6", "n": 2}
    assert loaded["updated_at"].endswith("Z")
    assert not (portrait_root / key / "manifest.json.tmp").exists()


def test_save_fills_the_plan_fields_a_caller_omits(portrait_root):
    store.save("mu7", {"name": "Absent Guy", "class_season": 2030})
    loaded = store.load("mu7")
    for field in ("player_key", "name", "position", "pgid", "class_season", "source_kind", "photo_year",
                  "source_url", "source_note", "route", "passes", "prompt_sha256", "qa", "portrait_id",
                  "approved", "updated_at"):
        assert field in loaded, field
    assert loaded["source_kind"] == "generated"
    assert loaded["passes"] == [] and loaded["qa"] == {"eyeball": None, "note": ""}
    assert loaded["approved"] is False


def test_two_new_manifests_do_not_share_their_lists(portrait_root):
    first, second = store.new_manifest(), store.new_manifest()
    first["passes"].append(2)
    first["qa"]["eyeball"] = "ok"
    assert second["passes"] == [] and second["qa"]["eyeball"] is None


def test_load_names_the_missing_manifest(portrait_root):
    with pytest.raises(FileNotFoundError):
        store.load("pg404")


def test_set_qa_writes_the_verdict_and_refuses_an_unknown_one(portrait_root):
    save("pg2", name="John Smith", source_kind="photo")
    assert store.set_qa("pg2", "ok", "approved by JR")["qa"] == {"eyeball": "ok", "note": "approved by JR"}
    assert store.set_qa("pg2", "reject", "mouth wrong")["qa"] == {"eyeball": "reject", "note": "mouth wrong"}
    with pytest.raises(ValueError):
        store.set_qa("pg2", "maybe", "")
    assert store.load("pg2")["qa"]["eyeball"] == "reject"


def test_iter_class_returns_one_class_sorted_by_key(portrait_root):
    save("pg3", name="C")
    save("mu2", name="B")
    save("s2030-zed-zz-xx", name="A", position="XX")
    save("pg9", name="D", class_season=2029)

    rows = store.iter_class(2030)
    assert [row["player_key"] for row in rows] == ["mu2", "pg3", "s2030-zed-zz-xx"]
    assert {row["class_season"] for row in rows} == {2030}
    assert [row["player_key"] for row in store.iter_class(2029)] == ["pg9"]
    assert store.iter_class(2031) == []


def test_iter_class_skips_a_folder_without_a_manifest_and_a_broken_one(portrait_root):
    save("pg1", name="Good")
    (portrait_root / "pg2").mkdir(parents=True)
    (portrait_root / "pg2" / "source.png").write_bytes(b"not a manifest")
    (portrait_root / "pg3").mkdir()
    (portrait_root / "pg3" / "manifest.json").write_text("{not json", encoding="utf-8")
    assert [row["player_key"] for row in store.iter_class(2030)] == ["pg1"]


def test_the_package_re_exports_the_store_and_the_crop():
    from headshots.portraits import (PORTRAIT_ROOT, iter_class, key_for, load, normalize_source_photo,
                                     save as package_save, set_qa)
    assert PORTRAIT_ROOT == store.PORTRAIT_ROOT
    assert (key_for, load, package_save, iter_class, set_qa) == \
        (store.key_for, store.load, store.save, store.iter_class, store.set_qa)
    assert normalize_source_photo is portrait_normalize.normalize_source_photo


# --- normalisation --------------------------------------------------------------------------------
class FakeFace:
    """One detected face: InsightFace's attributes, as `landmarks.largest_face` reads them."""

    def __init__(self, points, score=0.99):
        self.landmark_2d_68 = points
        self.det_score = score
        self.bbox = [float(points[:, 0].min()), float(points[:, 1].min()),
                     float(points[:, 0].max()), float(points[:, 1].max())]


def oval_photo(width=1200, height=1500, *, head=(0.50, 0.30, 0.30, 0.10)):
    """A portrait-like synthetic photo: a dark oval head on a light background, no transparency.

    `head` is (centre x, top y, height as a share of the canvas height, half-width as a share of the width).
    """
    image = Image.new("RGB", (width, height), (232, 226, 214))
    draw = ImageDraw.Draw(image)
    cx, top, head_h, half = head
    draw.ellipse([width * cx - width * half, height * top, width * cx + width * half,
                  height * (top + head_h)], fill=(64, 52, 44))
    return image


def oval_detector(bgr):
    """A stand-in face detector: the dark oval's own box places the jaw and eyes, so it works at any size."""
    grey = np.asarray(bgr, dtype=np.float32).mean(axis=2)
    mask = grey < 100.0
    ys, xs = np.nonzero(mask)
    if xs.size == 0:
        return []
    x0, x1 = float(xs.min()), float(xs.max())
    y0, y1 = float(ys.min()), float(ys.max())
    eye_y = y0 + 0.45 * (y1 - y0)
    jaw_left, jaw_right = x0 + 0.10 * (x1 - x0), x1 - 0.10 * (x1 - x0)
    centre = (jaw_left + jaw_right) / 2.0
    points = np.zeros((68, 2))
    points[:, 0], points[:, 1] = centre, eye_y
    points[0] = (jaw_left, y1 - 0.25 * (y1 - eye_y))
    points[16] = (jaw_right, y1 - 0.25 * (y1 - eye_y))
    points[8] = (centre, y1)
    points[36:42] = [[jaw_left, eye_y], [jaw_left + 2, eye_y], [jaw_left + 4, eye_y],
                     [jaw_left + 6, eye_y], [jaw_left + 8, eye_y], [jaw_left + 10, eye_y]]
    points[42:48] = [[jaw_right - 10, eye_y], [jaw_right - 8, eye_y], [jaw_right - 6, eye_y],
                     [jaw_right - 4, eye_y], [jaw_right - 2, eye_y], [jaw_right, eye_y]]
    return [FakeFace(points)]


def no_face(bgr):
    return []


def dark_box(image):
    """The (x0, y0, x1, y1) of the synthetic head in a normalised RGBA image."""
    rgba = np.asarray(image.convert("RGBA"), dtype=np.int16)
    greys = rgba[:, :, :3].mean(axis=2)
    mask = (greys < 100.0) & (rgba[:, :, 3] > 128)
    ys, xs = np.nonzero(mask)
    assert xs.size, "the synthetic head vanished from the normalised image"
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def test_normalize_frames_a_photo_on_the_canonical_box():
    result = portrait_normalize.normalize_source_photo(oval_photo(), detector=oval_detector)
    assert result.mode == "RGBA" and result.size == (896, 1152)

    x0, y0, x1, y1 = dark_box(result)
    assert abs((x0 + x1) / 2 - 448) <= 12, "the head is centred horizontally"
    head_share = (y1 - y0) / 1152
    assert 0.32 <= head_share <= 0.38, f"the head fills {head_share:.3f} of the frame's height"
    assert 0.15 <= y0 / 1152 <= 0.30, "the head sits below a small headroom, not against the top"


def test_normalize_is_idempotent_on_a_photo():
    first = portrait_normalize.normalize_source_photo(oval_photo(), detector=oval_detector)
    second = portrait_normalize.normalize_source_photo(first, detector=oval_detector)
    assert second.size == first.size
    difference = np.abs(np.asarray(first, dtype=np.int16) - np.asarray(second, dtype=np.int16))
    assert difference.mean() < 3.0, f"a second crop differs by {difference.mean():.2f} on average"
    first_box, second_box = dark_box(first), dark_box(second)
    assert max(abs(a - b) for a, b in zip(first_box, second_box)) <= 4


def cutout(width=900, height=1200):
    """A media-day cutout: an opaque head-and-shoulders oval on a transparent canvas."""
    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.ellipse([width * 0.28, height * 0.17, width * 0.72, height * 0.75], fill=(78, 62, 50, 255))
    return image


def test_normalize_falls_back_to_the_alpha_box_for_a_cutout():
    result = portrait_normalize.normalize_source_photo(cutout(), detector=no_face)
    assert result.size == (896, 1152)
    alpha = np.asarray(result, dtype=np.int16)[:, :, 3]
    rows = np.nonzero(alpha.max(axis=1) > 0)[0]
    assert 54 <= rows.min() <= 62, f"the converter's 5% headroom, not {rows.min()} px"
    assert rows.max() >= 1148, "the subject is anchored to the bottom of the frame"


def test_normalize_is_idempotent_on_a_cutout():
    first = portrait_normalize.normalize_source_photo(cutout(), detector=no_face)
    second = portrait_normalize.normalize_source_photo(first, detector=no_face)
    assert second.size == first.size
    difference = np.abs(np.asarray(first, dtype=np.int16) - np.asarray(second, dtype=np.int16))
    assert difference.mean() < 3.0, f"a second crop differs by {difference.mean():.2f} on average"


def test_normalize_keeps_the_background_as_the_source_has_it():
    photo = oval_photo()
    result = portrait_normalize.normalize_source_photo(photo, detector=oval_detector)
    corner = result.getpixel((4, 4))
    assert corner == (232, 226, 214, 255), "an opaque photo stays opaque: no background removal"


def test_normalize_returns_896_by_1152_when_no_face_is_found():
    result = portrait_normalize.normalize_source_photo(oval_photo(), detector=no_face)
    assert result.size == (896, 1152)
    assert result.mode == "RGBA"


def test_normalize_accepts_a_size_and_refuses_a_bad_one():
    assert portrait_normalize.normalize_source_photo(cutout(), size=(80, 120),
                                                     detector=no_face).size == (80, 120)
    with pytest.raises(ValueError):
        portrait_normalize.normalize_source_photo(cutout(), size=(0, 120), detector=no_face)


# --- source collection: ESPN fixtures --------------------------------------------------------------
def headshot(athlete_id):
    return f"https://example.test/headshots/{athlete_id}.png"


def athlete(athlete_id, name, *, href=True):
    return {"id": athlete_id, "fullName": name, "position": {"abbreviation": "QB"},
            "headshot": ({"href": headshot(athlete_id)} if href else {})}


TEAMS_PAYLOAD = {"sports": [{"id": "2", "leagues": [{"id": "23", "teams": [
    {"team": {"id": "61", "location": "Georgia", "name": "Bulldogs", "displayName": "Georgia Bulldogs",
              "shortDisplayName": "Georgia", "abbreviation": "UGA", "slug": "georgia-bulldogs"}},
    {"team": {"id": "194", "location": "Ohio State", "name": "Buckeyes",
              "displayName": "Ohio State Buckeyes", "shortDisplayName": "Ohio State",
              "abbreviation": "OSU", "slug": "ohio-state-buckeyes"}},
    {"team": {"id": "26", "location": "Miami", "name": "Hurricanes", "displayName": "Miami Hurricanes",
              "shortDisplayName": "Miami", "abbreviation": "MIA", "slug": "miami-hurricanes"}},
    {"team": {"id": "193", "location": "Miami (OH)", "name": "RedHawks", "displayName": "Miami (OH) RedHawks",
              "shortDisplayName": "Miami", "abbreviation": "M-OH", "slug": "miami-oh-redhawks"}},
]}]}]}

ROSTER_PAYLOADS = {
    sources.ESPN_ROSTER_URL.format(team_id="61"): {"athletes": [
        {"position": "offense", "items": [
            athlete("101", "John Smith"),
            athlete("102", "Michael Jordan"),
            athlete("103", "Michael Jordan"),
            athlete("104", "Travis Etienne"),
        ]}]},
    sources.ESPN_ROSTER_URL.format(team_id="194"): {"athletes": [
        {"items": [athlete("201", "Ohio Kid"), athlete("202", "Photo Less", href=False)]}]},
}

PLAYERS = [
    {"name": "John Smith", "position": "QB", "college": "Georgia"},
    {"name": "Michael Jordan", "position": "WR", "college": "Georgia"},
    {"name": "Photo Less", "position": "LB", "college": "Ohio State"},
    {"name": "Absent Guy", "position": "RB", "college": "Ohio State"},
    {"name": "Miami Man", "position": "CB", "college": "Miami"},
    {"name": "Transfer Kid", "position": "TE", "college": "Nowhere U"},
    {"name": "Orphan Jones", "position": "DT", "college": "Nowhere U"},
    {"name": "Travis Etienne Jr.", "position": "RB", "college": "Georgia"},
]

CSV_TEXT = "name,school,url\nOrphan Jones,Nowhere U,https://example.test/csv/orphan.png\n"


def tiny_png():
    buffer = io.BytesIO()
    oval_photo(240, 300).save(buffer, format="PNG")
    return buffer.getvalue()


class FakeNet:
    """The injectable network: a URL → payload table that records every call."""

    def __init__(self, json_payloads=None, byte_payloads=None):
        self.json_payloads = json_payloads if json_payloads is not None else {}
        self.byte_payloads = byte_payloads if byte_payloads is not None else {}
        self.json_calls: list[str] = []
        self.byte_calls: list[str] = []

    def json(self, url):
        self.json_calls.append(url)
        return self.json_payloads[url]

    def bytes(self, url):
        self.byte_calls.append(url)
        return self.byte_payloads[url]


@pytest.fixture
def espn_net():
    png = tiny_png()
    payloads = dict(ROSTER_PAYLOADS)
    payloads[sources.ESPN_TEAMS_URL] = TEAMS_PAYLOAD
    return FakeNet(payloads, {headshot("101"): png, headshot("104"): png,
                              "https://example.test/csv/orphan.png": png})


@pytest.fixture
def normalized_calls(monkeypatch):
    """Stop the collection test from loading InsightFace: a stub crop that records what it was given."""
    calls = []

    def fake_normalize(image, *, size=portrait_normalize.TARGET_SIZE, detector=None):
        calls.append(tuple(image.size))
        return Image.new("RGBA", size, (0, 0, 0, 0))

    monkeypatch.setattr(sources.portrait_normalize, "normalize_source_photo", fake_normalize)
    return calls


def write_players(tmp_path, players=None):
    path = tmp_path / "class.json"
    path.write_text(json.dumps(players or PLAYERS), encoding="utf-8")
    return path


def write_csv(tmp_path):
    path = tmp_path / "overrides.csv"
    path.write_text(CSV_TEXT, encoding="utf-8")
    return path


# --- source collection: resolution ----------------------------------------------------------------
def test_collect_matches_by_normalised_name_and_school(portrait_root, espn_net, normalized_calls, tmp_path):
    report = sources.collect(2030, PLAYERS, csv_path=write_csv(tmp_path),
                             fetch_json=espn_net.json, fetch_bytes=espn_net.bytes)

    assert report["players"] == len(PLAYERS)
    assert report["photo"] == 3 and report["generated"] == 5
    assert report["layers"] == {"espn": 2, "csv": 1, "generated": 5}
    # One team list, one roster read per school — Georgia once for its three players, no Miami read.
    assert espn_net.json_calls[0] == sources.ESPN_TEAMS_URL
    assert sum(1 for url in espn_net.json_calls if "/teams/61/roster" in url) == 1
    assert sum(1 for url in espn_net.json_calls if "/teams/194/roster" in url) == 1
    assert not any("/teams/26/roster" in url for url in espn_net.json_calls)
    assert espn_net.byte_calls == [headshot("101"), "https://example.test/csv/orphan.png", headshot("104")]
    assert normalized_calls == [(240, 300)] * 3

    john = store.load("s2030-john-smith-qb")
    assert john["source_kind"] == "photo" and john["source_url"] == headshot("101")
    assert john["route"] == "espn" and john["photo_year"] == date.today().year
    assert john["class_season"] == 2030 and john["qa"] == {"eyeball": None, "note": ""}
    assert john["approved"] is False and john["passes"] == []
    assert (portrait_root / "s2030-john-smith-qb" / "source.png").read_bytes() == espn_net.byte_payloads[headshot("101")]
    normalised = Image.open(portrait_root / "s2030-john-smith-qb" / "normalized.png")
    assert normalised.size == (896, 1152)

    # The suffix is dropped the same way the roster's own names are, so the junior still matches (and the
    # key's slug drops it too, while the manifest keeps the name the class gave him).
    travis = store.load("s2030-travis-etienne-rb")
    assert travis["source_kind"] == "photo" and travis["source_url"] == headshot("104")
    assert travis["name"] == "Travis Etienne Jr."

    # A CSV row overrides the API for a player it cannot resolve.
    orphan = store.load("s2030-orphan-jones-dt")
    assert orphan["source_kind"] == "photo" and orphan["route"] == "csv"
    assert orphan["source_url"] == "https://example.test/csv/orphan.png"

    rows = {row["player_key"]: row for row in sources.write_rows()}
    assert len(rows) == len(PLAYERS)
    assert rows["s2030-john-smith-qb"]["source_layer"] == "espn"
    assert rows["s2030-orphan-jones-dt"]["source_layer"] == "csv"
    assert rows["s2030-absent-guy-rb"]["source_layer"] == "generated"


def test_collect_reports_an_ambiguous_name_instead_of_guessing(portrait_root, espn_net, normalized_calls,
                                                               tmp_path):
    sources.collect(2030, PLAYERS, csv_path=write_csv(tmp_path),
                    fetch_json=espn_net.json, fetch_bytes=espn_net.bytes)
    row = store.load("s2030-michael-jordan-wr")
    assert row["source_kind"] == "generated"
    assert "ambiguous" in row["source_note"]
    assert "2 athletes named" in row["source_note"]
    assert row["source_url"] is None and row["photo_year"] is None and row["route"] is None
    # Nothing was downloaded and no source was written for him.
    assert sorted(path.name for path in (portrait_root / "s2030-michael-jordan-wr").iterdir()) == \
        ["manifest.json"]
    assert headshot("102") not in espn_net.byte_calls and headshot("103") not in espn_net.byte_calls


@pytest.mark.parametrize("key, phrase", [
    ("s2030-photo-less-lb", "has no headshot"),
    ("s2030-absent-guy-rb", "no athlete named"),
    ("s2030-miami-man-cb", "ambiguous school"),
    ("s2030-transfer-kid-te", "no ESPN school match"),
])
def test_collect_writes_a_generated_row_with_its_reason(portrait_root, espn_net, normalized_calls, tmp_path,
                                                        key, phrase):
    sources.collect(2030, PLAYERS, csv_path=write_csv(tmp_path),
                    fetch_json=espn_net.json, fetch_bytes=espn_net.bytes)
    row = store.load(key)
    assert row["source_kind"] == "generated"
    assert phrase in row["source_note"]
    assert row["player_key"] == key and row["class_season"] == 2030


def test_collect_honours_limit(portrait_root, espn_net, normalized_calls, tmp_path):
    report = sources.collect(2030, PLAYERS, csv_path=write_csv(tmp_path), limit=2,
                             fetch_json=espn_net.json, fetch_bytes=espn_net.bytes)
    assert report["players"] == 2
    assert len(sources.write_rows()) == 2
    assert [row["player_key"] for row in store.iter_class(2030)] == \
        ["s2030-john-smith-qb", "s2030-michael-jordan-wr"]


def test_collect_reports_two_prospects_that_collide_on_one_name_only_key(portrait_root, espn_net,
                                                                         normalized_calls):
    players = [{"name": "John Smith", "position": "QB", "college": "Georgia"},
               {"name": "John Smith", "position": "QB", "college": "Ohio State"}]
    report = sources.collect(2030, players, fetch_json=espn_net.json, fetch_bytes=espn_net.bytes)
    assert report["duplicates"] == ["s2030-john-smith-qb"]


def test_dry_run_fetches_nothing_and_writes_nothing(portrait_root, tmp_path):
    class Exploding:
        def json(self, url):
            raise AssertionError(f"dry run fetched {url}")

        def bytes(self, url):
            raise AssertionError(f"dry run downloaded {url}")

    report = sources.collect(2030, PLAYERS, csv_path=write_csv(tmp_path), dry_run=True,
                             fetch_json=Exploding().json, fetch_bytes=Exploding().bytes)

    assert report["dry_run"] is True and report["players"] == len(PLAYERS)
    assert not portrait_root.exists() or list(portrait_root.iterdir()) == []
    assert not sources.write_rows()
    layers = {entry["player_key"]: entry["source_layer"] for entry in report["entries"]}
    assert layers["s2030-john-smith-qb"] == "espn"
    assert layers["s2030-orphan-jones-dt"] == "csv"
    planned = {entry["player_key"]: entry for entry in report["entries"]}
    assert planned["s2030-orphan-jones-dt"]["source"] == "https://example.test/csv/orphan.png"


def test_a_kept_archived_photo_is_not_downgraded_to_generated(portrait_root, espn_net, normalized_calls,
                                                              tmp_path):
    sources.collect(2030, PLAYERS[:1], csv_path=write_csv(tmp_path),
                    fetch_json=espn_net.json, fetch_bytes=espn_net.bytes)
    assert store.load("s2030-john-smith-qb")["source_kind"] == "photo"

    # The athlete is gone from the roster now: the archived photo and its verdict stay.
    store.set_qa("s2030-john-smith-qb", "ok", "reviewed")
    net = FakeNet({sources.ESPN_TEAMS_URL: TEAMS_PAYLOAD,
                   sources.ESPN_ROSTER_URL.format(team_id="61"): {"athletes": []}},
                  {})
    report = sources.collect(2030, PLAYERS[:1], csv_path=write_csv(tmp_path),
                             fetch_json=net.json, fetch_bytes=net.bytes)
    row = store.load("s2030-john-smith-qb")
    assert row["source_kind"] == "photo" and row["qa"]["eyeball"] == "ok"
    assert "kept archived photo" in row["source_note"] and "no athlete named" in row["source_note"]
    assert report["kept"] == 1 and report["generated"] == 0


def test_a_download_failure_becomes_a_generated_row(portrait_root, monkeypatch, tmp_path):
    def broken(image, *, size=portrait_normalize.TARGET_SIZE, detector=None):
        return Image.new("RGBA", size)

    monkeypatch.setattr(sources.portrait_normalize, "normalize_source_photo", broken)
    payloads = dict(ROSTER_PAYLOADS)
    payloads[sources.ESPN_TEAMS_URL] = TEAMS_PAYLOAD
    net = FakeNet(payloads, {})            # every download raises KeyError

    report = sources.collect(2030, PLAYERS[:1], fetch_json=net.json, fetch_bytes=net.bytes)

    assert report["errors"] == 1
    row = store.load("s2030-john-smith-qb")
    assert row["source_kind"] == "generated" and "download failed" in row["source_note"]


# --- source collection: overrides and the class reader --------------------------------------------
def test_csv_override_reports_an_ambiguous_override(tmp_path):
    path = tmp_path / "dup.csv"
    path.write_text("name,school,url\nOrphan Jones,Nowhere U,https://example.test/a.png\n"
                    "Orphan Jones,Somewhere U,https://example.test/b.png\n", encoding="utf-8")
    entries = sources.read_csv_overrides(path)
    entry, note = sources.csv_override(entries, "Orphan Jones", "Nowhere U")
    assert entry["url"] == "https://example.test/a.png" and note == ""
    entry, note = sources.csv_override(entries, "Orphan Jones", "Elsewhere U")
    assert entry is None and "ambiguous CSV" in note


def test_school_matching_opens_st_and_survives_a_shared_name():
    index = sources.school_index(TEAMS_PAYLOAD)
    assert [team["id"] for team in sources.match_school(index, "Georgia")] == ["61"]
    assert [team["id"] for team in sources.match_school(index, "OHIO ST")] == ["194"]
    assert [team["id"] for team in sources.match_school(index, "Ohio State University")] == ["194"]
    assert sources.match_school(index, "Miami")[0]["id"] in {"26", "193"}
    assert len(sources.match_school(index, "Miami")) == 2
    assert sources.match_school(index, "Nowhere U") == []


def test_roster_athletes_flattens_the_position_groups():
    athletes = sources.roster_athletes(ROSTER_PAYLOADS[sources.ESPN_ROSTER_URL.format(team_id="61")])
    assert [sources.athlete_name(athlete) for athlete in athletes] == \
        ["John Smith", "Michael Jordan", "Michael Jordan", "Travis Etienne"]
    assert sources.athlete_headshot(athletes[0]) == headshot("101")
    buckeyes = sources.roster_athletes(ROSTER_PAYLOADS[sources.ESPN_ROSTER_URL.format(team_id="194")])
    assert sources.athlete_headshot(buckeyes[-1]) == ""


def test_read_players_names_the_missing_table():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE players (id INTEGER PRIMARY KEY, madden_pgid INTEGER)")
    with pytest.raises(SystemExit) as raised:
        sources.read_players(conn, 2030)
    assert "draft_prospects" in str(raised.value)
    conn.close()


def test_read_players_joins_the_pgid_and_filters_the_class():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE players (id INTEGER PRIMARY KEY, madden_pgid INTEGER)")
    conn.execute("CREATE TABLE draft_prospects (id INTEGER PRIMARY KEY, draft_season INTEGER, "
                 "full_name TEXT, position TEXT, college TEXT, player_id INTEGER)")
    conn.execute("INSERT INTO players VALUES (7, 4242)")
    conn.execute("INSERT INTO draft_prospects VALUES (1, 2030, 'John Smith', 'QB', 'Georgia', 7)")
    conn.execute("INSERT INTO draft_prospects VALUES (2, 2029, 'Old Guy', 'RB', 'LSU', NULL)")
    conn.execute("INSERT INTO draft_prospects VALUES (3, 2030, 'Absent Guy', 'RB', 'Ohio State', NULL)")

    players = sources.read_players(conn, 2030)

    assert players == [
        {"name": "John Smith", "position": "QB", "college": "Georgia", "player_id": 7, "pgid": 4242},
        {"name": "Absent Guy", "position": "RB", "college": "Ohio State", "player_id": None, "pgid": None},
    ]
    conn.close()


# --- source collection: the CLI --------------------------------------------------------------------
def test_cli_help_exits_zero_without_a_database():
    result = subprocess.run([sys.executable, "-m", "tools.portrait_sources", "--help"],
                            cwd=REPO_ROOT, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr
    assert "collect" in result.stdout


def test_cli_collect_dry_run_needs_no_database(portrait_root, tmp_path, capsys):
    players = write_players(tmp_path)
    code = sources.main(["collect", "--class-season", "2030", "--players", str(players),
                         "--csv", str(write_csv(tmp_path)), "--dry-run"])
    assert code == 0
    printed = capsys.readouterr().out
    assert "s2030-john-smith-qb" in printed and "[dry-run]" in printed
    assert not portrait_root.exists() or list(portrait_root.iterdir()) == []


def test_cli_collect_writes_the_class(portrait_root, espn_net, normalized_calls, tmp_path, capsys):
    code = sources.main(["collect", "--class-season", "2030", "--players", str(write_players(tmp_path)),
                         "--csv", str(write_csv(tmp_path))],
                        fetch_json=espn_net.json, fetch_bytes=espn_net.bytes)
    assert code == 0
    assert "3 photos" in capsys.readouterr().out
    assert len(store.iter_class(2030)) == len(PLAYERS)
