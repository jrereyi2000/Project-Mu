import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { createHash } from 'node:crypto';
import { approve, veto, checkpointMarkdown, assertJrToken, STATE_ALLOWED_KEYS } from '../lib/approve.mjs';
import { buildPacket, markProposed } from '../lib/packet.mjs';
import { openStore } from '../lib/store.mjs';
import { ingestFacts, addFacts } from '../lib/facts.mjs';
import { rulingRecords } from '../lib/lint.mjs';
import { makeRecord } from '../lib/model.mjs';
import { tmpDir, PLAYER, person, thread, message, post, candidate, syntheticSnapshot, writeJson } from './helpers/fixtures.mjs';

const TOKEN = 'test-jr-token-not-real';
const config = { jr_token_sha256: createHash('sha256').update(TOKEN).digest('hex') };
const env = { MU_COORD_JR_TOKEN: TOKEN };
const NOW = new Date('2026-12-12T10:00:00Z');

function seed() {
  const dir = tmpDir();
  const stateFile = writeJson(path.join(dir, 'kavon-franklin.json'), {
    about: 'keep me',
    player: { slug: 'franklin', name: "Ka'Von Franklin", pgid_in_canonical_save: 1 },
    sessions: { persons: [{ person: 'amaya' }] },
    national_profile: { handle: 'kavonfranklin22', followers_ig: 2100, tier: 0, brand_deals: [], history: [{ week: '2028 W1', followers_ig: 2100, tier: 0, reasons: ['spawn'] }] },
    homepage_index: { ig: {}, imessage: { amaya: { label: 'franklin-amaya-imessage', session_id: 'ses_1', status: 'active person session', last_touched: '2028 Week 1' } } },
    open_threads: [{ id: 'gatorade-debt', text: 'The Gatorade Amaya says he owes her.', status: 'open' }],
    weekly_facts: [{ label: 'x' }],
    last_updated: '2026-12-11',
    updated_by: 'canon-timeline',
  });
  const s = openStore({ dataRoot: path.join(dir, 'phone'), player: PLAYER, stateFile });
  addFacts(s, ingestFacts(writeJson(path.join(dir, 'snap.json'), syntheticSnapshot()), { player: PLAYER, pgid: 1, seasonYearBase: 2026 }));
  s.writeRulings(rulingRecords(PLAYER));
  s.append(person('amaya', { name: 'Amaya Reed' }));
  s.append(person('dell', { name: 'Dell Marceaux', person_kind: 'account', tag: 'INVENTED-DRAFT', handle: 'dellmarceaux' }));
  const t = s.append(thread('amaya', 'imessage', { session: { label: 'franklin-amaya-imessage', opencode_session_id: 'ses_1' } }));
  const m1 = s.append(message(t.id, 1, { body: 'you went for 318 and still owe me a gatorade' }));
  const m2 = s.append(message(t.id, 2, { author: 'player', origin: 'jr', by: 'jr', body: 'ill bring two' }));
  const p1 = s.append(post('dell', 'Final: UL Monroe 41, Tulane 27. Franklin: 156 rushing, 162 receiving.'));
  const bad = s.append(post('dell', 'Franklin after: "we just kept running it"'));
  const move = s.append(makeRecord('profile_move', { player: PLAYER, week: '2028-W02', origin: 'agent', by: 'm (franklin-college)', followers_ig: 6400, tier: 0, reasons: ['318 scrimmage at Tulane'] }));
  const loop = s.append(candidate('Gatorade debt now two bottles.', { key: 'gatorade-debt', refs: [t.id], status: 'open' }));
  return { dir, stateFile, s, t, m1, m2, p1, bad, move, loop };
}

test('no token -> refused; wrong token -> refused; unconfigured hash -> refused', () => {
  const { s, p1 } = seed();
  assert.throws(() => approve(s, { week: '2028-W02', items: [p1.id], env: {}, config }), { code: 'JR_TOKEN_MISSING' });
  assert.throws(() => approve(s, { week: '2028-W02', items: [p1.id], env: { MU_COORD_JR_TOKEN: 'nope' }, config }), { code: 'JR_TOKEN_MISMATCH' });
  assert.throws(() => approve(s, { week: '2028-W02', items: [p1.id], env, config: { jr_token_sha256: null } }), { code: 'JR_TOKEN_NOT_CONFIGURED' });
  assert.throws(() => veto(s, { week: '2028-W02', items: [p1.id], env: {}, config }), { code: 'JR_TOKEN_MISSING' });
  const shipped = JSON.parse(fs.readFileSync(new URL('../config.json', import.meta.url), 'utf8'));
  assert.equal(shipped.jr_token_sha256, null);
  assert.throws(() => assertJrToken(env, shipped), { code: 'JR_TOKEN_NOT_CONFIGURED' });
  assert.equal(s.get(p1.id).canon, 'draft');
  assert.equal(s.list('approval').length, 0);
});

test('error lint without an override -> refused; with an override reason -> approved', () => {
  const { s, bad } = seed();
  assert.throws(() => approve(s, { week: '2028-W02', items: [bad.id], env, config }), { code: 'LINT_ERRORS' });
  assert.throws(() => approve(s, { week: '2028-W02', items: [bad.id], env, config, overrides: { [bad.id]: '  ' } }), { code: 'LINT_ERRORS' });
  assert.equal(s.list('approval').length, 0);
  const r = approve(s, { week: '2028-W02', items: [bad.id], env, config, overrides: { [bad.id]: 'JR allows this one quote' }, now: NOW });
  assert.equal(s.get(bad.id).canon, 'canon');
  assert.deepEqual(r.approval.overrides, { [bad.id]: 'JR allows this one quote' });
});

test('approve flips draft -> canon, writes the approval, and patches only the allowed state keys', () => {
  const { s, stateFile, t, m1, m2, p1, bad, move, loop } = seed();
  const before = JSON.parse(fs.readFileSync(stateFile, 'utf8'));
  const packet = buildPacket(s, { week: '2028-W02' });
  assert.ok(packet.items.find((i) => i.id === bad.id).lint.some((f) => f.code === 'feed_no_quotes'));
  assert.equal(markProposed(s, packet.items.map((i) => i.id)).length, 6, 'the six draft records move to proposed');
  const r = approve(s, { week: '2028-W02', items: 'all', except: [bad.id], ref: 'M-9999', note: 'week 2 ok', env, config, stateFilePath: stateFile, now: NOW });
  assert.equal(r.statePatched, true);
  for (const id of [m1.id, m2.id, p1.id, move.id, loop.id]) {
    assert.equal(s.get(id).canon, 'canon', id);
    assert.equal(s.get(id).approval, r.approval.id);
  }
  assert.equal(s.get(bad.id).canon, 'proposed');
  const a = s.get(r.approval.id);
  assert.equal(a.decision, 'approve');
  assert.equal(a.board_ref, 'M-9999');
  assert.equal(a.chat_note, 'week 2 ok');
  assert.ok(!a.items.includes(bad.id));
  assert.throws(() => s.update(m1.id, { body: 'edit' }), { code: 'CANON_IMMUTABLE' });

  const raw = fs.readFileSync(stateFile, 'utf8');
  assert.ok(raw.endsWith('}\n'));
  assert.ok(raw.includes('\n  "about": "keep me"'));
  const after = JSON.parse(raw);
  for (const k of Object.keys(before)) if (!STATE_ALLOWED_KEYS.includes(k)) assert.deepEqual(after[k], before[k], k);
  assert.deepEqual(Object.keys(after), Object.keys(before));
  assert.equal(after.national_profile.followers_ig, 6400);
  assert.equal(after.national_profile.tier, 0);
  assert.equal(after.national_profile.handle, 'kavonfranklin22');
  assert.equal(after.national_profile.history.length, 2);
  assert.deepEqual(after.national_profile.history[1], { week: '2028 W2', followers_ig: 6400, tier: 0, reasons: ['318 scrimmage at Tulane'], approval: r.approval.id });
  assert.deepEqual(after.open_threads, [{ id: 'gatorade-debt', text: 'Gatorade debt now two bottles.', status: 'open' }]);
  assert.deepEqual(after.homepage_index.imessage.amaya, { label: 'franklin-amaya-imessage', session_id: 'ses_1', status: 'active person session', last_touched: '2028 Week 2' });
  assert.equal(after.last_updated, '2026-12-12');
  assert.equal(after.updated_by, `phone-sim approve (${r.approval.id})`);
  assert.equal(t.id, 'franklin:imessage:amaya');

  // Already decided records cannot be approved again.
  assert.throws(() => approve(s, { week: '2028-W02', items: [p1.id], env, config }), { code: 'ALREADY_DECIDED' });
});

test('veto marks items vetoed and leaves the state file alone', () => {
  const { s, stateFile, p1 } = seed();
  const before = fs.readFileSync(stateFile, 'utf8');
  const r = veto(s, { week: '2028-W02', items: [p1.id], env, config, stateFilePath: stateFile, ref: 'M-1' });
  assert.equal(r.statePatched, false);
  assert.equal(s.get(p1.id).canon, 'vetoed');
  assert.equal(s.get(r.approval.id).decision, 'veto');
  assert.equal(fs.readFileSync(stateFile, 'utf8'), before);
});

test('checkpointMarkdown summarises canon records only', () => {
  const { s, p1, bad } = seed();
  approve(s, { week: '2028-W02', items: 'all', except: [bad.id], env, config, ref: 'M-9999', now: NOW });
  const md = checkpointMarkdown(s, { week: '2028-W02' });
  assert.match(md, /### Phone layer — 2028 Week 2/);
  assert.match(md, /M-9999/);
  assert.match(md, /Amaya Reed \(iMessage\): 2 approved messages/);
  assert.match(md, /1 approved post from 1 account: @dellmarceaux ×1/);
  assert.match(md, /6400 IG followers, Tier 0/);
  assert.match(md, /Gatorade debt now two bottles/);
  assert.ok(!md.includes('we just kept running it'));
  assert.equal(s.get(p1.id).canon, 'canon');
});
