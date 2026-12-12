#!/usr/bin/env node
// Reads a College Football 27 PC Dynasty save into a small JSON facts file for Project Mu.
//
//   node cfb_save_reader.mjs <DYNASTY-save> [--out facts.json] [--pgid N ...] [--name "First Last" ...]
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
import { copyFileSync, mkdtempSync, rmSync, writeFileSync } from 'fs';
import { tmpdir } from 'os';
import { basename, join } from 'path';
import { pathToFileURL } from 'url';
import Franchise from 'madden-franchise';
import { arrayRefs, decodeRef, plainFields, STAT_KINDS } from './lib.mjs';

export const CFB_READER_VERSION = 2;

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

// CFB Player.Weight is stored offset by 160 lb (verified on DYNASTY-TEMP:
// Franklin raw 27 -> 187, Davis raw 55 -> 215). Outside 0..90 the value is
// not a weight in this encoding and decodes to null rather than a guess.
export function decodeWeightLbs(raw) {
  return Number.isInteger(raw) && raw >= 0 && raw <= 90 ? raw + 160 : null;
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
    return (hi === teamIndex || ai === teamIndex) && ((g.home_score ?? 0) || (g.away_score ?? 0));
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
  'HomeScore', 'AwayScore', 'HomeScoreOT', 'AwayScoreOT', 'GameStatus', 'IsSimmed',
  'HomeScoreQuarter1', 'HomeScoreQuarter2', 'HomeScoreQuarter3', 'HomeScoreQuarter4',
  'AwayScoreQuarter1', 'AwayScoreQuarter2', 'AwayScoreQuarter3', 'AwayScoreQuarter4',
  'BowlGame',
];
const STAT_REF_FIELDS = ['SeasonGame', 'OpposingTeam'];

const fieldNames = record => Object.keys(record.fields);
const get = (record, key) => { try { return record?.[key]; } catch { return undefined; } };

export function normalizeName(name) {
  return String(name ?? '').toLowerCase().replace(/[^a-z0-9]/g, '');
}

export function parseArgs(argv) {
  const args = { save: null, out: null, targets: [] };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--out') args.out = argv[++i] ?? null;
    else if (a === '--pgid') {
      const pgid = Number(argv[++i]);
      if (!Number.isInteger(pgid)) throw new Error('--pgid needs an integer PresentationId');
      args.targets.push({ key: null, pgid, name: null });
    } else if (a === '--name') args.targets.push({ key: null, pgid: null, name: argv[++i] ?? '' });
    else if (a.startsWith('--')) throw new Error(`unknown flag ${a}`);
    else if (!args.save) args.save = a;
    else throw new Error(`unexpected argument ${a}`);
  }
  if (!args.save) throw new Error('usage: node cfb_save_reader.mjs <DYNASTY-save> [--out facts.json] [--pgid N ...] [--name "First Last" ...]');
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
  const copy = join(dir, basename(savePath));
  copyFileSync(savePath, copy);
  const franchise = await Franchise.create(copy, { autoParse: true, saveOnChange: false });
  return { franchise, cleanup: () => rmSync(dir, { recursive: true, force: true }) };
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
    team: teamsByIndex.get(teamIndex) ?? null,
    jersey_num: get(record, 'JerseyNum') ?? null,
    age: get(record, 'Age') ?? null,
    card: playerCard(record),
    games,
    games_totals: sumGameStats(games),
    season_stats: seasonStats,
    awards: { annual: [], all_america: [], weekly: [], last_season_weekly: [] },
    rankings: [],
    team_schedule: summarizeTeamSchedule([], teamIndex),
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
// Used per target player for team_schedule (latest season via summarize).
async function readTeamGames(franchise, tables, teamIndexes) {
  if (!teamIndexes.size) return [];
  const games = [];
  for (const t of franchise.getAllTablesByName('SeasonGame')) {
    await t.readRecords(GAME_FIELDS);
    for (const rec of t.records) {
      if (!rec || rec.isEmpty) continue;
      const hi = get(rec, 'HomeTeam');
      const ai = get(rec, 'AwayTeam');
      const homeRef = decodeRef(hi);
      const awayRef = decodeRef(ai);
      // Cheap pre-filter on team row identity is not available here; resolve
      // only games whose scores were played, then filter by team_index.
      if (!((get(rec, 'HomeScore') ?? 0) || (get(rec, 'AwayScore') ?? 0))) continue;
      const g = await resolveGameRecord(tables, rec);
      if (!g) continue;
      if (teamIndexes.has(g.home_team?.team_index) || teamIndexes.has(g.away_team?.team_index)) games.push(g);
    }
  }
  return games;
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
        entries.push({ position: i + 1, pgid, name });
      }
    }
    for (const player of playersByRow.values()) {
      const idx = entries.findIndex(e => e && e.pgid != null && e.pgid === player.pgid);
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
// (played = either score non-zero; scheduled future games carry 0-0).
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
      if ((get(g, 'HomeScore') ?? 0) || (get(g, 'AwayScore') ?? 0)) {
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
    const playerTable = playerTables.sort((a, b) => b.records.length - a.records.length)[0];
    if (!playerTable) throw new Error('save has no Player table');
    let ratingFields = ratingFieldNames(null);
    try {
      const attrs = franchise.schemaList?.getSchema?.('Player')?.attributes?.map(a => a.name);
      ratingFields = ratingFieldNames(attrs);
    } catch { /* fall back to the static subset above */ }
    await playerTable.readRecords([...PLAYER_FIELDS, ...ratingFields]);
    const playerTableId = playerTable.header?.tableId ?? playerTable.tableId ?? null;

    const byPgid = new Map();
    const byName = new Map();
    const rowIdentity = new Map();
    for (const [row, r] of playerTable.records.entries()) {
      if (r.isEmpty) continue;
      const pgid = get(r, 'PresentationId');
      if (pgid != null && !byPgid.has(pgid)) byPgid.set(pgid, [r, row]);
      const fullName = `${get(r, 'FirstName') ?? ''} ${get(r, 'LastName') ?? ''}`.trim();
      byName.set(normalizeName(fullName), [r, row]);
      rowIdentity.set(row, { pgid: pgid ?? null, name: fullName || null });
    }

    const players = [];
    for (const target of targets) {
      const hit = target.pgid != null ? byPgid.get(target.pgid) : byName.get(normalizeName(target.name));
      if (!hit) {
        players.push({
          key: target.key ?? null, found: false, pgid: target.pgid ?? null, name: target.name ?? null,
          card: null, games: [], games_totals: {}, season_stats: [],
          awards: { annual: [], all_america: [], weekly: [], last_season_weekly: [] },
          rankings: [], team_schedule: summarizeTeamSchedule([], null),
        });
      } else {
        players.push(await readPlayer(tables, teamsByIndex, hit[0], hit[1], target));
      }
    }

    const playersByRow = new Map();
    for (const p of players) if (p.found && p.row != null) playersByRow.set(p.row, p);
    await readAwards(franchise, tables, playerTableId, playersByRow, rowIdentity);
    const teamIndexes = new Set(players.filter(p => p.found && p.team_index != null).map(p => p.team_index));
    const teamGames = await readTeamGames(franchise, tables, teamIndexes);
    for (const p of players) {
      if (p.found) p.team_schedule = summarizeTeamSchedule(teamGames, p.team_index);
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

async function main() {
  const args = parseArgs(process.argv.slice(2));
  const result = await readCfbSave(args.save, args.targets.length ? args.targets : CORNERSTONE_TARGETS);
  const text = `${JSON.stringify(result, null, 2)}\n`;
  if (args.out) writeFileSync(args.out, text);
  else process.stdout.write(text);
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main().catch(err => { console.error(err.message); process.exit(1); });
}
