// Phone-sim facts ingest: cfb_save_reader JSON -> canon facts_week records
// (docs/in_progress/PHONE_SIM_PLAN.md §2.4). The program never opens a save;
// it reads the reader's JSON (pipeline/save_reader/cfb_save_reader.mjs).

import fs from 'node:fs';
import path from 'node:path';
import { createHash } from 'node:crypto';
import { PhoneSimError, newId, weekId, validateRecord, parseWeekId } from './model.mjs';

/** Team indexes the save uses as placeholders (no real team). */
export const PLACEHOLDER_TEAM_INDEXES = Object.freeze([255]);
export const PLACEHOLDER_TEAM_NOTE = 'placeholder — infer nothing';

/**
 * Field flags. `when(line)` decides whether the flag applies to a game line.
 * - RECEIVEYARDSAFTER is `suspect` when it exceeds RECEIVEYARDS (S7: 169 > 162).
 * - DOWNSPLAYED is always `no_denominator` (a count with no team-plays total).
 * @type {Readonly<Record<string, {flag:'suspect'|'no_denominator', when:(line:object)=>boolean, why:string}>>}
 */
export const FIELD_FLAGS = Object.freeze({
  RECEIVEYARDSAFTER: Object.freeze({
    flag: 'suspect',
    when: (l) => typeof l.RECEIVEYARDSAFTER === 'number' && typeof l.RECEIVEYARDS === 'number' && l.RECEIVEYARDSAFTER > l.RECEIVEYARDS,
    why: 'yards after catch exceed receiving yards',
  }),
  DOWNSPLAYED: Object.freeze({
    flag: 'no_denominator',
    when: () => true,
    why: 'a count of downs with no team-plays denominator: no snap share',
  }),
});

/** Flags for one game line: {FIELD: 'suspect'|'no_denominator'}. @param {object} line */
export function flagsFor(line) {
  const out = {};
  for (const [field, f] of Object.entries(FIELD_FLAGS)) if (f.when(line)) out[field] = f.flag;
  return out;
}

/** sha256 hex of a file's bytes. @param {string} p */
export function sha256File(p) {
  return createHash('sha256').update(fs.readFileSync(p)).digest('hex');
}

const num = (v) => (typeof v === 'number' && Number.isFinite(v) ? v : 0);

/** Per-game derived values (arithmetic on the row only). @param {object} line */
export function deriveGame(line) {
  return {
    scrimmage_yds: num(line.RUSHYARDS) + num(line.RECEIVEYARDS),
    touches: num(line.RUSHATTEMPTS) + num(line.RECEIVECATCHES),
    total_tds: num(line.RUSHTDS) + num(line.RECEIVETDS),
  };
}

/**
 * Season-to-date over this and earlier lines of the same season: numeric
 * fields summed, `*LONGEST` as a max, GAMERATING left out (not additive),
 * plus games, scrimmage_yds, touches, total_tds.
 * @param {object[]} lines
 */
export function seasonToDate(lines) {
  const out = { games: lines.length };
  for (const l of lines) {
    for (const [k, v] of Object.entries(l)) {
      if (typeof v !== 'number' || k === 'GAMERATING') continue;
      if (k.endsWith('LONGEST')) out[k] = Math.max(out[k] ?? 0, v);
      else out[k] = (out[k] ?? 0) + v;
    }
    const d = deriveGame(l);
    out.scrimmage_yds = (out.scrimmage_yds ?? 0) + d.scrimmage_yds;
    out.touches = (out.touches ?? 0) + d.touches;
    out.total_tds = (out.total_tds ?? 0) + d.total_tds;
  }
  return out;
}

/** Normalise absences: "injury" -> {field:'injury', value:'none_recorded'}. */
export function normaliseAbsences(absences) {
  if (!absences) return [];
  const list = typeof absences === 'string' ? absences.split(',') : absences;
  return list.map((a) => {
    if (typeof a === 'string') {
      const field = a.trim();
      if (!field) throw new PhoneSimError('BAD_ARGS', 'empty absence field');
      return { field, value: 'none_recorded' };
    }
    if (a && typeof a.field === 'string') return { field: a.field, value: a.value ?? 'none_recorded' };
    throw new PhoneSimError('BAD_ARGS', `bad absence ${JSON.stringify(a)}`);
  });
}

function placeholderTeam(team, teamIndex) {
  const idx = team?.team_index ?? teamIndex;
  return team == null || idx == null || PLACEHOLDER_TEAM_INDEXES.includes(idx);
}

/**
 * Read a cfb_save_reader snapshot and build one canon facts_week per game
 * week of the matching player (several rows for the same game — offense and
 * defense tables — are merged into one `line`). Week ids come from each game
 * row's own `season_year` + `seasonYearBase` and `season_week`, never from
 * `schedule.latest_played`.
 *
 * Records are returned, not stored: pass them to addFacts().
 *
 * @param {string} snapshotPath reader JSON file
 * @param {object} o
 * @param {string} o.player        store slug, e.g. "franklin"
 * @param {number} [o.pgid]        the player's pgid in the save; read from o.stateFile's player.pgid_in_canonical_save when absent
 * @param {string} [o.stateFile]
 * @param {number} o.seasonYearBase config season_year_base (2026)
 * @param {Array<string|{field:string,value?:string}>|string} [o.absences] e.g. ['injury','portal','coach_trust']
 * @param {string[]} [o.weeks]     keep only these week ids
 * @param {string} [o.file]        path to record in `file` (default: snapshotPath as given)
 * @param {string} [o.by]          default "facts:<basename>"
 * @param {Date} [o.now]
 * @returns {object[]} facts_week records sorted by week
 */
export function ingestFacts(snapshotPath, o) {
  const { player, seasonYearBase } = o ?? {};
  if (typeof player !== 'string' || !player) throw new PhoneSimError('BAD_ARGS', 'ingestFacts: player is required');
  if (!Number.isInteger(seasonYearBase)) throw new PhoneSimError('BAD_ARGS', 'ingestFacts: seasonYearBase (integer) is required');
  let pgid = o.pgid;
  if (pgid == null && o.stateFile) pgid = JSON.parse(fs.readFileSync(o.stateFile, 'utf8'))?.player?.pgid_in_canonical_save;
  if (pgid == null) throw new PhoneSimError('BAD_ARGS', 'ingestFacts: pgid is required (or a stateFile with player.pgid_in_canonical_save)');

  const sha256 = sha256File(snapshotPath);
  const snap = JSON.parse(fs.readFileSync(snapshotPath, 'utf8'));
  if (!Array.isArray(snap?.players)) throw new PhoneSimError('BAD_SNAPSHOT', `${snapshotPath}: no players[] (not a cfb_save_reader file?)`);
  const p = snap.players.find((x) => x && x.pgid === pgid);
  if (!p) throw new PhoneSimError('NO_GAME', `${player} (pgid ${pgid}): not in snapshot — no game recorded`);
  if (p.found === false || !Array.isArray(p.games) || p.games.length === 0) {
    throw new PhoneSimError('NO_GAME', `${player} (pgid ${pgid}): no game recorded in ${path.basename(snapshotPath)}`);
  }

  const teamIsPlaceholder = placeholderTeam(p.team, p.team_index);
  const absences = normaliseAbsences(o.absences);
  const createdAt = (o.now ?? new Date()).toISOString();
  const by = o.by ?? `facts:${path.basename(snapshotPath)}`;

  // Group rows by game (season_year, season_week).
  const groups = new Map();
  for (const row of p.games) {
    const g = row?.game;
    if (!g || !Number.isInteger(g.season_year) || !Number.isInteger(g.season_week)) {
      throw new PhoneSimError('BAD_SNAPSHOT', `${player}: a game row has no resolved game (season_year/season_week)`);
    }
    const wk = weekId(seasonYearBase + g.season_year, g.season_week);
    if (!groups.has(wk)) groups.set(wk, { wk, game: g, opponent: row.opponent ?? null, rows: [] });
    groups.get(wk).rows.push(row);
  }
  const sorted = [...groups.values()].sort((a, b) => (a.wk < b.wk ? -1 : 1));

  const out = [];
  const bySeason = new Map();
  for (const grp of sorted) {
    const line = Object.assign({}, ...grp.rows.map((r) => r.stats ?? {}));
    const seasonKey = grp.game.season_year;
    const prior = bySeason.get(seasonKey) ?? [];
    prior.push(line);
    bySeason.set(seasonKey, prior);
    if (o.weeks && !o.weeks.includes(grp.wk)) continue;
    const rec = {
      id: newId('facts_week'),
      kind: 'facts_week',
      player,
      week: grp.wk,
      canon: 'canon',
      origin: 'facts',
      by,
      created_at: createdAt,
      approval: null,
      supersedes: null,
      note: null,
      file: o.file ?? snapshotPath,
      reader: snap.reader ?? null,
      reader_version: snap.reader_version ?? null,
      sha256,
      pgid,
      tables: grp.rows.map((r) => r.table ?? r.kind ?? null),
      team: teamIsPlaceholder ? null : p.team,
      team_note: teamIsPlaceholder ? PLACEHOLDER_TEAM_NOTE : null,
      jersey_num: p.jersey_num ?? null,
      age: p.age ?? null,
      game: { ...grp.game },
      opponent: grp.opponent,
      line,
      derived: { ...deriveGame(line), season_to_date: seasonToDate(prior) },
      flags: flagsFor(line),
      absences,
    };
    validateRecord(rec);
    out.push(rec);
  }
  return out;
}

function sameContent(a, b) {
  return JSON.stringify(a.line) === JSON.stringify(b.line) && JSON.stringify(a.game) === JSON.stringify(b.game)
    && JSON.stringify(a.absences) === JSON.stringify(b.absences);
}

/**
 * Store facts_week records idempotently.
 * - no facts for that week yet: appended;
 * - same sha256 for the week: no-op (skipped, reason 'same_sha');
 * - different file but identical line/game/absences: no-op (reason
 *   'same_content') — a later snapshot repeats earlier weeks;
 * - different content: refused (FACTS_CONFLICT) unless o.supersede, which
 *   needs o.note and appends a new record with `supersedes`.
 * Every check is made before anything is written.
 * @param {import('./store.mjs').Store} store
 * @param {object[]} weeks facts_week records from ingestFacts
 * @param {{supersede?:boolean, note?:string}} [o]
 * @returns {{added:object[], skipped:Array<{week:string,id:string,reason:string}>}}
 */
export function addFacts(store, weeks, o = {}) {
  return store.withLock(() => {
    const plan = [];
    const skipped = [];
    for (const rec of weeks) {
      const existing = store.latestFacts(rec.week);
      if (!existing) { plan.push(rec); continue; }
      if (existing.sha256 === rec.sha256) { skipped.push({ week: rec.week, id: existing.id, reason: 'same_sha' }); continue; }
      if (sameContent(existing, rec)) { skipped.push({ week: rec.week, id: existing.id, reason: 'same_content' }); continue; }
      if (!o.supersede) {
        throw new PhoneSimError('FACTS_CONFLICT',
          `${rec.week}: facts already recorded from ${existing.file} (sha ${existing.sha256.slice(0, 12)}); a different file needs supersede with a note`);
      }
      if (!o.note) throw new PhoneSimError('BAD_ARGS', `${rec.week}: supersede needs a note`);
      plan.push({ ...rec, supersedes: existing.id, note: o.note });
    }
    const added = plan.map((rec) => store.append(rec));
    return { added, skipped };
  });
}

/**
 * Short facts strip (Markdown) for a facts_week record.
 * @param {object|null} f
 * @returns {string}
 */
export function formatFactsStrip(f) {
  if (!f) return '_No facts recorded for this week._';
  const g = f.game ?? {};
  const home = g.home_team?.display_name ?? '?';
  const away = g.away_team?.display_name ?? '?';
  const l = f.line ?? {};
  const d = f.derived ?? {};
  const s = d.season_to_date ?? {};
  const out = [];
  const { year, week } = parseWeekId(f.week);
  out.push(`**${year} Week ${week}** — ${away} ${g.away_score ?? '?'} at ${home} ${g.home_score ?? '?'}` +
    `${g.game_status ? ` (${g.game_status})` : ''}`);
  if (Array.isArray(g.home_quarters) && Array.isArray(g.away_quarters)) {
    out.push(`Quarters: ${away} ${g.away_quarters.join('·')} / ${home} ${g.home_quarters.join('·')}`);
  }
  out.push(f.team ? `Team: ${f.team.display_name}` : `Team: none (${f.team_note ?? PLACEHOLDER_TEAM_NOTE})`);
  const parts = Object.entries(l).filter(([, v]) => typeof v === 'number').map(([k, v]) => `${k} ${v}`);
  out.push(`Line: ${parts.join(', ')}`);
  out.push(`Derived: ${d.scrimmage_yds ?? 0} scrimmage yds on ${d.touches ?? 0} touches, ${d.total_tds ?? 0} total TD`);
  if (s.games) {
    out.push(`Season to date: ${s.games} GP, ${s.RUSHATTEMPTS ?? 0}-${s.RUSHYARDS ?? 0} rush, ` +
      `${s.RECEIVECATCHES ?? 0}-${s.RECEIVEYARDS ?? 0} rec, ${s.scrimmage_yds ?? 0} scrimmage, ${s.total_tds ?? 0} TD`);
  }
  const flags = Object.entries(f.flags ?? {});
  if (flags.length) out.push(`Flags: ${flags.map(([k, v]) => `${k} ${v}${FIELD_FLAGS[k] ? ` (${FIELD_FLAGS[k].why})` : ''}`).join('; ')}`);
  if ((f.absences ?? []).length) out.push(`Recorded absences: ${f.absences.map((a) => `${a.field}=${a.value}`).join(', ')}`);
  out.push(`Source: ${f.file} (sha256 ${String(f.sha256).slice(0, 12)})`);
  return out.map((x) => `- ${x}`).join('\n');
}
