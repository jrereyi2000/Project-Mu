#!/usr/bin/env node
// Reads a College Football 27 PC Dynasty save into a small JSON facts file for Project Mu.
//
//   node cfb_save_reader.mjs <DYNASTY-save> [--out facts.json] [--pgid N ...] [--name "First Last" ...]
//   node cfb_save_reader.mjs <DYNASTY-save> --week <calendarYear> <week> [--team N] [--out-dir DIR]
//   node cfb_save_reader.mjs <DYNASTY-save> --depth [--week <calendarYear> <week>] [--team N] [--out-dir DIR]
//
// The save is copied to a temp file and only the copy is opened read-only (`saveOnChange: false`), so
// the canonical file is never touched — the same pattern as pc_save_reader.mjs's openCopy. The library
// (madden-franchise 4.4.1, the pin in package.json) auto-detects the college game type and its bundled
// CFB schema (C27_468_2); a Madden save is refused. `pc_save_reader.mjs` itself is NOT reusable here (it
// assumes 32 NFL teams, salary-cap fields and Madden's PLYR_* naming); this reader follows the CFB
// schema's own shape instead:
//
//   Player (FirstName/LastName/PresentationId/Position/OverallRating/TeamIndex/JerseyNum/Age)
//     -> GameStats[] / SeasonStats[] holders -> GameOffensiveStats / GameDefensiveStats / Season*Stats
//        rows, each row's SeasonGame reference resolved to SeasonYear/SeasonWeek/SeasonWeekType and
//        the Home/Away teams + scores on that SeasonGame.
//   Team rows carry their own TeamIndex field, which is the map key for player TeamIndex -> school
//   (row position in the largest Team table is not the TeamIndex).
//
// Default targets are the canonical cornerstones (docs/canonical_profiles/PHONE_LAYER.md): Davis and
// Franklin by the pgids verified in DYNASTY-MUNIVERSE-AUTOSAVE on 2026-12-11, Crawford by name until
// he enters the save. A player with an all-zero GameStats/SeasonStats reference (Davis before his
// first recorded game) reads as empty lists, never an error. Output is facts only — the phone-layer
// chats (or the V2 §9 draft bridge) turn it into prose.
//
// v3 (2026-12-12, PHONE_SIM_PLAN §10a / PHONE_LAYER §Weekly checkpoint v3 step 2) adds the two
// weekly-facts modes the phone layer archives:
//
//   --week <calendarYear> <week> [--team <TeamIndex>] [--out-dir <dir>]
//       The week's whole box score: every SeasonGame row for that (calendar year, week) — both
//       teams, score, quarters/OT, status, date and bowl — plus both teams' player rows grouped by
//       category (offense, defense, kicking, oline, off_return, def_return) with each player's
//       identity and raw stat row, and derived team totals. Also the week's schedule.
//       Writes <out-dir>/weeks/<year>/W<nn>/box.json, schedule.json and meta.json (source file,
//       save sha256, reader version, read_at, season/week, counts). Idempotent by sha256 + reader
//       version: a rerun on the same bytes skips the write and says so.
//
//   --depth [--week <calendarYear> <week>] [--team <TeamIndex>] [--out-dir <dir>]
//       Every team's six-deep depth chart at every position (DepthChart -> Player0..Player5), each
//       slot with pgid/name/position/OVR/class/TeamIndex, plus a per-team summary. The depth chart
//       is current-state only (it is not kept per week by the save), so with no --week it is written
//       to <out-dir>/depth/<current calendar season>/depth.json; with --week it is written beside
//       the week's box score as weeks/<year>/W<nn>/depth.json, which is what the weekly checkpoint
//       archives. Each comes with a depth.meta.json.
//
// The save's SeasonGame.SeasonYear counts from SeasonInfo.BaseCalendarYear (2026 in the canonical
// dynasty), so the flag takes the CALENDAR year (2028, 2029) and the reader converts. Saves are
// still opened as read-only temp copies; nothing here writes to a save.
//
// Schema facts this mode relies on (verified 2026-12-12, read-only): per-player game rows live in
// GameOffensiveStats / GameDefensiveStats / GameKickingStats / GameOLineStats /
// GameOffensiveKPReturnStats / GameDefensiveKPReturnStats; Player.GameStats is a holder reference and
// the holder (table `GameStats[]`) has GameStats0..GameStatsN slots, each a reference to one row; a
// row's SeasonGame resolves to the game and its OpposingTeam names the opponent. A team's players are
// selected by Player.TeamIndex (an OpposingTeam fallback covers a player whose current team differs
// from the one he played for). The save records no team-level time of possession, turnover total or
// fumbles-lost, so the box derives what the player rows support (sacks = DLINESACKS + ½·DLINEHALFSACK)
// and names the absent fields in meta.
//
// v4 (2026-12-13, audit-h M-4748 / 9f31ccba): the six HIGH/MED defects of the v1-v3 audit are fixed.
// A return row is a player's ONLY row (a kick/punt returner gets GameOffensiveKPReturnStats or
// GameDefensiveKPReturnStats *instead of* GameOffensiveStats/GameDefensiveStats, 0 overlap across all
// three real saves), and it carries his full offense/defense fields, so team totals sum offense across
// {offense, off_return} and defense across {defense, def_return}, de-duplicated by pgid in case a save
// ever holds both rows (return rows stay first-class, never dropped). `played` is gated on
// GameStatus (HomeWon/AwayWon/Tied): CFB reuses bowl/playoff SeasonGame rows for future weeks and
// leaves the previous season's scores on them, so a non-zero score alone is not a played game. The
// Player read now requests the schema's PT_* trait fields alongside *Rating, so card.traits_true is
// populated. GAME_FIELDS carries HomeTeam/AwayTeam, so team_schedule works without another target's
// GameStats forcing a full read. Weight decodes the schema's full 0..255 range (160..415 lb). Player
// rows are resolved through a deterministic, refusing lookup (a rostered row beats the TeamIndex 255
// unsigned/FCS sentinel; two rostered rows or two sentinel rows are an error, never arbitrary).
// TeamIndex 255 is the shared FCS/unsigned sentinel: such a player has team null and no team_schedule,
// and in the box an OpposingTeam reference decides his side before TeamIndex is consulted.
//
// v2 (2026-12-12, DYNASTY-TEMP end-of-season): each target player also carries
// `card` (scalar roster-card fields + every *Rating + true PT_* traits, with
// Height read as inches and Weight decoded raw+160 — verified on Franklin
// 69in/27->187 and Davis 77in/55->215), `games_totals` (numeric sums over the
// game rows, GAMERATING excluded as non-additive; a read-back check against
// SeasonStats), `awards` (AnnualAwards / AllAmAwards / WeeklyAwards /
// LastSeasonWeeklyAwards PlayerAward rows whose Player ref is the target),
// `rankings` (placement in every *RankingArray / HeismanRanking holder list
// that contains the target, with the top three names for context), and
// `team_schedule` (the player's team results for its latest played season,
// with bowl names resolved through SeasonGame.BowlGame). Top-level `context`
// carries the Franchise SeasonInfo subset. v1 fields are unchanged.
import { copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from 'fs';
import { createHash } from 'crypto';
import { tmpdir } from 'os';
import { basename, dirname, join } from 'path';
import { fileURLToPath, pathToFileURL } from 'url';
import Franchise from 'madden-franchise';
import { arrayRefs, arraySlots, decodeRef, plainFields, STAT_KINDS } from './lib.mjs';

export const CFB_READER_VERSION = 4;

// CFB assigns TeamIndex 255 to all five FCS teams and to every unsigned/unrostered player, so it names
// no school: it is the shared sentinel, not a team.
export const UNASSIGNED_TEAM_INDEX = 255;

export const CORNERSTONE_TARGETS = [
  { key: 'davis', pgid: 780785, name: "Trey'mane Davis" },
  { key: 'franklin', pgid: 897259, name: "Ka'Von Franklin" },
  { key: 'crawford', pgid: null, name: 'George Crawford' },
];

const PLAYER_FIELDS = [
  'FirstName', 'LastName', 'PresentationId', 'Position', 'OverallRating',
  'TeamIndex', 'JerseyNum', 'Age', 'GameStats', 'SeasonStats',
  // v2 card scalars (all read defensively: absent fields are simply undefined)
  'PLYR_HOME_TOWN', 'PLYR_HOME_STATE', 'PLYR_BIRTHDATE', 'Height', 'Weight',
  'SchoolYear', 'TraitDevelopment', 'ProspectStarRating', 'ExperiencePoints',
  'LegacyScore', 'BaseNILValue', 'SkillPoints', 'RecruitingDealbreaker',
  'IdealRecruitingPitch', 'YearlyAwardCount', 'PLYR_CONSECYEARSWITHTEAM',
  'HomePipeline', 'RunningStyleRating', 'StartingHotCold',
];

// Schema attribute names ending in "Rating" (the player's full rating card),
// falling back to the HB-relevant subset when the schema list is unreachable.
export function ratingFieldNames(attrNames) {
  const names = (attrNames ?? []).filter(n => typeof n === 'string' && n.endsWith('Rating'));
  return names.length ? names : [
    'SpeedRating', 'AccelerationRating', 'AgilityRating', 'CarryingRating',
    'CatchingRating', 'BreakTackleRating', 'TruckingRating', 'JukeMoveRating',
    'SpinMoveRating', 'StiffArmRating', 'BCVisionRating', 'AwarenessRating',
    'StrengthRating', 'StaminaRating', 'ToughnessRating', 'InjuryRating',
    'ConfidenceRating', 'KickReturnRating', 'MediumRouteRunningRating',
    'ShortRouteRunningRating', 'DeepRouteRunningRating', 'CatchInTrafficRating',
    'SpectacularCatchRating', 'JumpingRating', 'ChangeOfDirectionRating',
  ];
}

// The Player schema's PT_* behaviour flags (94 of them in C27_468_2). A record only holds the fields
// readRecords was asked for, so these must be requested or card.traits_true is always empty.
export function traitFieldNames(attrNames) {
  return (attrNames ?? []).filter(n => typeof n === 'string' && n.startsWith('PT_'));
}

// CFB Player.Weight is stored offset by 160 lb in the schema's 0..255 range
// (verified on DYNASTY-TEMP: Franklin raw 27 -> 187, Davis raw 55 -> 215,
// Pape Abdoulaye Sy raw 162 -> 322). Anything outside the byte range is not a
// weight in this encoding and decodes to null rather than a guess.
export function decodeWeightLbs(raw) {
  return Number.isInteger(raw) && raw >= 0 && raw <= 255 ? raw + 160 : null;
}

// Whether a SeasonGame row is a completed game. GameStatus owns this: CFB reuses bowl/playoff rows
// for future weeks and leaves the PREVIOUS season's scores on Unplayed/Unscheduled/HomeScheduled
// rows (audit-h M-4748 HIGH-2), so a non-zero score is only a fallback for a row with no status at all
// (old fixtures). Tied counts: it is a completed game with equal scores.
const PLAYED_GAME_STATUSES = new Set(['HomeWon', 'AwayWon', 'Tied']);
export function isPlayedGame(gameStatus, homeScore, awayScore) {
  if (typeof gameStatus === 'string' && gameStatus.length) return PLAYED_GAME_STATUSES.has(gameStatus);
  return Boolean((homeScore ?? 0) || (awayScore ?? 0));
}

// Scrimmage/placeholder SeasonGame rows that are not real games: the `Invalid_` status and the
// `Practice` placeholder team (audit-h M-4748 LOW-3).
export function isPlaceholderGameStatus(gameStatus) {
  return gameStatus === 'Invalid_';
}


// Numeric sums over a player's game rows (GAMERATING is a per-game average,
// not additive, so it is excluded; every other numeric stat field sums).
export function sumGameStats(games) {
  const totals = {};
  for (const entry of games ?? []) {
    for (const [k, v] of Object.entries(entry?.stats ?? {})) {
      if (k === 'GAMERATING' || typeof v !== 'number') continue;
      totals[k] = (totals[k] ?? 0) + v;
    }
  }
  return totals;
}

// One team's played results from resolved SeasonGame entries (the shape
// resolveGame returns): the latest season_year that has any played game
// involving the team, its record, and the sorted result list.
export function summarizeTeamSchedule(games, teamIndex) {
  const mine = (games ?? []).filter(g => {
    const hi = g?.home_team?.team_index;
    const ai = g?.away_team?.team_index;
    return (hi === teamIndex || ai === teamIndex) && isPlayedGame(g?.game_status, g?.home_score, g?.away_score);
  });
  if (!mine.length) return { season_year: null, record: { games: 0, wins: 0, losses: 0, ties: 0, points_for: 0, points_against: 0 }, games: [] };
  const seasonYear = Math.max(...mine.map(g => g.season_year ?? -1));
  const inSeason = mine
    .filter(g => g.season_year === seasonYear)
    .sort((a, b) => (a.season_week ?? 0) - (b.season_week ?? 0) || (a.season_week_type ?? '').localeCompare(b.season_week_type ?? '') || (a.season_game_num ?? 0) - (b.season_game_num ?? 0));
  const record = { games: inSeason.length, wins: 0, losses: 0, ties: 0, points_for: 0, points_against: 0 };
  const list = inSeason.map(g => {
    const home = g.home_team?.team_index === teamIndex;
    const pf = home ? g.home_score : g.away_score;
    const pa = home ? g.away_score : g.home_score;
    const result = pf > pa ? 'W' : pf < pa ? 'L' : 'T';
    if (result === 'W') record.wins++;
    else if (result === 'L') record.losses++;
    else record.ties++;
    record.points_for += pf ?? 0;
    record.points_against += pa ?? 0;
    return {
      season_week_type: g.season_week_type ?? null,
      season_week: g.season_week ?? null,
      bowl_name: g.bowl_name ?? null,
      opponent: home ? g.away_team ?? null : g.home_team ?? null,
      home,
      team_score: pf ?? null,
      opponent_score: pa ?? null,
      result,
    };
  });
  return { season_year: seasonYear, record, games: list };
}
const GAME_FIELDS = [
  'SeasonYear', 'SeasonWeek', 'SeasonWeekType', 'SeasonGameNum',
  // HomeTeam/AwayTeam are Team references: without them readTeamGames can only match a team when
  // another target's GameStats happened to force a full table read first (audit-h M-4748 HIGH-4).
  'HomeTeam', 'AwayTeam',
  'HomeScore', 'AwayScore', 'HomeScoreOT', 'AwayScoreOT', 'GameStatus', 'IsSimmed',
  'HomeScoreQuarter1', 'HomeScoreQuarter2', 'HomeScoreQuarter3', 'HomeScoreQuarter4',
  'AwayScoreQuarter1', 'AwayScoreQuarter2', 'AwayScoreQuarter3', 'AwayScoreQuarter4',
  'BowlGame',
];
const STAT_REF_FIELDS = ['SeasonGame', 'OpposingTeam'];

// The six per-player game-stat tables, in the order the box score groups them (STAT_KINDS maps the
// name to the bucket; the same buckets hold the Season* tables read by the facts-strip mode).
export const GAME_STAT_TABLES = [
  ['GameOffensiveStats', 'offense'],
  ['GameDefensiveStats', 'defense'],
  ['GameKickingStats', 'kicking'],
  ['GameOLineStats', 'oline'],
  ['GameOffensiveKPReturnStats', 'off_return'],
  ['GameDefensiveKPReturnStats', 'def_return'],
];
export const BOX_CATEGORIES = GAME_STAT_TABLES.map(([, kind]) => kind);
export const DEPTH_SLOTS = 6;

export const BOX_PLAYER_FIELDS = [
  'FirstName', 'LastName', 'PresentationId', 'Position', 'TeamIndex', 'JerseyNum',
  'OverallRating', 'SchoolYear', 'GameStats',
];
export const DEPTH_PLAYER_FIELDS = [
  'FirstName', 'LastName', 'PresentationId', 'Position', 'TeamIndex', 'JerseyNum',
  'OverallRating', 'SchoolYear',
];

// The facts archive is the canonical_profiles state folder's facts tree (PHONE_LAYER §Persistence:
// `state/facts/`), two levels up from pipeline/save_reader. --out-dir overrides it.
export const DEFAULT_FACTS_ROOT = join(dirname(fileURLToPath(import.meta.url)), '..', '..', 'docs', 'canonical_profiles', 'state', 'facts');

// A box-score game's resolved identity + both teams. Kept separate from resolveGameRecord so the
// existing facts-strip output is untouched.
function gameHeader(game, calendarYear) {
  return {
    season_year: game.season_year,
    calendar_year: calendarYear,
    season_week: game.season_week,
    season_week_type: game.season_week_type,
    season_game_num: game.season_game_num,
    bowl_name: game.bowl_name,
    game_status: game.game_status,
    is_simmed: game.is_simmed,
  };
}

function teamScoreSide(team, score, quarters, scoreOt) {
  return {
    team_index: team?.team_index ?? null,
    display_name: team?.display_name ?? null,
    long_name: team?.long_name ?? null,
    nickname: team?.nickname ?? null,
    presentation_id: team?.presentation_id ?? null,
    score: score ?? null,
    quarters: quarters ?? [],
    score_ot: scoreOt ?? null,
  };
}

// A Player record's identity fields, as the depth chart and the box score both emit them. `class` is
// the save's own SchoolYear enum name (Freshman/Sophomore/Junior/Senior), not a calendar year.
export function playerIdentity(record) {
  const first = get(record, 'FirstName') ?? null;
  const last = get(record, 'LastName') ?? null;
  const name = [first, last].filter(Boolean).join(' ') || null;
  return {
    pgid: get(record, 'PresentationId') ?? null,
    first_name: first,
    last_name: last,
    name,
    position: get(record, 'Position') ?? null,
    overall: get(record, 'OverallRating') ?? null,
    class: get(record, 'SchoolYear') ?? null,
    jersey_num: get(record, 'JerseyNum') ?? null,
    team_index: get(record, 'TeamIndex') ?? null,
  };
}

// SeasonGame.SeasonYear counts from SeasonInfo.BaseCalendarYear (2026 in the canonical dynasty), so
// the --week flag takes the calendar year. Without a base the argument is used as the raw season year.
export function resolveSeasonTarget(seasonInfo, calendarYear) {
  const base = seasonInfo?.BaseCalendarYear ?? null;
  if (!Number.isInteger(base)) return { season_year: calendarYear, calendar_year: calendarYear, base_calendar_year: null };
  return { season_year: calendarYear - base, calendar_year: calendarYear, base_calendar_year: base };
}

export function weekDir(factsRoot, calendarYear, week) {
  return join(factsRoot, 'weeks', String(calendarYear), `W${String(week).padStart(2, '0')}`);
}

export function depthDir(factsRoot, calendarYear) {
  return join(factsRoot, 'depth', String(calendarYear));
}

const statNumber = (row, field) => {
  const v = Number(row?.stats?.[field]);
  return Number.isFinite(v) ? v : 0;
};

// Derived team totals from one side's player rows — only sums the stat tables actually carry. The
// save records no team time of possession, no team turnover total and no fumbles-lost, so none is
// invented here; sacks are DLINESACKS + ½·DLINEHALFSACK (the load_save convention), rounded to a
// tenth because a half sack is a real value.
//
// A return row is first class: a kick/punt returner gets ONLY a GameOffensiveKPReturnStats or
// GameDefensiveKPReturnStats row (0 overlap with the offense/defense tables across all three real
// saves), and that row carries his full offense/defense fields as well as KRET*/PRET* (audit-h M-4748
// HIGH-1). So offense sums across {offense, off_return} and defense across {defense, def_return}. If a
// save ever holds both rows for one player in one game (a synthetic caller, or a future game build),
// the rows are de-duplicated by pgid so the player is counted once, not dropped.
// A row's owner: the Player table row when the reader supplies it (unique per player record, so two
// different players who happen to share a PresentationId are never merged), else the pgid.
const rowIdentityKey = row => {
  if (row?.player_row != null) return `row:${row.player_row}`;
  if (row?.pgid != null) return `pgid:${row.pgid}`;
  return null;
};

export function dedupeStatRows(rows) {
  const seen = new Set();
  const out = [];
  for (const row of rows ?? []) {
    const key = rowIdentityKey(row);
    if (key != null) {
      if (seen.has(key)) continue;
      seen.add(key);
    }
    out.push(row);
  }
  return out;
}

export function deriveTeamTotals(categories) {
  const rows = kind => categories?.[kind] ?? [];
  const sum = (kind, field) => rows(kind).reduce((acc, row) => acc + statNumber(row, field), 0);
  const sumRows = (list, field) => (list ?? []).reduce((acc, row) => acc + statNumber(row, field), 0);
  // Offense: the offense table plus every return row that is not already in it (dedupe keeps the
  // offense row first when a player somehow has both).
  const offenseRows = dedupeStatRows([...rows('offense'), ...rows('off_return')]);
  const defenseRows = dedupeStatRows([...rows('defense'), ...rows('def_return')]);
  // Returns: KRET*/PRET* live only in the two return tables and are never duplicated into the
  // offense/defense rows, so they are counted from the return tables alone.
  const returnRows = dedupeStatRows([...rows('off_return'), ...rows('def_return')]);
  const off = {
    rush_yds: sumRows(offenseRows, 'RUSHYARDS'),
    rush_att: sumRows(offenseRows, 'RUSHATTEMPTS'),
    rush_td: sumRows(offenseRows, 'RUSHTDS'),
    fumbles: sumRows(offenseRows, 'RUSHFUMBLES'),
    pass_yds: sumRows(offenseRows, 'PASSYARDS'),
    pass_comp: sumRows(offenseRows, 'PASSCOMPLETED'),
    pass_att: sumRows(offenseRows, 'PASSATTEMPTS'),
    pass_td: sumRows(offenseRows, 'PASSTDS'),
    pass_int: sumRows(offenseRows, 'PASSINTS'),
    rec: sumRows(offenseRows, 'RECEIVECATCHES'),
    rec_yds: sumRows(offenseRows, 'RECEIVEYARDS'),
    rec_td: sumRows(offenseRows, 'RECEIVETDS'),
  };
  off.total_yds = off.rush_yds + off.pass_yds;
  const def = {
    tackles: sumRows(defenseRows, 'DEFTACKLES'),
    assists: sumRows(defenseRows, 'ASSDEFTACKLES'),
    tfl: sumRows(defenseRows, 'DEFTACKLESFORLOSS'),
    sacks: Math.round((sumRows(defenseRows, 'DLINESACKS') + 0.5 * sumRows(defenseRows, 'DLINEHALFSACK')) * 10) / 10,
    ints: sumRows(defenseRows, 'DSECINTS'),
    int_return_yds: sumRows(defenseRows, 'DSECINTRETURNYARDS'),
    forced_fumbles: sumRows(defenseRows, 'DLINEFORCEDFUMBLES'),
    fumble_recoveries: sumRows(defenseRows, 'DLINEFUMBLERECOVERIES'),
    pass_deflections: sumRows(defenseRows, 'DEFPASSDEFLECTIONS'),
    safeties: sumRows(defenseRows, 'DLINESAFETIES'),
  };
  const kick = {
    fg_made: sum('kicking', 'KICKFGMADE'),
    fg_att: sum('kicking', 'KICKFGATTEMPTS'),
    fg_long: rows('kicking').reduce((acc, row) => Math.max(acc, statNumber(row, 'KICKFGLONGEST')), 0),
    xp_made: sum('kicking', 'KICKEPMADE'),
    xp_att: sum('kicking', 'KICKEPATTEMPTS'),
    punts: sum('kicking', 'PUNTATTEMPTS'),
    punt_yds: sum('kicking', 'PUNTYARDS'),
    kickoffs: sum('kicking', 'KICKNUMKICKOFFS'),
    touchbacks: sum('kicking', 'KICKTOUCHBACKS'),
  };
  const oline = {
    pancakes: sum('oline', 'OLINEPANCAKES'),
    sacks_allowed: sum('oline', 'OLINESACKSALLOWED'),
  };
  const returns = {
    kick_returns: sumRows(returnRows, 'KRETATTEMPTS'),
    kick_return_yds: sumRows(returnRows, 'KRETYARDS'),
    kick_return_td: sumRows(returnRows, 'KRETTDS'),
    punt_returns: sumRows(returnRows, 'PRETATTEMPTS'),
    punt_return_yds: sumRows(returnRows, 'PRETYARDS'),
    punt_return_td: sumRows(returnRows, 'PRETTDS'),
  };
  return { offense: off, defense: def, kicking: kick, oline, returns };
}

function emptyBoxCategories() {
  return Object.fromEntries(BOX_CATEGORIES.map(kind => [kind, []]));
}

const byNameThenId = (a, b) => String(a.name ?? '').localeCompare(String(b.name ?? '')) || (a.pgid ?? 0) - (b.pgid ?? 0);

// Every player's game-stat rows, keyed "<tableId>:<row>" -> the Player table row that holds them.
// Built from the Player.GameStats holders, which is where the save keeps the per-row attribution.
async function buildStatIndex(franchise) {
  // `records` is empty until readRecords runs, so sorting by records.length here was a no-op;
  // a CFB save has one Player table (audit-h M-4748 NIT-1).
  const playerTable = franchise.getAllTablesByName('Player')[0];
  if (!playerTable) throw new Error('save has no Player table');
  await playerTable.readRecords(BOX_PLAYER_FIELDS);
  const playerTableId = playerTable.header?.tableId ?? playerTable.tableId ?? null;
  const holderTable = franchise.getAllTablesByName('GameStats[]')[0];
  const refs = new Map();
  let holders = 0;
  if (holderTable) {
    await holderTable.readRecords();
    for (const [row, player] of playerTable.records.entries()) {
      if (player.isEmpty) continue;
      const ref = decodeRef(get(player, 'GameStats'));
      if (!ref || ref.table !== (holderTable.header?.tableId ?? holderTable.tableId)) continue;
      const holder = holderTable.records[ref.row];
      if (!holder || holder.isEmpty) continue;
      holders++;
      for (const slot of arraySlots(fieldNames(holder))) {
        const r = decodeRef(get(holder, slot));
        if (r) refs.set(`${r.table}:${r.row}`, row);
      }
    }
  }
  return { playerTable, playerTableId, refs, holders };
}

// A `Practice` team row is a scrimmage placeholder, not a school (audit-h M-4748 LOW-3).
function isPracticeTeam(team) {
  return [team?.display_name, team?.long_name, team?.nickname]
    .some(v => normalizeName(v) === 'practice');
}

async function readGamesForWeek(franchise, tables, seasonYear, week, teamIndex) {
  const games = [];
  for (const t of franchise.getAllTablesByName('SeasonGame')) {
    await t.readRecords();
    const tableId = t.header?.tableId ?? t.tableId ?? null;
    for (const [row, rec] of t.records.entries()) {
      if (!rec || rec.isEmpty) continue;
      if (get(rec, 'SeasonYear') !== seasonYear || get(rec, 'SeasonWeek') !== week) continue;
      // Scrimmage junk: the `Invalid_` status and the `Practice` placeholder team are not games.
      if (isPlaceholderGameStatus(get(rec, 'GameStatus'))) continue;
      const game = await resolveGameRecord(tables, rec);
      if (!game) continue;
      if (isPracticeTeam(game.home_team) || isPracticeTeam(game.away_team)) continue;
      if (teamIndex != null && game.home_team?.team_index !== teamIndex && game.away_team?.team_index !== teamIndex) continue;
      games.push({
        key: `${tableId}:${row}`,
        table_id: tableId,
        row,
        game,
        // The encoded Team references, so a stat row's OpposingTeam can be matched exactly before
        // Player.TeamIndex is consulted (TeamIndex 255 is shared by every FCS team and unsigned
        // player; audit-h M-4748 MED-3).
        home_ref: get(rec, 'HomeTeam') ?? null,
        away_ref: get(rec, 'AwayTeam') ?? null,
        meta: {
          date: {
            month: get(rec, 'GameDateMonth') ?? null,
            day: get(rec, 'GameDateDay') ?? null,
            day_of_week: get(rec, 'DayOfWeek') ?? null,
          },
          attendance: get(rec, 'Attendance') ?? null,
          is_overtime: get(rec, 'IsOvertimeGame') ?? null,
        },
      });
    }
  }
  return games.sort((a, b) => (a.game.season_game_num ?? 0) - (b.game.season_game_num ?? 0) || a.key.localeCompare(b.key));
}

const sameRef = (a, b) => Boolean(a && b && a.table === b.table && a.row === b.row);

// Buckets the stat rows whose SeasonGame is one of `weekGames` by game and side, resolving the player
// through the stat index. A row's OpposingTeam reference decides the side first: it is exact, where
// Player.TeamIndex is not (255 is the shared FCS/unsigned sentinel, so an FCS-vs-FBS game or a player
// who left the team could misattribute; audit-h M-4748 MED-3). TeamIndex is the fallback for a row
// whose OpposingTeam is missing or was cleared. Rows whose owner or side cannot be resolved are
// counted and skipped, never fatal.
async function collectWeekRows(franchise, tables, statIndex, weekGames) {
  const statTables = new Map();
  for (const [name] of GAME_STAT_TABLES) {
    const t = franchise.getAllTablesByName(name)[0];
    if (!t) continue;
    await t.readRecords();
    statTables.set(t.header?.tableId ?? t.tableId, t);
  }
  const byKey = new Map(weekGames.map(g => [g.key, { home: emptyBoxCategories(), away: emptyBoxCategories() }]));
  const gameByKey = new Map(weekGames.map(g => [g.key, g]));
  const playerTable = statIndex.playerTable;
  let rows = 0;
  let unresolved = 0;
  for (const [statKey, playerRow] of statIndex.refs) {
    const [tableId, rowIndex] = statKey.split(':').map(Number);
    const t = statTables.get(tableId);
    if (!t) continue;
    const rec = t.records[rowIndex];
    if (!rec || rec.isEmpty) continue;
    const gameRef = decodeRef(get(rec, 'SeasonGame'));
    if (!gameRef) continue;
    const key = `${gameRef.table}:${gameRef.row}`;
    const gameBuckets = byKey.get(key);
    if (!gameBuckets) continue;
    const player = playerTable.records[playerRow];
    if (!player || player.isEmpty) { unresolved++; continue; }
    const game = gameByKey.get(key);
    const homeIndex = game.game.home_team?.team_index ?? null;
    const awayIndex = game.game.away_team?.team_index ?? null;
    const homeRef = decodeRef(game.home_ref);
    const awayRef = decodeRef(game.away_ref);
    const opponentRef = decodeRef(get(rec, 'OpposingTeam'));
    let side = null;
    // The row's OpposingTeam is the other school: an away-team opponent means this row is the home
    // team's player, and vice versa. Only consulted when both game refs resolved.
    if (opponentRef && homeRef && awayRef) {
      if (sameRef(opponentRef, awayRef)) side = 'home';
      else if (sameRef(opponentRef, homeRef)) side = 'away';
    }
    if (!side) {
      const playerTeam = get(player, 'TeamIndex') ?? null;
      side = playerTeam != null && playerTeam === homeIndex ? 'home'
        : playerTeam != null && playerTeam === awayIndex ? 'away' : null;
    }
    if (!side) {
      const opponent = await resolveTeamRef(tables, get(rec, 'OpposingTeam'));
      const opponentIndex = opponent?.team_index ?? null;
      side = opponentIndex !== null && opponentIndex === awayIndex ? 'home'
        : opponentIndex !== null && opponentIndex === homeIndex ? 'away' : null;
    }
    if (!side) { unresolved++; continue; }
    const sideBuckets = gameBuckets[side];
    const kind = STAT_KINDS[t.name];
    if (!kind || !sideBuckets[kind]) continue;
    sideBuckets[kind].push({
      ...playerIdentity(player),
      player_row: playerRow,
      table: t.name,
      stats: plainFields(rec, fieldNames(rec), STAT_REF_FIELDS),
    });
    rows++;
  }
  for (const sideBuckets of byKey.values()) {
    for (const side of ['home', 'away']) {
      for (const kind of BOX_CATEGORIES) sideBuckets[side][kind].sort(byNameThenId);
    }
  }
  return { rowsByGame: byKey, rows, unresolved };
}

// readGamesForWeek and collectWeekRows share the caller's tables cache; nothing else is needed here.

function buildWeekGameEntry(weekGame, rows, calendarYear) {
  const g = weekGame.game;
  const homeRows = rows?.home ?? emptyBoxCategories();
  const awayRows = rows?.away ?? emptyBoxCategories();
  const countRows = cats => BOX_CATEGORIES.reduce((acc, kind) => acc + (cats[kind]?.length ?? 0), 0);
  return {
    game_key: weekGame.key,
    table_id: weekGame.table_id,
    row: weekGame.row,
    ...gameHeader(g, calendarYear),
    is_overtime: weekGame.meta?.is_overtime ?? null,
    played: isPlayedGame(g.game_status, g.home_score, g.away_score),
    date: weekGame.meta?.date ?? { month: null, day: null, day_of_week: null },
    attendance: weekGame.meta?.attendance ?? null,
    home: teamScoreSide(g.home_team, g.home_score, g.home_quarters, g.home_score_ot),
    away: teamScoreSide(g.away_team, g.away_score, g.away_quarters, g.away_score_ot),
    counts: { home: countRows(homeRows), away: countRows(awayRows), total: countRows(homeRows) + countRows(awayRows) },
    players: { home: homeRows, away: awayRows },
    team_totals: { home: deriveTeamTotals(homeRows), away: deriveTeamTotals(awayRows) },
  };
}

function scheduleEntry(weekGame, calendarYear) {
  const g = weekGame.game;
  return {
    game_key: weekGame.key,
    season_year: g.season_year,
    calendar_year: calendarYear,
    season_week: g.season_week,
    season_week_type: g.season_week_type,
    season_game_num: g.season_game_num,
    game_status: g.game_status,
    bowl_name: g.bowl_name,
    played: isPlayedGame(g.game_status, g.home_score, g.away_score),
    home: { team_index: g.home_team?.team_index ?? null, display_name: g.home_team?.display_name ?? null, score: g.home_score ?? null },
    away: { team_index: g.away_team?.team_index ?? null, display_name: g.away_team?.display_name ?? null, score: g.away_score ?? null },
  };
}

// Every team's six-deep chart, from the largest Team table's DepthChart row. Position field order is
// the schema's (3DRB, C, CB, ...); LockedEntries is not a position. A slot past six is ignored and an
// empty or foreign slot stays null, so holes keep their depth (Player0 is always the starter).
async function readDepthData(franchise, tables, teamIndexFilter) {
  // `records` is empty until readRecords runs, so sorting by records.length here was a no-op;
  // a CFB save has one Player table (audit-h M-4748 NIT-1).
  const playerTable = franchise.getAllTablesByName('Player')[0];
  if (!playerTable) throw new Error('save has no Player table');
  await playerTable.readRecords(DEPTH_PLAYER_FIELDS);
  const playerTableId = playerTable.header?.tableId ?? playerTable.tableId ?? null;
  let teamTable = null;
  for (const t of franchise.getAllTablesByName('Team')) {
    await t.readRecords(['DisplayName', 'LongName', 'NickName', 'PresentationId', 'TeamIndex', 'DepthChart']);
    if (!teamTable || t.records.length > teamTable.records.length) teamTable = t;
  }
  if (!teamTable) throw new Error('save has no Team table');
  const teams = [];
  for (const team of teamTable.records) {
    if (!team || team.isEmpty) continue;
    const teamIndex = get(team, 'TeamIndex') ?? null;
    if (teamIndexFilter != null && teamIndex !== teamIndexFilter) continue;
    const dcRef = decodeRef(get(team, 'DepthChart'));
    if (!dcRef) continue;
    const dcTable = await tables.byId(dcRef.table);
    const dc = dcTable?.records[dcRef.row];
    if (!dc || dc.isEmpty) continue;
    const positions = {};
    let filledSlots = 0;
    const pgids = new Set();
    for (const pos of fieldNames(dc)) {
      if (pos === 'LockedEntries') continue;
      const slots = Array(DEPTH_SLOTS).fill(null);
      const pref = decodeRef(get(dc, pos));
      const holderTable = pref ? await tables.byId(pref.table) : null;
      const holder = holderTable?.records[pref?.row];
      if (holder && !holder.isEmpty) {
        arraySlots(fieldNames(holder)).forEach((slotName, depth) => {
          if (depth >= DEPTH_SLOTS) return;
          const ref = decodeRef(get(holder, slotName));
          if (!ref || ref.table !== playerTableId) return;
          const player = playerTable.records[ref.row];
          if (!player || player.isEmpty) return;
          slots[depth] = playerIdentity(player);
          pgids.add(get(player, 'PresentationId'));
          filledSlots++;
        });
      }
      positions[pos] = slots;
    }
    teams.push({
      team_index: teamIndex,
      display_name: get(team, 'DisplayName') ?? null,
      long_name: get(team, 'LongName') ?? null,
      nickname: get(team, 'NickName') ?? null,
      presentation_id: get(team, 'PresentationId') ?? null,
      summary: {
        positions: Object.keys(positions).length,
        positions_filled: Object.values(positions).filter(slots => slots.some(Boolean)).length,
        filled_slots: filledSlots,
        players: pgids.size,
      },
      positions,
    });
  }
  return teams.sort((a, b) => (a.team_index ?? 0) - (b.team_index ?? 0));
}

function sha256File(path) {
  return createHash('sha256').update(readFileSync(path)).digest('hex');
}

function readJsonIfExists(path) {
  try { return JSON.parse(readFileSync(path, 'utf8')); } catch { return null; }
}

function writeJsonIfChanged(path, value) {
  const text = `${JSON.stringify(value, null, 2)}\n`;
  mkdirSync(dirname(path), { recursive: true });
  writeFileSync(path, text);
  return true;
}


const fieldNames = record => Object.keys(record.fields);
const get = (record, key) => { try { return record?.[key]; } catch { return undefined; } };

export function normalizeName(name) {
  return String(name ?? '').toLowerCase().replace(/[^a-z0-9]/g, '');
}

// A pgid or a name can name more than one Player row: CFB reuses PresentationIds (pgid 3472 is Trey
// Kingston, TeamIndex 1, and Aaron Brisker, TeamIndex 255, on all three real saves) and many names
// repeat (149 normalized duplicates on DYNASTY-TEMP, 96 with two rostered rows). Resolution is
// deterministic and refuses to guess, unlike the old first/last-row behaviour (audit-h M-4748 MED-4):
// a rostered row (TeamIndex other than the 255 sentinel) beats sentinel rows; two rostered rows, or
// two or more sentinel rows with no rostered row, are an error.
export function resolvePlayerCandidate(candidates, label) {
  const list = (candidates ?? []).filter(Boolean);
  if (!list.length) return null;
  const rostered = list.filter(c => (c.teamIndex ?? c.record?.TeamIndex) !== UNASSIGNED_TEAM_INDEX);
  const pool = rostered.length ? rostered : list;
  if (pool.length === 1) return pool[0];
  const rows = pool.map(c => c.row).join(', ');
  const kind = rostered.length ? 'rostered' : 'unrostered';
  throw new Error(`${label}: ${pool.length} ${kind} players share it (rows ${rows}); refusing to pick one — target the one you mean with --pgid`);
}

export function parseArgs(argv) {
  const args = { save: null, out: null, targets: [], week: null, depth: false, teamIndex: null, outDir: null };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    // A flag whose value is missing is a usage error, not a silent null (audit-h M-4748 NIT-2).
    const takeValue = flag => {
      const v = argv[i + 1];
      if (v === undefined) throw new Error(`${flag} needs a value`);
      i += 1;
      return v;
    };
    if (a === '--out') args.out = takeValue('--out');
    else if (a === '--out-dir') args.outDir = takeValue('--out-dir');
    else if (a === '--week') {
      const year = Number(argv[++i]);
      const week = Number(argv[++i]);
      if (!Number.isInteger(year) || !Number.isInteger(week)) throw new Error('--week needs an integer calendar year and week: --week 2028 1');
      args.week = { year, week };
    } else if (a === '--depth') args.depth = true;
    else if (a === '--team') {
      const teamIndex = Number(argv[++i]);
      if (!Number.isInteger(teamIndex)) throw new Error('--team needs an integer TeamIndex, for example --team 63');
      args.teamIndex = teamIndex;
    } else if (a === '--pgid') {
      const pgid = Number(argv[++i]);
      if (!Number.isInteger(pgid)) throw new Error('--pgid needs an integer PresentationId');
      args.targets.push({ key: null, pgid, name: null });
    } else if (a === '--name') args.targets.push({ key: null, pgid: null, name: takeValue('--name') });
    else if (a.startsWith('--')) throw new Error(`unknown flag ${a}`);
    else if (!args.save) args.save = a;
    else throw new Error(`unexpected argument ${a}`);
  }
  if (!args.save) {
    throw new Error('usage: node cfb_save_reader.mjs <DYNASTY-save> [--out facts.json] [--pgid N ...] [--name "First Last" ...]'
      + ' | --week <calendarYear> <week> [--team N] | --depth [--week <calendarYear> <week>] [--team N] [--out-dir DIR]');
  }
  return args;
}

// Games sort by (season_year, season_week, season_game_num); stat rows without a resolvable game last.
export function compareGameEntries(a, b) {
  const ka = [a.game?.season_year ?? Infinity, a.game?.season_week ?? Infinity, a.game?.season_game_num ?? Infinity];
  const kb = [b.game?.season_year ?? Infinity, b.game?.season_week ?? Infinity, b.game?.season_game_num ?? Infinity];
  for (let i = 0; i < ka.length; i++) if (ka[i] !== kb[i]) return ka[i] - kb[i];
  return 0;
}

async function openCopy(savePath) {
  const dir = mkdtempSync(join(tmpdir(), 'mu-cfb-save-'));
  try {
    const copy = join(dir, basename(savePath));
    copyFileSync(savePath, copy);
    const sha256 = sha256File(copy);
    const sizeBytes = statSync(copy).size;
    const franchise = await Franchise.create(copy, { autoParse: true, saveOnChange: false });
    return { franchise, sha256, sizeBytes, cleanup: () => rmSync(dir, { recursive: true, force: true }) };
  } catch (err) {
    // Do not leak the temp directory when the copy or the open throws (audit-h M-4748 NIT-3).
    rmSync(dir, { recursive: true, force: true });
    throw err;
  }
}

// Lazily-read tables cached by id, mirroring pc_save_reader.mjs's tableReader.
function makeTables(franchise) {
  const byId = new Map();
  return {
    byId: async id => {
      if (!byId.has(id)) {
        const t = franchise.getTableById(id);
        if (!t) return null;
        await t.readRecords();
        byId.set(id, t);
      }
      return byId.get(id);
    },
  };
}

function teamSummary(record) {
  if (!record || record.isEmpty) return null;
  return {
    team_index: get(record, 'TeamIndex') ?? null,
    display_name: get(record, 'DisplayName') ?? null,
    long_name: get(record, 'LongName') ?? null,
    nickname: get(record, 'NickName') ?? null,
    presentation_id: get(record, 'PresentationId') ?? null,
  };
}

// TeamIndex -> school, from the largest Team table's own TeamIndex field (row order is not the index).
async function buildTeamMap(franchise) {
  const tables = franchise.getAllTablesByName('Team');
  let largest = null;
  for (const t of tables) {
    await t.readRecords(['DisplayName', 'LongName', 'NickName', 'PresentationId', 'TeamIndex']);
    if (!largest || t.records.length > largest.records.length) largest = t;
  }
  const byIndex = new Map();
  for (const r of largest?.records ?? []) {
    const s = teamSummary(r);
    if (s && s.team_index != null && !byIndex.has(s.team_index)) byIndex.set(s.team_index, s);
  }
  return byIndex;
}

async function resolveTeamRef(tables, bits) {
  const ref = decodeRef(bits);
  if (!ref) return null;
  const t = await tables.byId(ref.table);
  return teamSummary(t?.records[ref.row]);
}

// SeasonGame.BowlGame -> the BowlGame definition row's Name (null off-bowl).
async function resolveBowlName(tables, bits) {
  const ref = decodeRef(bits);
  if (!ref) return null;
  const t = await tables.byId(ref.table);
  const rec = t?.records[ref.row];
  if (!rec || rec.isEmpty) return null;
  return get(rec, 'Name') ?? null;
}

async function resolveGame(tables, bits) {
  const ref = decodeRef(bits);
  if (!ref) return null;
  const t = await tables.byId(ref.table);
  const g = t?.records[ref.row];
  if (!g || g.isEmpty) return null;
  return resolveGameRecord(tables, g);
}

async function resolveGameRecord(tables, g) {
  if (!g || g.isEmpty) return null;
  const quarters = prefix => [1, 2, 3, 4].map(n => get(g, `${prefix}${n}`) ?? null);
  return {
    season_year: get(g, 'SeasonYear') ?? null,
    season_week_type: get(g, 'SeasonWeekType') ?? null,
    season_week: get(g, 'SeasonWeek') ?? null,
    season_game_num: get(g, 'SeasonGameNum') ?? null,
    home_team: await resolveTeamRef(tables, get(g, 'HomeTeam')),
    away_team: await resolveTeamRef(tables, get(g, 'AwayTeam')),
    home_score: get(g, 'HomeScore') ?? null,
    away_score: get(g, 'AwayScore') ?? null,
    home_score_ot: get(g, 'HomeScoreOT') ?? null,
    away_score_ot: get(g, 'AwayScoreOT') ?? null,
    bowl_name: await resolveBowlName(tables, get(g, 'BowlGame')),
    home_quarters: quarters('HomeScoreQuarter'),
    away_quarters: quarters('AwayScoreQuarter'),
    game_status: get(g, 'GameStatus') ?? null,
    is_simmed: get(g, 'IsSimmed') ?? null,
  };
}

// Follows a Player.GameStats / Player.SeasonStats array reference to its stat rows (pc_save_reader pattern:
// an all-zero holder reference is simply an empty list; a degenerate row is skipped, never fatal).
async function readStatRows(tables, bits) {
  const ref = decodeRef(bits);
  if (!ref) return [];
  const holderTable = await tables.byId(ref.table);
  const holder = holderTable?.records[ref.row];
  if (!holder || holder.isEmpty) return [];
  const rows = [];
  for (const item of arrayRefs(holder, fieldNames(holder))) {
    const t = await tables.byId(item.table);
    const s = t?.records[item.row];
    if (!s || s.isEmpty) continue;
    try {
      const names = fieldNames(s);
      const entry = {
        kind: STAT_KINDS[t.name] ?? t.name,
        table: t.name,
        stats: plainFields(s, names, STAT_REF_FIELDS),
      };
      if (names.includes('SeasonGame')) entry.game = await resolveGame(tables, get(s, 'SeasonGame'));
      if (names.includes('OpposingTeam')) entry.opponent = await resolveTeamRef(tables, get(s, 'OpposingTeam'));
      rows.push(entry);
    } catch {
      continue;
    }
  }
  return rows.sort(compareGameEntries);
}

function playerCard(record) {
  const names = fieldNames(record);
  const heightRaw = get(record, 'Height') ?? null;
  const weightRaw = get(record, 'Weight') ?? null;
  const ratings = {};
  for (const k of names) {
    if (!k.endsWith('Rating')) continue;
    const v = get(record, k);
    if (typeof v === 'number') ratings[k] = v;
  }
  return {
    hometown: get(record, 'PLYR_HOME_TOWN') ?? null,
    home_state: get(record, 'PLYR_HOME_STATE') ?? null,
    birthdate_raw: get(record, 'PLYR_BIRTHDATE') ?? null,
    height_raw: heightRaw,
    height_inches: Number.isInteger(heightRaw) && heightRaw >= 48 && heightRaw <= 96 ? heightRaw : null,
    weight_raw: weightRaw,
    weight_lbs: decodeWeightLbs(weightRaw),
    school_year: get(record, 'SchoolYear') ?? null,
    trait_development: get(record, 'TraitDevelopment') ?? null,
    prospect_stars: get(record, 'ProspectStarRating') ?? null,
    experience_points: get(record, 'ExperiencePoints') ?? null,
    legacy_score: get(record, 'LegacyScore') ?? null,
    base_nil_value: get(record, 'BaseNILValue') ?? null,
    skill_points: get(record, 'SkillPoints') ?? null,
    recruiting_dealbreaker: get(record, 'RecruitingDealbreaker') ?? null,
    ideal_recruiting_pitch: get(record, 'IdealRecruitingPitch') ?? null,
    yearly_award_count: get(record, 'YearlyAwardCount') ?? null,
    consecutive_years_with_team: get(record, 'PLYR_CONSECYEARSWITHTEAM') ?? null,
    home_pipeline: get(record, 'HomePipeline') ?? null,
    running_style: get(record, 'RunningStyleRating') ?? null,
    starting_hot_cold: get(record, 'StartingHotCold') ?? null,
    ratings,
    traits_true: names.filter(k => k.startsWith('PT_') && get(record, k) === true),
  };
}

async function readPlayer(tables, teamsByIndex, record, row, target) {
  const teamIndex = get(record, 'TeamIndex') ?? null;
  // 255 is the shared FCS/unsigned sentinel, not a school: an unsigned player (or one of the five FCS
  // teams) gets no team and no team schedule rather than the five FCS teams' games pooled together
  // (audit-h M-4748 MED-3). The raw team_index is kept so the sentinel is visible.
  const rosterTeamIndex = teamIndex === UNASSIGNED_TEAM_INDEX ? null : teamIndex;
  const games = await readStatRows(tables, get(record, 'GameStats'));
  const seasonStats = await readStatRows(tables, get(record, 'SeasonStats'));
  seasonStats.sort((a, b) => (a.stats?.SEAS_YEAR ?? Infinity) - (b.stats?.SEAS_YEAR ?? Infinity));
  return {
    key: target.key ?? null,
    found: true,
    pgid: get(record, 'PresentationId') ?? null,
    row,
    first_name: get(record, 'FirstName') ?? null,
    last_name: get(record, 'LastName') ?? null,
    position: get(record, 'Position') ?? null,
    overall: get(record, 'OverallRating') ?? null,
    team_index: teamIndex,
    team: rosterTeamIndex == null ? null : teamsByIndex.get(rosterTeamIndex) ?? null,
    jersey_num: get(record, 'JerseyNum') ?? null,
    age: get(record, 'Age') ?? null,
    card: playerCard(record),
    games,
    games_totals: sumGameStats(games),
    season_stats: seasonStats,
    awards: { annual: [], all_america: [], weekly: [], last_season_weekly: [] },
    rankings: [],
    team_schedule: summarizeTeamSchedule([], rosterTeamIndex),
  };
}

// Franchise SeasonInfo subset (current season/week/stage), or nulls when absent.
async function readSeasonInfo(franchise, tables) {
  const wanted = [
    'CurrentSeasonYear', 'CurrentYear', 'CurrentWeek', 'CurrentWeekType',
    'CurrentStage', 'CurrentOffseasonStage', 'RegularSeasonLastWeekScheduled',
    'RegularSeasonWeekConferenceChampionship', 'BaseCalendarYear',
  ];
  try {
    const ft = franchise.getAllTablesByName('Franchise')[0];
    if (!ft) return null;
    await ft.readRecords();
    const rec = ft.records.find(r => !r.isEmpty);
    const ref = decodeRef(get(rec, 'SeasonInfo'));
    if (!ref) return null;
    const t = await tables.byId(ref.table);
    const info = t?.records[ref.row];
    if (!info || info.isEmpty) return null;
    const out = {};
    for (const k of wanted) out[k] = get(info, k) ?? null;
    return out;
  } catch {
    return null;
  }
}

// Every played SeasonGame involving any of `teamIndexes`, resolved once.
// Used per target player for team_schedule (latest season via summarize). A game counts as played only
// when GameStatus says so — reused bowl rows keep last season's scores (audit-h M-4748 HIGH-2).
async function readTeamGames(franchise, tables, teamIndexes) {
  if (!teamIndexes.size) return [];
  const games = [];
  for (const t of franchise.getAllTablesByName('SeasonGame')) {
    await t.readRecords(GAME_FIELDS);
    for (const rec of t.records) {
      if (!rec || rec.isEmpty) continue;
      if (isPlaceholderGameStatus(get(rec, 'GameStatus'))) continue;
      if (!isPlayedGame(get(rec, 'GameStatus'), get(rec, 'HomeScore'), get(rec, 'AwayScore'))) continue;
      // A cheap pre-filter on the decoded team references keeps resolveGameRecord off most rows.
      const g = await resolveGameRecord(tables, rec);
      if (!g) continue;
      if (isPracticeTeam(g.home_team) || isPracticeTeam(g.away_team)) continue;
      if (teamIndexes.has(g.home_team?.team_index) || teamIndexes.has(g.away_team?.team_index)) games.push(g);
    }
  }
  return games;
}

// The index of the ranking entry that ranks a player: an entry whose record is a Player (or a Heisman
// ranking row, which carries its own Player reference). A Coach entry is never a match even when its
// PresentationId equals a player's.
export function rankingEntryIndexFor(entries, pgid) {
  if (pgid == null) return -1;
  return (entries ?? []).findIndex(e => e && e.pgid != null && e.pgid === pgid && e.player_ref !== false);
}

// Awards + rankings for the target players, from the Awards holder record.
// PlayerAward rows match by decoded Player ref (table+row); ranking holders
// are ordered Player/Coach refs (Heisman entries are HeismanAwardRanking
// rows carrying their own Player ref + CurrentRank/LastWeekRank fields).
async function readAwards(franchise, tables, playerTableId, playersByRow, rowIdentity = new Map()) {
  const awardsTable = franchise.getAllTablesByName('Awards')[0];
  if (!awardsTable || !playersByRow.size) return;
  await awardsTable.readRecords();
  const holder = awardsTable.records.find(r => !r.isEmpty);
  if (!holder) return;
  const holderNames = fieldNames(holder);
  const refsOf = async field => {
    const ref = decodeRef(get(holder, field));
    if (!ref) return [];
    const t = await tables.byId(ref.table);
    const h = t?.records[ref.row];
    return h ? arrayRefs(h, fieldNames(h)) : [];
  };
  const resolveNamed = async bits => {
    const ref = decodeRef(bits);
    if (!ref) return null;
    const t = await tables.byId(ref.table);
    const rec = t?.records[ref.row];
    if (!rec || rec.isEmpty) return null;
    return {
      name: get(rec, 'Name') ?? get(rec, 'DisplayName') ?? get(rec, 'LongName') ?? null,
      team_index: get(rec, 'TeamIndex') ?? null,
    };
  };
  const categories = [
    ['annual', 'AnnualAwards'],
    ['all_america', 'AllAmAwards'],
    ['weekly', 'WeeklyAwards'],
    ['last_season_weekly', 'LastSeasonWeeklyAwards'],
  ];
  for (const [bucket, field] of categories) {
    for (const ref of await refsOf(field)) {
      const t = await tables.byId(ref.table);
      const rec = t?.records[ref.row];
      if (!rec || rec.isEmpty) continue;
      const pRef = decodeRef(get(rec, 'Player'));
      if (!pRef || pRef.table !== playerTableId) continue;
      const player = playersByRow.get(pRef.row);
      if (!player) continue;
      player.awards[bucket].push({
        table: t.name,
        award: plainFields(rec, fieldNames(rec), ['Player', 'Team', 'Conference']),
        team: await resolveNamed(get(rec, 'Team')),
        conference: await resolveNamed(get(rec, 'Conference')),
      });
    }
  }
  const rankingFields = holderNames.filter(k => k.endsWith('RankingArray') || k === 'HeismanRanking');
  for (const field of rankingFields) {
    const refs = await refsOf(field);
    const entries = [];
    for (const [i, ref] of refs.entries()) {
      const t = await tables.byId(ref.table);
      const rec = t?.records[ref.row];
      if (!rec || rec.isEmpty) { entries.push(null); continue; }
      let pgid = get(rec, 'PresentationId') ?? null;
      let name = get(rec, 'FirstName') && get(rec, 'LastName') ? `${get(rec, 'FirstName')} ${get(rec, 'LastName')}` : null;
      const extra = {};
      const pRef = decodeRef(get(rec, 'Player'));
      if (pRef && pRef.table === playerTableId) {
        const hit = playersByRow.get(pRef.row) ?? rowIdentity.get(pRef.row);
        if (hit) {
          pgid = pgid ?? hit.pgid ?? null;
          name = name ?? hit.name ?? `${hit.first_name ?? ''} ${hit.last_name ?? ''}`.trim() ?? null;
          if (name === '') name = null;
        }
        for (const k of ['CurrentRank', 'LastWeekRank']) {
          const v = get(rec, k);
          if (v !== undefined) extra[k.toLowerCase()] = v;
        }
        entries.push({ position: i + 1, pgid, name, ...extra });
      } else {
        // An entry that is not a Player row (a Coach in BestACRankingArray/BestHCRankingArray) has a
        // PresentationId of its own that can collide with a Player's, so it never matches a player
        // (audit-h M-4748 LOW-2). It stays in `top` for context.
        entries.push({ position: i + 1, pgid, name, player_ref: t.name === 'Player' });
      }
    }
    for (const player of playersByRow.values()) {
      const idx = rankingEntryIndexFor(entries, player.pgid);
      if (idx < 0) continue;
      player.rankings.push({
        category: field,
        rank: idx + 1,
        ...(entries[idx].currentrank !== undefined ? { current_rank: entries[idx].currentrank, last_week_rank: entries[idx].lastweekrank ?? null } : {}),
        top: entries.slice(0, 3).filter(Boolean).map(e => ({ pgid: e.pgid ?? null, name: e.name ?? null })),
      });
    }
  }
}

// Schedule scope line: every SeasonGame table, how many games exist, and the latest played week
// (played = a completed GameStatus; a future week's reused row keeps the previous season's score and
// is not played — audit-h M-4748 HIGH-2).
async function readSchedule(franchise) {
  const tables = franchise.getAllTablesByName('SeasonGame');
  let total = 0;
  let played = 0;
  let latest = null;
  for (const t of tables) {
    await t.readRecords(GAME_FIELDS);
    for (const g of t.records) {
      if (g.isEmpty) continue;
      total++;
      if (isPlayedGame(get(g, 'GameStatus'), get(g, 'HomeScore'), get(g, 'AwayScore'))) {
        played++;
        const candidate = {
          season_year: get(g, 'SeasonYear') ?? null,
          season_week_type: get(g, 'SeasonWeekType') ?? null,
          season_week: get(g, 'SeasonWeek') ?? null,
          season_game_num: get(g, 'SeasonGameNum') ?? null,
        };
        const key = [candidate.season_year ?? -1, candidate.season_week ?? -1, candidate.season_game_num ?? -1];
        const current = latest ? [latest.season_year ?? -1, latest.season_week ?? -1, latest.season_game_num ?? -1] : null;
        if (!current || compareKeys(key, current) > 0) latest = candidate;
      }
    }
  }
  return { season_game_tables: tables.length, season_games: total, played_games: played, latest_played: latest };
}

function compareKeys(a, b) {
  for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return a[i] - b[i];
  return 0;
}

export async function readCfbSave(savePath, targets = CORNERSTONE_TARGETS) {
  const { franchise, cleanup } = await openCopy(savePath);
  try {
    if (franchise.gameType !== 'college') {
      throw new Error(`expected a College Football save (gameType 'college'), got '${franchise.gameType}' — use pc_save_reader.mjs for Madden saves`);
    }
    const tables = makeTables(franchise);
    const teamsByIndex = await buildTeamMap(franchise);
    const playerTables = franchise.getAllTablesByName('Player');
    // `records` is empty until readRecords runs, so sorting by records.length here was a no-op;
    // a CFB save has one Player table (audit-h M-4748 NIT-1).
    const playerTable = playerTables[0];
    if (!playerTable) throw new Error('save has no Player table');
    let ratingFields = ratingFieldNames(null);
    let traitFields = [];
    try {
      const attrs = franchise.schemaList?.getSchema?.('Player')?.attributes?.map(a => a.name);
      ratingFields = ratingFieldNames(attrs);
      traitFields = traitFieldNames(attrs);
    } catch { /* fall back to the static subset above */ }
    // Request the PT_* trait attributes too: unrequested fields read as null, so card.traits_true was
    // always [] before v4 (audit-h M-4748 HIGH-3). When the schema list is unreachable, a full read is
    // the safe fallback (readCfbSave reads the Player table once).
    if (traitFields.length) await playerTable.readRecords([...PLAYER_FIELDS, ...ratingFields, ...traitFields]);
    else await playerTable.readRecords();
    const playerTableId = playerTable.header?.tableId ?? playerTable.tableId ?? null;

    const byPgid = new Map();
    const byName = new Map();
    const rowIdentity = new Map();
    const addCandidate = (map, key, candidate) => {
      const list = map.get(key);
      if (list) list.push(candidate); else map.set(key, [candidate]);
    };
    for (const [row, r] of playerTable.records.entries()) {
      if (r.isEmpty) continue;
      const pgid = get(r, 'PresentationId');
      const rowTeamIndex = get(r, 'TeamIndex') ?? null;
      const candidate = { record: r, row, teamIndex: rowTeamIndex };
      if (pgid != null) addCandidate(byPgid, pgid, candidate);
      const fullName = `${get(r, 'FirstName') ?? ''} ${get(r, 'LastName') ?? ''}`.trim();
      const normalized = normalizeName(fullName);
      if (normalized) addCandidate(byName, normalized, candidate);
      rowIdentity.set(row, { pgid: pgid ?? null, name: fullName || null });
    }

    const players = [];
    for (const target of targets) {
      const label = target.pgid != null ? `pgid ${target.pgid}` : `name ${JSON.stringify(target.name ?? '')}`;
      const hit = target.pgid != null
        ? resolvePlayerCandidate(byPgid.get(target.pgid), label)
        : resolvePlayerCandidate(byName.get(normalizeName(target.name)), label);
      if (!hit) {
        players.push({
          key: target.key ?? null, found: false, pgid: target.pgid ?? null, name: target.name ?? null,
          card: null, games: [], games_totals: {}, season_stats: [],
          awards: { annual: [], all_america: [], weekly: [], last_season_weekly: [] },
          rankings: [], team_schedule: summarizeTeamSchedule([], null),
        });
      } else {
        players.push(await readPlayer(tables, teamsByIndex, hit.record, hit.row, target));
      }
    }

    const playersByRow = new Map();
    for (const p of players) if (p.found && p.row != null) playersByRow.set(p.row, p);
    await readAwards(franchise, tables, playerTableId, playersByRow, rowIdentity);
    const teamIndexes = new Set(players
      .filter(p => p.found && p.team_index != null && p.team_index !== UNASSIGNED_TEAM_INDEX)
      .map(p => p.team_index));
    const teamGames = await readTeamGames(franchise, tables, teamIndexes);
    for (const p of players) {
      if (!p.found) continue;
      const rosterTeamIndex = p.team_index === UNASSIGNED_TEAM_INDEX ? null : p.team_index;
      p.team_schedule = summarizeTeamSchedule(teamGames, rosterTeamIndex);
    }

    return {
      reader: 'cfb_save_reader',
      reader_version: CFB_READER_VERSION,
      source_file: basename(savePath),
      game_year: franchise.gameYear ?? null,
      game_type: franchise.gameType ?? null,
      schema: franchise.schema?.meta ?? null,
      context: { season_info: await readSeasonInfo(franchise, tables) },
      schedule: await readSchedule(franchise),
      players,
    };
  } finally {
    cleanup();
  }
}

// --week / --depth: the weekly facts archive (PHONE_SIM_PLAN §10a). One copy of the save is opened
// for both modes; each target file is skipped when the existing meta records the same sha256, reader
// version, season/week and team filter, so a rerun on unchanged bytes writes nothing.
export async function readCfbFacts(savePath, options = {}) {
  const { franchise, sha256, sizeBytes, cleanup } = await openCopy(savePath);
  const outRoot = options.outDir ?? DEFAULT_FACTS_ROOT;
  const teamIndex = options.teamIndex ?? null;
  const readAt = new Date().toISOString();
  const written = { week: null, depth: null, skipped: [], files: [] };
  try {
    if (franchise.gameType !== 'college') {
      throw new Error(`expected a College Football save (gameType 'college'), got '${franchise.gameType}' — use pc_save_reader.mjs for Madden saves`);
    }
    const tables = makeTables(franchise);
    const seasonInfo = await readSeasonInfo(franchise, tables);
    const source = {
      file: basename(savePath),
      sha256,
      size_bytes: sizeBytes,
      reader: 'cfb_save_reader',
      reader_version: CFB_READER_VERSION,
    };
    const saveState = {
      base_calendar_year: seasonInfo?.BaseCalendarYear ?? null,
      // SeasonInfo.CurrentSeasonYear is the CALENDAR year (2028); SeasonGame.SeasonYear is the
      // 0-based season index that counts from BaseCalendarYear. Do not add them together.
      current_calendar_year: seasonInfo?.CurrentSeasonYear ?? null,
      current_week: seasonInfo?.CurrentWeek ?? null,
      current_week_type: seasonInfo?.CurrentWeekType ?? null,
      current_stage: seasonInfo?.CurrentStage ?? null,
    };

    if (options.week) {
      const target = resolveSeasonTarget(seasonInfo, options.week.year);
      if (target.season_year < 0) {
        throw new Error(`--week ${options.week.year} is before the save's BaseCalendarYear ${target.base_calendar_year}`);
      }
      const dir = weekDir(outRoot, target.calendar_year, options.week.week);
      const metaPath = join(dir, 'meta.json');
      const previous = readJsonIfExists(metaPath);
      // Same bytes and version is not enough: an output file deleted from disk must be rewritten
      // (audit-h M-4748 LOW-1).
      const same = previous && previous.reader_version === CFB_READER_VERSION
        && previous.source?.sha256 === sha256
        && previous.season?.season_year === target.season_year
        && previous.week?.week === options.week.week
        && (previous.team_filter ?? null) === teamIndex
        && existsSync(join(dir, 'box.json'))
        && existsSync(join(dir, 'schedule.json'));
      if (same) {
        written.skipped.push(metaPath);
        written.week = previous;
        written.files.push(...(previous.files ? Object.values(previous.files).map(f => join(dir, f)) : []));
      } else {
        const weekGames = await readGamesForWeek(franchise, tables, target.season_year, options.week.week, teamIndex);
        const statIndex = await buildStatIndex(franchise);
        const collected = await collectWeekRows(franchise, tables, statIndex, weekGames);
        const games = weekGames.map(wg => buildWeekGameEntry(wg, collected.rowsByGame.get(wg.key), target.calendar_year));
        const schedule = weekGames.map(wg => scheduleEntry(wg, target.calendar_year));
        const weekTypes = [...new Set(weekGames.map(wg => wg.game.season_week_type).filter(Boolean))].sort();
        const homeCounts = {};
        const awayCounts = {};
        for (const kind of BOX_CATEGORIES) { homeCounts[kind] = 0; awayCounts[kind] = 0; }
        let totalRows = 0;
        for (const game of games) {
          for (const kind of BOX_CATEGORIES) {
            homeCounts[kind] += game.players.home[kind].length;
            awayCounts[kind] += game.players.away[kind].length;
          }
          totalRows += game.counts.total;
        }
        const meta = {
          kind: 'week_box',
          reader: source.reader,
          reader_version: CFB_READER_VERSION,
          source,
          read_at: readAt,
          season: target,
          week: {
            week: options.week.week,
            week_types: weekTypes,
            games: games.length,
            played_games: games.filter(g => g.played).length,
          },
          team_filter: teamIndex,
          counts: {
            games: games.length,
            played_games: games.filter(g => g.played).length,
            player_rows: totalRows,
            player_rows_by_category: { home: homeCounts, away: awayCounts },
            unattributed_stat_rows: collected.unresolved,
          },
          save_state: saveState,
          absent_team_fields: [
            'time_of_possession (no team-level clock field in the save)',
            'turnovers_total (only player-level interceptions and fumble recoveries; fumbles lost are not stored)',
            'team sacks_total (derived from the defensive rows: DLINESACKS + half of DLINEHALFSACK)',
          ],
          files: { box: 'box.json', schedule: 'schedule.json' },
        };
        const box = {
          reader: source.reader,
          reader_version: CFB_READER_VERSION,
          kind: 'week_box',
          source,
          read_at: readAt,
          season: target,
          week: meta.week,
          team_filter: teamIndex,
          games,
          schedule,
        };
        writeJsonIfChanged(join(dir, 'box.json'), box);
        writeJsonIfChanged(join(dir, 'schedule.json'), { ...meta, schedule });
        writeJsonIfChanged(metaPath, meta);
        written.week = meta;
        written.files.push(join(dir, 'box.json'), join(dir, 'schedule.json'), metaPath);
      }
    }

    if (options.depth) {
      const currentCalendarYear = saveState.current_calendar_year ?? saveState.base_calendar_year ?? null;
      let dir;
      if (options.week) {
        const target = resolveSeasonTarget(seasonInfo, options.week.year);
        dir = weekDir(outRoot, target.calendar_year, options.week.week);
      } else if (currentCalendarYear != null) {
        dir = depthDir(outRoot, currentCalendarYear);
      } else {
        const missing = [
          saveState.current_calendar_year == null ? 'SeasonInfo.CurrentSeasonYear' : null,
          saveState.base_calendar_year == null ? 'SeasonInfo.BaseCalendarYear' : null,
        ].filter(Boolean);
        throw new Error(`cannot place the depth chart: the save has no ${missing.join(' or ')}; pass --week <calendarYear> <week>`);
      }
      const metaPath = join(dir, 'depth.meta.json');
      const previous = readJsonIfExists(metaPath);
      const same = previous && previous.reader_version === CFB_READER_VERSION
        && previous.source?.sha256 === sha256
        && (previous.season?.calendar_year ?? null) === currentCalendarYear
        && (previous.team_filter ?? null) === teamIndex
        && existsSync(join(dir, 'depth.json'));
      if (same) {
        written.skipped.push(metaPath);
        written.depth = previous;
        written.files.push(join(dir, 'depth.json'), metaPath);
      } else {
        const teams = await readDepthData(franchise, tables, teamIndex);
        const filledSlots = teams.reduce((acc, t) => acc + t.summary.filled_slots, 0);
        const meta = {
          kind: 'depth_chart',
          reader: source.reader,
          reader_version: CFB_READER_VERSION,
          source,
          read_at: readAt,
          season: {
            calendar_year: currentCalendarYear,
            season_year: resolveSeasonTarget(seasonInfo, currentCalendarYear).season_year,
            base_calendar_year: saveState.base_calendar_year,
            week: saveState.current_week,
            week_type: saveState.current_week_type,
          },
          team_filter: teamIndex,
          counts: {
            teams: teams.length,
            filled_slots: filledSlots,
            players: teams.reduce((acc, t) => acc + t.summary.players, 0),
          },
          files: { depth: 'depth.json' },
        };
        const depth = {
          reader: source.reader,
          reader_version: CFB_READER_VERSION,
          kind: 'depth_chart',
          source,
          read_at: readAt,
          season: meta.season,
          team_filter: teamIndex,
          teams,
        };
        writeJsonIfChanged(join(dir, 'depth.json'), depth);
        writeJsonIfChanged(metaPath, meta);
        written.depth = meta;
        written.files.push(join(dir, 'depth.json'), metaPath);
      }
    }

    return written;
  } finally {
    cleanup();
  }
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  if (args.week || args.depth) {
    const result = await readCfbFacts(args.save, {
      week: args.week,
      depth: args.depth,
      teamIndex: args.teamIndex,
      outDir: args.outDir,
    });
    process.stdout.write(`${JSON.stringify(result, null, 2)}\n`);
    return;
  }
  const result = await readCfbSave(args.save, args.targets.length ? args.targets : CORNERSTONE_TARGETS);
  const text = `${JSON.stringify(result, null, 2)}\n`;
  if (args.out) writeFileSync(args.out, text);
  else process.stdout.write(text);
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main().catch(err => { console.error(err.message); process.exit(1); });
}
