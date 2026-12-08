import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  arraySlots, arrayRefs, calendarYear, capRoomUnits, decodeRef, deletedRecord, depthSlotPgids, encodeRef,
  explicitSuffix, fieldValueError, flagValue, identityMismatch, isExportableGame, isGenericIntMeta, isRefValue,
  livePlayerRecord, NO_REF, normalizePlayerName, playerRowsByPgid,
  numberedFields, orderSliderRefs, packedRefs, packRefs, pickRatings, plainFields, playerTraits, rawCapRoom, rawSalaryCap, refFromValue, retiredRecord, salaryCapUnits, SALARY_CAP_OFFSET,
  SALARY_CAP_RAW_RANGE, SAL_CAP_ROOM_BIAS, schemaFieldName, weightLbs, withoutRefs,
} from '../lib.mjs';

test('decodeRef splits 15 table bits and 17 row bits', () => {
  // Table 4164 (SeasonGame in CAREER-GIANTS-AUTOSAVE), row 226.
  assert.deepEqual(decodeRef('00100000100010000000000011100010'), { table: 4164, row: 226 });
});

test('decodeRef treats all zeros and non-references as no reference', () => {
  assert.equal(decodeRef('0'.repeat(32)), null);
  assert.equal(decodeRef('HB'), null);
  assert.equal(decodeRef(12), null);
  assert.equal(decodeRef('0101'), null);
});

test('isRefValue only matches 32-bit strings', () => {
  assert.equal(isRefValue('0'.repeat(32)), true);
  assert.equal(isRefValue('1'.repeat(31)), false);
  assert.equal(isRefValue(5), false);
});

test('weightLbs adds the 160 lb offset', () => {
  assert.equal(weightLbs(28), 188);
  assert.equal(weightLbs(undefined), null);
});

test('calendarYear counts franchise years from the base year', () => {
  assert.equal(calendarYear(2026, 0), 2026);
  assert.equal(calendarYear(2026, 1), 2027);
});

test('pickRatings keeps current numeric ratings and drops originals and meta ratings', () => {
  const rec = { SpeedRating: 96, OriginalSpeedRating: 95, OverallRating: 96, RunningStyleRating: 'Default', PersonalityRating: 50, AwarenessRating: 80 };
  assert.deepEqual(pickRatings(rec, Object.keys(rec)), { Speed: 96, Awareness: 80 });
});

test('plainFields drops references and skipped fields', () => {
  const rec = { SeasonGame: '0'.repeat(31) + '1', PASSYARDS: 264, DOWNSPLAYED: 65, OpposingTeam: '1'.repeat(32) };
  assert.deepEqual(plainFields(rec, Object.keys(rec), ['DOWNSPLAYED']), { PASSYARDS: 264 });
});

test('numberedFields orders by the number, not by key order', () => {
  const rec = { SalaryYear2: 30, SalaryYear0: 10, SalaryYear10: 99, SalaryYear1: 20, BonusYear0: 1 };
  assert.deepEqual(numberedFields(rec, Object.keys(rec), 'SalaryYear'), [10, 20, 30, 99]);
});

test('arrayRefs keeps only set references', () => {
  const rec = { GameStats0: '00100000000100100000110110000110', GameStats1: '0'.repeat(32) };
  assert.deepEqual(arrayRefs(rec, Object.keys(rec)), [decodeRef(rec.GameStats0)]);
});

test('isExportableGame needs both teams and a real status', () => {
  assert.equal(isExportableGame({ home_team_index: 1, away_team_index: 2, status: 'Unplayed' }), true);
  assert.equal(isExportableGame({ home_team_index: null, away_team_index: 2, status: 'HomeWon' }), false);
  assert.equal(isExportableGame({ home_team_index: 1, away_team_index: 2, status: 'Invalid_' }), false);
});

test('fieldValueError enforces the ranges and lengths the library lets through', () => {
  const speed = { type: 'int', minValue: 0, maxValue: 127 };
  assert.equal(fieldValueError(speed, 99), null);
  assert.match(fieldValueError(speed, 500), /above 127/);
  assert.match(fieldValueError(speed, -1), /below 0/);
  assert.match(fieldValueError(speed, 9.5), /integer/);
  const name = { type: 'string', maxLength: 17 };
  assert.equal(fieldValueError(name, 'Mu'), null);
  assert.match(fieldValueError(name, 'X'.repeat(18)), /longer than 17/);
  assert.match(fieldValueError(name, 5), /string/);
  assert.equal(fieldValueError({ type: 'bool' }, true), null);
  assert.match(fieldValueError({ type: 'bool' }, 'yes'), /true or false/);
});

test('fieldValueError checks enums, hides sentinel members and refuses references', () => {
  const dev = { type: 'TraitDevelopment', enumMembers: ['First_', 'Normal', 'Star', 'XFactor', 'Invalid_'] };
  assert.equal(fieldValueError(dev, 'Star'), null);
  assert.match(fieldValueError(dev, 'Invalid_'), /not one of Normal, Star, XFactor/);
  assert.match(fieldValueError({ type: 'PlayerContract', isReference: true }, '0'.repeat(32)), /reference/);
  assert.match(fieldValueError({ type: 'float' }, 1.5), /not writable/);
});

test('encodeRef is the inverse of decodeRef', () => {
  assert.equal(encodeRef(4164, 226), '00100000100010000000000011100010');
  assert.deepEqual(decodeRef(encodeRef(4236, 3086)), { table: 4236, row: 3086 });
  assert.throws(() => encodeRef(0, 1));
  assert.throws(() => encodeRef(4236, 2 ** 17));
});

test('arraySlots orders Player0..N by number', () => {
  assert.deepEqual(arraySlots(['Player10', 'Player2', 'Player0', 'Player1']), ['Player0', 'Player1', 'Player2', 'Player10']);
});

test('packedRefs, packRefs and withoutRefs keep slot order', () => {
  const [a, b, c] = [encodeRef(4236, 1), encodeRef(4236, 2), encodeRef(4236, 3)];
  assert.deepEqual(packedRefs([a, b, NO_REF]), { refs: [decodeRef(a), decodeRef(b)], packed: true });
  assert.equal(packedRefs([a, NO_REF, c]).packed, false);
  assert.deepEqual(packRefs([decodeRef(c), decodeRef(a)], 3), [c, a, NO_REF]);
  assert.throws(() => packRefs([decodeRef(a), decodeRef(b)], 1));
  const isB = r => r.row === 2;
  assert.deepEqual(withoutRefs([a, b, c, NO_REF], isB), [a, c, NO_REF, NO_REF]);
  // A hole keeps its place among the other entries (NYJ QB: starter, backup, empty, third).
  assert.deepEqual(withoutRefs([b, a, NO_REF, c], isB), [a, NO_REF, c, NO_REF]);
  assert.deepEqual(withoutRefs([a, c], isB), [a, c]);
});

test('refFromValue reads a reference stored as bits or as a generic 32-bit int', () => {
  // LeagueSetting.Field_165 in CAREER-GIANTS-AUTOSAVE: 779747328 = int[] (table 5949) row 0.
  assert.deepEqual(refFromValue(779747328), { table: 5949, row: 0 });
  assert.deepEqual(refFromValue(565837825), { table: 4317, row: 1 });
  assert.deepEqual(refFromValue(encodeRef(4164, 226)), { table: 4164, row: 226 });
  assert.equal(refFromValue(0), null);
  assert.equal(refFromValue(45), null, 'table id 0 is no reference');
  assert.equal(refFromValue(1.5), null);
  assert.equal(refFromValue(NO_REF), null);
});

test('depthSlotPgids maps a 6-slot Player[] row to pgids, holes kept, best first', () => {
  const pgidOfRow = row => ({ 1: 22686, 2: 9123, 3: 501 })[row];
  const values = [encodeRef(4236, 1), encodeRef(4236, 2), NO_REF, encodeRef(4236, 3), encodeRef(9999, 1), encodeRef(4236, 77)];
  assert.deepEqual(depthSlotPgids(values, 4236, pgidOfRow), [22686, 9123, null, 501, null, null]);
  assert.deepEqual(depthSlotPgids([encodeRef(4236, 2)], 4236, pgidOfRow), [9123, null, null, null, null, null]);
});

test('orderSliderRefs pairs the int[] and ProgressionXPSlider refs, lower field = progression', () => {
  const c = (field, table, row, tableName) => ({ field, table, row, tableName });
  const got = orderSliderRefs([
    c('Field_72', 4141, 0, 'GeneratorAdjustor'), c('Field_168', 4317, 1, 'ProgressionXPSlider'),
    c('Field_167', 5949, 1, 'int[]'), c('Field_166', 4317, 0, 'ProgressionXPSlider'), c('Field_165', 5949, 0, 'int[]'),
  ]);
  assert.equal(got.progression_by_age.field, 'Field_165');
  assert.equal(got.progression_by_position.field, 'Field_166');
  assert.equal(got.regression_by_age.field, 'Field_167');
  assert.deepEqual([got.regression_by_position.table, got.regression_by_position.row], [4317, 1]);
  const short = orderSliderRefs([c('Field_165', 5949, 0, 'int[]'), c('Field_166', 4317, 0, 'ProgressionXPSlider')]);
  assert.deepEqual(short, { progression_by_age: null, progression_by_position: null, regression_by_age: null, regression_by_position: null });
});

test('playerTraits keeps every PT_ flag as a boolean', () => {
  const rec = { PT_HAPPYFEET: true, PT_SHOWBOAT: 0, SpeedRating: 90 };
  assert.deepEqual(playerTraits(rec, ['PT_HAPPYFEET', 'SpeedRating', 'PT_SHOWBOAT']), { PT_HAPPYFEET: true, PT_SHOWBOAT: false });
});

test('schemaFieldName maps a schema attribute to its record field by index', () => {
  const attrs = Array.from({ length: 170 }, (_, i) => `Attr${i}`);
  attrs[86] = 'IsDevTraitIncreaseScenarioEnabled';
  attrs[88] = 'IsDevTraitRegressionEnabled';
  const generic = Array.from({ length: 205 }, (_, i) => `Field_${i}`);
  assert.equal(schemaFieldName(generic, attrs, 'IsDevTraitRegressionEnabled', 1), 'Field_88');
  assert.equal(schemaFieldName(generic, attrs, 'IsDevTraitIncreaseScenarioEnabled'), 'Field_86');
  // A record with real names uses them.
  assert.equal(schemaFieldName(['IsDevTraitRegressionEnabled', 'Field_88'], attrs, 'IsDevTraitRegressionEnabled'),
    'IsDevTraitRegressionEnabled');
  // Schema list unreachable: the fallback index.
  assert.equal(schemaFieldName(generic, null, 'IsDevTraitRegressionEnabled', 88), 'Field_88');
  assert.equal(schemaFieldName(generic, null, 'IsDevTraitRegressionEnabled'), null);
  // The schema doesn't list it (fallback not used), or the record has no such Field_N.
  assert.equal(schemaFieldName(generic, attrs, 'NoSuchSetting', 88), null);
  assert.equal(schemaFieldName(generic.slice(0, 50), attrs, 'IsDevTraitRegressionEnabled'), null);
});

test('flagValue reads 1-bit ints and booleans', () => {
  assert.equal(flagValue(1), true);
  assert.equal(flagValue(0), false);
  assert.equal(flagValue(true), true);
  assert.equal(flagValue(false), false);
  assert.equal(flagValue(2), null);
  assert.equal(flagValue(undefined), null);
});

test('fieldValueError lets a generic Field_N int take 0 or 1 only', () => {
  const generic = { type: 'int', minValue: 1, maxValue: 1, enumMembers: null, isReference: false };
  assert.ok(isGenericIntMeta(generic));
  assert.equal(fieldValueError(generic, 0), null);
  assert.equal(fieldValueError(generic, 1), null);
  assert.match(fieldValueError(generic, 2), /0 or 1/);
  assert.match(fieldValueError(generic, false), /integer/);
  assert.ok(!isGenericIntMeta({ type: 'int', minValue: 0, maxValue: 127 }));
});

test('salaryCapUnits and rawSalaryCap round-trip', () => {
  assert.equal(salaryCapUnits(18120), 30120);
  assert.equal(rawSalaryCap(30120), 18120);
  assert.equal(rawSalaryCap(salaryCapUnits(18120)), 18120);
  assert.equal(salaryCapUnits(undefined), null);
  assert.equal(rawSalaryCap(null), null);
});

test('capRoomUnits and rawCapRoom round-trip', () => {
  assert.equal(capRoomUnits(161169), 1169);
  assert.equal(rawCapRoom(1169), 161169);
  assert.equal(rawCapRoom(capRoomUnits(161169)), 161169);
  // Negative room
  assert.equal(capRoomUnits(121169), -38831);
  assert.equal(rawCapRoom(-38831), 121169);
  assert.equal(capRoomUnits(undefined), null);
  assert.equal(rawCapRoom(null), null);
});

test('fieldValueError allows widened 19-bit cap room values', () => {
  const roomMeta = { type: 's_int', minValue: -40000, maxValue: 200000, length: 19 };
  assert.equal(fieldValueError(roomMeta, 205000), null);
  assert.equal(fieldValueError(roomMeta, 484287), null);
  assert.equal(fieldValueError(roomMeta, -40000), null);
  assert.equal(fieldValueError(roomMeta, 0), null);
  assert.match(fieldValueError(roomMeta, 484288), /above 484287/);
  assert.match(fieldValueError(roomMeta, -40001), /below -40000/);
});

test('deletedRecord marks the rows Madden keeps after removing a player', () => {
  // CAREER-TUNE-P5LOOP3, 2026-12-01: 81 "Deleted" rows, three sharing a PresentationId with a new
  // 2027 draftee, which refused every weekly write of that season ("pgid 2431: 2 players").
  assert.equal(deletedRecord({ ContractStatus: 'Deleted' }), true);
  for (const status of ['Signed', 'Draft', 'FreeAgent', 'PracticeSquad', 'Retired', undefined]) {
    assert.equal(deletedRecord({ ContractStatus: status }), false);
  }
  // an unreadable field is not evidence of a deletion
  assert.equal(deletedRecord({ get ContractStatus() { throw new Error('unreadable'); } }), false);
});

test('playerRowsByPgid skips empty and Deleted rows and keeps a real duplicate ambiguous', () => {
  const records = [
    { isEmpty: true, PresentationId: 0 },
    { isEmpty: false, PresentationId: 7, ContractStatus: 'Signed', TeamIndex: 3 },
    { isEmpty: false, PresentationId: 7, ContractStatus: 'Deleted', TeamIndex: 32 },
    { isEmpty: false, PresentationId: 9, ContractStatus: 'FreeAgent', TeamIndex: 32 },
  ];
  const table = { records };
  const byPgid = playerRowsByPgid(table);
  assert.deepEqual([...byPgid.keys()].sort((a, b) => a - b), [7, 9]);
  assert.deepEqual(byPgid.get(7), [1], 'the Deleted row 2 is not the live row 1');
  assert.equal(livePlayerRecord(table, byPgid, 7), records[1]);
  assert.equal(livePlayerRecord(table, byPgid, 9), records[3]);
  assert.equal(livePlayerRecord(table, byPgid, 404), null, 'no live row is not a record');
  // Two LIVE rows for one pgid stay ambiguous: the helper resolves neither, so callers keep refusing it.
  const twin = { records: [records[1], { ...records[1], TeamIndex: 4 }] };
  const twinMap = playerRowsByPgid(twin);
  assert.deepEqual(twinMap.get(7), [0, 1]);
  assert.equal(livePlayerRecord(twin, twinMap, 7), null);
});

test('retiredRecord marks Retired rows and playerRowsByPgid prefers live rows over superseded Retired rows', () => {
  assert.equal(retiredRecord({ ContractStatus: 'Retired' }), true);
  for (const status of ['Signed', 'Draft', 'FreeAgent', 'PracticeSquad', 'Deleted', undefined]) {
    assert.equal(retiredRecord({ ContractStatus: status }), false);
  }
  assert.equal(retiredRecord({ get ContractStatus() { throw new Error('unreadable'); } }), false);

  const records = [
    { isEmpty: false, PresentationId: 10, ContractStatus: 'Retired', TeamIndex: 32 },   // 0: Retired above live
    { isEmpty: false, PresentationId: 10, ContractStatus: 'Draft', TeamIndex: 32 },     // 1: live Draft prospect
    { isEmpty: false, PresentationId: 11, ContractStatus: 'Signed', TeamIndex: 5 },     // 2: live Signed below Retired
    { isEmpty: false, PresentationId: 11, ContractStatus: 'Retired', TeamIndex: 32 },   // 3: Retired below live
    { isEmpty: false, PresentationId: 11, ContractStatus: 'Retired', TeamIndex: 32 },   // 4: second Retired
    { isEmpty: false, PresentationId: 12, ContractStatus: 'Retired', TeamIndex: 32 },   // 5: unrecycled Retired only
    { isEmpty: false, PresentationId: 13, ContractStatus: 'Signed', TeamIndex: 2 },     // 6: 2 live + 1 Retired
    { isEmpty: false, PresentationId: 13, ContractStatus: 'FreeAgent', TeamIndex: 32 }, // 7: second live
    { isEmpty: false, PresentationId: 13, ContractStatus: 'Retired', TeamIndex: 32 },   // 8: Retired
    { isEmpty: false, PresentationId: 14, ContractStatus: 'Retired', TeamIndex: 32 },   // 9: 2 Retired, 0 live
    { isEmpty: false, PresentationId: 14, ContractStatus: 'Retired', TeamIndex: 32 },   // 10: second Retired
  ];
  const table = { records };
  const byPgid = playerRowsByPgid(table);

  assert.deepEqual(byPgid.get(10), [1], 'Draft live row supersedes Retired row sitting above it');
  assert.equal(livePlayerRecord(table, byPgid, 10), records[1]);

  assert.deepEqual(byPgid.get(11), [2], 'Signed live row supersedes multiple Retired rows sitting below it');
  assert.equal(livePlayerRecord(table, byPgid, 11), records[2]);

  assert.deepEqual(byPgid.get(12), [5], 'unrecycled Retired-only pgid still resolves');
  assert.equal(livePlayerRecord(table, byPgid, 12), records[5]);

  assert.deepEqual(byPgid.get(13), [6, 7], '2 live + 1 Retired keeps both live rows ambiguous (still refused)');
  assert.equal(livePlayerRecord(table, byPgid, 13), null);

  assert.deepEqual(byPgid.get(14), [9, 10], '2 Retired + 0 live stays ambiguous');
  assert.equal(livePlayerRecord(table, byPgid, 14), null);
});

test('identityMismatch verifies name (incl. normalized/short/suffix), status, and age', () => {
  const felix = { FirstName: 'Julian', LastName: 'Felix', ContractStatus: 'Draft', Age: 22, YearDrafted: 2027 };
  assert.equal(identityMismatch(felix, { name: 'Julian Felix', status: 'Draft', age: 22 }), null);
  assert.equal(identityMismatch(felix, { name: 'J. Felix', status: 'Draft' }), null);
  assert.match(identityMismatch(felix, { name: 'Jordan Phillips', status: 'Retired' }), /expected name/);
  assert.match(identityMismatch(felix, { name: 'Julian Felix', status: 'Signed' }), /expected status/);
  assert.match(identityMismatch(felix, { name: 'Julian Felix', age: 34 }), /expected age/);

  const jr = { FirstName: 'Kenneth', LastName: 'Walker Jr.', ContractStatus: 'Signed', Age: 26 };
  assert.equal(identityMismatch(jr, { name: 'Kenneth Walker', status: 'Signed' }), null);
  assert.match(identityMismatch(jr, { name: 'Kenneth Walker Sr.' }), /expected name/);
  const accented = { FirstName: 'José', LastName: 'Łukasz-Smith', ContractStatus: 'Signed', Age: 24 };
  assert.equal(identityMismatch(accented, { name: 'Jose Lukasz Smith' }), null);
  assert.equal(explicitSuffix('Walker Jr.'), 'JR');
  assert.equal(normalizePlayerName('José Łukasz-Smith Jr.'), 'jose lukasz smith');
});
