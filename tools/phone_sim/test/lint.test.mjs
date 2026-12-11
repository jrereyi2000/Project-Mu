import { test } from 'node:test';
import assert from 'node:assert/strict';
import path from 'node:path';
import { lintDraft, DEFAULT_FRANKLIN_RULINGS, rulingRecords, textureRanges, stripTextureMarkers, hasErrors } from '../lib/lint.mjs';
import { ingestFacts } from '../lib/facts.mjs';
import { validateRecord } from '../lib/model.mjs';
import { tmpDir, PLAYER, post, message, syntheticSnapshot, writeJson } from './helpers/fixtures.mjs';

const [W1, W2] = ingestFacts(writeJson(path.join(tmpDir(), 'snap.json'), syntheticSnapshot()), { player: PLAYER, pgid: 1, seasonYearBase: 2026 });
const ctx = { facts: W2, profile: { followers_ig: 2100, tier: 0 }, rulings: rulingRecords(PLAYER) };
const codes = (fs) => fs.map((f) => f.code);
const msg = (body, extra) => message(`${PLAYER}:imessage:dre`, 1, { body, ...extra });

test('grounded numbers pass; an ungrounded number warns', () => {
  assert.deepEqual(lintDraft(msg('156 on the ground and 41-27, damn near 318 from scrimmage'), ctx), []);
  assert.deepEqual(lintDraft(msg('24-14 at the half and he still had 20 carries'), ctx), [], 'running quarter totals and the line are grounded');
  assert.deepEqual(lintDraft(msg('2,100 people follow you now, No. 22'), ctx), []);
  const f = lintDraft(msg('bro you had 212 yards'), ctx);
  assert.deepEqual(codes(f), ['NUMBER_UNGROUNDED']);
  assert.equal(f[0].level, 'warn');
  assert.deepEqual(f[0].span, [12, 15]);
});

test('{texture} spans, clock times and handles are exempt', () => {
  assert.deepEqual(lintDraft(msg('weights at 6:30 then track at 7pm, 6 o\'clock tomorrow'), ctx), []);
  assert.deepEqual(lintDraft(msg('the {texture}13-year group chat is loud'), ctx), [], 'bare marker exempts the next token');
  assert.deepEqual(lintDraft(msg('{texture}worked 7 to 7, 13 hours{/texture} so no'), ctx), [], 'closed span exempts all inside');
  assert.deepEqual(codes(lintDraft(msg('{texture}17-year group chat and 17 more'), ctx)), ['NUMBER_UNGROUNDED']);
  assert.deepEqual(lintDraft(post('trey', '@treybtw22 says hi'), { ...ctx, rulings: [] }), []);
  assert.equal(stripTextureMarkers('{texture}13-year{/texture} chat'), '13-year chat');
  assert.deepEqual(textureRanges('a {texture}b c'), [[2, 12]]);
});

test('a snap percentage errors (no denominator)', () => {
  const f = lintDraft(msg('he played 85% of the snaps'), ctx);
  assert.ok(codes(f).includes('RATE_NO_DENOMINATOR'));
  assert.ok(hasErrors(f));
  assert.ok(codes(lintDraft(msg('on the field for 60 downs, like 80 percent'), ctx)).includes('RATE_NO_DENOMINATOR'));
  assert.ok(!codes(lintDraft(msg('battery at 85%'), ctx)).includes('RATE_NO_DENOMINATOR'));
});

test('a suspect number errors', () => {
  const f = lintDraft(post('hawkwire', '169 yards after the catch on 162 receiving'), ctx);
  const s = f.filter((x) => x.code === 'SUSPECT_FIELD');
  assert.equal(s.length, 1);
  assert.equal(s[0].level, 'error');
  assert.match(s[0].text, /RECEIVEYARDSAFTER/);
  // In week 1 the field is not suspect, so 65 is just grounded.
  assert.deepEqual(lintDraft(msg('65 after the catch'), { ...ctx, facts: W1 }), []);
});

test('a quote in a feed post errors under feed_no_quotes; a whole-body quote wrapper does not', () => {
  const f = lintDraft(post('dell', 'Franklin after the game: "we just kept running it"'), ctx);
  const q = f.filter((x) => x.code === 'feed_no_quotes');
  assert.equal(q.length, 1);
  assert.equal(q[0].level, 'error');
  assert.deepEqual(lintDraft(post('ulm', '"Final: UL Monroe 41, Tulane 27."'), ctx), []);
  assert.deepEqual(codes(lintDraft(msg('he said "we just kept running it"'), ctx)), [], 'rulings apply to posts only');
});

test('feed_no_follower_counts and no_lsu_nag', () => {
  const f = lintDraft(post('belt', 'kid is at 2,100 followers and LSU passed on him'), ctx);
  assert.ok(f.some((x) => x.code === 'feed_no_follower_counts' && x.level === 'error'));
  assert.ok(f.some((x) => x.code === 'no_lsu_nag' && x.level === 'warn'));
  assert.ok(codes(lintDraft(post('belt', 'road to 10K'), ctx)).includes('feed_no_follower_counts'));
});

test('a named-moment candidate is raised', () => {
  const f = lintDraft(post('dell', 'For now the 62-yarder speaks for him.'), { ...ctx, facts: W1 });
  assert.deepEqual(codes(f), ['NAMED_MOMENT']);
  assert.equal(f[0].level, 'warn');
  assert.ok(codes(lintDraft(msg('everybody calling it The Levee Run'), ctx)).includes('NAMED_MOMENT'));
  assert.ok(codes(lintDraft(msg('they named it "the tulane catch" already'), ctx)).includes('NAMED_MOMENT'));
});

test('PLAYER_LINE_NOT_JR on a player line from an agent', () => {
  const rec = { ...msg('ok mama'), author: 'player', origin: 'agent' };
  assert.deepEqual(codes(lintDraft(rec, ctx)), ['PLAYER_LINE_NOT_JR']);
  assert.deepEqual(lintDraft({ ...rec, origin: 'jr' }, ctx), []);
});

test('DEFAULT_FRANKLIN_RULINGS: five rulings, three lintable, valid records', () => {
  assert.equal(DEFAULT_FRANKLIN_RULINGS.length, 5);
  assert.deepEqual(DEFAULT_FRANKLIN_RULINGS.filter((r) => r.lint).map((r) => r.rule_id).sort(), ['feed_no_follower_counts', 'feed_no_quotes', 'no_lsu_nag']);
  for (const r of rulingRecords(PLAYER)) validateRecord(r);
});
