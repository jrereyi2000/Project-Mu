// Phone-sim data model: record kinds, the shared Base fields, canon states,
// ids, and record validation. Source: docs/in_progress/PHONE_SIM_PLAN.md §2.3.

import { randomBytes } from 'node:crypto';
import { tierFor } from './rules.mjs';

/** An error with a stable machine-readable `code` (e.g. PLAYER_LINE_NOT_JR). */
export class PhoneSimError extends Error {
  /** @param {string} code @param {string} message @param {object} [extra] */
  constructor(code, message, extra) {
    super(message);
    this.name = 'PhoneSimError';
    this.code = code;
    if (extra) Object.assign(this, extra);
  }
}

/** Record kinds (§2.3). */
export const KINDS = Object.freeze([
  'person', 'thread', 'message', 'post', 'facts_week', 'profile_move', 'candidate', 'approval', 'ruling',
]);
/** Canon states. draft -> proposed (in a packet) -> canon | vetoed (only via approval). */
export const CANON_STATES = Object.freeze(['draft', 'proposed', 'canon', 'vetoed']);
export const ORIGINS = Object.freeze(['jr', 'agent', 'import', 'facts']);
export const CHANNELS = Object.freeze(['imessage', 'ig']);
export const PERSON_KINDS = Object.freeze(['cast', 'generated', 'account', 'brand']);
export const PERSON_TAGS = Object.freeze(['FIXED-JR', 'CANON-SPEC', 'INVENTED-DRAFT']);
export const THREAD_STATUSES = Object.freeze(['active', 'dormant', 'closed']);
export const MESSAGE_AUTHORS = Object.freeze(['player', 'person']);
export const MESSAGE_KINDS = Object.freeze(['text', 'voice_note', 'tapback', 'photo', 'system']);
export const CANDIDATE_TYPES = Object.freeze([
  'new_person', 'status_change', 'named_moment', 'promise', 'feud', 'milestone', 'open_thread',
]);
export const DECISIONS = Object.freeze(['approve', 'veto', 'edit']);
/** Kinds whose `week` may be null (everything else needs a week id). */
export const WEEKLESS_KINDS = Object.freeze(['person', 'thread', 'approval', 'ruling']);

/**
 * @typedef {{
 *   id: string, kind: string, player: string, week: string|null,
 *   canon: 'draft'|'proposed'|'canon'|'vetoed',
 *   origin: 'jr'|'agent'|'import'|'facts', by: string, created_at: string,
 *   approval: string|null, supersedes: string|null, note: string|null
 * }} Base
 */

const WEEK_RE = /^\d{4}-W\d{2}$/;

/**
 * New record id: `${kind}_${Date.now().toString(36)}_${8 hex}`. (The plan
 * says rand4; 8 random hex chars are used so two writers appending hundreds of
 * records in the same millisecond cannot collide.)
 * @param {string} kind
 * @returns {string}
 */
export function newId(kind) {
  if (!KINDS.includes(kind)) throw new PhoneSimError('BAD_KIND', `unknown record kind "${kind}"`);
  return `${kind}_${Date.now().toString(36)}_${randomBytes(4).toString('hex')}`;
}

/**
 * Thread id: "<player>:<channel>:<person>". One per person per channel.
 * @param {string} player @param {string} channel @param {string} person
 */
export function threadId(player, channel, person) {
  for (const [k, v] of [['player', player], ['channel', channel], ['person', person]]) {
    if (typeof v !== 'string' || !v || v.includes(':')) {
      throw new PhoneSimError('BAD_THREAD_ID', `threadId: ${k} must be a non-empty string without ':' (got ${JSON.stringify(v)})`);
    }
  }
  if (!CHANNELS.includes(channel)) throw new PhoneSimError('BAD_THREAD_ID', `threadId: channel must be one of ${CHANNELS.join('|')}`);
  return `${player}:${channel}:${person}`;
}

/**
 * Split a thread id into its parts.
 * @param {string} id
 * @returns {{player:string,channel:string,person:string}}
 */
export function parseThreadId(id) {
  const parts = String(id).split(':');
  if (parts.length !== 3) throw new PhoneSimError('BAD_THREAD_ID', `not a thread id: ${id}`);
  return { player: parts[0], channel: parts[1], person: parts[2] };
}

/**
 * Week id: weekId(2028, 2) === "2028-W02".
 * @param {number} calendarYear @param {number} week
 */
export function weekId(calendarYear, week) {
  if (!Number.isInteger(calendarYear) || calendarYear < 1000 || calendarYear > 9999) {
    throw new PhoneSimError('BAD_WEEK', `weekId: bad calendar year ${calendarYear}`);
  }
  if (!Number.isInteger(week) || week < 0 || week > 99) throw new PhoneSimError('BAD_WEEK', `weekId: bad week ${week}`);
  return `${calendarYear}-W${String(week).padStart(2, '0')}`;
}

/**
 * Parse a week id.
 * @param {string} id
 * @returns {{year:number, week:number}}
 */
export function parseWeekId(id) {
  if (!WEEK_RE.test(String(id))) throw new PhoneSimError('BAD_WEEK', `not a week id: ${id}`);
  return { year: Number(id.slice(0, 4)), week: Number(id.slice(6)) };
}

/** True for a well-formed week id. @param {unknown} id */
export function isWeekId(id) {
  return typeof id === 'string' && WEEK_RE.test(id);
}

/**
 * Build a record with Base defaults filled in (id, canon 'draft',
 * created_at now, approval/supersedes/note null), then validate it.
 * @param {string} kind
 * @param {object} fields must include player and origin/by; week where the kind needs one
 * @returns {object}
 */
export function makeRecord(kind, fields) {
  const rec = {
    id: fields.id ?? newId(kind),
    kind,
    player: fields.player,
    week: fields.week ?? null,
    canon: fields.canon ?? 'draft',
    origin: fields.origin,
    by: fields.by,
    created_at: fields.created_at ?? new Date().toISOString(),
    approval: fields.approval ?? null,
    supersedes: fields.supersedes ?? null,
    note: fields.note ?? null,
    ...fields,
  };
  rec.kind = kind;
  if (kind === 'message' && rec.inline === undefined) rec.inline = false;
  validateRecord(rec);
  return rec;
}

function fail(rec, msg) {
  throw new PhoneSimError('INVALID_RECORD', `invalid ${rec?.kind ?? 'record'} ${rec?.id ?? ''}: ${msg}`.replace(/\s+:/, ':'));
}
const isStr = (v) => typeof v === 'string' && v.length > 0;
const isStrOrNull = (v) => v === null || typeof v === 'string';
const isObj = (v) => v !== null && typeof v === 'object' && !Array.isArray(v);
function need(rec, field, ok, desc) {
  if (!ok(rec[field])) fail(rec, `field "${field}" must be ${desc} (got ${JSON.stringify(rec[field])})`);
}
function oneOf(list) {
  return [(v) => list.includes(v), `one of ${list.join('|')}`];
}

/**
 * Validate a record: Base fields plus the kind's own fields. Throws
 * PhoneSimError('INVALID_RECORD') on the first missing or invalid field.
 * Unknown extra fields are allowed (importers carry source keys).
 * @param {object} rec
 * @returns {true}
 */
export function validateRecord(rec) {
  if (!isObj(rec)) throw new PhoneSimError('INVALID_RECORD', 'record must be an object');
  need(rec, 'kind', ...oneOf(KINDS));
  need(rec, 'id', isStr, 'a non-empty string');
  need(rec, 'player', (v) => isStr(v) && !v.includes(':') && !v.includes('/'), 'a player slug');
  if (WEEKLESS_KINDS.includes(rec.kind)) need(rec, 'week', (v) => v === null || isWeekId(v), 'a week id like 2028-W02 or null');
  else need(rec, 'week', isWeekId, 'a week id like 2028-W02');
  need(rec, 'canon', ...oneOf(CANON_STATES));
  need(rec, 'origin', ...oneOf(ORIGINS));
  need(rec, 'by', isStr, 'a non-empty string');
  need(rec, 'created_at', (v) => isStr(v) && !Number.isNaN(Date.parse(v)), 'an ISO timestamp');
  need(rec, 'approval', isStrOrNull, 'a string or null');
  need(rec, 'supersedes', isStrOrNull, 'a string or null');
  need(rec, 'note', isStrOrNull, 'a string or null');
  if (rec.supersedes !== null && rec.supersedes === rec.id) fail(rec, 'a record cannot supersede itself');

  switch (rec.kind) {
    case 'person':
      need(rec, 'slug', (v) => isStr(v) && !v.includes(':'), 'a slug without ":"');
      need(rec, 'name', isStr, 'a non-empty string');
      if (!PERSON_KINDS.includes(rec.person_kind)) fail(rec, `field "person_kind" must be one of ${PERSON_KINDS.join('|')} (got ${JSON.stringify(rec.person_kind)})`);
      need(rec, 'tag', ...oneOf(PERSON_TAGS));
      for (const f of ['profile_ref', 'profile_text', 'handle']) if (f in rec) need(rec, f, isStrOrNull, 'a string or null');
      if ('followers' in rec) need(rec, 'followers', (v) => v === null || (Number.isInteger(v) && v >= 0), 'a non-negative integer or null');
      if ('sender_kind' in rec) need(rec, 'sender_kind', isStrOrNull, 'a string or null');
      break;
    case 'thread': {
      need(rec, 'channel', ...oneOf(CHANNELS));
      need(rec, 'person', (v) => isStr(v) && !v.includes(':'), 'a person slug');
      need(rec, 'status', ...oneOf(THREAD_STATUSES));
      const want = `${rec.player}:${rec.channel}:${rec.person}`;
      if (rec.id !== want) fail(rec, `thread id must be "${want}"`);
      need(rec, 'session', (v) => v === null || v === undefined || isObj(v), 'an object or null');
      if ('opened_week' in rec) need(rec, 'opened_week', (v) => v === null || isWeekId(v), 'a week id or null');
      break;
    }
    case 'message':
      need(rec, 'thread', (v) => isStr(v) && v.split(':').length === 3, 'a thread id');
      if (rec.thread.split(':')[0] !== rec.player) fail(rec, 'message thread belongs to another player');
      need(rec, 'seq', (v) => Number.isInteger(v) && v >= 0, 'a non-negative integer');
      need(rec, 'author', ...oneOf(MESSAGE_AUTHORS));
      if (!MESSAGE_KINDS.includes(rec.message_kind)) fail(rec, `field "message_kind" must be one of ${MESSAGE_KINDS.join('|')} (got ${JSON.stringify(rec.message_kind)})`);
      need(rec, 'body', (v) => typeof v === 'string', 'a string');
      need(rec, 'inline', (v) => typeof v === 'boolean', 'a boolean');
      if ('in_world_at' in rec) need(rec, 'in_world_at', isStrOrNull, 'a string or null');
      break;
    case 'post':
      need(rec, 'account', isStr, 'a person slug');
      need(rec, 'body', (v) => typeof v === 'string', 'a string');
      if ('in_world_at' in rec) need(rec, 'in_world_at', isStrOrNull, 'a string or null');
      if ('engagement' in rec) need(rec, 'engagement', (v) => v === null || isObj(v), 'an object or null');
      if ('reply_to' in rec) need(rec, 'reply_to', isStrOrNull, 'a string or null');
      break;
    case 'facts_week':
      if (rec.canon !== 'canon') fail(rec, 'facts are never draft: canon must be "canon"');
      if (rec.origin !== 'facts') fail(rec, 'facts_week origin must be "facts"');
      need(rec, 'file', isStr, 'the facts file path');
      need(rec, 'sha256', (v) => typeof v === 'string' && /^[0-9a-f]{64}$/.test(v), 'a sha256 hex digest');
      need(rec, 'game', isObj, 'an object');
      need(rec, 'line', isObj, 'an object');
      need(rec, 'derived', isObj, 'an object');
      need(rec, 'flags', isObj, 'an object');
      need(rec, 'absences', Array.isArray, 'an array');
      for (const a of rec.absences) if (!isObj(a) || !isStr(a.field) || !isStr(a.value)) fail(rec, 'absences must be [{field, value}]');
      break;
    case 'profile_move':
      need(rec, 'followers_ig', (v) => Number.isInteger(v) && v >= 0, 'a non-negative integer');
      need(rec, 'tier', (v) => Number.isInteger(v) && v >= 0 && v <= 4, 'a tier 0..4');
      if (rec.tier !== tierFor(rec.followers_ig)) fail(rec, `tier ${rec.tier} does not match ${rec.followers_ig} followers (tier ${tierFor(rec.followers_ig)})`);
      need(rec, 'reasons', (v) => Array.isArray(v) && v.every((r) => typeof r === 'string'), 'an array of strings');
      break;
    case 'candidate':
      need(rec, 'type', ...oneOf(CANDIDATE_TYPES));
      need(rec, 'text', isStr, 'a non-empty string');
      need(rec, 'refs', (v) => Array.isArray(v) && v.every((r) => typeof r === 'string'), 'an array of record ids');
      break;
    case 'approval':
      need(rec, 'decided_by', (v) => v === 'jr', '"jr"');
      need(rec, 'decision', ...oneOf(DECISIONS));
      need(rec, 'items', (v) => Array.isArray(v) && v.every(isStr), 'an array of record ids');
      need(rec, 'board_ref', isStrOrNull, 'a string or null');
      need(rec, 'chat_note', isStrOrNull, 'a string or null');
      break;
    case 'ruling':
      need(rec, 'rule_id', isStr, 'a non-empty string');
      need(rec, 'text', isStr, 'a non-empty string');
      need(rec, 'lint', (v) => v === null || isObj(v), 'an object or null');
      break;
    default:
      break;
  }
  return true;
}
