// Regression from the FATWINDOW week-2 block (M-4930/M-4932/M-4933): the week-1 save's traded players with a live
// PersonaNegotiation (23031 Turner II, 20377 Froholdt) reverted TeamIndex after the WEEK 1 -> WEEK 2 advance while
// their Roster lists stayed moved; 14649 Mitchell had no open talk and kept his team. The reader must expose each
// player's open talk, roster_integrity must flag a talk left on another team (I6), and the writer must refuse to
// trade, release or retire a player with an open talk. Skips without the evidence saves (git-ignored).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, mkdtempSync, rmSync } from 'fs';
import { tmpdir } from 'os';
import { dirname, join } from 'path';
import { fileURLToPath } from 'url';
import { readSave } from '../pc_save_reader.mjs';
import { writeSave } from '../save_writer.mjs';

const repoRoot = join(dirname(fileURLToPath(import.meta.url)), '..', '..', '..');
const evDir = join(repoRoot, 'data', 'tuning', 'seasons', 'FATWINDOW', 'evidence');
const week1 = join(evDir, 'week1_league_office_written.save');
const week2 = join(evDir, 'week2_after_madden.save');
const skip = existsSync(week1) && existsSync(week2) ? false : `no FATWINDOW evidence saves in ${evDir}`;

test('FATWINDOW evidence: reader exposes the open talk and I6 flags the stale negotiating team', { skip, timeout: 300_000 }, async () => {
  const before = await readSave(week1);
  const byPgid = new Map(before.players.map(p => [p.pgid, p]));
  for (const [pgid, team, talkTeam] of [[23031, 20, 1], [20377, 21, 6]]) {
    const p = byPgid.get(pgid);
    assert.equal(p.team_index, team);
    assert.ok(p.open_negotiation, `pgid ${pgid} has an open negotiation`);
    assert.equal(p.open_negotiation.team_index, talkTeam, `pgid ${pgid} talks with the old team`);
    assert.equal(p.open_negotiation.status, 'Active');
    assert.equal(p.open_negotiation.type, 'MindsetConversation');
  }
  assert.equal(byPgid.get(14649).open_negotiation, null, '14649 Mitchell has no open talk');

  // The week-1 save's I1-I5 are clean, but I6 sees the two stale talks before Madden advances a week.
  assert.equal(before.roster_integrity.counts.I2, 0);
  assert.equal(before.roster_integrity.counts.I3, 0);
  assert.equal(before.roster_integrity.counts.I6, 2, JSON.stringify(before.roster_integrity.violations));
  assert.equal(before.roster_integrity.ok, false);
  const i6 = before.roster_integrity.violations.filter(v => v.rule === 'I6').map(v => v.pgid).sort();
  assert.deepEqual(i6, [20377, 23031]);

  // After Madden's advance the talks are finished and the two TeamIndex values reverted: I2/I3 fire, I6 is clear.
  const after = await readSave(week2);
  assert.deepEqual([after.roster_integrity.counts.I2, after.roster_integrity.counts.I3, after.roster_integrity.counts.I6],
    [2, 2, 0]);
  const afterByPgid = new Map(after.players.map(p => [p.pgid, p]));
  assert.equal(afterByPgid.get(23031).team_index, 1);
  assert.equal(afterByPgid.get(20377).team_index, 6);
  assert.equal(afterByPgid.get(14649).team_index, 5);
});

test('FATWINDOW evidence: writer refuses a trade, release or retire of a player with an open talk, allows one without',
  { skip, timeout: 600_000 }, async () => {
    const dir = mkdtempSync(join(tmpdir(), 'mu-open-talk-test-'));
    try {
      // 23031 is on CAR (20) and has a live talk with CIN (1): every move that would leave that talk behind is
      // refused before the save is written.
      await assert.rejects(
        writeSave(week1, { trade: [{ from_team_index: 20, to_team_index: 1, pgids: [23031] }] }, join(dir, 'CAREER-TRADE')),
        /pgid 23031.*open contract negotiation/);
      await assert.rejects(writeSave(week1, { release: [23031] }, join(dir, 'CAREER-RELEASE')),
        /pgid 23031.*open contract negotiation/);
      await assert.rejects(writeSave(week1, { retire: [23031] }, join(dir, 'CAREER-RETIRE')),
        /pgid 23031.*open contract negotiation/);
      for (const name of ['CAREER-TRADE', 'CAREER-RELEASE', 'CAREER-RETIRE']) {
        assert.equal(existsSync(join(dir, name)), false, `${name} must not be written`);
      }

      // 14649 Mitchell has no open talk: the same trade from TB (5) to NYJ (17) is written and reads back moved.
      const out = join(dir, 'CAREER-TRADE-OK');
      const report = await writeSave(week1, {
        trade: [{ from_team_index: 5, to_team_index: 17, pgids: [14649] }],
      }, out);
      assert.equal(report.verified, true);
      const moved = await readSave(out);
      assert.equal(moved.players.find(p => p.pgid === 14649).team_index, 17);
      // The moved player passes I2/I3; the two pre-existing open talks on 23031/20377 are still the input's I6 only.
      assert.equal(moved.roster_integrity.counts.I2, 0, JSON.stringify(moved.roster_integrity.violations));
      assert.equal(moved.roster_integrity.counts.I3, 0, JSON.stringify(moved.roster_integrity.violations));
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });
