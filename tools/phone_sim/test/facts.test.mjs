import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { ingestFacts, addFacts, FIELD_FLAGS, sha256File, formatFactsStrip } from '../lib/facts.mjs';
import { openStore } from '../lib/store.mjs';
import { tmpDir, PLAYER, syntheticSnapshot, writeJson } from './helpers/fixtures.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));
const REAL_W2 = path.resolve(here, '../../../docs/canonical_profiles/state/facts/dynasty-snapshot-2026-12-11-week2.json');
const base = { player: PLAYER, pgid: 1, seasonYearBase: 2026 };

test('week ids come from game rows; schedule.latest_played is ignored', () => {
  const dir = tmpDir();
  const snap = writeJson(path.join(dir, 'snap.json'), syntheticSnapshot());
  const weeks = ingestFacts(snap, base);
  assert.deepEqual(weeks.map((w) => w.week), ['2028-W01', '2028-W02']);
  assert.ok(!weeks.some((w) => w.week === '2028-W20'));
  for (const w of weeks) {
    assert.equal(w.canon, 'canon');
    assert.equal(w.origin, 'facts');
    assert.equal(w.approval, null);
    assert.equal(w.sha256, sha256File(snap));
    assert.equal(w.file, snap);
  }
});

test('derived scrimmage yards, touches and season to date', () => {
  const dir = tmpDir();
  const [w1, w2] = ingestFacts(writeJson(path.join(dir, 'snap.json'), syntheticSnapshot()), base);
  assert.equal(w1.derived.scrimmage_yds, 189);
  assert.equal(w1.derived.touches, 19);
  assert.equal(w2.derived.scrimmage_yds, 318);
  assert.equal(w2.derived.touches, 26);
  assert.equal(w2.derived.season_to_date.games, 2);
  assert.equal(w2.derived.season_to_date.RUSHYARDS, 238);
  assert.equal(w2.derived.season_to_date.RECEIVEYARDS, 269);
  assert.equal(w2.derived.season_to_date.total_tds, 4);
  assert.equal(w2.derived.season_to_date.RECEIVELONGEST, 75);
  assert.equal(w2.derived.season_to_date.GAMERATING, undefined);
  assert.equal(w1.derived.season_to_date.games, 1);
});

test('flags: suspect YAC above receiving yards; DOWNSPLAYED no_denominator', () => {
  const [w1, w2] = ingestFacts(writeJson(path.join(tmpDir(), 'snap.json'), syntheticSnapshot()), base);
  assert.deepEqual(w1.flags, { DOWNSPLAYED: 'no_denominator' });
  assert.deepEqual(w2.flags, { RECEIVEYARDSAFTER: 'suspect', DOWNSPLAYED: 'no_denominator' });
  assert.equal(FIELD_FLAGS.DOWNSPLAYED.flag, 'no_denominator');
  assert.match(formatFactsStrip(w2), /RECEIVEYARDSAFTER suspect/);
});

test('absent player refused with "no game recorded"', () => {
  const snap = writeJson(path.join(tmpDir(), 'snap.json'), syntheticSnapshot());
  assert.throws(() => ingestFacts(snap, { ...base, player: 'crawford', pgid: 3 }), /no game recorded/);
  assert.throws(() => ingestFacts(snap, { ...base, player: 'davis', pgid: 2 }), /no game recorded/);
  assert.throws(() => ingestFacts(snap, { ...base, pgid: 99 }), /no game recorded/);
});

test('absences are stored values, not nulls', () => {
  const snap = writeJson(path.join(tmpDir(), 'snap.json'), syntheticSnapshot());
  const [w1] = ingestFacts(snap, { ...base, absences: ['injury', 'portal', 'coach_trust'] });
  assert.deepEqual(w1.absences, [
    { field: 'injury', value: 'none_recorded' }, { field: 'portal', value: 'none_recorded' }, { field: 'coach_trust', value: 'none_recorded' },
  ]);
});

test('placeholder team -> team null with a note', () => {
  const snap = writeJson(path.join(tmpDir(), 'snap.json'), syntheticSnapshot({ franklinTeamIndex: 255 }));
  const [w1] = ingestFacts(snap, base);
  assert.equal(w1.team, null);
  assert.equal(w1.team_note, 'placeholder — infer nothing');
  const [n1] = ingestFacts(writeJson(path.join(tmpDir(), 'snap.json'), syntheticSnapshot()), base);
  assert.equal(n1.team.display_name, 'UL Monroe');
  assert.equal(n1.team_note, null);
});

test('pgid from the state file', () => {
  const dir = tmpDir();
  const snap = writeJson(path.join(dir, 'snap.json'), syntheticSnapshot());
  const stateFile = writeJson(path.join(dir, 'state.json'), { player: { pgid_in_canonical_save: 1 } });
  assert.equal(ingestFacts(snap, { player: PLAYER, seasonYearBase: 2026, stateFile }).length, 2);
});

test('addFacts: same hash is a no-op; a different hash needs supersede with a note', () => {
  const dir = tmpDir();
  const s = openStore({ dataRoot: path.join(dir, 'phone'), player: PLAYER });
  const snapA = writeJson(path.join(dir, 'a.json'), syntheticSnapshot());
  const r1 = addFacts(s, ingestFacts(snapA, base));
  assert.equal(r1.added.length, 2);
  const r2 = addFacts(s, ingestFacts(snapA, base));
  assert.equal(r2.added.length, 0);
  assert.deepEqual(r2.skipped.map((x) => x.reason), ['same_sha', 'same_sha']);
  assert.equal(s.list('facts_week').length, 2);

  // A later file repeating week 1 unchanged and changing week 2 by a stat correction.
  const changed = syntheticSnapshot();
  changed.players[0].games[1].stats.RUSHYARDS = 150;
  const snapB = writeJson(path.join(dir, 'b.json'), changed);
  assert.throws(() => addFacts(s, ingestFacts(snapB, base)), { code: 'FACTS_CONFLICT' });
  assert.equal(s.list('facts_week').length, 2, 'nothing written on refusal');
  assert.throws(() => addFacts(s, ingestFacts(snapB, base), { supersede: true }), /note/);
  const r3 = addFacts(s, ingestFacts(snapB, base), { supersede: true, note: 'save re-read after stat correction' });
  assert.deepEqual(r3.skipped.map((x) => x.reason), ['same_content']);
  assert.equal(r3.added.length, 1);
  const old = r1.added.find((w) => w.week === '2028-W02');
  assert.equal(r3.added[0].supersedes, old.id);
  assert.equal(s.latestFacts('2028-W02').line.RUSHYARDS, 150);
  assert.throws(() => s.update(old.id, { note: 'x' }), { code: 'CANON_IMMUTABLE' });
});

test('real week-2 snapshot (read-only): 2028-W02 and the 169 > 162 suspect flag', { skip: !fs.existsSync(REAL_W2) }, () => {
  const before = sha256File(REAL_W2);
  const weeks = ingestFacts(REAL_W2, { player: PLAYER, pgid: 897259, seasonYearBase: 2026 });
  const w2 = weeks.find((w) => w.week === '2028-W02');
  assert.ok(w2);
  assert.equal(w2.line.RECEIVEYARDSAFTER, 169);
  assert.equal(w2.line.RECEIVEYARDS, 162);
  assert.equal(w2.flags.RECEIVEYARDSAFTER, 'suspect');
  assert.equal(w2.derived.season_to_date.RUSHYARDS, 238);
  assert.equal(w2.derived.season_to_date.RECEIVEYARDS, 269);
  assert.equal(weeks.length, 2);
  assert.throws(() => ingestFacts(REAL_W2, { player: 'davis', pgid: 780785, seasonYearBase: 2026 }), /no game recorded/);
  assert.equal(sha256File(REAL_W2), before);
});
