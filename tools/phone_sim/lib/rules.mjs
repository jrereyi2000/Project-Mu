// Phone-sim rules: national-profile tiers, the IG DM gate, one thread per
// person per channel, and "only JR writes the player's lines".
// Source: docs/in_progress/PHONE_SIM_PLAN.md §2.5; the tier table in
// docs/canonical_profiles/PHONE_LAYER.md §National profile.

import { PhoneSimError } from './model.mjs';

/**
 * National-profile tiers by IG follower count, with **inclusive integer
 * bounds**. Read from the PHONE_LAYER.md table: Tier 0 is "< 10k", Tier 1
 * "10k–100k", Tier 2 "100k–500k", Tier 3 "500k–1.5M", Tier 4 "> 1.5M". The
 * shared edges are resolved upward (10,000 is Tier 1; 100,000 Tier 2;
 * 500,000 Tier 3), except 1.5M: the table says Tier 4 is strictly above
 * 1.5M, so 1,500,000 is Tier 3 and 1,500,001 is Tier 4.
 * @type {ReadonlyArray<{tier:number,min:number,max:number,label:string}>}
 */
export const TIERS = Object.freeze([
  Object.freeze({ tier: 0, min: 0, max: 9_999, label: 'No profile' }),
  Object.freeze({ tier: 1, min: 10_000, max: 99_999, label: 'Local' }),
  Object.freeze({ tier: 2, min: 100_000, max: 499_999, label: 'City/regional' }),
  Object.freeze({ tier: 3, min: 500_000, max: 1_500_000, label: 'National star' }),
  Object.freeze({ tier: 4, min: 1_500_001, max: Infinity, label: 'Superstar' }),
]);

/**
 * Tier for an IG follower count (non-negative number; fractions are floored).
 * @param {number} followers
 * @returns {number} 0..4
 */
export function tierFor(followers) {
  if (typeof followers !== 'number' || !Number.isFinite(followers) || followers < 0) {
    throw new PhoneSimError('BAD_FOLLOWERS', `followers must be a non-negative number, got ${followers}`);
  }
  const f = Math.floor(followers);
  for (const t of TIERS) if (f >= t.min && f <= t.max) return t.tier;
  return 4;
}

/**
 * Minimum national-profile tier at which each sender kind may open an IG DM
 * thread (§2.5). `media_request` (M-4597: a beat writer's access ask) and
 * `cast` (written family/friends/partner) are always allowed.
 * @type {Readonly<Record<string, number>>}
 */
export const IG_GATE = Object.freeze({
  media_request: 0,
  cast: 0,
  school_woman: 1,
  local_business: 1,
  city_woman: 2,
  regional_brand: 2,
  ig_model: 3,
  national_brand: 3,
  celebrity: 4,
});

/**
 * Whether a sender kind may DM at a tier (no throw).
 * @param {string} senderKind a key of IG_GATE (a person's `sender_kind`, or `cast`)
 * @param {number} tier
 * @returns {boolean}
 */
export function igAllowed(senderKind, tier) {
  if (!Object.hasOwn(IG_GATE, senderKind)) return false;
  return Number(tier) >= IG_GATE[senderKind];
}

/**
 * Throws unless `senderKind` may open an IG thread at `tier`.
 * Codes: IG_GATE_UNKNOWN_SENDER (not a key of IG_GATE), IG_GATED.
 * @param {string} senderKind
 * @param {number} tier
 */
export function assertIgAllowed(senderKind, tier) {
  if (!Object.hasOwn(IG_GATE, senderKind)) {
    throw new PhoneSimError('IG_GATE_UNKNOWN_SENDER',
      `IG gate: unknown sender kind "${senderKind}" (give the person a sender_kind from ${Object.keys(IG_GATE).join(', ')})`);
  }
  if (!igAllowed(senderKind, tier)) {
    throw new PhoneSimError('IG_GATED',
      `IG gate: a ${senderKind} needs Tier ${IG_GATE[senderKind]}+, the player is Tier ${tier}`);
  }
}

/**
 * Throws ONE_THREAD if `threads` already holds a thread for the same
 * (player, channel, person).
 * @param {Array<{player:string,channel:string,person:string,id?:string}>} threads existing thread records
 * @param {{player:string,channel:string,person:string}} key
 */
export function assertOneThread(threads, key) {
  const hit = threads.find((t) => t.player === key.player && t.channel === key.channel && t.person === key.person);
  if (hit) {
    throw new PhoneSimError('ONE_THREAD',
      `one thread per person per channel: ${key.player}:${key.channel}:${key.person} already exists (${hit.id ?? 'existing'})`);
  }
}

/**
 * Throws PLAYER_LINE_NOT_JR when a message authored by the player did not
 * come from JR (origin 'jr').
 * @param {{kind?:string,author?:string,origin?:string}} rec
 */
export function assertPlayerLineIsJr(rec) {
  if (rec.kind === 'message' && rec.author === 'player' && rec.origin !== 'jr') {
    throw new PhoneSimError('PLAYER_LINE_NOT_JR',
      `only JR writes the player's lines: message ${rec.id ?? ''} has author 'player' and origin '${rec.origin}'`);
  }
}
