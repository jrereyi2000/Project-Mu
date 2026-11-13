"""The Press Room UI's source guards (PRESSER_HISTORY_PLAN §4, U3; PROJECT_SPEC §5.1, §5.2).

Offline checks only: they read `App.tsx`, the two pages and their client as text and assert the plan's rules —
no browser, no database and no network. They exist so a later edit cannot quietly turn the archive or the presser
page into a write surface, drop their links, or re-introduce the panel's read-only mode.

Rules:
1. `App.tsx` routes `#press[?season=&week=&team=]` to `PressArchivePage` and `#press-<id>` to
   `PressConferencePage`, and neither branch is shadowed by an earlier one.
2. Both pages read only: they go through `usePressData`/`pressFetch`, and nothing in the three files names a
   write method.
3. The transcript, the room and the labels come from the shared `PressView.tsx`; no page copies them.
4. The archive builds one link per row as `#press-${row.id}` and keeps its filters in the hash.
5. The podium panel is no longer a reading surface: no `ReadOnlyConference`, no `setReading`, and its links
   target `#press-`.
6. Audit follow-ups (M-1050): the presser page turns the transcript's auto-scroll off (F1); a stale
   `#press?team=ZZZ` names the team instead of "the franchise API isn't available", and the client keeps the
   404's detail for it (F2); a filter-emptied list says so and offers Clear filters (F3); the week picker comes
   from the API's own `weeks`, not from the filtered rows (F4).

Run: pytest -m "not integration" tests/test_press_archive_ui.py
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "Mu_Network" / "src"
PRESS = SRC / "components" / "press"

APP = SRC / "App.tsx"
API = PRESS / "api.ts"
ARCHIVE = PRESS / "PressArchivePage.tsx"
CONFERENCE = PRESS / "PressConferencePage.tsx"
PANEL = SRC / "components" / "franchise" / "PressConferencePanel.tsx"


def _text(path):
    assert path.exists(), f"{path} is missing"
    return path.read_text(encoding="utf-8")


def _flat(src):
    """Source with runs of whitespace collapsed, so a guard can name a whole JSX expression."""
    return " ".join(src.split())


def test_app_routes_both_pages():
    """Rule 1: `#press` and `#press-<id>` both have a branch and both are rendered."""
    app = _text(APP)
    assert 'route === "#press"' in app
    assert 'route.startsWith("#press?")' in app
    assert "/^#press-(\\d+)$/" in app

    assert 'from "./components/press/PressArchivePage"' in app
    assert 'from "./components/press/PressConferencePage"' in app
    assert "<PressArchivePage query=" in app
    assert "<PressConferencePage conferenceId=" in app


def test_press_branches_are_not_shadowed():
    """Rule 1: the two press branches sit inside the chain, before the newsroom fallback."""
    app = _text(APP)
    archive_at = app.index('route === "#press"')
    presser_at = app.index("presserRoute ?")
    fallback_at = app.index("<NewsroomHomePage")
    assert archive_at < fallback_at and presser_at < fallback_at

    # `#press-47` must not be read as an article, an author or a team hub: those branches run earlier, and none
    # of their patterns accept it.
    assert app.index("const articleRoute") < app.index("const presserRoute")
    assert "presserRoute" not in app[: app.index("const presserRoute")]


def test_pages_and_client_are_read_only():
    """Rule 2: the pages and their client never send a write method."""
    for path in (ARCHIVE, CONFERENCE):
        src = _text(path)
        assert "usePressData" in src
        for verb in ("POST", "PUT", "PATCH", "DELETE"):
            for quote in ('"', "'"):
                assert f"method: {quote}{verb}{quote}" not in src, f"{path}: sends {verb}"
            assert f".{verb.lower()}(" not in src, f"{path}: sends {verb}"

    api = _text(API)
    assert "method:" not in api
    for verb in ("POST", "PUT", "PATCH", "DELETE"):
        assert f".{verb.lower()}(" not in api
    assert "export async function pressFetch" in api
    assert "export function usePressData" in api
    assert "export class PressApiError" in api
    assert "`${API_BASE}/api/press${path}`" in api


def test_archive_requests_only_the_filters_it_has():
    """Rule 2/4: the archive asks `/archive` for its three filters, and a 404 reads as unavailable."""
    archive = _text(ARCHIVE)
    assert "/archive" in archive
    assert "usePressData<PressArchiveResponse>" in archive
    api = _text(API)
    assert "status === 404" in api and '{ status: "unavailable", detail: err.message }' in api
    conference = _text(CONFERENCE)
    assert "usePressData<PressDetailResponse>(`/${conferenceId}`)" in conference


def test_reading_view_is_shared_not_copied():
    """Rule 3: the presser page renders `Room`/`Transcript` from `PressView`; the archive takes its labels from it.

    The archive lists light rows (no transcript, no attendees by design: `PressArchiveRow`), so it shares the
    labels and the style sheet rather than the transcript components."""
    conference = _text(CONFERENCE)
    assert 'from "./PressView"' in conference
    assert "Transcript" in conference and "Room" in conference
    assert "scoreLine" in conference

    archive = _text(ARCHIVE)
    assert 'from "./PressView"' in archive
    assert "STATUS_LABEL" in archive and "RESULT_LABEL" in archive and "END_REASON_LABEL" in archive

    for path in (ARCHIVE, CONFERENCE):
        src = _text(path)
        for copy in ("function Transcript", "function Room", "function TurnRow", "function Issues"):
            assert copy not in src, f"{path} copies {copy} instead of importing it"
        assert "STATUS_LABEL = {" not in src
        assert 'href="fr-press"' in src and "PRESS_CSS" in src


def test_archive_links_and_hash_filters():
    """Rule 4: one link per row, and the filters live in the hash so a view can be linked."""
    archive = _text(ARCHIVE)
    assert "href={`#press-${row.id}`}" in archive
    for key in ("season", "week", "team"):
        assert f'q.set("{key}"' in archive, f"the hash does not carry {key}"
    assert "window.location.hash" in archive
    assert 'return s ? `#press?${s}` : "#press";' in archive
    assert "displayAbbr" in archive
    # Empty states: the plan's sentence, and the shared fetch states.
    assert "The press room is empty for this season." in archive
    assert "<StateNote" in archive


def test_the_panel_is_not_a_reading_surface():
    """Rule 5: the reading surface is the presser page (PRESSER_HISTORY_PLAN D6)."""
    panel = _text(PANEL)
    assert "ReadOnlyConference" not in panel
    assert "setReading" not in panel
    assert "#press-" in panel


def test_the_presser_page_does_not_scroll_itself_past_the_header():
    """Rule 6/F1: the shared transcript may follow new turns, but a reading page must open at the top.

    `Transcript`'s mount-time `scrollIntoView` is what pushed an 18-turn presser's header 1,274 px off the top;
    the panel keeps the behaviour (its default), the page turns it off."""
    view = _text(PRESS / "PressView.tsx")
    assert "autoScroll = true" in view, "PressView: Transcript lost its `autoScroll` prop"
    assert "if (!autoScroll) return;" in view, "PressView: Transcript ignores `autoScroll`"
    conference = _text(CONFERENCE)
    assert "autoScroll={false}" in conference, "PressConferencePage: the transcript still auto-scrolls"
    for line in conference.splitlines():
        if "<Transcript" in line:
            assert "autoScroll={false}" in line, f"PressConferencePage: {line.strip()}"
    # The panel's three uses keep the default, so a live presser still follows the newest turn.
    panel = _text(PANEL)
    assert "autoScroll" not in panel


def test_an_opponent_who_skipped_the_presser_reads_as_a_sentence():
    """JR (2026-11-13, M-1095); audit `J3` (M-1162/M-1123): DECLINED and FAILED read as a sentence about that
    coach, never as an internal status tag, and the sentence has ONE source.

    `PressView.tsx` declares it once; the presser page, the panel's opponent line and its history links all read
    it, so no surface can drift back to `STATUS_LABEL`'s tag. A presser still scheduled or in review keeps its
    pill (that is a state, not a refusal). In the week's list the sentence is prose, not the row's status tag, so
    it keeps its sentence case (audit N1, M-1197)."""
    view = _text(PRESS / "PressView.tsx")
    assert "export function opponentSentence" in view, "PressView: the shared sentence helper is gone"
    assert 'DECLINED: "That coach didn\'t take a meeting."' in view
    assert "FAILED:" in view
    assert "didn't happen" in view                     # FAILED is a sentence too, and never says "failed"

    conference = _text(CONFERENCE)
    panel = _text(PANEL)
    for path in (CONFERENCE, PANEL):
        src = _text(path)
        assert "const NO_MEETING" not in src, f"{path}: redeclares the sentence table instead of sharing it"
        assert 'from "./PressView"' in src or 'from "../press/PressView"' in src

    # Both copy sites in the panel (its opponent line and its history links) and the page's own read it.
    assert conference.count("opponentSentence(") >= 1, "PressConferencePage: the opponent sentence is gone"
    assert panel.count("opponentSentence(") >= 3, (
        "PressConferencePanel: the opponent pill, the no-presser line and the week's other pressers"
    )
    # Every site reaches its sentence *before* the status pill, so a DECLINED or FAILED opponent is never a tag.
    flat_panel, flat_page = _flat(panel), _flat(conference)
    assert 'opponentSentence(opponentPresser.status) ? <span className="pc-opponent-note">' in flat_panel
    assert 'opponentSentence(opponent.status) ? <span className="pc-opponent-note">' in flat_page
    assert "opponentSentence(opponentPresser.status) ?? `The opponent's presser is" in flat_panel
    # The week's list: the sentence branch is prose, and the row's tag styling must not upper-case it (audit N1,
    # M-1197). `.pc-link small` (0,1,1) outranks a bare `.pc-opponent-note` (0,1,0), so the guard names the
    # compound rule as well as the class.
    assert '<small className="pc-opponent-note">{opponentSentence(c.status)}</small>' in flat_panel, (
        "PressConferencePanel: the week's other pressers still render the sentence inside `.pc-link small`"
    )
    assert "?? `${STATUS_LABEL[c.status]}" not in flat_panel, (
        "PressConferencePanel: the week's other pressers still label a DECLINED one 'Declined'"
    )
    assert ".pc-link small.pc-opponent-note {" in panel and "text-transform: none" in panel
    note_rule = next(line for line in panel.splitlines() if line.startswith(".pc-link small.pc-opponent-note {"))
    assert "text-transform: none" in note_rule, "PressConferencePanel: the list sentence is upper-cased again"
    # The scheduled / in-review pill survives on both surfaces.
    assert "STATUS_LABEL[opponent.status]" in conference, "the scheduled / in-review pill is gone"
    assert "pc-pill ${opponentPresser.status.toLowerCase()}" in panel, "the scheduled / in-review pill is gone"


def test_a_stale_team_link_names_the_team_not_a_missing_backend():
    """Rule 6/F2: the client keeps a 404's `detail`, and the archive renders its own sentence for a team it
    doesn't know (the API answers `Team 'ZZZ' not found`) instead of `StateNote`'s franchise-API line."""
    api = _text(API)
    assert "detail: err.message" in api, "api.ts: a 404's detail is dropped"
    assert "detail?: string" in api
    archive = _text(ARCHIVE)
    assert "UNKNOWN_TEAM" in archive and "not found" in archive
    assert "No team '" in archive and "showing nothing" in archive
    assert "All teams" in archive
    # A 404 that isn't about a team still reads through StateNote.
    assert "{state.status !== \"ready\" && !unknownTeam && <StateNote" in archive


def test_an_empty_filtered_list_says_the_filters_did_it():
    """Rule 6/F3: no filter keeps the season sentence; a week or team filter says so and offers Clear filters."""
    archive = _text(ARCHIVE)
    assert "The press room is empty for this season." in archive
    assert "No pressers match these filters in" in archive
    assert "Clear filters" in archive
    assert "params.week !== null || !!params.team" in archive


def test_the_week_picker_comes_from_the_api_not_the_filtered_rows():
    """Rule 6/F4: the picker lists the season's `weeks`, so a chosen week is not the only option left."""
    archive = _text(ARCHIVE)
    assert "const weekChoices = data?.weeks" in archive, "the picker no longer reads the API's `weeks` first"
    assert "?? (data?.conferences ?? []).map((r) => r.week)" in archive, (
        "the picker needs its old-server fallback (a server that predates `weeks`)"
    )
    types = (ROOT / "Mu_Network" / "src" / "types" / "press.ts").read_text(encoding="utf-8")
    assert "weeks: number[]" in types, "types/press.ts: PressArchiveResponse lost `weeks`"
