// The save writer's "userTeam" block (staff.mjs planUserTeam / applyUserTeam / verifyUserTeam): re-point a franchise's
// user team without moving a coach. Two halves:
//   * in-memory synthetic franchises for the resolutions, the refusals and the read-back;
//   * a copy of a CAREER-TUNE-* clone (CAREER-TUNE-BUF26 by default, MU_TUNE_SAVE overrides) for the real write, its
//     four links read back, the byte-identical no-op re-run, the byte-identical coaches and the write path's own
//     verifySetup gate (a clone whose wiring is already broken is refused and its output removed). No real save or DB is
//     written: the source is only read, every write lands on a temp copy under the OS temp dir.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'crypto';
import { execFileSync } from 'child_process';
import { copyFileSync, existsSync, mkdtempSync, readFileSync, rmSync } from 'fs';
import { tmpdir } from 'os';
import { dirname, join } from 'path';
import { fileURLToPath } from 'url';
import Franchise from 'madden-franchise';
import { decodeRef, encodeRef, fieldMeta, NO_REF } from '../lib.mjs';
import { applyUserTeam, planUserTeam, userTeamSummary, verifyUserTeam } from '../staff.mjs';
import { userTeamGuards, writeSave } from '../save_writer.mjs';

const COACH = 4168, TEAM = 5934, FRANCHISE_USER = 4311;
const enumField = names => ({ offset: { type: 'int', enum: { members: names.map((name, i) => ({ name, _value: i })) } } });
const intField = (min = 0, max = 1_000_000) => ({ offset: { type: 'int', minValue: min, maxValue: max, length: 19 } });
const boolField = () => ({ offset: { type: 'bool' } });
const strField = (maxLength = 64) => ({ offset: { type: 'string', maxLength } });
const refField = () => ({ offset: { type: 'ref', isReference: true } });

const COACH_DESCRIPTORS = {
  FirstName: strField(), LastName: strField(), PresentationId: intField(0, 1_000_000), TeamIndex: intField(0, 40),
  IsUserControlled: boolField(), Position: enumField(['HeadCoach', 'OffensiveCoordinator', 'DefensiveCoordinator']),
};
const TEAM_DESCRIPTORS = {
  TeamIndex: intField(0, 40), ShortName: strField(16), HeadCoach: refField(), UserCharacter: refField(),
};
const USER_DESCRIPTORS = {
  Team: refField(), UserEntity: refField(), UserIdUpper: intField(0, 2 ** 31),
  AdminLevel: enumField(['Owner', 'None', 'Commissioner', 'Coach']),
};

function record(descriptors, values = {}, isEmpty = false) {
  const target = { isEmpty, fields: descriptors };
  for (const [k, v] of Object.entries(values)) target[k] = v;
  target.getFieldByKey = key => descriptors[key];
  return new Proxy(target, {
    set(obj, key, value) {
      obj[key] = value;
      if (typeof key === 'string' && descriptors[key]) obj.isEmpty = false;
      return true;
    },
  });
}
const table = (id, name, descriptors, records) =>
  ({ header: { tableId: id }, name, records, readRecords: async () => {} });

// A four-team league: team 0 the owner's team (row 0's coach), teams 1-3 with their own user rows like a Mu clone.
// `targetRow` moves the target team's head coach for the missing-coach case.
function fixture({ ownerRows = [0], targetHc = true, extraUserAtTarget = false, ownerTeam = 0 } = {}) {
  const coachRows = [
    { FirstName: 'Dave', LastName: 'Canales', PresentationId: 100, TeamIndex: 0 },
    { FirstName: 'Raheem', LastName: 'Morris', PresentationId: 110, TeamIndex: 1 },
    { FirstName: 'Ben', LastName: 'Johnson', PresentationId: 120, TeamIndex: 2 },
    { FirstName: 'Joe', LastName: 'Brady', PresentationId: 130, TeamIndex: 3 },
    { FirstName: 'Fired', LastName: 'Coach', PresentationId: 140, TeamIndex: 32 },
  ];
  const coachTable = table(COACH, 'Coach', COACH_DESCRIPTORS, coachRows.map((c, i) => record(COACH_DESCRIPTORS, {
    ...c, Position: 'HeadCoach', IsUserControlled: true,
  }, false)));
  const teamTable = table(TEAM, 'Team', TEAM_DESCRIPTORS, [
    record(TEAM_DESCRIPTORS, { TeamIndex: 0, ShortName: 'Panthers', HeadCoach: encodeRef(COACH, 0),
      UserCharacter: encodeRef(COACH, 0) }),
    record(TEAM_DESCRIPTORS, { TeamIndex: 1, ShortName: 'Falcons', HeadCoach: encodeRef(COACH, 1),
      UserCharacter: encodeRef(COACH, 1) }),
    record(TEAM_DESCRIPTORS, { TeamIndex: 2, ShortName: 'Bears', HeadCoach: encodeRef(COACH, 2),
      UserCharacter: encodeRef(COACH, 2) }),
    record(TEAM_DESCRIPTORS, { TeamIndex: 3, ShortName: 'Bills', HeadCoach: targetHc ? encodeRef(COACH, 3) : NO_REF,
      UserCharacter: targetHc ? encodeRef(COACH, 3) : NO_REF }),
  ]);
  const users = [
    record(USER_DESCRIPTORS, { Team: encodeRef(TEAM, 0), UserEntity: encodeRef(COACH, 0), UserIdUpper: 2147483648 }),
    record(USER_DESCRIPTORS, { Team: encodeRef(TEAM, 1), UserEntity: encodeRef(COACH, 1), UserIdUpper: 2164260864 }),
    record(USER_DESCRIPTORS, { Team: encodeRef(TEAM, 2), UserEntity: encodeRef(COACH, 2), UserIdUpper: 2181038080 }),
    record(USER_DESCRIPTORS, { Team: encodeRef(TEAM, 3), UserEntity: encodeRef(COACH, 3), UserIdUpper: 2197815296 }),
  ];
  if (extraUserAtTarget) {
    users.push(record(USER_DESCRIPTORS, { Team: encodeRef(TEAM, 3), UserEntity: encodeRef(COACH, 3), UserIdUpper: 2214592512 }));
  }
  // The Owner marker: on the named rows, plus `ownerTeam`'s row when it is not row 0 (a moved owner).
  for (const row of ownerRows) users[row].AdminLevel = 'Owner';
  const userTable = table(FRANCHISE_USER, 'FranchiseUser', USER_DESCRIPTORS, users);
  const tables = [coachTable, teamTable, userTable];
  const franchise = {
    getTableById: id => tables.find(t => t.header.tableId === id) ?? null,
    getAllTablesByName: name => tables.filter(t => t.name === name),
  };
  void ownerTeam;
  return { franchise, coach: coachTable, team: teamTable, users: userTable };
}

// Every field of every record, as a JSON string (the "byte-identical coaches" snapshot).
const snapshot = t => JSON.stringify(t.records.map(r => [r.isEmpty,
  ...Object.keys(r.fields).map(k => { try { return r[k]; } catch { return null; } })]));

const coachSnapshot = f => f.coach.records.map(r => [r.isEmpty, r.PresentationId, r.TeamIndex, r.Position,
  r.FirstName, r.LastName, r.IsUserControlled]);

test('a Mu-clone re-point moves only the Owner marker and leaves both teams whole', async () => {
  const f = fixture();
  const before = coachSnapshot(f);
  const result = await planUserTeam(f.franchise, { team_index: 3 });
  assert.deepEqual(result.errors, []);
  assert.equal(result.plan.changes.length, 2, 'the Owner marker leaves the old row and arrives on the target row');
  await applyUserTeam(result.plan);
  assert.deepEqual(await verifyUserTeam(f.franchise, result.plan), []);

  const billRef = { table: COACH, row: 3 };
  // The target's four links.
  assert.deepEqual(decodeRef(f.team.records[3].UserCharacter), billRef);
  const targetUser = f.users.records[3];
  assert.deepEqual(decodeRef(targetUser.UserEntity), billRef);
  assert.deepEqual(decodeRef(targetUser.Team), { table: TEAM, row: 3 });
  assert.equal(targetUser.AdminLevel, 'Owner');
  assert.equal(f.coach.records[3].IsUserControlled, true);
  // The old team keeps its own user row and its own four links (M-1947 HIGH-1: clearing them left
  // "32 users on 31 of 32 teams"); only the marker moves.
  assert.deepEqual(decodeRef(f.team.records[0].UserCharacter), { table: COACH, row: 0 });
  assert.equal(f.coach.records[0].IsUserControlled, true, 'the old head coach is still a team user, so still controlled');
  const oldUser = f.users.records[0];
  assert.deepEqual(decodeRef(oldUser.Team), { table: TEAM, row: 0 }, 'the old row keeps its team');
  assert.deepEqual(decodeRef(oldUser.UserEntity), { table: COACH, row: 0 }, 'and its coach');
  assert.equal(oldUser.AdminLevel, 'None');
  // No coach moved or changed: the target coach was already user-controlled on a Mu clone.
  assert.deepEqual(coachSnapshot(f), before);
  // The report names all four links, the two teams, the new head coach and what was cleared.
  const summary = userTeamSummary(result.plan);
  assert.deepEqual(Object.keys(summary.links).sort(), ['Coach.IsUserControlled', 'FranchiseUser.Team',
    'FranchiseUser.UserEntity', 'Team.UserCharacter'].sort());
  assert.deepEqual(summary.cleared, { 'FranchiseUser.AdminLevel': 'None' });
  assert.deepEqual([summary.from.team, summary.to.team, summary.head_coach.pgid], ['Panthers', 'Bills', 130]);
  assert.equal(summary.re_pointed, true);
  assert.equal(result.plan.leagueWide, false, 'the four-team fixture is not the 32-user clone shape');
});

test('a re-point whose target coach is not yet user-controlled flips exactly that one coach', async () => {
  const f = fixture();
  f.coach.records[3].IsUserControlled = false;
  const before = coachSnapshot(f);
  const result = await planUserTeam(f.franchise, { team_index: 3 });
  assert.deepEqual(result.errors, []);
  await applyUserTeam(result.plan);
  assert.deepEqual(await verifyUserTeam(f.franchise, result.plan), []);
  const flips = coachSnapshot(f).filter((r, i) => r[6] !== before[i][6]);
  assert.deepEqual(flips.map(r => r[1]), [130], 'only the target head coach flips, and only on IsUserControlled');
  assert.equal(f.coach.records[3].IsUserControlled, true);
  assert.equal(f.coach.records[0].IsUserControlled, true, 'the leaving team’s coach is untouched');
});

test('a target team with no head coach is refused before any write', async () => {
  const f = fixture({ targetHc: false });
  const before = `${snapshot(f.coach)}|${snapshot(f.team)}|${snapshot(f.users)}`;
  const result = await planUserTeam(f.franchise, { team_index: 3 });
  assert.match(result.errors.join('\n'), /Bills has no head coach to point the user at/);
  assert.equal(result.plan.changes.length, 0, 'nothing is planned');
  await applyUserTeam(result.plan);
  assert.equal(`${snapshot(f.coach)}|${snapshot(f.team)}|${snapshot(f.users)}`, before, 'nothing changed');
});

test('an unresolvable current user is refused', async () => {
  const none = fixture({ ownerRows: [] });
  assert.match((await planUserTeam(none.franchise, { team_index: 3 })).errors.join('\n'),
    /the current user is unresolvable: 0 FranchiseUser rows have AdminLevel Owner/);

  const two = fixture({ ownerRows: [0, 1] });
  assert.match((await planUserTeam(two.franchise, { team_index: 3 })).errors.join('\n'),
    /2 FranchiseUser rows have AdminLevel Owner/);

  const noTeam = fixture();
  noTeam.users.records[0].Team = NO_REF;
  assert.match((await planUserTeam(noTeam.franchise, { team_index: 3 })).errors.join('\n'),
    /its FranchiseUser\.Team is not a real team/);

  const wrongCoach = fixture();
  wrongCoach.users.records[0].UserEntity = encodeRef(COACH, 1);
  assert.match((await planUserTeam(wrongCoach.franchise, { team_index: 3 })).errors.join('\n'),
    /Panthers's head coach is not the user's coach/);

  const staleCharacter = fixture();
  staleCharacter.team.records[0].UserCharacter = encodeRef(COACH, 1);
  assert.match((await planUserTeam(staleCharacter.franchise, { team_index: 3 })).errors.join('\n'),
    /UserCharacter is not its head coach/);

  const noCoach = fixture();
  noCoach.users.records[0].UserEntity = NO_REF;
  assert.match((await planUserTeam(noCoach.franchise, { team_index: 3 })).errors.join('\n'),
    /its FranchiseUser\.UserEntity is not a live coach/);
});

test('a target team with two user rows, a bad team index or an unknown field is refused', async () => {
  const two = fixture({ extraUserAtTarget: true });
  assert.match((await planUserTeam(two.franchise, { team_index: 3 })).errors.join('\n'),
    /2 FranchiseUser rows point at the team/);

  const f = fixture();
  assert.match((await planUserTeam(f.franchise, { team_index: 40 })).errors.join('\n'),
    /team_index must be an integer 0-31/);
  assert.match((await planUserTeam(f.franchise, { team_index: 3, from_team_index: 0 })).errors.join('\n'),
    /unknown field from_team_index/);
  assert.match((await planUserTeam(f.franchise, 3)).errors.join('\n'), /must be an object/);
});

test('a save with one user row moves that row when the target team has none', async () => {
  // A vanilla Madden save: one live FranchiseUser row. The target team has no row of its own.
  const f = fixture();
  f.users.records = [f.users.records[0]];
  const result = await planUserTeam(f.franchise, { team_index: 3 });
  assert.deepEqual(result.errors, []);
  await applyUserTeam(result.plan);
  assert.deepEqual(await verifyUserTeam(f.franchise, result.plan), []);
  const row = f.users.records[0];
  assert.deepEqual(decodeRef(row.Team), { table: TEAM, row: 3 });
  assert.deepEqual(decodeRef(row.UserEntity), { table: COACH, row: 3 });
  assert.equal(row.AdminLevel, 'Owner', 'the moved row keeps the marker');
  assert.equal(f.team.records[0].UserCharacter, NO_REF);
  assert.equal(f.coach.records[0].IsUserControlled, false);
  assert.equal(f.coach.records[3].IsUserControlled, true);
});

test('re-running on an already re-pointed save plans nothing and writes nothing', async () => {
  const f = fixture();
  const first = await planUserTeam(f.franchise, { team_index: 3 });
  await applyUserTeam(first.plan);
  const afterFirst = `${snapshot(f.coach)}|${snapshot(f.team)}|${snapshot(f.users)}`;
  const second = await planUserTeam(f.franchise, { team_index: 3 });
  assert.deepEqual(second.errors, []);
  assert.equal(second.plan.changes.length, 0, 'no field differs');
  assert.deepEqual(await verifyUserTeam(f.franchise, second.plan), [],
    'the read-back still names all four links on a no-op');
  await applyUserTeam(second.plan);
  assert.equal(`${snapshot(f.coach)}|${snapshot(f.team)}|${snapshot(f.users)}`, afterFirst, 'no write');
  assert.equal(userTeamSummary(second.plan).re_pointed, false);
});

test('the read-back names each link that does not read back', async () => {
  const f = fixture();
  const result = await planUserTeam(f.franchise, { team_index: 3 });
  await applyUserTeam(result.plan);
  assert.deepEqual(await verifyUserTeam(f.franchise, result.plan), []);

  f.team.records[3].UserCharacter = NO_REF;
  assert.match((await verifyUserTeam(f.franchise, result.plan)).join('\n'),
    new RegExp(`Bills Team\\.UserCharacter: wrote ${encodeRef(COACH, 3)}`));
  f.team.records[3].UserCharacter = encodeRef(COACH, 3);

  f.users.records[3].Team = encodeRef(TEAM, 0);
  assert.match((await verifyUserTeam(f.franchise, result.plan)).join('\n'), /Bills FranchiseUser\.Team: wrote/);
  f.users.records[3].Team = encodeRef(TEAM, 3);

  f.coach.records[3].IsUserControlled = false;
  assert.match((await verifyUserTeam(f.franchise, result.plan)).join('\n'),
    /Bills Coach\.IsUserControlled: wrote true, read false/);

  f.users.records[0].AdminLevel = 'Owner';
  assert.match((await verifyUserTeam(f.franchise, result.plan)).join('\n'),
    /Panthers FranchiseUser\.AdminLevel: wrote None, read Owner/);
});

test('the guards refuse a non-TUNE source and a running Madden before the save is opened', () => {
  assert.deepEqual(userTeamGuards('/tmp/CAREER-TUNE-X', { confirmed: true }), []);
  const name = userTeamGuards('/tmp/saves/CAREER-MU2026', { confirmed: true });
  assert.match(name.join('\n'), /only a CAREER-TUNE-\* clone may be re-pointed, never CAREER-MU\*/);
  assert.match(userTeamGuards('/tmp/CAREER-GIANTS-AUTOSAVE', { confirmed: true }).join('\n'),
    /only a CAREER-TUNE-\* clone/);
  const running = userTeamGuards('/tmp/CAREER-TUNE-X', { confirmed: false, maddenState: () => 'running' });
  assert.match(running.join('\n'), /while Madden27\.exe may be running \(running\).*--confirm-franchise-closed/);
  const unknown = userTeamGuards('/tmp/CAREER-TUNE-X', { confirmed: false, maddenState: () => 'unknown' });
  assert.match(unknown.join('\n'), /\(unknown\)/);
  assert.deepEqual(userTeamGuards('/tmp/CAREER-TUNE-X', { confirmed: false, maddenState: () => 'not_running' }), []);
});

// ---- the real clone ----

const repoRoot = join(dirname(fileURLToPath(import.meta.url)), '..', '..', '..');
const TUNE_SAVE = process.env.MU_TUNE_SAVE
  || '/mnt/c/Users/jrere/Documents/Madden NFL 27/saves/CAREER-TUNE-BUF26';
const tuneSkip = existsSync(TUNE_SAVE) ? false : `no CAREER-TUNE-* clone at ${TUNE_SAVE} (set MU_TUNE_SAVE)`;
const sha256 = path => createHash('sha256').update(readFileSync(path)).digest('hex');

const biggest = async (franchise, name) => {
  const all = franchise.getAllTablesByName(name);
  for (const t of all) await t.readRecords();
  return all.reduce((a, b) => (!a || b.records.length > a.records.length ? b : a), null);
};

// The user wiring and the live Coach rows of a save file, opened from a temp copy.
async function wiring(path) {
  const dir = mkdtempSync(join(tmpdir(), 'mu-repoint-read-'));
  try {
    copyFileSync(path, join(dir, 'save'));
    const f = await Franchise.create(join(dir, 'save'), { autoParse: true, saveOnChange: false });
    const team = await biggest(f, 'Team');
    const coach = await biggest(f, 'Coach');
    const users = await biggest(f, 'FranchiseUser');
    const teams = team.records.map((r, row) => ({ row, r })).filter(x => !x.r.isEmpty && x.r.TeamIndex < 32)
      .map(x => ({ row: x.row, index: x.r.TeamIndex, name: x.r.ShortName,
        hc: decodeRef(x.r.HeadCoach), uc: decodeRef(x.r.UserCharacter) }));
    const live = users.records.map((r, row) => ({ row, r })).filter(x => !x.r.isEmpty).map(x => ({
      row: x.row, team: decodeRef(x.r.Team), entity: decodeRef(x.r.UserEntity), admin: x.r.AdminLevel }));
    const coaches = coach.records.map((r, row) => ({ row, pgid: r.PresentationId, teamIndex: r.TeamIndex,
      position: r.Position, controlled: r.IsUserControlled,
      fields: Object.fromEntries(Object.keys(r.fields).map(k => {
        try { return [k, r[k]]; } catch { return [k, null]; }
      })) }));
    return { teams, users: live, coaches };
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

test('a real CAREER-TUNE clone is re-pointed, read back, and a second run is byte-identical', { skip: tuneSkip,
  timeout: 300_000 }, async () => {
  const dir = mkdtempSync(join(tmpdir(), 'mu-repoint-'));
  try {
    const before = sha256(TUNE_SAVE);
    const start = await wiring(TUNE_SAVE);
    const owner = start.users.filter(u => u.admin === 'Owner');
    assert.equal(owner.length, 1, 'the clone has one Owner row');
    const fromTeam = start.teams.find(t => t.row === owner[0].team.row);
    assert.ok(fromTeam, 'the Owner row names a real team');
    // The Bills (TeamIndex 2) are Tier T's target and are not the clone's own user team.
    const to = start.teams.find(t => t.index === 2);
    assert.ok(to && to.index !== fromTeam.index, 'the clone opens on another team (the Panthers in CAREER-TUNE-BUF26)');
    assert.ok(to.hc, 'the target team has a head coach');

    const input = join(dir, 'CAREER-TUNE-REPOINT');
    copyFileSync(TUNE_SAVE, input);
    const inputHash = sha256(input);
    const out = join(dir, 'CAREER-TUNE-REPOINT-OUT');
    const report = await writeSave(input, { userTeam: { team_index: 2 } }, out, { confirmFranchiseClosed: true });
    assert.equal(report.verified, true);
    assert.equal(report.userTeam.re_pointed, true);
    assert.equal(sha256(TUNE_SAVE), before, 'the clone itself is untouched');
    assert.equal(sha256(input), inputHash, 'the input copy is untouched');
    assert.deepEqual(Object.keys(report.userTeam.links).sort(),
      ['Coach.IsUserControlled', 'FranchiseUser.Team', 'FranchiseUser.UserEntity', 'Team.UserCharacter'].sort());

    // Read the written save back independently.
    const end = await wiring(out);
    const toTeam = end.teams.find(t => t.index === 2);
    const fromTeamEnd = end.teams.find(t => t.index === fromTeam.index);
    assert.deepEqual(toTeam.uc, to.hc, 'Team.UserCharacter is the target head coach');
    const newUser = end.users.find(u => u.admin === 'Owner');
    assert.ok(newUser, 'exactly one Owner row');
    assert.deepEqual(newUser.team, { table: 5934, row: to.row }, 'the Owner row is the target team’s');
    assert.deepEqual(newUser.entity, to.hc, 'FranchiseUser.UserEntity is the target head coach');
    assert.equal(end.coaches.find(c => c.row === to.hc.row).controlled, true);
    assert.notEqual(fromTeamEnd.index, toTeam.index);
    assert.deepEqual(fromTeamEnd.uc, fromTeam.uc, 'the old team’s Team.UserCharacter is unchanged (M-1947)');

    // The leaving team keeps its own user row and its links; only the Owner marker moves (M-1947 HIGH-1).
    const oldOwner = start.users.find(u => u.admin === 'Owner');
    const oldUserEnd = end.users.find(u => u.row === oldOwner.row);
    assert.deepEqual(oldUserEnd.team, oldOwner.team, 'the old user row keeps its team');
    assert.deepEqual(oldUserEnd.entity, oldOwner.entity, 'and its coach');
    assert.equal(oldUserEnd.admin, 'None', 'the Owner marker is what leaves it');
    const oldCoachEnd = end.coaches.find(c => c.row === owner[0].entity.row);
    assert.equal(oldCoachEnd.controlled, true, 'the old head coach is still that team’s user, so still controlled');
    assert.equal(oldCoachEnd.teamIndex, start.coaches.find(c => c.row === owner[0].entity.row).teamIndex,
      'and he did not move');

    // Every Coach row and every Team row is byte-identical: on this clone the re-point writes the two markers only,
    // because league_setup.mjs already gave all 32 teams the four links (32 coaches are IsUserControlled = true).
    const startByRow = new Map(start.coaches.map(c => [c.row, c]));
    for (const c of end.coaches) {
      const a = startByRow.get(c.row);
      assert.ok(a, `coach row ${c.row} exists in both`);
      assert.deepEqual(c.fields, a.fields, `coach row ${c.row} is byte-identical`);
    }
    const flips = end.coaches.filter((c, i) => c.controlled !== start.coaches[i].controlled);
    assert.deepEqual(flips.map(c => c.row), [], 'measured: no IsUserControlled flip is needed on this clone');
    assert.deepEqual(end.teams.map(t => [t.uc, t.hc]), start.teams.map(t => [t.uc, t.hc]),
      'no Team row link changed');

    // All 32 users are still on 32 distinct teams, and save_wiring.mjs (league_setup.mjs verifySetup) is clean.
    const liveUsers = end.users.filter(u => u.team);
    assert.equal(liveUsers.length, 32, '32 users');
    const userTeams = new Set(liveUsers.map(u => u.team.row));
    assert.equal(userTeams.size, 32, 'on 32 teams');
    const wired = JSON.parse(execFileSync(process.execPath, [join(repoRoot, 'tools/offseason_check/save_wiring.mjs'),
      out], { encoding: 'utf8' }).trim().split('\n').at(-1));
    assert.deepEqual(wired.problems, [], 'save_wiring.mjs reports no problems');
    assert.equal(wired.users, 32);
    // The known-bad output of the old branch is never produced again.
    assert.notEqual(createHash('md5').update(readFileSync(out)).digest('hex'), '66ebcfb409e1e39e93c40669c4fd0110');

    // Re-running on the written save writes nothing: the second output is byte-identical to the first.
    const again = join(dir, 'CAREER-TUNE-REPOINT-AGAIN');
    const second = await writeSave(out, { userTeam: { team_index: 2 } }, again, { confirmFranchiseClosed: true });
    assert.equal(second.verified, true);
    assert.equal(second.userTeam.re_pointed, false);
    assert.equal(second.userTeam.fields_changed, 0);
    assert.equal(second.userTeam.unchanged, true);
    assert.deepEqual(Object.keys(second.userTeam.links).sort(), Object.keys(report.userTeam.links).sort(),
      'the no-op still names all four links');
    assert.equal(sha256(again), sha256(out), 'no-op re-run: byte-identical output');

    // The write path's own wiring gate: a clone whose wiring is already broken is refused and its output removed,
    // on the re-point path and on the no-op path alike (the known-bad BUF27 was a no-op re-point).
    const broken = join(dir, 'CAREER-TUNE-BROKEN');
    const spare = start.teams.find(t => t.index !== 2 && t.index !== fromTeam.index);
    await (async () => {
      copyFileSync(TUNE_SAVE, broken);
      const f = await Franchise.create(broken, { autoParse: true, saveOnChange: false });
      const team = await biggest(f, 'Team');
      const row = team.records.find(r => !r.isEmpty && r.TeamIndex === spare.index);
      row.UserCharacter = NO_REF;
      const staged = join(dir, 'broken-staged');
      await f.save(staged);
      copyFileSync(staged, broken);
    })();
    const brokenOut = join(dir, 'CAREER-TUNE-BROKEN-OUT');
    await assert.rejects(writeSave(broken, { userTeam: { team_index: 2 } }, brokenOut,
      { confirmFranchiseClosed: true }), /user wiring failed, output removed:[\s\S]*UserCharacter and UserEntity differ/);
    assert.equal(existsSync(brokenOut), false, 'a wiring failure removes the output');
    const brokenNoOp = join(dir, 'CAREER-TUNE-BROKEN-NOOP');
    const brokenOwnerTeam = start.users.find(u => u.admin === 'Owner').team;
    const brokenTeamIndex = start.teams.find(t => t.row === brokenOwnerTeam.row).index;
    await assert.rejects(writeSave(broken, { userTeam: { team_index: brokenTeamIndex } }, brokenNoOp,
      { confirmFranchiseClosed: true }), /user wiring failed, output removed/);
    assert.equal(existsSync(brokenNoOp), false, 'the no-op path refuses a save it would otherwise copy back');

    // Guards: the source name, and a target with no head coach (refused before any write).
    const misnamed = join(dir, 'CAREER-MUBASE-X');
    copyFileSync(TUNE_SAVE, misnamed);
    const refused = join(dir, 'CAREER-TUNE-NOPE');
    await assert.rejects(writeSave(misnamed, { userTeam: { team_index: 2 } }, refused,
      { confirmFranchiseClosed: true }), /only a CAREER-TUNE-\* clone may be re-pointed, never CAREER-MU\*/);
    assert.equal(existsSync(refused), false, 'a refused write creates nothing');

    // Blank the Bills’ head-coach seat on a scratch copy, then the re-point must refuse it with no output.
    const noHc = join(dir, 'CAREER-TUNE-NOHC');
    await (async () => {
      copyFileSync(TUNE_SAVE, noHc);
      const f = await Franchise.create(noHc, { autoParse: true, saveOnChange: false });
      const team = await biggest(f, 'Team');
      const row = team.records.find(r => !r.isEmpty && r.TeamIndex === 2);
      row.HeadCoach = NO_REF;
      const staged = join(dir, 'nohc-staged');
      await f.save(staged);
      copyFileSync(staged, noHc);
    })();
    const noHcOut = join(dir, 'CAREER-TUNE-NOHC-OUT');
    await assert.rejects(writeSave(noHc, { userTeam: { team_index: 2 } }, noHcOut,
      { confirmFranchiseClosed: true }), /BUF has no head coach to point the user at/);
    assert.equal(existsSync(noHcOut), false);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});
