# Project Mu: Press Room Archive Plan

**Status:** built and on main (2026-11-12; U1–U4 in two waves, `build-press-archive`). Both open questions answered (§8). The GET-only live walk passed 34/34 checks.
**Builds on:** PROJECT_SPEC §7.14 (postgame press conferences), §4.6c (press endpoints), §5.1 (routing), §5.2 (the Command Center); [`PRESS_CONFERENCE_PLAN.md`](../done/PRESS_CONFERENCE_PLAN.md) §2.11 (the panel and its statuses); [`P8_PAGE_CHECKS_2026-11-12.md`](../reference/P8_PAGE_CHECKS_2026-11-12.md) §3.3 (the measured gap, board M-0979 T3).

**Goal:** Every published press conference stays readable, for good, at a link JR can send. Today the podium box is shown only while the presser is SCHEDULED, LIVE or REVIEW (`GameCenterModule.tsx:277-278`), so approving it makes it vanish and the transcript is gone until the next one is cast — even though the API still returns it. This plan adds a **Press Room archive** (`#press`) of every CLOSED presser by season, week and team, a **shareable presser page** (`#press-<id>`), a light archive reader on the server, and the Game Center link that points at them. The panel keeps the live podium and stops being a reading surface.

**Delivers:**
- `GET /api/press/archive?season=&week=&team=` — light rows (no transcripts) for every CLOSED conference, plus the seasons the picker needs.
- `GET /api/press/{conference_id}` — one CLOSED conference as the existing `Conference` shape, with the other coach's presser for the same game.
- `#press` — `PressArchivePage.tsx`: season / week / team filters in the hash so a filtered view can be linked, a table of weeks and pressers, every row a link.
- `#press-<id>` — `PressConferencePage.tsx`: the room, the transcript, the result, the end reason, a link to the other coach's presser and back to the archive.
- `Mu_Network/src/components/press/PressView.tsx` — the transcript/room/label pieces moved out of the panel, shared by the panel and both pages.
- The Game Center box: **Go to the podium** while JR can still walk it, **Read the Week N presser** (a link to `#press-<id>`) once it is published, plus **All pressers**.
- No schema change, no migration, no model call, no write endpoint.

**JR's answers (2026-11-12):**
- **D1 / Q1:** CLOSED pressers only. DECLINED and FAILED stay off the archive and off the Game Center box.
- **D2 + D3 / Q2 and Q3:** keep **every** presser and give it an archive that can be viewed — so the "previous week" question is answered by the archive rather than by a second box, and the archive is per week with team filters.
- **D4 / Q4:** the label is week-numbered: **Read the Week N presser**.
- **D5 / Q5:** a **shareable route**, not the panel's read mode — "there's no point in doing the panel if the route is going to be more useful".
- **D6 / Q1 (2026-11-12):** delete the panel's `reading` mode and `ReadOnlyConference`; the presser page is the only reading surface.
- **D7 / Q2 (2026-11-12):** the Game Center's published box carries **All pressers** as well as the presser link.

---

## 0. Survey (code facts that set the scope)

| # | Fact (file:line) | Consequence |
|---|---|---|
| S1 | `Mu_Network/src/components/franchise/GameCenterModule.tsx:277-278`: `podiumReady = controller === "USER" && ["SCHEDULED","LIVE","REVIEW"].includes(status)`. | CLOSED (and DECLINED, FAILED) render no box at all. This is the gap JR asked to close. |
| S2 | `GameCenterModule.tsx:307-320`: the box is the only way into the panel from the Command Center; the button `:318` opens it, and the panel mounts at `:349-351`, reloading `/press` on close so the button disappears after approve. | A published presser needs a link here, not another panel state. |
| S3 | `PressConferencePanel.tsx:702-709` renders a CLOSED conference as `Published · <end_reason>` plus the transcript, and `:727-732` renders `HistoryLinks` for every status. `p8-09-presser` re-measured it (board M-0989): after approve, Close and a reload leave 0 `.gc-podium`, and a published opponent's link reads inside `HistoryLinks`. | The reading content exists but is trapped in a dialog that only opens from the box. It becomes the new page's content. |
| S4 | `PressConferencePanel.tsx:403-415` (`ReadOnlyConference`) + the `reading` state (`:425`, `:566`, `:581`, `:593`, `:602-604`) exist only to read *another* team's presser inside the panel, with a lead line that says "this presser was run by its AI coach". | The route replaces it; keeping both would mean two reading surfaces with different copy (Q1). |
| S5 | `PressConferencePanel.tsx:713-733`: the transcript renderer (`TurnRow`, `Transcript`, `Room`, `Issues`) and the labels (`STATUS_LABEL`, `END_REASON_LABEL`, `RESULT_LABEL`, `KIND_LABEL`, `SOURCE_LABEL`, `scoreLine`) are module-private. | The new page needs them; they move to one shared module rather than being copied. |
| S6 | `server/press_api.py:114-136`: `GET /press` returns the team's conference for its **last COMPLETED game** with no status filter; `newsroom/press_room.py:743-779` (`build_conference`) fills attendees and every turn for any status. | The read data is already shaped; only a *reader for the archive* is missing. |
| S7 | Live, measured 2026-11-12 23:05 and 23:12 EST (GET only): `/api/franchise/CAR/press` → conference **47**, `USER`, `CLOSED`, `SUBJECT_ENDED`, week 1, `CAR 27-30 CHI`, 3 turns, while `#franchise-game-center?team=CAR` shows **0** `.gc-podium` at 1440×900 and 900×900. `/overview` is `Season 2026 · Week 2`. | The acceptance case is live, not a fixture, and it is already a week old — the archive's reason to exist. |
| S8 | `newsroom/press_room.py:1828-1834` (`history_ids`) returns **any** team's CLOSED pressers for **one week** only; `server/press_api.py:190-199` returns them as full `Conference` objects. | Nothing lists a whole season, and a week of 32 full transcripts is the wrong payload for a list. The archive needs a light, season-scoped reader. |
| S9 | `newsroom/press_room.py:300-330` (`CONFERENCE_KEYS`, `get_conference_row`) already joins `press_conferences` to `teams` and `games`, including `home_score`/`away_score`; `_team_facts`/`_opponent_facts`/`_result` (`:406-436`) derive team, opponent, `W/L/T` and the score string from the frozen `facts`. | An archive row is that same select with an extra `turns` count and no `_load_turns`/`_load_attendees`. No new shaping logic is invented. |
| S10 | `press_room.py:1438-1457` (`approve`, `decline`): a CLOSED row always carries an `end_reason` (`row.get("end_reason") or "SUBJECT_ENDED"`), and `decline` closes a REVIEW presser as it stands. | The archive types `end_reason` as non-null; `#press-<id>` never shows a blank reason. |
| S11 | `server/api.py:178-186` mounts every router with one `include_router` line; `press_api.router` carries the `/api/franchise` prefix. | The archive needs its own `/api/press` prefix, so `press_api.py` gets a second router and `server/api.py` one new line. |
| S12 | `Mu_Network/src/App.tsx:139-150` parses flat hash routes (`#game-<id>`, `#player-<id>`, `#article-<slug>`, `#social-post-<id>`); `:300-313` renders each page. `RecordBookPage` (`components/history/RecordBookPage.tsx:3-45`) keeps its filters in the hash (`#records?type=post&team=car`) "so a view can be linked". | `#press` / `#press-<id>` follow the site's own convention, and the archive's filters can be linkable the same way. |
| S13 | `Mu_Network/src/components/` has one folder per surface (`history/`, `draft/`, `league/`, `team/`, `franchise/`); a page imports `API_BASE` from `src/api.ts` and its own stylesheet. | The two pages belong in a new `components/press/` folder; they cannot use `franchiseFetch` (it prefixes `/api/franchise/{abbr}`). |
| S14 | `Mu_Network/package.json` has no test runner; the frontend's guards are `tests/test_ui_type_scale.py` (offline source checks) and `tools/ui_layout_check.mjs` (Playwright, GET-only). | The units' automated tests are offline source guards plus `tsc`/`vite build`; the state checks are read-only walks. |
| S15 | The live data holds **one** CLOSED conference today (CAR 47); CHI's is `AGENT` `SCHEDULED`. | The archive's shape can be walked live, its long-list layout cannot; a no-spend fixture seed covers that (S16). |
| S16 | `docs/reference/P8_SCRATCH_FRANCHISE.md:123-159`: a conference can be seeded with `schedule_week(..., llm=None)` (no model call) plus one `UPDATE` marking the game COMPLETED. | A many-row list check needs no model spend if JR wants one. |
| S17 | The live registry `data/franchises.json` is `user_teams: []` again (board M-0988), and the presser box keys on the conference's stored `controller` (`server/press_api.py:130` → `build_conference:764`), not the registry; the new `/api/press` routes will carry no user-team guard. | The archive and the read page work on the live site today; only the podium actions would 403 (today's behaviour, unchanged). |

## 1. Scope

**In:**
- `press_room.archive_rows(cur, season, week=None, team_id=None)` + `archive_seasons(cur)` — CLOSED only, newest week first, one light row each (`id`, `season`, `week`, `game_id`, `team`, `opponent`, `result`, `score`, `subject_name`, `end_reason`, `tier`, `turns`).
- `press_api.archive_router` (`/api/press`): `GET /archive`, `GET /{conference_id}`; mounted in `server/api.py`. Read-only, no user-team guard.
- `PressArchivePage.tsx` (`#press?season=&week=&team=`) and `PressConferencePage.tsx` (`#press-<id>`), with routes in `App.tsx` and the new shapes in `types/press.ts`.
- `PressView.tsx`: the shared transcript/room/labels, moved out of the panel.
- The panel's `HistoryLinks` link to `#press-<id>`; the panel's own `reading` mode and `ReadOnlyConference` go with it (Q1).
- The Game Center box: the published case is an `<a class="fr-btn">` to `#press-<id>` labelled **Read the Week N presser**, with an **All pressers** link to `#press`.

**Out (non-goals):**
- No DECLINED or FAILED pressers anywhere in this plan (D1).
- No per-coach career page; the archive's team + season filters cover "all of one coach's pressers" for a head coach (D2/D3).
- No change to taking, approving, declining or expiring a presser; no change to `GET /press` or `GET /press/history`.
- No schema, migration, engine, newsroom or model change; no write endpoint; no pagination (a season is at most ~600 rows).
- No site-header nav item (the header is a hot file and P8-11's ladder is still being measured): the archive is reached from the Game Center box and from every presser page.

## 2. Design

### 2.1 The reader (`newsroom/press_room.py`)

```python
ARCHIVE_KEYS = CONFERENCE_KEYS + ("turns",)

def archive_rows(cur, season, week=None, team_id=None):
    """Light rows for the press archive: one per CLOSED conference of a season, newest week first.

    No transcripts and no attendees; `turns` counts them. [] when the tables are absent."""

def archive_seasons(cur):
    """Every season that has a CLOSED presser, newest first; [] when the tables are absent."""
```

- The select reuses `CONFERENCE_KEYS`' join (`press_conferences` → `teams` → `games`), plus `(SELECT count(*) FROM press_turns t WHERE t.conference_id = pc.id) AS turns`, with `WHERE pc.status = 'CLOSED' AND pc.season = %s` and the optional `AND pc.week = %s` / `AND pc.team_id = %s`. `ORDER BY pc.week DESC, pc.game_id, pc.team_id`.
- Each row is shaped like `build_conference`'s header fields, through the same `_team_facts` / `_opponent_facts` / `_result` helpers, so `team`, `opponent`, `result` and `score` cannot disagree with the detail page.
- `_installed(cur)` guards both, as `history_ids` does (`:1828-1834`).

### 2.2 The endpoints (`server/press_api.py`, `server/api.py`)

```python
archive_router = APIRouter(prefix="/api/press")   # declared beside `router`; mounted with one line in server/api.py

@archive_router.get("/archive")                   # declared FIRST, so "archive" never parses as an id
def press_archive(season: int | None = None, week: int | None = None, team: str | None = None):
    # season defaults to league_state.current_season; week/team default to all
    # 404 unknown team (through team_row, aliases ARI/WSH included), 409 no league_state row
    -> {"season": 2026, "week": 1|null, "team": "CAR"|null,
        "seasons": [2026, 2025], "conferences": [PressArchiveRow], "count": 1}

@archive_router.get("/{conference_id}")
def press_conference(conference_id: int):
    # 404 when the row is missing or its status is not CLOSED
    -> {"conference": Conference, "opponent": {"conference_id": 48, "status": "SCHEDULED"} | null}
```

- `PressArchiveRow` is exactly the `archive_rows` row: `{id, season, week, game_id, team, opponent, result, score, subject_name, end_reason, tier, turns}` — the same field names and meanings as `Conference` (S9), minus `attendees`/`turns`-as-transcript.
- `opponent` on the detail response reuses the `OpponentPresser` shape: the other team's conference for the same game, whatever its status, so the page can say "scheduled" instead of linking nowhere.
- No `require_user_team`, no `controller` filter: reading a presser is not an action, and the live registry is empty (S17). Every route is GET; a POST returns 405.

### 2.3 The archive page (`#press`)

`Mu_Network/src/components/press/PressArchivePage.tsx`, routed from `App.tsx`.

- Filters live in the hash, like `#records` (`RecordBookPage.tsx:3-45`): `#press?season=2026&week=1&team=CAR`. `App` passes `query={route.slice("#press".length)}`.
- Header: "The Press Room", the chosen season, then three selects — **Season** (from `seasons`), **Week** (All weeks + the season's weeks), **Team** (All teams + the 32, display abbreviations via `displayAbbr`; the team list comes in from `App` as a `teams` prop, exactly as `RecordBookPage` takes it (`App.tsx:313`)).
- Body: a table sorted newest week first — `WEEK · TEAM · COACH · GAME · RESULT · PUBLISHED` — every row an `<a href={`#press-${id}`}>`. Rows group under a week heading (`WEEK 3 · 32 pressers`) so the season reads as a calendar.
- States: loading, "The press room is empty for this season." (no CLOSED pressers), and the shared fetch states through `StateNote` (`RosterCapModule.tsx:89-104`: loading, "franchise API isn't available" on a 404, one retry sentence on a real error).
- Defaults: current season, **all weeks**, **all teams** (D2/D3: keep everything, filter on demand).

### 2.4 The presser page (`#press-<id>`)

`Mu_Network/src/components/press/PressConferencePage.tsx`, routed from `App.tsx` (`route.match(/^#press-(\d+)$/)`).

- From `GET /api/press/{id}`: eyebrow `PRESS ROOM · SEASON 2026 · WEEK 1`, the subject, the score line and `W`/`L`/`T` pill, the published pill and the end reason, the room, then the transcript — the same `Room`/`Transcript` components the panel uses, so a turn's kind, source, off-record flag and checker issues render identically.
- Links: **All pressers** back to `#press`, and the other coach's presser (`#press-<id>` when it is CLOSED; the status pill when it is not).
- States: loading, 404 → "This presser isn't on file." (a link that was mistyped or points at a presser that is not CLOSED), and a fetch error.
- The page never writes; it is a page load plus one GET.

### 2.5 The panel (`PressConferencePanel.tsx`)

- `PressView.tsx` (new) takes `TurnRow`, `Transcript`, `Room`, `Issues`, `KIND_LABEL`, `ROLE_LABEL`, `SOURCE_LABEL`, `STATUS_LABEL`, `END_REASON_LABEL`, `RESULT_LABEL`, `scoreLine`, `pendingQuestion`, `PODIUM_STATUSES` and `presserMode`; the panel imports them back. `PRESS_CSS` stays in the panel and becomes `export const PRESS_CSS`, so the page can render the same rules with `<style href="fr-press" precedence="default">` (React 19 dedupes on `href`); moving the CSS to a file would put a just-walked surface at risk for no gain.
- `HistoryLinks` (`:357-401`) becomes links: each other presser is `<a className="pc-link" href={`#press-${c.id}`}>` and the opponent's becomes an `<a className="fr-btn">`; `onRead` and the `reading` state go.
- `ReadOnlyConference` (`:403-415`) is deleted; the CLOSED branch (`:702-709`) stays for the moment between approve and closing the panel, and the panel's Esc handler loses its `reading` branch (`:443-451`).
- Nothing else in the take/answer/review/approve flow changes.

### 2.6 The Game Center box (`GameCenterModule.tsx:307-320`)

```tsx
const mode = presserMode(pressConference);   // "podium" | "read" | null, from PressView
...
{mode && pressConference && (
  <div className={`gc-podium${mode === "read" ? " read" : ""}`}>
    <div>
      <span>Postgame press conference · {mode === "read" ? "Published" : STATUS_LABEL[pressConference.status]}</span>
      <strong>{pressConference.subject_name}</strong>
      <small>Week {pressConference.week} · {pressConference.team}
        {pressConference.score ? ` ${pressConference.score} ` : " v "}{pressConference.opponent}</small>
    </div>
    <div className="gc-podium-actions">
      {mode === "read"
        ? <a className="fr-btn" href={`#press-${pressConference.id}`}>Read the Week {pressConference.week} presser</a>
        : <button className="fr-btn primary" onClick={() => setPodiumOpen(true)}>Go to the podium</button>}
      <a className="gc-podium-all" href="#press">All pressers</a>
    </div>
  </div>
)}
```

- `presserMode` keeps `controller === "USER"`, so an AI team's page gets no box (its presser is reachable from the archive instead).
- `.gc-podium.read` gets the quiet style (`background: var(--white); border-left-color: var(--gray-100)`; a muted eyebrow), so a published presser does not look like a call to action; `.gc-podium-actions` is a small column (`align-items: flex-end; gap: 6px`), and `.gc-podium-all` is a 10 px muted link.
- The box stays where it is, between the next-game block and the overview tiles.

### 2.7 What the week, the rollover and the postseason do

- **Rollover:** the box follows `GET /press` (the last completed game), so a newer game moves it on; everything older stays in `#press` for good. This is D2/D3.
- **Weeks with no presser yet:** no box (`pressConference === null`), which is today's behaviour; the archive still lists every earlier week.
- **Super Bowl and playoffs:** the reader is season- and week-scoped with no regular-season filter, so postseason pressers (weeks 19–23, the Super Bowl at 23 — `newsroom/playoff_overrides.py:8`) appear like any other. The row and page print the game's own week.
- **Both coaches of a game:** both are CLOSED rows once the week has run, so the archive lists both and the presser page links across to the other one.

## 3. Risks and unknowns

| # | Risk or unknown | How we find out | If it goes wrong |
|---|---|---|---|
| R1 | `server/api.py`, `newsroom/press_room.py` and `Mu_Network/src/App.tsx` are shared, hot files. | Re-read the board for claims immediately before editing (CLAUDE.md); all three are unclaimed today. | If another session claims one, hand that unit's one edit to it or wait; never resolve a conflict. |
| R2 | The panel is a just-walked surface (`p8-09-presser`, M-0989) and this plan edits it. | The edits are imports, link targets and one deleted state; no CSS is moved, no take/answer/approve code is touched. | The `tsc`/`vite build` gate plus a side-by-side of the moved JSX; a re-walk of the podium needs a press-model cast, which this plan does not spend. |
| R3 | A 32-row week × 18 weeks season is a long page at 900 px. | The walk measures the live list (1 row today) and, if JR wants, a seeded 32-row fixture (S16, no spend). | Add the week filter as the default (already in the UI) or a "show more" per week. |
| R4 | `facts` may be absent on an old or fixture row, so `result`/`score` come back null. | `_result` returns None and the row prints `CAR v CHI`; the same fallback `scoreLine` already uses (`PressConferencePanel.tsx:82-84`). | Accepted; nothing to fix. |
| R5 | A shareable link is only as stable as the conference id. A dropped and re-copied database (a `refresh`, a restore) renumbers ids, so an old link 404s. | The 404 state is designed. | Accepted for a local site; a `#press?team=CAR&season=2026&week=1` link is the stable alternative and the archive can build it. |
| R6 | Two routers in `press_api.py` (`/api/franchise`, `/api/press`) invite a route-order mistake: `/archive` must be declared before `/{conference_id}`. | U1's test asserts `GET /api/press/archive` is 200 and never 422. | Reorder the two decorators. |
| R7 | The archive is a new public read surface with no user-team guard. | It exposes exactly what the transcripts already say to the beat writers and the panel; no money, no save, no persona data. | Nothing to gate; if JR wants it gated later it is one dependency on the franchise registry. |

**Spike first:** none. The live probe (S7) and the code (S9) fix both the shape and the data. The only unmeasured thing is the long-list layout, and that is a fixture, not a spike.

## 4. Tests (synthetic, no live DB writes)

- `tests/test_press_archive_api.py` (new, offline, `TestClient` + a `FakeCursor` in `test_press_api.py`'s style):
  - `GET /api/press/archive` with no params: the season comes from `league_state`, rows are CLOSED-only, `turns` is the count, `seasons` is newest first, `count` matches.
  - `?week=1&team=ARI`: the alias resolves to AZ through `team_row`, both filters reach the query; `?team=ZZZ` → 404.
  - `?season=2025` never returns another season; a season with no rows → `conferences: []`.
  - press tables absent (`_installed` false) → `{"seasons": [], "conferences": []}`, no 500.
  - `GET /api/press/47` → `{conference, opponent}`; a SCHEDULED row → 404; a missing id → 404.
  - `/api/press/archive` is matched before `/{conference_id}`; `POST /api/press/archive` → 405.
  - Every response field is the one `types/press.ts` declares (the test names them).
- `tests/test_press_archive_ui.py` (new, offline source guards, `test_ui_type_scale.py`'s style):
  - `App.tsx` has `#press` and `#press-(\d+)` and renders both pages.
  - Both pages call only `GET` on `/api/press/` (no `method: "POST"`/`PUT` in either file) and render `Transcript`/`Room` from `./PressView`.
  - The archive builds its links as `#press-${id}` and keeps its filters in the hash.
  - The panel no longer contains `ReadOnlyConference` or `setReading`, and its `HistoryLinks` targets `#press-`.
- `tests/test_press_history_entry.py` (new, offline source guards): the Game Center box renders an anchor to `#press-` for the published case and keeps the podium button for SCHEDULED/LIVE/REVIEW; `PODIUM_STATUSES` appears once in `Mu_Network/src` (in `PressView.tsx`).
- `npx tsc --noEmit` (only the pre-existing `GlobalSearchModal.tsx:106`) and `npx vite build` in `Mu_Network/`.
- **Live read-only walk**, `http://127.0.0.1:8000`, GET only:
  - `#franchise-game-center?team=CAR` at 1440×900 and 900×900: `.gc-podium.read` with `Postgame press conference · Published`, `Week 1 · CAR 27-30 CHI`, the link `Read the Week 1 presser` → `#press-47`, and `All pressers`;
  - `#press`: one row today (CAR, week 1) under a week heading, the three selects, no sideways scroll;
  - `#press-47`: the room (3 reporters), the 3-turn transcript, `Published · The coach ended it.`, the `L` pill, `CAR 27-30 CHI`, the CHI cross-link showing `Scheduled`, and `All pressers`;
  - a reload of each page keeps its content; every request is a GET 200; `blocked: []`; no console error; `scrollWidth === innerWidth`;
  - `#press-999999` → "This presser isn't on file."
- **API contract:** the new endpoints' shapes as above; the existing `tests/test_press_api.py` keeps passing unchanged (`/press`, `/press/history` untouched).
- **No model calls:** nothing in the plan calls a model; the walk is GET-only; `llm_usage` gains no row. The optional long-list fixture uses `schedule_week(..., llm=None)` (S16).

Run with `pytest -m "not integration" tests/test_press_archive_api.py tests/test_press_archive_ui.py tests/test_press_history_entry.py tests/test_press_api.py tests/test_press_room.py`. No integration test, no scratch database (unless JR asks for the long-list fixture).

## 5. Work breakdown

Shared files (orchestrator only, never owned by a unit): `PROJECT_SPEC.md`, `Mu_Network/PROJECT_SPEC.md`, this plan, `CLAUDE.md`.

### U1: the archive reader and its endpoints

- **Owns:** `newsroom/press_room.py` (two readers + `ARCHIVE_KEYS`), `server/press_api.py` (`archive_router`, two endpoints), `server/api.py` (one `include_router` line), `tests/test_press_archive_api.py` (new)
- **Reads:** `newsroom/press_room.py:300-330`, `:406-436`, `:743-779`, `:1828-1834`; `server/press_api.py` whole; `server/api.py:178-186`; `Mu_Network/src/types/press.ts`
- **Depends on:** none
- **Done when:** both endpoints answer on a local uvicorn (GET only) with the shapes in §2.2, and the archive returns the live CLOSED row (47) with `turns: 3`.
- **Verify:** `pytest -m "not integration" tests/test_press_archive_api.py tests/test_press_api.py tests/test_press_room.py` → pass; `python3 -c "from server import press_api; print(press_api.archive_router.prefix)"` → `/api/press`.

### U2: the shared reading view and the panel

- **Owns:** `Mu_Network/src/components/press/PressView.tsx` (new), `Mu_Network/src/components/franchise/PressConferencePanel.tsx`
- **Reads:** `PressConferencePanel.tsx` whole (the code being moved), `Mu_Network/src/types/press.ts`
- **Depends on:** none
- **Done when:** the transcript, room, labels and `presserMode` live in `PressView.tsx`; the panel imports them, exports `PRESS_CSS`, and has no `reading` state; `HistoryLinks` links to `#press-<id>`; the podium flow is unchanged in code and in the build.
- **Verify:** `cd Mu_Network && npx tsc --noEmit` → only `GlobalSearchModal.tsx:106`; `npx vite build` → green.

### U3: the two pages and the routes

- **Owns:** `Mu_Network/src/components/press/PressArchivePage.tsx` (new), `Mu_Network/src/components/press/PressConferencePage.tsx` (new), `Mu_Network/src/components/press/api.ts` (new: `pressFetch`, `usePressData`), `Mu_Network/src/App.tsx` (two route branches, and `teams` passed to the archive page), `Mu_Network/src/types/press.ts` (`PressArchiveRow`, `PressArchiveResponse`, `PressDetailResponse`), `tests/test_press_archive_ui.py` (new)
- **Reads:** `components/history/RecordBookPage.tsx:1-60` (the hash-filter pattern), `Mu_Network/src/App.tsx:139-150`, `:296-315`, `types/press.ts`, `PressView.tsx` (U2)
- **Depends on:** U2 (imports `PressView`), U1 (the contract in §2.2)
- **Done when:** `#press` lists the season's CLOSED pressers with working filters and links, `#press-47` renders the transcript and both cross-links, and each page's states are right (loading / empty / 404 / error).
- **Verify:** `cd Mu_Network && npx tsc --noEmit` → only the known error; `npx vite build` → green; `pytest -m "not integration" tests/test_press_archive_ui.py` → pass; the walk steps of §4 pasted into the NOTICE.

### U4: the Game Center box

- **Owns:** `Mu_Network/src/components/franchise/GameCenterModule.tsx`, `tests/test_press_history_entry.py` (new)
- **Reads:** `GameCenterModule.tsx:268-352`, `PressView.tsx` (U2), `types/press.ts`
- **Depends on:** U2 (imports `presserMode` and `STATUS_LABEL`)
- **Done when:** the published case is a link to `#press-<id>` labelled `Read the Week N presser` with `All pressers`, the podium case is unchanged, an AI team shows no box, and the read box is styled quietly.
- **Verify:** `cd Mu_Network && npx tsc --noEmit` → only the known error; `npx vite build` → green; `pytest -m "not integration" tests/test_press_history_entry.py` → pass; the Game Center line of the walk.

## 6. Waves

| Wave | Units | Needs merged first | Why together |
|---|---|---|---|
| 1 | U1, U2 | — | The reader and the shared view touch no overlapping file; U2 creates the module the later units import. |
| 2 | U3, U4 | U1, U2 | U3 builds the pages against U1's fixed contract and U2's `PressView`; U4 imports U2's `presserMode`. U3 and U4 share no file. |

**File ownership check:**

| File | Unit |
|---|---|
| `Mu_Network/src/App.tsx` | U3 |
| `Mu_Network/src/components/franchise/GameCenterModule.tsx` | U4 |
| `Mu_Network/src/components/franchise/PressConferencePanel.tsx` | U2 |
| `Mu_Network/src/components/press/PressArchivePage.tsx` | U3 |
| `Mu_Network/src/components/press/PressConferencePage.tsx` | U3 |
| `Mu_Network/src/components/press/PressView.tsx` | U2 |
| `Mu_Network/src/components/press/api.ts` | U3 |
| `Mu_Network/src/types/press.ts` | U3 |
| `newsroom/press_room.py` | U1 |
| `server/api.py` | U1 |
| `server/press_api.py` | U1 |
| `tests/test_press_archive_api.py` | U1 |
| `tests/test_press_archive_ui.py` | U3 |
| `tests/test_press_history_entry.py` | U4 |

## 7. Spec changes when built

- `PROJECT_SPEC.md` §4.6c: add `press_api.archive_router` (`/api/press`) and its two endpoints with their shapes, errors and ordering rule; say `/api/franchise/{abbr}/press*` is unchanged and the archive carries no user-team guard.
- `PROJECT_SPEC.md` §5.1 Routing model: add `#press[?season=&week=&team=]` and `#press-<id>`.
- `PROJECT_SPEC.md` §5.2, the **Game Center** paragraph (line 2288): the box's two cases — the podium button while JR can still walk it, and, once published, a quiet `Read the Week N presser` link to `#press-<id>` plus `All pressers`.
- `PROJECT_SPEC.md` §5.2, the **Press Conference** paragraph: `PressView.tsx` holds the transcript/room/labels; the panel's history links open the presser page; the panel's `reading` mode is gone. Add the **Press Room** page to the §5.2 module list (archive filters in the hash, the presser page's parts and states).
- `PROJECT_SPEC.md` §1.1 Repository Layout: `src/components/press/` (`PressView.tsx`, `PressArchivePage.tsx`, `PressConferencePage.tsx`, `api.ts`), the `types/press.ts` line, and three `tests/` rows (`test_press_archive_api.py`, `test_press_archive_ui.py`, `test_press_history_entry.py`).
- `PROJECT_SPEC.md` §7.14: one sentence that a published presser is readable for the season at `#press`, CLOSED only.
- `PROJECT_SPEC.md` §3.3y: **unchanged** — no table or column changes; say so in the plan's As-built rather than editing it.
- `Mu_Network/PROJECT_SPEC.md:75`: the `GameCenterModule.tsx` line gains the box's two modes; add `src/components/press/` to the component list (`:73-88`) and `#press` / `#press-<id>` to the route table (`:112`).

## 8. Decisions (answered by JR, 2026-11-12)

| # | Question | Answer |
|---|---|---|
| Q1 | Delete the panel's `reading` mode and `ReadOnlyConference` (the opponent's presser inside the live panel now opens the presser page), or keep both reading paths? | **Delete both** (D6). The page is the only reading surface; `HistoryLinks` becomes links. |
| Q2 | Should the Game Center's published box also carry `All pressers`, or is the archive reached only from a presser page? | **Carry it** (D7). One small link in the box is the archive's doorway. |

**As built so far:**
- U1's archive select aliases `press_turns` as `pt` (the outer `teams` alias is `t`); the filters go as one positional tuple (season, week, team_id). The archive body echoes the **stored** abbreviation (`AZ` for an `ARI` request) and the page renders `displayAbbr`. `league_state` is read on every `/archive` request, as `/press/history` already does.
- U2's opponent link falls back to "the other coach's presser" (not the panel subject's name) when the week's history row has not loaded.
- U3 deviates from its own test bullet: the archive cannot import `Transcript`/`Room` (its rows carry no turns or attendees), so the guard asserts each page imports the shared pieces it actually renders and that neither copies `PressView`. The archive's PUBLISHED column carries the `Published` pill plus the end reason (a `PressArchiveRow` has no timestamp). Rows are a CSS grid of six `<a className="pr-row">` cells (an `<a>` cannot wrap `<tr>`), one link per row, inside an `overflow-x: auto` wrapper that keeps the document width at 900 px. The `?season=` is omitted while it is the API default, the season change clears the week, and the team picker sends upper-case abbreviations.
- U4 scopes the action column's rule as `.gc-podium > .gc-podium-actions` (the existing `.gc-podium > div` rule would otherwise win the `gap`), adds `.gc-podium-actions a.fr-btn` so the read link centres in its 28 px box, and the podium eyebrow now reads `STATUS_LABEL`'s word ("Scheduled" / "Live" / "In review") instead of the raw enum.

---

## 9. Build log

| Unit | Wave | Branch | Worktree | Result | Merge |
|---|---|---|---|---|---|
| U1 | 1 | `press-u1` | `/tmp/opencode/press-u1` | merged | `fa2e5fbe` |
| U2 | 1 | `press-u2` | `/tmp/opencode/press-u2` | merged | `f37f9b16` |
| — | 1 | main | — | orchestrator fix (`HistoryLinks` label names the other coach, not JR's) | `a4f0f67f` |
| — | — | main | — | spec, both waves | `899ffc46`, `917e4397` |
| U4 | 2 | `press-u4` | `/tmp/opencode/press-u4` | merged | `2c7ed5f9` |
| U3 | 2 | `press-u3` | `/tmp/opencode/press-u3` | merged | `6ce3144c` |
