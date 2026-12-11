// Phone-sim grounding lint (docs/in_progress/PHONE_SIM_PLAN.md §2.5).
// lintDraft(record, ctx) -> [{level, code, span, text}]
//
// Texture spans. A number the agent marks as texture is exempt from
// NUMBER_UNGROUNDED. Two forms:
//   {texture}13-year group chat{/texture}   exempts everything up to {/texture}
//   {texture}13-year group chat             with no closing marker anywhere
//                                           after it, exempts only the next
//                                           whitespace-delimited token
//                                           ("13-year")
// The markers are stripped for display by stripTextureMarkers().
//
// `span` in a finding is [start, end) character offsets into record.body
// (null for record-level findings).

const OPEN = '{texture}';
const CLOSE = '{/texture}';

/**
 * JR's five Week 1 feed rulings for Franklin (S9, board M-4597/M-4614).
 * Three are lintable; rule_id selects the detector.
 * @type {ReadonlyArray<{rule_id:string,text:string,lint:{level:'error'|'warn',kinds:string[]}|null}>}
 */
export const DEFAULT_FRANKLIN_RULINGS = Object.freeze([
  Object.freeze({ rule_id: 'real_mastheads', text: 'Real mastheads — The News-Star (Monroe) and Starkville Daily News; the writers and fan accounts are INVENTED-DRAFT.', lint: null }),
  Object.freeze({ rule_id: 'no_lsu_nag', text: 'No LSU nag — the ghosting appears nowhere in the feed unless JR raises it.', lint: Object.freeze({ level: 'warn', kinds: Object.freeze(['post']) }) }),
  Object.freeze({ rule_id: 'feed_no_quotes', text: 'No feed quotes, ever — any quote of the player comes from an IG DM exchange JR plays; the feed only reacts afterwards.', lint: Object.freeze({ level: 'error', kinds: Object.freeze(['post']) }) }),
  Object.freeze({ rule_id: 'hawkwire_belt_recur', text: 'Both recur — HawkWire (@HawkWireULM) and Belt After Dark (@BeltAfterDark).', lint: null }),
  Object.freeze({ rule_id: 'feed_no_follower_counts', text: 'No follower counts, no milestones, no verification, no brand in the feed until JR says otherwise.', lint: Object.freeze({ level: 'error', kinds: Object.freeze(['post']) }) }),
]);

/**
 * Turn DEFAULT_FRANKLIN_RULINGS (or any {rule_id,text,lint}) into ruling
 * records for a player's rulings.json.
 * @param {string} player @param {Array<object>} [rulings] @param {{by?:string, now?:Date}} [o]
 */
export function rulingRecords(player, rulings = DEFAULT_FRANKLIN_RULINGS, o = {}) {
  const at = (o.now ?? new Date()).toISOString();
  return rulings.map((r) => ({
    id: `ruling_${player}_${r.rule_id}`,
    kind: 'ruling',
    player,
    week: null,
    canon: 'canon',
    origin: 'jr',
    by: o.by ?? 'jr',
    created_at: at,
    approval: null,
    supersedes: null,
    note: null,
    rule_id: r.rule_id,
    text: r.text,
    lint: r.lint ? { level: r.lint.level, kinds: [...r.lint.kinds] } : null,
  }));
}

/** Remove texture markers, keeping the text. @param {string} body */
export function stripTextureMarkers(body) {
  return String(body).replaceAll(OPEN, '').replaceAll(CLOSE, '');
}

/**
 * Character ranges [start,end) of body that are exempt texture (including
 * the markers themselves).
 * @param {string} body
 * @returns {Array<[number,number]>}
 */
export function textureRanges(body) {
  const out = [];
  let i = 0;
  for (;;) {
    const s = body.indexOf(OPEN, i);
    if (s < 0) break;
    const after = s + OPEN.length;
    const c = body.indexOf(CLOSE, after);
    const nextOpen = body.indexOf(OPEN, after);
    if (c >= 0 && (nextOpen < 0 || c < nextOpen)) {
      out.push([s, c + CLOSE.length]);
      i = c + CLOSE.length;
    } else {
      const m = /\s/.exec(body.slice(after));
      const end = m ? after + m.index : body.length;
      out.push([s, end]);
      i = end;
    }
  }
  // Closing markers on their own are exempt characters too.
  let j = 0;
  for (;;) {
    const c = body.indexOf(CLOSE, j);
    if (c < 0) break;
    out.push([c, c + CLOSE.length]);
    j = c + CLOSE.length;
  }
  return out;
}

const inRanges = (ranges, s, e) => ranges.some(([a, b]) => s >= a && e <= b);

// Clock times and durations: 6:30, 0:21, 7pm, 7 p.m., 6 o'clock.
const TIME_RES = [
  /\b\d{1,2}:\d{2}(?:\s?[ap]\.?m\.?)?\b/gi,
  /\b\d{1,2}\s?[ap]\.?m\.?(?![a-z])/gi,
  /\b\d{1,2}\s?o['’]clock\b/gi,
];
const NUMBER_RE = /(?<![\w@#])\d[\d,]*(?:\.\d+)?/g; // not inside a handle or word (@treybtw22, W02)

/**
 * Numbers that ground a draft for one week: every numeric value of the
 * week's line, derived values and season-to-date, the game's week, scores,
 * quarter points, running quarter totals (half-time score), the margin, the
 * player's jersey number and age, the calendar year, and the checkpointed
 * national profile (followers, total, tier). Plus ctx.allowedNumbers.
 * @param {{facts?:object|null, profile?:object|null, allowedNumbers?:number[]}} ctx
 * @returns {Set<number>}
 */
export function groundedNumbers(ctx = {}) {
  const s = new Set(ctx.allowedNumbers ?? []);
  const addAll = (o) => {
    if (!o || typeof o !== 'object') return;
    for (const v of Object.values(o)) {
      if (typeof v === 'number' && Number.isFinite(v)) s.add(v);
      else if (v && typeof v === 'object') addAll(v);
    }
  };
  const f = ctx.facts;
  if (f) {
    addAll(f.line);
    addAll(f.derived);
    const g = f.game ?? {};
    for (const k of ['season_week', 'home_score', 'away_score', 'home_score_ot', 'away_score_ot']) if (typeof g[k] === 'number') s.add(g[k]);
    if (typeof g.home_score === 'number' && typeof g.away_score === 'number') s.add(Math.abs(g.home_score - g.away_score));
    for (const q of [g.home_quarters, g.away_quarters]) {
      if (!Array.isArray(q)) continue;
      let run = 0;
      for (const v of q) { if (typeof v === 'number') { s.add(v); run += v; s.add(run); } }
    }
    if (typeof f.jersey_num === 'number') s.add(f.jersey_num);
    if (typeof f.age === 'number') s.add(f.age);
    if (typeof f.week === 'string') s.add(Number(f.week.slice(0, 4)));
  }
  const p = ctx.profile;
  if (p) for (const k of ['followers_ig', 'followers_total', 'tier']) if (typeof p[k] === 'number') s.add(p[k]);
  return s;
}

function findAll(re, text) {
  const out = [];
  re.lastIndex = 0;
  let m;
  while ((m = re.exec(text))) { out.push([m.index, m.index + m[0].length, m[0]]); if (m[0] === '') re.lastIndex++; }
  return out;
}

function quotedSpans(body) {
  // Straight or curly double quotes; at least two words inside.
  const out = [];
  for (const [s, e, t] of findAll(/[“"]([^”"\n]{2,}?)[”"]/g, body)) {
    const inner = t.slice(1, -1).trim();
    if (inner.split(/\s+/).length >= 2) out.push([s, e, t]);
  }
  return out;
}

/** Strip one pair of quotes wrapping the whole body (archived posts are quoted whole). */
function unwrapWholeQuote(body) {
  const t = body.trim();
  const pairs = [['"', '"'], ['“', '”']];
  for (const [a, b] of pairs) {
    if (t.startsWith(a) && t.endsWith(b) && t.length >= 2) {
      const inner = t.slice(1, -1);
      if (!/[“”"]/.test(inner)) {
        const off = body.indexOf(a) + 1;
        return { text: inner, offset: off };
      }
    }
  }
  return { text: body, offset: 0 };
}

const RULING_DETECTORS = {
  /** A quoted span of 2+ words in a post (a body wrapped whole in one pair of quotes is not itself a quote). */
  feed_no_quotes(rec) {
    const { text, offset } = unwrapWholeQuote(rec.body);
    return quotedSpans(text).map(([s, e, t]) => ({ span: [s + offset, e + offset], text: `quote in a feed post: ${t}` }));
  },
  /** A follower count or milestone ("2,100 followers", "10K", "1M") in a post. */
  feed_no_follower_counts(rec) {
    const out = [];
    for (const [s, e, t] of findAll(/\b\d[\d,.]*\s?[kKmM]?\+?\s+(?:followers|follows|subs|subscribers)\b/g, rec.body)) out.push({ span: [s, e], text: `follower count in a feed post: ${t}` });
    for (const [s, e, t] of findAll(/\b\d[\d.]*\s?[kKmM]\b(?!\s*(?:yards|yds))/g, rec.body)) {
      if (!out.some((x) => s >= x.span[0] && e <= x.span[1])) out.push({ span: [s, e], text: `milestone number in a feed post: ${t}` });
    }
    for (const [s, e, t] of findAll(/\b(?:verified|blue check|milestone)\b/gi, rec.body)) out.push({ span: [s, e], text: `milestone/verification in a feed post: ${t}` });
    return out;
  },
  /** LSU named in a post, so JR sees it. */
  no_lsu_nag(rec) {
    return findAll(/\bLSU\b/g, rec.body).map(([s, e]) => ({ span: [s, e], text: 'LSU in a feed post (no LSU nag)' }));
  },
};

const PLAY_WORDS = 'Run|Catch|Play|Drive|Stiff-?Arm|Hurdle|Score|Touchdown|TD|Juke|Spin|Grab|Game';

/**
 * Lint one draft.
 * @param {object} record a message, post, or any record (body-less records get only structural lints)
 * @param {object} [ctx]
 * @param {object|null} [ctx.facts]   that week's facts_week
 * @param {object|null} [ctx.profile] checkpointed national profile ({followers_ig, followers_total, tier})
 * @param {Array<object>} [ctx.rulings] ruling records/objects ({rule_id, lint:{level, kinds}|null})
 * @param {number[]} [ctx.allowedNumbers] extra grounded numbers
 * @returns {Array<{level:'error'|'warn', code:string, span:[number,number]|null, text:string}>}
 */
export function lintDraft(record, ctx = {}) {
  const out = [];
  if (record?.kind === 'message' && record.author === 'player' && record.origin !== 'jr') {
    out.push({ level: 'error', code: 'PLAYER_LINE_NOT_JR', span: null, text: `player line from origin '${record.origin}': only JR writes the player's lines` });
  }
  const body = typeof record?.body === 'string' ? record.body : null;
  if (body === null) return out;

  const texture = textureRanges(body);
  const times = TIME_RES.flatMap((re) => findAll(re, body)).map(([s, e]) => [s, e]);
  const grounded = groundedNumbers(ctx);
  const suspect = new Map();
  if (ctx.facts?.flags) {
    for (const [field, flag] of Object.entries(ctx.facts.flags)) {
      const v = ctx.facts.line?.[field];
      if (flag === 'suspect' && typeof v === 'number') suspect.set(v, field);
    }
  }

  for (const [s, e, t] of findAll(NUMBER_RE, body)) {
    // Trim trailing separators ("10," at a clause end).
    let tok = t; let end = e;
    while (/[,.]$/.test(tok)) { tok = tok.slice(0, -1); end--; }
    if (!tok) continue;
    if (inRanges(texture, s, end) || inRanges(times, s, end)) continue;
    const value = Number(tok.replaceAll(',', ''));
    if (!Number.isFinite(value)) continue;
    if (suspect.has(value)) {
      out.push({ level: 'error', code: 'SUSPECT_FIELD', span: [s, end], text: `${tok} equals ${suspect.get(value)}, which is flagged suspect for this week` });
    } else if (!grounded.has(value)) {
      out.push({ level: 'warn', code: 'NUMBER_UNGROUNDED', span: [s, end], text: `${tok} is not in this week's facts, season to date or the checkpointed profile (mark texture with {texture}…{/texture})` });
    }
  }

  for (const [s, e, t] of findAll(/\d+(?:\.\d+)?\s?(?:%|percent\b)/gi, body)) {
    const win = body.slice(Math.max(0, s - 40), Math.min(body.length, e + 40));
    if (/\bsnaps?\b|\bdowns?\b/i.test(win)) {
      out.push({ level: 'error', code: 'RATE_NO_DENOMINATOR', span: [s, e], text: `${t} near snaps/downs: DOWNSPLAYED has no team-plays denominator` });
    }
  }

  const named = [
    ...findAll(/\b(?:the\s+)?\d+[- ]yarder\b/gi, body),
    ...findAll(new RegExp(`\\bThe(?:\\s+[A-Z][\\w'’-]*){1,3}\\s+(?:${PLAY_WORDS})\\b`, 'g'), body),
    ...quotedSpans(body).filter(([, , t]) => new RegExp(`\\b(?:${PLAY_WORDS}|yarder)\\b`, 'i').test(t) && t.trim().split(/\s+/).length <= 5),
  ];
  const seen = [];
  for (const [s, e, t] of named) {
    if (seen.some(([a, b]) => s < b && e > a)) continue;
    seen.push([s, e]);
    out.push({ level: 'warn', code: 'NAMED_MOMENT', span: [s, e], text: `possible name for a play: "${t.trim()}" — named moments are JR's (raise a named_moment candidate)` });
  }

  for (const r of ctx.rulings ?? []) {
    if (!r?.lint) continue;
    const kinds = r.lint.kinds ?? ['post'];
    if (!kinds.includes(record.kind)) continue;
    const det = RULING_DETECTORS[r.rule_id];
    if (!det) continue;
    for (const hit of det(record)) {
      out.push({ level: r.lint.level ?? 'error', code: r.rule_id, span: hit.span, text: hit.text });
    }
  }
  return out;
}

/** True when any finding is an error. @param {Array<{level:string}>} findings */
export function hasErrors(findings) {
  return findings.some((f) => f.level === 'error');
}
