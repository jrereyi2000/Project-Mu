import test from 'node:test';
import assert from 'node:assert/strict';

import {
  BOX_CATEGORIES,
  CFB_READER_VERSION,
  dedupeStatRows,
  depthDir,
  deriveTeamTotals,
  isPlaceholderGameStatus,
  isPlayedGame,
  parseArgs,
  resolveSeasonTarget,
  weekDir,
} from '../cfb_save_reader.mjs';

// The save's SeasonGame.SeasonYear counts from SeasonInfo.BaseCalendarYear (2026 in the canonical
// dynasty), so --week takes the calendar year and the reader converts.
test('resolveSeasonTarget converts the calendar year with the save base', () => {
  assert.deepEqual(resolveSeasonTarget({ BaseCalendarYear: 2026 }, 2028), {
    season_year: 2, calendar_year: 2028, base_calendar_year: 2026,
  });
  assert.deepEqual(resolveSeasonTarget({ BaseCalendarYear: 2026 }, 2029).season_year, 3);
  // No base in a save: the argument is taken as the raw season year.
  assert.deepEqual(resolveSeasonTarget(null, 7), { season_year: 7, calendar_year: 7, base_calendar_year: null });
});

test('week and depth paths are zero-padded and season-scoped', () => {
  assert.equal(weekDir('/facts', 2028, 1).replace(/\\/g, '/'), '/facts/weeks/2028/W01');
  assert.equal(weekDir('/facts', 2029, 12).replace(/\\/g, '/'), '/facts/weeks/2029/W12');
  assert.equal(depthDir('/facts', 2029).replace(/\\/g, '/'), '/facts/depth/2029');
});

test('parseArgs reads --week two numbers, --depth, --team and --out-dir', () => {
  const a = parseArgs(['/save', '--week', '2028', '1', '--depth', '--team', '63', '--out-dir', '/tmp/facts']);
  assert.equal(a.save, '/save');
  assert.deepEqual(a.week, { year: 2028, week: 1 });
  assert.equal(a.depth, true);
  assert.equal(a.teamIndex, 63);
  assert.equal(a.outDir, '/tmp/facts');
  // The facts-strip flags still parse exactly as before.
  const b = parseArgs(['/save', '--out', 'x.json', '--pgid', '897259', '--name', 'Ka\'Von Franklin']);
  assert.equal(b.week, null);
  assert.equal(b.depth, false);
  assert.equal(b.out, 'x.json');
  assert.deepEqual(b.targets, [{ key: null, pgid: 897259, name: null }, { key: null, pgid: null, name: 'Ka\'Von Franklin' }]);
  assert.throws(() => parseArgs(['/save', '--week', '2028']), /--week needs an integer calendar year and week/);
  assert.throws(() => parseArgs(['/save', '--team', 'HB']), /--team needs an integer TeamIndex/);
  // A flag with no value is a usage error, not a silent null (audit-h M-4748 NIT-2).
  assert.throws(() => parseArgs(['/save', '--out']), /--out needs a value/);
  assert.throws(() => parseArgs(['/save', '--out-dir']), /--out-dir needs a value/);
  assert.throws(() => parseArgs(['/save', '--name']), /--name needs a value/);
});

const row = stats => ({ stats });

test('deriveTeamTotals sums the offense and defense tables AND their return tables', () => {
  // Realistic ULM 2028 W01 shape: a returner (Damarion Joe) has ONLY an off_return row and that row
  // carries his receiving and rushing line, so it must reach the team totals (audit-h M-4748 HIGH-1).
  const categories = {
    offense: [
      row({ PGID: 897259, RUSHYARDS: 82, RUSHATTEMPTS: 14, RUSHTDS: 0, RUSHFUMBLES: 0, PASSYARDS: 0, PASSCOMPLETED: 0, PASSATTEMPTS: 0, PASSTDS: 0, PASSINTS: 0, RECEIVECATCHES: 5, RECEIVEYARDS: 107, RECEIVETDS: 1 }),
      row({ RUSHYARDS: 10, RUSHATTEMPTS: 4, RUSHTDS: 1, RUSHFUMBLES: 0, PASSYARDS: 196, PASSCOMPLETED: 12, PASSATTEMPTS: 21, PASSTDS: 1, PASSINTS: 1, RECEIVECATCHES: 6, RECEIVEYARDS: 76, RECEIVETDS: 0 }),
    ],
    defense: [
      row({ DEFTACKLES: 8, ASSDEFTACKLES: 2, DEFTACKLESFORLOSS: 1, DLINESACKS: 1, DLINEHALFSACK: 1, DSECINTS: 0, DSECINTRETURNYARDS: 0, DLINEFORCEDFUMBLES: 0, DLINEFUMBLERECOVERIES: 0, DEFPASSDEFLECTIONS: 2, DLINESAFETIES: 0 }),
    ],
    kicking: [
      row({ KICKFGMADE: 1, KICKFGATTEMPTS: 2, KICKFGLONGEST: 44, KICKEPMADE: 3, KICKEPATTEMPTS: 3, PUNTATTEMPTS: 2, PUNTYARDS: 80, KICKNUMKICKOFFS: 4, KICKTOUCHBACKS: 2 }),
    ],
    oline: [row({ OLINEPANCAKES: 3, OLINESACKSALLOWED: 1 })],
    // A returner's only row: full offense fields plus KRET*/PRET*.
    off_return: [row({ PGID: 4242, KRETATTEMPTS: 2, KRETYARDS: 51, KRETTDS: 0, PRETATTEMPTS: 1, PRETYARDS: 9, PRETTDS: 0, RUSHYARDS: -3, RUSHATTEMPTS: 1, RUSHTDS: 0, RUSHFUMBLES: 0, RECEIVECATCHES: 1, RECEIVEYARDS: 13, RECEIVETDS: 0, PASSYARDS: 0, PASSCOMPLETED: 0, PASSATTEMPTS: 0, PASSTDS: 0, PASSINTS: 0 })],
    // A defensive returner's only row: tackles count, and his kick return does too.
    def_return: [row({ PGID: 4243, KRETATTEMPTS: 1, KRETYARDS: 12, KRETTDS: 0, PRETATTEMPTS: 0, PRETYARDS: 0, PRETTDS: 0, DEFTACKLES: 7, ASSDEFTACKLES: 2, DEFTACKLESFORLOSS: 0, DLINESACKS: 0, DLINEHALFSACK: 0, DSECINTS: 1, DSECINTRETURNYARDS: 5, DLINEFORCEDFUMBLES: 0, DLINEFUMBLERECOVERIES: 0, DEFPASSDEFLECTIONS: 0, DLINESAFETIES: 0 })],
  };
  const totals = deriveTeamTotals(categories);
  assert.deepEqual(totals.offense, {
    rush_yds: 89, rush_att: 19, rush_td: 1, fumbles: 0,
    pass_yds: 196, pass_comp: 12, pass_att: 21, pass_td: 1, pass_int: 1,
    rec: 12, rec_yds: 196, rec_td: 1, total_yds: 285,
  });
  // The box cross-check the audit used: receiving yards add up to passing yards.
  assert.equal(totals.offense.rec_yds, totals.offense.pass_yds);
  assert.equal(totals.offense.rec, totals.offense.pass_comp);
  // Defense: the def_return row's tackles are part of the team's defense.
  assert.equal(totals.defense.tackles, 15);
  assert.equal(totals.defense.assists, 4);
  assert.equal(totals.defense.sacks, 1.5);
  assert.equal(totals.defense.ints, 1);
  assert.equal(totals.defense.int_return_yds, 5);
  assert.deepEqual(totals.kicking, {
    fg_made: 1, fg_att: 2, fg_long: 44, xp_made: 3, xp_att: 3,
    punts: 2, punt_yds: 80, kickoffs: 4, touchbacks: 2,
  });
  assert.deepEqual(totals.oline, { pancakes: 3, sacks_allowed: 1 });
  assert.deepEqual(totals.returns, {
    kick_returns: 3, kick_return_yds: 63, kick_return_td: 0,
    punt_returns: 1, punt_return_yds: 9, punt_return_td: 0,
  });
  // No invented team field: the save has no team TOP / turnover total.
  assert.equal('time_of_possession' in totals.offense, false);
});

test('deriveTeamTotals counts a player with both an offense and a return row once', () => {
  // A synthetic caller (or a future game build) holding both rows for one player must not double count.
  const categories = {
    offense: [{ pgid: 7, player_row: 7, stats: { RUSHYARDS: 20, RUSHATTEMPTS: 5, RECEIVECATCHES: 2, RECEIVEYARDS: 30, PASSYARDS: 100, PASSCOMPLETED: 9 } }],
    off_return: [{ pgid: 7, player_row: 7, stats: { RUSHYARDS: 20, RUSHATTEMPTS: 5, RECEIVECATCHES: 2, RECEIVEYARDS: 30, KRETATTEMPTS: 2, KRETYARDS: 44 } }],
    defense: [{ pgid: 8, player_row: 8, stats: { DEFTACKLES: 4 } }],
    def_return: [{ pgid: 8, player_row: 8, stats: { DEFTACKLES: 4, KRETATTEMPTS: 1, KRETYARDS: 7 } }],
  };
  const totals = deriveTeamTotals(categories);
  assert.equal(totals.offense.rush_yds, 20);
  assert.equal(totals.offense.rec_yds, 30);
  assert.equal(totals.offense.pass_yds, 100);
  assert.equal(totals.defense.tackles, 4);
  assert.equal(totals.returns.kick_returns, 3);
  assert.equal(totals.returns.kick_return_yds, 51);
});

test('dedupeStatRows keeps one row per pgid and every row without one', () => {
  const rows = [{ pgid: 1, v: 'a' }, { pgid: 1, v: 'b' }, { v: 'c' }, { pgid: 2, v: 'd' }, { player_row: 9, v: 'e' }, { player_row: 9, v: 'f' }];
  assert.deepEqual(dedupeStatRows(rows).map(r => r.v), ['a', 'c', 'd', 'e']);
  // Two different player records that share a PresentationId (an unsigned sentinel row and a rostered
  // row) are different owners: never merged by the pgid.
  assert.deepEqual(dedupeStatRows([{ player_row: 1, pgid: 3472 }, { player_row: 2, pgid: 3472 }]).length, 2);
});

test('isPlayedGame trusts GameStatus over a stale non-zero score', () => {
  // A reused future-week row keeps the previous season's score; the status says it was not played.
  assert.equal(isPlayedGame('Unplayed', 23, 27), false);
  assert.equal(isPlayedGame('Unscheduled', 23, 27), false);
  assert.equal(isPlayedGame('HomeScheduled', 23, 27), false);
  assert.equal(isPlayedGame('Invalid_', 23, 27), false);
  assert.equal(isPlayedGame('HomeWon', 31, 21), true);
  assert.equal(isPlayedGame('AwayWon', 21, 31), true);
  assert.equal(isPlayedGame('Tied', 24, 24), true);
  // A row with no status at all (an old fixture) falls back to the score.
  assert.equal(isPlayedGame(null, 0, 0), false);
  assert.equal(isPlayedGame(undefined, 0, 21), true);
});

test('isPlaceholderGameStatus marks the Invalid_ scrimmage row', () => {
  assert.equal(isPlaceholderGameStatus('Invalid_'), true);
  assert.equal(isPlaceholderGameStatus('Unplayed'), false);
  assert.equal(isPlaceholderGameStatus(null), false);
});

test('the box categories are the six game-stat tables in order', () => {
  assert.deepEqual(BOX_CATEGORIES, ['offense', 'defense', 'kicking', 'oline', 'off_return', 'def_return']);
  assert.equal(CFB_READER_VERSION, 4);
});
