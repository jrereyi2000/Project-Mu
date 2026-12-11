import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { TIERS, tierFor, IG_GATE, igAllowed, assertIgAllowed, assertOneThread, assertPlayerLineIsJr } from '../lib/rules.mjs';
import { openStore } from '../lib/store.mjs';
import { tmpDir, PLAYER, person, thread, message, writeJson } from './helpers/fixtures.mjs';

test('tierFor boundaries follow the PHONE_LAYER table', () => {
  assert.equal(tierFor(0), 0);
  assert.equal(tierFor(2100), 0);
  assert.equal(tierFor(9_999), 0);
  assert.equal(tierFor(10_000), 1);
  assert.equal(tierFor(99_999), 1);
  assert.equal(tierFor(100_000), 2);
  assert.equal(tierFor(499_999), 2);
  assert.equal(tierFor(500_000), 3);
  assert.equal(tierFor(1_500_000), 3);
  assert.equal(tierFor(1_500_001), 4);
  assert.equal(tierFor(2_700_000), 4);
  assert.throws(() => tierFor(-1), { code: 'BAD_FOLLOWERS' });
  assert.equal(TIERS.length, 5);
});

test('IG gate: city_woman refused at Tier 1, media_request and cast allowed at Tier 0', () => {
  assert.throws(() => assertIgAllowed('city_woman', 1), { code: 'IG_GATED' });
  assert.doesNotThrow(() => assertIgAllowed('city_woman', 2));
  assert.doesNotThrow(() => assertIgAllowed('media_request', 0));
  assert.doesNotThrow(() => assertIgAllowed('cast', 0));
  assert.throws(() => assertIgAllowed('school_woman', 0), { code: 'IG_GATED' });
  assert.throws(() => assertIgAllowed('celebrity', 3), { code: 'IG_GATED' });
  assert.throws(() => assertIgAllowed('stranger', 4), { code: 'IG_GATE_UNKNOWN_SENDER' });
  assert.equal(igAllowed('celebrity', 4), true);
  assert.equal(IG_GATE.national_brand, 3);
});

test('store enforces the IG gate from the tier option or the state file', () => {
  const root = tmpDir();
  const s = openStore({ dataRoot: root, player: PLAYER, tier: 1 });
  s.append(person('jade', { person_kind: 'generated', tag: 'INVENTED-DRAFT', sender_kind: 'city_woman', canon: 'draft', origin: 'agent', by: 'm (ig)' }));
  s.append(person('dell', { person_kind: 'account', tag: 'INVENTED-DRAFT', sender_kind: 'media_request' }));
  s.append(person('nobody', { person_kind: 'generated', tag: 'INVENTED-DRAFT' }));
  assert.throws(() => s.append(thread('jade', 'ig')), { code: 'IG_GATED' });
  assert.throws(() => s.append(thread('nobody', 'ig')), { code: 'IG_GATE_UNKNOWN_SENDER' });
  assert.throws(() => s.append(thread('ghost', 'ig')), { code: 'PERSON_UNKNOWN' });

  const stateFile = writeJson(path.join(root, 'state.json'), { national_profile: { tier: 0 } });
  const s0 = openStore({ dataRoot: root, player: PLAYER, stateFile });
  s0.append(thread('dell', 'ig'));
  assert.equal(s0.list('thread', { channel: 'ig' }).length, 1);
  fs.writeFileSync(stateFile, JSON.stringify({ national_profile: { tier: 2 } }));
  s0.append(thread('jade', 'ig'));
  assert.equal(s0.list('thread', { channel: 'ig' }).length, 2);
});

test('a second thread for the same person and channel is refused', () => {
  const s = openStore({ dataRoot: tmpDir(), player: PLAYER });
  s.append(person('amaya'));
  s.append(thread('amaya', 'imessage'));
  assert.throws(() => s.append(thread('amaya', 'imessage')), { code: 'ONE_THREAD' });
  assert.throws(() => assertOneThread(s.list('thread'), { player: PLAYER, channel: 'imessage', person: 'amaya' }), { code: 'ONE_THREAD' });
  assert.doesNotThrow(() => assertOneThread(s.list('thread'), { player: PLAYER, channel: 'ig', person: 'amaya' }));
  // a status change of the same thread is an update, not a second thread
  const t = s.list('thread')[0];
  assert.equal(t.canon, 'canon');
  const s2 = openStore({ dataRoot: tmpDir(), player: PLAYER });
  s2.append(person('ray'));
  s2.append(thread('ray', 'imessage', { canon: 'draft', origin: 'agent', by: 'm (x)' }));
  s2.update('franklin:imessage:ray', { status: 'dormant' });
  assert.equal(s2.get('franklin:imessage:ray').status, 'dormant');
});

test("author 'player' from an agent is refused", () => {
  assert.throws(() => assertPlayerLineIsJr({ kind: 'message', author: 'player', origin: 'agent' }), { code: 'PLAYER_LINE_NOT_JR' });
  assert.throws(() => assertPlayerLineIsJr({ kind: 'message', author: 'player', origin: 'import' }), { code: 'PLAYER_LINE_NOT_JR' });
  assert.doesNotThrow(() => assertPlayerLineIsJr({ kind: 'message', author: 'player', origin: 'jr' }));
  assert.doesNotThrow(() => assertPlayerLineIsJr({ kind: 'message', author: 'person', origin: 'agent' }));
  const s = openStore({ dataRoot: tmpDir(), player: PLAYER });
  s.append(person('dre'));
  const t = s.append(thread('dre'));
  assert.throws(() => s.append(message(t.id, 1, { author: 'player' })), { code: 'PLAYER_LINE_NOT_JR' });
});
