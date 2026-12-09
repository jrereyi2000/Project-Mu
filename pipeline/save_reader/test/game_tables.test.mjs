// F1 (M-4306): every table named SeasonGame is read, not only the largest one.
//
// Madden's main SeasonGame table holds 429 records. Once a franchise carries the previous season's games beside the
// new season's schedule, the new season's remaining games each get their own one-record SeasonGame table (2027 on the
// P6REH3 lineage: 123 regular-season games in the main table, 149 in 162 one-record tables, plus the playoff round).
// Reading only the largest table exported 123 of 272 regular-season games and every weekly ingest of that season
// stored 123 (M-4306 F1).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { gameKey, gameRowResolver, readGames } from '../pc_save_reader.mjs';
import { encodeRef, NO_REF } from '../lib.mjs';

const TEAM_TABLE_ID = 1;
const MAIN_GAME_TABLE_ID = 4164;

// A SeasonGame record: the reader reads named properties, and `fields` is what fieldNames() sees.
function gameRecord(over = {}) {
  const rec = {
    isEmpty: false, SeasonYear: 1, SeasonWeekType: 'RegularSeason', SeasonWeek: 0, GameStatus: 'HomeWon',
    IsSimmed: true, HomeTeam: NO_REF, AwayTeam: NO_REF, HomeScore: 24, AwayScore: 17,
    HomeScoreOT: 0, AwayScoreOT: 0, IsOvertimeGame: false, IsGameOfTheWeek: false, TimeOfDay: 0,
    Weather: 0, WeatherIconId: 0, Temperature: 70, Wind: 0, WindSpeed: 0, Precipitation: 0, CloudCover: 0,
    ScoringSummaries: NO_REF, HomeTeamStatCache: NO_REF, AwayTeamStatCache: NO_REF,
    ...over,
  };
  // HomeScoreQuarter1..4 / AwayScoreQuarter1..4 exist on every real game row.
  rec.fields = {};
  for (const key of Object.keys(rec)) if (key !== 'fields') rec.fields[key] = { name: key };
  for (let q = 1; q <= 4; q += 1) {
    rec[`HomeScoreQuarter${q}`] = 0;
    rec[`AwayScoreQuarter${q}`] = 0;
    rec.fields[`HomeScoreQuarter${q}`] = { name: `HomeScoreQuarter${q}` };
    rec.fields[`AwayScoreQuarter${q}`] = { name: `AwayScoreQuarter${q}` };
  }
  return rec;
}

function table(tableId, records) {
  return { header: { tableId }, records };
}

function teamRecords() {
  return Array.from({ length: 32 }, (_, index) => ({
    isEmpty: false, TeamIndex: index, fields: { TeamIndex: { name: 'TeamIndex' } },
  }));
}

// Team row 3 is TeamIndex 22, row 9 is TeamIndex 5, etc.; the games reference rows, not indexes.
const teamIndexByRow = new Map(Array.from({ length: 32 }, (_, row) => [row, row]));

const gameAt = (week, homeRow, awayRow) => gameRecord({
  SeasonWeek: week,
  HomeTeam: encodeRef(TEAM_TABLE_ID, homeRow),
  AwayTeam: encodeRef(TEAM_TABLE_ID, awayRow),
});

test('readGames exports the games of every SeasonGame table with distinct keys', async () => {
  const main = table(MAIN_GAME_TABLE_ID, [gameAt(0, 0, 1), gameAt(1, 2, 3)]);
  const overflowA = table(6158, [gameAt(9, 4, 5)]);
  const overflowB = table(6160, [gameAt(10, 6, 7)]);
  const tables = { byId: () => null };

  const games = await readGames(tables, [main, overflowA, overflowB], TEAM_TABLE_ID, teamIndexByRow, 2026);

  assert.equal(games.length, 4, 'every game of every SeasonGame table is exported');
  assert.deepEqual(games.map(game => game.week_index), [0, 1, 9, 10]);
  assert.deepEqual([...new Set(games.map(game => game.game_key))].length, 4, 'game keys are unique across tables');
  assert.deepEqual(games.map(game => game.table_id), [MAIN_GAME_TABLE_ID, MAIN_GAME_TABLE_ID, 6158, 6160]);
  assert.equal(games[2].game_key, '6158:0');
  assert.equal(games[2].home_team_index, 4);
  assert.equal(games[2].away_team_index, 5);
});

test('readGames exports a game twice only once (a row that exists in two tables)', async () => {
  const main = table(MAIN_GAME_TABLE_ID, [gameAt(3, 8, 9)]);
  const duplicate = table(6180, [gameAt(3, 8, 9)]);
  const games = await readGames({ byId: () => null }, [main, duplicate], TEAM_TABLE_ID, teamIndexByRow, 2026);
  assert.equal(games.length, 1);
  assert.equal(games[0].table_id, MAIN_GAME_TABLE_ID, 'the largest table wins the duplicate');
});

test('gameRowResolver maps a stat row to the table its game lives in', () => {
  const resolve = gameRowResolver(new Set([MAIN_GAME_TABLE_ID, 6158]));
  assert.equal(resolve(encodeRef(MAIN_GAME_TABLE_ID, 7)), '4164:7');
  assert.equal(resolve(encodeRef(6158, 0)), '6158:0', 'an overflow game resolves, not null (M-4306 F1)');
  assert.equal(resolve(encodeRef(9999, 0)), null, 'a non-game table is never a game');
  assert.equal(resolve(NO_REF), null);
});

test('gameKey joins the table and row, so rows in two tables are never the same game', () => {
  assert.equal(gameKey(4164, 12), '4164:12');
  assert.notEqual(gameKey(4164, 0), gameKey(6158, 0));
});
