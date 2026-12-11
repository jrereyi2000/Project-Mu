// Fork child for the store lock test: append N candidate records.
// argv: <dataRoot> <player> <tag> <n>
import { openStore } from '../../lib/store.mjs';
import { makeRecord } from '../../lib/model.mjs';

const [dataRoot, player, tag, n] = process.argv.slice(2);
const store = openStore({ dataRoot, player });
for (let i = 0; i < Number(n); i++) {
  store.append(makeRecord('candidate', {
    id: `candidate_${tag}_${i}`, player, week: '2028-W02', origin: 'agent', by: `child (${tag})`,
    type: 'open_thread', text: `${tag} ${i} ${'x'.repeat(200)}`, refs: [],
  }));
}
process.send?.({ done: Number(n) });
