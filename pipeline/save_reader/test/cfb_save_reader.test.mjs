// CFB save reader: pure helpers always; the integration read runs only when a CFB save is present
// (MU_CFB_SAVE env, or JR's canonical dynasty on this PC), and never touches the original file.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync } from 'fs';
import { compareGameEntries, normalizeName, parseArgs, readCfbSave } from '../cfb_save_reader.mjs';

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
  assert.equal(byKey.franklin.games.length, 1);
  assert.equal(byKey.franklin.games[0].stats.RUSHYARDS, 82);
  assert.equal(byKey.franklin.games[0].stats.RECEIVEYARDS, 107);
  assert.equal(byKey.franklin.games[0].game.away_team.display_name, 'Mississippi St');
  assert.equal(byKey.crawford.found, false);
});
