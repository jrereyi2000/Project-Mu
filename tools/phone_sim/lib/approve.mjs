// Phone-sim approval (docs/in_progress/PHONE_SIM_PLAN.md §2.6): only JR's
// token turns drafts canon or vetoed. On approval the player's state file is
// patched for its allowed keys only.
//
// Token gate: env.MU_COORD_JR_TOKEN must be set and sha256(token) (hex) must
// equal config.jr_token_sha256. config.json ships with jr_token_sha256 null,
// which means approve and veto ALWAYS refuse until JR fills it in himself:
//   node -e "console.log(require('crypto').createHash('sha256').update(process.env.MU_COORD_JR_TOKEN).digest('hex'))"
// The program stores only the hash. No flag or argument bypasses the gate.

import fs from 'node:fs';
import { createHash, timingSafeEqual } from 'node:crypto';
import { PhoneSimError, newId, parseWeekId, parseThreadId } from './model.mjs';
import { buildPacket, lintContext, weekRecords } from './packet.mjs';
import { lintDraft } from './lint.mjs';
import { formatFactsStrip } from './facts.mjs';
import { stripTextureMarkers } from './lint.mjs';

/** State-file keys approve may write. Every other key is left byte-for-byte as parsed. */
export const STATE_ALLOWED_KEYS = Object.freeze(['national_profile', 'open_threads', 'homepage_index', 'last_updated', 'updated_by']);

/**
 * Throw unless the environment carries JR's token and it matches the
 * configured hash. Codes: JR_TOKEN_MISSING, JR_TOKEN_NOT_CONFIGURED, JR_TOKEN_MISMATCH.
 * @param {Record<string,string|undefined>} env
 * @param {{jr_token_sha256?:string|null}} config
 */
export function assertJrToken(env, config) {
  const token = env?.MU_COORD_JR_TOKEN;
  if (!token) throw new PhoneSimError('JR_TOKEN_MISSING', 'approve/veto need MU_COORD_JR_TOKEN in the environment (JR only)');
  const want = config?.jr_token_sha256;
  if (typeof want !== 'string' || !/^[0-9a-f]{64}$/i.test(want)) {
    throw new PhoneSimError('JR_TOKEN_NOT_CONFIGURED', 'config.json jr_token_sha256 is not set: JR fills it with sha256(MU_COORD_JR_TOKEN); until then nothing can be approved');
  }
  const got = createHash('sha256').update(token, 'utf8').digest();
  const exp = Buffer.from(want.toLowerCase(), 'hex');
  if (got.length !== exp.length || !timingSafeEqual(got, exp)) throw new PhoneSimError('JR_TOKEN_MISMATCH', 'MU_COORD_JR_TOKEN does not match config jr_token_sha256');
}

/** "2028-W02" -> "2028 Week 2". @param {string} week */
export function humanWeek(week) {
  const { year, week: w } = parseWeekId(week);
  return `${year} Week ${w}`;
}

function resolveItems(store, o) {
  const { week } = o;
  const except = new Set(o.except ?? []);
  let ids;
  if (o.items === 'all' || o.items === undefined) {
    ids = buildPacket(store, { week }).items.filter((i) => i.canon === 'draft' || i.canon === 'proposed').map((i) => i.id);
  } else if (Array.isArray(o.items)) {
    ids = [...o.items];
  } else {
    throw new PhoneSimError('BAD_ARGS', "items must be 'all' or an array of ids");
  }
  ids = ids.filter((id) => !except.has(id));
  const recs = ids.map((id) => {
    const r = store.get(id);
    if (!r) throw new PhoneSimError('UNKNOWN_ID', `no record ${id}`);
    if (r.kind === 'facts_week' || r.kind === 'approval') throw new PhoneSimError('NOT_DECIDABLE', `${id} (${r.kind}) is not decided by approval`);
    if (r.canon === 'canon' || r.canon === 'vetoed') throw new PhoneSimError('ALREADY_DECIDED', `${id} is already ${r.canon}`);
    return r;
  });
  if (!recs.length) throw new PhoneSimError('NOTHING_TO_DECIDE', `nothing to decide for ${week}`);
  return recs;
}

function decide(store, o, decision) {
  if (!o?.week) throw new PhoneSimError('BAD_ARGS', `${decision}: week is required`);
  parseWeekId(o.week);
  assertJrToken(o.env ?? {}, o.config ?? {});
  return store.withLock(() => {
    const recs = resolveItems(store, o);
    const overrides = o.overrides ?? {};
    if (decision === 'approve') {
      const ctx = lintContext(store, o.week, { profile: o.profile });
      const blocked = [];
      for (const r of recs) {
        const errs = lintDraft(r, ctx).filter((f) => f.level === 'error');
        if (errs.length && !(typeof overrides[r.id] === 'string' && overrides[r.id].trim())) {
          blocked.push(`${r.id}: ${errs.map((f) => f.code).join(', ')}`);
        }
      }
      if (blocked.length) {
        throw new PhoneSimError('LINT_ERRORS', `approve refused: error lint without an override reason:\n  ${blocked.join('\n  ')}`, { blocked });
      }
    }
    const now = o.now ?? new Date();
    const usedOverrides = Object.fromEntries(Object.entries(overrides).filter(([id]) => recs.some((r) => r.id === id)));
    const approval = store.append({
      id: newId('approval'),
      kind: 'approval',
      player: store.player,
      week: o.week,
      canon: 'canon',
      origin: 'jr',
      by: 'jr',
      created_at: now.toISOString(),
      approval: null,
      supersedes: null,
      note: null,
      decided_by: 'jr',
      decision,
      items: recs.map((r) => r.id),
      board_ref: o.ref ?? null,
      chat_note: o.note ?? null,
      overrides: usedOverrides,
    });
    const target = decision === 'approve' ? 'canon' : 'vetoed';
    // Threads and persons first, so later readers never see a canon message in a non-canon thread.
    const rank = { person: 0, thread: 1 };
    const ordered = [...recs].sort((a, b) => (rank[a.kind] ?? 2) - (rank[b.kind] ?? 2));
    const decided = ordered.map((r) => store.update(r.id, { canon: target, approval: approval.id }));
    let statePatched = false;
    if (decision === 'approve' && o.stateFilePath) {
      patchStateFile(store, o.stateFilePath, { approval, decided, week: o.week, now });
      statePatched = true;
    }
    return { approval, decided, statePatched };
  });
}

/**
 * JR approves a week's items: they become canon. Refused without JR's token,
 * and refused for items with error lint unless overrides[id] gives a reason.
 * @param {import('./store.mjs').Store} store
 * @param {object} o
 * @param {string} o.week
 * @param {'all'|string[]} [o.items='all']  'all' = every draft/proposed item in the week's packet
 * @param {string[]} [o.except]
 * @param {string|null} [o.ref]   board ref "M-####"
 * @param {string|null} [o.note]
 * @param {Record<string,string>} [o.overrides] {id: reason} for items with error lint
 * @param {Record<string,string|undefined>} o.env process.env (MU_COORD_JR_TOKEN)
 * @param {{jr_token_sha256:string|null}} o.config
 * @param {string} [o.stateFilePath] state JSON to patch (allowed keys only)
 * @param {object} [o.profile]  lint profile override
 * @param {Date} [o.now]
 * @returns {{approval:object, decided:object[], statePatched:boolean}}
 */
export function approve(store, o) { return decide(store, o, 'approve'); }

/**
 * JR vetoes items: they become `vetoed`. Same token gate; lint is not checked;
 * the state file is never touched.
 * @param {import('./store.mjs').Store} store
 * @param {object} o same as approve (stateFilePath ignored)
 * @returns {{approval:object, decided:object[], statePatched:false}}
 */
export function veto(store, o) { return decide(store, { ...o, stateFilePath: undefined }, 'veto'); }

/**
 * Patch the state file's allowed keys from approved records:
 * - national_profile: the last approved profile_move sets followers_ig and
 *   tier and appends a history row {week, followers_ig, tier, reasons, approval};
 * - open_threads: approved open_thread candidates add an entry, or update the
 *   entry whose id equals the candidate's `key`;
 * - homepage_index: threads that are approved or have approved messages get
 *   their mirror entry (label, session_id, status, last_touched) refreshed;
 * - last_updated (YYYY-MM-DD) and updated_by "phone-sim approve (<id>)".
 * Written as JSON with 2-space indent and a trailing newline.
 * @param {import('./store.mjs').Store} store
 * @param {string} stateFilePath
 * @param {{approval:object, decided:object[], week:string, now:Date}} o
 */
export function patchStateFile(store, stateFilePath, { approval, decided, week, now }) {
  const state = JSON.parse(fs.readFileSync(stateFilePath, 'utf8'));
  const before = JSON.stringify(Object.fromEntries(Object.entries(state).filter(([k]) => !STATE_ALLOWED_KEYS.includes(k))));

  const moves = decided.filter((r) => r.kind === 'profile_move');
  if (moves.length) {
    const m = moves.at(-1);
    const np = state.national_profile && typeof state.national_profile === 'object' ? state.national_profile : (state.national_profile = {});
    np.followers_ig = m.followers_ig;
    np.tier = m.tier;
    if (!Array.isArray(np.history)) np.history = [];
    const { year, week: w } = parseWeekId(m.week);
    np.history.push({ week: `${year} W${w}`, followers_ig: m.followers_ig, tier: m.tier, reasons: [...m.reasons], approval: approval.id });
  }

  const cands = decided.filter((r) => r.kind === 'candidate' && r.type === 'open_thread');
  if (cands.length) {
    if (!Array.isArray(state.open_threads)) state.open_threads = [];
    for (const c of cands) {
      const key = c.key ?? c.id;
      const existing = state.open_threads.find((t) => t.id === key);
      const status = c.status ?? 'open';
      if (existing) { existing.text = c.text; existing.status = status; } else state.open_threads.push({ id: key, text: c.text, status });
    }
  }

  const touched = new Set();
  for (const r of decided) {
    if (r.kind === 'thread') touched.add(r.id);
    if (r.kind === 'message') touched.add(r.thread);
  }
  if (touched.size) {
    if (!state.homepage_index || typeof state.homepage_index !== 'object') state.homepage_index = {};
    for (const tid of touched) {
      const t = store.get(tid);
      const { channel, person } = parseThreadId(tid);
      if (!state.homepage_index[channel] || typeof state.homepage_index[channel] !== 'object') state.homepage_index[channel] = {};
      const cur = state.homepage_index[channel][person] ?? {};
      state.homepage_index[channel][person] = {
        ...cur,
        label: t?.session?.label ?? cur.label ?? null,
        session_id: t?.session?.opencode_session_id ?? cur.session_id ?? null,
        status: cur.status ?? (t ? t.status : null),
        last_touched: humanWeek(week),
      };
    }
  }

  state.last_updated = now.toISOString().slice(0, 10);
  state.updated_by = `phone-sim approve (${approval.id})`;
  const after = JSON.stringify(Object.fromEntries(Object.entries(state).filter(([k]) => !STATE_ALLOWED_KEYS.includes(k))));
  if (before !== after) throw new PhoneSimError('STATE_PATCH_ESCAPED', 'state patch touched a key outside the allowed set');
  const tmp = `${stateFilePath}.tmp-${process.pid}`;
  fs.writeFileSync(tmp, `${JSON.stringify(state, null, 2)}\n`);
  fs.renameSync(tmp, stateFilePath);
}

/**
 * College-section Markdown for a week (§2.6 `checkpoint`): facts strip,
 * approved threads, approved feed, approved profile moves and the open
 * threads. Canon records only. canon-timeline appends it by hand.
 * @param {import('./store.mjs').Store} store
 * @param {{week:string}} o
 * @returns {string}
 */
export function checkpointMarkdown(store, o) {
  const week = o?.week;
  if (!week) throw new PhoneSimError('BAD_ARGS', 'checkpointMarkdown: week is required');
  const people = new Map(store.list('person').map((p) => [p.slug, p]));
  const nameOf = (s) => people.get(s)?.name ?? s;
  const recs = weekRecords(store, week).filter((r) => r.canon === 'canon');
  const approvals = store.list('approval', (a) => a.week === week && a.decision === 'approve');
  const md = [];
  md.push(`### Phone layer — ${humanWeek(week)} (phone-sim checkpoint)`);
  md.push('');
  if (approvals.length) md.push(`Approved by JR: ${approvals.map((a) => `${a.id}${a.board_ref ? ` (${a.board_ref})` : ''}`).join(', ')}.`);
  else md.push('_No approval recorded for this week._');
  md.push('');
  md.push('**Facts strip**');
  md.push('');
  md.push(formatFactsStrip(store.latestFacts(week)));
  md.push('');

  md.push('**Threads**');
  md.push('');
  const msgs = recs.filter((r) => r.kind === 'message');
  const byThread = new Map();
  for (const m of msgs) { if (!byThread.has(m.thread)) byThread.set(m.thread, []); byThread.get(m.thread).push(m); }
  if (!byThread.size) md.push('- none');
  for (const [tid, ms] of byThread) {
    ms.sort((a, b) => a.seq - b.seq);
    const { channel, person } = parseThreadId(tid);
    const last = ms.at(-1);
    md.push(`- ${nameOf(person)} (${channel === 'ig' ? 'IG DM' : 'iMessage'}): ${ms.length} approved message${ms.length === 1 ? '' : 's'}; last: ` +
      `${last.author === 'player' ? 'him' : nameOf(person)} — "${stripTextureMarkers(last.body)}"`);
  }
  md.push('');

  md.push('**Feed**');
  md.push('');
  const posts = recs.filter((r) => r.kind === 'post');
  if (!posts.length) md.push('- none');
  else {
    const byAcct = new Map();
    for (const p of posts) byAcct.set(p.account, (byAcct.get(p.account) ?? 0) + 1);
    md.push(`- ${posts.length} approved post${posts.length === 1 ? '' : 's'} from ${byAcct.size} account${byAcct.size === 1 ? '' : 's'}: ` +
      [...byAcct].map(([a, n]) => `${people.get(a)?.handle ? `@${people.get(a).handle.replace(/^@/, '')}` : a} ×${n}`).join(', '));
  }
  md.push('');

  const moves = recs.filter((r) => r.kind === 'profile_move');
  if (moves.length) {
    md.push('**National profile**');
    md.push('');
    for (const m of moves) md.push(`- ${m.followers_ig} IG followers, Tier ${m.tier}: ${m.reasons.join('; ')}`);
    md.push('');
  }

  md.push('**Open threads**');
  md.push('');
  const open = store.list('candidate', (c) => c.type === 'open_thread' && c.canon === 'canon');
  if (!open.length) md.push('- none');
  for (const c of open) md.push(`- ${c.text}${c.status ? ` (${c.status})` : ''}${c.note ? ` — ${c.note}` : ''}`);
  md.push('');
  return md.join('\n');
}
