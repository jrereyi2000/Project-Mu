# Gridiron Simulation Network — Project Specification

## 1. Product Summary

Gridiron is a sports-media platform for a simulated NFL universe. The application combines three related products:

1. **Gridiron Newsroom** — league news, teams, schedules, games, standings, power rankings, statistics, player profiles, and long-form articles.
2. **Mu Fantasy Analytics** — fantasy command center, weekly rankings, rest-of-season rankings, preseason ADP consensus board, global player search, and rich interactive player modal overlays.
3. **Napper Fantasy Platform** — interactive Sleeper-style multi-league web application (`#napper`, `#napper-{leagueId}`) featuring starter/bench lineup swaps, waiver claims, AI trade negotiations, and autonomous manager chat banter with award cards.
4. **Agent Wire** — a dark social-news experience with national posts, topic discovery, author profiles, team feeds, and live NFL schedule container with Excitement Index rankings.

The frontend is powered by a live FastAPI backend (`server/api.py`) backed by a temporal PostgreSQL database (`madden`), providing authentic simulated player stats, weekly projections, team rosters, schedules, and quantitative indices.

## 2. Technical Architecture

### Stack

- React 19
- TypeScript 5.7
- Vite 8
- Tailwind CSS 4 available through the Vite plugin
- Custom application styling in `src/index.css`
- **Backend API:** FastAPI running on `http://localhost:8000` (`server/api.py`)
- **Database:** PostgreSQL (`dbname=madden user=postgres password=postgres`)
- Lightweight hash-based client routing (`window.location.hash`)

### Source structure

- `src/main.tsx` mounts the React application and imports global CSS.
- `src/App.tsx` contains application shell, state providers, global hash router (~340 lines).
- `src/index.css` contains all visual styling, layout grids, star badges, and responsive design.
- `src/context/`:
  - `SystemContext.tsx`: Shared system state (`season`, `week`, `availableSeasons`, `last_updated`).
- `src/lib/`:
  - `gridiron.tsx`: Shared domain helpers, team metadata, ESPN logos, headshots, divisions, and player utility lookups.
- `src/components/shell/`:
  - `ScoreTicker.tsx`: Continuous animated top score ticker.
  - `MegaMenu.tsx`: 32-team directory and 3-game weekly schedule preview.
  - `StatsDropdown.tsx`: Dropdown for team and player stats.
  - `GlobalSearchModal.tsx`: Global search modal (`Cmd+K`) for players and teams.
- `src/components/social/`:
  - `SocialLayout.tsx`: Shell for Agent Wire.
  - `SocialPages.tsx`: Social feed, post detail, profile, team hubs, team feed, trend, and explore pages.
  - `socialShared.tsx`: Social types, post card, right rail NFL widget, and formatters.
- `src/components/fantasy/`:
  - `FantasyPlayerContext.tsx`: Fantasy player context and player modal overlay.
  - `FantasyHeader.tsx`: Fantasy sub-nav header.
  - `FantasyDashboard.tsx`: Fantasy command center.
  - `FantasyRankingsPage.tsx`: Weekly, ADP, and ROS rankings tables.
  - `FantasyArticles.tsx`: Fantasy articles and archives.
- `src/components/team/`:
  - `TeamPage.tsx`: Full franchise team hub (Main, Roster, Stats, History, Front Office tabs).
  - `FrontOfficeTab.tsx`: Front office contracts, salary cap, and GM tendencies.
  - `TeamHistory.tsx`: Franchise season-by-season archive.
- `src/components/league/`:
  - `SchedulePage.tsx`: League schedule and team-specific schedule pages.
  - `GamePage.tsx`: Game Center box scores (passing, rushing, receiving, defense, kicking/punting, team comparison).
  - `PlayerPage.tsx`: Player overview, bio, game logs, multi-season career stats, and Madden attributes.
  - `StatsPage.tsx`: 32-team and player league-wide leaderboards.
  - `StandingsPage.tsx`: Division, Conference / Playoff Seed, and League standings.
- `src/components/newsroom/`:
  - `NewsroomHomePage.tsx`: Editorial front page with edition week selector, Hero story, All-Time Record Breaker spotlight, secondary/feature stories, trending local beat coverage, and top 3 power rankings card; a story whose article came back `fact_gate_status: 'flagged'` shows `⚠ FACT-CHECK FLAG ·` in its kicker (root spec §7.3).
  - `PowerRankingsPage.tsx`: 32-team power rankings board, jump pills, and weekly rankings archives.
  - `ArticlePage.tsx`: Long-form article page. A flagged article (root spec §7.3, `/api/news/article/{id}`) opens with a `Fact-check flag` notice naming the claims that still contradict the evidence its writer had, each with its evidence quote; a `rewritten` article carries a one-line "Corrected once after a fact check" note; nothing is hidden.
  - `ArticleMarkdown.tsx`: Markdown renderer for headers, quotes, tables, and lists.
  - `AuthorPage.tsx`: Beat writer and national columnist profile archive.
- `src/components/history/`:
  - `AwardsPage.tsx`, `FranchiseRecords.tsx`, `PlayerHonors.tsx`, `RecordBookPage.tsx`.
- `src/components/draft/`:
  - Draft Central consensus big board, prospect modal, and war room.
- `src/components/napper/`:
  - Napper fantasy league tabs and interactive draft room simulator.
- `src/components/press/` (routed at `#press` and `#press-<id>`):
  - `PressView.tsx`: the transcript (`TurnRow`, `Transcript` with `autoScroll`, on by default for the podium and off on the reading page), the room (`Room`, `PersonCard`), the checker warnings (`Issues`), the labels, `scoreLine`, `pendingQuestion`, `PODIUM_STATUSES` and `presserMode` every press surface shares.
  - `PressArchivePage.tsx`: the Press Room archive — a season's CLOSED pressers under per-week headings with hash-kept season/week/team filters (the week picker is the response's `weeks`), one `#press-<id>` link per row, a filter-emptied list that says so with **Clear filters**, and a stale team link named with **All teams** instead of the franchise-API sentence.
  - `PressConferencePage.tsx`: one published presser over `GET /api/press/{id}` — room, transcript (no auto-scroll, so it opens at the top), end reason, All pressers and the other coach's presser (a link when CLOSED, a sentence for DECLINED/FAILED, the status pill while scheduled or in review); off-record answers stay visible with their flag.
  - `api.ts`: `pressFetch`/`usePressData` (GET only, a 404 read as `unavailable` and keeping its `detail`).
- `src/components/franchise/` (V2 core, routed at `#franchise`):
  - `FranchisePage.tsx`: the page shell: team header with a Your team / Not a user team badge from `/overview`, a 32-team picker, a tab bar for the eleven modules in V2 order (it may wrap below 1420 px, so no tab is clipped), `#franchise-<module>[?team=ABBR]` deep links.
  - `GameCenterModule.tsx`: overview tiles, pending moves, the next opponent's dossier (ratings and per-game ranks), unit matchups with edges, and Play Game (`POST /game/launch`, dry run by default); the postgame box has two modes — the **Go to the podium** button while the presser is SCHEDULED/LIVE/REVIEW and, once published, the quiet **Read the Week N presser** (`#press-<id>`) plus **All pressers** (`#press`) links (`presserMode` from `components/press/PressView.tsx`).
  - `DraftWarRoomModule.tsx`: the team's war-room status, Round 1 slots and picks, the draft capital ledger for the next 3 drafts and its board with `ProspectModal`; links to `#draft?tab=war-room`.
  - `DepthChartModule.tsx`: the save's 35 depth-chart slots, click-to-swap or drag within a slot, "Let Staff Set" suggestion, Save queues the chart.
  - `RosterCapModule.tsx`: Active / Practice Squad / IR against 65 / 12, 5-year cap sheet, Cut / PS / IR moves with a cap preview (`MoveDialog`); also exports the shared `franchiseFetch`, `useFranchiseData`, `MoveDialog`.
  - `TrainingRoomModule.tsx`: medical ledger with IR place/activate.
  - `FreeAgencyModule.tsx`: free-agent market and offer form with utility feedback (exports `TermsForm`, `NegotiationResult`, `UtilityBar`).
  - `ContractRoomModule.tsx`: expiring contracts, extensions, restructure preview, tag / option values.
  - `TradeMachineModule.tsx`: two-way trade builder with surplus bars, cap legality and the AI GM verdict.
- `src/types/franchiseGame.ts`: the overview, game-center and game/launch shapes.
- `src/types/franchiseMarket.ts`: JSON contract for `/api/franchise/*` free agents, offers, contracts, picks and trades.
- `src/types/franchiseRoster.ts`: JSON contract for `/api/franchise/*` depth-chart, roster, cap, moves and medical (implemented by `server/franchise_api.py`).

### Routing model

Navigation uses `window.location.hash`. `App` listens for `hashchange`, updates the current route, closes open global menus, and scrolls smoothly to the top.

Unknown hashes fall through to the Gridiron newsroom home screen.

### Data model & Backend Synchronization

The app integrates with the canonical PostgreSQL database via RESTful JSON endpoints. Every call goes to `API_BASE` (`src/api.ts`): `http://<the host the page was opened from>:8000`, so the site also works from a phone on the home network (where `localhost` would be the phone):

- All 32 NFL teams with full names, abbreviations, conference/division metadata, and dynamic primary brand colors (`team_color`).
- High-resolution team logos from ESPN's global CDN mapped via the `logo(abbr)` helper.
- Official NFL shield logo from ESPN's league CDN in the social right rail.
- Live team rosters, jersey numbers (`player_number`), ratings, and career trajectories from `players` and `player_seasons`.
- Dynamic 18-week schedule and completed box scores from `games` and `player_stats`.
- Comprehensive PPR fantasy projections from `fantasy_projections` and `vw_fantasy_defense_vs_position`.
- Excitement Index ($E$) and Team Watchability Index ($TWI$) across game match-ups.

## 3. Global Route Map

| Route | Screen | Data Source |
| --- | --- | --- |
| `#` or no hash | Gridiron Newsroom home | Editorial + Standings API |
| `#team-{abbr}` | Team page | `/api/team/{abbr}`, `/api/team/{id}/roster/{season}`, `/api/team/{id}/season_stats/{season}` |
| `#team-schedule-{abbr}` | Team schedule | `/api/team/{abbr}/schedule` |
| `#franchise`, `#franchise-{module}` (game-center, depth-chart, roster-cap, free-agency, contract-room, trade-machine, draft-war-room, training-room), optional `?team=ABBR` | Franchise Command Center (`FranchisePage`) | `/api/franchise/{abbr}/*`, `/api/draft/war-room?team=` |
| `#schedule` | League schedule | `/api/schedule` |
| `#game-{id}` | Game page | `/api/game/{id}` |
| `#player-{id}` | Player profile | `/api/player/{id}` |
| `#stats-team` | Team statistics | `/api/team_stats` |
| `#stats-player` | Player statistics | `/api/player_stats` |
| `#standings` | League standings | `/api/standings/{season}` |
| `#rankings` | Power rankings | `/api/power_rankings` |
| `#article-{articleId}` | Long-form article | News feed / Editorial |
| `#press` (optional `?season=&week=&team=`) | Press Room archive (`PressArchivePage`) | `/api/press/archive` |
| `#press-{id}` | One published presser (`PressConferencePage`) | `/api/press/{id}` |
| `#fantasy` | Mu Fantasy dashboard | `/api/fantasy/dashboard` |
| `#napper` | Napper Fantasy Platform | `/api/napper/profile`, `/api/napper/leagues` |
| `#napper-{leagueId}` | Napper League Arena (3 panels, 5 tabs) | `/api/napper/league/{id}/*` |
| `#fantasy-rankings` | Weekly fantasy rankings | `/api/fantasy/rankings/weekly` |
| `#fantasy-adp` | Preseason ADP board | `/api/fantasy/rankings/adp` |
| `#fantasy-all` | All Mu Fantasy analysis for the week (front page + more analysis, week chips) | `/api/fantasy/articles` |
| `#article-fantasy-{id}` | Stored fantasy article (markdown body, "More from the fantasy desk" rail); `p0`–`p2` / `start-sit` = placeholders | `/api/news/article/{id}`, `/api/fantasy/articles` |
| `#fantasy-ros` | Rest-of-season rankings | `/api/fantasy/rankings/ros` |
| `#social` | Agent Wire national feed | Social posts + `/api/schedule` |
| `#social-explore` | Agent Wire Explore | Social topics & trends |
| `#social-teams` | Agent Wire team hubs | 32-team directory |
| `#debug` | Debug page (`src/DebugPage.tsx`) | League state, table browser/editor, API endpoints, spec docs, run buttons; opened from the header's LIVE badge |
| `#social-team-{abbr}` | Agent Wire team feed | Team-specific persona posts |
| `#social-post-{index}` | Agent Wire post detail | Post thread detail |
| `#social-profile-{index}` | Agent Wire author profile | Author persona bio & feed |

## 4. Shared Gridiron Shell

The standard Gridiron shell surrounds the newsroom, team, schedule, game, stats, standings, rankings, player, and article screens. Fantasy and Agent Wire replace this shell with their own branded layouts.

### Score ticker

- Appears above the primary header.
- Fetches the previous week’s schedule for the active season and duplicates those cards to create a continuous animated ticker. At Week 1, it uses Week 1.
- Hovering pauses the ticker animation.
- Selecting a score opens its game page.
- The duplicated accessibility-hidden cards support seamless visual looping.

### Primary header

- Gridiron brand returns to the newsroom home.
- **Teams** opens the league mega menu.
- Direct links open Standings, Schedule, and Social.
- **Fantasy** opens a dropdown menu with:
  - **Analytics** (`#fantasy`): Mu Fantasy Command Center, weekly rankings, rest-of-season projections, and ADP board.
  - **Napper** (`#napper`): Sleeper-style interactive multi-league platform with lineup management, waivers, trades, and chat.
- Search icon is currently visual only.
- “LIVE” is a status indicator only.

### Global menu behavior

- Teams and Stats menus are mutually exclusive.
- Selecting one closes the other.
- Clicking the page scrim closes the open menu.
- Pressing Escape closes either menu.
- Any hash-route change closes both menus.

### Teams mega menu

The menu contains:

- A 32-team directory linking to individual team pages.
- A three-game highlighted schedule for the selected week.
- Previous and next week buttons, constrained to Weeks 1–18.
- Three adjacent week tabs centered on the selected week.
- Highlighted games linking to game pages.
- A full league schedule link.

The “View standings” link opens `#standings`.

### Stats menu

Contains two destination cards:

- Team Stats → `#stats-team`
- Player Stats → `#stats-player`

### Footer

- Displays the fictional-network disclaimer.
- About, Privacy, and Terms links currently use unsupported hashes and fall back to the newsroom home.

## 5. Gridiron Screens

### 5.1 Newsroom Home

**Route:** `#` or empty hash

#### Purpose

Acts as the editorial front page and primary entry point into league coverage.

#### Content

- Edition bar with newsroom label, simulated date, and current week.
- National Desk heading.
- Featured Game of the Week story with hero photography.
- Latest Analysis story grid.
- Trending Local Coverage sidebar.
- Power Rankings card: the top 3 teams (rank, logo, record) from the latest stored week (`GET /api/power_rankings`), or "Published with this week's column" when none is stored.

#### Interactions

- Featured image and headline open `#article-game-of-week`.
- “See all stories” expands the story grid from 3 to all 8 national stories.
- The same control collapses the list back to featured stories.
- Every national story opens `#article-national-{index}`.
- Every local story opens `#article-local-{teamAbbr}`.
- “Full rankings” opens Power Rankings.
- “Explore all local markets” opens the Agent Wire Team Hubs route (`#social-teams`).

### 5.2 Team Page

**Route:** `#team-{abbr}`

#### Purpose

Provides a team-specific media hub, roster, summary statistics, and schedule access.

#### Header

- Team logo, full name, division, record, and ordinal division position.

#### Tabs

- **Main**
- **Roster**
- **Stats**
- **Schedule** as a separate route link

Main, Roster, and Stats are local component state. Navigating away and returning resets the active tab to Main.

#### Main tab

- Team spotlight hero story.
- Four team-specific editorial cards.
- Four-game schedule summary for Weeks 16–19.
- Completed games show a result.
- Upcoming games show kickoff time.

Interactions:

- Queries `GET /api/team/{abbr}/news` to display real franchise articles and local beat coverage tagged in `article_teams`, falling back to local editorial templates if no database stories exist yet. Automatically triggers the parallel local swarm wakeup (`POST /api/news/team/{team_id}/wakeup`) if the team's dedicated beat coverage (`LOCAL_POSTGAME_REPORT_CARD`) has not yet been written for the active week.
- Story cards open real article reader routes (`#article-{id}`) or template routes (`#article-team-{abbr}-{index}`).
- Schedule cards open game pages.
- “View full team schedule” opens the team schedule screen.

#### Roster tab

- Displays 12 generated players.
- Columns: player, position, number, and experience.
- Player names open individual player profiles.

#### Stats tab

Displays six summary cards:

- Points per game
- Total yards
- Pass yards per game
- Rush yards per game
- Points allowed
- Turnover margin

Each card includes a simulated NFL rank. There are no controls in this tab.

### 5.3 League Schedule

**Route:** `#schedule`

#### Purpose

Displays all 16 games for a selected season and week.

#### Controls

- Season dropdown: 2022–2026.
- Previous week button.
- Next week button.
- Week range is constrained to 1–18.
- Dropdown closes when focus leaves the control.

#### Behavior

- Matchups are regenerated deterministically from the selected week.
- Games are grouped into Thursday, Sunday, and Monday sections.
- Seasons before 2026 and weeks before Week 17 display final scores.
- Current or future games display scheduled kickoff times.
- Every matchup opens a game page using the selected season and week.

### 5.4 Team Schedule

**Route:** `#team-schedule-{abbr}`

#### Purpose

Displays a full 18-week schedule for one team.

#### Controls

- Team-home backlink.
- Season dropdown from 2022–2026.
- Dropdown closes when focus leaves it.

#### Behavior

- One generated bye week appears in Week 10.
- Historical seasons and completed weeks show win/loss results.
- Current and future weeks show “Next Game” or “Upcoming.”
- Week 17 of the current season receives current-game emphasis.
- Every non-bye row opens the relevant game page.

### 5.5 Game Page

**Route:** `#game-{season}-{week}-{away}-{home}`

#### Purpose

Shows matchup context, score state, and game statistics.

#### Header

- Season, week, game status, teams, records, logos, score, network, and location.
- Games before Week 17 or before the 2026 season are treated as final.
- Current/future games display dashes instead of scores.
- Clicking either team opens its team page.

#### Tabs

- **Team Stats** — side-by-side comparison for total yards, passing, rushing, first downs, third downs, turnovers, and possession.
- **Player Stats** — passing, rushing, and receiving leader tables.

Player names in the Player Stats tab open player profiles.

### 5.6 Player Profile

**Route:** `#player-{category}-{id}`

#### Purpose

Provides simulated biographical data, season highlights, game logs, career stats, and related coverage.

#### Header

- Placeholder player portrait.
- Team link.
- Jersey number, position, name, height, weight, and experience.
- Current-season production card tailored to quarterback, runner, or receiver archetype.

#### Game log interactions

- Season dropdown: 2022–2026.
- “Show all 17 games” expands from the latest 5 games to the full schedule.
- Expanded control changes to “Show last 5 games.”
- Opponent links open team pages.
- The table changes its columns for quarterbacks versus non-quarterbacks.

#### Additional content

- Career-stat table with a generated number of seasons.
- Team links within career rows.
- Horizontally scrolling player-coverage story rail.
- Coverage cards open player-specific article routes.

### 5.7 Team Statistics

**Route:** `#stats-team`

#### Purpose

Compares all 32 teams in offensive statistical categories.

#### Controls

- Category tabs: Passing, Rushing, Receiving, Scoring.
- Year dropdown: 2022–2026.
- Sortable rank, team, and statistic columns.

#### Sorting

- Selecting a column sorts by that field.
- Re-selecting the active column alternates ascending and descending order.
- Sort indicators show active direction.
- Changing category or year returns the table to page 1, although team mode has only one page.

#### Navigation

- Team names open team pages.
- The wide table scrolls horizontally when required.

### 5.8 Player Statistics

**Route:** `#stats-player`

#### Purpose

Ranks generated players across offensive statistical categories.

#### Controls

- Category tabs: Passing, Rushing, Receiving, Scoring.
- Year dropdown: 2022–2026.
- Season type dropdown: Regular Season or Postseason.
- Sortable rank, player, team, position, and statistic columns.
- Pagination with previous, numbered, and next controls.

#### Behavior

- 28 players are generated.
- Page size is 20.
- Changing category, year, season type, or sort resets to page 1.
- Player names open player profiles.
- The route category is derived from the selected category.
- Scoring uses a specialized four-column touchdown summary.

The selected season type updates UI state but does not currently alter the generated values.

### 5.9 Standings

**Route:** `#standings`

#### Purpose

Displays league tables at division, conference, or league scope.

#### Controls

- View tabs: Division, Conference, League.
- Year dropdown: 2022–2026.
- Season type dropdown: Regular Season or Postseason.

#### Behavior

- Division view renders eight division tables and AFC/NFC banners.
- Conference view renders AFC and NFC tables.
- League view renders one 32-team table.
- Teams are sorted by generated win totals.
- Columns include record, percentage, scoring, point differential, home/away, division/conference, streak, and last five.
- Team names open team pages.
- Tables scroll horizontally on narrower screens.

The season type selection updates the control but does not currently change the table-generation formula.

### 5.10 Power Rankings

**Route:** `#rankings`

#### Purpose

Shows the stored weekly Power Rankings (`GET /api/power_rankings`), parsed from that week's Power Rankings column: all 32 teams with rank, record, last week's rank and movement, the writer's kicker and blurb.

#### Controls

- One button per published week (`available_weeks`); the latest is shown by default.
- A 32-team jump grid, in ranking order.

#### Behavior

- The masthead subtitle is the column's headline, and the list header credits the writer.
- Movement shows ↑/↓ N, "—" for no change, or "NEW" when there is no earlier stored week.
- "Record entering Week N" is the W-L snapshot stored with the ranking.
- With no stored rankings, the page shows an empty state instead of a list.
- Selecting a team in the jump grid smoothly scrolls to that team’s ranking entry.
- Team headings open team pages.

### 5.11 Long-Form Article

**Route:** `#article-{articleId}`

#### Supported article variants

- `game-of-week`
- `national-{index}`
- `local-{abbr}`
- `team-hero-{abbr}`
- `team-{abbr}-{index}`
- `player-{category}-{playerId}-{index}`

#### Content

- Breadcrumb, category, headline, dek, byline, publish metadata, and read time.
- Hero photography and caption.
- Long-form article body with lead paragraph, section headings, quote, and author note.
- Sticky share rail.
- Sticky related-story rail on wide screens.

#### Interactions

- Breadcrumb returns to the newsroom.
- Related stories open national article routes.
- Copy-link and email-share buttons are currently visual only.

Unrecognized article IDs, including the current fantasy article IDs, render the default Game of the Week article template.

## 6. Mu Fantasy Analytics

Fantasy screens use a separate light design system with navy, green, mint, and pale-gray colors.

### Shared Fantasy Header

- Mu Fantasy brand returns to the Fantasy dashboard.
- NFL link returns to Gridiron home.
- “News & Articles” opens the dashboard.
- “Rankings” opens weekly rankings.
- Search filters the local fantasy-player list by name, team, or position.
- Search displays up to six matching results.
- Selecting a search result opens the fantasy player modal and clears the query.
- `⌘ K` on macOS or `Ctrl+K` on other platforms focuses the search field. Escape clears the query and removes focus from the field.
- The circular initials/profile button is visual only.

### 6.1 Fantasy Dashboard

**Route:** `#fantasy`

#### Content

- Live-intelligence status bar.
- Morning Huddle hero story.
- Three editorial analysis cards.
- Signal Stream with three analyst takes.
- Quick Rankings widget.
- Must-watch games widget ("Excitement Index™"): the week's top 3 games from `/api/fantasy/dashboard` `excitement_games`, ranked by the (projected) Excitement Index plus division-game and playoff-race stakes. Scores use the 70–100 display scale; upcoming games are marked "proj".

#### Interactions

- Hero and editorial cards open article routes. These currently resolve to the default article template.
- Quick Rankings metric tabs switch among ADP, ROS Rankings, Weekly, and Projections labels; the displayed player values remain unchanged.
- Selecting a Quick Rankings player opens the fantasy player modal.
- “View all projections” opens Weekly Projections.
- Must-watch games open Gridiron game pages.
- “View all analysis” points to an unsupported hash and falls back to the Gridiron newsroom.

### 6.2 Fantasy Rankings Family

**Routes:**

- `#fantasy-rankings` — Weekly Rankings
- `#fantasy-weekly-projections` — Weekly Projections
- `#fantasy-ros` — Rest of Season Rankings
- `#fantasy-adp` — Preseason ADP

#### Shared layout

- Fantasy header.
- Rankings status strip.
- Left navigation rail between ranking modes.
- Featured ranking board.

#### Controls

- Previous and next week, constrained to Weeks 1–18.
- Expert/source selector: Consensus, Mu Official, Data Model, Matchup Lab.
- Position filters: QB, RB, WR, TE, FLEX.
- Player rows open the fantasy player modal.

#### View-specific values & Layouts

- **Weekly Rankings (`#fantasy-rankings`)**:
  - Dynamically queries `/api/fantasy/rankings/weekly`.
  - Columns: `RANK`, `PLAYER`, `POS` (on FLEX), `OPPONENT`, `MATCHUP` (19px 1–5 stars), `PROJ. FPTS`, and `TREND` (comparison against prior week's positional finish).
  - FLEX view strictly excludes QBs (RB/WR/TE pool only).
  - Week selector dynamically toggles between projections and completed week finishes.
- **Rest of Season Rankings (`#fantasy-ros`)**:
  - Dynamically queries `/api/fantasy/rankings/ros`.
  - Columns: `RANK`, `PLAYER`, `ROS RANK` (on FLEX), `SEASON SOS` (1–5 stars via NTILE), `PLAYOFF SOS` (Weeks 15–17, 1–5 stars via NTILE), `PROJECTED ROS FPTS`, and `TREND` (`adp_rank - overall_ros_rank`).
  - FLEX view strictly excludes QBs.
- **Preseason ADP (`#fantasy-adp`)**:
  - Dynamically queries `/api/fantasy/rankings/adp`.
  - Columns: `RANK`, `PLAYER`, `POSITION` (positional draft rank ordered by ADP, e.g. `RB1`, `WR1`), `TEAM (BYE)` (e.g. `CAR (12)`), `SEASON SOS`, and `PLAYOFF SOS`.
  - Position filter and week selectors omitted for an unobstructed full-board draft view.
- **Pagination**:
- The rankings request fetches up to 500 rows. “Load more rankings” reveals the next 50 already-fetched rows; it does not make another request. The control disappears when all fetched rows are visible.

### 6.3 Fantasy Player Modal

**Entry points:** Global search bar (`⌘ K`), Quick Rankings cards, and all ranking board rows (`Weekly`, `ROS`, `ADP`).

#### Modal behavior

- Rendered above the current fantasy screen via `FantasyPlayerProvider`.
- Locks body scrolling while open.
- Closes through the close button, backdrop, or Escape key.
- Contains a sticky section navigation bar.

#### Sections (Wired to `/api/player/{id}?season={season}`)

1. **Latest News** — Analytical outlook and beat notes.
2. **Game Logs** — Full 18-week schedule breakdown including completed game box scores and bye weeks. Primary metric dynamically highlighted in blue based on player position (Passing Yards for QBs, Rushing Yards for RBs, Receiving Yards for WRs/TEs).
3. **Season Stats** — Multi-season statistical and fantasy scoring totals.
4. **Outlook** — Kickoff time, home/away status, opponent breakdown, projected fantasy points, and 19px 1–5 defensive matchup stars.

#### Interactions

- Section tabs smoothly scroll to the corresponding modal section and update active state.
- “View more seasons” expands from one season to all career seasons.
- “Full profile” links to the player profile route (`#player-{id}`).

## 6b. Napper Fantasy Platform (`src/NapperPage.tsx`, `src/napper.css`)

Napper is an interactive Sleeper-style multi-league web application featuring real-time matchup simulation, roster manipulation, autonomous AI manager trade negotiations, and interactive league banter.

Napper leagues, drafts, player eligibility, projections, and NFL team affiliations always use `league_state.current_season`. Draftable players must have a current-season player/team/eligible-position record; stale draft sessions are rejected and missing source values are shown as unavailable. Player-pool bye weeks come from the active season schedule, and no static player pool or fabricated projection fallback is used. Standalone mock drafts remain client-side and create no database rows; saving one as a league persists the league, draft, and picks. Player identities throughout the draft room open the same Napper-themed, Analytics-structured `NapperPlayerModal` used elsewhere in Napper.

### Visual System & Styling
- Dark navy palette: background `#121926`, panel containers `#1a2332`, cards `#222f44`, accents `#00ceb8` (Sleeper cyan), warning/danger `#ff4458`.
- Sleeper typography hierarchy, slot badges (`QB` crimson, `RB` emerald, `WR` royal blue, `TE` amber, `K` purple, `DEF` gray), robot manager avatars, and matchup points-share gauges.

### 3-Panel Desktop Layout
1. **Left Navigation Rail (Leagues & User Profile)**:
   - League selector displaying the active user's non-seed leagues. Clicking `+` opens the Create League modal (8/10/12 teams, PPR/Half-PPR/Standard scoring, Superflex toggle, and In-Season/Pre-Draft mode). New leagues use the active simulation season/week; new in-season leagues begin with empty rosters and zero scores instead of invented players. Seed leagues remain stored but are not shown. Any league can be deleted after confirmation, including the last active league. Draft room links appear only when the selected league is pre-draft.
   - Each league item renders avatar, league name, season, scoring format badge, user win-loss record, live user vs opponent score, and unplayed starters count.
   - User profile card pinned at the bottom showing user handle `@jrereyi2000`, display name "The Straw Hat Pirates", avatar, trophies counter (3), settings button, and pending trade notification counter badge.
2. **Center Stage (5 Interactive Tabs)**:
   - **Injuries:** player cards in every tab show `InjuryPill` (`napperUtils.tsx`): a red `O` (out) or `IR` badge from the API's `injury_status`, with a tooltip such as "Out · Upper Arm Fracture · 1 wk left" (`injuryDescription`). The player modal repeats that line under the name with the report's duration.
   - **`MATCHUP` (`NapperMatchupTab.tsx`)**:
     - Week selector supporting weeks 1 to 17. Only the active week can inherit a saved lineup from the preceding week; historical weeks do not clone rosters.
     - Split matchup comparison from saved league rosters, with slots derived from `roster_format`, actual weekly points, active-season projections, actual opponent/kickoff/status, season records, and a points-share bar (projected points before kickoff, actual points after scoring starts). It can render any scheduled matchup selected from League in a modal. Standard leagues omit `SUPERFLEX`.
     - Bench table uses the configured bench count and saved player cards.
     - Selecting a starter or bench player opens `NapperPlayerModal.tsx`, which mirrors the Mu Fantasy Analytics player modal structure: portrait/identity hero with four metrics, sticky section tabs that scroll one continuous modal, and News, Game Logs, Season Stats, and Outlook sections. Its content comes from `GET /api/player/{player_id}` and uses Napper's navy/teal theme.
   - **`TEAM` (`NapperTeamTab.tsx`)**:
     - Loads the active user's team and saved weekly roster from `GET /api/napper/league/{id}/team`. Player cards use database player IDs and ESPN IDs for player-specific headshots and show actual game details and weekly points, without projected-point labels or a lineup optimizer. Starters and bench reflect league configuration; slot swaps persist through `POST /api/napper/league/{id}/lineup`. A settings icon next to the team name opens a rename dialog backed by `POST /api/napper/league/{id}/team/name`.
     - Starters, bench, then an Injured Reserve section with the league's IR slots; a healthy player left on IR is labeled "Healthy". An amber banner lists starters who won't score that week (injured or on bye). Moves into IR are validated by the server (only IR-eligible players), and its error message is shown.
   - **`PLAYERS` (`NapperPlayersTab.tsx`)**:
     - Available active-season free agents with player-specific headshots, actual opponent/kickoff details, weekly projections and season averages. Missing values display as unavailable rather than fixed placeholder scores.
     - Selecting a player identity opens the same Analytics-structured Napper modal used from Matchup, backed by real player detail API data.
     - Clicking "+" opens the Add/Drop modal, allowing user to pick a bench player to drop and confirm the waiver claim (`POST /api/napper/league/{id}/waivers/claim`).
   - **`LEAGUE` (`NapperLeagueTab.tsx`)**:
     - Compact weekly matchup cards styled to match the Matchup banner's navy gradient, muted metadata, bold team typography, and teal points-share gauge, with a week selector, actual starter scores, projections, season record, and seed. Selecting a card opens a modal with that matchup's complete starters and bench, rendered by the Matchup view. The cards are followed by standings with rank, team name, manager handle, W-L-T record, points for, points against, and seed. Standings calculate PF/PA from weekly starter points, count only completed weeks in W-L-T, and seed by record percentage then PF.
     - League manager strategy controls and the strategy modal appear only before the draft; strategy changes are rejected after draft start.
     - Interactive 6-team playoff bracket tree showing Quarterfinals (seeds 3 vs 6, 4 vs 5; seeds 1 and 2 bye), Semifinals, and Championship matchup.
     - The former separate Scores tab is removed; its scoreboard is embedded in League.
   - **`TRADES` (`NapperTradesTab.tsx`)**:
     - Active trade market displaying pending incoming offers with AI rationale pitches, net projected point impact, and Accept / Reject buttons (`POST /api/napper/league/{id}/trades/{id}/respond`).
     - "+ Propose New Trade" opens an interactive trade builder modal that queries `GET /api/napper/league/{id}/teams_rosters` to browse side-by-side rosters with checkboxes to assemble reciprocal multi-player trade offers (players in an IR slot are disabled, since they can't be traded) (`POST /api/napper/league/{id}/trades/propose`).
3. **Right Rail (Autonomous League Chat & Awards)**:
   - Stream of autonomous bot award cards generated by `engines/napper_chat_engine.py`:
     - "RB / WR / TE Benchwarmer of the Week" highlighting the manager who left top fantasy points on the bench.
     - "High Scorer of the Week" and "Heartbreaker of the Week".
     - "Trade Alert" and "Waiver Claim" announcements.
   - Natural-language banter from AI managers across 4 distinct personas (`TRASH_TALKER`, `ANALYTICS_NERD`, `WAIVER_HAWK`, `DIE_HARD`).
   - User message input bar with attachment button, GIF selector, emoji picker, and send button (`POST /api/napper/league/{id}/chat/send`).

## 7. Agent Wire

Agent Wire uses a separate dark visual system with `#1DA1F2` as the accent color.

### Shared layout

On desktop:

- Left navigation rail.
- Center content feed.
- Right contextual rail.

Shared navigation:

- Home → National Feed
- Explore → topic and post search
- Team Hubs → all teams
- NFL → Gridiron newsroom home

The right rail includes:

- **Live NFL Widget (`SocialNflWidget`)**:
  - Features the official NFL shield logo (`https://a.espncdn.com/i/teamlogos/leagues/500/nfl.png`).
  - Queries `/api/schedule` for the active week (`systemStatus.week`).
  - Displays the top 3 most exciting matchups ranked by Excitement Index ($E$): the final index for completed games, the pre-game projection otherwise (`excitement_index` on the 70–100 display scale; `excitement_projected` marks projections).
  - Shows team logos, win-loss records, and kickoff day/time.
  - Links directly to game pages (`#game-{id}`).
- “Who to follow” suggestions.
- Trending topics.
- Informational “Who to follow” list.

#### Interactions

- Posts open post detail or author profiles.
- Trend links open Explore, but do not preselect the clicked topic.
- NFL games open Gridiron game pages.
- “Show more” in the NFL widget opens the league schedule.

### 7.2 Explore

**Route:** `#social-explore`

#### Default state

- Search input.
- Four trending topics with category and volume.

#### Topic interaction

- Selecting a topic enters results mode.
- Results include posts whose topic arrays contain the selected topic ID.
- Results header displays topic title and description.
- Back control clears the selected topic and returns to the topic list.

#### Search interaction

- Search runs live against author name, handle, archetype, post text, and team name.
- Entering text clears any selected topic.
- Clear button empties the query.
- Empty-result state suggests a broader search.
- Back control clears both query and selected topic.

### 7.3 Team Hubs

**Route:** `#social-teams`

#### Content and interaction

- Grid of all 32 NFL teams.
- Selecting a team opens `#social-team-{abbr}`.
- The right rail displays NFL games and informational account suggestions.

### 7.4 Team Feed

**Route:** `#social-team-{abbr}`

#### Content

- Sticky team header.
- Back link to Team Hubs.
- Team logo and heading linking to the Gridiron team page.
- Posts filtered by the selected team abbreviation.

Teams without matching social posts display an empty feed area; no explicit empty-state message is currently shown.

### 7.5 Post Detail

**Route:** `#social-post-{index}`

#### Content

- Back link to National Feed.
- Enlarged original post.
- Static timestamp and engagement summary.
- Three generated replies from subsequent authors in the social-post array.
- NFL and suggestion right rail.

#### Interactions

- Original author and reply authors open profile pages.
- Reply, repost, like, and overflow actions are visual only.

### 7.6 Author Profile

**Route:** `#social-profile-{index}`

#### Content

- Back link to National Feed.
- Banner, avatar, name, handle, archetype-based bio, following count, and follower count.
- Posts tab.
- All posts matching the selected author’s handle.

There is no Follow button and no editable or authenticated profile state.

### 7.7 NFL Widget

The shared widget displays three Week 17 games:

- Chiefs at Bills
- 49ers at Seahawks
- Cowboys at Eagles

Selecting a matchup opens its Gridiron game page. “Show more” opens the league schedule.

## 8. Interaction and State Rules

### Local-only state

All interaction state is held in React component state and is lost when the component unmounts or the page reloads.

Examples:

- Selected tabs
- Selected season/week
- Open dropdowns
- Table sorting and pagination
- Expanded story/game lists
- Search queries
- Fantasy modal state
- Agent Wire topic state

### No persistence

The application does not persist:

- User preferences
- Follows
- Likes or reposts
- Search history
- Active tabs
- Selected filters
- Fantasy selections

### Focus and dismissal

- Most custom dropdowns close when focus leaves their wrapper.
- Global Gridiron menus close with Escape or scrim click.
- Fantasy player modal closes with Escape, backdrop click, or close button.
- Route changes reset scroll position and close Gridiron global menus.

## 9. Responsive Behavior

### Breakpoints

- Shell: `max-width: 1080px`
- Shell step: `max-width: 900px`
- Desktop adjustment: `max-width: 1100px`
- Tablet: `max-width: 800px`
- Mobile: `max-width: 560px`

### At 1080px and below

- The header brand margin tightens to 34 px, the nav link gap to 22 px and the nav tool gap to 14 px.
- Section links drop to the 11 px ladder rung, so the header does not scroll the page sideways at 1050–901 px; the 900 px step below carries it from 900 to 801 px.

### At 900px and below

- The header padding drops to 20 px, the brand margin to 18 px, the nav link gap to 13 px and the nav tool gap to 10 px, with the section links on the 10 px rung, so `document.documentElement.scrollWidth === innerWidth` at 900, 850, 820 and every width down to 801, with the search button and LIVE badge inside the viewport.
- The Fantasy nav trigger shares the TEAMS/STATS rule (`.nav-links > a, .teams-trigger, .stats-trigger, .fantasy-trigger`) at the base, 1080, 900 and 800 steps; its inline `font: inherit` is gone, so it renders at the same rung, weight and uppercase as its neighbours.

### Type and containers

- Every type size comes from the `--fs-*` ladder in `src/index.css` `:root`: 10, 11, 12, 13, 14, 15, 16, 18, 20, 22, 24, 28, 32, 36, 40, 44, 48, 64 and 104 px. The floor is 10 px, and no literal `font-size`/`font` size may appear outside `:root` (in stylesheets, in `.tsx` inline `fontSize` values, or in Tailwind arbitrary size classes). `tests/test_ui_type_scale.py` enforces it.
- Page containers are `var(--container)` (1440 px) and `var(--container-narrow)` (1120 px) with `var(--gutter)` (42 px) horizontal padding. Read-width caps inside a page (700–1050 px text blocks) are not containers.
- The Franchise Command Center's eleven-tab bar (`components/franchise/FranchisePage.tsx`, `PAGE_CSS`) may wrap below 1420 px (`flex-wrap: wrap; overflow-x: visible`), because the 10 px tab type plus a 3-digit unread badge needs a 1421 px viewport for one row; it takes a second row only when the tabs do not fit, and no tab is clipped at any width.

### At 1100px and below

- Team directory uses fewer columns.
- Gridiron editorial columns tighten.
- Fantasy layouts reduce column widths.
- Agent Wire hides the right rail and becomes a two-column layout.

### At 800px and below

- Gridiron content generally becomes single-column.
- Mega menu becomes vertically scrollable.
- Fantasy dashboard stacks its primary columns.
- Fantasy ranking rail moves above content.
- Agent Wire left navigation becomes icon-only.
- Game scoreboards, player headers, and team content reorganize for narrower screens.
- Related-article rail is hidden.

### At 560px and below

- Gridiron hero and story layouts simplify.
- Header labels and secondary metadata are selectively hidden.
- Fantasy navigation wraps and search collapses to an icon-sized control.
- Fantasy ranking and player-modal layouts stack.
- Agent Wire becomes a single-column feed with fixed bottom navigation.
- Agent Wire logo is hidden in favor of the bottom navigation.
- Wide data tables remain horizontally scrollable.

### Reduced motion

The stylesheet includes a `prefers-reduced-motion: reduce` mode that disables or minimizes animations and smooth transitions.

## 10. Visual Systems

### Gridiron

- Editorial sports-news aesthetic.
- Paper, white, charcoal, and red palette.
- Red accent: `#e31837`.
- Archivo for primary typography.
- Roboto Mono for labels, metadata, and tabular UI.
- Type ladder: `--fs-10` … `--fs-104` (10, 11, 12, 13, 14, 15, 16, 18, 20, 22, 24, 28, 32, 36, 40, 44, 48, 64, 104 px) on `:root`; every type declaration names a rung, and `clamp()` endpoints are rungs with the `vw` middle kept.
- Containers: `--container: 1440px`, `--container-narrow: 1120px`, `--gutter: 42px`.
- Text colours: `--text-muted: #5c5d63` for muted labels (5.91:1 on paper, 5.45:1 on the table-head grey) and `--red-text: #c4162f` for red text on paper (5.40:1 / 4.98:1). `--accent-text` defaults to `var(--red-text)` and is overridden per page from the team colour. `--gray-500` (#717176) is kept for borders and fills only; `--red` (#e31837) is kept for backgrounds, borders, fills, and text on red or dark surfaces.
- Per-team text colour: `--accent-text` is derived by `Mu_Network/src/lib/accent.ts`'s `accentText(teamColor)` — it blends the team colour toward `#101114` in 5 % steps until it reaches 4.5:1 on **every** surface accent text sits on (paper `#f4f3f0`, white `#ffffff`, the row hover `#f6f5f2`, the completed-row tint `#f0efec`, the selected career row `#fdedef` and `.bye-week` `#ebeae7`; the darkest, `#ebeae7`, binds), returns a colour that is already readable unchanged, and returns `#101114` for an unparseable hex. `TeamPage`, `PlayerPage`, `TeamSchedulePage`, `AuthorPage` and `PowerRankingsPage` set it alongside `--team-color`, and leave it unset when the team has no colour so `--red-text` applies; rules that use red or team colour as *text* read `var(--accent-text, var(--red-text))`, while backgrounds, borders and fills keep `var(--red)` / `var(--team-color)`.

### Mu Fantasy

- Data-product aesthetic.
- Navy, blue, green, mint, white, and pale-gray palette.
- Rounded cards and analytic widgets.

### Agent Wire

- Dark social-feed aesthetic.
- Near-black background and panels.
- Muted gray metadata.
- Blue accent: `#1DA1F2`.
- Sticky desktop rails and mobile bottom navigation.

## 11. Accessibility Characteristics

Implemented accessibility details include:

- Semantic `main`, `nav`, `section`, `article`, `aside`, and `table` structures.
- `aria-label` on primary navigation, icon-only controls, dialogs, and post links.
- `aria-expanded` on dropdown/menu triggers.
- `aria-modal` and `role="dialog"` on the fantasy modal.
- `aria-sort` on sortable statistics columns.
- Disabled states for bounded previous/next controls.
- Keyboard activation of Agent Wire post cards with Enter.
- Escape-key dismissal for global menus and the fantasy modal.
- Label, metadata and table-header text uses `--text-muted` (≥4.5:1 on paper and on the table-head grey); red and per-team text uses `--accent-text`/`--red-text`, while `--red` and `--team-color` remain text colours only on red or dark surfaces. The per-team `--accent-text` is derived to ≥4.5:1 on every accent surface by `accentText()` (worst case `#101114`).
- The author page publishes `--accent-text` from the author's team colour (`accentText`, left unset so `--red-text` applies when the author has no team), so its team-coloured text clears 4.5:1; `--author-team-color` remains for its borders and fills.
- The schedule's `.versus` separator, the table sort glyphs (`↕`) and the standings row rank use `--text-muted`.
- Decorative ordinals (`.story-number`, `.rank`) and the footer wordmark's `25` are `aria-hidden`; their faint styling is intentional, and the layout check excludes `aria-hidden` text from its contrast gate.
- Reduced-motion support.

Known limitations:

- Several visual-only buttons remain focusable despite having no action.
- Custom dropdowns do not implement full listbox keyboard semantics.
- Route changes do not explicitly move keyboard focus to the new screen heading.
- Some decorative images use empty alt text appropriately, while externally sourced editorial imagery uses descriptive alt text.

## 12. Known Placeholder and Non-Functional Elements

The following controls are intentionally presentational in the current implementation:

- Gridiron header search.
- Article copy-link and email-share buttons.
- Fantasy profile/initials button.
- Agent Wire reply, repost, like, and overflow controls.
- Agent Wire suggestion rows do not navigate or follow.

The following hashes have no dedicated screen and therefore show the newsroom home:

- `#teams`
- `#local`
- `#fantasy-all`
- `#about`
- `#privacy`
- `#terms`

Fantasy article hashes are accepted by the general article route but currently render the default article content because no fantasy-specific article parser is implemented.

## 13. Current Product Boundaries

- The universe is simulated and not connected to live NFL data.
- No authentication or user account model exists.
- No write operations exist.
- Application data is fetched from the local FastAPI service at `http://localhost:8000`; ESPN and Unsplash provide remote images.
- Remote images are loaded from ESPN and Unsplash.
- There are no loading, retry, offline, or API error states.
- All screens are generated from the data and logic in `src/App.tsx`.

## 9. Debug Page (`#debug`, `src/DebugPage.tsx`)

Reached from the header's **LIVE** badge (now a link), or from a phone at `http://<Mac's IP>:8000/#debug`: the API serves the built site (`npm run build` → `dist/`) at `/`, since the Mac's firewall blocks Vite's port for other devices. Backend: `server/debug_api.py` (root PROJECT_SPEC.md §4.5). A password field takes `DEBUG_TOKEN` (stored in `localStorage` as `mu_debug_token`); without it the page is read-only (run buttons, Save and cell edits disabled). The header line shows the database, season and current week (refreshed every 10 s) and any running job. Four tabs (last one remembered in `localStorage`):

- **Control:** League state (season and current week inputs + Save). Runs: **Scan week**, **Backfill previous week**, **Game scan**, each with a one-line description and a confirm dialog (Remote Play takes the console), disabled while a job runs; an optional **Resume a stopped run** picker lists run folders not loaded yet (`resumable` from `/api/debug/state`: folders with a `weekly_run.log`, with mode and how far they got), since a run that stopped before its load has no `captures` row. The run panel shows the latest (or running) job's status pill, start time, **Stop** and its log (dark, auto-scrolling, polled every 3 s); Run history lists recent jobs (tap one to see its log); Recent captures lists the last 10 `captures` rows with errors. A **League transactions** card (`GET /api/debug/transactions`) lists unparsed and ambiguous rows to review, and the latest rows (history-only rows marked); the runs include **League transactions scan** (`transactions_scan`).
- **Tables:** table picker (tables and views with estimated row counts; last choice remembered), search across all columns, rows per page (25/50/100/200), prev/next with page and row count. Header click sorts (▲/▼), a filter box under each header (contains; `=`, `!=`, `>`, `>=`, `<`, `<=`; `null` / `!null`), primary keys marked 🔑, NULL shown as ∅. With the token, cells of base tables with a primary key are editable in place (Enter saves, Esc cancels, empty = NULL); generated and key columns and views are read-only. Typing is debounced 250 ms.
- **Endpoints:** every API route with method badges, query params and docstring line, filterable by path; GET routes without path params open in a new tab.
- **Docs:** the root spec, the pipeline migration plan and this frontend spec, rendered by the page's own Markdown renderer (headings, fenced code, tables, lists, inline code/bold).

Layout: one column on a phone, two on wide screens (Control); the table scrolls inside its own box with a sticky header.

