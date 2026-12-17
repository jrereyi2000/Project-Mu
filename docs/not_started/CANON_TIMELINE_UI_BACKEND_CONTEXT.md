# Canon Timeline UI — backend context

**Status:** reference for the implementation agent · 2026-12-17 · canon-ui (claude-opus-5-5)
**Read with:** [`CANON_TIMELINE_UI_SPEC.md`](CANON_TIMELINE_UI_SPEC.md) and
[`canon_timeline_ui_wireframe.html`](canon_timeline_ui_wireframe.html).

This is what the canon **is today**: where it lives, what shape it has, how the pieces link,
and what does not exist yet. The UI must not be built as a mirror of this layout (spec §3);
this document exists so the adapter and the bundle exporter can turn it into entities.

Paths are relative to `docs/canonical_profiles/` unless they start with a repo folder.

---

## 1. The one-paragraph picture

Project Mu has a **canon** of four men (QB George Crawford, WR Trey'mane Davis, HB Ka'Von
Franklin, head coach Marcus Whitfield) whose lives converge on the Carolina Panthers in 2034.
Their backstories, families, romances and college years are written in **markdown files** by JR
and by agent sessions (`canon-timeline` owns facts, census and continuity; `creative-beats`
owns beat sheets). College seasons are **played in College Football 27** and read out of the
save by a script into **JSON fact files**. Each season becomes a **book** (Book One = 2028–29):
weekly capture summaries → weekly beat sheets with scene cards → season summary → chapters.
A simulated **phone layer** (texts, DMs) produces a weekly issue per player. Every fact carries
a **status tag** saying how binding it is. There is **no API and no database** for any of this
yet: it is files in git.

## 2. Sources

| Source | Path | Format | Writer | Becomes (entity types) |
|---|---|---|---|---|
| Folder index, ground rules, status tags | `README.md` | md | canon-timeline / JR | status registry; principal summary |
| Master clock | `timeline.md` | md (tables + prose) | canon-timeline | `event`, `era` |
| Relationships | `relationships.md` | md tables | canon-timeline | `relationship`, `person` |
| Principal bibles | `george-crawford-qb.md`, `treymane-davis-wr.md`, `kavon-franklin-hb.md`, `marcus-whitfield-hc.md` | long md, versioned (v0.2–v0.15), dated evolution logs | canon-timeline + JR | `person` (principal), `event` (from evolution logs), `question` (TBD-JR lists) |
| Cast registry | `cast/REGISTRY.md` | md tables: slug, name, tier, strand, first/last seen, status | canon-timeline | `person` (tier, strand) |
| Cast bibles | `cast/<slug>.md` (≈30: `amaya.md`, `camila-pruitt.md`, `mariah-laurent.md` …), `cast/ROSTER.md`, `cast/APPEARANCES.md`, `cast/extras/` | md | canon-timeline | `person` details |
| Series model | `SERIES.md`, `series/TONE.md`, `series/CANON.md` | md | JR / agents | `markdown` blocks |
| Season workflow | `series/SEASON_WORKFLOW.md` | md | canon-timeline | workflow statuses (§4) |
| Future-canon register | `series/FUTURE_CANON.md` | md table: When · Event · Who · Status · Source | canon-timeline | `event` (gates) |
| Romance arcs | `series/ROMANCE_ARCS.md` | md: arcs table, trope assignment, full trope list | creative / JR | `arc`, `trope` |
| College casts | `series/COLLEGE_CASTS.md` | md tables per school (Oregon/Ohio State/USC) | canon-timeline | `seed` (Tier 0) |
| Name index | `series/NAME_INDEX.md` | md: rule, Tier -1 log (append-only, empty today), first-name and surname pools | canon-timeline | `name`, `namepool` |
| Nicknames | `series/NICKNAME_USAGE.md`, `series/2028/canon/LEDGER.md` (nickname table), `NFL_*_NICKNAMES*.md` | md | canon-timeline | `nickname` |
| Celebrations | `series/CELEBRATIONS.md`, `MADDEN_27_CELEBRATIONS.md` | md | — | (later) |
| Book One plan | `series/2028/book.md` | md: parts, 19-chapter table (Franklin A / Davis B / Crawford C), braid points, open questions | creative | `chapter`, `question` |
| Weekly capture | `series/2028/weeks/W01.md`–`W17.md` | md with bold-label lines (Result, Box, Franklin, Depth, Injuries, Awards, Story, Phone) | canon-timeline | `week` |
| Weekly beats | `series/2028/beats/W01.md`–`W03.md`, `CREATIVE_AUDIT.md` | md: status line, chapter intent, opening/closing image, `## Scene n — POV: title (when)` with bullet fields | creative-beats | `chapter`, `scene`, `question` |
| Season summary | `series/2028/season-summary.md` | md: record, weekly ledger, three strands, phone, reconciliation table, open loops, approval | canon-timeline | `season`, reconciliation statuses |
| ULM census | `series/2028/ulm-cast.md` | md tables per bucket (Team 67, Dorm 35, Classes 30, Orbit 19 = 151) with `•` active mark | canon-timeline | `census`, `seed` |
| Canon ledger | `series/2028/canon/LEDGER.md`, `TEMPLATE.md` | md: open facts, resolved, nicknames, retcons (append-only, mostly empty) | canon-timeline | `fact`, `nickname` |
| Save facts (per week) | `state/facts/weeks/2028/Wnn/{meta,box,schedule}.json` (+ `depth.json` in W01 only) | JSON from `pipeline/save_reader/cfb_save_reader.mjs` | reader script | `factbox` |
| Save snapshots | `state/facts/dynasty-snapshot-*.json` | JSON | reader script | `factbox` (season-level) |
| Player state | `state/<slug>.json` (franklin, davis, crawford) | JSON | franklin-college / canon-timeline | `person` (national profile), `thread` |
| Phone issues | `state/phone/franklin/weeks/2028-W01/packet.md`, `…/2029-preseason/packet.md`, `…/seasons/2028/season-arc.md`, `state/phone/franklin-feed-2028-w1.md` | md | phone runs | `phone` |
| Phone layer rules | `PHONE_LAYER.md` | md | canon-timeline | — |
| Appearances | `appearances/index.json`, `appearances/characters/<slug>/{manifest.json,status.json,previews/*.webp,sheet/*.png,inputs/*}` | JSON + images | appearance pipeline | `person.img`, `gallery` |

## 3. Shapes and sample records

### 3.1 Markdown conventions the exporter can rely on

- **Status tags** in backticks inline: `` `FIXED-JR` ``, `` `INVENTED-DRAFT` `` …; or bare in a
  table Status column (`FIXED-JR`, `PLANNED`, `TBD`).
- **File status line** near the top: `**Status:** beat sheet v0.3 · … · 2026-12-15 · for JR's approval.`
- **Tables** are GitHub pipe tables with a header row; bold `**…**` marks emphasis inside cells.
- **Open questions** live under a heading `## Open questions for JR` (numbered or bulleted).
- **Scene cards** (beats files):

```markdown
## Scene 1 — Franklin: the script (Monday 28 August, 8:00 a.m. → 3:30 p.m.)

- **POV:** Franklin.
- **Setting:** a big English 101 lecture hall, then the running backs' meeting room …
- **Cast (census 4):** Prof. Adeline Broussard; Kaitlyn Romero; J.R. Westbrook …
- **Want:** to get through the week as a player, not a story.
- **Obstacle:** in Monroe he is already a story. …
- **Beats:** 1. … 2. …
- **Turn:** Franklin trusts paper, and this paper says the offense is his …
- **Facts:** … · **Phone:** … · **Length:** ~650 words. · **Continuity:** …
```

- **Weekly capture** (`weeks/W02.md`):

```markdown
# 2028 W02 — Tulane (Sat 9 Sep 2028)
**Result:** UL Monroe 41, Tulane 27 (at Tulane).
**Box:** [`state/facts/weeks/2028/W02/box.json`](…)
**Franklin:** RB1; 20 rush, 156 yds, 1 TD; 6 rec, 162 yds, 2 TD; 60 downs; season to date …
**Depth:** RB1; the room is Westbrook 74 / Kavanagh 68 / Hatcher 62 — the end-of-season chart …
**Injuries / absences:** none recorded.
**Awards / notes:** national Offensive Player of the Week.
**Story:** the first win: 318 scrimmage yards at Tulane; the room settles.
**Phone:** pending backfill (the 2028 phone issues are retrospective; the live phone starts with 2029).
```

  W09, W14 and W16 are byes (`**Result:** no game.`). There are no `state/facts` folders for byes.

### 3.2 `box.json` (week facts)

```jsonc
{
  "reader": "cfb_save_reader", "reader_version": 4, "kind": "week_box",
  "source": { "file": "DYNASTY-TEMP", "sha256": "bdb0d8f0…", "size_bytes": 9646981 },
  "read_at": "2026-12-13T08:49:13.401Z",
  "season": { "season_year": 2, "calendar_year": 2028, "base_calendar_year": 2026 },
  "week": { "week": 1, "week_types": ["RegularSeason"], "games": 1, "played_games": 1 },
  "team_filter": 63,                       // UL Monroe's team index
  "games": [{
    "game_key": "6347:579", "season_week": 1, "season_week_type": "RegularSeason",
    "bowl_name": null, "game_status": "AwayWon", "is_simmed": false, "played": true, "attendance": 19332,
    "date": { "month": …, "day": …, "day_of_week": … },
    "home": { "team_index": 63, "display_name": "UL Monroe", "long_name": …, "nickname": …, "score": 10, "quarters": [0,7,3,0], "score_ot": … },
    "away": { "team_index": 53, "display_name": "Mississippi St", …, "score": 20, "quarters": [3,7,0,10] },
    "counts": {…},
    "players": { "home": { "offense": [ { "pgid": 3172, "name": "Bryan Maiden", "position": "WR", "overall": 69,
                  "class": "Sophomore", "jersey_num": 19, "team_index": 63, "table": "GameOffensiveStats",
                  "stats": { "RUSHATTEMPTS": 0, "RUSHYARDS": 0, "RECEIVEYARDS": 0, "GAMESSTARTED": 1, … } } ],
                 "defense": […], "kicking": […], "oline": […], "off_return": […], "def_return": […] },
                 "away": { … } },
    "team_totals": { "home": {…}, "away": {…} }
  }],
  "schedule": …
}
```

`meta.json` and `schedule.json` share the envelope (`kind`, `source`, `season`, `week`, `counts`).
`depth.json` (`kind: "depth_slice"`, reader v3) is the **end-of-2028** chart, not Week 1's
(`note` says so): `teams[]` with `summary {positions, positions_filled, filled_slots, players}`
and `positions`. Franklin is `pgid_in_canonical_save: 897259` (from `state/kavon-franklin.json`).

### 3.3 `state/<slug>.json` (player live state)

Keys: `about`, `player {slug, name, position, profile_file, pgid_in_canonical_save, save_team_index…}`,
`canonical_save`, `implementation` (MuPhone), `sessions` (deprecated), `national_profile`,
`homepage_index` (threads by app: `imessage.jerome {label, status, last_touched}` …),
`open_threads [{id, text}]`, `weekly_facts [{label, file, note}]`, `last_updated`, `updated_by`,
`simulation {mode, jr_plays, player_voice_card …}`.

### 3.4 Appearances

`appearances/index.json` → `{"characters": ["franklin","davis","crawford"]}` (Whitfield has none).
`characters/<slug>/manifest.json`:

```json
{ "slug": "franklin", "display_name": "Ka'Von Franklin", "scope": "principal",
  "base": "inputs/base.png", "base_label": "20s",
  "ages": [ { "label": "10s", "age": 18, "college_team": "ULM", "college_number": "22" },
            { "label": "20s", "age": 22, "college_team": "Oregon", "college_number": "22", "nfl_team": "Panthers", "nfl_number": "2" },
            { "label": "30s", "age": 30, "nfl_team": "Panthers", "nfl_number": "2" } ] }
```

Previews (use these; `sheet/*.png` are full-size): `previews/<slug>_<variant>_<age>.webp`, where
variant ∈ `base`, `full_body`, `college_portrait`, `nfl_portrait`, `<Team>_<Home|Away>_uniform_base`
and age ∈ `10s | 20s | 30s`. `status.json` maps each output to its prompt stage, inputs and
sha256 (provenance, not for display).

### 3.5 Phone packet (`packet.md`)

Title `# Franklin — 2028 Week 1 issue`; status line `` **Status:** `draft` · run `2028-W01-r1` · **not canon until JR approves** ``;
sections: *The week in one paragraph*, *Facts strip (canon, automatic)*, then threads. The
chapter quotes at most one line from it (W1: his father's "You ate?" and Franklin's "yeah").

## 4. Status vocabularies

| Family | Values | Where |
|---|---|---|
| Canon tags | `FIXED-JR`, `CANON-SPEC`, `INVENTED-DRAFT`, `TBD-RTG`, `TBD-JR` (+ `TBD-SIM` in use) | `README.md` §Status tags — "when in doubt, the tag wins" |
| Register | `FIXED-JR`, `PLANNED`, `TBD` | `series/FUTURE_CANON.md` |
| Reconciliation | `CONFIRMED`, `DEFERRED`, `PENDING`, `NEW` | `series/2028/season-summary.md` |
| Workflow (de facto) | `draft`, "for JR's approval" (= in review), approved; `not canon until JR approves` for phone | status lines in beats, packets, summaries |
| Cast tiers | `3` Full · `2` Recurring · `1` Bit · `0` Extra · `-1` Ephemeral · `Departed` | `cast/REGISTRY.md`, `NAME_INDEX.md` |
| Relationship | `married / partnered / estranged / mentor / rival / brothers-in-arms / TBD-RTG / TBD-JR`, plus `PLANNED`, `NAMED, UNDECIDED` | `relationships.md` |
| Nickname | `approved direction`, `planned`, `proposed` | `series/2028/canon/LEDGER.md` |

The UI treats all of these as one open registry (spec §3.5); values outside it render neutral.

## 5. Identity and cross-links

- **People:** the cast slug is the key (`franklin`, `amaya`, `camila-pruitt`, `ohio-state-room`).
  Principals' files use long names (`kavon-franklin-hb.md`) but registry and appearances use the
  short slug. Proposed id: `person:<registry slug>`.
- **Weeks:** `<season>-W<nn>` (`2028-W01`), matching `weeks/W01.md`, `beats/W01.md`,
  `state/facts/weeks/2028/W01/`, `state/phone/franklin/weeks/2028-W01/`. Proposed id: `week:2028-W01`.
- **Scenes:** `scene:2028-W01-S<n>` from the `## Scene n` heading.
- **Chapters:** chapter n = week n in Book One (`book.md` chapters 1–19; 18–19 are the portal
  and January, after the bowl).
- **Events:** no ids in the files. The exporter should derive a stable id from date + who + a
  slug of the event text, and keep a small mapping file so ids survive rewording.
- **Strands:** A = Franklin, B = Davis, C = Crawford, D = Whitfield (later).
- **Save players:** `pgid` (+ `team_index`), e.g. Franklin 897259, UL Monroe team 63.
- **Links in markdown:** relative links between files (`[cast/camila-pruitt.md](…)`) are
  explicit links; slugs and week labels in text are implicit links the exporter may resolve.

## 6. The Mu_Network frontend (import target)

- **Stack:** React 19, TypeScript 5.7, Vite 8, Tailwind CSS 4 via the Vite plugin, custom CSS in
  `src/index.css`. `package.json` dependencies are only `react` and `react-dom`.
- **Routing:** a hand-written hash router in `src/App.tsx` (`useState(window.location.hash)` +
  `hashchange`; regex branches such as `#team-…`, `#game-(\d+)`, `#player-…`, `#social-…`,
  `#press-(\d+)`, `#napper…`, `#fantasy…`). The canon module should own `#canon…` and add one
  branch there.
- **Tokens** (`src/index.css :root`): `--ink #101114`, `--charcoal #1b1d21`, `--paper #f4f3f0`,
  `--white`, `--red #e31837`, `--gray-100 #e7e5e0`, `--gray-300 #c2c0bb`, `--gray-500 #717176`,
  `--text-muted #5c5d63`, `--red-text #c4162f`, `--font-sans "Archivo"`, `--font-mono "Roboto Mono"`,
  `--fs-10 … --fs-104`, `--container 1440px`, `--gutter 42px`. Fonts are loaded by Mu from Google
  Fonts; the module must not load them.
- **Backend:** Mu's pages talk to FastAPI `server/api.py` at `http://localhost:8000` over the
  Postgres `madden` database. **None of it serves canon.** The canon module must work with no
  Mu backend.
- **Conventions:** components under `src/components/<area>/`; shared helpers in `src/lib/`;
  global search modal on `Cmd+K` (`GlobalSearchModal.tsx`) — the canon palette must only bind
  `Cmd+K` while the canon route is active, or Mu's palette and the module's will fight.

## 7. Freshness, ownership and read-only rules

- **Read-only.** The UI and its adapter never write canon files, facts or the census. Comments
  and approvals are separate records (spec §6).
- **Ownership:** `canon-timeline` owns facts, census, continuity, `NAME_INDEX.md`, the
  register; `creative-beats` owns `series/<year>/beats/`; JR owns every `FIXED-JR` decision.
- **Freshness:** facts are snapshots (`read_at`, source `sha256`); the 2028 depth chart is the
  end-of-season room; Week 2–17 phone issues are not written yet ("pending backfill"); the canon
  ledger and Tier -1 log are empty; beats exist for W1–W3 only. The UI should show "as of" from
  `read_at` / the file status line.
- **Drafts are drafts.** Anything `INVENTED-DRAFT`, `draft` or "not canon until JR approves"
  must look provisional.
- **Private paths:** `canonical_save` is a Windows path on JR's PC; never fetch it; show as text.

## 8. Known gaps (what the implementation must not assume)

1. **No API.** No endpoint serves canon; no SSE; no canon database table. Phase 1 uses a static
   JSON bundle (spec §3.6). Phase 2 is a repo-side exporter (not part of the AI Studio build).
2. **Markdown parsing is needed** to get entities out of tables, bold-label lines and scene
   headings. The exporter owns it; the UI only needs a markdown *renderer* for prose blocks.
3. **No stable event ids** in the files (see §5).
4. **Images:** JR's base images and generated sheets are in the repo for three principals only;
   Whitfield and every cast member have none → initials. Image URLs depend on how the module is
   served (relative from the repo, or copied into `public/`): go through `resolveAsset`.
5. **No comment or approval store** exists; JR's authority today is the coordination plane's
   server-held token (`X-Mu-JR-Token`), which the UI must not try to hold.
6. **Irregular history:** files carry version notes and "supersedes" lines; the exporter should
   take the current statement and keep the history text as `markdown`.
7. **Two clocks:** in-story dates (2004–2038) vs production dates (2026-12-xx, when a file was
   written). The timeline uses in-story dates; history/audit uses production dates.

## 9. Sample bundle (what phase 1 consumes)

The wireframe's `ENTITIES` array is a hand-made bundle from these files (≈120 entities:
25 people, 29 events, 17 weeks, 6 scenes, 1 factbox, 1 phone issue, 9 relationships, 3 arcs,
4 census buckets, 10 seeds, 1 name pool, 3 nicknames, 11 open questions). Export it to
`fixtures/canon.bundle.json` as `{ "entities": [...], "manifest": {...} }` and use it for
development and tests.
