// Overrides Madden's simulated draft with Mu's planned draft picks at RECAP_UDFA (M-3557, M-3566):
//   {"redraft": {
//      "reassign": [{"pgid": 2264, "team_index": 9, "draft_round": 1, "draft_pick": 18, "contract": {...}}],
//      "sign":     [{"pgid": 2345, "team_index": 14, "draft_round": 7, "draft_pick": 230, "contract": {...}}],
//      "release":  [9876, ...]
//   }}
//
// - reassign: moves a Madden-drafted player from any Roster/PracticeSquad list(s) he sits on (including duplicates)
//   onto Mu's team's Roster, sets TeamIndex, ContractStatus=Signed, PLYR_DRAFTROUND/PICK/TEAM, and writes Mu's
//   contract over Madden's PlayerContract row (or allocates one if missing).
// - sign: signs an undrafted Mu pick (status Draft or FreeAgent) onto Mu's team's Roster with Mu's contract and
//   PLYR_DRAFT* fields, removing him from League.FreeAgents and DraftPlayer[] lists.
// - release: returns a Madden-only pick (not in Mu's draft) to League.FreeAgents with no dead money, clearing his
//   Player.Contract reference, depth-chart entries, and PLYR_DRAFT* fields.
import { arraySlots, decodeRef, encodeRef, NO_REF, packedRefs } from './lib.mjs';
import {
  ACTIVE_ROSTER_CEILING, allocateContract, applyCounts, contractSlots, countDelta,
  countErrors, fieldErrors, FREE_AGENT_TEAM, leagueContext, ListOps, moveTables, readList,
} from './sign.mjs';

const CONTRACT_BASELINE = {
  CurrentYear: 0, TimesRestructured: 0, VoidYears: 0, NoTradeClause: false,
  ExtraYearOption: false, IsSalaryGuaranteedYears: 0,
};

function buildContractTerms(contracts, block) {
  const sample = contracts.records.find(r => !r.isEmpty);
  const terms = { ...CONTRACT_BASELINE };
  for (const k of Object.keys(sample.fields)) if (/^(Salary|Bonus)Year\d+$/.test(k)) terms[k] = 0;
  Object.assign(terms, block);
  const errors = fieldErrors(sample, block, 'PlayerContract').map(e => `contract ${e}`);
  if (!(terms.Length >= 1 && terms.CurrentYear >= 0 && terms.CurrentYear < terms.Length)) {
    errors.push(`contract: CurrentYear ${terms.CurrentYear} outside Length ${terms.Length}`);
  }
  return { terms, errors };
}

function countOccurrences(list, targetRef) {
  let n = 0;
  for (const d of packedRefs(list.before).refs) {
    if (d && d.table === targetRef.table && d.row === targetRef.row) n += 1;
  }
  return n;
}

export async function planRedraft(franchise, spec = {}, { contractTaken = new Set(), activeRosterMax = ACTIVE_ROSTER_CEILING, skipCountCheck = false } = {}) {
  const reassignItems = spec?.reassign ?? [];
  const signItems = spec?.sign ?? [];
  const releaseItems = spec?.release ?? [];
  const errors = [];
  const tables = moveTables(franchise);
  const ctx = await leagueContext(tables);
  const { playerTable, teamTable, teams, PID } = ctx;
  const league = await tables.byName('League');
  const freeAgents = await readList(tables, league?.records[0]?.FreeAgents, 'League.FreeAgents');
  const ops = new ListOps();
  const teamEdits = [];
  const moves = [];

  const slots = (reassignItems.length || signItems.length) ? await contractSlots(franchise, tables, playerTable) : null;
  const contracts = slots?.contracts ?? (releaseItems.length ? await tables.byName('PlayerContract') : null);
  if (slots) {
    // Exclude contracts already reserved by earlier blocks if any.
    slots.free = slots.free.filter(r => !contractTaken.has(`${contracts.header.tableId}:${r}`));
    slots.empty = slots.empty.filter(r => !contractTaken.has(`${contracts.header.tableId}:${r}`));
  }

  // Preload every team's Roster, PracticeSquad, and DepthChart lists.
  const teamLists = new Map();
  for (const t of teams) {
    const roster = await readList(tables, t.Roster, `${t.ShortName} Roster`);
    const ps = await readList(tables, t.PracticeSquad, `${t.ShortName} PracticeSquad`);
    const dc = [];
    for (const k of Object.keys(t.fields)) {
      if (k.startsWith('DepthChart')) {
        const l = await readList(tables, t[k], `${t.ShortName} ${k}`);
        if (l) dc.push(l);
      }
    }
    teamLists.set(t.TeamIndex, { team: t, roster, ps, dc });
  }

  // Lazy-load DraftPlayer[] lists only if needed.
  let draft = null;
  const draftLists = async () => {
    if (draft) return draft;
    const dp = await tables.allByName('DraftPlayer');
    const arrays = [];
    for (const t of await tables.allByName('DraftPlayer[]')) {
      t.records.forEach((record, row) => {
        if (record.isEmpty) return;
        const sl = arraySlots(Object.keys(record.fields));
        arrays.push({ label: `DraftPlayer[] ${t.header.tableId} row ${row}`, table: t.header.tableId, tableName: t.name, row, record, slots: sl, before: sl.map(k => record[k]) });
      });
    }
    draft = { dp, arrays };
    return draft;
  };

  const faRefs = freeAgents ? new Set(packedRefs(freeAgents.before).refs.map(r => `${r.table}:${r.row}`)) : new Set();

  const removeFromAllTeams = (ref, oldNextYear) => {
    for (const [tIdx, info] of teamLists.entries()) {
      const nRos = info.roster ? countOccurrences(info.roster, ref) : 0;
      if (nRos > 0) {
        ops.remove(info.roster, ref);
        countDelta(teamEdits, teamTable, info.team, {
          ActiveRosterSize: -nRos,
          SalCapRosterSize: -nRos,
          SalCapNextYearRosterSize: -(oldNextYear * nRos),
        });
        for (const d of info.dc) ops.remove(d, ref, { packed: false });
      }
      if (info.ps && countOccurrences(info.ps, ref) > 0) {
        ops.remove(info.ps, ref);
      }
    }
  };

  const clearDraftPlayerRefs = async (row) => {
    const dl = await draftLists();
    for (const dpTable of dl.dp) {
      const dpRefs = [];
      dpTable.records.forEach((rec, dpRow) => {
        const d = !rec.isEmpty && decodeRef(rec.Player);
        if (d && d.table === PID && d.row === row) dpRefs.push({ table: dpTable.header.tableId, row: dpRow });
      });
      for (const dr of dpRefs) {
        for (const arr of dl.arrays) {
          if (packedRefs(arr.before).refs.some(x => x.table === dr.table && x.row === dr.row)) {
            ops.remove(arr, dr);
          }
        }
      }
    }
  };

  const seenPgids = new Set();

  // 1. Release Madden-only picks first (freeing roster spots; no dead money).
  for (const rawPgid of releaseItems) {
    const pgid = typeof rawPgid === 'object' ? rawPgid?.pgid : rawPgid;
    const where = `redraft release pgid ${pgid}`;
    if (seenPgids.has(pgid)) { errors.push(`${where}: listed twice`); continue; }
    seenPgids.add(pgid);
    const hit = ctx.playerRow(pgid);
    if (hit.error) { errors.push(`redraft release ${hit.error}`); continue; }
    const { row, record: p } = hit;
    const ref = { table: PID, row };
    const oldContractRef = decodeRef(p.Contract);
    let oldNextYear = 0;
    if (oldContractRef && contracts && oldContractRef.table === contracts.header.tableId) {
      const oc = contracts.records[oldContractRef.row];
      if (oc && !oc.isEmpty && oc.Length - oc.CurrentYear > 1) oldNextYear = 1;
    }
    removeFromAllTeams(ref, oldNextYear);
    if (freeAgents && !faRefs.has(`${ref.table}:${ref.row}`)) {
      ops.append(freeAgents, ref);
      faRefs.add(`${ref.table}:${ref.row}`);
    }
    const set = {
      TeamIndex: FREE_AGENT_TEAM,
      ContractStatus: 'FreeAgent',
      Mindset: 'FindATeam',
      WeeksWithTeam: 0,
      PLYR_DRAFTROUND: 63,
      PLYR_DRAFTPICK: 511,
      PLYR_DRAFTTEAM: 0,
    };
    const errs = fieldErrors(p, set, 'Player');
    if (errs.length) { errors.push(...errs.map(e => `${where}: ${e}`)); continue; }
    set.Contract = NO_REF;
    moves.push({ kind: 'release', pgid, row, record: p, set, contract: null });
  }

  // 2. Reassign Mu picks that Madden already drafted.
  for (const item of reassignItems) {
    const pgid = item?.pgid;
    const where = `redraft reassign pgid ${pgid}`;
    if (seenPgids.has(pgid)) { errors.push(`${where}: listed twice`); continue; }
    seenPgids.add(pgid);
    const hit = ctx.playerRow(pgid);
    if (hit.error) { errors.push(`redraft reassign ${hit.error}`); continue; }
    const { row, record: p } = hit;
    const teamInfo = teamLists.get(item.team_index);
    if (!teamInfo || !teamInfo.roster) { errors.push(`${where}: no team ${item.team_index}`); continue; }
    const ref = { table: PID, row };

    const oldContractRef = decodeRef(p.Contract);
    let oldNextYear = 0;
    let contractEdit = null;
    if (!contracts) {
      errors.push(`${where}: no PlayerContract table`);
      continue;
    }
    if (oldContractRef && oldContractRef.table === contracts.header.tableId) {
      const oc = contracts.records[oldContractRef.row];
      if (oc && !oc.isEmpty && oc.Length - oc.CurrentYear > 1) oldNextYear = 1;
      const { terms, errors: cErrs } = buildContractTerms(contracts, item.contract);
      if (cErrs.length) { errors.push(...cErrs.map(e => `${where}: ${e}`)); continue; }
      contractEdit = { table: contracts.header.tableId, row: oldContractRef.row, set: terms };
    } else {
      const alloc = allocateContract(slots, item.contract);
      if (alloc.errors.length) { errors.push(...alloc.errors.map(e => `${where}: ${e}`)); continue; }
      contractEdit = alloc.contract;
    }

    removeFromAllTeams(ref, oldNextYear);
    if (freeAgents && faRefs.has(`${ref.table}:${ref.row}`)) {
      ops.remove(freeAgents, ref);
      faRefs.delete(`${ref.table}:${ref.row}`);
    }
    await clearDraftPlayerRefs(row);

    ops.append(teamInfo.roster, ref);
    const newNextYear = contractEdit.set.Length - contractEdit.set.CurrentYear > 1 ? 1 : 0;
    countDelta(teamEdits, teamTable, teamInfo.team, {
      ActiveRosterSize: 1,
      SalCapRosterSize: 1,
      SalCapNextYearRosterSize: newNextYear,
    });

    const set = {
      TeamIndex: teamInfo.team.TeamIndex,
      ContractStatus: 'Signed',
      Mindset: 'Content',
      WeeksWithTeam: 0,
    };
    if (Number.isInteger(item.draft_round)) set.PLYR_DRAFTROUND = item.draft_round;
    if (Number.isInteger(item.draft_pick)) set.PLYR_DRAFTPICK = item.draft_pick;
    set.PLYR_DRAFTTEAM = teamInfo.team.TeamIndex + 1;
    const errs = fieldErrors(p, set, 'Player');
    if (errs.length) { errors.push(...errs.map(e => `${where}: ${e}`)); continue; }
    set.Contract = encodeRef(contractEdit.table, contractEdit.row);
    moves.push({ kind: 'reassign', pgid, row, record: p, teamIndex: teamInfo.team.TeamIndex, set, contract: contractEdit });
  }

  // 3. Sign Mu picks that Madden left undrafted.
  for (const item of signItems) {
    const pgid = item?.pgid;
    const where = `redraft sign pgid ${pgid}`;
    if (seenPgids.has(pgid)) { errors.push(`${where}: listed twice`); continue; }
    seenPgids.add(pgid);
    const hit = ctx.playerRow(pgid);
    if (hit.error) { errors.push(`redraft sign ${hit.error}`); continue; }
    const { row, record: p } = hit;
    const teamInfo = teamLists.get(item.team_index);
    if (!teamInfo || !teamInfo.roster) { errors.push(`${where}: no team ${item.team_index}`); continue; }
    if (!contracts) { errors.push(`${where}: no PlayerContract table`); continue; }
    const alloc = allocateContract(slots, item.contract);
    if (alloc.errors.length) { errors.push(...alloc.errors.map(e => `${where}: ${e}`)); continue; }
    const contractEdit = alloc.contract;
    const ref = { table: PID, row };

    removeFromAllTeams(ref, 0);
    if (freeAgents && faRefs.has(`${ref.table}:${ref.row}`)) {
      ops.remove(freeAgents, ref);
      faRefs.delete(`${ref.table}:${ref.row}`);
    }
    await clearDraftPlayerRefs(row);

    ops.append(teamInfo.roster, ref);
    const newNextYear = contractEdit.set.Length - contractEdit.set.CurrentYear > 1 ? 1 : 0;
    countDelta(teamEdits, teamTable, teamInfo.team, {
      ActiveRosterSize: 1,
      SalCapRosterSize: 1,
      SalCapNextYearRosterSize: newNextYear,
    });

    const set = {
      TeamIndex: teamInfo.team.TeamIndex,
      ContractStatus: 'Signed',
      Mindset: 'Content',
      WeeksWithTeam: 0,
    };
    if (Number.isInteger(item.draft_round)) set.PLYR_DRAFTROUND = item.draft_round;
    if (Number.isInteger(item.draft_pick)) set.PLYR_DRAFTPICK = item.draft_pick;
    set.PLYR_DRAFTTEAM = teamInfo.team.TeamIndex + 1;
    const errs = fieldErrors(p, set, 'Player');
    if (errs.length) { errors.push(...errs.map(e => `${where}: ${e}`)); continue; }
    set.Contract = encodeRef(contractEdit.table, contractEdit.row);
    moves.push({ kind: 'sign', pgid, row, record: p, teamIndex: teamInfo.team.TeamIndex, set, contract: contractEdit });
  }

  errors.push(...ops.compute().errors.map(e => `redraft: ${e}`));
  // The draft overwrite can temporarily push a team over `activeRosterMax` until a release in the same document trims
  // it back; save_writer's final-state ActiveRosterSize check is the authority for that count. The other count fields
  // (SalCapRosterSize, SalCapNextYearRosterSize) are still checked per block (audit-c1 F1, M-5000).
  const counted = countErrors(teamEdits, undefined, { activeRosterMax }).map(e => `redraft: ${e}`);
  errors.push(...(skipCountCheck ? counted.filter(e => !e.includes(' ActiveRosterSize: ')) : counted));
  const contractRecords = contracts ? contracts.records : null;
  return {
    plan: {
      playerTable: PID, teamTable: teamTable.header.tableId, moves, ops, lists: ops.lists,
      teamEdits, contractRecords, activeRosterMax, skipCountCheck,
    },
    errors,
  };
}

export function applyRedraft(plan, { skipCountCheck = plan.skipCountCheck ?? false } = {}) {
  for (const m of plan.moves) {
    if (m.contract) {
      const c = plan.contractRecords[m.contract.row];
      for (const [k, v] of Object.entries(m.contract.set)) if (c[k] !== v) c[k] = v;
    }
    for (const [k, v] of Object.entries(m.set)) m.record[k] = v;
  }
  plan.ops.apply();
  applyCounts(plan.teamEdits, { activeRosterMax: plan.activeRosterMax, skipCountCheck });
}

export async function verifyRedraft(franchise, plan) {
  const tables = moveTables(franchise);
  const bad = [];
  const players = await tables.byId(plan.playerTable);
  for (const m of plan.moves) {
    const p = players.records[m.row];
    for (const [k, v] of Object.entries(m.set)) {
      if (k === 'Contract') {
        const want = decodeRef(v);
        const got = decodeRef(p.Contract);
        if ((want?.table ?? null) !== (got?.table ?? null) || (want?.row ?? null) !== (got?.row ?? null)) {
          bad.push(`redraft pgid ${m.pgid} Contract: wrote ${v}, read ${p.Contract}`);
        }
      } else if (p[k] !== v) {
        bad.push(`redraft pgid ${m.pgid} ${k}: wrote ${v}, read ${p[k]}`);
      }
    }
  }
  return bad;
}

export function redraftSummary(plan) {
  return {
    reassigned: plan.moves.filter(m => m.kind === 'reassign').length,
    signed: plan.moves.filter(m => m.kind === 'sign').length,
    released: plan.moves.filter(m => m.kind === 'release').length,
  };
}
