// Retires active NFL players inside an open franchise, for save_writer.mjs's "retire": [pgid, ...] block
// (docs/done/RETIRE_ACTIVE_PLAN.md §2.1).
//
// Like release.mjs and list_change.mjs, it plans against the save before anything changes, applies, and verifies the
// written file:
//   * Supports FreeAgent, Signed, PracticeSquad, and Expiring players; refuses Draft and already-Retired players.
//   * If Signed, PracticeSquad, or Expiring: removes from TEAM_LISTS (Roster, PracticeSquad, etc.) and Team.DepthChart
//     slots (preserving existing holes), decrements ActiveRosterSize / SalCapRosterSize / SalCapNextYearRosterSize for
//     Roster removals, and sets PrevTeamIndex to the old TeamIndex.
//   * Removes from League.FreeAgents if present (free agents and practice-squad players are listed there).
//   * Sets ContractStatus = "Retired", TeamIndex = 32, Contract = NO_REF, PLYR_ISCAPTAIN = false,
//     IsInjuredReserve = false, TradeStatus = "None", WeeksWithTeam = 0.
import { activeNegotiations, decodeRef, NO_REF, packedRefs } from './lib.mjs';
import { FREE_AGENT_TEAM } from './release.mjs';
import {
  ACTIVE_ROSTER_CEILING, applyCounts, countDelta, countErrors, fieldErrors, fieldMismatches,
  leagueContext, ListOps, moveTables, readList, verifyListsAndCounts,
} from './sign.mjs';
import { teamLists } from './trade.mjs';

const ROSTERED_LIST = { Signed: 'Roster', PracticeSquad: 'PracticeSquad', Expiring: 'Roster' };
const RETIREABLE = new Set(['FreeAgent', ...Object.keys(ROSTERED_LIST)]);

function retireFields(oldTeamIndex, isRostered) {
  return {
    ContractStatus: 'Retired',
    TeamIndex: FREE_AGENT_TEAM,
    Contract: NO_REF,
    ...(isRostered ? { PrevTeamIndex: oldTeamIndex } : {}),
    PLYR_ISCAPTAIN: false,
    IsInjuredReserve: false,
    TradeStatus: 'None',
    WeeksWithTeam: 0,
  };
}

// Plans retiring `pgids` without changing anything: { plan, errors }.
export async function planRetire(
  franchise,
  pgids = [],
  { activeRosterMax = ACTIVE_ROSTER_CEILING, skipCountCheck = false, exclude = new Set() } = {},
) {
  const errors = [];
  const ops = new ListOps();
  if (!Array.isArray(pgids)) {
    return {
      plan: {
        playerTable: null, teamTable: null, retires: [], lists: [], teamEdits: [],
        ops, freeAgentsRemoved: 0, activeRosterMax, skipCountCheck,
      },
      errors: ['retire: must be an array of pgids'],
    };
  }

  const tables = moveTables(franchise);
  const ctx = await leagueContext(tables);
  const { playerTable, teamTable, teams, PID } = ctx;
  // A live contract negotiation left on the old team could be finished by Madden on the advance (M-4932).
  const openTalkRows = new Set(activeNegotiations(await tables.byName('PersonaNegotiation'), PID)
    .map(n => n.playerRow));
  const league = await tables.byName('League');
  const freeAgents = await readList(tables, league?.records[0]?.FreeAgents, 'League.FreeAgents');
  if (!freeAgents) errors.push('no League.FreeAgents list');
  const faRefKeys = new Set(freeAgents ? packedRefs(freeAgents.before).refs.map(r => `${r.table}:${r.row}`) : []);

  const allTeamLists = new Map();
  const allLists = [];
  const locked = [];
  for (const team of teams) {
    const tl = await teamLists(tables, team);
    allTeamLists.set(team.TeamIndex, tl);
    for (const l of tl.lists) allLists.push({ ...l, team, teamIndex: team.TeamIndex });
    for (const d of tl.depth) allLists.push({ ...d, team, teamIndex: team.TeamIndex, depth: d.position });
    locked.push(...tl.locked);
  }
  const marketing = await tables.byName('PlayerMarketingEval');
  const top = marketing && await readList(tables, marketing.records[0]?.TopMarketedPlayers, 'league TopMarketedPlayers');
  if (top) allLists.push(top);

  const retires = [];
  const seen = new Set();
  for (const pgid of pgids) {
    if (!Number.isInteger(pgid)) { errors.push(`retire pgid ${JSON.stringify(pgid)}: must be an integer`); continue; }
    if (seen.has(pgid)) { errors.push(`pgid ${pgid}: listed twice`); continue; }
    seen.add(pgid);
    if (exclude.has(pgid)) { errors.push(`pgid ${pgid}: also has field edits`); continue; }

    const hit = ctx.playerRow(pgid);
    if (hit.error) { errors.push(hit.error); continue; }
    const { row, record: p } = hit;
    const status = p.ContractStatus;
    if (status === 'Retired') { errors.push(`pgid ${pgid}: already Retired`); continue; }
    if (openTalkRows.has(row)) {
      errors.push(`pgid ${pgid}: ${p.FirstName} ${p.LastName} has an open contract negotiation; refusing to retire him`);
      continue;
    }
    if (status === 'Draft') { errors.push(`pgid ${pgid}: Draft prospect cannot retire`); continue; }
    if (!RETIREABLE.has(status)) { errors.push(`pgid ${pgid}: ContractStatus ${status} cannot retire`); continue; }

    const listKey = ROSTERED_LIST[status] ?? null;
    let team = null;
    if (listKey) {
      team = ctx.teamByIndex.get(p.TeamIndex);
      if (!team) { errors.push(`pgid ${pgid}: ${status} on team ${p.TeamIndex}, not a rostered player`); continue; }
      const home = allTeamLists.get(team.TeamIndex)?.lists.find(l => l.key === listKey);
      const hits = home ? packedRefs(home.before).refs.filter(r => r.table === PID && r.row === row) : [];
      if (hits.length !== 1) { errors.push(`pgid ${pgid}: in ${team.ShortName} ${listKey} ${hits.length} times`); continue; }
      if (decodeRef(team.FranchiseTaggedPlayer)?.row === row) {
        errors.push(`pgid ${pgid}: franchise-tagged by ${team.ShortName}`);
        continue;
      }
      if (locked.some(l => l.player?.table === PID && l.player?.row === row)) {
        errors.push(`pgid ${pgid}: locked in a depth chart`);
        continue;
      }
    } else if (p.TeamIndex !== FREE_AGENT_TEAM) {
      errors.push(`pgid ${pgid}: FreeAgent has TeamIndex ${p.TeamIndex}, expected ${FREE_AGENT_TEAM}`);
      continue;
    }

    let nextYear = false;
    const contractRef = decodeRef(p.Contract);
    if (contractRef && status === 'Signed') {
      const c = (await tables.byId(contractRef.table)).records[contractRef.row];
      nextYear = c.Length - c.CurrentYear > 1;
    }

    const set = retireFields(p.TeamIndex, Boolean(listKey));
    const fieldErrs = fieldErrors(p, set, 'Player', ['Contract']);
    if (fieldErrs.length) { errors.push(...fieldErrs.map(e => `pgid ${pgid}: ${e}`)); continue; }

    retires.push({
      pgid,
      row,
      record: p,
      status,
      listKey,
      ir: Boolean(p.IsInjuredReserve),
      teamIndex: p.TeamIndex,
      team: team?.ShortName ?? null,
      contract: contractRef,
      nextYear,
      set,
    });
  }

  const teamEdits = [];
  const retiredByRow = new Map(retires.map(r => [r.row, r]));
  for (const l of allLists) {
    const removedRefs = l.before.map(decodeRef).filter(r => r && r.table === PID && retiredByRow.has(r.row));
    if (!removedRefs.length) continue;
    if (!l.depth && !packedRefs(l.before).packed) {
      errors.push(`${l.label}: not packed from slot 0`);
      continue;
    }
    const entry = ops.op(l, { packed: !l.depth });
    entry.removed = (entry.removed ?? 0) + removedRefs.length;
    if (l.depth) entry.depth = l.depth;
    if (l.key) entry.key = l.key;
    if (l.teamIndex != null) entry.teamIndex = l.teamIndex;
    for (const r of removedRefs) ops.remove(l, r, { packed: !l.depth });

    if (l.key === 'Roster' && l.team) {
      for (const r of removedRefs) {
        const info = retiredByRow.get(r.row);
        countDelta(teamEdits, teamTable, l.team, {
          ActiveRosterSize: info.ir ? 0 : -1,
          SalCapRosterSize: info.status === 'Signed' ? -1 : 0,
          SalCapNextYearRosterSize: info.nextYear ? -1 : 0,
        });
      }
    }
  }

  let freeAgentsRemoved = 0;
  if (freeAgents) {
    const faHits = retires.filter(r => faRefKeys.has(`${PID}:${r.row}`));
    if (faHits.length) {
      if (!packedRefs(freeAgents.before).packed) {
        errors.push('League.FreeAgents: not packed from slot 0');
      } else {
        const entry = ops.op(freeAgents);
        entry.removed = (entry.removed ?? 0) + faHits.length;
        for (const r of faHits) ops.remove(freeAgents, { table: PID, row: r.row });
        freeAgentsRemoved = faHits.length;
      }
    }
  }

  errors.push(...ops.compute().errors.map(e => `retire: ${e}`));
  if (!skipCountCheck) errors.push(...countErrors(teamEdits, undefined, { activeRosterMax }).map(e => `retire: ${e}`));

  return {
    plan: {
      playerTable: PID,
      teamTable: teamTable.header.tableId,
      retires,
      ops,
      lists: ops.lists,
      teamEdits,
      freeAgentsRemoved,
      activeRosterMax,
      skipCountCheck,
    },
    errors,
  };
}

export function applyRetire(plan, { skipCountCheck = plan.skipCountCheck ?? false } = {}) {
  for (const r of plan.retires) {
    for (const [k, v] of Object.entries(r.set)) r.record[k] = v;
  }
  plan.ops.apply();
  applyCounts(plan.teamEdits, { activeRosterMax: plan.activeRosterMax, skipCountCheck });
}

// Re-reads every retired player, modified list/count, and League.FreeAgents + team Roster/PracticeSquad/DepthChart
// from `franchise` (the written file) to confirm retirement fields and absence from all active lists.
export async function verifyRetire(franchise, plan) {
  const tables = moveTables(franchise);
  const bad = [];
  const players = await tables.byId(plan.playerTable);
  const retiredRows = new Set();
  for (const r of plan.retires) {
    const p = players.records[r.row];
    if (!p || p.isEmpty || p.PresentationId !== r.pgid) {
      bad.push(`retire pgid ${r.pgid}: row ${r.row} moved`);
      continue;
    }
    retiredRows.add(r.row);
    bad.push(...fieldMismatches(p, r.set, `retire pgid ${r.pgid}`));
  }
  bad.push(...await verifyListsAndCounts(tables, plan));

  if (retiredRows.size) {
    const pid = plan.playerTable;
    const rowToPgid = new Map(plan.retires.map(r => [r.row, r.pgid]));
    const checkAbsent = (list, where) => {
      if (!list) return;
      for (const v of list.before) {
        const ref = decodeRef(v);
        if (ref && ref.table === pid && retiredRows.has(ref.row)) {
          bad.push(`retire pgid ${rowToPgid.get(ref.row)}: still present in ${where}`);
        }
      }
    };
    const league = await tables.byName('League');
    const freeAgents = await readList(tables, league?.records[0]?.FreeAgents, 'League.FreeAgents');
    checkAbsent(freeAgents, 'League.FreeAgents');
    const teamTable = await tables.byId(plan.teamTable);
    for (const team of teamTable.records) {
      if (team.isEmpty || team.TeamIndex >= FREE_AGENT_TEAM) continue;
      checkAbsent(await readList(tables, team.Roster, `${team.ShortName} Roster`), `${team.ShortName} Roster`);
      checkAbsent(await readList(tables, team.PracticeSquad, `${team.ShortName} PracticeSquad`), `${team.ShortName} PracticeSquad`);
      const dcRef = decodeRef(team.DepthChart);
      if (dcRef) {
        const dc = (await tables.byId(dcRef.table)).records[dcRef.row];
        for (const pos of Object.keys(dc.fields)) {
          if (pos === 'LockedEntries') continue;
          const a = await readList(tables, dc[pos], `${team.ShortName} depth chart ${pos}`);
          if (a?.tableName === 'Player[]') checkAbsent(a, `${team.ShortName} DepthChart ${pos}`);
        }
      }
    }
  }
  return bad;
}

// What the retire block did, for the writer's report.
export function retireSummary(plan) {
  const emptied = plan.lists.filter(l => l.depth && l.removed && l.after.every(v => !decodeRef(v))).map(l => l.label);
  return {
    retired: plan.retires.length,
    free_agent: plan.retires.filter(r => r.status === 'FreeAgent').length,
    signed: plan.retires.filter(r => r.status === 'Signed').length,
    practice_squad: plan.retires.filter(r => r.status === 'PracticeSquad').length,
    expiring: plan.retires.filter(r => r.status === 'Expiring').length,
    by_team: plan.retires
      .filter(r => r.team)
      .reduce((acc, r) => ({ ...acc, [r.team]: (acc[r.team] ?? 0) + 1 }), {}),
    lists_changed: plan.lists.filter(l => l.removed).length,
    depth_entries_removed: plan.lists.filter(l => l.depth).reduce((n, l) => n + (l.removed ?? 0), 0),
    depth_positions_emptied: emptied,
    free_agents_removed: plan.freeAgentsRemoved ?? 0,
    contracts_left_unreferenced: plan.retires.filter(r => r.contract).length,
  };
}
