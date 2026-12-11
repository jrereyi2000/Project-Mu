// Phone-sim weekly packet (docs/in_progress/PHONE_SIM_PLAN.md §2.2, §2.5):
// facts strip, feed, IG, iMessage, profile moves, people and candidates for
// one week, with the lint result next to each draft. Building a packet
// writes nothing; markProposed() moves drafts to `proposed` separately.

import { PhoneSimError } from './model.mjs';
import { formatFactsStrip } from './facts.mjs';
import { lintDraft, stripTextureMarkers } from './lint.mjs';

/** Kinds that go into a packet as decidable items (facts are always canon). */
export const PACKET_KINDS = Object.freeze(['person', 'thread', 'message', 'post', 'profile_move', 'candidate']);

/**
 * The lint context for a week: that week's facts, the checkpointed national
 * profile (o.profile, else the latest canon profile_move), and the player's
 * rulings.json.
 * @param {import('./store.mjs').Store} store
 * @param {string} week
 * @param {{profile?:object|null, rulings?:object[], allowedNumbers?:number[]}} [o]
 */
export function lintContext(store, week, o = {}) {
  let profile = o.profile ?? null;
  if (!profile) {
    const move = store.list('profile_move', (m) => m.canon === 'canon').at(-1);
    if (move) profile = { followers_ig: move.followers_ig, tier: move.tier };
  }
  return {
    facts: store.latestFacts(week),
    profile,
    rulings: o.rulings ?? store.rulings(),
    allowedNumbers: o.allowedNumbers ?? [],
  };
}

/**
 * Records of a week that a packet shows: every person/thread/message/post/
 * profile_move/candidate whose `week` is the week. Persons and threads
 * without a week are included while not yet decided (draft/proposed) and
 * either have no week or a message in this week.
 * @param {import('./store.mjs').Store} store @param {string} week
 */
export function weekRecords(store, week) {
  const messages = store.list('message', { week });
  const touchedThreads = new Set(messages.map((m) => m.thread));
  const out = [];
  for (const kind of PACKET_KINDS) {
    for (const r of store.list(kind)) {
      if (r.week === week) out.push(r);
      else if (r.week === null && (r.canon === 'draft' || r.canon === 'proposed')) {
        if (kind === 'thread' ? touchedThreads.has(r.id) || r.opened_week === week || !r.opened_week : true) out.push(r);
      }
    }
  }
  return out;
}

const chip = (r) => (r.canon === 'canon' ? '' : ` **[${r.canon.toUpperCase()}]**`);

function lintLines(findings) {
  return findings.map((f) => `  - lint ${f.level.toUpperCase()} ${f.code}: ${f.text}`);
}

/**
 * Build the weekly packet.
 * @param {import('./store.mjs').Store} store
 * @param {{week:string, profile?:object|null, rulings?:object[], allowedNumbers?:number[]}} o
 * @returns {{markdown:string, items:Array<{id:string, kind:string, canon:string, lint:Array<object>}>}}
 */
export function buildPacket(store, o) {
  const week = o?.week;
  if (!week) throw new PhoneSimError('BAD_ARGS', 'buildPacket: week is required');
  const ctx = lintContext(store, week, o);
  const recs = weekRecords(store, week);
  const items = [];
  const lintById = new Map();
  for (const r of recs) {
    const lint = r.canon === 'draft' || r.canon === 'proposed' ? lintDraft(r, ctx) : [];
    lintById.set(r.id, lint);
    items.push({ id: r.id, kind: r.kind, canon: r.canon, lint });
  }
  const people = new Map(store.list('person').map((p) => [p.slug, p]));
  const nameOf = (slug) => people.get(slug)?.name ?? slug;

  const md = [];
  md.push(`# Phone packet — ${store.player} — ${week}`);
  md.push('');
  const counts = { draft: 0, proposed: 0, canon: 0, vetoed: 0 };
  for (const i of items) counts[i.canon]++;
  const errs = items.filter((i) => i.lint.some((f) => f.level === 'error')).length;
  md.push(`Items: ${items.length} (${counts.draft} draft, ${counts.proposed} proposed, ${counts.canon} canon, ${counts.vetoed} vetoed); ${errs} with lint errors.`);
  md.push('');

  md.push('## Facts strip');
  md.push('');
  md.push(formatFactsStrip(ctx.facts));
  md.push('');

  md.push('## Feed');
  md.push('');
  const posts = recs.filter((r) => r.kind === 'post');
  if (!posts.length) md.push('_No posts._');
  posts.forEach((p, n) => {
    const eng = p.engagement ? ` · ♥ ${p.engagement.likes ?? 0} · ⇄ ${p.engagement.reposts ?? 0} · 💬 ${p.engagement.replies ?? 0}` : '';
    md.push(`${n + 1}. \`${p.id}\` ${p.in_world_at ?? ''} — @${people.get(p.account)?.handle?.replace(/^@/, '') ?? p.account}${chip(p)}${p.reply_to ? ` (reply to ${p.reply_to})` : ''}`);
    md.push(`   ${stripTextureMarkers(p.body).replaceAll('\n', '\n   ')}${eng}`);
    md.push(...lintLines(lintById.get(p.id)));
  });
  md.push('');

  for (const [channel, title] of [['ig', 'Instagram DMs'], ['imessage', 'iMessage']]) {
    md.push(`## ${title}`);
    md.push('');
    const threads = store.list('thread', { channel });
    const msgs = recs.filter((r) => r.kind === 'message' && r.thread.split(':')[1] === channel);
    const newThreads = recs.filter((r) => r.kind === 'thread' && r.channel === channel);
    for (const t of newThreads) {
      md.push(`- thread \`${t.id}\` (${t.status})${chip(t)}`);
      md.push(...lintLines(lintById.get(t.id)));
    }
    let any = false;
    for (const t of threads) {
      const tm = msgs.filter((m) => m.thread === t.id).sort((a, b) => a.seq - b.seq);
      if (!tm.length) continue;
      any = true;
      md.push(`### ${nameOf(t.person)} — \`${t.id}\``);
      for (const m of tm) {
        const who = m.author === 'player' ? 'PLAYER (JR)' : nameOf(t.person);
        md.push(`- \`${m.id}\` #${m.seq} ${who}${m.in_world_at ? ` · ${m.in_world_at}` : ''}${chip(m)}: ${stripTextureMarkers(m.body)}`);
        md.push(...lintLines(lintById.get(m.id)));
      }
      md.push('');
    }
    if (!any && !newThreads.length) { md.push(channel === 'ig' && store.tier() === 0 ? '_Tier 0 — no DMs._' : '_No messages._'); md.push(''); }
  }

  const moves = recs.filter((r) => r.kind === 'profile_move');
  md.push('## National profile moves');
  md.push('');
  if (!moves.length) md.push('_None._');
  for (const m of moves) {
    md.push(`- \`${m.id}\` → ${m.followers_ig} IG followers, Tier ${m.tier}${chip(m)}: ${m.reasons.join('; ')}`);
    md.push(...lintLines(lintById.get(m.id)));
  }
  md.push('');

  const persons = recs.filter((r) => r.kind === 'person');
  md.push('## People');
  md.push('');
  if (!persons.length) md.push('_No new people._');
  for (const p of persons) {
    md.push(`- \`${p.id}\` ${p.name} (${p.slug}, ${p.person_kind}, ${p.tag})${chip(p)}`);
    md.push(...lintLines(lintById.get(p.id)));
  }
  md.push('');

  md.push('## Canon candidates');
  md.push('');
  const cands = recs.filter((r) => r.kind === 'candidate');
  for (const c of cands) {
    md.push(`- \`${c.id}\` [${c.type}] ${c.text}${c.note ? ` (${c.note})` : ''}${chip(c)}`);
    md.push(...lintLines(lintById.get(c.id)));
  }
  const raised = items.flatMap((i) => i.lint.filter((f) => f.code === 'NAMED_MOMENT').map((f) => `- from \`${i.id}\`: ${f.text}`));
  if (raised.length) { md.push('- Named-moment flags raised by lint (never auto-accepted):'); md.push(...raised.map((x) => `  ${x}`)); }
  if (!cands.length && !raised.length) md.push('_None._');
  md.push('');

  return { markdown: md.join('\n'), items };
}

/**
 * Move draft records to `proposed` (they entered a packet). Non-draft ids
 * are left alone. Returns the ids that moved.
 * @param {import('./store.mjs').Store} store @param {string[]} ids
 * @returns {string[]}
 */
export function markProposed(store, ids) {
  return store.withLock(() => {
    const moved = [];
    for (const id of ids) {
      const r = store.get(id);
      if (!r) throw new PhoneSimError('UNKNOWN_ID', `markProposed: no record ${id}`);
      if (r.canon !== 'draft') continue;
      store.update(id, { canon: 'proposed' });
      moved.push(id);
    }
    return moved;
  });
}
