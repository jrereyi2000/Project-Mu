# P8-08 … P8-11 page checks — 2026-11-12

**Lane:** D (never-checked close-out items that need a browser) · **session:** `check-d-ui` · **model:** `deepseek-v4.1-flash`
**Rows:** `docs/CLOSE_OUT_CHECKLIST.md` §10.3 P8-08 (inbox), P8-09 (presser), P8-10 (Trade Machine + League Talks), P8-11 (Command Center sweep).
**Target:** the live API on `http://127.0.0.1:8000` — active franchise `1287775425` / `madden_mu2026`, league 2026 week 1, no user teams registered (that is what the first pass saw; the registry has since been given `user_teams: ["CAR"]` by another session, and the re-walk ran on the scratch copy below).
**Browser:** headless Chromium (Playwright `chromium-headless-shell 158.0.8127.18`) from `/tmp/opencode/check-d-ui` (`npm i -D playwright`, `npx playwright install chromium`; nothing installed in the repo). Screenshots: `/tmp/opencode/check-d-ui/shots/`.

**Re-walk (2026-11-12 21:52–21:58 EST, session `p8-08-walk`):** P8-08 and P8-09 were re-walked against the scratch franchise described in [P8_SCRATCH_FRANCHISE.md](P8_SCRATCH_FRANCHISE.md) — `:8011`, `mu_scratch_p808`, `user_teams: ["CAR"]` — where the writes these two rows need are allowed. §2.1 and §3.1 hold the results (both pass; §3.4 records the one step the fixture could not reach), §2.4 and §3.6 keep the first pass on the live franchise for the record, and §1's two rows now carry the re-walked verdict. Evidence: `data/p808_walk/` (git-ignored). The fixture was dropped after the walk.

**Read-only by construction (the first pass, §2.4/§3.6 and §4/§5).** In that pass the browser context aborted every non-GET/HEAD/OPTIONS request and recorded it, so a walk could not write the franchise database even by accident. Across all of those runs `blocked: []` — **not one write was attempted**, and no reply, send, take-control, approve, offer or accept was pressed. The re-walk in §2.1/§3.1 is the exception and is deliberately not read-only: it ran against the disposable scratch database, where the POST/PUT clicks these two rows need are allowed, and every write it made landed there (`mu_scratch_p808`) and nowhere else.

---

## 1. Verdicts

| Row | State | What was actually seen |
|---|---|---|
| **P8-08** inbox | **Re-walked and passing on a scratch franchise (2026-11-12 21:52, §2.1); blocked on the live franchise as found (§2.4)** | On `:8011` / `mu_scratch_p808` (`user_teams: ["CAR"]`): the list renders **4 WAITING_JR threads** (1 VISION, 3 CONTRACT), badge **YOUR TEAM**, tab count **4**, a thread opens with its reply options, and **CHI is refused** with `CHI isn't one of your user teams (CAR)` on all four inbox GETs. On the live franchise the earlier pass saw only “The inbox couldn't load (CAR isn't one of your teams in the franchise registry)”: the registry then had `user_teams: []`, which the pre-fix `server/inbox_api.py:84-88` refused for every team. Fixed in `7d8c244f`; §2.2 and §2.3 note two small follow-ups. |
| **P8-09** presser | **Re-walked and passing on the scratch franchise (2026-11-12 21:56, §3.1); blocked on the live franchise as found (§3.6)** | `:8011` with one approved cast: the podium block and **Go to the podium** render at 900 and 1440; start → pick → answer → review → edit (PUT 200, `SAVED`) → approve → published, with the history-links block. `No comment` and `That's all, thanks` rendered but were not pressable — the cast's single drafted round ran out after the first answer (§3.4). Cost: 12 press calls / 27,980 in / 1,396 out in the scratch DB. |
| **P8-10** Trade Machine + League Talks | **Completed 2026-11-12 in §9.7** (the 409 exercised on its own scratch copy); both of its findings are fixed — see §13 | Trade Machine walked: 95 players + next-3-drafts picks per side, ticking a player and a pick updates both “You send / You receive” counters and enables **Evaluate trade** / **Talk to their GM**. Neither was clicked (both POST). League Talks on the **live** DB is the correct empty state (`{"talks":[]}`). The transcript view was exercised for real against `madden_tune_p2h` (5 published CPU talks) through a second read-only API: 5 rows, `<details>` opens to turns with posture badges, asset lines, quotes and a FINAL DEAL block, no overflow at 1440 or 900. |
| **P8-11** Command Center sweep | **Swept; defects found, none fixed (no code fixes in this lane)** | All 11 modules at 2560×1440, 1920×1080, 1440×900 and 900×900; all 11 tab links navigate and set `aria-current`; the team picker persists and falls back correctly. Two real layout defects (F1, F2 below), two legibility observations. |

---

## 2. P8-08 — Inbox page

### 2.1 Re-walk on the scratch franchise — 2026-11-12 21:52–21:56 EST, session `p8-08-walk` → **PASS**

**Where.** `http://127.0.0.1:8011/#franchise-inbox?team=CAR`, a second uvicorn on the current tree, against
`mu_scratch_p808` (a copy of `madden_mu2026`) with the scratch registry `/tmp/opencode/p808/franchises.json`
(`user_teams: ["CAR"]`) — the fixture built for this row and documented in
[P8_SCRATCH_FRANCHISE.md](P8_SCRATCH_FRANCHISE.md). Nothing was read from or written to `:8000`, `data/franchises.json`
or `madden_mu2026`.

**One mechanical note the walk needs.** The built site hardcodes its API host as
`API_BASE = http://${window.location.hostname}:8000` (`Mu_Network/src/api.ts:3`), so a page served from `:8011`
still calls `:8000`. The harness therefore **rewrote every `127.0.0.1:8000` request to `127.0.0.1:8011`** at the
browser's network layer (27 requests per pass, `blocked: []` — no browser non-GET was attempted; `take-control` ran via `curl`). Any future scratch-server
walk has to do the same, or it is reading the live database.

**Steps.** `#franchise-inbox?team=CAR` at 1440×900 and 900×900 → screenshot → read the module text → read every
endpoint the module calls (`/inbox/actors`, `/inbox/kinds`, `/inbox/targets?kind=GM_TALK`, `/inbox?limit=50&status=OPEN`)
→ open the first thread → switch the team picker to CHI and repeat → back to CAR and check the unread badge.

| Check | What the page shows now (both widths) | Verdict |
|---|---|---|
| Page chrome | `CAR PANTHERS`, `1-0 · Season 2026 · Week 1`, badge **YOUR TEAM**, team picker on `CAR` | PASS |
| The list | `CAR · 4 UNREAD · 1 PERSONA`, `INBOX` / `PERSONAS` / `OPEN` / `ALL` / `ACTING AS · All · General Manager`, 8 kind chips (`ALL KINDS` … `TEAM VISION`), then **4 threads**, all `WAITING JR`: `2026 team vision` (DAVE CANALES · TEAM VISION), and `Tommy Tremble's`, `Mike Jackson's`, `Ikem Ekwonu's` contracts (CONTRACT, SILAS JESSUP · WEEK 1) | PASS |
| Unread badge | tab bar `INBOX 4` (`.fr-tab-count`), header `4 UNREAD`, a dot on all four threads. Opening the vision thread drops all three to **3** at once (see 2.3) | PASS |
| A thread | Opening `2026 team vision` renders `TEAM VISION · SILAS JESSUP → DAVE CANALES · WAITING JR`, `CLOSE`, the counterpart's template message, and the reply controls `PROPOSE A VISION` / `KEEP THE CURRENT DIRECTION` / `CHECK TEXT` / `SEND AS MESSAGE` | PASS |
| Take-control | Not shown, and correctly so: `GET /inbox/actors` already returns a held persona (`GM`, `Silas Jessup`) | PASS |
| Team picker → CHI | Badge flips to **NOT A USER TEAM**, heading `CHI BEARS` (`0-1`), the tab count disappears, and the module shows one line: `The inbox couldn't load (CHI isn't one of your user teams (CAR)). Try again in a moment.` | PASS (refused) + note 2.2 |
| Back to CAR | The list returns with the count the read left (`INBOX 3`), no reload needed | PASS |
| Layout | `documentElement.scrollWidth === innerWidth` at 1440 and 900; no sideways scroll | PASS |

**API, exactly** (from the browser's own network log):

```
CAR
GET /api/franchise/CAR/overview                 200  user_controlled: true
GET /api/franchise/CAR/inbox/actors             200  {"controlled":[{"role":"GM","id":"5","name":"Silas Jessup"}],"candidates":[…]}
GET /api/franchise/CAR/inbox/kinds              200  [CONTRACT, GM_TALK, OWNER, PROSPECT, REPORTER, …]
GET /api/franchise/CAR/inbox/targets?kind=GM_TALK 200 {"kind":"GM_TALK","targets":[{"id":"1","name":"Beth Novak","team":"ATL"}, …]}
GET /api/franchise/CAR/inbox?limit=50&status=OPEN 200 {"team":"CAR","unread":4,"threads":[4 WAITING_JR threads]}
GET /api/franchise/CAR/inbox/4                  200  the VISION thread's detail

CHI
GET /api/franchise/CHI/overview                 200  user_controlled: false
GET /api/franchise/CHI/inbox                    403  {"detail":"CHI isn't one of your user teams (CAR)"}
GET /api/franchise/CHI/inbox/actors             403  (same)
GET /api/franchise/CHI/inbox/kinds              403  (same)
GET /api/franchise/CHI/inbox?limit=50&status=OPEN 403 (same)
```

The refusal text is the one JR's convention asks for (`p8-08-rootcause`, `7d8c244f`: `db/franchises.py`
`user_team_refusal`), not the old "isn't one of your teams in the franchise registry". `YOUR TEAM` vs
`NOT A USER TEAM` now follows `overview.user_controlled`, so the badge is true for one team only.

**2.2 Observation (LOW, not a row failure).** The designed empty state (`NoUserTeamNote`,
`Mu_Network/src/components/franchise/InboxModule.tsx:50,830,838`) keys on the API's *empty-registry* sentence,
so an honest **wrong-team** 403 still falls through to `StateNote` (`RosterCapModule.tsx:75`), which prints the
detail inside its own parentheses and promises "Try again in a moment" for a refusal that will never change:
`The inbox couldn't load (CHI isn't one of your user teams (CAR)). Try again in a moment.`
Two cosmetic fixes for whoever owns it: drop the outer parentheses when the detail already has some, and either
say "this team isn't yours" for a 403 or match both refusal sentences to the designed note.

**2.3 Observation (LOW).** `GET /api/franchise/{abbr}/inbox/{thread_id}` **writes**: it calls
`store.mark_read` (`server/inbox_api.py:374-382`, `engines/inbox/store.py:141`), so merely opening a thread clears
its unread flag (that is how the count went 4 → 3 here). Fine on this disposable copy and probably intended, but it
means a "read-only" inbox pass is not read-only in the database, and a bot/prefetch that GETs a thread would clear
JR's unread dot.

**Screenshots** (`data/p808_walk/shots/`, git-ignored): `p808-inbox-CAR-1440x900.jpg`,
`p808-inbox-CAR-900x900.jpg`, `p808-inbox-thread-1440x900.jpg`, `p808-inbox-CHI-1440x900.jpg`,
`p808-inbox-CHI-900x900.jpg`.

### 2.4 First pass, live franchise (`check-d-ui`, 2026-11-12 20:xx) — kept for the record

**What the page showed then** (the same at both widths):

```
CAR · INBOX
INBOX
The inbox couldn't load (CAR isn't one of your teams in the franchise registry). Try again in a moment.
```

The tab bar, header, “YOUR TEAM” badge, team picker and footer all render normally; there is no unread badge, no take-control panel, no list, no thread, no reply form, no new-conversation picker. Four requests 403 and four console errors follow (`InboxModule.tsx:806-816` was the `StateNote` branch at this 2026-11-12 check; currently `InboxModule.tsx:960`, which routes empty `user_teams` refusals through `NoUserTeamNote`).

**API, exactly:**

```
GET /api/franchise/CAR/inbox/actors               403 {"detail":"CAR isn't one of your teams in the franchise registry"}
GET /api/franchise/CAR/inbox/kinds                403 (same)
GET /api/franchise/CAR/inbox/targets?kind=GM_TALK 403 (same)
GET /api/franchise/CAR/inbox?limit=50&status=OPEN 403 (same)
GET /api/franchise/CHI/inbox/actors               403 {"detail":"CHI isn't one of your teams in the franchise registry"}
```

**Why (finding P8-08-F1, HIGH for this check — historical 2026-11-12 observation before the registry-gate fix).** The active registry entry was

```
data/franchises.json → 1287775425: {db: madden_mu2026, name: mu2026, user_teams: []}
```

and at the 2026-11-12 snapshot three call sites disagreed about what an empty `user_teams` meant (since updated so `require_user_team` at `server/franchise_api.py:262-267` via `user_teams()` at `:256-259` and `user_team_refusal` also refuses every team 403):

| Site | Empty list meant at 2026-11-12 check (now unified) |
|---|---|
| `server/inbox_api.py:83-94` (`_team`, `:84-88` at check) and `engines/inbox/actors.py:135-143` (`_require_team`, `:122-127` at check) | **refuse every team (403)** |
| `server/franchise_api.py:262-267` (`require_user_team`, `:255-258` at check) | allowed every team historically (`if teams and …`); now refuses every team (403) |
| `server/franchise_api.py:1111` (`overview.user_controlled`, `:1100` at check) | `True` for every team historically (`(not teams) or …`); now `False` for every team (`not user_team_refusal(...)`) |
| `server/press_api.py` | GET never gates on it at all |

So on that 2026-11-12 franchise state the site printed **“YOUR TEAM”** for all 32 teams, the Game Center's “isn't one of your user teams: launching and every move will be refused (403)” warning (`GameCenterModule.tsx:340`, `:321` at check) could never appear, and only the inbox hard-failed — with a raw internal message instead of an empty state. The inbox tables exist and are empty (`inbox_threads` 0, `inbox_messages` 0, `controlled_personas` 0), so this was the registry gate, not missing schema.

**What would let the check run** (either is a write, so neither was done here):
1. Register a user team in the franchise registry (`user_teams: ["CAR"]`) — then the page opens on the **take-control panel**, because `controlled_personas` is empty; and
2. press take-control (`POST /inbox/actors`) so a persona exists, then the list/thread/reply/pickers become reachable.

Even after (1), (2) is a POST, so the reply/send forms can only be *looked at*, never submitted, in a read-only pass. The clean way to check this row is a **scratch franchise with a user team** (a `CAREER-TUNE-*` clone plus its own database), where both writes are allowed.

**Closed:** both were done — `p8-08-rootcause`'s rule in `7d8c244f`, then this re-walk on the scratch franchise (2.1).
The old three-way disagreement is gone; `db/franchises.py user_team_refusal` is the only implementation.

---

## 3. P8-09 — Presser page

### 3.1 Re-walk on the scratch franchise — 2026-11-12 21:56–21:58 EST, session `p8-08-walk` → **PASS, with one step not pressable (3.4)**

**Where.** `http://127.0.0.1:8011/#franchise-game-center?team=CAR` against the same fixture as §2 — one approved
presser cast into `mu_scratch_p808` only (conference 1: CAR `USER` `SCHEDULED`, Dave Canales, 3 beat reporters in the
room, 24–17 W over CHI). The API host was rewritten to `:8011` exactly as in 2.1; every write landed in the scratch
database and nowhere else (`blocked: []`, zero requests to `:8000`).

**Steps.** Game Center at 900×900 and 1440×900 → the podium block and its button → open the podium → **start** → pick a
reporter → **answer** → **review** → **edit** an answer → **approve** → published state → the history links, at both
widths. The write half ran **once** (the scratch DB may only be spent once: the answer round spends press-model calls).

| Check | What the page shows now | Verdict |
|---|---|---|
| Podium block (Game Center) | A cream box above the tiles: `POSTGAME PRESS CONFERENCE · SCHEDULED` / `Dave Canales` / `Week 1 · CAR 24-17 CHI` and a primary **GO TO THE PODIUM** button; present at 900 and 1440 | PASS |
| The panel | Opens as a dialog labelled `Dave Canales press conference`: `THE PODIUM · CAR`, the score line `CAR 24-17 CHI`, pills `WIN` `SCHEDULED`, tier `NOTABLE`, `IN THE ROOM 3` with the three reporters (handle · BEAT), then `TAKE THE PODIUM` + **START THE PRESSER** | PASS |
| Start | `POST /press/1/start` 200 → status `LIVE`, `IN THE ROOM 3`, `No one has spoken yet.`, `WHO HAS A HAND UP 3` with the three reporters as pickable cards (`NOT PICKED YET`) and **THAT'S ALL, THANKS** | PASS |
| Pick a reporter | `POST /press/1/pick` 200 → the question appears: `Alicia Gallagher · @AliciaGallagherCAR` / `QUESTION` / her question, with **NO COMMENT**, **THAT'S ALL, THANKS**, **ANSWER** | PASS |
| Answer | `POST /press/1/answer` 200 → the turn is recorded and the panel goes to the review screen (the round ended itself, `RAN_OUT`) | PASS |
| Review screen | `REVIEW AND PUBLISH` with the question turn, then `Your answer` / `ANSWER` / `ON THE RECORD` (checked) / **SAVE ANSWER** / **APPROVE AND PUBLISH** | PASS (1440 and 900) |
| Edit | Re-typing the answer enables **SAVE ANSWER**; `PUT /press/1/turns/2` **200** and the row shows `SAVED`; the transcript then carries the edited words | PASS |
| Approve | `POST /press/1/approve` 200 → status `PUBLISHED`, notice `Published. The reporters' verdicts and the beat writers' wakeup are running in the background.`, transcript with `Published · Ran out of questions.` and `YOUR WORDS` over the edited answer | PASS + note 3.2 |
| History links | `THIS WEEK'S PRESS ROOM · READ-ONLY` / `OPPONENT'S PRESSER` + a `SCHEDULED` pill (CHI's `AGENT` presser is not closed yet, so there is nothing to read) / `No other pressers are filed for this week yet.` — the block renders and is honest; the "read another presser" link has no case to show here | PASS (empty case) |
| Layout | `scrollWidth === innerWidth` at 1440 and 900 in every state, panel open | PASS |

**API.** Every request the page made returned **200** — no 4xx, no console error: the reads (`/overview`, `/game-center`,
`/press`, `/press/history?season=2026&week=1`), then `POST /press/1/start`, `POST /press/1/pick`,
`POST /press/1/answer`, `PUT /press/1/turns/2`, `POST /press/1/approve`.

**Cost, measured.** `llm_usage` in `mu_scratch_p808`: **12 press calls, 27,980 input / 1,396 output tokens**
(`gemini-3.8-flash`) — the 3 calls of the approved cast plus **9** for this walk (the picked question, the answer round,
and the approve's reporter verdicts). Conference 1 reads `calls = 12`; nothing was spent anywhere else.

**3.2 Observation (LOW) — resolved, §13.** The approve notice printed one sentence for two independent flags: with
`effects_started: true` and `wakeup_started: false` it still said "the reporters' verdicts **and the beat writers'
wakeup** are running". Here it said that while no wakeup was running (the fixture's server has
`NEWSROOM_AUTO_LOCAL_WAKEUP=0` — see 3.5). `approveNotice` (`PressConferencePanel.tsx`, M-0979 T2 `fdfb490d`) now names
only what started, and the two flags are the truth since the server fix in §13 (`server/press_api.py`,
`_start_close_and_wakeup`).

**3.3 Observation (LOW, design) — closed by `PRESSER_HISTORY_PLAN`, §13.** Once a presser was `CLOSED`,
`podiumReady` was false (`PODIUM_STATUSES` = SCHEDULED/LIVE/REVIEW) and the block left the page — measured: after
`Close` and a reload the Game Center had **zero** `.gc-podium` elements, and the transcript stayed readable only while
the panel was open. The Command Center now keeps a quiet published box with **Read the Week N presser** →
`#press-<id>` and **All pressers** → `#press` (`presserMode`, `GameCenterModule.tsx:291, :320-338`), and the presser
page reads `GET /api/press/{id}`, which answers only for a CLOSED row (§13).

**3.4 Not pressable in this fixture — `No comment` and `That's all, thanks`.** Both buttons rendered (see the
picked-question state: `NO COMMENT · THAT'S ALL, THANKS · ANSWER`, and `THAT'S ALL, THANKS` in the hands state) but
neither could be pressed: the cast drafted **one** round of hands, so after the first answer the session ran out
(`end_reason = RAN_OUT`, `press_conferences.end_reason`) and went straight to REVIEW — there was never a second question
to decline, and no LIVE state left to end. Recorded as *present, not pressed*, not as a pass. To exercise them, cast a
conference whose script holds two or more rounds (a fresh `schedule_week` on a week with a scripted multi-round cast).

**3.5 Fixture notes that a reader will otherwise read as page bugs.**
- The reported question says *"finishing Week 1 tied 0-0"* while the panel's score line says `CAR 24-17 CHI`. That is
  the fixture, not the page: the conference's frozen `facts.box` string was built when the copy's week-1 game was still
  `SCHEDULED` 0–0 (`press_conferences.facts->>'box'` = `"Bears 0 @ Panthers 0"`) while `facts.game.final` carries
  17/24. On the real path `schedule_week` runs after the week is ingested, so the box already holds the score.
- The fixture server was **restarted once** (same database, same registry) with `NEWSROOM_AUTO_LOCAL_WAKEUP=0` before
  the write half, so approving the presser would not start an unrelated beat-swarm article run and its model spend.
  The page and every click are unchanged; the approve response is what exposed 3.2.
- **One scratch-DB repair, disclosed.** The first drive of the flow clicked approve a moment before the harness
  captured the review screen, so the review/edit half had no screenshots. Rather than cast a second presser (a second
  model spend), conference 1 was put back to `REVIEW` with one `UPDATE` in `mu_scratch_p808`
  (`status='REVIEW', closed_at=NULL`), and the review screen, the edit (PUT) and the approve were then walked on the
  page at both widths. The turns, the edit and the published copy are the real ones; no model call was added by the
  second approve (`effects_applied` was already true, so `close_effects` found nothing pending — `llm_usage` stayed at
  12 calls).

**Screenshots** (`data/p808_walk/shots/`, git-ignored): `p809-gamecenter-pre-900x900.jpg`,
`p809-panel-pre-900x900.jpg`, `p809-gamecenter-flow-1440x900.jpg`, `p809-1-scheduled-1440x900.jpg`,
`p809-3-question-1440x900.jpg`, `p809-11-review-1440x900.jpg`, `p809-12-edited-1440x900.jpg`,
`p809-13-review-900x900.jpg`, `p809-14-published-900x900.jpg`, `p809-15-published-1440x900.jpg`,
`p809-17-after-reload-1440x900.jpg`.

### 3.6 First pass, live franchise (`check-d-ui`, 2026-11-12 20:xx) — kept for the record

**What was seen.** Game Center renders normally (next game vs CHI, record, cap room, roster counts, pending moves, dossier, matchups). **No podium block, no “Go to the podium” button, no press-conference text anywhere** (`podiumBtn: false`, zero elements matching /press conference/).

```
GET /api/franchise/CAR/press        200 {"conference":null,"opponent_presser":null}
GET /api/franchise/CAR/press/history 200 {"conferences":[]}
GET /api/franchise/CHI/press        200 {"conference":null,"opponent_presser":null}
```

**Why.** `GameCenterModule.tsx:291` (`:276-277` `podiumReady` at check) derives `mode = presserMode(pressConference)` (`Mu_Network/src/components/press/PressView.tsx:20-25`: `"podium"` for `pressConference.controller === "USER"` with status SCHEDULED/LIVE/REVIEW, and `"read"` for CLOSED, USER only), and `:320-338` (`:306-317` at check) renders the box and action from that (`Go to the podium` vs `Read the Week ... presser`). `press_conferences` is empty on `madden_mu2026`; conferences are cast by `newsroom/press_room.py:1176 schedule_week()` (`:1131` at check; a write, and it drafts each user subject's first round of hands when a model is supplied). No `madden_*` database in the repo holds a USER conference: the only one with rows, `madden_press_scratch` (32), is all `controller = AGENT` (31 SCHEDULED, 1 CLOSED).

**Not exercised, with reasons.** podium → pick reporter → answer → no-comment → end → edit → approve → review screen → history links are all **POST/PUT** (`server/press_api.py:141-189`, `:149-198` at check) and need a conference that does not exist. Both the conference and the answers would write `press_conferences`/`press_turns` and spend model money on the reporter's and the coach's lines.

**What would let it run:** a franchise with a user team and one `schedule_week` cast (pressers exist for every game of the week, so a single run makes a podium), then the reply/answer flow, which is write-heavy by nature — that belongs in a scratch franchise, driven by whoever may write it.

**Closed:** the cast was approved by JR and made into the scratch database, and this re-walk pressed every step it
allowed (3.1) — except the two buttons in 3.4.

---

## 4. P8-10 — Trade Machine + League Talks

### 4.1 Trade Machine (live, read-only)

`#franchise-trade-machine?team=CAR`. Trade partner dropdown defaults to `AZ` and lists all 31 others (save abbreviations: `AZ`, `WAS`, not `ARI`/`WSH`). 191 checkbox rows total: 95 players and 3 drafts × 7 rounds of picks per side, with `CLEAR`, `TALK TO THEIR GM`, `EVALUATE TRADE` disabled at zero.

Ticking **Derrick Brown (DT 96, $10.94M)** on the CAR side and **2029 7th round (AZ)** on theirs:

```
You send · 1 player, 0 picks        You receive · 0 players, 1 pick
CAR SENDS   Derrick Brown (DT)      CAR RECEIVES   2029 7th round
```

Both buttons enable. **Evaluate trade** (`POST /{abbr}/trades/evaluate`) and **Talk to their GM** (`POST /{abbr}/inbox`) were **not clicked** — they are POSTs. The build-a-package half of the row is done.

### 4.2 The 409

`TradeMachineModule.tsx:336-346` posts the package to `/inbox` as a `GM_TALK`; a 409 sets `talkNote.conflict` and renders *“A talk with {team}'s GM is already open. **Open the inbox**”* (`:372-378`), a link to `#franchise-inbox`. **Not exercised:** a 409 needs an already-open talk, which needs a successful POST first — and on this franchise `/inbox` answers **403**, so the path would show “Couldn't open the talk: CAR isn't one of your teams in the franchise registry” instead of the conflict note. That is P8-08-F1 leaking into P8-10.

### 4.3 League Talks — the published transcript (exercised for real)

- **Live DB:** `GET /api/franchise/trade-talks?season=2026` → `{"talks":[]}`; the section renders “No CPU trade talks have been published this season yet.” That is correct: `gm_trade_negotiations` has 0 rows on `madden_mu2026`.
- **Read-only proxy walk:** a second uvicorn on `127.0.0.1:8011` with `DATABASE_URL` set to `madden_tune_p2h` under `options='-c default_transaction_read_only=on'` and a scratch registry in `/tmp` (the live server was never touched or restarted). That database holds 5 published CPU tracks (`kind = CPU`, `published_at` set, all AGREED); the page re-rendered them by rewriting only the `/trade-talks` requests to `:8011`, everything else stayed on the live API.

Results (1440 and 900): five rows — `PHI ↔ DET Week 4 AGREED`, `DAL ↔ WAS Week 4`, `GB ↔ NYG Week 4`, `ATL ↔ CIN Week 3`, `PHI ↔ NYJ Week 3`. Opening the first gives the full transcript:

```
PHI  FIRM  OFFER · Week 4      DET → PHI: FS Stephen Griffin 76 / PHI → DET: SS Marcus Epps 75
“Dana Ramsdell: We have an offer on the table. Here's where we'd start.”
DET  REJECT · Week 4           “Gideon Ashcroft: I can't find a version of this that works for us.”
PHI  MEET  ACCEPT · Week 4     …
FINAL DEAL  FS Stephen Griffin 76 (DET → PHI) / SS Marcus Epps 75 (PHI → DET)
```

Posture badges, actions, one-directional asset lines, quotes and the final deal all render; boxes are 1156 px at 1440 and 732 px at 900 with **no child overflow**; five transcripts open at once still read cleanly. This settles the row's last clause on data the live franchise cannot supply until the CPU trade engine publishes a season's talks on it.

---

## 5. P8-11 — Command Center sweep

All 11 modules (`#franchise-<slug>?team=CAR`) at **2560×1440 (a 1440p display at 100% scaling)**, **1920×1080**, **1440×900** and **900×900**. Tab links all resolve to the right hash and module, `aria-current` follows, and the picker persists a team in `localStorage` (`unknown team` in the URL falls back to the stored team; `AZ`/`WAS` render as “AZ CARDINALS”/“WAS COMMANDERS”).

| Module | Data on screen (live) | 1440 | 900 |
|---|---|---|---|
| Game Center | next game, 4 tiles, pending moves (none), dossier table, matchups (empty until games) | 0 overflow | header only |
| Inbox | **403 error state** (P8-08) | 0 | header only |
| Depth Chart | 3-column slot grid (offense / defense / specials / situational), save disabled | 0 | header only |
| Roster & Cap | 65 players + 2026–2030 cap sheet | 0 | inner-scroll tables (`fo-table-scroll` 1060→732) |
| Free Agency | 100 free agents | 0 | inner-scroll table |
| Contract Room | 29 players, tabs 29/3/26 | 0 | inner-scroll table |
| Trade Machine | 95 + 95 rows, picks; League Talks empty on live | 0 | header only |
| Draft War Room | “no scouting board stored for the 2027 class”, interviews empty, 3 drafts of capital | 0 | header only |
| Training Room | OUT 1 / DOUBTFUL 2 / QUESTIONABLE 0 / ON IR 0, 3-row injury table | 0 | inner-scroll table |
| Report Card | two empty states (no NFLPA card, no opex policies) | 0 | header only |
| Staff Contracts | empty state (“No staff contracts are on file…”) | 0 | header only |

No JavaScript errors on any module except the four inbox 403s; nothing is clipped vertically; the full-page captures are in `shots/`.

### F1 — the site header overflows sideways between 801 px and 1050 px (MED)

`document.documentElement.scrollWidth` measured per width on `#franchise-game-center`:

| viewport | 1440 | 1280 | 1200 | 1100 | 1077 | 1050 | 1000 | 950 | 900 | 850 | 820 | 800 | 768 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| doc width | 1440 | 1280 | 1200 | 1100 | 1077 | **1077** | **1077** | **1077** | **1077** | **1077** | **1077** | 800 | 768 |
| sideways scroll | 0 | 0 | 0 | 0 | 0 | **27** | **77** | **127** | **177** | **227** | **257** | 0 | 0 |

The header's content needs ~1077 px (`.nav-inner` `padding: 0 42px`, `.brand` `margin-right: 68px`, `.nav-links` `gap: 38px`, `index.css:43-56`), but the layout only collapses at `@media (max-width: 800px)` (`index.css:1534-1540`). Between those points the whole page scrolls horizontally and the search button and the LIVE badge sit off-screen — the reader sees a cut-off “FRANCHISE” and nothing after it. This is site-wide chrome, seen from the Command Center; it is the only cause of horizontal page scroll in these walks. Fix: lower the collapse breakpoint to ~1080 px, or let `.nav-links` shrink/wrap in a `@media (max-width: 1080px)` block.

### F2 — the franchise tab bar needs 1147 px and silently clips below 1200 px (LOW-MED)

11 tabs at `gap: 4px`, `padding: 12px 14px`, 9 px uppercase (`FranchisePage.tsx:85-89`) measure **1147 px**; the bar is `overflow-x: auto` with no arrows, fade or wrap. At 1440 the tabs fit exactly (1240/1240 — no slack), at 1200 it is already scrolling (1147/1116), and at 900 three tabs (**TRAINING ROOM, REPORT CARD, STAFF CONTRACTS**) are off-screen with nothing on screen to say so. Fix: a fade/“more” affordance, or wrap to two rows under ~1200 px.

### F3 — at a real 1440p display the Command Center is a 1240 px column with 660 px gutters (LOW, design call)

At 2560×1440 the module content is **1240 px wide starting at x = 660**, i.e. 660 px of empty paper on each side; the tab bar and the header share that width, so the page looks like a tablet layout on a large monitor. This is `max-width: 1240px` on `.fr-head`/`.fr-tabs`/`.fo-view` (`FranchisePage.tsx:74,85,90`). Raising the container (or scaling the type) at ≥1600 px is the usual fix; whether to is a design call for JR.

### F4 — 7–9 px micro-labels, several under AA contrast (LOW, design call)

Smallest rendered text inside the modules is **8 px on Game Center/Roster/Depth Chart** and **7 px in table cells**, and the measured contrast ratios of the meta labels are:

| element | size | colours | ratio |
|---|---|---|---|
| table headers (`PLAYER`, `OVR`, `CAP HIT`, …) | 8 px | `#717176` on `#ebebe7` | **4.04** |
| section eyebrows (`CAR · SEASON 2026 · WEEK 1`, `FRONT OFFICE`, `UNIT V UNIT`) | 8 px | `#e31837` on `#f4f3f0` | **4.25** |
| helper lines (`Click a player, then another…`, `OFFENSE`) | 9 px | `#717176` on `#f4f3f0` | **4.37** |

WCAG AA wants 4.5 for normal text, so the three groups sit just below it while also being the smallest type on the page. The disabled buttons (`CLEAR`, `TALK TO THEIR GM`, `EVALUATE TRADE` before a package, depth-chart `SAVE`) are 1.82:1, which is fine for disabled controls. This is the house style of the whole network, not a Command Center regression; recorded rather than “fixed”.

### Small things worth a line

- The trade-partner dropdown and the team picker offer save abbreviations (`AZ`, `WAS`, `LAR`), while the ticker, team hubs and article text use `ARI`, `WSH`. The alias map handles a typed `ARI`, but the picker never offers it.
- The scouting-dossier “PER GAME (0 V 0 GAMES)” heading reads oddly; everywhere else it says “vs”.
- Empty modules (Report Card, Staff Contracts, Draft War Room interviews) say so in one sentence each — good; they are waiting on data, not broken.
- The depth-chart `SAVE` button is disabled with no explanation until a swap is made (correct, but the only hint is its colour).

---

## 6. What was not exercised (all write-gated)

| Step | Row | Why it was not done |
|---|---|---|
| Take control, open a thread, reply, draft, close, new conversation (pick kind/player/team) | P8-08 | The inbox 403s before any of it; and each is a POST into `inbox_threads`/`inbox_messages` |
| Start a presser, pick a reporter, answer, no-comment, end, edit a turn, approve | P8-09 | No conference exists; starting/casting one writes `press_conferences`/`press_turns` and spends press-model money |
| Evaluate trade, Talk to their GM, hit the 409 | P8-10 | Both POST; the 409 needs a prior write and the inbox 403s anyway |
| Launch the game (dry run included), any roster/cap/contract/depth-chart save | P8-11 | POSTs, and the PC is another session's (`check-d` holds it) |

---

## 7. Reproduce

```bash
mkdir -p /tmp/opencode/check-d-ui && cd /tmp/opencode/check-d-ui
npm init -y && npm i -D playwright && npx playwright install chromium
node sweep.js 1440 900            # P8-11: 11 modules, screenshots + overflow/inner-scroll measurements
node sweep.js 900 900
node walks.js                     # P8-08 / P8-09 / P8-10: page text, controls, API bodies at 1440 and 900
node ladder.js                    # header overflow per width (F1)
node wide.js                      # 2560x1440 and 1920x1080 (F3)
node legible.js                   # smallest text + contrast (F4)
node interact.js                  # tab links, team picker, persistence
# League Talks transcript (second read-only server, never the live one):
cd /home/jrereyi/Project-Mu && MU_FRANCHISE_REGISTRY=/tmp/opencode/check-d-ui/registry_p2h.json \
  DATABASE_URL="host=localhost dbname=madden_tune_p2h user=postgres password=postgres options='-c default_transaction_read_only=on'" \
  .venv/bin/python -m uvicorn server.api:app --host 127.0.0.1 --port 8011 &
cd /tmp/opencode/check-d-ui && \
  REWRITE="http://127.0.0.1:8000/api/franchise/trade-talks->http://127.0.0.1:8011/api/franchise/trade-talks" node talks2.js
```

Helpers live in `lib.js`: viewport setup, the GET-only request guard (aborts and records any non-GET), console/HTTP-error capture, screenshots to `shots/`, and the `REWRITE` pass-through used only for the League Talks proxy.

**Screenshots** (all in `/tmp/opencode/check-d-ui/shots/`): `P8-08-inbox-1440.png`, `P8-08-inbox-900.png`, `P8-08-inbox-team-switch-1440.png`, `P8-08-inbox-team-switch-900.png`; `P8-09-game-center-1440.png`, `P8-09-game-center-900.png`; `P8-10-trade-machine-package-1440.png`, `P8-10-trade-machine-package-900.png`, `P8-10-league-talks-1440.png`, `P8-10-league-talks-900.png`, `P8-10-transcript-open-1440.png`, `P8-10-transcript-open-900.png`, `P8-10-transcripts-all-open-1440.png`, `P8-10-transcripts-all-open-900.png`; `P8-11-<module>-1440.png` and `P8-11-<module>-900.png` for all eleven modules, plus `P8-11-game-center-2560x1440.png`, `P8-11-roster-cap-2560x1440.png`, `P8-11-game-center-1920x1080.png`, `P8-11-roster-cap-1920x1080.png`, `P8-11-header-900-viewport.png`, `P8-11-header-1100-viewport.png`, `P8-11-picker-BUF.png`.

---

## 8. What this means for the close-out

1. **P8-08 and P8-09 are not visual checks that failed — they cannot be run on this franchise.** The live database is the deliberate 2026 CPU league with `user_teams: []` (P1-04: “no user team”), so the inbox refuses every team and no presser exists. Both rows need a franchise with a user team before they can be ticked: the cheapest route is one `CAREER-TUNE-*` clone whose database is registered with a user team, where take-control and a `schedule_week` presser are a handful of writes.
2. **P8-08-F1 is a real defect independent of the checklist**: three parts of the franchise API disagree about an empty `user_teams`, so the UI claims “YOUR TEAM” for all 32 teams while the inbox alone 403s with an internal message. Either an empty registry should mean “allow” everywhere (as `franchise_api` does) or the UI should show a proper empty state; it should not be one endpoint.
3. **P8-10 is 2 of 3**: the package builder and the published-transcript view are verified; the 409 is only verifiable on a franchise where the inbox works.
4. **P8-11 is swept and needs a fix pass** (F1 header overflow, F2 tab bar), which this lane may not do — no code fixes. F3/F4 are JR's design calls.

No files outside `docs/reference/` and the four checklist rows were changed by this session; no database was written, no save touched, no PC claimed, no model spend.

---

## 9. P8-09 addendum — the two buttons the 21:5x walk could not press (`p8-09-presser`, 2026-11-12 22:47–23:02 EST) → **PASS**

This section is the follow-up §3.4 asked for: **`No comment`** and **`That's all, thanks`**, pressed on the page
against a fresh scratch franchise, at 1440×900 and 900×900. It corrects one claim in §3.4 (there is no "multi-round
script" to look for) and leaves §3.1–§3.6 as written.

**Where.** `http://127.0.0.1:8011/#franchise-game-center?team=CAR`; `tools/p8_scratch_franchise.sh up` at 22:47 EST
copied `madden_mu2026` into a fresh `mu_scratch_p808` (216 tables), registry `/tmp/opencode/p808/franchises.json`
(`user_teams: ["CAR"]`), second uvicorn on `:8011`. The built site (`Mu_Network/dist`) hardcodes its API host to
`:8000`, so every request was rewritten to `:8011` and anything off-host aborted; **no request left for `:8000`**.

**The copy is different from the one §3 used.** The live database now holds the played week 1 (`games` 1–16 all
`COMPLETED`; **CAR 27–30 CHI**, a loss) and check-d's 32 conferences — so, unlike §3.5, **no score had to be
fabricated**: the cast's facts come from the real box score.

### 9.1 How hands and rounds are actually generated (corrects §3.4 / M-0980)

There is no per-week script of N rounds, so no week can be chosen that "gives a presser two rounds". Read from
`newsroom/press_room.py`:

- `schedule_week` → `_draft_first_round` (`:1101`) drafts **exactly one** round, in one parallel model round, and
  stores it in `press_conferences.patience->'drafts'` / `press_hands` round 1.
- Every **later** round is produced inside `answer_user` (`:1372`): after the answer, `_run_round` (`:808`) polls the
  reporters still in the room (not `done`, i.e. not two passes in a row), *keeping* a reporter's drafted hand when
  that reporter did not ask the last question and the draft's `about` set does not intersect the question/answer's
  (`PRESS_REPOLL = "changed"`). A round comes back empty only when every reporter either passes or is done.

So a multi-round session is normal product behaviour that a single cast can reach; it is not something to cast for.
The earlier walk's `RAN_OUT` after one answer was that fixture's room going quiet, not a ceiling of the engine.

### 9.2 What was spent — one cast, 11 press calls

| Step | Calls | In / out | Recorded in |
|---|---|---|---|
| `schedule_week(cur, 2026, 1)` narrowed to CAR's game 8 → conference **65** | 4 (3 reporters + 1 validation retry) | 141,551 / 507 | `press_conferences.calls` only (see below) |
| the **No comment** answer's next round | 4 | 141,718 / 582 | `llm_usage` 344–347, `source = press` |
| the **approve** verdicts | 3 | 1,430 / 318 | `llm_usage` 348–350, `source = press` |
| **total** | **11** | **284,699 / 1,407** | `gemini-3.8-flash`, conference 65 reads `calls = 11` |

- **Fixture reset before the cast (scratch only).** The copy carried check-d's CAR conference (id 47, `CLOSED`), and
  `schedule_week` is idempotent on `(game_id, team_id, subject)`; the copy's row was deleted (cascade to its
  attendees/hands/turns) so the cast could insert a fresh `SCHEDULED` one. `press_cast.cast_week` was narrowed to
  game 8 so no other game's rows were touched, and `_draft_first_round` ran only for a `USER` subject.
- **Disclosure — the cast's 4 calls have no `llm_usage` row.** The cast ran from a script without `DATABASE_URL` on
  the environment, so `db/llm_usage.py`'s fallback DSN (`dbname=madden`, which does not exist) swallowed the inserts;
  `MeteredLLM`'s own counters still reached `press_conferences` (4 / 141,551 / 507), which is the number above. The
  two later rounds ran inside the `:8011` server, which had `DATABASE_URL` set, so their 7 rows are in the copy.
- **Nothing else spent.** No `llm_usage` row of any other source was written after the cast, and `news_feed` gained
  no rows: the server was restarted once (same DB, same registry) with `NEWSROOM_AUTO_LOCAL_WAKEUP=0` so approving
  the presser could not start an unrelated beat-swarm article run.

### 9.3 The walk

Order: **start → pick → No comment → pick → That's all, thanks → review → edit → approve → history links.** The
brief's order (a typed answer, then no comment, then end) needs *three* continuation rounds; with one cast, and the
previous walk's typed answer producing `RAN_OUT`, pressing **No comment on the first question** proved both target
POSTs off one continuation round. The typed `Answer` POST is already PASS from §3.1, and the review/edit/approve
half is walked again below.

| Check | What the page showed | Verdict |
|---|---|---|
| Podium, LIVE | Game Center shows `POSTGAME PRESS CONFERENCE · LIVE` / Dave Canales / `Week 1 · CAR 27-30 CHI` + **GO TO THE PODIUM**; reopening the panel restores the room with `WHO HAS A HAND UP 2` (the cast drafted 2 hands: Beat_1, Beat_3; Beat_2 passed) | PASS |
| Pick | `POST /press/65/pick {"agent_id":"Panthers_Beat_1"}` **200** → Alicia Gallagher's `QUESTION`, with **NO COMMENT · THAT'S ALL, THANKS · ANSWER** enabled | PASS |
| **No comment** | `POST /press/65/answer {"turn_id":12,"no_comment":true}` **200** → the turn is recorded as `NO COMMENT` / `No comment.` / `YOUR WORDS`, the panel stays **LIVE**, and a new round appears: **`WHO HAS A HAND UP 2`** (Alicia `FOLLOW-UP · Picked 1×`, Grant `NOT PICKED YET`) | **PASS (first press of this button)** |
| Second question | `POST /press/65/pick` **200** → the follow-up: *"Dave, with Bryce throwing two interceptions and losing a fumble, how do you evaluate his decision-making overall despite what he did with his legs?"* (`reply_to` the no-comment turn) | PASS |
| **That's all, thanks** | `POST /press/65/end {}` **200** → status `REVIEW`, `end_reason = SUBJECT_ENDED`; the notice reads *"That's all. Read the transcript, edit your answers, then approve and publish."* | **PASS (first press of this button)** |
| Review screen | `REVIEW AND PUBLISH`, the question, `Your answer / NO COMMENT / ON THE RECORD` in an editable box, the follow-up, **APPROVE AND PUBLISH** | PASS (1440 and 900) |
| Edit | The no-comment line re-typed → **SAVE ANSWER** enables → `PUT /press/65/turns/13` **200**, the row shows `SAVED` | PASS |
| Approve | `POST /press/65/approve` **200** → `CLOSED`; `Published · The coach ended it.`; transcript carries the edited words (`No comment on the details — the players answered it on the field…`, `YOUR WORDS`) | PASS |
| History links | `THIS WEEK'S PRESS ROOM · READ-ONLY`, `OPPONENT'S PRESSER` (CHI, `SCHEDULED`), and one live link **`MIA · Jeff Hafley — PUBLISHED · RAN OUT OF QUESTIONS`**. Clicking it opens the read-only conference (§4.3's "published transcript" case, on this fixture); `BACK TO YOUR PRESSER` returns | PASS (no longer the empty case) |
| After publishing | **Close** → 0 `.gc-podium`; a reload → 0 `.gc-podium` (T3, §3.3, reproduced on the current build) | PASS, finding unchanged |

**API** — every request the page made returned **200** on `:8011`: reads (`/overview`, `/game-center`, `/press`,
`/press/history?season=2026&week=1`), then `start`, `pick`, `answer {"no_comment":true}`, `pick`, `end`,
`PUT /turns/13`, `approve`. No console error and no page error; `scrollWidth === innerWidth` at **1440 and 900 in all
seven states** (podium, hands, question, review, edited, published, read-only). The only blocked requests were
off-site assets (Google Fonts and the 32 ESPN team logos), which the walk aborts by design.

**One capture gap, disclosed:** the browser harness did not record the `/answer` response body (its `response` event
did not surface for that call); the call's effect was read back instead — `GET /press` returned `LIVE`, `hands: 2`,
`turns: [QUESTION 12, NO_COMMENT 13]`, and `press_turns` row 13 is `NO COMMENT` / `source USER`.

### 9.4 Findings this walk adds (not fixed here)

1. **The wakeup flag itself is a lie, not just the notice — `server/press_api.py:110`. FIXED 2026-11-16, §13.**
   `_start_close_and_wakeup`
   returns `True, True` unconditionally, so `wakeup_started` is `true` even when `maybe_start_team_wakeup` refused
   (here: `NEWSROOM_AUTO_LOCAL_WAKEUP=0`; no article, no non-press model row). The frontend fix in M-0979 T2
   (`approveNotice`) can only be right if the server reports the real answer; the fix should thread
   `maybe_start_team_wakeup`'s boolean back (it runs in the daemon thread, so the response needs a shared result or
   the flag should stop being claimed). The page still said *"the beat writers' wakeup are running"* here. The
   `Mu_Network/dist` this walk served predates `fdfb490d` (the frontend half, merged 22:54, rebuilt 23:05), so the
   sentence seen was the old one; the **flag** is what no frontend change can fix, and it is still
   `True, True` in `server/press_api.py:110` at `2063143b`.
2. **T3 reproduced on the current build** (§3.3): a published presser leaves the Command Center, 0 `.gc-podium`
   after Close and after reload. The design fix is JR's (`PRESSER_HISTORY_PLAN`) — **built 2026-11-12, verified
   2026-11-16, §13.**
3. Low, for the record: a continuation round after an answer cost **4** press calls here, with three reporters in the
   room (`llm_usage` 344–347), and `MAX_ROUND_CALLS = 6` (`newsroom/press_room.py:56`) caps one round — so budget 4–6
   calls per extra round, not 1; and the round after a **No comment** is the cheapest way to keep a
   room alive — no coach call is made for a no-comment answer (`_answer_user`, `:917`).

### 9.5 P8-10 at the time of the presser walk — not advanced, and why that was overstated

The 409 needs one successful `POST /franchise/CAR/inbox` (`kind: GM_TALK`) first, and that path *attempts* an
inbox-voice model call (`engines/inbox/scan.py:66 start_thread` → `open_thread` → `voice.compose(...,
llm=voice.default_llm())`). That looked like spend outside the one press cast JR approved, so it was not taken in the
presser walk. **JR then authorised the inbox call, and §9.7 has the result: the 409 is exercised and the row is
closed.** §9.7 also corrects this paragraph's premise — a `GM_TALK` opening line falls back to a template whenever the
model misses the 4.0 s inbox budget, and a duplicate open is refused before any voice work, so the 409 itself needs
no model words at all.

### 9.6 Fixture, spend and cleanup — for the record

```text
$ tools/p8_scratch_franchise.sh drop
stopped :8011 (pid 2230853)
dropped mu_scratch_p808
$ ss -ltn | grep ":8011 "                 -> nothing listening on :8011
$ ps -eo args | grep "uvicorn server.api:app.*8011" -> none
$ select count(*) from pg_database where datname like 'mu_scratch_p808%' -> 0
$ tools/p8_scratch_franchise.sh status
db:       mu_scratch_p808 (missing)
server:   not running
```

`madden_mu2026` after the walk, unchanged from 22:46: `games` 272, `press_conferences` 32, `press_turns` 11,
`press_hands` 8, `llm_usage` 343, `inbox_threads` 5, `controlled_personas` 1, `gm_trade_negotiations` 0. This session
did not write the live registry: `data/franchises.json` read `sha256 1769903a1db0…2cbf` at 22:46 and at 23:02 (after
the walk). It changed at 23:05 to `user_teams: []` by `orchestrator-2` (M-0988), which is not this walk. No save, no
PC, no Madden.

**Evidence** (git-ignored, `/tmp/opencode/p8-09-presser/`): `evidence.json` (part 1: podium → start → pick → No
comment), `evidence2.json` (part 2: pick → end → edit → approve → history), `final-fixture-state.txt` (conference 65,
its turns/hands/attendees, the 7 `llm_usage` rows), `cast.py`, `walk.js`, `walk2.js`, and 24 PNGs —
`01`–`10` the first half and `1001`–`1014` the second, each state at `-1440x900` and `-900x900`.

### 9.7 P8-10 — the 409, exercised (2026-11-12 23:11–23:14, `p8-09-presser`)

JR authorised the inbox voice call for this after §9.5 ("You can spend the inbox voice model call for P810"). The row
needed one call and **none of its words**: the opening line fell back to the template on the 4.0 s budget, and the
409 refuses before any voice work — both measured below.

**Where.** A **separate copy** from the presser walk, because `p8-16-live-feel` holds the default fixture (M-0992):
`MU_SCRATCH_DB=mu_scratch_p810`, `MU_SCRATCH_PORT=8012`, `MU_SCRATCH_DIR=/tmp/opencode/p810` — the same script, a fresh
`pg_dump` of `madden_mu2026`, its own registry (`user_teams: ["CAR"]`) and its own uvicorn. Dropped afterwards (§9.7.3).
Every request went to `:8012`; nothing to `:8000` or any other host.

| Step | What happened | Verdict |
|---|---|---|
| Build a package | `#franchise-trade-machine?team=CAR`, partner **`AZ`** (shown as `ARI`), **Derrick Brown** ticked: `YOU SEND · 1 PLAYER, 0 PICKS`, **TALK TO THEIR GM** enabled. **EVALUATE TRADE** stays disabled with the receive side empty — the same asymmetry §4.1 recorded | PASS |
| Open a talk | `POST /api/franchise/CAR/inbox` **201**, body sent `{"kind":"GM_TALK","as":"GM","gm_team":"AZ","assets":{"players":[321],"picks":[]}}`; response thread **8** `GM_TALK` / `WAITING_JR`, counterpart **Hollis Lockhart**, `source_ref gm_talk:start:CAR:AZ:1`. The page moves to the inbox, which lists **Trade talks / HOLLIS LOCKHART · TRADE TALKS** and opens to `TRADE TALKS · SILAS JESSUP → HOLLIS LOCKHART · WAITING JR` with *"Hollis Lockhart: I'm listening. What did you have in mind?"* (pill **TEMPLATE**) and `MAKE AN OFFER / END THE TALKS` | PASS |
| **The 409** | The same package posted again: **409**, `{"detail":"a trade talk with AZ is already open"}`. The page renders the row's branch inside `[role="alert"]`: *"A talk with **ARI's** GM is already open."* + **OPEN THE INBOX**, which lands on the inbox with the thread above (`TradeMachineModule.tsx:336-346,372-378`) | **PASS (first press of this branch)** |
| League Talks | On a copy with no published CPU talks the section reads *"No CPU trade talks have been published this season yet."* — the correct empty state. The **published**-transcript case stays §4.3's five `madden_tune_p2h` talks | PASS (empty case) |
| Layout | `scrollWidth === innerWidth` at 1440 and 900 in all five states (machine, package, inbox, 409 note, inbox from the note). The only console entry is the browser's own `409 (Conflict)` resource line, which the page handles — no page error | PASS |

#### 9.7.1 Spend, and the two findings it turned up

- **The call was issued once and none of its words were used.** The `:8012` server log reads
  `[inbox] model past the 4.0s budget, using the template` then `[inbox] GM_TALK reply: template (no message; 4.0s)`:
  `voice.call_with_budget` (`engines/inbox/voice.py:101`, budget `INBOX_LLM_BUDGET_S = 4.0`, `:37`) abandoned the call
  and used the kind's template. The second POST spent **nothing** — a duplicate is refused in
  `store.create_thread` before `voice.compose`.
- **`llm_usage` gained 0 rows** (`343 → 343`, no `source = 'inbox'` row anywhere) — which is finding 1, not a zero
  spend.
1. **Inbox model calls are never written to `llm_usage`. FIXED in `366ffebc` (2026-11-13), §13.** `engines/gm_llm.make_llm` returns `GeminiText`, which
   counts every call in a `db.llm_usage.UsageMeter` and writes it only from `flush()`; nothing under
   `engines/inbox/` or `server/inbox_api.py` calls `flush()` (or `record()`). Measured: a call was provably issued
   (the budget line above) and no row appeared; the live `madden_mu2026` has **no** `source = 'inbox'` row at all
   (its sources are newsroom 133, scout_report 128, gm_persona 32, press 21, agent_wire 15, agent_memory 14). Every
   cost report therefore under-counts the inbox. **Fix shape:** flush the meter at the request boundary
   (`start` / `reply` / `detail` in `server/inbox_api.py`), or take the `generate_text(..., return_usage=True)` route
   that logs each call. **Acceptance:** one inbox POST and one reply each leave an `llm_usage` row with
   `source = 'inbox'` and the tokens the client reported.
2. **The GM's opening line is the template on this box because the call misses the 4.0 s budget. ANSWERED by JR
   the same night: 10.0 s (`dc961851`), §13.** `[inbox] model
   past the 4.0s budget` was printed on the real opening reply, so every trade talk here started with *"I'm
   listening…"* rather than the GM's own words. The 4.0 s figure came from P1-09's spike (p50 1.99 s, p95 2.46 s,
   max 2.50 s on a filled CONTRACT prompt). This is what P8-16 is measuring (`p8-16-live-feel`, M-0992) — **handed
   there rather than called a defect here**; if it reproduces, the product's first GM line is always a placeholder.
   **JR's call the same night:** the budget is now **10.0 s** (`engines/inbox/voice.py:37`, `dc961851`, with
   `tests/test_inbox_voice.py` and the spec's voice bullet), so the next walk is the test of whether 10 s is enough
   on this PC — the observation above stands as the reason, not as the current limit.

#### 9.7.2 What P8-10 now proves

All four of the row's steps have been exercised: the package builder (§4.1, re-confirmed here), a talk opened through
the UI (201 above), **the 409 with its conflict note and inbox link** (above), and a published transcript read (§4.3,
`madden_tune_p2h` read-only). The row is ticked on that evidence; the only thing this copy adds is that its own League
Talks section is honestly empty.

#### 9.7.3 Cleanup

```text
$ MU_SCRATCH_DB=mu_scratch_p810 MU_SCRATCH_PORT=8012 MU_SCRATCH_DIR=/tmp/opencode/p810 \
    tools/p8_scratch_franchise.sh drop
stopped :8012 (pid 2304450)
dropped mu_scratch_p810
$ ss -ltn | grep ":8012 "                    -> nothing
$ select count(*) from pg_database where datname like 'mu_scratch_p810%' -> 0
```

`madden_mu2026` unchanged: `llm_usage` 343 (so the inbox call added no row there either), `inbox_threads` 5,
`gm_trade_negotiations` 0, `press_conferences` 32, `games` 272. The live registry was not written by this session.
`:8011` and `mu_scratch_p808` were never touched — they belong to `p8-16-live-feel` for the length of its walk.

**Evidence** (`/tmp/opencode/p8-09-presser/p810/`): `evidence.json` (both POSTs with their request and response
bodies, the five states' overflow numbers), `evidence2.json`/`evidence3.json` (the GM talk opened in the inbox, the
League Talks empty state), and 18 PNGs — six states at `-1440x900` and `-900x900`.

---

## 10. P8-16 addendum — the GM-negotiation offer path, with the live model (`p8-16-live-feel`, 2026-11-12 23:12–23:31 EST) → **feel PASS; the inbox's own offer path is blocked (10.7)**

§2 measured the inbox draft parser and §3/§9 the presser. This is the piece P8-16 still listed as unexercised: **a
trade talk with a real GM reply — its latency, its voice, whether it restates the assets and whether it reads as a
negotiation.** It was driven twice: through the **inbox** ("Talk to their GM" → Make an offer), which is where the
row's "GM-negotiation offer path" lives, and through the **Front Office Negotiate card** (`#debug`), where
`engines/gm_negotiation` is reachable with a two-sided package.

**Where and how.** `tools/p8_scratch_franchise.sh up` at 23:12 copied `madden_mu2026` into `mu_scratch_p808` (216
tables, schema head `2027_02_30_fact_gate`), wrote `/tmp/opencode/p808/franchises.json` (`user_teams: ["CAR"]`) and
started a second uvicorn on `:8011`; CAR controlled / CHI not, CAR inbox 200 / CHI 403, GM take-control held (Silas
Jessup). The built site hardcodes its API host to `:8000` (`Mu_Network/src/api.ts:3`), so every request was rewritten
to `:8011` and any other host aborted; **no request left for `:8000`**. Driving pass at 1440×900; the 900×900 pass
re-opened the same transcript read-only, so no turn was spent twice.

**The budget moved mid-walk.** JR changed `INBOX_LLM_BUDGET_S` 4.0 → 10.0 s at 23:24 (`dc961851`, relayed in
M-1002), so the fixture server was restarted on the same DB and registry (`down` + `up`) and the inbox talk was
measured again under the new constant. Both readings are kept: they are the same call under two budgets, and the
comparison is the point.

### 10.1 The inbox GM talk — two turns, and the offer path cannot complete a deal

`ATL` (Beth Novak), opened from `#franchise-trade-machine?team=CAR` by ticking a CAR player, choosing ATL and pressing
**Talk to their GM** (`POST /api/franchise/CAR/inbox` 201, thread 8), then **Make an offer** twice:

| turn | what JR sent | the GM's answer (source) | `POST …/reply` |
|---|---|---|---|
| open the talk | — | *"I'm listening. What did you have in mind?"* (**TEMPLATE**; the model call missed the 4.0 s budget) | 5,913 ms |
| offer 1 | CB Chau Smith-Wade 73 | **REJECT**, **TEMPLATE**: *"Beth Novak: That doesn't move the needle for us. I can't find a version of this that works (roster: ATL 66 > 53; shape: one or two picks for a player)."* | 3,910 ms |
| offer 2 | FS Isaiah Simmons 73 | **REJECT**, **LLM**: *"I appreciate you circling back, but this still doesn't line up with what our models and cap projections need. I'm going to pass. The fit simply isn't there for us right now."* | 3,366 ms |

Both offers were refused for the **same reason, and it is structural:** the inbox's `trade_assets` form has no receive
side, so `engines/inbox/kinds/gm_talk.py:_legs` puts every listed asset on JR's side and the deal has nothing coming
back. `gm_trade_engine.classify_shape` requires two sides in season (RENTAL: "one or two picks for a player"; a
picks-only package: "a pick-for-pick trade isn't an in-season shape"), and `engines/gm_negotiation.edits` can only
add/swap/drop **JR's** assets — the GM can never return a player. So **no offer JR can type into that form is legal in
season**, which is why the transcript is two refusals rather than a negotiation. `engines/inbox/kinds/gm_talk.py:118`
claims "the GM counters for his own side"; `edits()` cannot do that (10.7 F1).

Second fixture, after the budget change (`BUF`, Silas Tremblay, thread 9, 1440×900): the opening line is now the
model's — *"The models suggest there is enough common ground to open discussions between our front offices. I am
willing to listen, provided the proposals are grounded in sound data and neither of us wastes the other's time."*
(model 7.0 s) — and the reply to one offered player (WR Ainias Smith 69) is a voiced refusal that still speaks the
engine's internal taxonomy: *"We are close, but I cannot find a version of this framework that works for us. **The
shape of moving one or two picks for a player** does not align with our current roster requirements, so this is a
rejection."* (model 3.1 s, `POST` 4,567 ms).

### 10.2 The Negotiate card — a real two-turn negotiation, agreed

`CAR → CHI` (Xavier Crenshaw, week 2), two-sided packages through
`POST /api/debug/front-office/negotiations` on the scratch server (the card the `franchise_api` docstring points to:
"trades are made on the Front Office Negotiate card"). JR's notes rode along, so the GM answered them:

| turn | JR's offer (with a note) | the GM's reply (LLM) | request |
|---|---|---|---|
| 1 | FS Isaiah Simmons 73 → CHI for CB Jaylon Jones 69 · *"I need corner help. Simmons is a starting-calibre safety for you and I'll take Jones and the contract."* | **COUNTER / HOLD**: *"There is... an eighty percent chance Simmons doesn't move the needle for us. Give me Akayleb Evans instead, and attach that 2027 sixth-rounder to hedge the downside. On the high end Evans locks down the boundary; on the low end, I hold the pick."* → **CAR sends CB Akayleb Evans 71 + 2027 R6, CHI sends CB Jaylon Jones 69** | 4,560 ms |
| 2 | DT Cam Jackson 70 → CHI for Jones · *"Fair enough — Jackson instead of Simmons. Same corner coming back."* (the page also shows the engine's own refusal of JR's package: `shape: swap of unlike positions (DT for CB)`) | **COUNTER / HOLD**, same package, same position: *"There is a sixty percent probability Evans gives us meaningful snaps on the high end, but on the low end, I need coverage. Keep Jackson out of it. Send me Evans and your 2027 sixth for Jaylon Jones, or we hold."* | 2,187 ms |
| accept the counter | — | **AGREED** — *"JR accepted the GM's counter"*, proposal **#1** APPROVED for the league office, patience ●○○ kept on the card | 4,579 ms (both GMs' rationale: 1,264 in / 209 out) |

That reads as a negotiation: a stated position (a corner, Evans, and a sixth to hedge), a refusal of JR's substitute,
and an unchanged ask after a turn away — the second reply is not a re-render of the first. The card shows each turn's
legs in both directions, JR's own surplus and the failed check, and never the GM's surplus.

**Screenshots** (`/tmp/opencode/p8-16-live-feel/shots/`, JPEG): `trade-machine-package-1440x900`,
`inbox-after-open-1440x900`, `inbox-thread-open-1440x900`, `inbox-turn1-counter-1440x900`, `inbox-turn2-1440x900`,
`trade-machine-409-1440x900`, `inbox-list-900x900`, `inbox-thread-900x900`, `debug-negotiate-card-1440x900`,
`debug-negotiate-card-900x900`, `debug-negotiate-viewport-{1440x900,900x900}`, plus the post-restart
`remeasure-package-1440x900` and `remeasure-turn1-1440x900`.

### 10.3 Latency, against the P1-09 constants

| surface | turn | model call (server) | page click → render |
|---|---|---|---|
| inbox, 4.0 s budget | open the talk | **past 4.0 s → template** | 5,913 ms |
| inbox, 4.0 s | offer 1 → REJECT | 2.0 s | 3,910 ms |
| inbox, 4.0 s | offer 2 → REJECT | 2.1 s | 3,366 ms |
| inbox, 10.0 s | open the talk | 7.0 s | 8,710 ms |
| inbox, 10.0 s | offer → REJECT | 3.1 s | 4,567 ms |
| Negotiate card (no reply budget) | offer 1 → COUNTER | 4,560 ms whole request (1 call) | — |
| Negotiate card | offer 2 → COUNTER | 2,187 ms | — |
| Negotiate card | accept → AGREED + rationale | 4,579 ms (1 call) | — |

The GM-reply model calls are **2.0, 2.1 and 3.1 s** — p50 **2.1 s**, max 3.1 s — so they still sit where P1-09
measured them (p50 1.99 s, p95 2.46 s), with one turn over that p95. The **opening** line is the outlier at **7.0 s**:
under the old 4.0 s budget it fell back to *"I'm listening. What did you have in mind?"* every time, which is exactly
what M-0999 H2 saw; at 10.0 s it gets its words. Page round trip adds ~1.4–1.6 s over the model call (engine work
plus three follow-up GETs). The Negotiate card carries no reply budget (`timeout=None`), so its 4.6 s first turn is
what one cold call costs when nothing cuts it off.

**P1-10 press constants: not re-measured here** — a presser needs a `press_room.schedule_week` cast and `p8-09-presser`
had already spent one (M-0989/M-1002); a second cast was not authorised and would duplicate its spend.

### 10.4 Voice and numbers

- **In character?** Yes on both surfaces. Two different GMs sound like different people (Crenshaw: hedging and
  percentages; Tremblay: "neither of us wastes the other's time"), and the inbox voice keeps the GM's register.
- **Restates the assets correctly?** Yes: the counter names *Akayleb Evans* and *2027 sixth-rounder* exactly as the
  engine's package has them (CB Evans 71 + 2027 R6 for CB Jaylon Jones 69), and no reply ever quotes a surplus or a
  dollar value (the card shows JR's surplus, the GM's is never exposed).
- **Invents a number?** Yes, and it is worth a line: *"an eighty percent chance Simmons doesn't move the needle"* and
  *"a sixty percent probability Evans gives us meaningful snaps"*. The fact sheet (`gm_rationale.build_fact_sheet`)
  carries no probability field, so those percentages are the writer's rhetoric, not a restatement. Nothing contradicts
  a fact, but a reader could take them as real.
- **Reads as a negotiation rather than a template?** On the Negotiate card, yes (10.2). In the inbox, no — because
  every offer it can send is illegal in season (10.1), so the transcript is two refusals; and when the model does
  write, it repeats the engine's taxonomy ("the shape of moving one or two picks for a player") in the GM's mouth.

### 10.5 Spend

`llm_usage` in the scratch database, before it was dropped: **3 rows**, all `source = gm_negotiation`,
`model = gemini-3.8-flash`, **4,625 in / 332 out** — 1,717/66 (offer 1's counter), 1,644/57 (offer 2's counter),
1,264/209 (the agreement's rationale). Nothing else in the database gained a row apart from the fixture writes listed
in 10.7.

**The inbox path's calls are not recorded anywhere.** Five were issued — `[inbox] model past the 4.0s budget, using
the template`, two `[inbox] GM_TALK reply: model (2.0s)` / `(2.1s)`, then `model (7.0s)` and `model (3.1s)` — and
`llm_usage` gained **0** rows. `engines/gm_llm.make_llm` returns a metered `GeminiText`, but the meter only writes
from `flush()`, and nothing under `engines/inbox/` or `server/inbox_api.py` flushes (contrast
`server/debug_api._negotiation`, which does). `madden_mu2026` has no `source='inbox'` row at all, so this is not the
fixture: every cost report under-counts the inbox by every call it makes. `p8-09-presser` reached the same finding
independently (M-0999 H1) and routed it to `audit-queue`; this is the second measurement.

### 10.6 What was not exercised, and why

- **The presser.** P8-09's eight steps (including `No comment` and `That's all, thanks`) are `p8-09-presser`'s
  evidence at `2063143b`/`60236751`; a second walk would need a second cast, which was neither authorised nor useful.
  §9 stands unchanged.
- **The inbox draft parser / a contract reply.** Proven by `check-d` (§2 of `LIVE_LEAGUE_CHECKS_2026-11-12.md`,
  1.9 s); re-driving it here would have spent another inbox-voice call for a number already recorded. What I did read
  is the inbox's own rendering: the GM-talk thread shows its options (`MAKE AN OFFER` / `END THE TALKS`) and the
  transcript at both widths.
- **A trade agreed through the inbox.** Not possible today (10.1). That is the one thing P8-16's row still owes, and
  it is a product fix, not a measurement.
- **The `#debug` card's `Walk away` / `Edit the counter` buttons.** Not pressed — the negotiation ended in AGREED.

### 10.7 Tickets (found here, not this session's to fix)

- **F1 [MED] — the inbox's "Make an offer" can never be a legal in-season deal.** `engines/inbox/kinds/gm_talk.py:_legs`
  sends every listed asset from JR to the GM; `engines/gm_negotiation.edits` only adds/swaps/drops JR's assets, so the
  GM cannot send a player back; `engines/gm_trade_engine.classify_shape` then refuses every one-sided package in
  season. Repro: `POST /api/franchise/CAR/inbox` (GM_TALK, `gm_team`) then
  `POST …/inbox/{id}/reply {"option_id":"MAKE_OFFER","payload":{"players":[2339],"picks":[]}}` → the thread's turn
  stores `REJECT` with `shape: one or two picks for a player`, and a picks-only package gets `a pick-for-pick trade
  isn't an in-season shape`. **Fix shape:** give the form a receive side (the Trade Machine already knows both sides
  of the package it sends), or have `gm_talk` build the deal from the inbox thread's stored intent.
  `engines/inbox/kinds/gm_talk.py:118`'s own docstring says "the GM counters for his own side"; `edits()` cannot do
  that, so either the docstring or the form is wrong. The spec's §3.3f line is accurate about the direction and silent
  on the missing return side — it needs the fix no more than the code does.
- **F2 [MED] — in-season roster legality disagrees with the game's own limit.** `engines/gm_trade_engine.py:43` has
  `ROSTER_MAX_IN_SEASON = 53`; `transactions_engine.ROSTER_LIMIT` (the number the roster API reports and signings use)
  is **65**, and this franchise's CAR carries **65 active + 11 practice squad**. Consequence measured above: every
  package that brings a player in is refused `roster: <TEAM> 66 > 53` (`check_legality`'s `roster` entry), which is a
  second, independent reason the in-season trade paths cannot finish on `madden_mu2026`. Either the limit is 65 or the
  roster source must exclude the spots Madden doesn't count.
- **F3 [MED] — inbox model calls never reach `llm_usage`** (10.5). Also `p8-09-presser`'s H1; one fix covers both.
  Acceptance: one `POST /inbox` and one reply each leave a row with `source='inbox'`.
- **F4 [LOW] — the GM reads out internal check strings.** `gm_negotiation.template_message` puts `reasons` into the
  fallback line ("roster: ATL 66 > 53; shape: one or two picks for a player"), and the *model* path is given the same
  reasons and paraphrases them ("the shape of moving one or two picks for a player"). The UI badges the first case
  TEMPLATE, which is honest, but neither sentence belongs in a GM's mouth; map the reasons to plain phrases before
  they reach `gm_message`.
- Not a ticket, observed: `tools/p8_scratch_franchise.sh up` truncates `server.log` (`start_server` uses `>`), so a
  `down`/`up` cycle loses the previous run's evidence — copy the log before restarting (as this walk did for the
  post-restart lines).

**JR's decisions on F1/F2, 2026-11-13** (recorded here so the builder and the auditor read the same words; nothing
below is open):

1. **F1 is fixed two-sided.** The trade talk must let JR say what he wants back: each asset carries `from`/`to`,
   `gm_talk._legs` honours the direction, and the GM's counter may add or drop from either side (`edits()` already
   knows how to drop the GM's non-core asset). The inbox trade form gets a receive side.
2. **"Talk to their GM" sends the first offer.** `gm_talk.start` uses `body["assets"]` to open the negotiation
   (one POST, one model call) instead of opening an empty talk, and the thread's Make-offer form seeds from the last
   package.
3. **The offer form becomes the `#debug` card's shape** — a two-column checklist of both teams' players and picks with
   the why-not reasons, not the free-text id boxes. JR's own surplus may be shown as the card shows it; the GM's
   surplus never is.
4. **F2 is 65.** `ROSTER_MAX_IN_SEASON` becomes `65`, the game's own limit and `transactions_engine.ROSTER_LIMIT`,
   not 53.

### 10.8 Fixture writes, teardown and isolation

**Bring-up and the restart** (the recipe is `docs/reference/P8_SCRATCH_FRANCHISE.md`):

```text
$ tools/p8_scratch_franchise.sh up                      # 23:12
copying madden_mu2026 -> mu_scratch_p808 (pg_dump | psql, no CREATE DATABASE ... TEMPLATE)
mu_scratch_p808: 216 tables, schema_migrations head = 2027_02_30_fact_gate
registry: /tmp/opencode/p808/franchises.json (active 1287775425, db mu_scratch_p808, user_teams [CAR])
:8011 up (pid 2301469), log /tmp/opencode/p808/server.log
take-control: already held -> {"already": [{"role": "GM", "id": "5", "name": "Silas Jessup"}]}
check:    CAR user_controlled=True, CHI user_controlled=False, CAR inbox=200, CHI inbox=403
$ tools/p8_scratch_franchise.sh down && tools/p8_scratch_franchise.sh up   # 23:24, to pick up the 10.0 s budget
stopped :8011 (pid 2301469)
:8011 up (pid 2369625)                                  # same DB, same registry
```

The restart truncates `server.log` (`start_server` uses `>`), so the pre-restart lines quoted in 10.1 were read before
it and the post-restart file is kept as evidence.

**Writes, all in `mu_scratch_p808`:** one `GM_TALK` thread per fixture (threads 8 and 9) with their messages, two
`gm_trade_negotiations` rows (1 = the inbox talk with ATL, 2 = the Negotiate card with CHI) and their 9 turns, one
`gm_trade_proposals` row and one `franchise_pending_moves` TRADE row from the agreement, and the 3 `llm_usage` rows.
Nothing else moved.

```text
$ tools/p8_scratch_franchise.sh drop
stopped :8011 (pid 2369625)
dropped mu_scratch_p808
$ ss -ltnp | grep ":8011 "                                  -> nothing on :8011
$ select count(*) from pg_database where datname like 'mu_scratch_p808%' -> 0
$ rm -f /tmp/opencode/p808/franchises.json{,.lock}          -> registry gone
```

**Live state, before and after (identical):** `madden_mu2026` — `games` 272, `press_conferences` 32, `press_turns` 11,
`press_hands` 8, `llm_usage` 343, `inbox_threads` 5, `inbox_messages` 7, `controlled_personas` 1,
`gm_trade_negotiations` 0, `gm_trade_proposals` 0, `franchise_pending_moves` 0; `:8000` answers 200;
`data/franchises.json` still `user_teams: []` with `db: madden_mu2026`. No save, no PC, no Madden.

**Evidence** (`/tmp/opencode/p8-16-live-feel/`): `p816-evidence.json` (both widths, every request and body, the
per-turn timings and transcripts), `debug-talk.json` + `debug-accept.json` (the Negotiate card's three requests),
`remeasure.json` (the post-restart inbox talk), `debug-shots.json`, `server.log.after-restart`, the harnesses
(`p816.js`, `debugshots.js`, `remeasure.js`, `debug_talk.py`) and the shots listed in 10.2.

---

## 11. P8-16 addendum 2 — the presser's latency, measured live (`p8-16-live-feel`, 2026-11-12 23:47–00:05 EST) → **PASS for feel; one number reconstructed (11.3)**

§9 counted the presser's calls and tokens but never timed a step, so P8-16's "P1-10's press constants still hold in
the real UI" was an assumption. This section times a presser on the real page.

**Where.** A fresh `tools/p8_scratch_franchise.sh up` (23:47; a copy of `madden_mu2026`, `/tmp` registry
`user_teams: ["CAR"]`, `:8011`, started with `NEWSROOM_AUTO_LOCAL_WAKEUP=0` so approving could not start a
beat-swarm article run). The copy carries check-d's played week 1, so CAR's week-1 game is real (**game 8, CAR
27–30 CHI, `COMPLETED`** — no fabricated score this time). `schedule_week(cur, 2026, 1)` was narrowed to that game
with `llm=None` (rows only), giving conference **65** `USER` `SCHEDULED` with 3 seated reporters and **0 hands**, so
the page's *Start the presser* click is the first model round. Everything ran at 1440×900 against `:8011`; no request
left for `:8000`.

### 11.1 The walk, step by step

| step | click → the next state rendered | the POST | model calls | tokens in / out |
|---|---|---|---|---|
| **Start the presser** (drafts the first round of hands) | **7,982 ms** | `POST /press/65/start` 200, **7,184 ms** | **6** | 225,562 / 768 |
| **Pick a reporter** | **850 ms** | `POST /press/65/pick` 200, **163 ms** | 0 | — |
| **Answer** (the next round is generated inside this request) | **7,911 ms** | `POST /press/65/answer` 200, **7,150 ms** | **3** | 113,220 / 458 |
| **That's all, thanks** | **848 ms** | `POST /press/65/end` 200, **63 ms** | 0 | — |
| **Approve and publish** (three verdicts) | ≈ **5.4 s** (11.3) | `POST /press/65/approve` 200 | **3** | 1,537 / 414 |

Conference 65's own row: **12 calls, 340,772 in / 1,522 out**, `CLOSED`, `end_reason SUBJECT_ENDED`, 4 turns. Two
observations worth a line:

- **A third of the wall time is not the model.** The start's six calls flush in two batches (3 by 04:49:12, 3 by
  04:49:15 — ~0.5 s each), yet the POST takes 7.18 s: the rest is assembling six ~37.6K-token prompts and the writes.
  The answer's POST is 7.15 s for three calls. So `round wall ≈ 2–2.5 × model time` here.
- **A pick is free and an end is nearly free** (163 ms, 63 ms) because the next round's questions were already
  generated by the answer call; that is the mechanism §9.1 described, seen from the latency side.

**Per call**, the rounds divide to ≈ **1.2 s** (start, 7.18 s / 6) and **2.4 s** (answer, 7.15 s / 3), and the three
verdicts sit **5.2 s** apart between the first and last flush (~1.7 s each). P1-10's spike measured **p50 2.251 s,
p95 3.324 s** per call (min 1.403, max 3.593) over an 83-call full conference; every live figure above is inside
that range, and the 111.1 s full-presser wall P1-10 recorded is 83 calls of the same work.

**Feel, and the numbers in it.** The two questions quote the box score correctly: *"Coach, your offense ran for 219
yards today, but you converted just 2 of 14 third downs and turned the ball over three times. What broke down in
those critical passing situations?"* (Alicia Gallagher) and the follow-up *"Coach, building on the turnover issues,
Bryce threw two interceptions and had a fumble today. What did you see from his decision-making in those moments?"*
(Camila Pruitt, kind `REACT` — the multi-round behaviour §9.1 documented). My answers were accepted as written;
the drop from question to answer to the review screen never showed a spinner longer than the numbers above.

### 11.2 What was spent, and the one wasted run

`llm_usage` in the scratch database gained **18 `press` rows, `gemini-3.8-flash`, 566,334 in / 2,290 out** — because
the first harness run was cut short by my own settle predicate (it treated the answer's "Hands going up…" state as
done and closed the browser mid-round, which still cost that round's **6 calls / 226,015 in**). The second run resumed
the same conference and produced 11.1's numbers. Nothing outside the 12 calls the conference records is spend the
walk needed; the wasted half is disclosed here rather than folded in.

### 11.3 The one reconstructed number

**Approve.** Its POST returned 200 and the conference closed (`CLOSED`, `SUBJECT_ENDED`, verdicts stored), but the
same settle predicate did not recognise the published state, so the harness recorded no click→settled figure before
it stopped. The three verdict calls are in `llm_usage` at 04:50:45.9 / 49.2 / 51.2, one flush each, so the click
waited **≈5.4 s** (5.2 s between the first and last call plus the response). It is reconstructed from those rows, not
timed by the page, and is marked as such.

**Not re-measured here:** the *opponent's* (AGENT) podium, the `No comment` branch (its round is generated the same
way as the answer's, and §9.3 pressed it), and the history link (`GET /press/history` defaults to the **current**
league week — week 2 — so a week-1 conference correctly returns `[]`; §9.3's history check ran while its conference
was the current week's).

### 11.4 Evidence and teardown

Shots (`/tmp/opencode/p8-16-live-feel/shots/`): `presser-gc-podium-1440x900`, `presser-live-hands-1440x900`,
`presser2-question-1440x900`, `presser2-review-1440x900`; harnesses `presser.js` / `presser2.js` and their JSON
(`presser2.json`, plus the first run's partial log). No screenshot of the published state exists because the panel
leaves the Game Center once the presser is approved (that is T3, §9.4's finding, not this walk's).

```text
$ tools/p8_scratch_franchise.sh drop
stopped :8011 (pid 2443672)
dropped mu_scratch_p808
$ ss -ltnp | grep ":8011 "                                  -> nothing on :8011
$ select count(*) from pg_database where datname like 'mu_scratch_p808%' -> 0
$ rm -f /tmp/opencode/p808/franchises.json{,.lock}          -> registry gone
```

`madden_mu2026` before and after: `games` 272, `press_conferences` 32, `press_turns` 11, `press_hands` 8,
`llm_usage` 343, `inbox_threads` 5, `controlled_personas` 1, `gm_trade_negotiations` 0, `franchise_pending_moves` 0;
`:8000` answers 200; `data/franchises.json` still `user_teams: []`.

---

## 12. P8-16 addendum 3 — the re-walk after `366ffebc`: the inbox trade talk closes a deal (`p8-16-live-feel`, 2026-11-13 04:40–04:44 EST) → **PASS; P8-16 is ☑**

§10 found that the inbox's own "Make an offer" could never conclude an in-season trade (F1: a one-sided form; F2: a
53-man roster limit against the game's 65; F3: the inbox's model calls never reached `llm_usage`). `fix-gm-talk-offer`
fixed all three in **`366ffebc`** and `audit-cp` closed them at that sha (M-1061, M-1067). This section is the live
browser re-walk the auditor asked for, on a fresh fixture with the **model on**.

**Where.** `tools/p8_scratch_franchise.sh up` at 04:40 (a fresh copy of `madden_mu2026`, `/tmp` registry
`user_teams: ["CAR"]`, `:8011`, `NEWSROOM_AUTO_LOCAL_WAKEUP=0`). `Mu_Network/dist` (built 04:36) already carried the new
form — the bundle has `trade-assets`, `Check my side` and the two-sided "Talk to their GM". Both talks were opened from
the **Trade Machine** (audit-cp's advice: an *incoming* proposal still hits their N1), at 1440×900, and read back at
900×900.

### 12.1 Talk 1 — an opening offer that is accepted (ATL, Beth Novak)

Ticked **CAR's 2027 R6** and **ATL's Kyle Pitts (TE 81)**, pressed **Talk to their GM** →
`POST /api/franchise/CAR/inbox` **201** with both legs. The thread opens **already negotiated** (the new
`start_turn`), and the deal is done:

> **You:** *Offer: CAR sends 2027 R6 (CAR); ATL sends player 1989*
> **Beth Novak:** *Deal. Send the paperwork over and let's get it filed right away.*

Thread `CLOSED`; negotiation 1 **AGREED** ("the GM accepted JR's offer"); proposal **#1 APPROVED**, flags
`negotiated:1` + `release:CAR:Maema Njongmeta`; pending move **#1** `{send: {picks: [2027 R6]}, receive: {players:
[1989]}}`. Model call 1.6 s.

### 12.2 Talk 2 — a counter, answered through the new checklist, accepted (CHI, Xavier Crenshaw)

Ticked **Ainias Smith (WR 69)** and **Scott Miller (WR 70)**, **Talk to their GM** (POST 201, **4,252 ms**
browser-side). The GM **COUNTERed**:

> **Xavier Crenshaw:** *We're close. From an asset and value standpoint, here's where we'd get it done (add WR John
> Metchie III 73, 2027 R7 (CAR); take off WR Ainias Smith 69): you get WR Scott Miller 70, we get WR John Metchie III
> 73, 2027 R7 (CAR).*

with the options **MAKE AN OFFER / ACCEPT THEIR COUNTER / END THE TALKS**. **Make an offer** opened the two-column
checklist **seeded from his counter** — *You send (CAR): WR John Metchie III 73 · 26 · $1.89M 1y, 2027 R7 (CAR)* and
*You get (CHI, Xavier Crenshaw): WR Scott Miller 70 · 29 · $1.07M 1y* — and submitting it unchanged got
`POST …/inbox/9/reply` **200** in **4,878 ms** and the agreement:

> **You:** *Offer: CHI sends player 1689; CAR sends player 1674; CAR sends 2027 R7 (CAR)*
> **Xavier Crenshaw:** *We can do that. Send it over and we'll get it through on our end.*

Four turns (OFFER, COUNTER, OFFER, ACCEPT), thread `CLOSED`, negotiation 2 **AGREED**, proposal **#2 APPROVED**
(`negotiated:2`), pending move **#2** `{send: {players: [1674], picks: [2027 R7]}, receive: {players: [1689]}}`.

### 12.3 F3, live

`llm_usage` in the scratch database, new rows: **3, all `source = 'inbox'`, `gemini-3.8-flash`** — 312/21, 523/91,
430/24 (1,265 in / 136 out), and the server log's own lines `[inbox] GM_TALK reply: model (1.6s)` / `(1.9s)` /
`(1.9s)`. Before the fix the same walk wrote nothing (10.5); the two now agree call for call.

### 12.4 What the re-walk adds, and what it does not

- **F2's 65-man release is real in the page's own path:** proposal #1 carries `release:CAR:Maema Njongmeta`, because
  CAR sits at 65 and taking Pitts back put it at 66 — the refusal §10 measured is now a release instead.
- **The transcript reads as a negotiation**, not a template: a counter that names a different player and a pick, and
  an agreement that mirrors it.
- **JR's line, and why it says "player 1989":** that is N4's own form, as `parse.draft_summary` documents it — the
  summary has no cursor, so it names both clubs and the pick but a player by id. A polish item, not a defect, and a
  GM's line never does it.
- **Not exercised:** **ACCEPT THEIR COUNTER** (the form path accepted instead, which is stronger evidence for F1, so
  the button stays untried), and the *incoming proposal* path audit-cp's N1 covered — N1's original defect at
  `5ba38f22`, its two follow-ups (N1-R1, the linked proposal's assets freed whatever its status; N1-R2, the linked
  engine proposal left `PROPOSED` after agreement) at `2beda8f9` (M-1165) — and not re-walked here.
- **The three questions audit-cp put to JR** (relayed on the board): **Q1** the typed `Check text` draft **does**
  build two-sided legs (`a891bf3b`), but its phrase half (`Q1-F`, LOW-MED) is open — "a 2027 fourth" resolves to
  either club's R4 and an any-word name match pulls a second player off JR's own roster (M-1131) — and the draft
  `Send` (`InboxModule.tsx:736`) still sends whatever the draft holds; **Q2** queued deals **do not** count toward
  the 65-man check — the confirm-time recheck is the safety net; **Q3** the **server did not** enforce one asset each
  way when this walk ran: only the checklist form did (M-1131, OPEN MED). The one-sided refusal landed in
  **`2beda8f9`** — `gm_negotiation._engine_assets` raises `400 SIDES_MESSAGE` before any negotiation row or turn is
  written, and `counter_options.consider` requires both clubs — and `audit-h2` closed Q3 there (M-1165).
  **N1's original defect, N2, N4, N5 and the two nits are fixed at `5ba38f22`**, N4 included.
- **Correction (2026-11-13, `fix-closeout-docs-b`):** this section, as first committed at `3bf8191f`, claimed "Q3
  the offseason form requires one asset each way, which the client already enforced" and "N1–N5 … fixed at
  `5ba38f22` … nothing from that recheck is open". Both were wrong. The code at `3bf8191f` contradicted the first
  (`gm_negotiation.py:533` had no one-sided refusal; `:128` let a counter drop a club) and M-1131 said so the same
  night; Q3 needed and got a server fix in `2beda8f9`, with N1-R1/N1-R2 in the same commit.

### 12.5 Evidence and teardown

Shots (`/tmp/opencode/p8-16-live-feel/shots/`): `re-walk-trade-machine-1440x900`, `re-walk2-trade-machine-1440x900`,
`re-walk2-opened-1440x900` (the counter and its three options), `re-walk2-offer-form-1440x900` (the checklist seeded
from the counter), `re-walk2-reply-1440x900` (the four-turn transcript), `re-walk2-closed-talk-1440x900` (talk 1's
deal), `re-walk2-talk-900x900`. Harnesses `rewalk.js`, `rewalk2.js`, `rewalk900.js`; JSON `rewalk2.json`.

```text
$ tools/p8_scratch_franchise.sh drop
stopped :8011 (pid 2961251)
dropped mu_scratch_p808
$ ss -ltnp | grep ":8011 "                                  -> nothing on :8011
$ select count(*) from pg_database where datname like 'mu_scratch_p808%' -> 0
$ rm -f /tmp/opencode/p808/franchises.json{,.lock}          -> registry gone
```

`madden_mu2026` before and after: `games` 272, `press_conferences` 32, `llm_usage` 343, `inbox_threads` 5,
`inbox_messages` 7, `controlled_personas` 1, `gm_trade_negotiations` 0, `gm_trade_proposals` 0,
`franchise_pending_moves` 0; `:8000` answers 200; `data/franchises.json` still `user_teams: []`. No save, no PC, no
Madden.

---

## 13. Later fixes — the findings above that have since been closed (2026-11-16, `builder-24`)

This section is a correction, not a new walk: the measurements above stand as they were taken on 2026-11-12, and
every row here was re-read against current `main` (`202b6adc`) offline — no browser, no PC, no live database write.
It exists because §1, §3.2, §3.3, §9.4 and §9.7.1 still read as open defects that no longer are.

| Where it was recorded | Finding | State now, and what closed it |
|---|---|---|
| §3.2, §9.4 item 1 | The approve flags are a lie: `_start_close_and_wakeup` returned `True, True` whatever happened | **FIXED `de61ea1c`.** Each flag is set only when its part ran: `effects_started` when `close_effects` returned, `wakeup_started` when `maybe_start_team_wakeup` returned true (a refusal is `false`). `server/press_api.py:93` (`PRESS_EFFECTS_WAIT_S = 10.0`), `:96` (`_EffectsRun`), `:111` (`_start_close_and_wakeup`), `:223` (`approve_press`, which also returns the new `effects_note`). A failure or an unfinished part is named in `effects_note` and logged as `[press] <id>: …` |
| §3.2 | The approve notice names a wakeup that may not be running | **FIXED earlier, M-0979 T2 `fdfb490d`**: `approveNotice` (`PressConferencePanel.tsx:45`) names only the parts whose flag is true — and since `de61ea1c` the flag is the truth |
| §3.3, §9.4 item 2 (T3) | A CLOSED presser leaves the Command Center with no way back | **BUILT `fa8ec507` + `986447ec`** (PRESSER_HISTORY_PLAN U1–U4), follow-ups `d550f5b5`, `0b4a0fa9`, `0df4958a`. The box keeps a quiet published case: `presserMode` (`PressView.tsx:20-25`) returns `"read"` only for a `USER` `CLOSED` row, and `GameCenterModule.tsx:291, :321-335` renders **Read the Week N presser** → `#press-<id>` plus **All pressers** → `#press`. The page is read-only: `components/press/api.ts` only ever GETs `GET /api/press/{id}`, and that route 404s unless the row is CLOSED (`server/press_api.py:230-235`) |
| §9.7.1 finding 1 | Inbox model calls never reach `llm_usage` | **FIXED `366ffebc`**: `_flush_usage` (`server/inbox_api.py:109`) is called in the `finally` of `start` (`:515`), `reply` (`:485`) and the draft route (`:448`); a logging failure is printed and never breaks the request |
| §9.7.1 finding 2 | The GM's opening line falls back to its template past the 4.0 s budget | **JR raised the budget the same night: `dc961851`**, `INBOX_LLM_BUDGET_S = 10.0` (`engines/inbox/voice.py:45`). The measurement still stands as the reason; whether 10 s is enough is P8-16's walk, not this row's |
| §9.4 item 1 (the swallow the comment described) | `maybe_start_team_wakeup` needs dict rows or the wakeup never starts | **Already fixed `187ed273` (2026-11-09), before this walk**: `row_factory=dict_row` in `server/press_api.py:134` and `newsroom/press_room.py:2166`; guarded by `tests/test_press_api.py::test_approve_runs_the_beat_wakeup_on_a_dict_cursor` |
| §3.2, §9.4 item 1 — the false success behind the `de61ea1c` row above | Approve could still answer `effects_started: true` with **nothing applied**: the worker ran on its own connection while the request's transaction was still open, so `close_effects` read the previous `REVIEW` row and returned `{"status": "not_closed"}`, and `_presser_holds_wakeup` saw `REVIEW` and held the wakeup with no note. Reproduced on scratch Postgres: `CLOSED / effects_started:true / wakeup_started:false / effects_note:null`, dispatch count 0, `effects_applied:false` | **FIXED `989de91e`** (`builder-72`, audit-codex `older-podium.md` `de61ea1c`/`881b3384` PARTIAL, HIGH). `approve_press` commits the `REVIEW -> CLOSED` transition **before** it dispatches (`server/press_api.py`, the `conn.commit()` before `_start_close_and_wakeup`), so the worker and the wakeup's eligibility read `CLOSED`; `effects_started` is true only for `close_effects`'s `ok`/`already` (`EFFECTS_APPLIED_STATUSES`) and **any other status is `false` with the status in `effects_note`**; the bounded wait is unchanged. Guarded by `tests/test_press_api.py` (commit-before-dispatch, `not_closed`, `already`, a status-less return), `tests/test_press_room.py` (`not_closed` writes nothing) and the real-Postgres fixture `tests/test_press_approve_pg.py`. The `de61ea1c` row above made the flags truthful about *what ran*; this makes what ran see the committed row. The UI (`46380574`) is unchanged and still reads `effects_note` |

**Evidence run for this section (offline, worktree `.local/share/opencode/worktree/404d9f/builder-24-presser`, `202b6adc` + `de61ea1c`):**
`tests/test_press_api.py` **21 passed** at `de61ea1c` and **7 failed / 14 passed with the parent's
`server/press_api.py` swapped in** (the six new `EffectsRunTest` cases and `test_approve_reports_effects_and_wakeup`
— the pre-fix function returns a 2-tuple and a constant `True, True`); `tests/test_press_api.py`,
`test_press_archive_api.py`, `test_press_wiring.py`, `test_press_history_entry.py`, `test_press_archive_ui.py`,
`test_press_room.py` **118 passed**; `tests/test_inbox_api.py -k "flush or usage"` **2 passed** (the P8-16 F3
guards); `tsc --noEmit` and `vite build` clean except the pre-existing `GlobalSearchModal.tsx:106` type error that
`main` also has.

**Closed since this section was written:** the approve panel now *shows* `effects_note` (a quiet `pc-note` line
under the notice, `PressConferencePanel.tsx:511`, set from `res.effects_note` in `approve` at `:476` — the two
flags and `approveNotice` are untouched; guards `tests/test_press_panel_note.py`, 3 of them red before the
change), and `docs/CLOSE_OUT_CHECKLIST.md` rows P8-09/P8-10 (`:60`, `:61`, `:498`) no longer describe these
findings as open. Nothing in this section is left open for a builder.

**P8-09's approval false success, closed on real Postgres (2026-11-18, `builder-72`, `989de91e`).** The audit's
reproduction is now a test. `tests/test_press_approve_pg.py` seeds the report's fixture — a completed game owned
by a USER team and that team's presser in `REVIEW` — in a scratch database built from `db/init_db.sql`, then calls
the real `POST .../approve` and the real `maybe_start_team_wakeup` eligibility, with only the final queue dispatch
(`start_local_wakeup`) stubbed. Gated on `MU_PRESS_APPROVE_DSN`, so the offline suite skips it.

| Case (scratch Postgres, `mu_scratch_builder_72_test`, dropped after) | Result |
|---|---|
| clean approval | `200`, status `CLOSED`, `effects_started true`, `wakeup_started true`, `effects_note null`, exactly **one** wakeup dispatch, DB `effects_applied true` |
| `NEWSROOM_AUTO_LOCAL_WAKEUP=0` | `effects_started true`, `wakeup_started false`, `effects_note null`, **no** dispatch — the designed answer, not a failure |
| a failing `close_effects` | `effects_started false` with `judgments blew up` in `effects_note`, wakeup still true, status `CLOSED` with `effects_applied false`; still in `_effects_pending_ids`; the retry answers `ok` (`judged 1`, `memories 1`), a second retry `already` (`0/0`), one PRESS memory, no longer pending |

On the parent (`HEAD` before this fix, same fixture and same test) all three fail — the clean case answers
`(True, False)` with `effects_applied false` and the failure case answers `effects_started true` — which is
exactly the report's `CLOSED / effects_started:true / wakeup_started:false / effects_note:null`. The new unit
guards behave the same: `test_press_api.py`'s commit-before-dispatch, `not_closed` and status-less cases are
**3 failed / 22 passed** on the parent, and `tests/test_press_room.py`'s `not_closed` case passes there too
(it pins the engine status the wrapper now reads).

**P8-09's effects retry, as it now behaves (JR, 2026-11-19, M-2113 decision 8; measured by `audit-c1` in
M-2059, closed in `989de91e`/`3b96adad`).** An approval commits `REVIEW -> CLOSED` and only then runs
`close_effects`, so **a presser whose judgments fail is still CLOSED** — with `effects_applied false` and the
error named in `effects_note` (`effects_started: false`; the wakeup is unaffected and still starts when
eligible) — and that state is **retryable, once, with no double effects**. The retry reaches
`close_effects` again from the pending list (`status IN ('CLOSED','DECLINED') AND effects_applied = FALSE`):
the first retry answers **`ok`** with the counts it applied (`judged` one per attendee, one PRESS `agent_memory`
each, the relationship-event envelopes) and sets `effects_applied true`; a second retry on the same row answers
**`already` (`0/0`)** because the row now reads `effects_applied`, and a room that is not CLOSED or DECLINED
answers `not_closed` having written nothing. So the contract is: **one retry does the work, a re-run is a
no-op `already`, and no attendee gets a second memory or a duplicate envelope.** The `effects_note` the agent
sees is the same one the panel shows (`PressConferencePanel.tsx:511`), so a failed approval is never silent.
