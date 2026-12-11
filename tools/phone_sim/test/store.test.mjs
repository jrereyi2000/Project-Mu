import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fork } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { openStore, threadFileName } from '../lib/store.mjs';
import { newId, threadId, weekId, validateRecord, makeRecord } from '../lib/model.mjs';
import { tmpDir, PLAYER, person, thread, message, post, candidate } from './helpers/fixtures.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));

test('model helpers: ids, thread ids, week ids, validation', () => {
  assert.match(newId('post'), /^post_[0-9a-z]+_[0-9a-f]{8}$/);
  assert.equal(threadId('franklin', 'imessage', 'amaya'), 'franklin:imessage:amaya');
  assert.equal(weekId(2028, 2), '2028-W02');
  assert.throws(() => threadId('franklin', 'sms', 'amaya'), /channel/);
  assert.throws(() => validateRecord({ kind: 'post', id: 'x' }), { code: 'INVALID_RECORD' });
  const p = post('dell', 'hello');
  assert.equal(validateRecord(p), true);
  assert.throws(() => validateRecord({ ...p, week: '2028-2' }), /week id/);
  assert.throws(() => validateRecord({ ...p, canon: 'final' }), /canon/);
  assert.throws(() => makeRecord('thread', { id: 'franklin:imessage:x', player: PLAYER, origin: 'import', by: 'i', channel: 'imessage', person: 'y', status: 'active' }), /thread id must be/);
});

test('append and reload; layout on disk', () => {
  const root = tmpDir();
  const s = openStore({ dataRoot: root, player: PLAYER });
  s.append(person('amaya'));
  const t = s.append(thread('amaya'));
  s.append(message(t.id, 1));
  s.append(post('dell', 'final'));
  s.append(candidate('gatorade'));
  const dir = path.join(root, PLAYER);
  for (const f of ['people.jsonl', 'threads.jsonl', 'candidates.jsonl', path.join('feed', '2028-W02.jsonl'), path.join('messages', 'franklin--imessage--amaya.jsonl')]) {
    assert.ok(fs.existsSync(path.join(dir, f)), f);
  }
  assert.equal(threadFileName('franklin:imessage:amaya'), 'franklin--imessage--amaya.jsonl');
  const s2 = openStore({ dataRoot: root, player: PLAYER });
  assert.equal(s2.list('person').length, 1);
  assert.equal(s2.messages(t.id).length, 1);
  assert.equal(s2.feed('2028-W02').length, 1);
  assert.deepEqual(s2.weeks(), ['2028-W02']);
  assert.equal(s2.get(t.id).person, 'amaya');
  assert.equal(s2.nextSeq(t.id), 2);
  assert.deepEqual(s2.warnings, []);
  assert.equal(fs.existsSync(s2.lockPath), false, 'lock released');
});

test('last line by id wins; a new id cannot reuse an existing one', () => {
  const s = openStore({ dataRoot: tmpDir(), player: PLAYER });
  const p = s.append(post('dell', 'v1'));
  s.update(p.id, { body: 'v2' });
  s.append({ ...p, body: 'v3' }, { update: true });
  assert.equal(s.get(p.id).body, 'v3');
  assert.equal(s.feed('2028-W02').length, 1);
  const lines = fs.readFileSync(path.join(s.dir, 'feed', '2028-W02.jsonl'), 'utf8').trim().split('\n');
  assert.equal(lines.length, 3);
  assert.throws(() => s.append({ ...p, body: 'dup' }), { code: 'DUPLICATE_ID' });
  assert.throws(() => s.update('post_nope', { body: 'x' }), { code: 'UNKNOWN_ID' });
});

test('a canon record refuses a change line and accepts a supersedes record', () => {
  const s = openStore({ dataRoot: tmpDir(), player: PLAYER });
  const p = s.append(post('dell', 'canon text', { canon: 'canon', origin: 'import', by: 'import:test' }));
  assert.throws(() => s.update(p.id, { body: 'edited' }), { code: 'CANON_IMMUTABLE' });
  assert.throws(() => s.update(p.id, { canon: 'vetoed' }), { code: 'CANON_IMMUTABLE' });
  const fix = s.append(post('dell', 'corrected', { supersedes: p.id, note: 'typo fix (README rule 7)' }));
  assert.equal(s.get(fix.id).supersedes, p.id);
  assert.equal(s.get(p.id).body, 'canon text');
  assert.throws(() => s.append(post('dell', 'x', { supersedes: 'post_missing' })), { code: 'SUPERSEDES_UNKNOWN' });
});

test('store refuses a player line not from JR, a message in an unknown thread, and a taken seq', () => {
  const s = openStore({ dataRoot: tmpDir(), player: PLAYER });
  s.append(person('amaya'));
  const t = s.append(thread('amaya'));
  assert.throws(() => s.append(message(t.id, 1, { author: 'player', origin: 'agent' })), { code: 'PLAYER_LINE_NOT_JR' });
  s.append(message(t.id, 1, { author: 'player', origin: 'jr', by: 'jr' }));
  assert.throws(() => s.append(message(t.id, 1)), { code: 'SEQ_TAKEN' });
  assert.throws(() => s.append(message('franklin:imessage:ghost', 1)), { code: 'THREAD_UNKNOWN' });
  assert.throws(() => s.append(post('dell', 'x', { player: 'davis' })), { code: 'PLAYER_MISMATCH' });
});

test('a torn final line is skipped and reported; the next append starts a fresh line', () => {
  const s = openStore({ dataRoot: tmpDir(), player: PLAYER });
  const a = s.append(candidate('one'));
  const file = path.join(s.dir, 'candidates.jsonl');
  fs.appendFileSync(file, '{"id":"candidate_torn","kind":"cand');
  const s2 = openStore({ dataRoot: s.dataRoot, player: PLAYER });
  assert.equal(s2.list('candidate').length, 1);
  assert.equal(s2.warnings.length, 1);
  assert.match(s2.warnings[0], /candidates\.jsonl:2: torn final line skipped/);
  const b = s2.append(candidate('two'));
  assert.deepEqual(s2.list('candidate').map((c) => c.id), [a.id, b.id]);
  assert.match(s2.warnings[0], /unparseable line skipped/);
});

test('a stale lock is broken; a live lock times out', () => {
  const root = tmpDir();
  const s = openStore({ dataRoot: root, player: PLAYER, staleMs: 50, lockTimeoutMs: 2000 });
  fs.writeFileSync(s.lockPath, '999999 stale\n');
  const old = new Date(Date.now() - 5000);
  fs.utimesSync(s.lockPath, old, old);
  s.append(candidate('after stale'));
  assert.equal(s.list('candidate').length, 1);
  const s2 = openStore({ dataRoot: root, player: PLAYER, staleMs: 60_000, lockTimeoutMs: 100 });
  fs.writeFileSync(s2.lockPath, `${process.pid} live\n`);
  assert.throws(() => s2.append(candidate('blocked')), { code: 'LOCK_TIMEOUT' });
  fs.rmSync(s2.lockPath);
});

test('the lock holds with two writers appending 200 records each (R5)', async () => {
  const root = tmpDir();
  const child = path.join(here, 'helpers', 'append_child.mjs');
  const run = (tag) => new Promise((resolve, reject) => {
    const cp = fork(child, [root, PLAYER, tag, '200'], { stdio: ['ignore', 'inherit', 'inherit', 'ipc'] });
    cp.on('exit', (code) => (code === 0 ? resolve() : reject(new Error(`${tag} exited ${code}`))));
  });
  await Promise.all([run('a'), run('b')]);
  const s = openStore({ dataRoot: root, player: PLAYER });
  const ids = s.list('candidate').map((c) => c.id);
  assert.equal(ids.length, 400);
  assert.equal(new Set(ids).size, 400);
  assert.deepEqual(s.warnings, []);
  const lines = fs.readFileSync(path.join(s.dir, 'candidates.jsonl'), 'utf8').split('\n');
  assert.equal(lines.at(-1), '');
  assert.equal(lines.length, 401);
  for (const l of lines.slice(0, -1)) JSON.parse(l);
});

test('rulings.json round-trips', () => {
  const s = openStore({ dataRoot: tmpDir(), player: PLAYER });
  assert.deepEqual(s.rulings(), []);
  const r = { id: 'ruling_x', kind: 'ruling', player: PLAYER, week: null, canon: 'canon', origin: 'jr', by: 'jr',
    created_at: new Date().toISOString(), approval: null, supersedes: null, note: null, rule_id: 'no_lsu_nag', text: 't', lint: { level: 'warn', kinds: ['post'] } };
  s.writeRulings([r]);
  assert.equal(s.rulings()[0].rule_id, 'no_lsu_nag');
  assert.throws(() => s.append(r), { code: 'BAD_KIND' });
});
