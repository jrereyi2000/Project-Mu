"""The voice cast CLI, its report and its listen page (VOICE_CAST_SCAFFOLDING_PLAN.md §2.6, §4, U6).

Offline and synthetic: the database is the in-memory SQLite + psycopg-shim pattern `tests/test_voice_cast_cast.py`
already uses, the registry and the catalogue are `tmp_path` files, and the only client is a stand-in that fails if a
dry run touches it. No network, no PostgreSQL, no voice designed, nothing spent.
"""
import json

import pytest

from tools.voice_cast import __main__ as cli
from tools.voice_cast.cast import CAP
from tools.voice_cast.registry import Registry
from tests.test_voice_cast_cast import build_db
from tests.test_voice_cast_render import client_for

COMMANDS = ("cast", "brief", "assign", "design", "approve", "render", "report", "listen", "probe")
CURRENT = "2026-11-19T14:16:47+00:00"
EXPIRES = "2027-11-19T14:16:47+00:00"


# --------------------------------------------------------------------------------- test doubles ---
class Conn:
    """A psycopg-like connection over the cursor shim: what `main(connect=...)` is handed."""

    def __init__(self, cur):
        self._cur = cur
        self.closed = False

    def cursor(self):
        return self._cur

    def close(self):
        self.closed = True


class NoClient:
    """A client that fails on any touch. A dry run must never spend, so it must never reach this."""

    def __getattr__(self, name):
        raise AssertionError(f"a dry run touched client.{name}: it must call nothing")


def league(season=2026):
    """The cast fixture's two-club league, plus the `league_state` row design's season guard reads."""
    cur = build_db()
    cur.conn.execute("CREATE TABLE league_state (id INTEGER PRIMARY KEY, current_season INT, current_week INT)")
    cur.conn.execute("INSERT INTO league_state VALUES (1, ?, 1)", (season,))
    return cur


def run(argv, *, cur=None, client=None):
    connect = (lambda dsn: Conn(cur)) if cur is not None else None
    return cli.main(argv, connect=connect, client=client)


def make_row(person_key, voice_id, display_name, *, stock=False, accent="General American", gender="female",
             preview_path=None, approved_by=None, approved_at=None):
    return {
        "person_key": person_key,
        "brief_sha256": "a" * 64,
        "voice_id": voice_id,
        "model": "gemini-3.8-flash-lite-tts" if not stock else None,
        "display_name": display_name,
        "stock": stock,
        "accent": accent,
        "gender": gender,
        "created_at": CURRENT,
        "expire_time": None if stock else EXPIRES,
        "last_used_at": None,
        "status": "active",
        "preview_path": preview_path,
        "approved_by": approved_by,
        "approved_at": approved_at,
    }


@pytest.fixture
def registry_path(tmp_path):
    """A registry with one designed GM and one stock beat voice, and $0.02 already spent."""
    path = tmp_path / "registry.json"
    reg = Registry(path)
    reg.put(make_row("gm:10", "voice_gm10", "mu-gm-10", accent="Inland Southern", gender="male",
                     preview_path="data/voice_cast/previews/voice_gm10.wav", approved_by="JR",
                     approved_at=CURRENT))
    reg.put(make_row("media:car_beat", "cat-alpha", "Aurora", stock=True))
    reg.spend("run-design", "design", "gm:10", 0.0125)
    reg.spend("run-render", "render", "gm:10", 0.0075)
    return path


@pytest.fixture
def library_path(tmp_path):
    """Two catalogue voices, as `design.load_library()` returns them."""
    path = tmp_path / "library.json"
    path.write_text(json.dumps({"voices": [
        {"id": "cat-alpha", "display_name": "Aurora", "accent": "General American", "gender": "female",
         "language_code": "en-US", "type": "prebuilt", "pitch": "low", "description": "warm and plain"},
        {"id": "cat-beta", "display_name": "Charon", "accent": "Inland Southern", "gender": "male",
         "language_code": "en-US", "type": "prebuilt", "pitch": "low", "description": "dry and low"},
    ]}), encoding="utf-8")
    return path


# ------------------------------------------------------------------------------------------ help ---
def test_help_lists_every_command_and_exits_zero(capsys):
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["--help"])
    assert exit_info.value.code == 0
    out = capsys.readouterr().out
    assert "{" + ",".join(COMMANDS) + "}" in out
    for command in COMMANDS:
        assert command in out


@pytest.mark.parametrize("command", COMMANDS)
def test_each_subcommand_help_exits_zero(command, capsys):
    with pytest.raises(SystemExit) as exit_info:
        cli.main([command, "--help"])
    assert exit_info.value.code == 0
    out = capsys.readouterr().out
    assert command in out


# ---------------------------------------------------------------------------------------- report ---
def test_report_prints_the_registry_rows_and_the_spend_total(registry_path, capsys):
    assert run(["report", "--registry", str(registry_path)]) == 0
    out = capsys.readouterr().out
    for value in ("gm:10", "media:car_beat", "voice_gm10", "cat-alpha", "Aurora", "Inland Southern",
                  "active", "JR"):
        assert value in out
    assert "1 designed, 1 stock" in out
    assert "$0.020000" in out
    assert f"{CAP - 1} of {CAP}" in out          # only the designed row takes a slot

    assert run(["report", "--registry", str(registry_path), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["spend_usd"] == 0.02
    assert {row["person_key"] for row in payload["voices"]} == {"gm:10", "media:car_beat"}
    assert payload["headroom"] == CAP - 1


def test_a_spend_free_command_on_an_empty_registry_creates_no_file(tmp_path, capsys):
    missing = tmp_path / "not-yet" / "registry.json"
    assert run(["report", "--registry", str(missing)]) == 0
    out = capsys.readouterr().out
    assert "no voices yet" in out and "$0.000000" in out
    assert not missing.exists()


# ----------------------------------------------------------------------------------------- listen ---
def test_listen_writes_one_self_contained_page_for_registry_and_catalogue(tmp_path, registry_path,
                                                                        library_path, capsys):
    (tmp_path / "previews").mkdir()
    (tmp_path / "previews" / "voice_gm10.wav").write_bytes(b"RIFF\x24\x00\x00\x00WAVEfmt ")
    (tmp_path / "samples").mkdir()
    (tmp_path / "samples" / "cat-alpha.wav").write_bytes(b"RIFF\x24\x00\x00\x00WAVEfmt ")
    out_path = tmp_path / "listen.html"

    code = run(["listen", "--out", str(out_path), "--registry", str(registry_path),
                "--library", str(library_path)])
    assert code == 0
    page = out_path.read_text(encoding="utf-8")

    # one row per registry voice and per catalogue voice, with the names the page shows
    for name in ("mu-gm-10", "Aurora", "Charon", "gm:10", "media:car_beat"):
        assert name in page
    # the filters, the tick box, the counter and the export control
    for control in ('id="f-text"', 'id="f-accent"', 'id="f-gender"', 'id="f-type"', 'id="f-source"',
                    'id="f-picked"', 'id="count"', 'id="export"', "Export picks", "picks.json",
                    "picked_at", "person_key"):
        assert control in page
    # a playable row points at a relative file; a row with no audio says so
    assert '"sample": "previews/voice_gm10.wav"' in page
    assert '"sample": "samples/cat-alpha.wav"' in page
    assert '"sample": null' in page
    assert "no sample" in page
    # self-contained and portable from file://
    assert "<script src=" not in page
    assert 'src="/' not in page and "file://" not in page
    assert str(tmp_path) not in page
    # the page is a reader: it does not write the registry it lists
    assert str(out_path) in capsys.readouterr().out


# ----------------------------------------------------------------------------------------- design ---
def test_design_dry_run_prints_the_report_and_calls_nothing(tmp_path, capsys):
    cur = league(2026)
    registry = tmp_path / "registry.json"
    code = run(["design", "--season", "2026", "--dry-run", "--limit", "1",
                "--registry", str(registry)], cur=cur, client=NoClient())
    out = capsys.readouterr().out
    assert code == 0
    assert "voice design — season 2026 (league season 2026) — dry run" in out
    assert "cast:" in out and "headroom:" in out and "estimate:" in out
    assert "refused" not in out
    # a dry run reads and writes nothing: no registry, no designed voice, no spend
    assert not registry.exists()


def test_design_refuses_a_season_the_league_is_not_in(tmp_path, capsys):
    cur = league(2026)
    registry = tmp_path / "registry.json"
    code = run(["design", "--season", "2034", "--dry-run", "--registry", str(registry)],
               cur=cur, client=NoClient())
    out = capsys.readouterr().out
    assert code == 1
    assert "refused [not_current_season]" in out
    assert not registry.exists()


# ---------------------------------------------------------------------------- the design season ---
def test_design_without_a_season_exits_two_and_spends_nothing(tmp_path, capsys):
    """M1: `design` used to fall back to `league_state.current_season`, so its season guard always passed."""
    cur = league(2026)
    registry = tmp_path / "registry.json"
    code = run(["design", "--registry", str(registry)], cur=cur, client=NoClient())

    err = capsys.readouterr().err
    assert code == 2
    assert "--season" in err and "requires" in err
    assert not registry.exists()                    # no registry, no row, no ledger entry


def test_design_without_a_season_is_refused_even_when_dry(tmp_path, capsys):
    cur = league(2026)
    registry = tmp_path / "registry.json"
    code = run(["design", "--dry-run", "--registry", str(registry)], cur=cur, client=NoClient())
    assert code == 2
    assert "--season" in capsys.readouterr().err


# ------------------------------------------------------------------------------ the money cap ---
def test_design_prints_the_estimate_against_the_default_cap(tmp_path, capsys):
    cur = league(2026)
    code = run(["design", "--season", "2026", "--dry-run", "--registry", str(tmp_path / "r.json")],
               cur=cur, client=NoClient())
    out = capsys.readouterr().out
    assert code == 0
    assert "estimate: $" in out and "budget: spent $0.0000 of --max-usd $2.0000" in out


def test_design_over_its_money_cap_is_refused(tmp_path, capsys):
    cur = league(2026)
    code = run(["design", "--season", "2026", "--dry-run", "--max-usd", "0.0001",
                "--registry", str(tmp_path / "r.json")], cur=cur, client=NoClient())
    out = capsys.readouterr().out
    assert code == 1
    assert "refused [over_budget]" in out


def test_render_has_a_money_cap_and_a_budget_refusal(tmp_path, capsys):
    registry = tmp_path / "registry.json"
    reg = Registry(registry)
    reg.put(make_row("gm:10", "voice_gm10", "mu-gm-10", approved_by="JR", approved_at=CURRENT))
    code = run(["render", "--person", "gm:10", "--text", "word " * 4000, "--max-usd", "0.0001",
                "--registry", str(registry), "--cache-dir", str(tmp_path / "cache")],
               client=NoClient())
    assert code == 2
    assert "over_budget" in capsys.readouterr().err


# ---------------------------------------------------------------------------------- cast / brief ---
def test_cast_prints_the_rows_roles_and_voice_sources(tmp_path, capsys):
    cur = league(2026)
    code = run(["cast", "--season", "2027", "--registry", str(tmp_path / "registry.json")], cur=cur)
    assert code == 0
    out = capsys.readouterr().out
    assert "voice cast — season 2027" in out
    assert "gm:10" in out and "owner:CAR" in out and "media:ESPN" in out and "media:car_beat" in out
    assert "designed" in out and "stock" in out
    assert "headroom" in out and "over cap: no" in out
    # the beat is the stock half, the GM the designed half
    for line in out.splitlines():
        if "media:car_beat" in line:
            assert "stock" in line
        if "gm:10" in line:
            assert "design" in line


def test_brief_dry_run_builds_hashed_briefs_and_writes_nothing(tmp_path, capsys):
    cur = league(2026)
    out_file = tmp_path / "briefs.json"
    code = run(["brief", "--season", "2026", "--dry-run", "--out", str(out_file)], cur=cur)
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["season"] == 2026
    keys = {brief["persona_key"] for brief in payload["briefs"]}
    assert {"gm:10", "owner:CAR", "media:car_beat"} <= keys
    for brief in payload["briefs"]:
        assert len(brief["brief_sha256"]) == 64
        assert brief["register"]
    assert not out_file.exists()


# ------------------------------------------------------------------------------------------- guard ---
def test_dsn_falls_back_to_database_url(monkeypatch, tmp_path, capsys):
    cur = league(2026)
    seen = []

    def connect(dsn):
        seen.append(dsn)
        return Conn(cur)

    monkeypatch.setenv("DATABASE_URL", "postgresql://from-env/league")
    assert cli.main(["cast", "--season", "2026", "--registry", str(tmp_path / "r.json")],
                    connect=connect) == 0
    assert seen == ["postgresql://from-env/league"]


def test_a_missing_dsn_is_a_plain_error(monkeypatch, capsys):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert cli.main(["cast", "--season", "2026"]) == 2
    assert "no DSN: pass --dsn or set DATABASE_URL" in capsys.readouterr().err


def test_a_bad_argument_exits_non_zero_with_a_plain_message(tmp_path, capsys):
    cur = league(2026)
    assert run(["cast", "--season", "whenever", "--registry", str(tmp_path / "r.json")], cur=cur) == 2
    assert "season must be a year" in capsys.readouterr().err


def test_a_person_the_registry_does_not_hold_is_a_plain_error(tmp_path, capsys):
    registry = tmp_path / "registry.json"
    assert run(["render", "--person", "gm:404", "--text", "hello",
                "--registry", str(registry)]) == 2
    assert "no registry row for 'gm:404'" in capsys.readouterr().err
    assert not registry.exists()


# ------------------------------------------------------------------------------------ approve ---
def _picks(tmp_path, picks):
    path = tmp_path / "picks.json"
    path.write_text(json.dumps({"picked_at": CURRENT, "line": "Third and six.",
                                "model": "gemini-3.8-flash-lite-tts", "picks": picks}), encoding="utf-8")
    return path


def test_approve_records_the_listen_pages_picks(tmp_path, registry_path, capsys):
    """JR's Q3: approval is per voice, from the page's picks, and covers a stock assignment too."""
    picks = _picks(tmp_path, [
        {"voice_id": "voice_gm10", "display_name": "mu-gm-10", "accent": "Inland Southern", "gender": "male",
         "type": "designed", "person_key": "gm:10"},
        {"voice_id": "cat-alpha", "display_name": "Aurora", "accent": "General American", "gender": "female",
         "type": "stock", "person_key": "media:car_beat"},
    ])

    code = run(["approve", "--picks", str(picks), "--registry", str(registry_path)])
    out = capsys.readouterr().out
    assert code == 0
    assert "2 voice(s) approved by JR" in out

    registry = Registry.load(registry_path)
    for key in ("gm:10", "media:car_beat"):
        row = registry.get(key)
        assert row["approved_by"] == "JR"
        assert row["approved_at"]


def test_approve_refuses_a_pick_for_a_voice_the_row_no_longer_holds(tmp_path, registry_path, capsys):
    picks = _picks(tmp_path, [{"voice_id": "voice_stale", "type": "designed", "person_key": "gm:10"}])

    code = run(["approve", "--picks", str(picks), "--registry", str(registry_path)])
    err = capsys.readouterr().err
    assert code == 2
    assert "voice_stale" in err and "nothing was approved" in err
    assert Registry.load(registry_path).get("gm:10")["approved_by"] == "JR"     # untouched, not re-stamped


def test_approve_refuses_a_catalogue_voice_with_no_person(tmp_path, registry_path, capsys):
    picks = _picks(tmp_path, [{"voice_id": "cat-beta", "type": "prebuilt"}])
    code = run(["approve", "--picks", str(picks), "--registry", str(registry_path)])
    assert code == 2
    assert "person_key" in capsys.readouterr().err


def test_approve_on_a_missing_picks_file_is_a_plain_error(tmp_path, registry_path, capsys):
    code = run(["approve", "--picks", str(tmp_path / "nope.json"), "--registry", str(registry_path)])
    assert code == 2
    assert "no picks file" in capsys.readouterr().err


# ------------------------------------------------------------------------- render vs approval ---
def test_render_refuses_an_unapproved_voice_before_any_client(tmp_path, capsys):
    registry = tmp_path / "registry.json"
    reg = Registry(registry)
    reg.put(make_row("gm:10", "voice_gm10", "mu-gm-10", approved_by=None))

    code = run(["render", "--person", "gm:10", "--text", "Hello there.",
                "--registry", str(registry), "--cache-dir", str(tmp_path / "cache")],
               client=NoClient())
    err = capsys.readouterr().err
    assert code == 2
    assert "not approved" in err and "--allow-unapproved" in err
    assert not (tmp_path / "cache").exists() or not list((tmp_path / "cache").glob("*.wav"))


def test_render_allow_unapproved_speaks_and_records_it(tmp_path, capsys):
    registry = tmp_path / "registry.json"
    reg = Registry(registry)
    reg.put(make_row("gm:10", "voice_gm10", "mu-gm-10", approved_by=None))

    code = run(["render", "--person", "gm:10", "--text", "An unapproved line.", "--allow-unapproved",
                "--registry", str(registry), "--cache-dir", str(tmp_path / "cache")],
               client=client_for())
    out = capsys.readouterr().out
    assert code == 0
    assert "no (--allow-unapproved)" in out
    assert Registry.load(registry).spend_log()[0]["kind"] == "render-unapproved"


def test_the_listen_page_exports_one_pick_per_person_not_per_voice(tmp_path, registry_path, library_path):
    """M3/L4: two people can share a catalogue voice, and a voice-keyed export dropped the second."""
    out_path = tmp_path / "listen.html"
    assert run(["listen", "--out", str(out_path), "--registry", str(registry_path),
                "--library", str(library_path)]) == 0
    page = out_path.read_text(encoding="utf-8")
    assert "seen.has(row.uid)" in page
    assert "byVoice" not in page
