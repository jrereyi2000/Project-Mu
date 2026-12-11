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
import { copyFileSync, mkdtempSync, rmSync, writeFileSync } from 'fs';
import { tmpdir } from 'os';
import { basename, join } from 'path';
import { pathToFileURL } from 'url';
import Franchise from 'madden-franchise';
import { arrayRefs, decodeRef, plainFields, STAT_KINDS } from './lib.mjs';

export const CFB_READER_VERSION = 1;

export const CORNERSTONE_TARGETS = [
  { key: 'davis', pgid: 780785, name: "Trey'mane Davis" },
  { key: 'franklin', pgid: 897259, name: "Ka'Von Franklin" },
  { key: 'crawford', pgid: null, name: 'George Crawford' },
];

const PLAYER_FIELDS = [
  'FirstName', 'LastName', 'PresentationId', 'Position', 'OverallRating',
  'TeamIndex', 'JerseyNum', 'Age', 'GameStats', 'SeasonStats',
];
const GAME_FIELDS = [
  'SeasonYear', 'SeasonWeek', 'SeasonWeekType', 'SeasonGameNum',
  'HomeScore', 'AwayScore', 'HomeScoreOT', 'AwayScoreOT', 'GameStatus', 'IsSimmed',
  'HomeScoreQuarter1', 'HomeScoreQuarter2', 'HomeScoreQuarter3', 'HomeScoreQuarter4',
  'AwayScoreQuarter1', 'AwayScoreQuarter2', 'AwayScoreQuarter3', 'AwayScoreQuarter4',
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

async function resolveGame(tables, bits) {
  const ref = decodeRef(bits);
  if (!ref) return null;
  const t = await tables.byId(ref.table);
  const g = t?.records[ref.row];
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
    games,
    season_stats: seasonStats,
  };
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
    await playerTable.readRecords(PLAYER_FIELDS);

    const byPgid = new Map();
    const byName = new Map();
    for (const [row, r] of playerTable.records.entries()) {
      if (r.isEmpty) continue;
      const pgid = get(r, 'PresentationId');
      if (pgid != null && !byPgid.has(pgid)) byPgid.set(pgid, [r, row]);
      byName.set(normalizeName(`${get(r, 'FirstName') ?? ''} ${get(r, 'LastName') ?? ''}`), [r, row]);
    }

    const players = [];
    for (const target of targets) {
      const hit = target.pgid != null ? byPgid.get(target.pgid) : byName.get(normalizeName(target.name));
      if (!hit) {
        players.push({ key: target.key ?? null, found: false, pgid: target.pgid ?? null, name: target.name ?? null, games: [], season_stats: [] });
      } else {
        players.push(await readPlayer(tables, teamsByIndex, hit[0], hit[1], target));
      }
    }

    return {
      reader: 'cfb_save_reader',
      reader_version: CFB_READER_VERSION,
      source_file: basename(savePath),
      game_year: franchise.gameYear ?? null,
      game_type: franchise.gameType ?? null,
      schema: franchise.schema?.meta ?? null,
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
