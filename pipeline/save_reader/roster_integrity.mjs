// Roster invariants I1-I5 for Madden 27 franchise saves (M-3557, p5sh2-double-draft/report.md).
//
// I1: Each player appears at most once across all teams' Roster and PracticeSquad lists, counting a repeat within one list.
// I2: A player on team t's Roster has TeamIndex t and ContractStatus Signed (or Expiring during OffSeason
//     CurrentWeek <= 1 with CurrentOffseasonStage === 1, OFFSEASON_START/STAFF through RESIGN, before FA_PREP);
//     on its PracticeSquad, TeamIndex t and PracticeSquad.
// I3: Every Signed player with TeamIndex < 32 is on his own team's Roster.
// I4: ActiveRosterSize equals the Roster list length minus IR players on Roster.
// I5: A player with Draft status is on no team's list.
// I6: A live PersonaNegotiation (Type MindsetConversation, Status Active) whose Subject is a rostered player
//     (Signed/PracticeSquad/Expiring) names that player's own team as InterestedTeam (M-4949 F1: FreeAgentFrenzy
//     talks stay Active on free agents and are not contract negotiations). Madden finishes an open talk on the week advance and sets
//     Player.TeamIndex back to the negotiating team while the Roster lists stay put; a stale talk on another team
//     is exactly that latent failure (FATWINDOW week-2 block, M-4932).
import { activeNegotiations, arraySlots, decodeRef, deletedRecord, packedRefs } from './lib.mjs';
import { moveTables, readList } from './sign.mjs';

export async function checkRosterIntegrity(franchise) {
  const tables = moveTables(franchise);
  const seasonTable = await tables.byName('SeasonInfo');
  const seasonInfo = seasonTable?.records?.find(r => !r.isEmpty) ?? null;
  // Madden marks expiring-contract players Expiring on their team's Roster at OFFSEASON_START (week 0, stage 1)
  // and RESIGN (week 1, stage 1), before FA_PREP (week 2, stage 1) and FA (week 3, stage 2). In-season (or when
  // SeasonInfo is absent) Expiring on Roster still flags I2.
  const allowExpiringOnRoster = Boolean(
    seasonInfo &&
    seasonInfo.CurrentStage === 'OffSeason' &&
    Number.isInteger(seasonInfo.CurrentWeek) &&
    seasonInfo.CurrentWeek <= 1 &&
    (seasonInfo.CurrentOffseasonStage == null || seasonInfo.CurrentOffseasonStage === 1),
  );
  const teamTable = await tables.byName('Team');
  const playerTable = await tables.byName('Player');
  const pidTableId = playerTable.header.tableId;

  const playerByRow = new Map();
  playerTable.records.forEach((r, row) => {
    if (!r.isEmpty && !deletedRecord(r)) playerByRow.set(row, r);
  });

  const violations = [];
  const counts = { I1: 0, I2: 0, I3: 0, I4: 0, I5: 0, I6: 0 };
  const add = (rule, info) => {
    counts[rule] += 1;
    violations.push({ rule, ...info });
  };

  // Track every list membership per player row across all teams' Roster and PracticeSquad.
  const appearances = new Map(); // playerRow -> [{ team_index, team, list }]
  const rosterTeamsByRow = new Map(); // playerRow -> Set(team_index)

  for (const t of teamTable.records) {
    if (t.isEmpty || t.TeamIndex >= 32) continue;
    const teamIdx = t.TeamIndex;
    const teamName = t.ShortName;
    const rosterList = [];
    const psList = [];
    let irCount = 0;

    for (const [listName, refVal, outArr] of [['Roster', t.Roster, rosterList], ['PracticeSquad', t.PracticeSquad, psList]]) {
      const list = await readList(tables, refVal);
      if (!list) continue;
      for (const d of packedRefs(list.before).refs) {
        if (!d || d.table !== pidTableId) continue;
        outArr.push(d.row);
        const p = playerByRow.get(d.row);
        const pgid = p?.PresentationId ?? null;
        if (!appearances.has(d.row)) appearances.set(d.row, []);
        appearances.get(d.row).push({ team_index: teamIdx, team: teamName, list: listName });
        if (listName === 'Roster') {
          if (!rosterTeamsByRow.has(d.row)) rosterTeamsByRow.set(d.row, new Set());
          rosterTeamsByRow.get(d.row).add(teamIdx);
          if (p?.IsInjuredReserve) irCount += 1;
        }
        if (p) {
          const statusOk = listName === 'Roster'
            ? (p.ContractStatus === 'Signed' || (allowExpiringOnRoster && p.ContractStatus === 'Expiring'))
            : p.ContractStatus === 'PracticeSquad';
          if (p.TeamIndex !== teamIdx || !statusOk) {
            add('I2', {
              key: `I2:${pgid}:${teamIdx}:${listName}`,
              pgid,
              team_index: teamIdx,
              team: teamName,
              list: listName,
              message: `I2: pgid ${pgid} on ${teamName} ${listName} has TeamIndex=${p.TeamIndex} ContractStatus=${p.ContractStatus}`,
            });
          }
          if (p.ContractStatus === 'Draft') {
            add('I5', {
              key: `I5:${pgid}:${teamIdx}:${listName}`,
              pgid,
              team_index: teamIdx,
              team: teamName,
              list: listName,
              message: `I5: Draft prospect pgid ${pgid} is on ${teamName} ${listName}`,
            });
          }
        }
      }
    }

    const expectedActive = rosterList.length - irCount;
    if (t.ActiveRosterSize !== expectedActive) {
      const delta = t.ActiveRosterSize - expectedActive;
      add('I4', {
        key: `I4:${teamIdx}:${delta}`,
        team_index: teamIdx,
        team: teamName,
        active_roster_size: t.ActiveRosterSize,
        roster_length: rosterList.length,
        ir_count: irCount,
        expected_active_roster_size: expectedActive,
        delta,
        message: `I4: ${teamName} ActiveRosterSize=${t.ActiveRosterSize} != Roster length=${rosterList.length} - IR=${irCount} (${expectedActive})`,
      });
    }
  }

  for (const [row, locs] of appearances.entries()) {
    if (locs.length > 1) {
      const p = playerByRow.get(row);
      const pgid = p?.PresentationId ?? null;
      const where = locs.map(l => `${l.team} ${l.list}`).join(', ');
      add('I1', {
        key: `I1:${pgid}:${locs.length}`,
        pgid,
        count: locs.length,
        locations: locs,
        message: `I1: pgid ${pgid} appears ${locs.length} times (${where})`,
      });
    }
  }

  for (const [row, p] of playerByRow.entries()) {
    if (p.ContractStatus === 'Signed' && p.TeamIndex < 32) {
      const onTeams = rosterTeamsByRow.get(row);
      if (!onTeams || !onTeams.has(p.TeamIndex)) {
        add('I3', {
          key: `I3:${p.PresentationId}:${p.TeamIndex}`,
          pgid: p.PresentationId,
          team_index: p.TeamIndex,
          message: `I3: Signed pgid ${p.PresentationId} has TeamIndex=${p.TeamIndex} but is not on that team's Roster`,
        });
      }
    }
  }

  const negotiations = activeNegotiations(await tables.byName('PersonaNegotiation'), pidTableId);
  if (negotiations.length) {
    const teamIndexByRow = new Map();
    teamTable.records.forEach((t, row) => { if (!t.isEmpty) teamIndexByRow.set(row, t.TeamIndex); });
    for (const n of negotiations) {
      const p = playerByRow.get(n.playerRow);
      if (!p) continue;
      if (!['Signed', 'PracticeSquad', 'Expiring'].includes(p.ContractStatus)) continue;
      if (!(p.TeamIndex >= 0 && p.TeamIndex < 32)) continue;
      const teamRow = n.interestedTeam?.table === teamTable.header.tableId ? n.interestedTeam.row : null;
      const talkTeam = teamRow == null ? null : teamIndexByRow.get(teamRow) ?? null;
      if (talkTeam !== p.TeamIndex) {
        add('I6', {
          key: `I6:${p.PresentationId}:${talkTeam}:${n.row}`,
          pgid: p.PresentationId,
          team_index: talkTeam,
          player_team_index: p.TeamIndex,
          negotiation_row: n.row,
          message: `I6: pgid ${p.PresentationId} has an open contract negotiation on team ${talkTeam} but is on team ${p.TeamIndex}`,
        });
      }
    }
  }

  return { ok: violations.length === 0, counts, violations };
}
