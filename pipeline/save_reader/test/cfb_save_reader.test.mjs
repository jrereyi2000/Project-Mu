// CFB save reader: pure helpers always; the integration read runs only when a CFB save is present
// (MU_CFB_SAVE env, or JR's canonical dynasty on this PC), and never touches the original file.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync } from 'fs';
import { basename } from 'path';
import {
  CFB_READER_VERSION,
  UNASSIGNED_TEAM_INDEX,
  compareGameEntries,
  decodeWeightLbs,
  isPlayedGame,
  normalizeName,
  parseArgs,
  rankingEntryIndexFor,
  ratingFieldNames,
  readCfbSave,
  resolvePlayerCandidate,
  sumGameStats,
  summarizeTeamSchedule,
  traitFieldNames,
} from '../cfb_save_reader.mjs';

test('normalizeName strips apostrophes, spaces and case', () => {
  assert.equal(normalizeName("Trey'mane Davis"), 'treymanedavis');
  assert.equal(normalizeName("Ka'Von Franklin"), 'kavonfranklin');
  assert.equal(normalizeName('George Crawford'), 'georgecrawford');
});

test('parseArgs takes the save positionally and collects pgid/name targets', () => {
  const args = parseArgs(['DYNASTY-X', '--pgid', '780785', '--name', 'George Crawford', '--out', 'facts.json']);
  assert.equal(args.save, 'DYNASTY-X');
  assert.equal(args.out, 'facts.json');
  assert.deepEqual(args.targets, [
    { key: null, pgid: 780785, name: null },
    { key: null, pgid: null, name: 'George Crawford' },
  ]);
  assert.throws(() => parseArgs([]), /usage:/);
  assert.throws(() => parseArgs(['X', '--pgid', 'abc']), /--pgid needs an integer/);
});

test('compareGameEntries orders by season, week, game number, unresolved games last', () => {
  const g = (season_year, season_week, season_game_num) => ({ game: { season_year, season_week, season_game_num } });
  const rows = [g(2, 10, 1), { game: null }, g(2, 1, 11), g(1, 20, 0)];
  rows.sort(compareGameEntries);
  assert.deepEqual(rows.map(r => r.game && [r.game.season_year, r.game.season_week]), [[1, 20], [2, 1], [2, 10], null]);
});

test('decodeWeightLbs offsets by 160 across the schema range 0..255', () => {
  assert.equal(decodeWeightLbs(27), 187); // Franklin on DYNASTY-TEMP
  assert.equal(decodeWeightLbs(55), 215); // Davis on DYNASTY-TEMP
  assert.equal(decodeWeightLbs(160), 320); // audit-h M-4748 MED-1: 320 lb, not "unencoded"
  assert.equal(decodeWeightLbs(162), 322); // Pape Abdoulaye Sy
  assert.equal(decodeWeightLbs(182), 342); // Taj Abraham
  assert.equal(decodeWeightLbs(242), 402); // the heaviest player on DYNASTY-TEMP
  assert.equal(decodeWeightLbs(255), 415); // the schema's maximum
  assert.equal(decodeWeightLbs(256), null);
  assert.equal(decodeWeightLbs(-1), null);
  assert.equal(decodeWeightLbs(null), null);
  assert.equal(decodeWeightLbs('x'), null);
});

test('ratingFieldNames keeps *Rating attributes and falls back to a static subset', () => {
  assert.deepEqual(ratingFieldNames(['SpeedRating', 'Height', 'CarryingRating']), ['SpeedRating', 'CarryingRating']);
  assert.ok(ratingFieldNames(null).includes('SpeedRating'));
  assert.ok(ratingFieldNames([]).includes('CarryingRating'));
});

test('traitFieldNames keeps the schema PT_* flags so traits_true is populated', () => {
  assert.deepEqual(traitFieldNames(['PT_HBPOWERRECEIVING', 'SpeedRating', 'PT_UNDISCIPLINED']), ['PT_HBPOWERRECEIVING', 'PT_UNDISCIPLINED']);
  assert.deepEqual(traitFieldNames(null), []);
});

test('sumGameStats sums numeric game fields but not GAMERATING', () => {
  const totals = sumGameStats([
    { stats: { RUSHYARDS: 82, RECEIVEYARDS: 107, GAMERATING: 72 } },
    { stats: { RUSHYARDS: 156, RECEIVEYARDS: 162, GAMERATING: 88,_note: 'x' } },
  ]);
  assert.equal(totals.RUSHYARDS, 238);
  assert.equal(totals.RECEIVEYARDS, 269);
  assert.equal('GAMERATING' in totals, false);
});

test('summarizeTeamSchedule keeps the latest played season, sorted by week, and scores the record', () => {
  const g = (season_year, season_week, season_week_type, homeIdx, awayIdx, hs, as, bowl_name = null, game_status = 'HomeWon') => ({
    season_year, season_week, season_week_type, season_game_num: 0, bowl_name,
    game_status,
    home_team: { team_index: homeIdx, display_name: `T${homeIdx}` },
    away_team: { team_index: awayIdx, display_name: `T${awayIdx}` },
    home_score: hs, away_score: as,
  });
  const out = summarizeTeamSchedule([
    g(1, 1, 'RegularSeason', 9, 63, 40, 10),
    g(2, 17, 'BowlSeason1', 63, 9, 7, 19, 'Myrtle Beach Bowl'),
    g(2, 1, 'RegularSeason', 9, 63, 20, 10),
    g(2, 2, 'RegularSeason', 63, 8, 41, 27),
    // Not played yet: 0-0 AND an Unplayed status (the status owns the decision).
    g(2, 3, 'RegularSeason', 63, 8, 0, 0, null, 'Unplayed'),
  ], 63);
  assert.equal(out.season_year, 2);
  assert.deepEqual(out.record, { games: 3, wins: 1, losses: 2, ties: 0, points_for: 58, points_against: 66 });
  assert.deepEqual(out.games.map(x => x.result), ['L', 'W', 'L']);
  assert.equal(out.games[2].bowl_name, 'Myrtle Beach Bowl');
});

test('summarizeTeamSchedule ignores a future-week row with a stale prior-season score', () => {
  // audit-h M-4748 HIGH-2: the reused Week 18 CFP row keeps the previous season's 23-27 score but its
  // GameStatus is HomeScheduled, so it is not a result and must not enter the record.
  const game = (status, week, hs, as) => ({
    season_year: 2, season_week: week, season_week_type: 'BowlSeason1', season_game_num: week,
    game_status: status, bowl_name: null,
    home_team: { team_index: 63, display_name: 'UL Monroe' },
    away_team: { team_index: 9, display_name: 'Army' },
    home_score: hs, away_score: as,
  });
  const out = summarizeTeamSchedule([
    game('HomeWon', 1, 31, 21),
    game('HomeScheduled', 18, 23, 27),
    game('Unplayed', 19, 17, 24),
    game('Unscheduled', 20, 35, 31),
  ], 63);
  assert.equal(out.record.games, 1);
  assert.equal(out.season_year, 2);
  assert.deepEqual(out.games.map(x => x.season_week), [1]);
});

test('isPlayedGame reads the status, falling back to the score only with no status', () => {
  assert.equal(isPlayedGame('Unplayed', 23, 27), false);
  assert.equal(isPlayedGame('HomeScheduled', 23, 27), false);
  assert.equal(isPlayedGame('Unscheduled', 0, 0), false);
  assert.equal(isPlayedGame('HomeWon', 0, 0), true);
  assert.equal(isPlayedGame(null, 0, 0), false);
  assert.equal(isPlayedGame(null, 21, 0), true);
});

test('resolvePlayerCandidate prefers a rostered row and refuses a tie', () => {
  const sentinel = { row: 1368, teamIndex: 255, record: { TeamIndex: 255 } };
  const rostered = { row: 1685, teamIndex: 1, record: { TeamIndex: 1 } };
  // pgid 3472 on every real save: Aaron Brisker (255) and Trey Kingston (1).
  assert.equal(resolvePlayerCandidate([sentinel, rostered], 'pgid 3472').row, 1685);
  assert.equal(resolvePlayerCandidate([rostered], 'pgid 3472').row, 1685);
  assert.equal(resolvePlayerCandidate(undefined, 'pgid 9'), null);
  assert.equal(resolvePlayerCandidate([], 'pgid 9'), null);
  // Two rostered rows, or two sentinel rows with no rostered one: refuse rather than pick one.
  assert.throws(() => resolvePlayerCandidate([rostered, { row: 2000, teamIndex: 2, record: { TeamIndex: 2 } }], 'name "Austin Alexander"'),
    /name "Austin Alexander": 2 rostered players share it \(rows 1685, 2000\); refusing to pick one/);
  assert.throws(() => resolvePlayerCandidate([sentinel, { row: 3000, teamIndex: 255, record: { TeamIndex: 255 } }], 'pgid 1'),
    /pgid 1: 2 unrostered players share it/);
});

test('rankingEntryIndexFor never matches a coach entry to a player pgid', () => {
  const entries = [
    { position: 1, pgid: 500, name: 'Coach Name', player_ref: false },
    { position: 2, pgid: 897259, name: 'Ka\'Von Franklin', player_ref: true },
    { position: 3, pgid: 780785, name: "Trey'mane Davis" }, // Heisman rows carry their own Player ref
  ];
  // A coach whose PresentationId collides with a target player's is not a match (LOW-2).
  assert.equal(rankingEntryIndexFor(entries, 500), -1);
  assert.equal(rankingEntryIndexFor(entries, 897259), 1);
  assert.equal(rankingEntryIndexFor(entries, 780785), 2);
  assert.equal(rankingEntryIndexFor(entries, 999), -1);
  assert.equal(rankingEntryIndexFor(entries, null), -1);
});

const cfbSave = process.env.MU_CFB_SAVE || '/mnt/c/Users/jrere/iCloudDrive/DYNASTY-MUNIVERSE-AUTOSAVE';
const skip = existsSync(cfbSave) ? false : `no CFB save at ${cfbSave} (set MU_CFB_SAVE)`;
const saveName = basename(cfbSave);

// A team_schedule result must be a real matchup with a final score: the pre-fix reader listed
// Unplayed/Unscheduled Week 18-20 rows whose opponent resolved to null and whose score was last
// season's (audit-h M-4748 HIGH-2).
function assertRealSchedule(player) {
  const sched = player.team_schedule;
  assert.equal(sched.record.games, sched.games.length, `${player.first_name} ${player.last_name}: record.games matches the list`);
  for (const g of sched.games) {
    assert.notEqual(g.opponent, null, `${player.first_name} ${player.last_name}: W${g.season_week} has an opponent`);
    assert.notEqual(g.team_score, null, `${player.first_name} ${player.last_name}: W${g.season_week} has a team score`);
    assert.notEqual(g.opponent_score, null, `${player.first_name} ${player.last_name}: W${g.season_week} has an opponent score`);
  }
}

test('reads a CFB dynasty save: schema, reader version, cornerstones', { skip }, async () => {
  const out = await readCfbSave(cfbSave);
  assert.equal(out.game_type, 'college');
  assert.equal(out.game_year, 27);
  assert.equal(out.schema.major, 468);
  // Version-current, not a frozen number (audit-h M-4748 MED-2).
  assert.equal(out.reader_version, CFB_READER_VERSION);
  const byKey = Object.fromEntries(out.players.map(p => [p.key, p]));
  assert.equal(out.players.length, 3);
  assert.equal(byKey.crawford.found, false);

  for (const p of out.players.filter(x => x.found)) {
    assert.ok(p.card, `${p.first_name} ${p.last_name}: card`);
    assert.ok(Array.isArray(p.card.traits_true), `${p.first_name} ${p.last_name}: traits_true is an array`);
    assert.ok(Array.isArray(p.games));
    assert.ok(Array.isArray(p.rankings));
    // The TeamIndex 255 sentinel names no school (audit-h M-4748 MED-3).
    if (p.team_index === UNASSIGNED_TEAM_INDEX) {
      assert.equal(p.team, null);
      assert.equal(p.team_schedule.record.games, 0);
      assert.deepEqual(p.team_schedule.games, []);
    } else {
      assertRealSchedule(p);
    }
  }

  // The schedule line never counts a reused future-week row as played.
  assert.ok(out.schedule.played_games <= out.schedule.season_games);
  assert.ok(out.schedule.played_games >= 1);
  if (saveName === 'DYNASTY-TEMP') {
    // End-of-2028 checkpoint: 480 HomeWon + 410 AwayWon; the fake W18-20 rows are not played.
    assert.equal(out.schedule.played_games, 890);
    assert.equal(out.schedule.latest_played.season_year, 2);
    assert.equal(out.schedule.latest_played.season_week, 17);
    assert.equal(byKey.davis.found, true);
    assert.equal(byKey.davis.pgid, 780785);
    assert.equal(byKey.davis.team_index, UNASSIGNED_TEAM_INDEX);
    // HIGH-3: PT_* traits are read, not always [].
    assert.ok(byKey.davis.card.traits_true.includes('PT_UNDISCIPLINED'), `Davis traits: ${byKey.davis.card.traits_true}`);
    assert.equal(byKey.franklin.found, true);
    assert.equal(byKey.franklin.team.display_name, 'UL Monroe');
    assert.ok(byKey.franklin.card.traits_true.includes('PT_HBPOWERRECEIVING'), `Franklin traits: ${byKey.franklin.card.traits_true}`);
    assert.equal(byKey.franklin.card.height_inches, 69);
    assert.equal(byKey.franklin.card.school_year, 'Freshman');
    assert.equal(byKey.franklin.card.prospect_stars, 'TWO_STAR');
    // The immutable 2028 Week 1 line sorts first.
    assert.ok(byKey.franklin.games.length >= 1);
    assert.equal(byKey.franklin.games[0].stats.RUSHYARDS, 82);
    assert.equal(byKey.franklin.games[0].stats.RECEIVEYARDS, 107);
    assert.equal(byKey.franklin.games[0].game.away_team.display_name, 'Mississippi St');
    // HIGH-4: UL Monroe's played season is read without another target forcing a full table read.
    assert.equal(byKey.franklin.team_schedule.record.games, 14);
    assert.equal(byKey.franklin.team_schedule.record.wins, 10);
    assert.equal(byKey.franklin.team_schedule.record.losses, 4);
    if (byKey.franklin.season_stats.length === 1) {
      const s = byKey.franklin.season_stats[0].stats;
      assert.equal(byKey.franklin.games_totals.RUSHYARDS, s.RUSHYARDS);
      assert.equal(byKey.franklin.games_totals.RECEIVEYARDS, s.RECEIVEYARDS);
      assert.equal(byKey.franklin.games_totals.RUSHATTEMPTS, s.RUSHATTEMPTS);
      assert.equal(byKey.franklin.games_totals.RECEIVECATCHES, s.RECEIVECATCHES);
    }
  } else if (saveName === 'DYNASTY-MUNIVERSE-AUTOSAVE') {
    assert.equal(byKey.davis.found, true);
    assert.equal(byKey.davis.pgid, 780785);
    assert.equal(byKey.franklin.found, true);
    assert.ok(byKey.franklin.team_schedule.record.games >= 1);
    // A live autosave keeps advancing, so only the structural invariants are pinned here.
    assert.ok(out.schedule.latest_played !== null);
    assert.ok(out.schedule.played_games < out.schedule.season_games);
  } else {
    // DYNASTY-2026END (2026 season): the 2029 cornerstones are not in the save yet.
    assert.equal(byKey.davis.found, false);
    assert.equal(byKey.franklin.found, false);
    assert.ok(out.schedule.played_games >= 1);
  }
});

// HIGH-4 and MED-4 on the frozen end-of-2028 checkpoint: one target has no GameStats at all (so no
// prior full SeasonGame read can hide the missing HomeTeam/AwayTeam fields), and pgid 3472 is shared
// by a rostered player and the 255 sentinel row.
const singleTargetSkip = skip || (saveName === 'DYNASTY-TEMP' ? false : `only run against DYNASTY-TEMP (this save is ${saveName})`);

test('reads one target with no GameStats and resolves a shared pgid to the rostered row', { skip: singleTargetSkip }, async () => {
  const out = await readCfbSave(cfbSave, [
    { key: 'ulm_backup', pgid: 30629, name: null },
    { key: 'shared_pgid', pgid: 3472, name: null },
  ]);
  const byKey = Object.fromEntries(out.players.map(p => [p.key, p]));
  // David Applewhite, UL Monroe, 0 GameStats: his team's season must still read.
  assert.equal(byKey.ulm_backup.found, true);
  assert.equal(byKey.ulm_backup.team.display_name, 'UL Monroe');
  assert.equal(byKey.ulm_backup.team_schedule.season_year, 2);
  assert.equal(byKey.ulm_backup.team_schedule.record.games, 14);
  // pgid 3472: Trey Kingston (rostered), never Aaron Brisker (TeamIndex 255).
  assert.equal(byKey.shared_pgid.found, true);
  assert.equal(byKey.shared_pgid.first_name, 'Trey');
  assert.equal(byKey.shared_pgid.last_name, 'Kingston');
  assert.equal(byKey.shared_pgid.team_index, 1);
});
