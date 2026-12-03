// Tests countErrors and ActiveRosterSize ceiling handling on a real save copy with a team at 78.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { copyFileSync, existsSync, mkdtempSync, rmSync } from 'fs';
import { tmpdir } from 'os';
import { dirname, join } from 'path';
import { fileURLToPath } from 'url';
import Franchise from 'madden-franchise';
import { applyListChanges, planListChanges } from '../list_change.mjs';
import { ACTIVE_ROSTER_CEILING, applySign, countErrors, planSign } from '../sign.mjs';
import { applyTrade, planTrade } from '../trade.mjs';

const repoRoot = join(dirname(fileURLToPath(import.meta.url)), '..', '..', '..');
const savePath = process.env.MU_SAMPLE_SAVE || join(repoRoot, 'CAREER-GIANTS-AUTOSAVE');
const skip = existsSync(savePath) ? false : `no sample save at ${savePath}`;

async function withCopiedSave(fn) {
  const dir = mkdtempSync(join(tmpdir(), 'mu-count-errors-'));
  try {
    const file = join(dir, 'save');
    copyFileSync(savePath, file);
    const f = await Franchise.create(file, { autoParse: true, saveOnChange: false });
    return await fn(f, file);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

async function biggest(f, name) {
  const all = f.getAllTablesByName(name);
  for (const t of all) await t.readRecords();
  return all.reduce((a, b) => (!a || b.records.length > a.records.length ? b : a), null);
}

test('countErrors allows 0 delta and reductions above 75, and parameterizes the ceiling', { skip }, async () => {
  await withCopiedSave(async f => {
    const teamTable = await biggest(f, 'Team');
    const team = teamTable.records.find(r => !r.isEmpty && r.TeamIndex === 0);
    team.ActiveRosterSize = 78;

    assert.deepEqual(countErrors([{ team: team.ShortName, record: team, delta: { ActiveRosterSize: 0 } }], undefined, { activeRosterMax: 75 }), []);
    assert.deepEqual(countErrors([{ team: team.ShortName, record: team, delta: { ActiveRosterSize: -1 } }], undefined, { activeRosterMax: 75 }), []);
    assert.deepEqual(countErrors([{ team: team.ShortName, record: team, delta: { ActiveRosterSize: 1 } }]), []);
    assert.equal(ACTIVE_ROSTER_CEILING, 80);

    const over80 = countErrors([{ team: team.ShortName, record: team, delta: { ActiveRosterSize: 3 } }]);
    assert.equal(over80.length, 1);
    assert.match(over80[0], /above 80/);

    const over75 = countErrors([{ team: team.ShortName, record: team, delta: { ActiveRosterSize: 1 } }], undefined, { activeRosterMax: 75 });
    assert.equal(over75.length, 1);
    assert.match(over75[0], /above 75/);

    // Stage-aware in-season ceiling (65) must NOT be floored at schema maxValue (75)
    team.ActiveRosterSize = 65;
    assert.deepEqual(countErrors([{ team: team.ShortName, record: team, delta: { ActiveRosterSize: 0 } }], undefined, { activeRosterMax: 65 }), []);
    assert.deepEqual(countErrors([{ team: team.ShortName, record: team, delta: { ActiveRosterSize: -1 } }], undefined, { activeRosterMax: 65 }), []);
    const over65 = countErrors([{ team: team.ShortName, record: team, delta: { ActiveRosterSize: 1 } }], undefined, { activeRosterMax: 65 });
    assert.equal(over65.length, 1);
    assert.match(over65[0], /above 65/);
  });
});

test('sign, trade, and list_change handle a team at ActiveRosterSize 78 on a real save copy', { skip }, async () => {
  await withCopiedSave(async f => {
    const teamTable = await biggest(f, 'Team');
    const players = await biggest(f, 'Player');
    const t0 = teamTable.records.find(r => !r.isEmpty && r.TeamIndex === 0);
    const t1 = teamTable.records.find(r => !r.isEmpty && r.TeamIndex === 1);
    t0.ActiveRosterSize = 78;
    t0.SalCapRosterSize = 78;

    const fa = players.records.find(r => !r.isEmpty && r.ContractStatus === 'FreeAgent');
    const t0Roster = players.records.find(r => !r.isEmpty && r.TeamIndex === 0 && r.ContractStatus === 'Signed');
    const t0Ps = players.records.find(r => !r.isEmpty && r.TeamIndex === 0 && r.ContractStatus === 'PracticeSquad');
    const t1Roster = players.records.find(r => !r.isEmpty && r.TeamIndex === 1 && r.ContractStatus === 'Signed');

    // 1) Sign to Roster: +1 from 78 -> 79 succeeds with default 80, refused with 75
    const signItem = [{ pgid: fa.PresentationId, team_index: 0, list: 'Roster', contract: { Length: 1, SalaryYear0: 80 } }];
    assert.deepEqual((await planSign(f, signItem, { activeRosterMax: 80 })).errors, []);
    assert.equal((await planSign(f, signItem, { activeRosterMax: 75 })).errors.length, 1);

    // 2) Trade 1-for-1 (net delta 0 on t0 at 78): succeeds even with activeRosterMax: 75
    const tradeZero = [
      { from_team_index: 0, to_team_index: 1, pgids: [t0Roster.PresentationId] },
      { from_team_index: 1, to_team_index: 0, pgids: [t1Roster.PresentationId] },
    ];
    assert.deepEqual((await planTrade(f, tradeZero, { activeRosterMax: 75 })).errors, []);

    // 3) Trade away 1 player (delta -1 on t0: 78 -> 77): succeeds even with activeRosterMax: 75
    const tradeDown = [{ from_team_index: 0, to_team_index: 1, pgids: [t0Roster.PresentationId] }];
    const td = await planTrade(f, tradeDown, { activeRosterMax: 75 });
    assert.deepEqual(td.errors, []);

    // 4) List change: demote Roster -> PS (delta -1: 78 -> 77) succeeds with 75; promote PS -> Roster (+1: 78 -> 79) succeeds with 80, refused with 75
    if (t0Ps) {
      const promote = [{ pgid: t0Ps.PresentationId, team_index: 0, list: 'Roster', contract: { Length: 1, SalaryYear0: 80 } }];
      assert.deepEqual((await planListChanges(f, promote, { activeRosterMax: 80 })).errors, []);
      assert.equal((await planListChanges(f, promote, { activeRosterMax: 75 })).errors.length, 1);
    }
    const demote = [{ pgid: t0Roster.PresentationId, team_index: 0, list: 'PracticeSquad' }];
    const dm = await planListChanges(f, demote, { activeRosterMax: 75 });
    assert.deepEqual(dm.errors, []);

    // Apply sign at 78 -> 79 and verify ActiveRosterSize updated cleanly
    const sPlan = await planSign(f, signItem);
    assert.deepEqual(sPlan.errors, []);
    applySign(sPlan.plan);
    assert.equal(t0.ActiveRosterSize, 79);

    // Apply trade down 79 -> 78 and list demote 78 -> 77
    const td2 = await planTrade(f, [{ from_team_index: 0, to_team_index: 1, pgids: [t0Roster.PresentationId] }], { activeRosterMax: 75 });
    assert.deepEqual(td2.errors, []);
    applyTrade(td2.plan);
    assert.equal(t0.ActiveRosterSize, 78);

    const t0Roster2 = players.records.find(r => !r.isEmpty && r.TeamIndex === 0 && r.ContractStatus === 'Signed' && r.PresentationId !== fa.PresentationId);
    const dm2 = await planListChanges(f, [{ pgid: t0Roster2.PresentationId, team_index: 0, list: 'PracticeSquad' }], { activeRosterMax: 75 });
    assert.deepEqual(dm2.errors, []);
    applyListChanges(dm2.plan);
    assert.equal(t0.ActiveRosterSize, 77);
  });
});
