// Direct unit tests for contract_edits.mjs: contractRecordOf and planContractEdits against minimal fake
// franchise/player/contract tables. No real save or madden-franchise instance is needed.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { encodeRef, NO_REF } from '../lib.mjs';
import { contractRecordOf, planContractEdits } from '../contract_edits.mjs';

const CONTRACT_TABLE = 200;
const PLAYER_TABLE = 400;
const contractRef = row => encodeRef(CONTRACT_TABLE, row);

const FIELD_SCHEMAS = {
  Length: { type: 'int', isReference: false, minValue: 0, maxValue: 25, maxLength: null, length: 8, enum: null },
  CurrentYear: { type: 'int', isReference: false, minValue: 0, maxValue: 25, maxLength: null, length: 8, enum: null },
  SalaryYear0: { type: 'int', isReference: false, minValue: 0, maxValue: 20000, maxLength: null, length: 20, enum: null },
  SalaryYear1: { type: 'int', isReference: false, minValue: 0, maxValue: 20000, maxLength: null, length: 20, enum: null },
  BonusYear0: { type: 'int', isReference: false, minValue: 0, maxValue: 20000, maxLength: null, length: 20, enum: null },
  BonusYear1: { type: 'int', isReference: false, minValue: 0, maxValue: 20000, maxLength: null, length: 20, enum: null },
};

function metaFor(key) {
  const schema = FIELD_SCHEMAS[key];
  if (!schema) return null;
  return {
    type: schema.type,
    isReference: schema.isReference,
    minValue: schema.minValue,
    maxValue: schema.maxValue,
    maxLength: schema.maxLength,
    length: schema.length,
    enumMembers: schema.enum ? schema.enum.members.map(m => m.name) : null,
    enumValues: schema.enum ? Object.fromEntries(schema.enum.members.map(m => [m.name, m._value])) : null,
  };
}

function contractRecord(values = {}, { isEmpty = false } = {}) {
  return {
    isEmpty,
    ...values,
    getFieldByKey(key) {
      const schema = FIELD_SCHEMAS[key];
      return schema ? { offset: schema } : null;
    },
  };
}

function playerRow({ pgid, contract = NO_REF, status = 'Signed', isEmpty = false }) {
  return { isEmpty, PresentationId: pgid, Contract: contract, ContractStatus: status };
}

function fakeFranchise(contracts, { readOnDemand = false } = {}) {
  let reads = 0;
  const table = {
    name: 'PlayerContract',
    records: readOnDemand ? [] : contracts,
    async readRecords() {
      reads += 1;
      table.records = contracts;
    },
  };
  const tables = new Map([[CONTRACT_TABLE, table]]);
  return {
    getTableById: id => tables.get(id) ?? null,
    table,
    reads: () => reads,
  };
}

function playerTable(rows) {
  return { records: rows };
}

const BASE_RECORD = () => contractRecord({ Length: 4, CurrentYear: 1, SalaryYear0: 0, BonusYear0: 0 });

test('contractRecordOf resolves a valid PlayerContract ref, including lazy readRecords', async () => {
  const rec = contractRecord({ Length: 3, CurrentYear: 0 });
  const franchise = fakeFranchise([rec], { readOnDemand: true });
  const player = playerRow({ pgid: 10, contract: contractRef(0) });
  assert.equal(await contractRecordOf(franchise, player), rec);
  assert.equal(franchise.reads(), 1);
});

test('contractRecordOf returns null for missing, empty or non-contract references', async () => {
  const empty = contractRecord({}, { isEmpty: true });
  const real = contractRecord({ Length: 1, CurrentYear: 0 });
  const franchise = fakeFranchise([empty, real]);
  assert.equal(await contractRecordOf(franchise, playerRow({ pgid: 1, contract: NO_REF })), null);
  assert.equal(await contractRecordOf(franchise, playerRow({ pgid: 1, contract: 'not-a-ref' })), null);
  assert.equal(await contractRecordOf(franchise, playerRow({ pgid: 1, contract: contractRef(0) })), null);
  assert.equal(await contractRecordOf(franchise, playerRow({ pgid: 1, contract: contractRef(1) })), real);
  assert.equal(await contractRecordOf(franchise, playerRow({ pgid: 1, contract: contractRef(9) })), null);

  // A ref into another table (or a missing table) is not a PlayerContract record.
  const other = { name: 'Player', records: [contractRecord({})] };
  const otherFranchise = {
    getTableById: id => (id === CONTRACT_TABLE ? other : id === 777 ? null : null),
  };
  assert.equal(await contractRecordOf(otherFranchise, playerRow({ pgid: 1, contract: contractRef(0) })), null);
  const missingTableRef = encodeRef(777, 0);
  assert.equal(await contractRecordOf(otherFranchise, playerRow({ pgid: 1, contract: missingTableRef })), null);
  assert.equal(await contractRecordOf(fakeFranchise([]), playerRow({ pgid: 1, contract: encodeRef(999, 0) })), null);
});

test('planContractEdits returns nothing when there are no contract edits or the block is empty', async () => {
  const rec = BASE_RECORD();
  const franchise = fakeFranchise([rec], { readOnDemand: true });
  const players = playerTable([playerRow({ pgid: 100, contract: contractRef(0) })]);
  for (const edits of [
    {},
    { players: [] },
    { players: [{ pgid: 100, set: { Age: 25 } }] },
    { players: [{ pgid: 100, contract: {} }] },
    { players: [{ pgid: 999, contract: {} }] },
  ]) {
    assert.deepEqual(await planContractEdits(franchise, players, edits), { targets: [], errors: [] });
  }
  assert.equal(franchise.reads(), 0, 'an empty contract block never reads the contract table');
});

test('planContractEdits builds typed targets for a valid contract block', async () => {
  const rec = BASE_RECORD();
  const franchise = fakeFranchise([rec]);
  const players = playerTable([playerRow({ pgid: 22692, contract: contractRef(0) })]);
  const edits = {
    players: [{
      pgid: 22692,
      set: { Age: 26 },
      contract: { Length: 4, CurrentYear: 0, SalaryYear0: 1050, BonusYear0: 300 },
    }],
  };
  const { targets, errors } = await planContractEdits(franchise, players, edits);
  assert.deepEqual(errors, []);
  assert.deepEqual(targets.map(t => [t.pgid, t.key, t.value, t.contract]),
    [[22692, 'Length', 4, true], [22692, 'CurrentYear', 0, true],
      [22692, 'SalaryYear0', 1050, true], [22692, 'BonusYear0', 300, true]]);
  for (const target of targets) {
    assert.equal(target.record, rec);
    assert.equal(typeof target.meta, 'object');
    assert.equal(target.contract, true);
  }
  assert.deepEqual(targets.find(t => t.key === 'SalaryYear0').meta, metaFor('SalaryYear0'));
});

test('planContractEdits reports a missing contract record and skips that edit', async () => {
  const rec = BASE_RECORD();
  const franchise = fakeFranchise([rec, contractRecord({}, { isEmpty: true })]);
  const players = playerTable([
    playerRow({ pgid: 1, contract: NO_REF, status: 'FreeAgent' }),
    playerRow({ pgid: 2, contract: contractRef(1), status: 'Signed' }),
    playerRow({ pgid: 3, contract: contractRef(0), status: 'Signed' }),
  ]);
  const edits = {
    players: [1, 2, 3].map(pgid => ({ pgid, contract: { Length: 2 } })),
  };
  const { targets, errors } = await planContractEdits(franchise, players, edits);
  assert.deepEqual(errors, [
    'pgid 1: no PlayerContract record (status FreeAgent)',
    'pgid 2: no PlayerContract record (status Signed)',
  ]);
  assert.deepEqual(targets.map(t => t.pgid), [3]);
});

test('planContractEdits reports a shared contract record when two live players point at it', async () => {
  const rec = BASE_RECORD();
  const franchise = fakeFranchise([rec]);
  const players = playerTable([
    playerRow({ pgid: 101, contract: contractRef(0) }),
    playerRow({ pgid: 102, contract: contractRef(0) }),
  ]);
  const { targets, errors } = await planContractEdits(franchise, players, {
    players: [{ pgid: 101, contract: { Length: 4 } }],
  });
  assert.deepEqual(targets, []);
  assert.deepEqual(errors, ['pgid 101: contract record shared by 2 players']);

  // Deleted rows (and superseded Retired rows next to a live player) do not count as holders.
  const withDeleted = playerTable([
    playerRow({ pgid: 101, contract: contractRef(0) }),
    playerRow({ pgid: 999, contract: contractRef(0), status: 'Deleted' }),
    playerRow({ pgid: 101, contract: contractRef(0), status: 'Retired' }),
  ]);
  const ok = await planContractEdits(franchise, withDeleted, {
    players: [{ pgid: 101, contract: { Length: 4 } }],
  });
  assert.deepEqual(ok.errors, []);
  assert.deepEqual(ok.targets.map(t => t.key), ['Length']);
});

test('planContractEdits reports invalid values and unknown fields through fieldMeta/fieldValueError', async () => {
  const rec = BASE_RECORD();
  const franchise = fakeFranchise([rec]);
  const players = playerTable([playerRow({ pgid: 100, contract: contractRef(0) })]);
  const { targets, errors } = await planContractEdits(franchise, players, {
    players: [{
      pgid: 100,
      contract: { NoSuchField: 1, SalaryYear0: 1.5, BonusYear0: 25000, CurrentYear: -1 },
    }],
  });
  assert.deepEqual(targets, []);
  assert.deepEqual(errors, [
    'pgid 100 contract NoSuchField = 1: no such PlayerContract field',
    'pgid 100 contract SalaryYear0 = 1.5: must be an integer',
    'pgid 100 contract BonusYear0 = 25000: above 20000',
    'pgid 100 contract CurrentYear = -1: below 0',
  ]);
});

test('planContractEdits checks CurrentYear against Length, including edit overrides', async () => {
  const rec = contractRecord({ Length: 4, CurrentYear: 1 });
  const franchise = fakeFranchise([rec]);
  const players = playerTable([playerRow({ pgid: 100, contract: contractRef(0) })]);
  const plan = contract => planContractEdits(franchise, players, {
    players: [{ pgid: 100, contract }],
  });

  // CurrentYear edit at/after the record's Length.
  const currentTooHigh = await plan({ CurrentYear: 4 });
  assert.deepEqual(currentTooHigh.errors, ['pgid 100 contract: CurrentYear 4 outside Length 4']);
  assert.deepEqual(currentTooHigh.targets.map(t => t.key), ['CurrentYear']);

  // Length override without CurrentYear uses the record's CurrentYear (1) and now falls outside Length 1.
  const lengthTooShort = await plan({ Length: 1 });
  assert.deepEqual(lengthTooShort.errors, ['pgid 100 contract: CurrentYear 1 outside Length 1']);
  assert.deepEqual(lengthTooShort.targets.map(t => t.key), ['Length']);

  // Zero length is never valid.
  const zeroLength = await plan({ Length: 0 });
  assert.deepEqual(zeroLength.errors, ['pgid 100 contract: CurrentYear 1 outside Length 0']);

  // Overriding both Length and CurrentYear together can make the deal valid.
  const bothValid = await plan({ Length: 1, CurrentYear: 0 });
  assert.deepEqual(bothValid.errors, []);
  assert.deepEqual(bothValid.targets.map(t => [t.key, t.value]), [['Length', 1], ['CurrentYear', 0]]);

  // Existing CurrentYear within the existing Length is valid without overrides.
  const currentValid = await plan({ CurrentYear: 3 });
  assert.deepEqual(currentValid.errors, []);
  assert.deepEqual(currentValid.targets.map(t => [t.key, t.value]), [['CurrentYear', 3]]);
});

test('planContractEdits skips a pgid with no single live row (planEdits reports it)', async () => {
  const rec = BASE_RECORD();
  const franchise = fakeFranchise([rec]);
  const players = playerTable([
    playerRow({ pgid: 200, contract: contractRef(0) }),
    playerRow({ pgid: 200, contract: contractRef(0) }),
  ]);
  const { targets, errors } = await planContractEdits(franchise, players, {
    players: [{ pgid: 200, contract: { Length: 4 } }, { pgid: 999, contract: { Length: 4 } }],
  });
  assert.deepEqual({ targets, errors }, { targets: [], errors: [] });
});
