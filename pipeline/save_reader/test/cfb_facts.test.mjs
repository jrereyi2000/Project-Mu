import test from 'node:test';
import assert from 'node:assert/strict';

import {
  BOX_CATEGORIES,
  CFB_READER_VERSION,
  depthDir,
  deriveTeamTotals,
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
});

const row = stats => ({ stats });

test('deriveTeamTotals sums only the fields the stat tables carry', () => {
  const categories = {
    offense: [
      row({ RUSHYARDS: 82, RUSHATTEMPTS: 14, RUSHTDS: 0, RUSHFUMBLES: 1, PASSYARDS: 0, PASSCOMPLETED: 0, PASSATTEMPTS: 0, PASSTDS: 0, PASSINTS: 0, RECEIVECATCHES: 5, RECEIVEYARDS: 107, RECEIVETDS: 1 }),
      row({ RUSHYARDS: 10, RUSHATTEMPTS: 5, RUSHTDS: 1, PASSYARDS: 196, PASSCOMPLETED: 12, PASSATTEMPTS: 21, PASSTDS: 1, PASSINTS: 1, RECEIVECATCHES: 12, RECEIVEYARDS: 196, RECEIVETDS: 1 }),
    ],
    defense: [
      row({ DEFTACKLES: 8, ASSDEFTACKLES: 2, DEFTACKLESFORLOSS: 1, DLINESACKS: 1, DLINEHALFSACK: 1, DSECINTS: 1, DSECINTRETURNYARDS: 12, DLINEFORCEDFUMBLES: 1, DLINEFUMBLERECOVERIES: 1, DEFPASSDEFLECTIONS: 2, DLINESAFETIES: 0 }),
    ],
    kicking: [
      row({ KICKFGMADE: 1, KICKFGATTEMPTS: 2, KICKFGLONGEST: 44, KICKEPMADE: 3, KICKEPATTEMPTS: 3, PUNTATTEMPTS: 2, PUNTYARDS: 80, KICKNUMKICKOFFS: 4, KICKTOUCHBACKS: 2 }),
    ],
    oline: [row({ OLINEPANCAKES: 3, OLINESACKSALLOWED: 1 })],
    // A return row repeats the player's offense fields; only KRET*/PRET* may count here.
    off_return: [row({ KRETATTEMPTS: 2, KRETYARDS: 51, KRETTDS: 0, PRETATTEMPTS: 1, PRETYARDS: 9, PRETTDS: 0, RUSHYARDS: 999, PASSYARDS: 999 })],
    def_return: [row({ KRETATTEMPTS: 1, KRETYARDS: 12, KRETTDS: 0, PRETATTEMPTS: 0, PRETYARDS: 0, PRETTDS: 0, DEFTACKLES: 99 })],
  };
  const totals = deriveTeamTotals(categories);
  assert.deepEqual(totals.offense, {
    rush_yds: 92, rush_att: 19, rush_td: 1, fumbles: 1,
    pass_yds: 196, pass_comp: 12, pass_att: 21, pass_td: 1, pass_int: 1,
    rec: 17, rec_yds: 303, rec_td: 2, total_yds: 288,
  });
  assert.equal(totals.defense.tackles, 8);
  assert.equal(totals.defense.sacks, 1.5);
  assert.equal(totals.defense.ints, 1);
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

test('the box categories are the six game-stat tables in order', () => {
  assert.deepEqual(BOX_CATEGORIES, ['offense', 'defense', 'kicking', 'oline', 'off_return', 'def_return']);
  assert.equal(CFB_READER_VERSION, 3);
});
