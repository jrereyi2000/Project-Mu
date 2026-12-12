// CFB save reader: pure helpers always; the integration read runs only when a CFB save is present
// (MU_CFB_SAVE env, or JR's canonical dynasty on this PC), and never touches the original file.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync } from 'fs';
import { compareGameEntries, decodeWeightLbs, normalizeName, parseArgs, ratingFieldNames, readCfbSave, sumGameStats, summarizeTeamSchedule } from '../cfb_save_reader.mjs';

test('normalizeName strips apostrophes, spaces and case', () => {
  assert.equal(normalizeName("Trey'mane Davis"), 'treymanedavis');
  assert.equal(normalizeName("Ka'Von Franklin"), 'kavonfranklin');
  assert.equal(normalizeName('George Crawford'), 'georgecrawford');
});

test('parseArgs takes the save positionally and collects pgid/name targets', () => {
  const args = parseArgs(['DYNASTY-X', '--pgid', '780785', '--name', 'George Crawford', '--out', 'facts.json']);
  assert.equal(args.save, 'DYNASTY-X');
  assert.equal(args.out, 'facts.json');
  assert.deepEqual(args.targets, [
    { key: null, pgid: 780785, name: null },
    { key: null, pgid: null, name: 'George Crawford' },
  ]);
  assert.throws(() => parseArgs([]), /usage:/);
  assert.throws(() => parseArgs(['X', '--pgid', 'abc']), /--pgid needs an integer/);
});

test('compareGameEntries orders by season, week, game number, unresolved games last', () => {
  const g = (season_year, season_week, season_game_num) => ({ game: { season_year, season_week, season_game_num } });
  const rows = [g(2, 10, 1), { game: null }, g(2, 1, 11), g(1, 20, 0)];
  rows.sort(compareGameEntries);
  assert.deepEqual(rows.map(r => r.game && [r.game.season_year, r.game.season_week]), [[1, 20], [2, 1], [2, 10], null]);
});

test('decodeWeightLbs offsets by 160 within the encoded range only', () => {
  assert.equal(decodeWeightLbs(27), 187); // Franklin on DYNASTY-TEMP
  assert.equal(decodeWeightLbs(55), 215); // Davis on DYNASTY-TEMP
  assert.equal(decodeWeightLbs(160), null);
  assert.equal(decodeWeightLbs(null), null);
  assert.equal(decodeWeightLbs('x'), null);
});

test('ratingFieldNames keeps *Rating attributes and falls back to a static subset', () => {
  assert.deepEqual(ratingFieldNames(['SpeedRating', 'Height', 'CarryingRating']), ['SpeedRating', 'CarryingRating']);
  assert.ok(ratingFieldNames(null).includes('SpeedRating'));
  assert.ok(ratingFieldNames([]).includes('CarryingRating'));
});

test('sumGameStats sums numeric game fields but not GAMERATING', () => {
  const totals = sumGameStats([
    { stats: { RUSHYARDS: 82, RECEIVEYARDS: 107, GAMERATING: 72 } },
    { stats: { RUSHYARDS: 156, RECEIVEYARDS: 162, GAMERATING: 88,_note: 'x' } },
  ]);
  assert.equal(totals.RUSHYARDS, 238);
  assert.equal(totals.RECEIVEYARDS, 269);
  assert.equal('GAMERATING' in totals, false);
});

test('summarizeTeamSchedule keeps the latest played season, sorted by week, and scores the record', () => {
  const g = (season_year, season_week, season_week_type, homeIdx, awayIdx, hs, as, bowl_name = null) => ({
    season_year, season_week, season_week_type, season_game_num: 0, bowl_name,
    home_team: { team_index: homeIdx, display_name: `T${homeIdx}` },
    away_team: { team_index: awayIdx, display_name: `T${awayIdx}` },
    home_score: hs, away_score: as,
  });
  const out = summarizeTeamSchedule([
    g(1, 1, 'RegularSeason', 9, 63, 40, 10),
    g(2, 17, 'BowlSeason1', 63, 9, 7, 19, 'Myrtle Beach Bowl'),
    g(2, 1, 'RegularSeason', 9, 63, 20, 10),
    g(2, 2, 'RegularSeason', 63, 8, 41, 27),
    g(2, 3, 'RegularSeason', 63, 8, 0, 0),
  ], 63);
  assert.equal(out.season_year, 2);
  assert.deepEqual(out.record, { games: 3, wins: 1, losses: 2, ties: 0, points_for: 58, points_against: 66 });
  assert.deepEqual(out.games.map(x => x.result), ['L', 'W', 'L']);
  assert.equal(out.games[2].bowl_name, 'Myrtle Beach Bowl');
});

const cfbSave = process.env.MU_CFB_SAVE || '/mnt/c/Users/jrere/iCloudDrive/DYNASTY-MUNIVERSE-AUTOSAVE';
const skip = existsSync(cfbSave) ? false : `no CFB save at ${cfbSave} (set MU_CFB_SAVE)`;

test('reads the canonical CFB dynasty: cornerstones, Franklin game line, Crawford absent', { skip }, async () => {
  const out = await readCfbSave(cfbSave);
  assert.equal(out.game_type, 'college');
  assert.equal(out.game_year, 27);
  assert.equal(out.schema.major, 468);
  const byKey = Object.fromEntries(out.players.map(p => [p.key, p]));
  assert.equal(byKey.davis.found, true);
  assert.equal(byKey.davis.pgid, 780785);
  assert.deepEqual(byKey.davis.games, []);
  assert.equal(byKey.franklin.found, true);
  assert.equal(byKey.franklin.team.display_name, 'UL Monroe');
  // Stage-tolerant: the save has advanced past Week 1 (DYNASTY-TEMP is the
  // completed 2028 season); the Week 1 line is immutable history and sorts first.
  assert.ok(byKey.franklin.games.length >= 1);
  assert.equal(byKey.franklin.games[0].stats.RUSHYARDS, 82);
  assert.equal(byKey.franklin.games[0].stats.RECEIVEYARDS, 107);
  assert.equal(byKey.franklin.games[0].game.away_team.display_name, 'Mississippi St');
  // v2 context: card, summed totals matching the season row, awards, schedule
  assert.equal(out.reader_version, 2);
  assert.equal(byKey.franklin.card.height_inches, 69);
  assert.equal(byKey.franklin.card.school_year, 'Freshman');
  assert.equal(byKey.franklin.card.prospect_stars, 'TWO_STAR');
  if (byKey.franklin.season_stats.length === 1) {
    const s = byKey.franklin.season_stats[0].stats;
    assert.equal(byKey.franklin.games_totals.RUSHYARDS, s.RUSHYARDS);
    assert.equal(byKey.franklin.games_totals.RECEIVEYARDS, s.RECEIVEYARDS);
    assert.equal(byKey.franklin.games_totals.RUSHATTEMPTS, s.RUSHATTEMPTS);
    assert.equal(byKey.franklin.games_totals.RECEIVECATCHES, s.RECEIVECATCHES);
  }
  assert.ok(Array.isArray(byKey.franklin.awards.annual));
  assert.ok(Array.isArray(byKey.franklin.rankings));
  assert.ok(byKey.franklin.team_schedule.record.games >= 1);
  assert.equal(byKey.crawford.found, false);
});
