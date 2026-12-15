#!/usr/bin/env node
// Writes edits into a copy of a Madden 27 franchise save, then reads the copy back to verify them
// (docs/done/PC_MIGRATION_PLAN.md §4.3, docs/done/V2_CORE_BUILD_PLAN.md §2.3).
//
//   node save_writer.mjs <CAREER-save> <edits.json> --out <new-save> [--overwrite-out]
//
// edits.json, every key optional:
//   {"players": [{"pgid": 22692, "set": {"FirstName": "Mu", "SpeedRating": 99, "PLYR_COMMENT": 4600}}],
//    "records": [{"table": "DraftPick", "tableId": 4540, "row": 17, "set": {...}}],
//    "staff": [{"action": "release", "pgid": 9001},
//              {"action": "assign", "pgid": 9002, "team_index": 7, "position": "DefensiveCoordinator", "contract": {...}},
//              {"action": "create", "key": "coach-311", "team_index": 7, "position": "HeadCoach",
//               "profile": {...}, "visuals_template": 9010, "contract": {...}}],
//    "release": [12345, ...],
//    "retire": [12346, ...],
//    "sign":  [{"pgid": 123, "team_index": 3, "list": "Roster", "contract": {"Length": 3, "SalaryYear0": 105, ...}}],
//    "trade": [{"from_team_index": 3, "to_team_index": 12, "pgids": [123], "picks": [{"tableId": 4540, "row": 17}],
//               "lists": [{"pgid": 456, "list": "Roster", "contract": {...}}]}],
//    "lists": [{"pgid": 789, "team_index": 3, "list": "PracticeSquad"},
//              {"pgid": 790, "team_index": 3, "list": "Roster", "contract": {"Length": 2, "SalaryYear0": 80, ...}}],
//    "depthCharts": [{"team_index": 3, "slots": {"QB": [22686, 9123], ...}}],
//    "userTeam": {"team_index": 2}}
// (pgid = Player.PresentationId, field names as in the save's Player table; a staff pgid is Coach.PresentationId).
// * "players" sets Player fields. An edit's optional "contract" block, {"Length": 4, "CurrentYear": 0, "SalaryYear0":
//   1050, ...}, sets fields of the player's own PlayerContract record in place (contract_edits.mjs; money in $10,000
//   units).
// * "records" edits other tables by table id and row (record_edits.mjs: draft picks, draft-class rows).
// * "staff" writes head coaches and coordinators (staff.mjs): a release leaves for the coach free-agent pool
//   (TeamIndex 32; "retire": true makes him Retired), an assign moves an existing record to a team's HC/OC/DC seat, and
//   a create clones a template coach's visuals/talents into an empty Coach row and assigns him. A head-coach seat also
//   re-points the team's user (Team.UserCharacter, FranchiseUser.UserEntity/Team, Coach.IsUserControlled). This block
//   plans and applies BEFORE the player moves; its report lists each new PresentationId for Mu to store.
// * "release" sends rostered players to free agency (release.mjs: status, team, contract, team lists and depth charts,
//   the free-agent list, roster counts).
// * "retire" retires active players (retire.mjs: supports FreeAgent, Signed, PracticeSquad, Expiring; cleans up team
//   lists, depth charts, roster counts, and League.FreeAgents, sets ContractStatus Retired, TeamIndex 32, Contract null).
// * "sign" signs free agents and draft prospects to a Roster (reusing an unreferenced PlayerContract row, e.g. one a
//   release in the same write leaves, else filling an empty one: sign.mjs) or a PracticeSquad (sign.mjs). A sign item
//   with "switch": true declares a mid-season team switch: its pgid is also in "release", and the signing must be to a
//   different team than the one the release leaves (see below).
// * "trade" moves players with their contracts, and draft picks, from one team to another (trade.mjs). Its optional
//   "lists" names, per pgid, the Roster/PracticeSquad list the player joins on the new team when that differs from
//   his old list, with the new contract block a promotion needs; see list_change.mjs.
// * "lists" moves a player between his own team's Roster and PracticeSquad without a release (list_change.mjs): a
//   promotion needs a contract block and takes a free/empty PlayerContract row, a demotion clears his contract
//   reference. TeamIndex stays; roster counts, League.FreeAgents and depth charts follow.
// * "depthCharts" replaces depth-chart positions with up to 6 rostered players each (depth_chart.mjs).
// * "userTeam" re-points this franchise's user team without moving a coach (staff.mjs, option (c) 2026-11-17): the
//   user is the single live FranchiseUser row with AdminLevel Owner; the target team's own row (or the user's row when
//   the target has none) takes the four links league_setup.mjs sets (Team.UserCharacter, FranchiseUser.UserEntity,
//   FranchiseUser.Team, Coach.IsUserControlled) and its Owner marker. On a Mu clone the old team keeps its own user row
//   and its four links — only the leaving row's Owner marker becomes None — because league_setup.mjs gives every team a
//   live user, so clearing them would leave `32 users on 31 of 32 teams` (M-1947 HIGH-1); a save with a single user row
//   moves that row and clears the old team's links instead. Only the target's head coach IsUserControlled is written; no
//   Coach row moves. Every link is read back and reported, and on a 32-user clone the written save must also pass
//   league_setup.mjs's verifySetup or the output is deleted and the write fails. It is idempotent (a save already
//   re-pointed gets no write at all), works only on a CAREER-TUNE-* source (never CAREER-MU*), cannot be combined with a
//   "staff" block, and refuses while Madden27.exe runs unless --confirm-franchise-closed (or
//   LEAGUE_OFFICE_FRANCHISE_CLOSED=1), the league office's own franchise-closed guard. It writes the save only: the
//   in-game switch also lives in the profile (PROFILE-MADDEN), which this block does not touch (M-1905).
// A player may appear in only one of release / retire / sign / trade / lists, and a retired, signed, traded or list-changed player's
// "players" edit may not set a field the move sets (TeamIndex, ContractStatus, ...). One exception is a declared
// switch: the same pgid in "release" and in a "sign" item with "switch": true, to a different team than the player's
// current one. The release writes the old deal (its contract row is left unreferenced, the dead cap Madden charges)
// and the sign writes the new contract to a different team; without the flag the same pgid in both moves is refused,
// as is a switch sign to the player's current team, a flagged sign with no release, and every other overlap. Moves
// apply in the order staff, release, retire, sign, trade, lists, depthCharts, each against the lists as the earlier ones left
// them, so a staff release can free the Coach seat a create fills, a release can free the contract row a signing
// takes, and a depth chart can list a player signed, traded or list-changed in the same write.
//
// Safety: the input save is never written (it is copied first, and --out may not be the input); --out must not
// exist unless --overwrite-out. Every edit and move is planned and checked against the fields' schemas before anything
// is set (the library itself stores out-of-range numbers and over-long strings), so one bad edit writes nothing. The
// written file is re-opened and every edit and move read back. Reference fields outside the moves (Contract, team
// links: a contract is edited through its record) and OverallRating's recalculation are out of scope: Madden, not the
// library, recomputes OVR, which is a PC check.
import { copyFileSync, existsSync, mkdtempSync, readFileSync, renameSync, rmSync } from 'fs';
import { execFileSync } from 'child_process';
import { tmpdir } from 'os';
import { basename, join, resolve } from 'path';
import { fileURLToPath } from 'url';
import Franchise from 'madden-franchise';
import { encodeRef, fieldMeta, fieldValueError, identityMismatch, livePlayerRecord, packedRefs, playerRowsByPgid } from './lib.mjs';
import { contractRecordOf, planContractEdits } from './contract_edits.mjs';
import { applyRecordEdits, planRecordEdits, verifyRecordEdits } from './record_edits.mjs';
import { applyRelease, planRelease, releaseSummary, verifyRelease } from './release.mjs';
import { applyRetire, planRetire, retireSummary, verifyRetire } from './retire.mjs';
import { applyStaff, applyUserTeam, planStaff, planUserTeam, staffSummary, userTeamSummary, verifyStaff,
  verifyUserTeam } from './staff.mjs';
import { ACTIVE_ROSTER_CEILING, applySign, countErrors, moveTables, planSign, readList, refreshPlan, signSummary, verifySign } from './sign.mjs';
import { applyTrade, planTrade, tradeSummary, verifyTrade } from './trade.mjs';
import { applyListChanges, listChangeSummary, planListChanges, verifyListChanges } from './list_change.mjs';
import { applyDepthCharts, depthChartSummary, planDepthCharts, verifyDepthCharts } from './depth_chart.mjs';
import { applyRedraft, planRedraft, redraftSummary, verifyRedraft } from './redraft.mjs';
import { checkRosterIntegrity } from './roster_integrity.mjs';
import { verifySetup } from './league_setup.mjs';

// Player fields each move writes; a "players" edit of the same player may not set them too.
const MOVE_FIELDS = {
  sign: ['TeamIndex', 'ContractStatus', 'Contract', 'Mindset', 'WeeksWithTeam'],
  trade: ['TeamIndex', 'ContractStatus', 'Contract', 'PrevTeamIndex', 'WeeksWithTeam', 'PLYR_ISCAPTAIN', 'TradeStatus'],
  list: ['TeamIndex', 'ContractStatus', 'Contract', 'Mindset', 'WeeksWithTeam'],
  retire: [
    'TeamIndex', 'ContractStatus', 'Contract', 'PrevTeamIndex',
    'PLYR_ISCAPTAIN', 'IsInjuredReserve', 'TradeStatus', 'WeeksWithTeam',
  ],
};

// Errors for a pgid named by more than one of release / retire / sign / trade / lists, or by a move and a "players" edit that
// sets a field the move sets (release.mjs itself refuses any "players" edit of a released player). One exception: a
// release plus a sign of the same player to a DIFFERENT team, when the sign item sets "switch": true. `currentTeams`
// maps pgid -> the player's TeamIndex in the save, so a switch back to the same team (a promotion, not a switch) is
// refused.
export function moveConflicts(edits, currentTeams = new Map()) {
  const errors = [];
  const where = new Map();
  const note = (pgid, move) => where.set(pgid, [...new Set([...(where.get(pgid) ?? []), move])]);
  const release = edits.release ?? [];
  const signs = edits.sign ?? [];
  for (const pgid of release) note(pgid, 'release');
  if (edits.retire !== undefined && edits.retire !== null && !Array.isArray(edits.retire)) {
    errors.push('retire: must be an array of pgids');
  } else {
    for (const pgid of edits.retire ?? []) note(pgid, 'retire');
  }
  for (const s of signs) note(s?.pgid, 'sign');
  for (const t of edits.trade ?? []) {
    for (const pgid of t?.pgids ?? []) note(pgid, 'trade');
    for (const entry of t?.lists ?? []) {
      if (!(t?.pgids ?? []).includes(entry?.pgid)) {
        errors.push(`trade pgid ${entry?.pgid}: list change, not in the trade's pgids`);
      }
    }
  }
  for (const l of edits.lists ?? []) note(l?.pgid, 'list');

  const declared = new Map();
  for (const s of signs) if (s?.switch === true) declared.set(s.pgid, s);

  for (const [pgid, moves] of where) {
    if (moves.length <= 1) continue;
    const sw = declared.get(pgid);
    const released = release.filter(x => x === pgid).length;
    const signed = signs.filter(x => x?.pgid === pgid).length;
    if (sw && moves.length === 2 && moves.includes('release') && moves.includes('sign')) {
      if (released !== 1 || signed !== 1) {
        errors.push(`pgid ${pgid}: a switch needs exactly one release and one sign (${released} release, ${signed} sign)`);
      } else if (currentTeams.has(pgid) && currentTeams.get(pgid) === sw.team_index) {
        errors.push(`pgid ${pgid}: switch sign is to the current team (${sw.team_index})`);
      }
      continue;
    }
    errors.push(`pgid ${pgid}: in more than one move (${moves.join(', ')})`);
  }
  // The flag never stands on its own: a switch sign must name a release as well.
  for (const pgid of declared.keys()) {
    if (!release.includes(pgid)) errors.push(`pgid ${pgid}: switch sign is not in release`);
  }
  for (const e of edits.players ?? []) {
    for (const move of where.get(e.pgid) ?? []) {
      const clash = Object.keys(e.set ?? {}).filter(k => (MOVE_FIELDS[move] ?? []).includes(k));
      if (clash.length) errors.push(`pgid ${e.pgid}: a players edit sets ${clash.join(', ')}, which the ${move} move sets`);
      if (move === 'retire' && e.contract && Object.keys(e.contract).length) {
        errors.push(`pgid ${e.pgid}: a players contract edit conflicts with retire`);
      }
    }
  }
  const traded = new Set((edits.trade ?? []).flatMap(t => t?.picks ?? []).map(p => `${p?.tableId}:${p?.row}`));
  for (const r of edits.records ?? []) {
    if (traded.has(`${r.tableId}:${r.row}`)) errors.push(`${r.table}[${r.tableId}] row ${r.row}: edited in "records" and traded`);
  }
  return errors;
}

// A declared switch's old PlayerContract row is the deal Madden charges dead money on: it must stay unreferenced, so
// the signing takes a different contract row. planSign hands a released row to a signing, and after the release is
// applied that pool includes the switched player's own row; move any signing that landed on a switch's old row onto an
// empty row (or another released row). `set.Contract` is re-pointed with it. Returns error messages.
function avoidSwitchDealReuse(sign, release, switchPgids) {
  const errors = [];
  const signs = sign?.plan.signs ?? [];
  const records = sign?.plan.contractRecords;
  if (!records || !switchPgids.size) return errors;
  const table = signs.find(s => s.contract)?.contract.table;
  if (!table) return errors;
  const key = row => `${table}:${row}`;
  const protectedRows = new Set((release?.plan.releases ?? [])
    .filter(r => switchPgids.has(r.pgid) && r.contract?.table === table)
    .map(r => key(r.contract.row)));
  if (!protectedRows.size) return errors;
  const assigned = new Set(signs.filter(s => s.contract).map(s => key(s.contract.row)));
  const emptyRows = records.map((r, row) => row).filter(row => records[row].isEmpty);
  const freeRows = (release?.plan.releases ?? []).map(r => r.contract?.row).filter(row => Number.isInteger(row));
  const next = () => emptyRows.find(row => !assigned.has(key(row)))
    ?? freeRows.find(row => !assigned.has(key(row)) && !protectedRows.has(key(row)));
  for (const s of signs) {
    if (!s.contract || !protectedRows.has(key(s.contract.row))) continue;
    const row = next();
    if (row === undefined) {
      errors.push(`sign pgid ${s.pgid}: no free contract row to leave the released deal's dead cap`);
      continue;
    }
    assigned.delete(key(s.contract.row));
    assigned.add(key(row));
    s.contract = { ...s.contract, row, created: records[row].isEmpty };
    s.set.Contract = encodeRef(table, row);
  }
  return errors;
}

// The Windows process probe for the userTeam guard: tasklist.exe can see the game from WSL
// (pipeline/gpu_queue/process_check.py's rule), pgrep answers on a Linux host, and a host that can answer neither reads
// UNKNOWN rather than "closed". A test may pass its own probe through `maddenState`.
export function maddenRunningState(probe) {
  if (probe) return probe();
  const run = (cmd, args) => execFileSync(cmd, args, { encoding: 'utf8', timeout: 5000, stdio: ['ignore', 'pipe', 'ignore'] });
  for (const bin of ['/mnt/c/Windows/System32/tasklist.exe', 'tasklist.exe']) {
    try {
      const out = String(run(bin, ['/FO', 'CSV', '/NH'])).toLowerCase();
      return out.includes('madden27') ? 'running' : 'not_running';
    } catch { /* try the next probe */ }
  }
  // A WSL host with no working tasklist cannot see the Windows game: UNKNOWN, never "closed" (process_check.py).
  if (existsSync('/mnt/c/Windows')) return 'unknown';
  try {
    run('pgrep', ['-i', '-x', 'madden27']);
    return 'running';
  } catch (e) {
    if (e?.status === 1) return 'not_running';
  }
  return 'unknown';
}

// The userTeam block's own guards, checked before a save is opened: a CAREER-TUNE-* source only (never CAREER-MU*, a
// clone keeps the real franchise's LeagueID), and no write while Madden27.exe runs (the league office's
// franchise-closed rule: a loaded franchise would write its own state back over the copy).
export function userTeamGuards(inputPath, { confirmed = false, maddenState } = {}) {
  const errors = [];
  const name = basename(resolve(inputPath));
  if (!name.startsWith('CAREER-TUNE-')) {
    errors.push(`refusing the userTeam re-point on ${name}: only a CAREER-TUNE-* clone may be re-pointed, never `
      + 'CAREER-MU* (docs/reference/TUNING_LEAGUE.md)');
  }
  if (!confirmed) {
    const state = maddenRunningState(maddenState);
    if (state !== 'not_running') {
      errors.push(`refusing the userTeam re-point while Madden27.exe may be running (${state}): save and quit to the `
        + 'main menu, then pass --confirm-franchise-closed (or LEAGUE_OFFICE_FRANCHISE_CLOSED=1)');
    }
  }
  return errors;
}

const FRANCHISE_CLOSED_ENV = 'LEAGUE_OFFICE_FRANCHISE_CLOSED';
const franchiseClosedConfirmed = flag =>
  Boolean(flag) || ['1', 'true', 'yes'].includes(String(process.env[FRANCHISE_CLOSED_ENV] ?? '').trim().toLowerCase());

async function playerTable(franchise) {
  const all = franchise.getAllTablesByName('Player');
  for (const t of all) await t.readRecords();
  return all.reduce((best, t) => (!best || t.records.length > best.records.length ? t : best), null);
}

// Checks every `expect` identity guard across edits.expect and item.expect on players/sign/lists/redraft before
// any move or edit runs.
export function planIdentityExpectations(table, edits) {
  const byPgid = playerRowsByPgid(table);
  const errors = [];
  const seen = new Set();
  const check = (pgid, expect, label) => {
    if (!expect || pgid === undefined || pgid === null) return;
    const key = `${pgid}:${JSON.stringify(expect)}`;
    if (seen.has(key)) return;
    seen.add(key);
    const hits = byPgid.get(pgid) ?? [];
    if (hits.length !== 1) return;
    const mismatch = identityMismatch(table.records[hits[0]], expect);
    if (mismatch) errors.push(`pgid ${pgid} (${label}) identity mismatch: ${mismatch}`);
  };
  for (const e of edits.players ?? []) check(e?.pgid, e?.expect, 'players');
  for (const s of edits.sign ?? []) check(s?.pgid, s?.expect, 'sign');
  for (const l of edits.lists ?? []) check(l?.pgid, l?.expect, 'lists');
  for (const entry of [...(edits.redraft?.reassign ?? []), ...(edits.redraft?.sign ?? []),
    ...(edits.redraft?.release ?? [])]) {
    if (entry && typeof entry === 'object') check(entry.pgid, entry.expect, 'redraft');
  }
  for (const [pgidKey, expect] of Object.entries(edits.expect ?? {})) {
    const pgid = Number(pgidKey);
    if (Number.isInteger(pgid)) check(pgid, expect, 'expect');
  }
  return errors;
}

// Finds each edit's record and checks every value; returns { targets, errors } without changing anything.
export function planEdits(table, edits, { skipStatusFor = null } = {}) {
  // Use the shared pgid map (lib.mjs playerRowsByPgid) so Deleted rows and Retired rows superseded by a live
  // player sharing the PresentationId never block edits, while 2+ live rows remain refused.
  const byPgid = playerRowsByPgid(table);
  const targets = [];
  const errors = [];
  for (const edit of edits.players ?? []) {
    const hits = byPgid.get(edit.pgid) ?? [];
    if (hits.length !== 1) {
      errors.push(`pgid ${edit.pgid}: ${hits.length} players`);
      continue;
    }
    const record = table.records[hits[0]];
    const rawExp = edit.expect ?? edits.expect?.[String(edit.pgid)];
    const exp = rawExp && skipStatusFor?.has(edit.pgid) ? { ...rawExp, status: undefined } : rawExp;
    const mismatch = identityMismatch(record, exp);
    if (mismatch) {
      errors.push(`pgid ${edit.pgid} identity mismatch: ${mismatch}`);
      continue;
    }
    for (const [key, value] of Object.entries(edit.set ?? {})) {
      const meta = fieldMeta(record, key);
      const err = meta ? fieldValueError(meta, value) : 'no such Player field';
      if (err) errors.push(`pgid ${edit.pgid} ${key} = ${JSON.stringify(value)}: ${err}`);
      else targets.push({ pgid: edit.pgid, record, key, value, meta });
    }
  }
  return { targets, errors };
}

function countListArs(rList, pidTableId, players) {
  if (!rList) return 0;
  let ars = 0;
  for (const d of packedRefs(rList.before).refs) {
    if (!d || d.table !== pidTableId) continue;
    if (!players.records[d.row]?.IsInjuredReserve) ars += 1;
  }
  return ars;
}

export async function writeSave(inputPath, edits, outPath, { overwriteOut = false, confirmFranchiseClosed = false,
  maddenState } = {}) {
  const input = resolve(inputPath);
  const out = resolve(outPath);
  if (out === input) throw new Error('--out must not be the input save');
  if (existsSync(out) && !overwriteOut) throw new Error(`${out} exists (pass --overwrite-out to replace it)`);
  // The user re-point's own guards run before the save is opened, so a refused write touches nothing.
  if (edits?.userTeam !== undefined && edits?.userTeam !== null) {
    const guards = userTeamGuards(input, {
      confirmed: franchiseClosedConfirmed(confirmFranchiseClosed), maddenState });
    if ((edits.staff ?? []).length) {
      guards.push('a userTeam block may not be combined with a staff block (a head-coach seat re-points the same links)');
    }
    if (guards.length) throw new Error(`userTeam refused, nothing written:\n  ${guards.join('\n  ')}`);
  }

  const dir = mkdtempSync(join(tmpdir(), 'mu-write-'));
  try {
    const work = join(dir, basename(input));
    copyFileSync(input, work);
    // autoUnempty: setting a field on an empty record turns it into a live one (a Roster signing with no free
    // PlayerContract row fills an empty one, sign.mjs / P1-08).
    const franchise = await Franchise.create(work, { autoParse: true, saveOnChange: false, autoUnempty: true });
    const baselineIntegrity = await checkRosterIntegrity(franchise);
    if (!baselineIntegrity.ok) {
      console.error(`warning: input save has ${baselineIntegrity.violations.length} pre-existing roster_integrity violations`);
    }
    const players = await playerTable(franchise);
    const identityErrors = planIdentityExpectations(players, edits);
    if (identityErrors.length) throw new Error(`edits refused, nothing written:\n  ${identityErrors.join('\n  ')}`);
    const beforeArs = new Map();
    {
      const tables = moveTables(franchise);
      const preTeamTable = await tables.byName('Team');
      const pidTableId = players.header.tableId;
      for (const rec of preTeamTable.records) {
        if (rec.isEmpty || rec.TeamIndex >= 32) continue;
        const rList = await readList(tables, rec.Roster);
        beforeArs.set(rec.TeamIndex, countListArs(rList, pidTableId, players));
      }
    }
    const activeRosterMax = Number.isFinite(edits.activeRosterMax) ? edits.activeRosterMax : ACTIVE_ROSTER_CEILING;
    const hasRedraft = Boolean(edits.redraft && ((edits.redraft.reassign?.length) || (edits.redraft.sign?.length) || (edits.redraft.release?.length)));
    const redraft = hasRedraft ? await planRedraft(franchise, edits.redraft, { activeRosterMax, skipCountCheck: true }) : null;
    const redraftAppliedEarly = Boolean(redraft && !redraft.errors.length);
    if (redraftAppliedEarly) applyRedraft(redraft.plan, { skipCountCheck: true });
    const redraftFailedRelease = new Set();
    if (redraft && !redraftAppliedEarly) {
      for (const raw of edits.redraft?.release ?? []) {
        const pgid = typeof raw === 'object' ? raw?.pgid : raw;
        if (pgid != null) redraftFailedRelease.add(pgid);
      }
    }
    const skipStatusFor = redraftAppliedEarly ? new Set(redraft.plan.moves.map(m => m.pgid)) : null;
    const { targets, errors } = planEdits(players, edits, { skipStatusFor });
    if (redraft) errors.push(...redraft.errors);
    const contract = await planContractEdits(franchise, players, edits);
    targets.push(...contract.targets);
    errors.push(...contract.errors);
    const records = await planRecordEdits(franchise, edits.records);
    errors.push(...records.errors);
    // A switch sign names the player's release explicitly; the flag is the only way the same pgid may be in both.
    const switchPgids = new Set((edits.sign ?? []).filter(s => s?.switch === true).map(s => s.pgid));
    const currentTeams = new Map();
    // The live player's team, never a Deleted or superseded Retired row's 32 (lib.mjs playerRowsByPgid).
    // Two live rows keep today's last-wins.
    for (const [pgid, rows] of playerRowsByPgid(players)) {
      currentTeams.set(pgid, players.records[rows[rows.length - 1]].TeamIndex);
    }
    errors.push(...moveConflicts(edits, currentTeams));
    // The staff block runs before the player moves (coaches and players share no records); its own release/assign/
    // create order is internal (staff.mjs).
    const staff = edits.staff?.length ? await planStaff(franchise, edits.staff) : null;
    errors.push(...(staff?.errors ?? []));
    const userTeam = edits.userTeam === undefined || edits.userTeam === null
      ? null : await planUserTeam(franchise, edits.userTeam);
    errors.push(...(userTeam?.errors ?? []));
    const release = edits.release?.length
      ? await planRelease(franchise, edits.release, { exclude: new Set(targets.map(t => t.pgid)) }) : null;
    errors.push(...(release?.errors ?? []));
    const retire = edits.retire?.length
      ? await planRetire(franchise, edits.retire, { activeRosterMax, skipCountCheck: true }) : null;
    errors.push(...(retire?.errors ?? []));
    // A declared switch is one weekly move written as a release and then a signing of the same player. Plan and apply
    // the release first so the signing is planned against the free agent it really becomes (status, team, freed
    // contract row, free-agent list); the signing still applies after the other field edits, in release-then-sign
    // order. Without a switch the old plan-everything-then-apply order is unchanged.
    const releasedEarly = Boolean(switchPgids.size && release && !release.errors.length);
    if (releasedEarly) applyRelease(release.plan);
    const sign = edits.sign?.length ? await planSign(franchise, edits.sign, {
      freedContracts: [...(release?.plan.releases ?? []), ...(retire?.plan.retires ?? [])].map(r => r.contract).filter(Boolean),
      activeRosterMax, skipCountCheck: true, failedRedraftRelease: redraftFailedRelease }) : null;
    errors.push(...(sign?.errors ?? []));
    if (sign) errors.push(...avoidSwitchDealReuse(sign, release, switchPgids));
    // A trade that also promotes a practice-squad player takes a new contract from the same pool a signing uses, and
    // the same-team "lists" block after it: never the same row twice, and never a declared switch's old deal (the row
    // the release must leave unreferenced).
    const contractTaken = new Set((sign?.plan.signs ?? []).filter(s => s.contract)
      .map(s => `${s.contract.table}:${s.contract.row}`));
    for (const r of release?.plan.releases ?? []) {
      if (r.contract && switchPgids.has(r.pgid)) contractTaken.add(`${r.contract.table}:${r.contract.row}`);
    }
    const trade = edits.trade?.length ? await planTrade(franchise, edits.trade, { contractTaken, activeRosterMax, skipCountCheck: true }) : null;
    errors.push(...(trade?.errors ?? []));
    for (const m of trade?.plan.moves ?? []) {
      if (m.newContract) contractTaken.add(`${m.newContract.table}:${m.newContract.row}`);
    }
    // Earlier moves' resulting lists, so a plan-time capacity check sees them; the apply rechecks the real records.
    const project = new Map();
    for (const p of [sign, trade]) {
      if (!p) continue;
      for (const [l, after] of p.plan.ops.compute().results) project.set(`${l.table}:${l.row}`, after);
    }
    const lists = edits.lists?.length
      ? await planListChanges(franchise, edits.lists, { contractTaken, project, activeRosterMax, skipCountCheck: true }) : null;
    errors.push(...(lists?.errors ?? []));
    // Check SalCap counts via delta bookkeeping, and ActiveRosterSize from the final Roster state.
    const combinedTeamEdits = [];
    const mergeTeamDelta = (t, delta) => {
      let entry = combinedTeamEdits.find(x => x.record === t.record);
      if (!entry) {
        entry = { team: t.team, row: t.row, record: t.record, delta: {} };
        combinedTeamEdits.push(entry);
      }
      for (const [k, v] of Object.entries(delta)) {
        if (k === 'ActiveRosterSize') continue;
        entry.delta[k] = (entry.delta[k] ?? 0) + v;
      }
    };
    if (!releasedEarly) {
      for (const t of release?.plan.teamEdits ?? []) {
        const delta = {};
        for (const [k, v] of Object.entries(t.set)) delta[k] = v - t.before[k];
        mergeTeamDelta(t, delta);
      }
    }
    for (const p of [retire, sign, trade, lists]) {
      for (const t of p?.plan.teamEdits ?? []) mergeTeamDelta(t, t.delta);
    }
    errors.push(...countErrors(combinedTeamEdits, undefined, { activeRosterMax }));
    // Rosters as the other moves leave them, for final-state ARS and the depth charts.
    const roster = { added: new Map(), removed: new Set() };
    const add = (team, row) => roster.added.set(team, new Set([...(roster.added.get(team) ?? []), row]));
    for (const r of release?.plan.releases ?? []) roster.removed.add(r.row);
    for (const r of retire?.plan.retires ?? []) roster.removed.add(r.row);
    for (const s of sign?.plan.signs ?? []) if (s.list === 'Roster') add(s.teamIndex, s.row);
    for (const m of trade?.plan.moves ?? []) {
      roster.removed.add(m.row);
      if (m.list === 'Roster') add(m.toIndex, m.row);
    }
    for (const m of lists?.plan.moves ?? []) {
      roster.removed.add(m.row);
      if (m.list === 'Roster') add(m.teamIndex, m.row);
    }
    const touchedTeams = new Set();
    for (const t of redraft?.plan.teamEdits ?? []) if (t.record.TeamIndex < 32) touchedTeams.add(t.record.TeamIndex);
    for (const r of release?.plan.releases ?? []) if (r.teamIndex < 32) touchedTeams.add(r.teamIndex);
    for (const l of release?.plan.lists ?? []) if (l.removed && l.key === 'Roster' && l.teamIndex < 32) touchedTeams.add(l.teamIndex);
    for (const r of retire?.plan.retires ?? []) if (r.teamIndex < 32) touchedTeams.add(r.teamIndex);
    for (const l of retire?.plan.lists ?? []) if (l.removed && l.key === 'Roster' && l.teamIndex < 32) touchedTeams.add(l.teamIndex);
    for (const s of sign?.plan.signs ?? []) if (s.teamIndex < 32) touchedTeams.add(s.teamIndex);
    for (const m of trade?.plan.moves ?? []) {
      if (m.fromIndex < 32) touchedTeams.add(m.fromIndex);
      if (m.toIndex < 32) touchedTeams.add(m.toIndex);
    }
    for (const m of lists?.plan.moves ?? []) if (m.teamIndex < 32) touchedTeams.add(m.teamIndex);
    const irOverride = new Map();
    for (const t of targets) {
      if (!t.contract && t.key === 'IsInjuredReserve') {
        irOverride.set(t.record, Boolean(t.value));
        if (t.record.TeamIndex < 32) touchedTeams.add(t.record.TeamIndex);
      }
    }
    if (touchedTeams.size) {
      const tables = moveTables(franchise);
      const teamTable = await tables.byName('Team');
      const pidTableId = players.header.tableId;
      for (const teamRec of teamTable.records) {
        if (teamRec.isEmpty || !touchedTeams.has(teamRec.TeamIndex)) continue;
        const rList = await readList(tables, teamRec.Roster);
        const finalRows = [];
        if (rList) {
          for (const d of packedRefs(rList.before).refs) {
            if (d && d.table === pidTableId && !roster.removed.has(d.row)) finalRows.push(d.row);
          }
        }
        for (const row of roster.added.get(teamRec.TeamIndex) ?? []) finalRows.push(row);
        let finalArs = 0;
        for (const row of finalRows) {
          const pRec = players.records[row];
          const isIr = irOverride.has(pRec) ? irOverride.get(pRec) : Boolean(pRec?.IsInjuredReserve);
          if (!isIr) finalArs += 1;
        }
        const wasArs = beforeArs.get(teamRec.TeamIndex);
        const meta = fieldMeta(teamRec, 'ActiveRosterSize');
        const bitCap = Number.isFinite(meta?.length) ? (1 << meta.length) - 1 : Infinity;
        const ceiling = Number.isFinite(activeRosterMax)
          ? Math.min(bitCap, activeRosterMax)
          : (meta?.maxValue ?? Infinity);
        if (Number.isInteger(wasArs) && finalArs > wasArs && finalArs > ceiling) {
          errors.push(`${teamRec.ShortName} ActiveRosterSize: ${wasArs} -> ${finalArs}: exceeds max ${ceiling}`);
        }
      }
    }
    const depth = edits.depthCharts?.length ? await planDepthCharts(franchise, edits.depthCharts, { roster }) : null;
    errors.push(...(depth?.errors ?? []));
    if (errors.length) throw new Error(`edits refused, nothing written:\n  ${errors.join('\n  ')}`);
    // Re-pointing a save that already carries exactly these links is a no-op: the output is a byte-identical copy, not
    // a re-encoded save (the idempotency the userTeam block promises).
    const otherWork = (edits.players ?? []).length + (edits.records ?? []).length + (edits.staff ?? []).length
      + (edits.release ?? []).length + (edits.retire ?? []).length + (edits.sign ?? []).length
      + (edits.trade ?? []).length + (edits.lists ?? []).length + (edits.depthCharts ?? []).length
      + (hasRedraft ? 1 : 0);
    if (userTeam && !otherWork && userTeam.plan.changes.length === 0) {
      copyFileSync(input, out);
      // A no-op hands the input back byte-identical, so it still has to pass the wiring check: the known-bad BUF27
      // (md5 66ebcfb4…, a second live user with no team) was exactly a no-op re-point, and it must not come back as ok.
      if (userTeam.plan.leagueWide) {
        const wiring = await verifySetup(await Franchise.create(out, { autoParse: true, saveOnChange: false }));
        if (wiring.problems.length) {
          rmSync(out, { force: true });
          throw new Error(`user wiring failed, output removed:\n  ${wiring.problems.join('\n  ')}`);
        }
      }
      return { out, players: 0, fields: 0, contracts: 0, records: 0, recordFields: 0, staff: null, release: null,
        retire: null, sign: null, trade: null, lists: null, depthCharts: null, switches: [],
        userTeam: { ...userTeamSummary(userTeam.plan), unchanged: true }, verified: true };
    }
    for (const t of targets) t.record[t.key] = t.value;
    applyRecordEdits(records.targets);
    if (staff) await applyStaff(staff.plan);
    if (userTeam) applyUserTeam(userTeam.plan);
    if (release && !releasedEarly) applyRelease(release.plan);
    if (retire) applyRetire(retire.plan);
    if (sign) applySign(sign.plan);
    if (trade) applyTrade(trade.plan);
    if (lists) applyListChanges(lists.plan);
    if (touchedTeams.size) {
      const tables = moveTables(franchise);
      const teamTable = await tables.byName('Team');
      const pidTableId = players.header.tableId;
      for (const teamRec of teamTable.records) {
        if (teamRec.isEmpty || !touchedTeams.has(teamRec.TeamIndex)) continue;
        const rList = await readList(tables, teamRec.Roster);
        teamRec.ActiveRosterSize = countListArs(rList, pidTableId, players);
      }
    }
    if (depth) applyDepthCharts(depth.plan);
    // Each move's read-back expects the lists and counts as the whole write left them.
    for (const m of [release, retire, sign, trade, lists, depth]) if (m) refreshPlan(m.plan);
    // A switch player's release fields are overwritten by his signing: verifySign reads those back, so leave only the
    // fields the release alone wrote to verifyRelease.
    for (const s of sign?.plan.signs ?? []) {
      if (!switchPgids.has(s.pgid)) continue;
      const r = (release?.plan.releases ?? []).find(x => x.pgid === s.pgid);
      if (r) for (const k of Object.keys(s.set)) delete r.set[k];
    }
    // A redraft-released player may also be signed (e.g. UDFA) in the same write: verifySign reads back the
    // signing's fields (TeamIndex, ContractStatus, Contract, Mindset, WeeksWithTeam), while verifyRedraft keeps
    // the cleared draft fields (PLYR_DRAFTROUND/PICK/TEAM).
    for (const s of sign?.plan.signs ?? []) {
      const r = (redraft?.plan.moves ?? []).find(x => x.kind === 'release' && x.pgid === s.pgid);
      if (r) for (const k of Object.keys(s.set)) delete r.set[k];
    }
    const staged = join(dir, 'out');
    await franchise.save(staged);
    try {
      renameSync(staged, out);
    } catch (err) {
      if (err.code === 'EXDEV') {
        copyFileSync(staged, out);
        rmSync(staged, { force: true });
      } else {
        throw err;
      }
    }

    // Read back from the written file and compare every edited field.
    const check = await Franchise.create(out, { autoParse: true, saveOnChange: false });
    const table = await playerTable(check);
    // The read-back picks the live row the edit targeted; `find` would take the Deleted row sitting below it.
    const byPgid = playerRowsByPgid(table);
    const mismatches = [];
    for (const t of targets) {
      const player = livePlayerRecord(table, byPgid, t.pgid);
      const r = t.contract && player ? await contractRecordOf(check, player) : player;
      const stored = v => (t.meta.enumValues ? t.meta.enumValues[v] : v);
      if (!r || stored(r[t.key]) !== stored(t.value)) {
        mismatches.push(`pgid ${t.pgid} ${t.contract ? 'contract ' : ''}${t.key}: wrote ${t.value}, read ${r?.[t.key]}`);
      }
    }
    mismatches.push(...await verifyRecordEdits(check, records.targets));
    if (staff) mismatches.push(...await verifyStaff(check, staff.plan));
    if (userTeam) mismatches.push(...await verifyUserTeam(check, userTeam.plan));
    if (release) mismatches.push(...await verifyRelease(check, release.plan));
    if (retire) mismatches.push(...await verifyRetire(check, retire.plan));
    if (redraft) mismatches.push(...await verifyRedraft(check, redraft.plan));
    if (sign) mismatches.push(...await verifySign(check, sign.plan));
    if (trade) mismatches.push(...await verifyTrade(check, trade.plan));
    if (lists) mismatches.push(...await verifyListChanges(check, lists.plan));
    if (depth) mismatches.push(...await verifyDepthCharts(check, depth.plan));
    const afterIntegrity = await checkRosterIntegrity(check);
    const baselineKeys = new Set(baselineIntegrity.violations.map(v => v.key));
    const newViolations = afterIntegrity.violations.filter(v => !baselineKeys.has(v.key));
    if (newViolations.length) {
      mismatches.push(...newViolations.map(v => `roster_integrity: ${v.message}`));
    }
    if (mismatches.length) {
      rmSync(out, { force: true });
      throw new Error(`read-back failed:\n  ${mismatches.join('\n  ')}`);
    }
    // The user re-point's league-wide contract: league_setup.mjs's own verifySetup (one live user per real team, its
    // team's head coach, UserCharacter and UserEntity all one coach, that coach user-controlled, every user listed).
    // A userTeam write on a 32-user clone must pass it; when it does not, the output is deleted rather than handed back
    // as a valid save (M-1947 HIGH-1: the old branch produced md5 66ebcfb4…, which Madden refused at load).
    if (userTeam?.plan.leagueWide) {
      const wiring = await verifySetup(check);
      if (wiring.problems.length) {
        rmSync(out, { force: true });
        throw new Error(`user wiring failed, output removed:\n  ${wiring.problems.join('\n  ')}`);
      }
    }
    const switches = [];
    for (const s of sign?.plan.signs ?? []) {
      const r = (release?.plan.releases ?? []).find(x => x.pgid === s.pgid);
      if (r && switchPgids.has(s.pgid)) switches.push({ pgid: s.pgid, from_team_index: r.teamIndex,
        from_team: r.team, to_team_index: s.teamIndex, to_team: s.team, list: s.list });
    }
    return { out, players: new Set(targets.map(t => t.pgid)).size, fields: targets.length,
      contracts: new Set(targets.filter(t => t.contract).map(t => t.pgid)).size,
      records: new Set(records.targets.map(t => t.where)).size, recordFields: records.targets.length,
      staff: staff ? staffSummary(staff.plan) : null,
      redraft: redraft ? redraftSummary(redraft.plan) : null,
      release: release ? releaseSummary(release.plan) : null,
      retire: retire ? retireSummary(retire.plan) : null,
      sign: sign ? signSummary(sign.plan) : null,
      trade: trade ? tradeSummary(trade.plan) : null, lists: lists ? listChangeSummary(lists.plan) : null,
      depthCharts: depth ? depthChartSummary(depth.plan) : null,
      userTeam: userTeam ? userTeamSummary(userTeam.plan) : null,
      switches, verified: true };
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

function parseArgs(argv) {
  const args = { save: null, edits: null, out: null, overwriteOut: false, confirmFranchiseClosed: false };
  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === '--out') args.out = argv[++i];
    else if (argv[i] === '--overwrite-out') args.overwriteOut = true;
    else if (argv[i] === '--confirm-franchise-closed') args.confirmFranchiseClosed = true;
    else if (!args.save) args.save = argv[i];
    else if (!args.edits) args.edits = argv[i];
  }
  return args;
}

if (process.argv[1] && fileURLToPath(import.meta.url) === resolve(process.argv[1])) {
  const a = parseArgs(process.argv.slice(2));
  if (!a.save || !a.edits || !a.out) {
    console.error('usage: node save_writer.mjs <CAREER-save> <edits.json> --out <new-save> [--overwrite-out] '
      + '[--confirm-franchise-closed]');
    process.exit(2);
  }
  try {
    const report = await writeSave(a.save, JSON.parse(readFileSync(a.edits, 'utf8')), a.out, a);
    console.error(`${report.fields} fields on ${report.players} players (${report.contracts} contracts) and `
      + `${report.recordFields} on ${report.records} other records written and read back → ${report.out}`);
    if (report.staff) console.error(`staff: ${report.staff.released} released, ${report.staff.assigned} assigned, `
      + `${report.staff.created} created ${JSON.stringify(report.staff)}`);
    if (report.release) console.error(`released to free agency: ${JSON.stringify(report.release)}`);
    if (report.retire) console.error(`retired: ${JSON.stringify(report.retire)}`);
    if (report.sign) console.error(`signed: ${report.sign.signed} (${report.sign.roster} roster, ${report.sign.practice_squad} practice squad) ${JSON.stringify(report.sign)}`);
    if (report.switches.length) console.error(`switched teams: ${report.switches.length} ${JSON.stringify(report.switches)}`);
    if (report.trade) console.error(`traded: ${report.trade.players} players, ${report.trade.picks} picks ${JSON.stringify(report.trade)}`);
    if (report.lists) console.error(`list changes: ${report.lists.changed} (${report.lists.promoted} promoted, ${report.lists.demoted} demoted) ${JSON.stringify(report.lists)}`);
    if (report.depthCharts) console.error(`depth charts: ${report.depthCharts.positions} positions on ${report.depthCharts.teams} teams ${JSON.stringify(report.depthCharts)}`);
    if (report.userTeam) {
      const u = report.userTeam;
      const ref = r => (r ? `${r.table}:${r.row}` : 'none');
      console.error(`user team: ${u.re_pointed ? `re-pointed ${u.from.team} -> ${u.to.team}` : `${u.to.team} already the user team (no change)`}`
        + `; head coach ${u.head_coach.name} (pgid ${u.head_coach.pgid}); read back `
        + `Team.UserCharacter=${ref(u.links['Team.UserCharacter'])}, `
        + `FranchiseUser.UserEntity=${ref(u.links['FranchiseUser.UserEntity'])}, `
        + `FranchiseUser.Team=${ref(u.links['FranchiseUser.Team'])}, `
        + `Coach.IsUserControlled=${u.links['Coach.IsUserControlled']}`);
    }
  } catch (e) {
    console.error(e.message);
    process.exit(1);
  }
}
