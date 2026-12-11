import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { buildContext, loadPersonTemplate, extractProfileSection, extractTemplate } from '../lib/context.mjs';
import { openStore } from '../lib/store.mjs';
import { ingestFacts, addFacts } from '../lib/facts.mjs';
import { tmpDir, PLAYER, person, thread, message, candidate, syntheticSnapshot, writeJson } from './helpers/fixtures.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));
const REAL_PHONE_LAYER = path.resolve(here, '../../../docs/canonical_profiles/PHONE_LAYER.md');

const PROFILE_MD = `# Ka'Von Franklin

## Origin

### Siblings

**Yasira** works CNA nights, 7 to 7.
She texts in short bursts.

#### Yasira's car

The Corolla needs a belt.

### Uncle

Ray fishes.
`;

const PHONE_LAYER_MD = `# Phone layer

## Person-conversation prompt (template — DRAFT, JR to refine)

Intro text.

\`\`\`
Your session label is <LABEL>. You are <PERSON>.
Rules:
1. Text like <PERSON> texts.
\`\`\`

## National profile
`;

function seed() {
  const dir = tmpDir();
  const profileFile = path.join(dir, 'kavon-franklin-hb.md');
  fs.writeFileSync(profileFile, PROFILE_MD);
  const phoneLayer = path.join(dir, 'PHONE_LAYER.md');
  fs.writeFileSync(phoneLayer, PHONE_LAYER_MD);
  const stateFile = writeJson(path.join(dir, 'state', 'kavon-franklin.json'), {
    player: { slug: 'franklin', name: "Ka'Von Franklin", profile_file: '../kavon-franklin-hb.md' },
    national_profile: { handle: 'kavonfranklin22', followers_ig: 2100, tier: 0, brand_deals: [] },
  });
  const s = openStore({ dataRoot: path.join(dir, 'phone'), player: PLAYER });
  addFacts(s, ingestFacts(writeJson(path.join(dir, 'snap.json'), syntheticSnapshot()), { player: PLAYER, pgid: 1, seasonYearBase: 2026 }));
  s.append(person('yasira', { name: 'Yasira Franklin', profile_ref: 'kavon-franklin-hb.md#Siblings' }));
  const t = s.append(thread('yasira'));
  s.append(message(t.id, 2, { body: 'heard you had the only touchdown tho. ok ok', week: '2028-W01', canon: 'canon', origin: 'import', by: 'import:test' }));
  s.append(message(t.id, 1, { body: "didn't watch, worked {texture}7 to 7{/texture}", week: '2028-W01', canon: 'canon', origin: 'import', by: 'import:test', in_world_at: 'Sun 9:02 AM' }));
  s.append(message(t.id, 3, { author: 'player', origin: 'jr', by: 'jr', body: 'send me the portal link', week: '2028-W02' }));
  s.append(message(t.id, 4, { body: 'vetoed line', week: '2028-W02', canon: 'vetoed', approval: 'approval_x' }));
  s.append(candidate("Yasira's financial-aid portal ask.", { refs: [t.id] }));
  s.append(candidate('Some other loop', { refs: ['franklin:imessage:malik'] }));
  return { dir, s, t, stateFile, phoneLayer };
}

test('extractProfileSection returns the section verbatim, nested headings included', () => {
  const sec = extractProfileSection(PROFILE_MD, 'Siblings');
  assert.equal(sec, "### Siblings\n\n**Yasira** works CNA nights, 7 to 7.\nShe texts in short bursts.\n\n#### Yasira's car\n\nThe Corolla needs a belt.");
  assert.equal(extractProfileSection(PROFILE_MD, '### Uncle'), '### Uncle\n\nRay fishes.');
  assert.equal(extractProfileSection(PROFILE_MD, 'Nobody'), null);
});

test('loadPersonTemplate reads the fenced block under the person-prompt heading', () => {
  const dir = tmpDir();
  const p = path.join(dir, 'PL.md');
  fs.writeFileSync(p, PHONE_LAYER_MD);
  assert.equal(loadPersonTemplate(p), 'Your session label is <LABEL>. You are <PERSON>.\nRules:\n1. Text like <PERSON> texts.');
  assert.throws(() => extractTemplate('# none\n'), { code: 'TEMPLATE_NOT_FOUND' });
});

test('real PHONE_LAYER.md template (read-only) is extractable', { skip: !fs.existsSync(REAL_PHONE_LAYER) }, () => {
  const t = loadPersonTemplate(REAL_PHONE_LAYER);
  assert.match(t, /^Your session label is <LABEL>/);
  assert.match(t, /THREAD STATE block/);
});

test('the pack has the profile verbatim, the transcript in order, only this week\'s facts, open loops and the template', () => {
  const { s, t, stateFile, phoneLayer } = seed();
  const template = loadPersonTemplate(phoneLayer);
  const md = buildContext(s, { threadId: t.id, week: '2028-W02', stateFile, template });
  assert.ok(md.includes(extractProfileSection(PROFILE_MD, 'Siblings')), 'profile section verbatim');
  const i1 = md.indexOf("1. **Yasira Franklin** · Sun 9:02 AM: didn't watch, worked 7 to 7");
  const i2 = md.indexOf('2. **Yasira Franklin**: heard you had the only touchdown tho. ok ok');
  const i3 = md.indexOf("3. **Ka'Von Franklin** [DRAFT]: send me the portal link");
  assert.ok(i1 > 0 && i2 > i1 && i3 > i2, 'transcript in seq order');
  assert.ok(!md.includes('vetoed line'));
  assert.match(md, /2028 Week 2\*\* — UL Monroe 41 at Tulane 27/);
  assert.ok(!md.includes('2028 Week 1**'), 'only this week\'s facts');
  assert.ok(!md.includes('RUSHYARDS 82'), 'week 1 line absent');
  assert.match(md, /financial-aid portal ask/);
  assert.ok(!md.includes('Some other loop'));
  assert.match(md, /IG followers: 2100 · Tier 0/);
  assert.ok(md.includes(template), 'template text');
  assert.ok(md.startsWith('# Context pack — franklin:imessage:yasira — 2028-W02'));
});

test('a generated person carries profile_text; profileText can be passed directly', () => {
  const { s, stateFile } = seed();
  s.append(person('jade', { name: 'Jade', person_kind: 'generated', tag: 'INVENTED-DRAFT', profile_text: 'Jade, 20, ULM junior, @jade.k (1,200).', canon: 'draft', origin: 'agent', by: 'm (ig)' }));
  s.append(thread('jade', 'imessage'));
  const md = buildContext(s, { threadId: 'franklin:imessage:jade', week: '2028-W02', stateFile, profileText: '# none\n', template: 'T' });
  assert.match(md, /Jade, 20, ULM junior, @jade\.k \(1,200\)\./);
  assert.match(md, /_No messages yet\._/);
  assert.throws(() => buildContext(s, { threadId: 'franklin:ig:ghost', week: '2028-W02' }), { code: 'THREAD_UNKNOWN' });
});
