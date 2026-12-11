// Phone-sim store: append-only JSON Lines under <dataRoot>/<player>/
// (docs/in_progress/PHONE_SIM_PLAN.md §2.7). Every write is one appended line
// under a lock file; the current state of a record is its last line by id; a
// canon record is never changed (a correction is a new record with
// `supersedes`).
//
// Layout:
//   people.jsonl                 person
//   threads.jsonl                thread
//   messages/<thread-id>.jsonl   message (':' in the thread id -> '--')
//   feed/<week>.jsonl            post
//   facts.jsonl                  facts_week
//   candidates.jsonl             candidate
//   approvals.jsonl              approval
//   profile.jsonl                profile_move
//   rulings.json                 ruling[] (a JSON array, written whole)
// Lock: <dataRoot>/.<player>.lock

import fs from 'node:fs';
import path from 'node:path';
import { PhoneSimError, validateRecord, isWeekId } from './model.mjs';
import { assertOneThread, assertIgAllowed, assertPlayerLineIsJr } from './rules.mjs';

const DEFAULT_STALE_MS = 10_000;
const DEFAULT_LOCK_TIMEOUT_MS = 20_000;
const sleepBuf = new Int32Array(new SharedArrayBuffer(4));
function sleepMs(ms) { Atomics.wait(sleepBuf, 0, 0, ms); }

/** File name for a thread's messages: ':' -> '--'. @param {string} tid */
export function threadFileName(tid) {
  return `${String(tid).replaceAll(':', '--')}.jsonl`;
}

/**
 * Path (relative to the player dir) that holds a record.
 * @param {object} rec
 * @returns {string}
 */
export function relPathFor(rec) {
  switch (rec.kind) {
    case 'person': return 'people.jsonl';
    case 'thread': return 'threads.jsonl';
    case 'message': return path.join('messages', threadFileName(rec.thread));
    case 'post': return path.join('feed', `${rec.week}.jsonl`);
    case 'facts_week': return 'facts.jsonl';
    case 'candidate': return 'candidates.jsonl';
    case 'approval': return 'approvals.jsonl';
    case 'profile_move': return 'profile.jsonl';
    default: throw new PhoneSimError('BAD_KIND', `kind "${rec.kind}" is not stored as JSONL`);
  }
}

/**
 * @typedef {object} Store
 * @property {string} player
 * @property {string} dataRoot
 * @property {string} dir            <dataRoot>/<player>
 * @property {string} lockPath       <dataRoot>/.<player>.lock
 * @property {string[]} warnings     torn/bad lines seen on the last load ("<file>:<line>: <reason>")
 * @property {(rec:object, opts?:{update?:boolean})=>object} append
 * @property {(id:string, patch:object)=>object} update
 * @property {<T>(fn:()=>T)=>T} withLock
 * @property {(kind:string, filter?:object|((r:object)=>boolean))=>object[]} list
 * @property {(id:string)=>object|null} get
 * @property {(threadId:string)=>object[]} messages
 * @property {(week:string)=>object[]} feed
 * @property {()=>string[]} weeks
 * @property {(threadId:string)=>number} nextSeq
 * @property {(week:string)=>object|null} latestFacts
 * @property {()=>number} tier
 * @property {()=>object[]} rulings
 * @property {(rulings:object[])=>void} writeRulings
 * @property {()=>void} reload
 */

/**
 * Open (or create on first write) a player's store.
 * @param {object} opts
 * @param {string} opts.dataRoot   e.g. docs/canonical_profiles/state/phone
 * @param {string} opts.player     state-file slug, e.g. "franklin"
 * @param {number|(()=>number)} [opts.tier] current canon national-profile tier for the IG gate
 * @param {string} [opts.stateFile] state JSON (national_profile.tier) used when `tier` is not given
 * @param {number} [opts.staleMs=10000]  a lock older than this is broken
 * @param {number} [opts.lockTimeoutMs=20000]
 * @returns {Store}
 */
export function openStore(opts) {
  const { dataRoot, player } = opts ?? {};
  if (typeof dataRoot !== 'string' || !dataRoot) throw new PhoneSimError('BAD_ARGS', 'openStore: dataRoot is required');
  if (typeof player !== 'string' || !player || /[/:\\]/.test(player)) throw new PhoneSimError('BAD_ARGS', 'openStore: player slug is required');
  const dir = path.resolve(dataRoot, player);
  const lockPath = path.resolve(dataRoot, `.${player}.lock`);
  const staleMs = opts.staleMs ?? DEFAULT_STALE_MS;
  const lockTimeoutMs = opts.lockTimeoutMs ?? DEFAULT_LOCK_TIMEOUT_MS;

  /** @type {Map<string, {size:number, mtimeMs:number, lines:Array<{rec:object,n:number}>, warnings:string[]}>} */
  const fileCache = new Map();
  /** id -> {rec, rel} current state */
  let index = new Map();
  /** insertion order of ids */
  let order = [];
  let lockDepth = 0;

  const store = {
    player, dataRoot: path.resolve(dataRoot), dir, lockPath, warnings: [],
  };

  function listJsonl() {
    const out = [];
    if (!fs.existsSync(dir)) return out;
    for (const f of ['people.jsonl', 'threads.jsonl', 'facts.jsonl', 'candidates.jsonl', 'approvals.jsonl', 'profile.jsonl']) {
      if (fs.existsSync(path.join(dir, f))) out.push(f);
    }
    for (const sub of ['messages', 'feed']) {
      const d = path.join(dir, sub);
      if (!fs.existsSync(d)) continue;
      for (const f of fs.readdirSync(d).sort()) if (f.endsWith('.jsonl')) out.push(path.join(sub, f));
    }
    return out;
  }

  function readFile(rel) {
    const abs = path.join(dir, rel);
    const st = fs.statSync(abs);
    const cached = fileCache.get(rel);
    if (cached && cached.size === st.size && cached.mtimeMs === st.mtimeMs) return cached;
    const text = fs.readFileSync(abs, 'utf8');
    const raw = text.split('\n');
    const endsClean = text.endsWith('\n') || text.length === 0;
    const lines = [];
    const warnings = [];
    raw.forEach((line, i) => {
      if (line.trim() === '') return;
      const isLast = i === raw.length - 1 && !endsClean;
      try {
        lines.push({ rec: JSON.parse(line), n: i + 1 });
      } catch {
        warnings.push(`${rel}:${i + 1}: ${isLast ? 'torn final line skipped' : 'unparseable line skipped'}`);
      }
    });
    const entry = { size: st.size, mtimeMs: st.mtimeMs, lines, warnings };
    fileCache.set(rel, entry);
    return entry;
  }

  function reload() {
    const next = new Map();
    const nextOrder = [];
    const warnings = [];
    for (const rel of listJsonl()) {
      const { lines, warnings: w } = readFile(rel);
      warnings.push(...w);
      for (const { rec, n } of lines) {
        if (!rec || typeof rec.id !== 'string') { warnings.push(`${rel}:${n}: line without id skipped`); continue; }
        if (!next.has(rec.id)) nextOrder.push(rec.id);
        next.set(rec.id, { rec, rel });
      }
    }
    index = next;
    order = nextOrder;
    store.warnings = warnings;
  }

  function acquire() {
    fs.mkdirSync(path.dirname(lockPath), { recursive: true });
    const deadline = Date.now() + lockTimeoutMs;
    let wait = 2;
    for (;;) {
      try {
        const fd = fs.openSync(lockPath, 'wx');
        fs.writeSync(fd, `${process.pid} ${new Date().toISOString()}\n`);
        fs.closeSync(fd);
        return;
      } catch (e) {
        if (e.code !== 'EEXIST') throw e;
        try {
          const st = fs.statSync(lockPath);
          if (Date.now() - st.mtimeMs > staleMs) { fs.rmSync(lockPath, { force: true }); continue; }
        } catch { continue; }
        if (Date.now() > deadline) throw new PhoneSimError('LOCK_TIMEOUT', `could not take ${lockPath} within ${lockTimeoutMs} ms`);
        sleepMs(wait);
        wait = Math.min(wait * 2, 25);
      }
    }
  }
  function release() { fs.rmSync(lockPath, { force: true }); }

  /**
   * Run fn holding the player's lock (re-entrant within this store).
   * @template T @param {() => T} fn @returns {T}
   */
  function withLock(fn) {
    if (lockDepth > 0) { lockDepth++; try { return fn(); } finally { lockDepth--; } }
    acquire();
    lockDepth = 1;
    try { return fn(); } finally { lockDepth = 0; release(); }
  }

  function readStateTier() {
    if (typeof opts.tier === 'function') return opts.tier();
    if (typeof opts.tier === 'number') return opts.tier;
    if (opts.stateFile && fs.existsSync(opts.stateFile)) {
      const st = JSON.parse(fs.readFileSync(opts.stateFile, 'utf8'));
      const t = st?.national_profile?.tier;
      if (Number.isInteger(t)) return t;
    }
    const moves = currentList('profile_move', (r) => r.canon === 'canon');
    if (moves.length) return moves[moves.length - 1].tier;
    return 0;
  }

  function currentList(kind, filter) {
    const out = [];
    for (const id of order) {
      const { rec } = index.get(id);
      if (rec.kind !== kind) continue;
      if (typeof filter === 'function' ? !filter(rec) : !matches(rec, filter)) continue;
      out.push(rec);
    }
    return out;
  }

  function checkAppend(rec, update) {
    validateRecord(rec);
    if (rec.kind === 'ruling') throw new PhoneSimError('BAD_KIND', 'rulings live in rulings.json: use writeRulings()');
    if (rec.player !== player) throw new PhoneSimError('PLAYER_MISMATCH', `record player "${rec.player}" written to store "${player}"`);
    assertPlayerLineIsJr(rec);
    const rel = relPathFor(rec);
    const cur = index.get(rec.id);
    if (cur) {
      if (!update) {
        if (rec.kind === 'thread') assertOneThread([cur.rec], rec);
        throw new PhoneSimError('DUPLICATE_ID', `record ${rec.id} already exists (pass {update:true} to change it)`);
      }
      if (cur.rec.canon === 'canon') {
        throw new PhoneSimError('CANON_IMMUTABLE', `record ${rec.id} is canon and cannot change; append a new record with supersedes: "${rec.id}"`);
      }
      if (cur.rec.kind !== rec.kind || cur.rel !== rel) {
        throw new PhoneSimError('ID_FILE_MISMATCH', `record ${rec.id} cannot move from ${cur.rel} to ${rel}`);
      }
      if (rec.kind === 'message' && cur.rec.seq !== rec.seq) {
        throw new PhoneSimError('SEQ_CHANGED', `message ${rec.id} cannot change seq`);
      }
      return rel;
    }
    if (update) throw new PhoneSimError('UNKNOWN_ID', `cannot update ${rec.id}: no such record`);
    if (rec.supersedes && !index.has(rec.supersedes)) {
      throw new PhoneSimError('SUPERSEDES_UNKNOWN', `record ${rec.id} supersedes unknown record ${rec.supersedes}`);
    }
    if (rec.kind === 'thread') {
      assertOneThread(currentList('thread'), rec);
      if (rec.channel === 'ig') {
        const person = currentList('person', (p) => p.slug === rec.person).at(-1);
        if (!person) throw new PhoneSimError('PERSON_UNKNOWN', `IG thread ${rec.id}: add person "${rec.person}" first (the IG gate needs their kind)`);
        const senderKind = person.sender_kind ?? (person.person_kind === 'cast' ? 'cast' : person.person_kind);
        assertIgAllowed(senderKind, readStateTier());
      }
    }
    if (rec.kind === 'message') {
      const th = index.get(rec.thread);
      if (!th || th.rec.kind !== 'thread') throw new PhoneSimError('THREAD_UNKNOWN', `message ${rec.id}: no thread ${rec.thread}`);
      const taken = currentList('message', (m) => m.thread === rec.thread && m.seq === rec.seq);
      if (taken.length) throw new PhoneSimError('SEQ_TAKEN', `message ${rec.id}: seq ${rec.seq} already used in ${rec.thread} by ${taken[0].id}`);
    }
    return rel;
  }

  function writeLine(rel, rec) {
    const abs = path.join(dir, rel);
    fs.mkdirSync(path.dirname(abs), { recursive: true });
    let prefix = '';
    if (fs.existsSync(abs)) {
      const size = fs.statSync(abs).size;
      if (size > 0) {
        const fd = fs.openSync(abs, 'r');
        const b = Buffer.alloc(1);
        fs.readSync(fd, b, 0, 1, size - 1);
        fs.closeSync(fd);
        if (b[0] !== 0x0a) prefix = '\n'; // a torn line before us: start fresh
      }
    }
    fs.appendFileSync(abs, `${prefix}${JSON.stringify(rec)}\n`);
  }

  /**
   * Validate and append one record as one line. New ids only, unless
   * opts.update (then the id must exist and must not be canon).
   * @param {object} rec @param {{update?:boolean}} [o]
   * @returns {object} the record
   */
  store.append = (rec, o = {}) => withLock(() => {
    reload();
    const rel = checkAppend(rec, !!o.update);
    writeLine(rel, rec);
    reload();
    return rec;
  });

  /**
   * Append a change line for an existing, non-canon record: its current
   * state merged with `patch` (id and kind cannot change).
   * @param {string} id @param {object} patch @returns {object}
   */
  store.update = (id, patch) => withLock(() => {
    reload();
    const cur = index.get(id);
    if (!cur) throw new PhoneSimError('UNKNOWN_ID', `cannot update ${id}: no such record`);
    const next = { ...cur.rec, ...patch, id, kind: cur.rec.kind };
    return store.append(next, { update: true });
  });

  store.withLock = withLock;
  store.reload = reload;

  /**
   * Current records of a kind, in first-appearance order. `filter` is an
   * object of field equalities or a predicate.
   */
  store.list = (kind, filter) => { reload(); return currentList(kind, filter); };
  store.get = (id) => { reload(); return index.get(id)?.rec ?? null; };
  store.messages = (tid) => { reload(); return currentList('message', (m) => m.thread === tid).sort((a, b) => a.seq - b.seq); };
  store.feed = (week) => { reload(); return currentList('post', (p) => p.week === week); };
  store.weeks = () => {
    reload();
    const s = new Set();
    for (const { rec } of index.values()) if (isWeekId(rec.week)) s.add(rec.week);
    return [...s].sort();
  };
  store.nextSeq = (tid) => {
    const ms = store.messages(tid);
    return ms.length ? Math.max(...ms.map((m) => m.seq)) + 1 : 1;
  };
  /** The latest facts_week for a week that no other facts_week supersedes. */
  store.latestFacts = (week) => {
    reload();
    const all = currentList('facts_week', (f) => f.week === week);
    const superseded = new Set(currentList('facts_week').map((f) => f.supersedes).filter(Boolean));
    return all.filter((f) => !superseded.has(f.id)).at(-1) ?? null;
  };
  store.tier = () => { reload(); return readStateTier(); };

  store.rulings = () => {
    const p = path.join(dir, 'rulings.json');
    if (!fs.existsSync(p)) return [];
    const data = JSON.parse(fs.readFileSync(p, 'utf8'));
    return Array.isArray(data) ? data : (data.rulings ?? []);
  };
  store.writeRulings = (rulings) => withLock(() => {
    if (!Array.isArray(rulings)) throw new PhoneSimError('BAD_ARGS', 'writeRulings: an array is required');
    for (const r of rulings) {
      validateRecord(r);
      if (r.kind !== 'ruling') throw new PhoneSimError('BAD_KIND', 'writeRulings: only ruling records');
      if (r.player !== player) throw new PhoneSimError('PLAYER_MISMATCH', `ruling for "${r.player}" in store "${player}"`);
    }
    fs.mkdirSync(dir, { recursive: true });
    const p = path.join(dir, 'rulings.json');
    const tmp = `${p}.tmp-${process.pid}`;
    fs.writeFileSync(tmp, `${JSON.stringify(rulings, null, 2)}\n`);
    fs.renameSync(tmp, p);
  });

  reload();
  return store;
}

function matches(rec, filter) {
  if (!filter) return true;
  for (const [k, v] of Object.entries(filter)) if (rec[k] !== v) return false;
  return true;
}
