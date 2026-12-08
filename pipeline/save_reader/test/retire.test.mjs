// Unit and save round-trip tests for retire.mjs and save_writer.mjs's "retire" block.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { copyFileSync, existsSync, mkdtempSync, rmSync } from 'fs';
import { tmpdir } from 'os';
import { dirname, join } from 'path';
import { fileURLToPath } from 'url';
import Franchise from 'madden-franchise';
import { decodeRef, NO_REF, playerRowsByPgid } from '../lib.mjs';
import { readSave } from '../pc_save_reader.mjs';
import { applyRetire, planRetire, verifyRetire } from '../retire.mjs';
import { checkRosterIntegrity } from '../roster_integrity.mjs';
import { moveConflicts, writeSave } from '../save_writer.mjs';
import { moveTables } from '../sign.mjs';

const repoRoot = join(dirname(fileURLToPath(import.meta.url)), '..', '..', '..');
const savePath = process.env.MU_SAMPLE_SAVE || join(repoRoot, 'CAREER-GIANTS-AUTOSAVE');
const skip = existsSync(savePath) ? false : `no sample save at ${savePath}`;

async function inspectSave(path) {
  const dir = mkdtempSync(join(tmpdir(), 'mu-retire-inspect-'));
  try {
    copyFileSync(path, join(dir, 'save'));
    const f = await Franchise.create(join(dir, 'save'), { autoParse: true, saveOnChange: false });
    const tables = moveTables(f);
    const players = await tables.byName('Player');
    const rowRefs = async bits => {
      const r = decodeRef(bits);
      if (!r) return [];
      const t = await tables.byId(r.table);
      const rec = t.records[r.row];
      return rec ? Object.keys(rec.fields).map(k => decodeRef(rec[k])).filter(Boolean).map(x => x.row) : [];
    };
    const teams = {};
    for (const t of (await tables.byName('Team')).records.filter(r => !r.isEmpty && r.TeamIndex < 32)) {
      const dcRef = decodeRef(t.DepthChart);
      const dc = dcRef ? (await tables.byId(dcRef.table)).records[dcRef.row] : null;
      const depth = [];
      if (dc) {
        for (const pos of Object.keys(dc.fields)) {
          if (pos !== 'LockedEntries') depth.push(...await rowRefs(dc[pos]));
        }
      }
      teams[t.ShortName] = {
        teamIndex: t.TeamIndex,
        roster: await rowRefs(t.Roster),
        ps: await rowRefs(t.PracticeSquad),
        depth,
        active: t.ActiveRosterSize,
        salCap: t.SalCapRosterSize,
        salCapNextYear: t.SalCapNextYearRosterSize,
      };
    }
    const league = await tables.byName('League');
    const freeAgents = await rowRefs(league.records[0].FreeAgents);
    const pgidOf = row => players.records[row].PresentationId;
    const byPgid = playerRowsByPgid(players);
    const rawPlayer = pgid => {
      const rows = byPgid.get(pgid) ?? [];
      return rows.length === 1 ? players.records[rows[0]] : null;
    };
    return { teams, freeAgents, pgidOf, rawPlayer };
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

test('moveConflicts rejects retire overlaps with other moves and conflicting players edits', () => {
  const current = new Map([[100, 3]]);
  const contract = { Length: 1, SalaryYear0: 70 };
  assert.deepEqual(moveConflicts({ retire: [100] }, current), []);
  assert.deepEqual(moveConflicts({ retire: [100], release: [100] }, current),
    ['pgid 100: in more than one move (release, retire)']);
  assert.deepEqual(moveConflicts({ retire: [100], sign: [{ pgid: 100, team_index: 4, list: 'Roster', contract }] }, current),
    ['pgid 100: in more than one move (retire, sign)']);
  assert.deepEqual(moveConflicts({ retire: [100], trade: [{ from_team_index: 3, to_team_index: 4, pgids: [100] }] }, current),
    ['pgid 100: in more than one move (retire, trade)']);
  assert.deepEqual(moveConflicts({ retire: [100], lists: [{ pgid: 100, team_index: 3, list: 'PracticeSquad' }] }, current),
    ['pgid 100: in more than one move (retire, list)']);
  assert.deepEqual(moveConflicts({ retire: [100], release: [100], sign: [{ pgid: 100, team_index: 4, list: 'Roster', contract, switch: true }] }, current),
    ['pgid 100: in more than one move (release, retire, sign)']);

  for (const [field, val] of [
    ['TeamIndex', 32],
    ['ContractStatus', 'Retired'],
    ['Contract', NO_REF],
    ['PrevTeamIndex', 3],
    ['PLYR_ISCAPTAIN', true],
    ['IsInjuredReserve', true],
    ['TradeStatus', 'None'],
    ['WeeksWithTeam', 0],
  ]) {
    assert.match(
      moveConflicts({ retire: [100], players: [{ pgid: 100, set: { [field]: val } }] }, current).join('\n'),
      new RegExp(`pgid 100: a players edit sets ${field}, which the retire move sets`),
    );
  }

  assert.match(
    moveConflicts({ retire: [100], players: [{ pgid: 100, contract: { Length: 2 } }] }, current).join('\n'),
    /players contract edit conflicts with retire/,
  );

  // Non-conflicting player field edits alongside retire are allowed.
  assert.deepEqual(
    moveConflicts({ retire: [100], players: [{ pgid: 100, set: { SpeedRating: 85, FirstName: 'Old' } }] }, current),
    [],
  );

  // Non-array retire block is refused.
  assert.deepEqual(moveConflicts({ retire: 'bad' }, current), ['retire: must be an array of pgids']);
});

test('retire cleans up FreeAgent, Signed (incl. IR and depth chart), and PracticeSquad players', { skip, timeout: 600_000 }, async () => {
  const dir = mkdtempSync(join(tmpdir(), 'mu-retire-test-'));
  try {
    const a = await readSave(savePath);
    const x = await inspectSave(savePath);

    const fa = a.players.find(p => p.status === 'FreeAgent' && x.freeAgents.some(r => x.pgidOf(r) === p.pgid));
    const dart = a.players.find(p => p.team_index === 15 && p.last_name === 'Dart'); // NYG starting QB on DepthChart
    const irSigned = a.players.find(p => p.status === 'Signed' && p.team_index < 32 && p.injury?.injured_reserve && p.pgid !== dart.pgid);
    const ps = a.players.find(p => p.status === 'PracticeSquad' && p.team_index === 15);
    assert.ok(fa && dart && ps, 'sample save has FreeAgent, Signed starter, and PracticeSquad');

    const targets = [fa, dart, ...(irSigned ? [irSigned] : []), ps];
    const pgids = targets.map(p => p.pgid);
    const prevTeamsBefore = new Map(targets.map(p => [p.pgid, x.rawPlayer(p.pgid).PrevTeamIndex]));

    const out = join(dir, 'CAREER-RETIRED');
    const report = await writeSave(savePath, { retire: pgids }, out);
    assert.equal(report.verified, true);
    assert.equal(report.retire.retired, pgids.length);
    assert.equal(report.retire.free_agent, 1);
    assert.equal(report.retire.signed, irSigned ? 2 : 1);
    assert.equal(report.retire.practice_squad, 1);
    assert.equal(report.retire.expiring, 0);
    assert.equal(report.retire.free_agents_removed, 2, 'FreeAgent + PracticeSquad removed from League.FreeAgents');
    assert.equal(report.retire.contracts_left_unreferenced, irSigned ? 2 : 1);
    assert.ok(report.retire.depth_entries_removed >= 1, 'NYG starter removed from depth chart');

    const y = await inspectSave(out);
    const gone = new Set(pgids);

    // Absent from League.FreeAgents, preserving order of remaining free agents.
    for (const g of pgids) assert.equal(y.freeAgents.filter(r => y.pgidOf(r) === g).length, 0);
    assert.deepEqual(
      y.freeAgents.map(r => y.pgidOf(r)),
      x.freeAgents.map(r => x.pgidOf(r)).filter(g => !gone.has(g)),
    );

    // Absent from every team's Roster, PracticeSquad, DepthChart, and counts updated accurately.
    for (const [name, t] of Object.entries(y.teams)) {
      for (const row of [...t.roster, ...t.ps, ...t.depth]) {
        assert.ok(!gone.has(y.pgidOf(row)), `${name} still lists a retired player`);
      }
      const was = x.teams[name];
      const cutRosterRows = was.roster.filter(r => gone.has(x.pgidOf(r)));
      const cutNonIr = cutRosterRows.filter(r => !x.rawPlayer(x.pgidOf(r)).IsInjuredReserve).length;
      const cutNextYr = cutRosterRows.filter(r => {
        const tp = targets.find(p => p.pgid === x.pgidOf(r));
        return tp?.contract && (tp.contract.length - tp.contract.current_year > 1);
      }).length;
      assert.deepEqual(t.roster.map(r => y.pgidOf(r)), was.roster.map(r => x.pgidOf(r)).filter(g => !gone.has(g)));
      assert.deepEqual(t.ps.map(r => y.pgidOf(r)), was.ps.map(r => x.pgidOf(r)).filter(g => !gone.has(g)));
      assert.equal(t.active, was.active - cutNonIr);
      assert.equal(t.salCap, was.salCap - cutRosterRows.length);
      assert.equal(t.salCapNextYear, was.salCapNextYear - cutNextYr);
    }

    // Player fields and readSave snapshot verification.
    for (const p of targets) {
      const raw = y.rawPlayer(p.pgid);
      assert.equal(raw.ContractStatus, 'Retired');
      assert.equal(raw.TeamIndex, 32);
      assert.equal(raw.Contract, NO_REF);
      assert.equal(raw.PLYR_ISCAPTAIN, false);
      assert.equal(raw.IsInjuredReserve, false);
      assert.equal(raw.TradeStatus, 'None');
      assert.equal(raw.WeeksWithTeam, 0);
      if (p.status === 'FreeAgent') {
        assert.equal(raw.PrevTeamIndex, prevTeamsBefore.get(p.pgid));
      } else {
        assert.equal(raw.PrevTeamIndex, p.team_index);
      }
    }

    const b = await readSave(out);
    assert.equal(b.roster_integrity.ok, true, `integrity: ${JSON.stringify(b.roster_integrity.violations)}`);
    assert.deepEqual(b.games, a.games);
    assert.deepEqual(b.season, a.season);
    const beforeMap = new Map(a.players.map(p => [p.pgid, p]));
    for (const p of b.players) {
      if (!gone.has(p.pgid)) assert.deepEqual(p, beforeMap.get(p.pgid));
    }

    // A write without a "retire" block produces report.retire === null.
    const outNoRetire = join(dir, 'CAREER-NORETIRE');
    const noRetireReport = await writeSave(savePath, { players: [{ pgid: fa.pgid, set: { AwarenessRating: 70 } }] }, outNoRetire);
    assert.equal(noRetireReport.retire, null);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('retire cleans up Expiring player in OffSeason without decrementing SalCapRosterSize', { skip, timeout: 300_000 }, async () => {
  const dir = mkdtempSync(join(tmpdir(), 'mu-retire-expiring-'));
  try {
    const snap = await readSave(savePath);
    const nyg = snap.teams.find(t => t.short_name === 'NYG');
    const candidate = snap.players.find(p => p.team_index === nyg.team_index && p.status === 'Signed' && !p.injury?.injured_reserve);
    assert.ok(candidate);

    const offSave = join(dir, 'OFFSEASON-W0');
    copyFileSync(savePath, offSave);
    {
      const f = await Franchise.create(offSave, { autoParse: true, saveOnChange: false });
      const tables = moveTables(f);
      const si = (await tables.byName('SeasonInfo')).records.find(r => !r.isEmpty);
      si.CurrentStage = 'OffSeason';
      si.CurrentWeek = 0;
      si.CurrentOffseasonStage = 1;
      const pt = await tables.byName('Player');
      const row = playerRowsByPgid(pt).get(candidate.pgid)[0];
      const pRec = pt.records[row];
      pRec.ContractStatus = 'Expiring';
      const cref = decodeRef(pRec.Contract);
      if (cref) {
        const cr = (await tables.byId(cref.table)).records[cref.row];
        cr.CurrentYear = cr.Length;
      }
      await f.save(offSave);
    }

    const before = await inspectSave(offSave);
    const out = join(dir, 'OFFSEASON-RETIRED');
    const report = await writeSave(offSave, { retire: [candidate.pgid] }, out);
    assert.equal(report.verified, true);
    assert.equal(report.retire.expiring, 1);

    const after = await inspectSave(out);
    const raw = after.rawPlayer(candidate.pgid);
    assert.equal(raw.ContractStatus, 'Retired');
    assert.equal(raw.TeamIndex, 32);
    assert.equal(raw.Contract, NO_REF);
    assert.equal(raw.PrevTeamIndex, nyg.team_index);
    assert.equal(after.teams.NYG.active, before.teams.NYG.active - 1);
    assert.equal(after.teams.NYG.salCap, before.teams.NYG.salCap, 'Expiring does not change SalCapRosterSize');
    assert.equal(after.teams.NYG.salCapNextYear, before.teams.NYG.salCapNextYear);
    assert.ok(!after.teams.NYG.roster.some(r => after.pgidOf(r) === candidate.pgid));

    const postSnap = await readSave(out);
    assert.equal(postSnap.roster_integrity.ok, true, `integrity: ${JSON.stringify(postSnap.roster_integrity.violations)}`);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('verifyRetire detects stale fields and lingering list membership', { skip, timeout: 300_000 }, async () => {
  const dir = mkdtempSync(join(tmpdir(), 'mu-retire-verify-'));
  try {
    const snap = await readSave(savePath);
    const fa = snap.players.find(p => p.status === 'FreeAgent');
    const signed = snap.players.find(p => p.status === 'Signed' && p.team_index < 32);
    assert.ok(fa && signed);

    const copy = join(dir, 'copy.save');
    copyFileSync(savePath, copy);
    const f = await Franchise.create(copy, { autoParse: true, saveOnChange: false });
    const { plan, errors } = await planRetire(f, [fa.pgid, signed.pgid]);
    assert.deepEqual(errors, []);

    // Before applyRetire, verifyRetire against the unmodified save must report mismatches + list presence.
    const bad = await verifyRetire(f, plan);
    assert.ok(bad.length > 0, 'verifyRetire flags un-retired players');
    assert.ok(bad.some(m => m.includes('ContractStatus')), 'flags ContractStatus mismatch');
    assert.ok(bad.some(m => m.includes('League.FreeAgents')), 'flags presence in League.FreeAgents');
    assert.ok(bad.some(m => m.includes('Roster')), 'flags presence in team Roster');

    // After applyRetire + save + reopen, verifyRetire returns zero errors.
    applyRetire(plan);
    await f.save(copy);
    const reopened = await Franchise.create(copy, { autoParse: true, saveOnChange: false });
    assert.deepEqual(await verifyRetire(reopened, plan), []);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('retire refuses Draft, already-Retired, duplicates, unknown pgids, and move/players conflicts without writing', { skip, timeout: 300_000 }, async () => {
  const dir = mkdtempSync(join(tmpdir(), 'mu-retire-bad-'));
  try {
    const a = await readSave(savePath);
    const signed = a.players.find(p => p.status === 'Signed' && p.team_index < 32).pgid;
    const fa = a.players.find(p => p.status === 'FreeAgent').pgid;
    const draft = a.players.find(p => p.status === 'Draft').pgid;
    const retired = a.players.find(p => p.status === 'Retired').pgid;
    const ps = a.players.find(p => p.status === 'PracticeSquad' && p.team_index < 32).pgid;
    const out = join(dir, 'CAREER-BAD');

    await assert.rejects(writeSave(savePath, { retire: [draft] }, out), /Draft prospect cannot retire/);
    await assert.rejects(writeSave(savePath, { retire: [retired] }, out), /already Retired/);
    await assert.rejects(writeSave(savePath, { retire: [999999999] }, out), /0 players/);
    await assert.rejects(writeSave(savePath, { retire: [fa, fa] }, out), /listed twice/);
    await assert.rejects(writeSave(savePath, { retire: [signed, draft] }, out), /Draft prospect cannot retire/);
    await assert.rejects(writeSave(savePath, { retire: [signed], release: [signed] }, out), /in more than one move/);
    await assert.rejects(
      writeSave(savePath, { retire: [fa], sign: [{ pgid: fa, team_index: 3, list: 'PracticeSquad' }] }, out),
      /in more than one move/,
    );
    await assert.rejects(
      writeSave(savePath, { retire: [ps], lists: [{ pgid: ps, team_index: 3, list: 'Roster' }] }, out),
      /in more than one move/,
    );
    await assert.rejects(
      writeSave(savePath, { retire: [signed], players: [{ pgid: signed, set: { TeamIndex: 32 } }] }, out),
      /which the retire move sets/,
    );
    await assert.rejects(
      writeSave(savePath, { retire: [signed], players: [{ pgid: signed, set: { WeeksWithTeam: 1 } }] }, out),
      /which the retire move sets/,
    );
    assert.equal(existsSync(out), false);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('retire composes with non-conflicting players edit and release/sign on the same team', { skip, timeout: 300_000 }, async () => {
  const dir = mkdtempSync(join(tmpdir(), 'mu-retire-compose-'));
  try {
    const a = await readSave(savePath);
    const nygSigned = a.players.filter(p => p.team_index === 15 && p.status === 'Signed' && !p.injury?.injured_reserve);
    const fas = a.players.filter(p => p.status === 'FreeAgent');
    assert.ok(nygSigned.length >= 2 && fas.length >= 1);
    const toRetire = nygSigned[0];
    const toRelease = nygSigned[1];
    const toSign = fas[0];

    const out = join(dir, 'CAREER-COMPOSED');
    const report = await writeSave(savePath, {
      players: [{ pgid: toRetire.pgid, set: { SpeedRating: 88 } }],
      retire: [toRetire.pgid],
      release: [toRelease.pgid],
      sign: [{ pgid: toSign.pgid, team_index: 15, list: 'Roster', contract: { Length: 2, SalaryYear0: 90, SalaryYear1: 95 } }],
    }, out);

    assert.equal(report.verified, true);
    assert.equal(report.retire.retired, 1);
    assert.equal(report.release.released, 1);
    assert.equal(report.sign.signed, 1);

    // F10: retire's unreferenced contract row is reusable by sign when no spare/empty rows are needed.
    const outReuse = join(dir, 'CAREER-RETIRE-SIGN-ONLY');
    const reuseReport = await writeSave(savePath, {
      retire: [toRetire.pgid],
      sign: [{ pgid: toSign.pgid, team_index: 15, list: 'Roster', contract: { Length: 2, SalaryYear0: 90, SalaryYear1: 95 } }],
    }, outReuse);
    assert.equal(reuseReport.verified, true);
    assert.equal(reuseReport.retire.contracts_left_unreferenced, 1);
    assert.equal(reuseReport.sign.signed, 1);

    const b = await readSave(out);
    assert.equal(b.roster_integrity.ok, true, `integrity: ${JSON.stringify(b.roster_integrity.violations)}`);
    const retiredPlayer = b.players.find(p => p.pgid === toRetire.pgid);
    assert.equal(retiredPlayer.status, 'Retired');
    assert.equal(retiredPlayer.team_index, 32);
    assert.equal(retiredPlayer.ratings.Speed, 88);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('retire resolves 1 live + 1 Retired sharing a pgid to the live row while still refusing 0 live + 1 Retired and 2 live',
  { skip, timeout: 300_000 }, async () => {
    const dir = mkdtempSync(join(tmpdir(), 'mu-retire-recycled-'));
    try {
      const a = await readSave(savePath);
      const signed = a.players.find(p => p.status === 'Signed' && p.team_index < 32);
      const draft = a.players.find(p => p.status === 'Draft');
      const retired = a.players.find(p => p.status === 'Retired');
      assert.ok(signed && draft && retired);

      // Copy save and collide the Retired row's pgid with `signed` (1 live Signed + 1 Retired).
      const dupSigned = join(dir, 'dup-signed.save');
      copyFileSync(savePath, dupSigned);
      {
        const f = await Franchise.create(dupSigned, { autoParse: true, saveOnChange: false });
        const pt = await moveTables(f).byName('Player');
        pt.records[retired.row].PresentationId = signed.pgid;
        await f.save(dupSigned);
      }
      const out = join(dir, 'CAREER-RETIRED-DUP');
      const report = await writeSave(dupSigned, { retire: [signed.pgid] }, out);
      assert.equal(report.verified, true);
      assert.equal(report.retire.retired, 1);
      const fAfter = await Franchise.create(out, { autoParse: true, saveOnChange: false });
      const ptAfter = await moveTables(fAfter).byName('Player');
      assert.equal(ptAfter.records[signed.row].ContractStatus, 'Retired');
      assert.equal(ptAfter.records[retired.row].ContractStatus, 'Retired');

      // 1 Draft + 1 Retired sharing a pgid resolves to Draft and refuses Draft retirement.
      const dupDraft = join(dir, 'dup-draft.save');
      copyFileSync(savePath, dupDraft);
      {
        const f = await Franchise.create(dupDraft, { autoParse: true, saveOnChange: false });
        const pt = await moveTables(f).byName('Player');
        pt.records[retired.row].PresentationId = draft.pgid;
        await f.save(dupDraft);
      }
      await assert.rejects(writeSave(dupDraft, { retire: [draft.pgid] }, join(dir, 'CAREER-BAD-DRAFT')),
        /Draft prospect cannot retire/);

      // 2 live + 1 Retired still refuses with "2 players".
      const dupTwoLive = join(dir, 'dup-two-live.save');
      copyFileSync(dupSigned, dupTwoLive);
      {
        const f = await Franchise.create(dupTwoLive, { autoParse: true, saveOnChange: false });
        const pt = await moveTables(f).byName('Player');
        const other = a.players.find(p => p.status === 'FreeAgent' && p.pgid !== signed.pgid);
        pt.records[other.row].PresentationId = signed.pgid;
        await f.save(dupTwoLive);
      }
      await assert.rejects(writeSave(dupTwoLive, { retire: [signed.pgid] }, join(dir, 'CAREER-BAD-TWOLIVE')),
        new RegExp(`pgid ${signed.pgid}: 2 players`));
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });
