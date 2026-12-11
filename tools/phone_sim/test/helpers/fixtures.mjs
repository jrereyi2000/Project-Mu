// Synthetic fixtures for phone-sim tests. Everything lives in a temp dir.
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { makeRecord, threadId } from '../../lib/model.mjs';

export function tmpDir(tag = 'phone-sim-') {
  return fs.mkdtempSync(path.join(os.tmpdir(), tag));
}

export const PLAYER = 'franklin';

export function person(slug, extra = {}) {
  return makeRecord('person', {
    player: PLAYER, origin: 'import', by: 'import:test', canon: 'canon',
    slug, name: extra.name ?? slug, person_kind: 'cast', tag: 'FIXED-JR', profile_ref: null, profile_text: null, handle: null, followers: null,
    ...extra,
  });
}

export function thread(personSlug, channel = 'imessage', extra = {}) {
  return makeRecord('thread', {
    id: threadId(PLAYER, channel, personSlug), player: PLAYER, origin: 'import', by: 'import:test', canon: 'canon',
    channel, person: personSlug, session: null, status: 'active', opened_week: null, ...extra,
  });
}

export function message(tid, seq, extra = {}) {
  return makeRecord('message', {
    player: PLAYER, week: '2028-W02', origin: 'agent', by: 'test-model (test)',
    thread: tid, seq, author: 'person', in_world_at: null, message_kind: 'text', body: `hi ${seq}`, inline: false,
    ...extra,
  });
}

export function post(account, body, extra = {}) {
  return makeRecord('post', {
    player: PLAYER, week: '2028-W02', origin: 'agent', by: 'test-model (test)',
    account, in_world_at: 'Sat 8:00 PM', body, engagement: null, reply_to: null, ...extra,
  });
}

export function candidate(text, extra = {}) {
  return makeRecord('candidate', {
    player: PLAYER, week: '2028-W02', origin: 'agent', by: 'test-model (test)', type: 'open_thread', text, refs: [], ...extra,
  });
}

function game(seasonWeek, extra = {}) {
  return {
    season_year: 2, season_week_type: 'RegularSeason', season_week: seasonWeek, season_game_num: 10 + seasonWeek,
    home_team: { team_index: 94, display_name: 'Tulane' },
    away_team: { team_index: 63, display_name: 'UL Monroe' },
    home_score: 27, away_score: 41, home_score_ot: 0, away_score_ot: 0,
    home_quarters: [14, 10, 3, 0], away_quarters: [0, 14, 14, 13],
    game_status: 'AwayWon', is_simmed: false, ...extra,
  };
}

/**
 * A small snapshot shaped like cfb_save_reader output. Franklin (pgid 1)
 * has weeks 1 and 2; week 2 has YAC 169 > rec yds 162. Davis (pgid 2) is
 * found with no games on placeholder team 255; Crawford is found:false.
 */
export function syntheticSnapshot(o = {}) {
  return {
    reader: 'cfb_save_reader', reader_version: 1, source_file: 'SYNTH', game_year: 27, game_type: 'college', schema: null,
    schedule: { season_game_tables: 1, season_games: 10, played_games: 4,
      latest_played: { season_year: 2, season_week_type: 'NationalChampionship', season_week: 20, season_game_num: 0 } },
    players: [
      {
        key: 'franklin', found: true, pgid: 1, first_name: 'Ka\'Von', last_name: 'Franklin', position: 'HB', overall: 84,
        team_index: o.franklinTeamIndex ?? 63,
        team: { team_index: o.franklinTeamIndex ?? 63, display_name: o.franklinTeamIndex === 255 ? 'FCS East' : 'UL Monroe' },
        jersey_num: 22, age: 18,
        games: [
          { kind: 'offense', table: 'GameOffensiveStats',
            stats: { RUSHATTEMPTS: 14, RUSHYARDS: 82, RUSHTDS: 0, RUSHLONGEST: 20, RECEIVECATCHES: 5, RECEIVEYARDS: 107, RECEIVETDS: 1,
              RECEIVELONGEST: 62, RECEIVEYARDSAFTER: 65, DOWNSPLAYED: 39, GAMERATING: 72, ...(o.week1Stats ?? {}) },
            game: game(1, { home_team: { team_index: 63, display_name: 'UL Monroe' }, away_team: { team_index: 53, display_name: 'Mississippi St' },
              home_score: 10, away_score: 20, home_quarters: [0, 7, 3, 0], away_quarters: [3, 7, 0, 10], game_status: 'AwayWon' }),
            opponent: { team_index: 53, display_name: 'Mississippi St' } },
          { kind: 'offense', table: 'GameOffensiveStats',
            stats: { RUSHATTEMPTS: 20, RUSHYARDS: 156, RUSHTDS: 1, RUSHLONGEST: 25, RECEIVECATCHES: 6, RECEIVEYARDS: 162, RECEIVETDS: 2,
              RECEIVELONGEST: 75, RECEIVEYARDSAFTER: 169, DOWNSPLAYED: 60, GAMERATING: 100 },
            game: game(2), opponent: { team_index: 94, display_name: 'Tulane' } },
        ],
        season_stats: [],
      },
      { key: 'davis', found: true, pgid: 2, team_index: 255, team: { team_index: 255, display_name: 'FCS East' }, games: [], season_stats: [] },
      { key: 'crawford', found: false, pgid: 3, name: 'George Crawford', games: [], season_stats: [] },
    ],
  };
}

export function writeJson(p, obj) {
  fs.mkdirSync(path.dirname(p), { recursive: true });
  fs.writeFileSync(p, `${JSON.stringify(obj, null, 2)}\n`);
  return p;
}
