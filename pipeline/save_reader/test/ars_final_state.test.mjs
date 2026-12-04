// Acceptance tests for final-state ActiveRosterSize, J1/J2/J3, and M-3597 edge cases on a MUBASE copy.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { copyFileSync, existsSync, mkdtempSync, rmSync } from 'fs';
import { tmpdir } from 'os';
import { dirname, join } from 'path';
import { fileURLToPath } from 'url';
import Franchise from 'madden-franchise';
import { arraySlots, decodeRef, encodeRef, packedRefs } from '../lib.mjs';
import { readSave } from '../pc_save_reader.mjs';
import { moveTables, readList } from '../sign.mjs';
import { writeSave } from '../save_writer.mjs';

const repoRoot = join(dirname(fileURLToPath(import.meta.url)), '..', '..', '..');
const mubasePath = join(repoRoot, 'data', 'baselines', 'CAREER-MUBASE.pristine');
const skipMubase = existsSync(mubasePath) ? false : `no MUBASE save at ${mubasePath}`;

const SAMPLE_CONTRACT = { Length: 2, CurrentYear: 0, SalaryYear0: 80, BonusYear0: 0, SalaryYear1: 80, BonusYear1: 0 };

function teamByShort(snap, shortName) {
  const t = snap.teams.find(x => x.short_name === shortName);
  assert.ok(t, `team ${shortName} exists`);
  return t;
}

async function teamArs(savePath, teamIndex) {
  const dir = mkdtempSync(join(tmpdir(), 'mu-ars-inspect-'));
  try {
    copyFileSync(savePath, join(dir, 'save'));
    const f = await Franchise.create(join(dir, 'save'), { autoParse: true, saveOnChange: false });
    const teamTable = await moveTables(f).byName('Team');
    return teamTable.records.find(r => !r.isEmpty && r.TeamIndex === teamIndex).ActiveRosterSize;
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

function teamIrCount(snap, teamIndex) {
  return snap.players.filter(p => p.team_index === teamIndex && p.status === 'Signed' && p.injury?.injured_reserve).length;
}

function teamRosterCount(snap, teamIndex) {
  return snap.players.filter(p => p.team_index === teamIndex && p.status === 'Signed').length;
}

test('J1/J2/M-3597: final-state ARS handles C1-C4, T3, T4, IR FA sign, drifted team, and over-max release (MUBASE copy)',
  { skip: skipMubase, timeout: 600_000 }, async () => {
    const dir = mkdtempSync(join(tmpdir(), 'mu-ars-final-test-'));
    try {
      const inCopy = join(dir, 'MUBASE-COPY');
      copyFileSync(mubasePath, inCopy);
      const before = await readSave(inCopy);
      const det = teamByShort(before, 'DET');
      const chi = teamByShort(before, 'CHI');
      const ir16191 = before.players.find(p => p.pgid === 16191);
      assert.ok(ir16191 && ir16191.team_index === det.team_index && ir16191.injury?.injured_reserve);
      const healthyDet = before.players.find(p => p.team_index === det.team_index && p.status === 'Signed' && !p.injury?.injured_reserve);
      assert.ok(healthyDet);

      // C1: trade IR 16191 DET->CHI and set IR off.
      const outC1 = join(dir, 'OUT-C1');
      await writeSave(inCopy, {
        trade: [{ from_team_index: det.team_index, to_team_index: chi.team_index, pgids: [16191] }],
        players: [{ pgid: 16191, set: { IsInjuredReserve: false } }],
        activeRosterMax: 80,
      }, outC1);
      const sC1 = await readSave(outC1);
      assert.equal(sC1.roster_integrity.ok, true, `C1 integrity: ${JSON.stringify(sC1.roster_integrity.violations)}`);
      assert.equal(await teamArs(outC1, det.team_index), 65);
      assert.equal(await teamArs(outC1, chi.team_index), 66);

      // C2: trade healthy DET player DET->CHI and set IR on.
      const outC2 = join(dir, 'OUT-C2');
      await writeSave(inCopy, {
        trade: [{ from_team_index: det.team_index, to_team_index: chi.team_index, pgids: [healthyDet.pgid] }],
        players: [{ pgid: healthyDet.pgid, set: { IsInjuredReserve: true } }],
        activeRosterMax: 80,
      }, outC2);
      const sC2 = await readSave(outC2);
      assert.equal(sC2.roster_integrity.ok, true, `C2 integrity: ${JSON.stringify(sC2.roster_integrity.violations)}`);
      assert.equal(await teamArs(outC2, det.team_index), 64);
      assert.equal(await teamArs(outC2, chi.team_index), 65);
      assert.equal(teamIrCount(sC2, chi.team_index), 1);

      // C3: list_change demotes 16191 to DET's PS and sets IR off.
      const outC3 = join(dir, 'OUT-C3');
      await writeSave(inCopy, {
        lists: [{ pgid: 16191, team_index: det.team_index, list: 'PracticeSquad' }],
        players: [{ pgid: 16191, set: { IsInjuredReserve: false } }],
        activeRosterMax: 80,
      }, outC3);
      const sC3 = await readSave(outC3);
      assert.equal(sC3.roster_integrity.ok, true, `C3 integrity: ${JSON.stringify(sC3.roster_integrity.violations)}`);
      assert.equal(await teamArs(outC3, det.team_index), 65);

      // C4: list_change demotes healthy DET player to DET's PS and sets IR on.
      const outC4 = join(dir, 'OUT-C4');
      await writeSave(inCopy, {
        lists: [{ pgid: healthyDet.pgid, team_index: det.team_index, list: 'PracticeSquad' }],
        players: [{ pgid: healthyDet.pgid, set: { IsInjuredReserve: true } }],
        activeRosterMax: 80,
      }, outC4);
      const sC4 = await readSave(outC4);
      assert.equal(sC4.roster_integrity.ok, true, `C4 integrity: ${JSON.stringify(sC4.roster_integrity.violations)}`);
      assert.equal(await teamArs(outC4, det.team_index), 64);

      // T3: trade IR 16191 into CHI's PracticeSquad.
      const outT3 = join(dir, 'OUT-T3');
      await writeSave(inCopy, {
        trade: [{
          from_team_index: det.team_index,
          to_team_index: chi.team_index,
          pgids: [16191],
          lists: [{ pgid: 16191, list: 'PracticeSquad' }],
        }],
        activeRosterMax: 80,
      }, outT3);
      const sT3 = await readSave(outT3);
      assert.equal(sT3.roster_integrity.ok, true, `T3 integrity: ${JSON.stringify(sT3.roster_integrity.violations)}`);
      assert.equal(await teamArs(outT3, det.team_index), 65);
      assert.equal(await teamArs(outT3, chi.team_index), 65);

      // T4: trade-promote an IR-flagged PS player (first demote 16191 to DET's PS, then trade-promote to CHI's Roster).
      const outT4Pre = join(dir, 'OUT-T4-PRE');
      await writeSave(inCopy, {
        lists: [{ pgid: 16191, team_index: det.team_index, list: 'PracticeSquad' }],
        activeRosterMax: 80,
      }, outT4Pre);
      const outT4 = join(dir, 'OUT-T4');
      await writeSave(outT4Pre, {
        trade: [{
          from_team_index: det.team_index,
          to_team_index: chi.team_index,
          pgids: [16191],
          lists: [{ pgid: 16191, list: 'Roster', contract: SAMPLE_CONTRACT }],
        }],
        activeRosterMax: 80,
      }, outT4);
      const sT4 = await readSave(outT4);
      assert.equal(sT4.roster_integrity.ok, true, `T4 integrity: ${JSON.stringify(sT4.roster_integrity.violations)}`);
      assert.equal(await teamArs(outT4, chi.team_index), 65);
      assert.equal(teamRosterCount(sT4, chi.team_index), 66);
      assert.equal(teamIrCount(sT4, chi.team_index), 1);

      // J2: sign IR-flagged FreeAgent pgid 20975 to CHI's Roster.
      const fa20975 = before.players.find(p => p.pgid === 20975);
      assert.ok(fa20975 && fa20975.status === 'FreeAgent' && fa20975.injury?.injured_reserve);
      const outJ2 = join(dir, 'OUT-J2');
      await writeSave(inCopy, {
        sign: [{ pgid: 20975, team_index: chi.team_index, list: 'Roster', contract: SAMPLE_CONTRACT }],
        activeRosterMax: 80,
      }, outJ2);
      const sJ2 = await readSave(outJ2);
      assert.equal(sJ2.roster_integrity.ok, true, `J2 integrity: ${JSON.stringify(sJ2.roster_integrity.violations)}`);
      assert.equal(await teamArs(outJ2, chi.team_index), 65);
      assert.equal(teamRosterCount(sJ2, chi.team_index), 66);
      assert.equal(teamIrCount(sJ2, chi.team_index), 1);

      // M-3597 #2: over-max team releasing 1 writes clean; adding 1 above max is refused.
      const outOverMaxRel = join(dir, 'OUT-OVERMAX-REL');
      await writeSave(inCopy, {
        release: [healthyDet.pgid],
        activeRosterMax: 60,
      }, outOverMaxRel);
      const sOverMaxRel = await readSave(outOverMaxRel);
      assert.equal(sOverMaxRel.roster_integrity.ok, true);
      assert.equal(await teamArs(outOverMaxRel, det.team_index), 64);

      const healthyChi = before.players.find(p => p.team_index === chi.team_index && p.status === 'Signed' && !p.injury?.injured_reserve);
      await assert.rejects(
        writeSave(inCopy, {
          trade: [{ from_team_index: chi.team_index, to_team_index: det.team_index, pgids: [healthyChi.pgid] }],
          activeRosterMax: 60,
        }, join(dir, 'OUT-OVERMAX-ADD')),
        /exceeds max 60/,
      );

      // M-3597 #1: already-drifted team (DET +2) touched by write repairs DET's I4 to 0, while untouched team stays untouched.
      const drifted = join(dir, 'MUBASE-DRIFTED');
      copyFileSync(inCopy, drifted);
      const f = await Franchise.create(drifted, { autoParse: true, saveOnChange: false });
      const teamTable = await moveTables(f).byName('Team');
      const detRec = teamTable.records.find(r => !r.isEmpty && r.TeamIndex === det.team_index);
      detRec.ActiveRosterSize += 2;
      await f.save(drifted);

      const outRepaired = join(dir, 'OUT-REPAIRED');
      await writeSave(drifted, {
        release: [healthyDet.pgid],
        activeRosterMax: 80,
      }, outRepaired);
      const sRepaired = await readSave(outRepaired);
      assert.equal(sRepaired.roster_integrity.ok, true, `repaired integrity: ${JSON.stringify(sRepaired.roster_integrity.violations)}`);
      assert.equal(await teamArs(outRepaired, det.team_index), 64);

      // K1 D3: DET record 67, true 65, max 65, signs 1 -> REFUSED (true count 65 -> 66 exceeds 65).
      const fa0 = before.players.find(p => p.status === 'FreeAgent' && p.team_index === 32 && !p.injury?.injured_reserve);
      assert.ok(fa0);
      await assert.rejects(
        writeSave(drifted, {
          sign: [{ pgid: fa0.pgid, team_index: det.team_index, list: 'Roster', contract: SAMPLE_CONTRACT }],
          activeRosterMax: 65,
        }, join(dir, 'OUT-K1-D3')),
        /exceeds max 65/,
      );

      // K1 D4: DET record 63, true 65, max 63, releases 1 -> WRITTEN with ARS 64 and I4 = 0.
      const driftedLow = join(dir, 'MUBASE-DRIFTED-LOW');
      copyFileSync(inCopy, driftedLow);
      const fLow = await Franchise.create(driftedLow, { autoParse: true, saveOnChange: false });
      const teamTableLow = await moveTables(fLow).byName('Team');
      const detRecLow = teamTableLow.records.find(r => !r.isEmpty && r.TeamIndex === det.team_index);
      detRecLow.ActiveRosterSize -= 2;
      await fLow.save(driftedLow);

      const outD4 = join(dir, 'OUT-K1-D4');
      await writeSave(driftedLow, {
        release: [healthyDet.pgid],
        activeRosterMax: 63,
      }, outD4);
      const sD4 = await readSave(outD4);
      assert.equal(sD4.roster_integrity.ok, true, `D4 integrity: ${JSON.stringify(sD4.roster_integrity.violations)}`);
      assert.equal(await teamArs(outD4, det.team_index), 64);

      // K2 P3 (+ L2): releasing a player also listed on another team's Roster touches that team and updates its ARS, SalCapRosterSize, and SalCapNextYearRosterSize.
      const nextYearDet = before.players.find(
        p => p.team_index === det.team_index && p.status === 'Signed' && !p.injury?.injured_reserve
          && (p.contract_length ?? 0) - (p.contract_year ?? 0) > 1,
      ) ?? healthyDet;
      const dupSave = join(dir, 'MUBASE-DUP');
      copyFileSync(inCopy, dupSave);
      const fDup = await Franchise.create(dupSave, { autoParse: true, saveOnChange: false });
      const tDup = moveTables(fDup);
      const pDup = await tDup.byName('Player');
      const teamDup = await tDup.byName('Team');
      const detPlayerRow = pDup.records.findIndex(r => !r.isEmpty && r.PresentationId === nextYearDet.pgid);
      assert.ok(detPlayerRow >= 0);
      const chiRec = teamDup.records.find(r => !r.isEmpty && r.TeamIndex === chi.team_index);
      const chiList = await readList(tDup, chiRec.Roster);
      const chiRefs = packedRefs(chiList.before).refs;
      const chiSlots = arraySlots(Object.keys(chiList.record.fields));
      chiList.record[chiSlots[chiRefs.length]] = encodeRef(pDup.header.tableId, detPlayerRow);
      chiRec.ActiveRosterSize += 1;
      chiRec.SalCapRosterSize += 1;
      const detHasNextYear = (nextYearDet.contract_length ?? 0) - (nextYearDet.contract_year ?? 0) > 1;
      if (detHasNextYear) chiRec.SalCapNextYearRosterSize += 1;
      await fDup.save(dupSave);

      const outP3 = join(dir, 'OUT-K2-P3');
      await writeSave(dupSave, {
        release: [nextYearDet.pgid],
        activeRosterMax: 80,
      }, outP3);
      const sP3 = await readSave(outP3);
      assert.equal(sP3.roster_integrity.ok, true, `P3 integrity: ${JSON.stringify(sP3.roster_integrity.violations)}`);
      assert.equal(await teamArs(outP3, chi.team_index), 65);
      const chiAfter = teamByShort(sP3, 'CHI');
      assert.equal(chiAfter.cap.SalCapRosterSize, 65);
      if (detHasNextYear) {
        assert.equal(chiAfter.cap.SalCapNextYearRosterSize, chi.cap.SalCapNextYearRosterSize);
      }

      // L1: a same-team duplicate in Roster counts every occurrence in finalRows so signing past max is refused.
      const sameDupSave = join(dir, 'MUBASE-SAME-DUP');
      copyFileSync(inCopy, sameDupSave);
      const fSameDup = await Franchise.create(sameDupSave, { autoParse: true, saveOnChange: false });
      const tSameDup = moveTables(fSameDup);
      const pSameDup = await tSameDup.byName('Player');
      const teamSameDup = await tSameDup.byName('Team');
      const chiPlayer = before.players.find(p => p.team_index === chi.team_index && p.status === 'Signed' && !p.injury?.injured_reserve);
      assert.ok(chiPlayer);
      const chiPlayerRow = pSameDup.records.findIndex(r => !r.isEmpty && r.PresentationId === chiPlayer.pgid);
      assert.ok(chiPlayerRow >= 0);
      const chiRec2 = teamSameDup.records.find(r => !r.isEmpty && r.TeamIndex === chi.team_index);
      const chiList2 = await readList(tSameDup, chiRec2.Roster);
      const chiRefs2 = packedRefs(chiList2.before).refs;
      const chiSlots2 = arraySlots(Object.keys(chiList2.record.fields));
      chiList2.record[chiSlots2[chiRefs2.length]] = encodeRef(pSameDup.header.tableId, chiPlayerRow);
      chiRec2.ActiveRosterSize += 1;
      chiRec2.SalCapRosterSize += 1;
      await fSameDup.save(sameDupSave);

      const fa1 = before.players.find(p => p.status === 'FreeAgent' && p.team_index === 32 && !p.injury?.injured_reserve && p.pgid !== fa0.pgid);
      assert.ok(fa1);
      await assert.rejects(
        writeSave(sameDupSave, {
          sign: [{ pgid: fa0.pgid, team_index: chi.team_index, list: 'Roster', contract: SAMPLE_CONTRACT }],
          activeRosterMax: 65,
        }, join(dir, 'OUT-L1A')),
        /CHI ActiveRosterSize: 66 -> 67: exceeds max 65/,
      );
      await assert.rejects(
        writeSave(sameDupSave, {
          sign: [
            { pgid: fa0.pgid, team_index: chi.team_index, list: 'Roster', contract: SAMPLE_CONTRACT },
            { pgid: fa1.pgid, team_index: chi.team_index, list: 'Roster', contract: SAMPLE_CONTRACT },
          ],
          activeRosterMax: 65,
        }, join(dir, 'OUT-L1B')),
        /CHI ActiveRosterSize: 66 -> 68: exceeds max 65/,
      );
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });
