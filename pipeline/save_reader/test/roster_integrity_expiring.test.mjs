// Stage-aware I2 Expiring checks and Expiring release on a real MUBASE copy (M-3637, M-3638).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { copyFileSync, existsSync, mkdtempSync, rmSync } from 'fs';
import { tmpdir } from 'os';
import { dirname, join } from 'path';
import { fileURLToPath } from 'url';
import Franchise from 'madden-franchise';
import { packedRefs, playerRowsByPgid } from '../lib.mjs';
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

test('I2 allows Expiring on Roster in OffSeason stages 1-2, flags in-season and stage 3 (MUBASE copy)',
  { skip: skipMubase, timeout: 300_000 }, async () => {
    const dir = mkdtempSync(join(tmpdir(), 'mu-expiring-i2-'));
    try {
      const snap = await readSave(mubasePath);
      const det = snap.teams.find(t => t.short_name === 'DET');
      const target = snap.players.find(p => p.team_index === det.team_index && p.status === 'Signed' && !p.injury?.injured_reserve);
      assert.ok(target, 'DET signed non-IR player exists');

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

      // 2. OffSeason stage 1 (OFFSEASON_START / STAFF): Expiring on Roster is valid (I1-I5 = 0).
      const off1Path = await openMutatedMubase(dir, 'OFFSEASON-1', async (_f, tables) => {
        const si = (await tables.byName('SeasonInfo')).records.find(r => !r.isEmpty);
        si.CurrentStage = 'OffSeason';
        si.CurrentOffseasonStage = 1;
        const pt = await tables.byName('Player');
        const rows = playerRowsByPgid(pt).get(target.pgid);
        pt.records[rows[0]].ContractStatus = 'Expiring';
      });
      const f2 = await Franchise.create(off1Path, { autoParse: true, saveOnChange: false });
      const ri2 = await checkRosterIntegrity(f2);
      assert.equal(ri2.ok, true, `expected 0 violations in OffSeason stage 1: ${JSON.stringify(ri2.violations)}`);

      // 3. Releasing an Expiring player in OffSeason stage 1 keeps I1-I5 = 0.
      const relOut = join(dir, 'OFFSEASON-1-REL');
      await writeSave(off1Path, { release: [target.pgid] }, relOut);
      const sRel = await readSave(relOut);
      assert.equal(sRel.roster_integrity.ok, true, `release Expiring integrity: ${JSON.stringify(sRel.roster_integrity.violations)}`);

      // 4. OffSeason stage 3 (FA): Expiring on Roster must flag I2.
      const off3Path = await openMutatedMubase(dir, 'OFFSEASON-3', async (_f, tables) => {
        const si = (await tables.byName('SeasonInfo')).records.find(r => !r.isEmpty);
        si.CurrentStage = 'OffSeason';
        si.CurrentOffseasonStage = 3;
        const pt = await tables.byName('Player');
        const rows = playerRowsByPgid(pt).get(target.pgid);
        pt.records[rows[0]].ContractStatus = 'Expiring';
      });
      const f4 = await Franchise.create(off3Path, { autoParse: true, saveOnChange: false });
      const ri4 = await checkRosterIntegrity(f4);
      assert.equal(ri4.counts.I2, 1, `expected 1 I2 violation in OffSeason stage 3, got ${JSON.stringify(ri4.counts)}`);
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });
