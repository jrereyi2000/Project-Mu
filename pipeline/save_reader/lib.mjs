// Pure helpers for pc_save_reader.mjs: no file access, no madden-franchise import, unit-tested in test/lib.test.mjs.

export const SALARY_CAP_OFFSET = 12_000;          // SalaryInfo.TeamSalaryCap raw + 12,000 = $10k units
export const SALARY_CAP_RAW_RANGE = [12_000, 85_371];
export const SAL_CAP_ROOM_BIAS = 160_000;         // Team.SalCap*Room formatted - 160,000 = $10k units
export const salaryCapUnits = raw => (Number.isFinite(raw) ? raw + SALARY_CAP_OFFSET : null);
export const rawSalaryCap = units => (Number.isFinite(units) ? units - SALARY_CAP_OFFSET : null);
export const capRoomUnits = raw => (Number.isFinite(raw) ? raw - SAL_CAP_ROOM_BIAS : null);
export const rawCapRoom = units => (Number.isFinite(units) ? units + SAL_CAP_ROOM_BIAS : null);

// A reference field is 32 bits: the first 15 are the table id, the last 17 the row index. All zeros is "no reference".
// A Player record Madden removed but keeps in the table: `ContractStatus` "Deleted", no team, no
// contract, never on a list. Its PresentationId can be reused by a later player (a 2027 draftee on
// CAREER-TUNE-P5LOOP3, 2026-12-01), so every pgid -> record map must skip it or the write is refused
// whole with "pgid N: 2 players".
export function deletedRecord(r) {
  try { return r.ContractStatus === 'Deleted'; } catch { return false; }
}

// A Player record Madden marked Retired (kept in the table with TeamIndex 32 and Contract null). At a season
// rollover Madden can recycle a Retired player's PresentationId onto a new live player, leaving 1 live + 1+ Retired
// sharing that pgid (`CAREER-TUNE-P6REH3` stop_08, M-3285: Julian Felix Draft + Jordan Phillips Retired on pgid 2548).
export function retiredRecord(r) {
  try { return r.ContractStatus === 'Retired'; } catch { return false; }
}

// Every player's rows by PresentationId, in row order: the shared map for a pgid lookup. A Deleted row is never the
// player a write means, so it is left out. Non-standard statuses `Created` and `None` count as live and fail safe as
// "pgid N: 2 players" if sharing a pgid. When a pgid has at least one live (non-Deleted, non-Retired) row, Retired
// rows sharing that pgid are superseded and left out so `1 live + 1+ Retired` resolves unambiguously to the live row
// while `2+ live` still keeps all live rows so callers refuse it ("pgid N: 2 players"). When a pgid has only Retired
// row(s), those stay in the map so retire.mjs still refuses already-Retired and player edits on unrecycled retirees
// still resolve.
export function playerRowsByPgid(table) {
  const liveByPgid = new Map();
  const retiredByPgid = new Map();
  table.records.forEach((r, row) => {
    if (r.isEmpty || deletedRecord(r)) return;
    const target = retiredRecord(r) ? retiredByPgid : liveByPgid;
    const rows = target.get(r.PresentationId);
    if (rows) rows.push(row); else target.set(r.PresentationId, [row]);
  });
  for (const [pgid, rows] of retiredByPgid) {
    if (!liveByPgid.has(pgid)) liveByPgid.set(pgid, rows);
  }
  return liveByPgid;
}

// The record of the one live row a pgid names, or null when the table holds none or more than one live row.
// `byPgid` is playerRowsByPgid's map, built once per save by the caller.
export function livePlayerRecord(table, byPgid, pgid) {
  const rows = byPgid.get(pgid) ?? [];
  return rows.length === 1 ? table.records[rows[0]] : null;
}

const NON_DECOMPOSING_FOLD = new Map([
  ['ø', 'o'], ['Ø', 'O'], ['æ', 'ae'], ['Æ', 'AE'], ['ð', 'd'], ['Ð', 'D'],
  ['þ', 'th'], ['Þ', 'TH'], ['ß', 'ss'], ['ł', 'l'], ['Ł', 'L'],
]);
const SUFFIX_RE = /\s+(?:Jr\.?|Sr\.?|II|III|IV|V)$/i;

export function explicitSuffix(name) {
  if (!name) return '';
  const m = SUFFIX_RE.exec(String(name).trim());
  return m ? m[0].trim().replace(/[^A-Za-z0-9]/g, '').toUpperCase() : '';
}

export function normalizePlayerName(name) {
  if (!name) return '';
  let s = String(name).trim().replace(/[øØæÆðÐþÞßłŁ]/g, ch => NON_DECOMPOSING_FOLD.get(ch) ?? ch);
  s = s.normalize('NFKD').replace(/[\u0300-\u036f]/g, '');
  s = s.replace(SUFFIX_RE, '').toLowerCase().replace(/-/g, ' ').replace(/[^a-z0-9\s]/g, '');
  return s.trim().replace(/\s+/g, ' ');
}

function safeRecordProp(record, key) {
  try { return record?.[key]; } catch { return undefined; }
}

// Verify a resolved Madden Player record against an `expect` identity object ({name?, first_name?, last_name?,
// status?, age?, year_drafted?}). Returns null on match or a mismatch description string.
export function identityMismatch(record, expect) {
  if (!expect || typeof expect !== 'object') return null;
  if (!record) return 'no live record';
  const recFirst = String(safeRecordProp(record, 'FirstName') ?? '').trim();
  const recLast = String(safeRecordProp(record, 'LastName') ?? '').trim();
  const recFull = `${recFirst} ${recLast}`.trim();
  const recShort = recFirst && recLast ? `${recFirst[0]}. ${recLast}` : recFull;
  if (expect.name !== undefined && expect.name !== null) {
    const expName = String(expect.name).trim();
    const sExp = explicitSuffix(expName);
    const sRec = explicitSuffix(recFull);
    if (sExp && sRec && sExp !== sRec) {
      return `expected name ${JSON.stringify(expName)}, found ${JSON.stringify(recFull)}`;
    }
    const nExp = normalizePlayerName(expName);
    const nRec = normalizePlayerName(recFull);
    const nShort = normalizePlayerName(recShort);
    const isShortForm = /^[a-z]\.?\s+/i.test(expName);
    if (nExp !== nRec && !(isShortForm && nExp === nShort)) {
      return `expected name ${JSON.stringify(expName)}, found ${JSON.stringify(recFull)}`;
    }
  }
  if (expect.first_name !== undefined && expect.first_name !== null) {
    if (normalizePlayerName(expect.first_name) !== normalizePlayerName(recFirst)) {
      return `expected first_name ${JSON.stringify(expect.first_name)}, found ${JSON.stringify(recFirst)}`;
    }
  }
  if (expect.last_name !== undefined && expect.last_name !== null) {
    const expLast = String(expect.last_name).trim();
    const sExp = explicitSuffix(expLast);
    const sRec = explicitSuffix(recLast);
    if ((sExp && sRec && sExp !== sRec) || normalizePlayerName(expLast) !== normalizePlayerName(recLast)) {
      return `expected last_name ${JSON.stringify(expect.last_name)}, found ${JSON.stringify(recLast)}`;
    }
  }
  if (expect.status !== undefined && expect.status !== null) {
    const recStatus = safeRecordProp(record, 'ContractStatus');
    if (recStatus !== expect.status) {
      return `expected status ${JSON.stringify(expect.status)}, found ${JSON.stringify(recStatus)}`;
    }
  }
  if (Number.isInteger(expect.age)) {
    const recAge = safeRecordProp(record, 'Age');
    if (recAge !== expect.age) {
      return `expected age ${expect.age}, found ${recAge}`;
    }
  }
  if (Number.isInteger(expect.year_drafted)) {
    const recDrafted = safeRecordProp(record, 'YearDrafted');
    if (recDrafted !== expect.year_drafted) {
      return `expected year_drafted ${expect.year_drafted}, found ${recDrafted}`;
    }
  }
  return null;
}

export function decodeRef(bits) {
  if (typeof bits !== 'string' || !/^[01]{32}$/.test(bits) || /^0+$/.test(bits)) return null;
  return { table: parseInt(bits.slice(0, 15), 2), row: parseInt(bits.slice(15), 2) };
}

export const NO_REF = '0'.repeat(32);

// The inverse of decodeRef (release.mjs writes references into Player[] arrays).
export function encodeRef(table, row) {
  if (!Number.isInteger(table) || table < 1 || table >= 2 ** 15 || !Number.isInteger(row) || row < 0 || row >= 2 ** 17) {
    throw new Error(`not a reference: table ${table}, row ${row}`);
  }
  return table.toString(2).padStart(15, '0') + row.toString(2).padStart(17, '0');
}

// A record field read that treats a missing/undecodable field as undefined (league_setup.mjs's copy).
const safeGet = (record, key) => { try { return record[key]; } catch { return undefined; } };

// A copy of a record in a free row of its table (`takeRow(table)` picks the row and must not return one twice); array
// slots start empty when `asEmptyArray`, and a TeamSetting gets its own AutoSubSlider (league_setup.mjs). `tables` is a
// cache with byId (moveTables / tableCache). Returns the new row's reference.
export async function cloneInto(tables, tableId, templateRow, asEmptyArray, takeRow) {
  const t = await tables.byId(tableId);
  const src = t.records[templateRow];
  const i = takeRow(t);
  const r = t.records[i];
  for (const k of Object.keys(src.fields)) {
    const v = safeGet(src, k);
    if (v === undefined) continue;
    if (t.name === 'TeamSetting' && k === 'AutoSubSlider' && decodeRef(v)) {
      const d = decodeRef(v);
      r[k] = await cloneInto(tables, d.table, d.row, false, takeRow);
      continue;
    }
    r[k] = asEmptyArray && isRefValue(v) ? NO_REF : v;
  }
  if (r.isEmpty) throw new Error(`row ${i} of ${t.name} still empty after the copy`);
  return encodeRef(tableId, i);
}

// An array record's slot fields (Player0, Player1, ..., Player99) in index order; Object.keys order isn't promised.
export function arraySlots(fieldNames) {
  return fieldNames
    .map(k => [k, /(\d+)$/.exec(k)])
    .filter(([, m]) => m)
    .sort((a, b) => Number(a[1][1]) - Number(b[1][1]))
    .map(([k]) => k);
}

// Madden packs arrays like Team.Roster from slot 0 with no gaps (checked on every team in the sample save). Given the
// slot values in order, returns the refs and whether they are packed.
export function packedRefs(values) {
  const refs = values.map(decodeRef);
  const n = refs.findIndex(r => !r);
  const count = n === -1 ? refs.length : n;
  return { refs: refs.slice(0, count), packed: refs.slice(count).every(r => !r) };
}

// Slot values with every reference `drop(ref)` picks taken out and the later slots moved up, empty slots at the end.
// Holes elsewhere stay where they are relative to the other entries (5 of 1,120 depth-chart lists in the sample save
// have one, e.g. NYJ QB: starter, backup, empty, third).
export function withoutRefs(values, drop) {
  const kept = values.filter(v => { const r = decodeRef(v); return !(r && drop(r)); });
  return [...kept, ...Array(values.length - kept.length).fill(NO_REF)];
}

// Slot values for `refs` packed from slot 0 into `slots` slots, the rest empty.
export function packRefs(refs, slots) {
  if (refs.length > slots) throw new Error(`${refs.length} references don't fit ${slots} slots`);
  return Array.from({ length: slots }, (_, i) => (i < refs.length ? encodeRef(refs[i].table, refs[i].row) : NO_REF));
}

export function isRefValue(value) {
  return typeof value === 'string' && /^[01]{32}$/.test(value);
}

// Madden stores weight as pounds - 160 (De'Von Achane: raw 28 = 188 lbs).
export const WEIGHT_OFFSET = 160;
export const weightLbs = raw => (Number.isFinite(raw) ? raw + WEIGHT_OFFSET : null);

// SeasonGame.SeasonYear and stat SEAS_YEAR count franchise years from 0; BaseCalendarYear is year 0's calendar year.
export const calendarYear = (baseCalendarYear, franchiseYear) => baseCalendarYear + franchiseYear;

// Current ratings only: `<Name>Rating` without the `Original` copies and without the non-numeric/meta ones.
const NOT_RATINGS = new Set(['OverallRating', 'PersonalityRating', 'RunningStyleRating', 'ConfidenceRating']);
export function pickRatings(record, fieldNames) {
  const out = {};
  for (const k of fieldNames) {
    if (!k.endsWith('Rating') || k.startsWith('Original') || NOT_RATINGS.has(k)) continue;
    const v = record[k];
    if (typeof v === 'number') out[k.slice(0, -'Rating'.length)] = v;
  }
  return out;
}

// Every non-reference field of a record as a plain object (stat rows, contracts).
export function plainFields(record, fieldNames, skip = []) {
  const out = {};
  for (const k of fieldNames) {
    if (skip.includes(k)) continue;
    const v = record[k];
    if (isRefValue(v)) continue;
    out[k] = v;
  }
  return out;
}

// Numbered fields (SalaryYear0..9, HomeScoreQuarter1..4) as an array in index order.
export function numberedFields(record, fieldNames, prefix) {
  const rx = new RegExp(`^${prefix}(\\d+)$`);
  return fieldNames
    .map(k => [k, rx.exec(k)])
    .filter(([, m]) => m)
    .sort((a, b) => Number(a[1][1]) - Number(b[1][1]))
    .map(([k]) => record[k]);
}

// The non-empty references held by an array-table record (e.g. Player.GameStats → GameStats[] row).
export function arrayRefs(record, fieldNames) {
  return fieldNames.map(k => decodeRef(record[k])).filter(Boolean);
}

// Stat tables a player's GameStats / SeasonStats references can land in, keyed to a short kind.
export const STAT_KINDS = {
  GameOffensiveStats: 'offense',
  GameDefensiveStats: 'defense',
  GameKickingStats: 'kicking',
  GameOLineStats: 'oline',
  GameOffensiveKPReturnStats: 'off_return',
  GameDefensiveKPReturnStats: 'def_return',
  SeasonOffensiveStats: 'offense',
  SeasonDefensiveStats: 'defense',
  SeasonKickingStats: 'kicking',
  SeasonOLineStats: 'oline',
  SeasonOffensiveKPReturnStats: 'off_return',
  SeasonDefensiveKPReturnStats: 'def_return',
};

// A field's schema as fieldValueError reads it, or null when the record has no such field.
export function fieldMeta(record, key) {
  const field = record.getFieldByKey(key);
  if (!field) return null;
  const o = field.offset;
  return {
    type: o.type, isReference: o.isReference, minValue: o.minValue, maxValue: o.maxValue, maxLength: o.maxLength,
    length: o.length,
    enumMembers: o.enum ? o.enum.members.map(m => m.name) : null,
    // Some enums give two names one stored value (TraitDevelopment: College_Elite = XFactor = 3), and the library
    // reads back the first, so the read-back compares stored values.
    enumValues: o.enum ? Object.fromEntries(o.enum.members.map(m => [m.name, m._value])) : null,
  };
}

// Checks a value against a field's schema before save_writer.mjs sets it: the library rejects bad enum values but
// silently stores out-of-range numbers (Speed 500) and over-long strings. Returns an error message, or null.
// meta: { type, isReference, minValue, maxValue, maxLength, enumMembers }.
export function fieldValueError(meta, value) {
  if (meta.isReference) return 'reference fields are not writable here';
  if (meta.enumMembers) {
    const usable = meta.enumMembers.filter(m => !m.endsWith('_'));
    return usable.includes(value) ? null : `not one of ${usable.slice(0, 8).join(', ')}${usable.length > 8 ? ', …' : ''}`;
  }
  if (meta.type === 'string') {
    if (typeof value !== 'string') return 'must be a string';
    return meta.maxLength && value.length > meta.maxLength ? `longer than ${meta.maxLength} characters` : null;
  }
  if (meta.type === 'bool') return typeof value === 'boolean' ? null : 'must be true or false';
  if (meta.type === 'int' || meta.type === 'uint' || meta.type === 's_int') {
    if (!Number.isInteger(value)) return 'must be an integer';
    // A table the schema doesn't describe gets madden-franchise's generic Field_N schema: every field an int with
    // placeholder minValue = maxValue = 1 (FranchiseFileTable._generateGenericSchema), whatever its bit width. Only
    // 0 and 1 are sure to fit any width, so those are what a generic field accepts (LeagueSetting's 1-bit flags).
    if (isGenericIntMeta(meta)) return value === 0 || value === 1 ? null : 'a generic Field_N int takes 0 or 1 here';
    if (Number.isFinite(meta.minValue) && value < meta.minValue) return `below ${meta.minValue}`;
    const max = (meta.minValue === -40_000 && meta.maxValue === 200_000 && meta.length === 19)
      ? (2 ** 19 - 1) + meta.minValue
      : meta.maxValue;
    if (Number.isFinite(max) && value > max) return `above ${max}`;
    return null;
  }
  return `field type ${meta.type} is not writable here`;
}

// madden-franchise's generic-schema placeholder (see fieldValueError). A described int field never has min = max = 1.
export function isGenericIntMeta(meta) {
  return meta.type === 'int' && meta.minValue === 1 && meta.maxValue === 1 && !meta.enumMembers && !meta.isReference;
}

// Game rows worth exporting: a real matchup (both teams set) that has been scheduled.
export const isExportableGame = game => game.home_team_index != null && game.away_team_index != null && game.status !== 'Invalid_';

// A reference held either as the usual 32-bit string or, in a table the schema doesn't describe (LeagueSetting under
// schema 620 decodes as generic Field_N ints), as the same 32 bits read as an integer: table id = top 15 bits, row =
// low 17. Zero, a zero table id or anything else is no reference.
export function refFromValue(value) {
  if (typeof value === 'string') return decodeRef(value);
  if (!Number.isInteger(value) || value === 0 || value < -(2 ** 31) || value >= 2 ** 32) return null;
  const u = value >>> 0;
  const table = u >>> 17;
  return table ? { table, row: u & 0x1ffff } : null;
}

// One depth-chart position's Player[] slot values (in slot order) as `slots` pgids, best first. A slot that is empty,
// points outside the Player table, or at a row `pgidOfRow` doesn't know is null; holes stay where they are.
export function depthSlotPgids(values, playerTableId, pgidOfRow, slots = 6) {
  return Array.from({ length: slots }, (_, i) => {
    const ref = decodeRef(values[i]);
    if (!ref || ref.table !== playerTableId) return null;
    return pgidOfRow(ref.row) ?? null;
  });
}

const fieldNumber = name => { const m = /(\d+)$/.exec(name); return m ? Number(m[1]) : Infinity; };

// LeagueSetting's four slider references (docs/in_progress/PROGRESSION_PLAN.md §2): of the reference fields that land
// on int[] rows (by age) and ProgressionXPSlider rows (by position), the lower-numbered field of each pair is
// progression, the higher regression (sample save: Field_165 / Field_166 progression by age / position, Field_167 /
// Field_168 regression). candidates: [{ field, offset, table, row, tableName }]. A pair that isn't exactly two refs
// leaves both of its sliders null.
export function orderSliderRefs(candidates) {
  const pair = tableName => {
    const hits = candidates.filter(c => c.tableName === tableName)
      .sort((a, b) => fieldNumber(a.field) - fieldNumber(b.field) || (a.offset ?? 0) - (b.offset ?? 0));
    return hits.length === 2 ? hits : [null, null];
  };
  const [progAge, regAge] = pair('int[]');
  const [progPos, regPos] = pair('ProgressionXPSlider');
  return {
    progression_by_age: progAge, progression_by_position: progPos,
    regression_by_age: regAge, regression_by_position: regPos,
  };
}

// Every PT_* behaviour flag of a Player record as { PT_NAME: bool }.
export function playerTraits(record, fieldNames) {
  const out = {};
  for (const k of fieldNames) if (k.startsWith('PT_')) out[k] = Boolean(record[k]);
  return out;
}

// LeagueSetting fields Project Mu reads by schema name, with the attribute index each has in schema 620's LeagueSetting
// list (V2_CORE_BUILD_PLAN.md spike R3: JR toggled dev-trait regression and Field_88 went 1 -> 0). Used only when the
// loaded schema's attribute list can't be reached.
export const LEAGUE_SETTING_FALLBACK_INDEX = {
  IsDevTraitRegressionEnabled: 88,
  IsDevTraitIncreaseScenarioEnabled: 86,
};

// The record field holding schema attribute `name`. A record decoded with real names (a schema that describes the
// table) has it under `name`. One decoded generically has it as Field_N, N = the attribute's position in the schema's
// attribute list (`schemaAttrNames`, from franchise.schemaList.getSchema(table).attributes; e.g. LeagueSetting's
// PlayerProgressionAgeSliders = 165 = Field_165). When the list isn't reachable (null), `fallbackIndex` stands in;
// when the list doesn't name the attribute, or the record has no such Field_N, the field is unknown (null).
export function schemaFieldName(recordFieldNames, schemaAttrNames, name, fallbackIndex = null) {
  if (recordFieldNames.includes(name)) return name;
  const index = schemaAttrNames ? schemaAttrNames.indexOf(name) : fallbackIndex;
  if (!Number.isInteger(index) || index < 0) return null;
  const generic = `Field_${index}`;
  return recordFieldNames.includes(generic) ? generic : null;
}

// A flag's value as a boolean: true/false as is, a 1-bit int 1/0 as true/false, anything else null.
export function flagValue(value) {
  if (typeof value === 'boolean') return value;
  if (value === 1) return true;
  if (value === 0) return false;
  return null;
}

// Live Madden contract negotiations (PersonaNegotiation rows with Type MindsetConversation and Status Active) as
// [{row, playerRow, interestedTeam, status, type}]. `interestedTeam` is the decoded {table, row} reference for the
// Team table (the caller maps the row to a TeamIndex). Subject must point into the Player table. Shared by the
// reader snapshot, roster_integrity and the save-writer move guards so all four read the same rows the same way
// (M-4932). FreeAgentFrenzy rows stay Active on free agents with bidding teams, and a signing must not be refused
// for one (M-4949 F1), so only MindsetConversation talks count as an open negotiation.
export function activeNegotiations(negotiationTable, playerTableId) {
  const out = [];
  if (!negotiationTable || !Array.isArray(negotiationTable.records)) return out;
  negotiationTable.records.forEach((r, row) => {
    if (!r || r.isEmpty || r.Status !== 'Active' || r.Type !== 'MindsetConversation') return;
    const subject = decodeRef(r.Subject);
    if (!subject || subject.table !== playerTableId) return;
    out.push({
      row,
      playerRow: subject.row,
      interestedTeam: decodeRef(r.InterestedTeam),
      status: r.Status,
      type: r.Type ?? null,
    });
  });
  return out;
}
