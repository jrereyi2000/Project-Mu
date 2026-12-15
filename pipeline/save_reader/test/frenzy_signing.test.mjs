// M-4949 F1 regression (M-4932): activeNegotiations must filter Type MindsetConversation as well as Status Active.
// FreeAgentFrenzy talks stay Active on free agents with bidding teams; before the fix, signing such a free agent
// failed the whole write on the I6 read-back (pgid 13200 on CAREER-FAW2). Real save copies; skips explicitly when
// the saves-archive folder is absent (the git-ignored PC saves are not in a fresh worktree).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { copyFileSync, existsSync, mkdtempSync, rmSync } from 'fs';
import { tmpdir } from 'os';
import { join } from 'path';
import { readSave } from '../pc_save_reader.mjs';
import { writeSave } from '../save_writer.mjs';

const archive = process.env.MU_SAVES_ARCHIVE || '/mnt/c/Users/jrere/Documents/Madden NFL 27/saves-archive';
const faw2 = join(archive, 'CAREER-FAW2');
const faw1 = join(archive, 'CAREER-FAW1');
const draftwk = join(archive, 'CAREER-DRAFTWK');
const skipFaw2 = existsSync(faw2) ? false : `no CAREER-FAW2 in ${archive}`;
const skipOthers = existsSync(faw1) && existsSync(draftwk) ? false : `no CAREER-FAW1/DRAFTWK in ${archive}`;

test('FAW2: FreeAgentFrenzy talks are not open negotiations and a frenzy free agent signs with I6 = 0',
  { skip: skipFaw2, timeout: 600_000 }, async () => {
    const snap = await readSave(faw2);
    const flagged = snap.players.filter(p => p.open_negotiation);
    assert.equal(flagged.length, 2, 'only the 2 MindsetConversation own-team talks are flagged');
    assert.ok(flagged.every(p => p.open_negotiation.type === 'MindsetConversation'));
    assert.ok(flagged.every(p => p.status === 'Signed'));
    const freeAgents = snap.players.filter(p => p.status === 'FreeAgent');
    assert.ok(freeAgents.length > 0);
    assert.ok(freeAgents.every(p => p.open_negotiation === null), 'no free agent carries an open negotiation');
    const target = snap.players.find(p => p.pgid === 13200);
    assert.equal(target.status, 'FreeAgent');
    assert.equal(target.open_negotiation, null);

    const dir = mkdtempSync(join(tmpdir(), 'mu-frenzy-sign-'));
    try {
      const contract = { Length: 1, CurrentYear: 0, SalaryYear0: 120, BonusYear0: 0 };
      for (const team of [0, 7]) {
        const out = join(dir, `CAREER-FAW2-SIGN-${team}`);
        const report = await writeSave(faw2, {
          sign: [{ pgid: 13200, team_index: team, list: 'Roster', contract }],
        }, out, { overwriteOut: true, confirmFranchiseClosed: true });
        assert.equal(report.verified, true, `team ${team} write verified`);
        const after = await readSave(out);
        const signed = after.players.find(p => p.pgid === 13200);
        assert.equal(signed.status, 'Signed');
        assert.equal(signed.team_index, team);
        assert.equal(after.roster_integrity.counts.I6, 0, JSON.stringify(after.roster_integrity.violations));
        assert.equal(after.roster_integrity.ok, true);
      }
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });

test('DRAFTWK and FAW1: flagged set is the own-team MindsetConversation talks only, I6 = 0',
  { skip: skipOthers, timeout: 600_000 }, async () => {
    for (const [path, expected] of [[draftwk, 8], [faw1, 6]]) {
      const snap = await readSave(path);
      const flagged = snap.players.filter(p => p.open_negotiation);
      assert.equal(flagged.length, expected, `${path}: flagged count`);
      assert.ok(flagged.every(p => p.open_negotiation.type === 'MindsetConversation'));
      assert.ok(flagged.every(p => p.team_index === p.open_negotiation.team_index));
      assert.equal(snap.roster_integrity.counts.I6, 0, JSON.stringify(snap.roster_integrity.violations));
    }
  });
