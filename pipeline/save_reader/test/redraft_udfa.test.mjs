// Verifies redraft release + UDFA sign of the same pgid in one writeSave call (M-3670, M-3671).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, mkdtempSync, rmSync } from 'fs';
import { tmpdir } from 'os';
import { dirname, join } from 'path';
import { fileURLToPath } from 'url';
import Franchise from 'madden-franchise';
import { readSave } from '../pc_save_reader.mjs';
import { writeSave } from '../save_writer.mjs';
import { livePlayerRecord, playerRowsByPgid } from '../lib.mjs';
import { moveTables } from '../sign.mjs';

const repoRoot = join(dirname(fileURLToPath(import.meta.url)), '..', '..', '..');
const savePath = process.env.MU_SAMPLE_SAVE || join(repoRoot, 'CAREER-GIANTS-AUTOSAVE');
const skip = existsSync(savePath) ? false : `no sample save at ${savePath}`;

test('redraft release + UDFA sign of the same pgid in one write verifies final state and I1-I5 = 0', { skip, timeout: 300_000 }, async () => {
  const dir = mkdtempSync(join(tmpdir(), 'mu-redraft-udfa-'));
  try {
    const snap = await readSave(savePath);
    const candidate = snap.players.find(p => p.status === 'Signed' && p.team_index < 32 && p.pgid != null);
    assert.ok(candidate, 'expected a Signed rostered player in sample save');
    const fromTeam = candidate.team_index;
    const toTeam = (fromTeam + 1) % 32;
    const out = join(dir, 'CAREER-REDRAFT-UDFA');
    const edits = {
      redraft: { release: [candidate.pgid] },
      sign: [{ pgid: candidate.pgid, team_index: toTeam, list: 'Roster', contract: { Length: 1, SalaryYear0: 70 } }],
    };
    const report = await writeSave(savePath, edits, out);
    assert.equal(report.verified, true);
    assert.equal(report.redraft.released, 1);
    assert.equal(report.sign.signed, 1);

    const check = await Franchise.create(out, { autoParse: true, saveOnChange: false });
    const table = await moveTables(check).byName('Player');
    const p = livePlayerRecord(table, playerRowsByPgid(table), candidate.pgid);
    assert.ok(p, 'player record present after write');
    assert.equal(p.TeamIndex, toTeam);
    assert.equal(p.ContractStatus, 'Signed');
    assert.equal(p.PLYR_DRAFTROUND, 63);
    assert.equal(p.PLYR_DRAFTPICK, 511);
    assert.equal(p.PLYR_DRAFTTEAM, 0);

    const outSnap = await readSave(out);
    assert.equal(outSnap.roster_integrity.ok, true, `expected I1-I5 = 0, got: ${JSON.stringify(outSnap.roster_integrity.violations)}`);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});
