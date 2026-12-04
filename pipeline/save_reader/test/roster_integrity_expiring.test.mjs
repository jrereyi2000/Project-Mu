// Stage-aware I2 Expiring checks and Expiring release on a real MUBASE copy (M-3637, M-3638).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { copyFileSync, existsSync, mkdtempSync, rmSync } from 'fs';
import { tmpdir } from 'os';
import { dirname, join } from 'path';
import { fileURLToPath } from 'url';
import Franchise from 'madden-franchise';
import { decodeRef, packedRefs, playerRowsByPgid } from '../lib.mjs';
import { readSave } from '../pc_save_reader.mjs';
import { checkRosterIntegrity } from '../roster_integrity.mjs';
import { writeSave } from '../save_writer.mjs';
import { moveTables, readList } from '../sign.mjs';

const repoRoot = join(dirname(fileURLToPath(import.meta.url)), '..', '..', '..');
const mubasePath = join(repoRoot, 'data', 'baselines', 'CAREER-MUBASE.pristine');
const skipMubase = existsSync(mubasePath) ? false : `no MUBASE save at ${mubasePath}`;

async function openMutatedMubase(dir, name, mutateFn) {
  const path = join(dir, name);
  copyFileSync(mubasePath, path);
  const f = await Franchise.create(path, { autoParse: true, saveOnChange: false });
  const tables = moveTables(f);
  await mutateFn(f, tables);
  await f.save();
  return path;
}

test('I2 allows Expiring on Roster in OffSeason weeks 0-1 (stage 1), flags weeks 2-3 and in-season, and Expiring release keeps SalCapRosterSize (MUBASE copy)',
  { skip: skipMubase, timeout: 300_000 }, async () => {
    const dir = mkdtempSync(join(tmpdir(), 'mu-expiring-i2-'));
    try {
      const snap = await readSave(mubasePath);
      const det = snap.teams.find(t => t.short_name === 'DET');
      const detSigned = snap.players.filter(p => p.team_index === det.team_index && p.status === 'Signed' && !p.injury?.injured_reserve);
      assert.ok(detSigned.length >= 2, 'DET has at least 2 signed non-IR players');
      const target = detSigned[0];
      const signedTarget = detSigned[1];

      // 1. In-season: Expiring on Roster must flag I2.
      const inSeasonPath = await openMutatedMubase(dir, 'IN-SEASON', async (_f, tables) => {
        const pt = await tables.byName('Player');
        const rows = playerRowsByPgid(pt).get(target.pgid);
        pt.records[rows[0]].ContractStatus = 'Expiring';
      });
      const f1 = await Franchise.create(inSeasonPath, { autoParse: true, saveOnChange: false });
      const ri1 = await checkRosterIntegrity(f1);
      assert.equal(ri1.counts.I2, 1, `expected 1 in-season I2 violation, got ${JSON.stringify(ri1.counts)}`);
      assert.equal(ri1.ok, false);
      assert.match(ri1.violations[0].message, /ContractStatus=Expiring/);

      // 2. Real OffSeason (week, stage) pairs: (0,1), (1,1), (2,1), (3,2) -> I2 = 0, 0, 1, 1.
      const cases = [
        { name: 'OFFSEASON-W0-S1', week: 0, stage: 1, expectedI2: 0 },
        { name: 'OFFSEASON-W1-S1', week: 1, stage: 1, expectedI2: 0 },
        { name: 'OFFSEASON-W2-S1', week: 2, stage: 1, expectedI2: 1 },
        { name: 'OFFSEASON-W3-S2', week: 3, stage: 2, expectedI2: 1 },
      ];
      let off0Path = null;
      for (const c of cases) {
        const p = await openMutatedMubase(dir, c.name, async (_f, tables) => {
          const si = (await tables.byName('SeasonInfo')).records.find(r => !r.isEmpty);
          si.CurrentStage = 'OffSeason';
          si.CurrentWeek = c.week;
          si.CurrentOffseasonStage = c.stage;
          const pt = await tables.byName('Player');
          const rows = playerRowsByPgid(pt).get(target.pgid);
          const pRec = pt.records[rows[0]];
          pRec.ContractStatus = 'Expiring';
          const ref = decodeRef(pRec.Contract);
          if (ref) {
            const cr = (await tables.byId(ref.table)).records[ref.row];
            cr.CurrentYear = cr.Length;
          }
        });
        if (c.week === 0) off0Path = p;
        const fc = await Franchise.create(p, { autoParse: true, saveOnChange: false });
        const ric = await checkRosterIntegrity(fc);
        assert.equal(ric.counts.I2, c.expectedI2, `${c.name}: expected I2=${c.expectedI2}, got ${JSON.stringify(ric.counts)}`);
        if (c.expectedI2 === 0) {
          assert.equal(ric.ok, true, `${c.name}: expected 0 violations: ${JSON.stringify(ric.violations)}`);
        }
      }

      // 3. Releasing one Expiring + one Signed player from DET in OffSeason week 0 (stage 1):
      //    ARS -2, SalCapRosterSize -1 (Expiring excluded), SalCapNextYearRosterSize -(1 if Signed has >1 yr left), I1-I5 = 0.
      const fBefore = await Franchise.create(off0Path, { autoParse: true, saveOnChange: false });
      const ttBefore = await moveTables(fBefore).byName('Team');
      const detBefore = ttBefore.records.find(r => !r.isEmpty && r.TeamIndex === det.team_index);
      const ptBefore = await moveTables(fBefore).byName('Player');
      const signedRow = playerRowsByPgid(ptBefore).get(signedTarget.pgid)[0];
      const signedP = ptBefore.records[signedRow];
      const cRef = signedP.Contract;
      let signedNextYear = 0;
      if (cRef) {
        const ct = await moveTables(fBefore).byId(parseInt(cRef.slice(0, 15), 2));
        const cr = ct.records[parseInt(cRef.slice(15), 2)];
        if (cr.Length - cr.CurrentYear > 1) signedNextYear = 1;
      }

      const relOut = join(dir, 'OFFSEASON-W0-REL');
      await writeSave(off0Path, { release: [target.pgid, signedTarget.pgid] }, relOut);
      const sRel = await readSave(relOut);
      assert.equal(sRel.roster_integrity.ok, true, `release integrity: ${JSON.stringify(sRel.roster_integrity.violations)}`);
      const fAfter = await Franchise.create(relOut, { autoParse: true, saveOnChange: false });
      const ttAfter = await moveTables(fAfter).byName('Team');
      const detAfter = ttAfter.records.find(r => !r.isEmpty && r.TeamIndex === det.team_index);
      assert.equal(detAfter.ActiveRosterSize, detBefore.ActiveRosterSize - 2, 'ARS drops by 2');
      assert.equal(detAfter.SalCapRosterSize, detBefore.SalCapRosterSize - 1, 'SalCapRosterSize drops by 1 (Signed only)');
      assert.equal(detAfter.SalCapNextYearRosterSize, detBefore.SalCapNextYearRosterSize - signedNextYear, 'SalCapNextYearRosterSize');
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });
