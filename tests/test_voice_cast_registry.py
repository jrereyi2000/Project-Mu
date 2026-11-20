"""The voice registry: fail-closed reads, the stored-voice headroom and the append-only ledger.

(VOICE_CAST_SCAFFOLDING_PLAN §2.3, U3). Synthetic: a tmp_path file, no database, no network.
"""
import datetime
import json

import pytest

from tools.voice_cast.registry import (
    CAP,
    ROW_FIELDS,
    Registry,
    RegistryError,
    occupies_slot,
)

UTC = datetime.timezone.utc
FUTURE = "2027-01-01T00:00:00+00:00"      # still stored at the times this file asks about
PAST = "2026-01-01T00:00:00+00:00"        # the API has forgotten it
BEFORE = datetime.datetime(2026, 6, 1, tzinfo=UTC)
AFTER = datetime.datetime(2027, 6, 1, tzinfo=UTC)


def make_row(person_key="gm-0001", **overrides):
    """A stored designed voice in the spike's shape plus the plan's fields."""
    row = {
        "person_key": person_key,
        "brief_sha256": "a" * 64,
        "voice_id": f"voice_{person_key.replace('-', '')}",
        "model": "models/gemini-3.8-flash-tts",
        "display_name": f"mu-{person_key}",
        "stock": False,
        "accent": "Inland Southern",
        "gender": "male",
        "created_at": "2026-11-19T14:16:47+00:00",
        "expire_time": FUTURE,
        "last_used_at": None,
        "status": "active",
        "preview_path": f"data/voice_cast/previews/{person_key}.wav",
        "approved_by": None,
        "approved_at": None,
    }
    row.update(overrides)
    return row


def make_stock_row(person_key="media-0007", **overrides):
    row = make_row(
        person_key,
        voice_id="voice_catalogue0001",
        stock=True,
        expire_time=None,
        display_name="Aurora",
        preview_path=None,
    )
    row.update(overrides)
    return row


def written(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload) if not isinstance(payload, str) else payload, encoding="utf-8")
    return path


def no_tmp_files(directory):
    return sorted(p.name for p in directory.iterdir() if p.name.endswith(".tmp"))


@pytest.fixture()
def path(tmp_path):
    return tmp_path / "voice_cast" / "registry.json"


@pytest.fixture()
def registry(path):
    reg = Registry.load_or_new(path)
    reg.put(make_row("gm-0001"))
    reg.put(make_row("gm-0002"))
    return reg


# a corrupt file fails closed ----------------------------------------------------------------
def test_a_corrupt_file_raises_and_is_left_byte_identical(registry, path):
    good = path.read_bytes()
    path.write_text('{"version": 1, "voices": {"gm-0001": {"person_key": "gm-000', encoding="utf-8")
    corrupt = path.read_bytes()
    assert corrupt != good

    for opener in (Registry.load, Registry.load_or_new):
        with pytest.raises(RegistryError):
            opener(path)

    assert path.read_bytes() == corrupt          # nothing rewritten, nothing emptied
    assert no_tmp_files(path.parent) == []


def test_the_other_rows_survive_a_corrupt_read(path):
    reg = Registry.load_or_new(path)
    reg.put(make_row("gm-0001"))
    reg.put(make_row("gm-0002"))
    original = path.read_bytes()

    path.write_text("not json at all", encoding="utf-8")
    with pytest.raises(RegistryError):
        Registry.load(path)

    path.write_bytes(original)                   # the last good file is still the whole registry
    reloaded = Registry.load(path)
    assert sorted(row["person_key"] for row in reloaded.active()) == ["gm-0001", "gm-0002"]


def test_load_refuses_a_missing_file_but_load_or_new_reads_it_as_empty(path):
    with pytest.raises(RegistryError):
        Registry.load(path)

    reg = Registry.load_or_new(path)
    assert reg.get("gm-0001") is None
    assert reg.active() == []
    assert reg.spend_log() == []
    assert reg.headroom() == CAP
    assert not path.exists()                     # reading a missing file does not create one


@pytest.mark.parametrize(
    "payload",
    [
        [],                                                                    # top level is not an object
        {"version": 2, "voices": {}, "spend": []},                             # unknown schema version
        {"voices": [], "spend": []},                                           # voices not keyed by person
        {"voices": {"gm-0001": [make_row("gm-0001")]}, "spend": []},            # row is not an object
        {"voices": {"gm-0001": {k: v for k, v in make_row("gm-0001").items()
                                if k != "person_key"}}, "spend": []},           # row has no identity
        {"voices": {"gm-0001": make_row("gm-0002")}, "spend": []},              # key disagrees with row
        {"voices": {"gm-0001": make_row("gm-0001", stock="yes")}, "spend": []},  # stock not a bool
        {"voices": {"gm-0001": make_row("gm-0001", status="zombie")}, "spend": []},
        {"voices": {"gm-0001": make_row("gm-0001", expire_time="soon")}, "spend": []},
        {"voices": {"gm-0001": make_stock_row("gm-0001", expire_time=FUTURE)}, "spend": []},
        {"voices": {}, "spend": {}},                                           # spend not a list
        {"version": 1, "voices": {}, "spend": [{"run_id": "r1", "kind": "design", "usd": "0.0069",
                                               "at": FUTURE}]},               # usd not a number
        {},                                                                    # audit-c1 F4: an empty object
        {"version": 1, "voces": {}, "spend": []},                              # audit-c1 F4: a misspelt key
        {"version": 1, "updated_at": FUTURE, "voices": {}, "spend": [],        # an unknown extra key
         "orphans": {}},
    ],
)
def test_a_wrong_schema_raises_and_writes_nothing(path, payload):
    written(path, payload)
    before = path.read_bytes()

    with pytest.raises(RegistryError) as load_error:
        Registry.load(path)
    with pytest.raises(RegistryError):
        Registry.load_or_new(path)

    assert str(path) in str(load_error.value)              # the message names the file it refused
    assert path.read_bytes() == before
    assert no_tmp_files(path.parent) == []


def test_an_empty_object_or_a_misspelt_key_can_never_be_overwritten(path):
    """F4: the fail-open defect — `{}` loaded as an empty registry and the next put wiped the file."""
    for payload in ({}, {"version": 1, "voces": {}}, {"version": 1}):
        written(path, payload)
        before = path.read_bytes()
        for opener in (Registry.load, Registry.load_or_new):
            with pytest.raises(RegistryError):
                opener(path)
        assert path.read_bytes() == before
        assert not any(p.name.endswith(".tmp") for p in path.parent.iterdir())


# put ----------------------------------------------------------------------------------------
def test_two_puts_of_the_same_person_key_replace_rather_than_duplicate(path):
    reg = Registry.load_or_new(path)
    reg.put(make_row("gm-0001", voice_id="voice_first", display_name="first"))
    reg.put(make_row("gm-0001", voice_id="voice_second", display_name="second"))

    assert [row["person_key"] for row in reg.rows()] == ["gm-0001"]
    assert len(reg.active()) == 1
    assert reg.get("gm-0001")["voice_id"] == "voice_second"

    on_disk = json.loads(path.read_text(encoding="utf-8"))
    assert list(on_disk["voices"]) == ["gm-0001"]
    assert on_disk["voices"]["gm-0001"]["display_name"] == "second"


def test_put_fills_every_row_field(path):
    reg = Registry.load_or_new(path)
    reg.put(make_row("gm-0001"))
    on_disk = json.loads(path.read_text(encoding="utf-8"))["voices"]["gm-0001"]
    assert set(ROW_FIELDS) <= set(on_disk)
    assert on_disk["stock"] is False and on_disk["status"] == "active"


def test_a_bad_put_is_refused_and_leaves_the_file_alone(registry, path):
    before = path.read_bytes()

    with pytest.raises(RegistryError):
        registry.put(make_row("gm-0003", status="zombie"))
    with pytest.raises(RegistryError):
        registry.put(make_row("gm-0003", stock=True, expire_time=FUTURE))

    assert path.read_bytes() == before
    assert registry.get("gm-0003") is None
    assert no_tmp_files(path.parent) == []


def test_get_hands_back_a_copy(registry):
    row = registry.get("gm-0001")
    row["voice_id"] = "voice_edited_by_accident"
    assert registry.get("gm-0001")["voice_id"] != "voice_edited_by_accident"


# retire and headroom ------------------------------------------------------------------------
def test_retire_keeps_the_row_and_headroom_stays_consumed_until_expiry(path):
    reg = Registry.load_or_new(path)
    reg.put(make_row("gm-0001", expire_time=FUTURE))
    reg.put(make_row("gm-0002"))
    assert reg.headroom(now=BEFORE) == CAP - 2

    retired = reg.retire("gm-0001", "brief changed")
    assert retired["status"] == "retired"
    assert retired["retired_reason"] == "brief changed"
    assert retired["expire_time"] == FUTURE           # the TTL is the API's, not retire's

    on_disk = Registry.load(path).get("gm-0001")
    assert on_disk["status"] == "retired"             # the row is kept, not deleted
    assert on_disk["retired_reason"] == "brief changed"
    assert len(reg.rows()) == 2

    assert reg.headroom(now=BEFORE) == CAP - 2        # still holding a slot
    assert Registry.load(path).headroom(now=BEFORE) == CAP - 2
    assert reg.headroom(now=AFTER) == CAP - 1         # the API has forgotten it: the slot is back


def test_a_retired_row_without_an_expiry_keeps_its_slot_forever(path):
    reg = Registry.load_or_new(path)
    reg.put(make_row("gm-0001", expire_time=None))
    reg.retire("gm-0001", "gone but not forgotten")
    assert reg.headroom(now=AFTER) == CAP - 1


def test_retiring_an_unknown_person_raises(registry, path):
    before = path.read_bytes()
    with pytest.raises(RegistryError):
        registry.retire("gm-9999", "nobody")
    with pytest.raises(RegistryError):
        registry.retire("gm-0001", "")                # a retire has to say why
    assert path.read_bytes() == before


def test_a_stock_row_never_consumes_headroom(path):
    reg = Registry.load_or_new(path)
    reg.put(make_stock_row("media-0007"))
    assert reg.get("media-0007")["expire_time"] is None
    assert reg.headroom(now=BEFORE) == CAP
    assert reg.headroom(now=AFTER) == CAP

    reg.retire("media-0007", "catalogue voice swapped")
    assert reg.headroom(now=BEFORE) == CAP            # stock or retired stock, either way no slot

    reg.put(make_row("gm-0001"))                      # only the designed voice costs one
    assert reg.headroom(now=BEFORE) == CAP - 1


def test_headroom_counts_mixed_slots_by_storage_not_by_status(path):
    reg = Registry.load_or_new(path)
    reg.put(make_row("gm-0001", expire_time=PAST))            # active: ours until re-designed
    reg.put(make_row("gm-0002", expire_time=FUTURE))
    reg.put(make_row("gm-0003", expire_time=FUTURE))
    reg.retire("gm-0003", "brief changed")
    reg.put(make_stock_row("media-0001"))
    reg.put(make_stock_row("media-0002"))

    # An active row counts even when its stamped TTL has passed: the row still says the voice is
    # ours, and counting it can only make headroom conservative. A retired row is the one that
    # stops counting, and only once the API's TTL has run out.
    assert reg.headroom(now=BEFORE) == CAP - 3
    assert reg.headroom(now=AFTER) == CAP - 2
    assert reg.headroom(cap=3, now=BEFORE) == 0


def test_a_stock_row_occupies_no_slot():
    assert occupies_slot(make_stock_row(), now=BEFORE) is False
    assert occupies_slot(make_row(expire_time=FUTURE), now=BEFORE) is True
    assert occupies_slot(make_row(status="retired", expire_time=PAST), now=BEFORE) is False
    assert occupies_slot(make_row(status="retired", expire_time=FUTURE), now=BEFORE) is True


# the spend ledger ---------------------------------------------------------------------------
def test_spend_appends_and_never_rewrites_history(registry, path):
    first = registry.spend("run-2026-11-19-a", "design", "gm-0001", 0.0069, tokens=955)
    second = registry.spend("run-2026-11-19-a", "render", "gm-0002", 0.0003)
    history = [json.loads(path.read_text(encoding="utf-8"))["spend"][0]]

    third = registry.spend("run-2026-11-19-b", "design", "gm-0003", 0.0069, tokens=600)

    on_disk = json.loads(path.read_text(encoding="utf-8"))["spend"]
    assert len(on_disk) == 3
    assert on_disk[0] == history[0] == first          # the first line is byte-for-byte what it was
    assert on_disk[1] == second
    assert on_disk[2] == third
    assert [entry["run_id"] for entry in on_disk] == ["run-2026-11-19-a", "run-2026-11-19-a",
                                                      "run-2026-11-19-b"]
    assert [entry["usd"] for entry in registry.spend_log()] == [0.0069, 0.0003, 0.0069]

    assert sorted(row["person_key"] for row in Registry.load(path).active()) == ["gm-0001", "gm-0002"]


def test_the_ledger_survives_a_reload_and_still_appends(path):
    reg = Registry.load_or_new(path)
    reg.spend("run-1", "design", "gm-0001", 0.0069)

    again = Registry.load(path)
    assert len(again.spend_log()) == 1
    again.spend("run-2", "render", "gm-0001", 0.0003)
    assert [entry["run_id"] for entry in Registry.load(path).spend_log()] == ["run-1", "run-2"]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"run_id": "", "kind": "design", "person_key": "gm-0001", "usd": 0.01},
        {"run_id": "run-1", "kind": "", "person_key": "gm-0001", "usd": 0.01},
        {"run_id": "run-1", "kind": "design", "person_key": "gm-0001", "usd": -0.01},
        {"run_id": "run-1", "kind": "design", "person_key": "gm-0001", "usd": "0.01"},
        {"run_id": "run-1", "kind": "design", "person_key": "gm-0001", "usd": 0.01, "tokens": -5},
    ],
)
def test_a_bad_spend_entry_is_refused_and_writes_nothing(registry, path, kwargs):
    before = path.read_bytes()
    with pytest.raises(RegistryError):
        registry.spend(**kwargs)
    assert path.read_bytes() == before
    assert len(registry.spend_log()) == 0


def test_a_nan_or_infinite_usd_is_refused_and_never_reaches_the_file(registry, path):
    """audit-c1 F7: `usd < 0` is False for NaN, so a NaN was written, reloaded, and totalled as nan."""
    before = path.read_bytes()
    for bad in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(RegistryError):
            registry.spend("run-nan", "design", "gm-0001", bad)
        assert registry.spend_log() == []
        assert path.read_bytes() == before
    registry.spend("run-ok", "design", "gm-0001", 0.0069)          # and a real figure still lands
    assert "NaN" not in path.read_text(encoding="utf-8")
    assert "Infinity" not in path.read_text(encoding="utf-8")


# two writers at once ------------------------------------------------------------------------
def test_two_writers_over_one_file_lose_nothing(path):
    """audit-c1 F5/M6: each save was a whole-file snapshot, so the second writer erased the first.

    The shape of the real defect: a design run holds its Registry for ~17 minutes while a render
    spends from the same file. Both loaded before either wrote, so both rows and both ledger
    entries have to survive.
    """
    first = Registry.load_or_new(path)
    second = Registry.load_or_new(path)          # same file, read before either has written

    first.put(make_row("gm-0001", voice_id="voice_a"))
    first.spend("design-run", "design", "gm-0001", 0.0069, tokens=955)
    second.put(make_row("gm-0002", voice_id="voice_b"))
    second.spend("render-run", "render", "gm-0002", 0.0003, tokens=25)

    merged = Registry.load(path)
    assert sorted(row["person_key"] for row in merged.active()) == ["gm-0001", "gm-0002"]
    assert [entry["kind"] for entry in merged.spend_log()] == ["design", "render"]
    assert merged.headroom(now=BEFORE) == CAP - 2
    # a later write from the older object must not resurrect its stale snapshot
    first.spend("design-run-2", "design", "gm-0001", 0.0069)
    after = Registry.load(path)
    assert sorted(row["person_key"] for row in after.active()) == ["gm-0001", "gm-0002"]
    assert [entry["kind"] for entry in after.spend_log()] == ["design", "render", "design"]


def test_two_writers_of_the_same_person_keep_the_last_row_and_both_ledger_entries(path):
    first = Registry.load_or_new(path)
    second = Registry.load_or_new(path)

    first.spend("design-run", "design", "gm-0001", 0.0069)
    second.spend("render-run", "render", "gm-0001", 0.0003)
    first.put(make_row("gm-0001", voice_id="voice_first"))
    second.put(make_row("gm-0001", voice_id="voice_second"))

    merged = Registry.load(path)
    assert merged.get("gm-0001")["voice_id"] == "voice_second"
    assert len(merged.spend_log()) == 2
    assert merged.headroom(now=BEFORE) == CAP - 1


# touch: only a live voice is kept alive (M-2286 N4) ----------------------------------------
def test_touch_stamps_a_live_row_that_still_holds_the_voice(path):
    reg = Registry.load_or_new(path)
    reg.put(make_row("gm-0001", voice_id="voice_one"))

    touched = reg.touch("gm-0001", "voice_one", at="2026-11-20T09:00:00+00:00")

    assert touched["last_used_at"] == "2026-11-20T09:00:00+00:00"
    assert Registry.load(path).get("gm-0001")["last_used_at"] == "2026-11-20T09:00:00+00:00"


def test_touch_leaves_a_retired_row_alone(path):
    """The docstring's retired-row no-op: `retire` keeps the key and the voice id, so it must be checked."""
    reg = Registry.load_or_new(path)
    reg.put(make_row("gm-0001", voice_id="voice_one"))
    reg.retire("gm-0001", "brief changed")

    assert reg.touch("gm-0001", "voice_one") is None
    assert Registry.load(path).get("gm-0001")["last_used_at"] is None


def test_touch_leaves_a_row_that_changed_hands_alone(path):
    reg = Registry.load_or_new(path)
    reg.put(make_row("gm-0001", voice_id="voice_new"))

    assert reg.touch("gm-0001", "voice_old") is None
    assert Registry.load(path).get("gm-0001")["last_used_at"] is None


# approval ------------------------------------------------------------------------------------
def test_approve_records_both_fields_and_persists(path):
    reg = Registry.load_or_new(path)
    reg.put(make_row("gm-0001", voice_id="voice_one"))

    approved = reg.approve("gm-0001", "JR", voice_id="voice_one", at="2026-11-19T15:00:00+00:00")
    assert approved["approved_by"] == "JR"
    assert approved["approved_at"] == "2026-11-19T15:00:00+00:00"

    on_disk = Registry.load(path).get("gm-0001")
    assert on_disk["approved_by"] == "JR"
    assert on_disk["approved_at"] == "2026-11-19T15:00:00+00:00"
    assert reg.get("gm-0001")["approved_by"] == "JR"


def test_a_pick_for_the_wrong_voice_is_refused_and_writes_nothing(path):
    reg = Registry.load_or_new(path)
    reg.put(make_row("gm-0001", voice_id="voice_one"))
    before = path.read_bytes()

    with pytest.raises(RegistryError):
        reg.approve("gm-0001", "JR", voice_id="voice_stale")     # the voice changed since the page was built
    with pytest.raises(RegistryError):
        reg.approve("gm-9999", "JR")                             # a person the registry does not hold

    assert path.read_bytes() == before
    assert reg.get("gm-0001")["approved_by"] is None


# the atomic write ---------------------------------------------------------------------------
def test_no_tmp_file_is_left_behind(path):
    reg = Registry.load_or_new(path)
    reg.put(make_row("gm-0001"))
    reg.retire("gm-0001", "brief changed")
    reg.spend("run-1", "design", "gm-0001", 0.0069)

    assert no_tmp_files(path.parent) == []
    # the lock file the merge takes its flock on is the only other thing; never a `.tmp`
    assert sorted(p.name for p in path.parent.iterdir()) == [".registry.json.lock", "registry.json"]
    assert Registry.load(path) is not None


def test_the_write_is_atomic_under_a_failed_replace(path, monkeypatch):
    reg = Registry.load_or_new(path)
    reg.put(make_row("gm-0001"))
    before = path.read_bytes()

    def boom(*args, **kwargs):
        raise OSError("the disk went away")

    monkeypatch.setattr("tools.voice_cast.registry.os.replace", boom)
    with pytest.raises(OSError):
        reg.put(make_row("gm-0002"))

    assert path.read_bytes() == before                 # the old file is whole
    assert no_tmp_files(path.parent) == []             # and the half-written temp is gone
    # F7b: the failed put is not kept in memory either, so no later save can persist it
    assert reg.get("gm-0002") is None
    assert [row["person_key"] for row in reg.rows()] == ["gm-0001"]

    monkeypatch.undo()
    reg.spend("run-1", "design", "gm-0001", 0.0069)
    assert Registry.load(path).get("gm-0002") is None
