// Phone-sim context pack for one thread (docs/in_progress/PHONE_SIM_PLAN.md
// §2.2): the person's profile section verbatim, the transcript in seq order,
// only this week's facts strip, open loops, the national-profile snapshot and
// the person template from PHONE_LAYER.md. The program writes no prose; this
// is what an agent session reads before it writes the next message.

import fs from 'node:fs';
import path from 'node:path';
import { PhoneSimError, parseThreadId } from './model.mjs';
import { formatFactsStrip } from './facts.mjs';
import { stripTextureMarkers } from './lint.mjs';

/**
 * Extract the first fenced code block under the "Person-conversation prompt"
 * heading of PHONE_LAYER.md (the text between the fences, verbatim).
 * @param {string} phoneLayerPath
 * @param {string} [heading='Person-conversation prompt']  heading text prefix
 * @returns {string}
 */
export function loadPersonTemplate(phoneLayerPath, heading = 'Person-conversation prompt') {
  const md = fs.readFileSync(phoneLayerPath, 'utf8');
  return extractTemplate(md, heading);
}

/** Same as loadPersonTemplate, over Markdown text. @param {string} md @param {string} [heading] */
export function extractTemplate(md, heading = 'Person-conversation prompt') {
  const lines = md.split('\n');
  const h = lines.findIndex((l) => /^#{1,6}\s/.test(l) && l.replace(/^#{1,6}\s+/, '').startsWith(heading));
  if (h < 0) throw new PhoneSimError('TEMPLATE_NOT_FOUND', `no heading starting "${heading}"`);
  let open = -1;
  for (let i = h + 1; i < lines.length; i++) {
    if (open < 0 && /^#{1,6}\s/.test(lines[i])) break;
    if (/^```/.test(lines[i])) {
      if (open < 0) open = i;
      else return lines.slice(open + 1, i).join('\n');
    }
  }
  throw new PhoneSimError('TEMPLATE_NOT_FOUND', `no fenced block under "${heading}"`);
}

/**
 * The section under a Markdown heading, verbatim: from the heading line up to
 * (not including) the next heading of the same or a higher level. `heading`
 * may be the bare text ("Siblings") or include the hashes ("### Siblings");
 * an exact text match is preferred, then a prefix match. Returns null when
 * absent. Fenced code blocks are skipped when looking for headings.
 * @param {string} markdown
 * @param {string} heading
 * @returns {string|null}
 */
export function extractProfileSection(markdown, heading) {
  const want = String(heading).replace(/^#+\s*/, '').trim();
  const lines = markdown.split('\n');
  const heads = [];
  let fence = false;
  lines.forEach((l, i) => {
    if (/^```/.test(l)) fence = !fence;
    if (fence) return;
    const m = /^(#{1,6})\s+(.*?)\s*#*\s*$/.exec(l);
    if (m) heads.push({ i, level: m[1].length, text: m[2] });
  });
  const hit = heads.find((h) => h.text === want) ?? heads.find((h) => h.text.startsWith(want));
  if (!hit) return null;
  const next = heads.find((h) => h.i > hit.i && h.level <= hit.level);
  return lines.slice(hit.i, next ? next.i : lines.length).join('\n').replace(/\s+$/, '');
}

function personBySlug(store, slug) {
  return store.list('person', (p) => p.slug === slug && p.canon !== 'vetoed').at(-1) ?? null;
}

function profileFor(person, profileText) {
  if (!person) return null;
  if (person.profile_text) return person.profile_text;
  if (person.profile_ref && profileText) {
    const hash = person.profile_ref.indexOf('#');
    const heading = hash >= 0 ? person.profile_ref.slice(hash + 1) : null;
    if (heading) return extractProfileSection(profileText, heading);
  }
  return null;
}

/**
 * One transcript line. @param {object} m @param {string} personName @param {string} playerName
 */
function transcriptLine(m, personName, playerName) {
  const who = m.author === 'player' ? playerName : personName;
  const when = m.in_world_at ? ` · ${m.in_world_at}` : '';
  const state = m.canon === 'canon' ? '' : ` [${m.canon.toUpperCase()}]`;
  const kind = m.message_kind && m.message_kind !== 'text' ? ` (${m.message_kind})` : '';
  const inline = m.inline ? ' (inline on homepage)' : '';
  return `${m.seq}. **${who}**${when}${kind}${inline}${state}: ${stripTextureMarkers(m.body)}`;
}

/**
 * Build the Markdown context pack for one thread and week.
 * @param {import('./store.mjs').Store} store
 * @param {object} o
 * @param {string} o.threadId      "<player>:<channel>:<person>"
 * @param {string} o.week          "2028-W02": only this week's facts are included
 * @param {string} [o.stateFile]   the player's state JSON (national profile, player name, profile file)
 * @param {string} [o.profileText] the player's profile Markdown (read from state.player.profile_file when absent)
 * @param {string} [o.template]    the person template text (see loadPersonTemplate)
 * @returns {string}
 */
export function buildContext(store, o) {
  const { threadId: tid, week } = o ?? {};
  if (!tid || !week) throw new PhoneSimError('BAD_ARGS', 'buildContext: threadId and week are required');
  const thread = store.get(tid);
  if (!thread || thread.kind !== 'thread') throw new PhoneSimError('THREAD_UNKNOWN', `no thread ${tid}`);
  const { person: slug, channel } = parseThreadId(tid);

  let state = null;
  if (o.stateFile && fs.existsSync(o.stateFile)) state = JSON.parse(fs.readFileSync(o.stateFile, 'utf8'));
  let profileText = o.profileText ?? null;
  if (profileText == null && state?.player?.profile_file && o.stateFile) {
    const p = path.resolve(path.dirname(o.stateFile), state.player.profile_file);
    if (fs.existsSync(p)) profileText = fs.readFileSync(p, 'utf8');
  }
  const playerName = state?.player?.name ?? store.player;
  const person = personBySlug(store, slug);
  const personName = person?.name ?? slug;
  const out = [];

  out.push(`# Context pack — ${tid} — ${week}`);
  out.push('');
  out.push(`${personName} in a private ${channel === 'ig' ? 'Instagram DM' : 'iMessage'} conversation with ${playerName}. ` +
    `Thread status: ${thread.status}${thread.session?.label ? `; session ${thread.session.label}` : ''}.`);
  out.push('');

  out.push(`## Profile of ${personName} (verbatim)`);
  out.push('');
  if (person) {
    out.push(`Tag: ${person.tag} · kind: ${person.person_kind}${person.handle ? ` · @${String(person.handle).replace(/^@/, '')}` : ''}` +
      `${person.canon !== 'canon' ? ` · ${person.canon.toUpperCase()}` : ''}`);
    out.push('');
  }
  const prof = profileFor(person, profileText);
  out.push(prof ?? `_No profile section found for ${slug}${person?.profile_ref ? ` (profile_ref ${person.profile_ref})` : ''}._`);
  out.push('');

  out.push('## Thread so far (in order)');
  out.push('');
  const msgs = store.messages(tid).filter((m) => m.canon !== 'vetoed');
  if (msgs.length) for (const m of msgs) out.push(transcriptLine(m, personName, playerName));
  else out.push('_No messages yet._');
  out.push('');

  out.push(`## This week's facts (${week} only)`);
  out.push('');
  out.push(formatFactsStrip(store.latestFacts(week)));
  out.push('');

  out.push('## Open loops');
  out.push('');
  const loops = store.list('candidate', (c) => (c.type === 'open_thread' || c.type === 'promise') && c.canon !== 'vetoed'
    && (c.refs.includes(tid) || c.refs.includes(slug) || (person && c.refs.includes(person.id))));
  if (loops.length) for (const c of loops) out.push(`- [${c.type}${c.canon !== 'canon' ? `, ${c.canon}` : ''}] ${c.text}${c.note ? ` (${c.note})` : ''}`);
  else out.push('_None recorded._');
  out.push('');

  out.push('## National profile (checkpointed)');
  out.push('');
  const np = state?.national_profile;
  if (np) {
    out.push(`- Handle: ${np.handle ? `@${String(np.handle).replace(/^@/, '')}` : 'unassigned'}`);
    out.push(`- IG followers: ${np.followers_ig ?? 'unassigned'} · Tier ${np.tier ?? '?'}`);
    out.push(`- Brand deals: ${(np.brand_deals ?? []).length ? np.brand_deals.map((b) => `${b.brand} (${b.status})`).join(', ') : 'none'}`);
  } else {
    const move = store.list('profile_move', (m) => m.canon === 'canon').at(-1);
    out.push(move ? `- IG followers: ${move.followers_ig} · Tier ${move.tier} (${move.week})` : '_No national profile recorded._');
  }
  out.push('');

  out.push('## Person template (PHONE_LAYER.md)');
  out.push('');
  out.push('```');
  out.push(o.template ?? '(template not supplied: pass loadPersonTemplate(PHONE_LAYER.md))');
  out.push('```');
  out.push('');
  return out.join('\n');
}
