// Regression for the 2027 UDFA block (audit-c1 F1/F2, M-4999/M-5000): the draft overwrite's temporary ActiveRosterSize
// overflow is resolved by releases in the same document, so the per-block redraft count check must not refuse it;
// the final-state check stays the authority. A still-over-limit document is refused with the true final-state error
// and without the misleading follow-on `sign pgid` refusals. Skips without the parked RECAP_UDFA save and edits.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, mkdtempSync, readFileSync, rmSync } from 'fs';
import { tmpdir } from 'os';
import { dirname, join } from 'path';
import { fileURLToPath } from 'url';
import { readSave } from '../pc_save_reader.mjs';
import { writeSave } from '../save_writer.mjs';

const repoRoot = join(dirname(fileURLToPath(import.meta.url)), '..', '..', '..');
const dir = process.env.MU_UDFA2027_DIR || join(repoRoot, 'data', 'audit_reports', 'audit-c1-udfa2027');
const savePath = process.env.MU_UDFA2027_SAVE || join(dir, 'save', 'CAREER-TUNE-FATWINDC');
const protoEdits = process.env.MU_UDFA2027_PROTO_EDITS || join(dir, 'proto_edits.json');
const failingEdits = process.env.MU_UDFA2027_EDITS || join(dir, 'edits.json');
const skip = existsSync(savePath) && existsSync(protoEdits) && existsSync(failingEdits)
  ? false : `no 2027 UDFA fixtures in ${dir}`;

test('draft overwrite + post-draft trim in one write verifies: MIA <= 80 with all 12 picks, 157 UDFA signings, I1-I6 = 0',
  { skip, timeout: 300_000 }, async () => {
    const work = mkdtempSync(join(tmpdir(), 'mu-redraft-limit-'));
    try {
      const edits = JSON.parse(readFileSync(protoEdits, 'utf8'));
      const out = join(work, 'CAREER-UDFA-FIXED');
      const report = await writeSave(savePath, edits, out);
      assert.equal(report.verified, true);
      assert.equal(report.sign.signed, 157);
      assert.equal(report.release.released, 2);

      const snap = await readSave(out);
      assert.equal(snap.roster_integrity.ok, true,
        `expected I1-I6 = 0, got: ${JSON.stringify(snap.roster_integrity.violations)}`);
      const byPgid = new Map(snap.players.map(p => [p.pgid, p]));
      for (const team of snap.teams) {
        const active = snap.players.filter(p => p.team_index === team.team_index
          && p.status === 'Signed' && !p.injury?.injured_reserve).length;
        assert.ok(active <= 80, `${team.short_name} active ${active} exceeds 80`);
      }
      const mia = snap.teams.find(t => t.short_name === 'MIA');
      assert.ok(mia);
      const miaPicks = [...edits.redraft.reassign, ...edits.redraft.sign]
        .filter(e => e.team_index === mia.team_index).map(e => e.pgid);
      assert.equal(miaPicks.length, 12);
      for (const pgid of miaPicks) {
        assert.equal(byPgid.get(pgid)?.team_index, mia.team_index, `MIA keeps pick pgid ${pgid}`);
        assert.equal(byPgid.get(pgid)?.status, 'Signed', `MIA pick pgid ${pgid} is Signed`);
      }
      const activeMia = snap.players.filter(p => p.team_index === mia.team_index
        && p.status === 'Signed' && !p.injury?.injured_reserve).length;
      assert.equal(activeMia, 80, 'MIA trimmed to exactly 80 active');
      for (const pgid of [2615, 2495, 2592, 2745]) {
        const item = edits.sign.find(s => s.pgid === pgid);
        assert.ok(item, `sign item for pgid ${pgid}`);
        const p = byPgid.get(pgid);
        assert.equal(p?.status, 'Signed', `pgid ${pgid} signed as UDFA`);
        assert.equal(p?.team_index, item.team_index, `pgid ${pgid} on its UDFA team`);
        assert.equal(p?.draft_round, null, `pgid ${pgid} draft fields cleared`);
      }
    } finally {
      rmSync(work, { recursive: true, force: true });
    }
  });

test('an untrimmed over-limit draft overwrite is refused by the final-state check with no follow-on sign refusals',
  { skip, timeout: 300_000 }, async () => {
    const work = mkdtempSync(join(tmpdir(), 'mu-redraft-over-'));
    try {
      const edits = JSON.parse(readFileSync(failingEdits, 'utf8'));
      const out = join(work, 'CAREER-UDFA-REFUSED');
      let message = '';
      await assert.rejects(writeSave(savePath, edits, out), err => {
        message = err.message;
        return true;
      });
      assert.match(message, /MIA ActiveRosterSize: 77 -> 82: exceeds max 80/);
      assert.doesNotMatch(message, /redraft: MIA ActiveRosterSize/);
      assert.doesNotMatch(message, /sign pgid (2615|2495|2592|2745)/);
      assert.equal(existsSync(out), false, 'refused write creates no output');
    } finally {
      rmSync(work, { recursive: true, force: true });
    }
  });
