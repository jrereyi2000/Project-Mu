"""The tuning ledger: every frozen constant with its value, its version and the receipt that set it.

CLOSE_OUT_CHECKLIST P6-03 (the record) and P6-05 (the freeze declaration that cites it). Tables from
`db/migrations/2027_03_01_tuning_ledger.sql`, mirrored in `db/init_db.sql`. Caller-owned transaction: an explicit
psycopg cursor on a NON-autocommit connection. Nothing here connects, commits, seeds or migrates.

The contract is **one row per (constant, version)**. Re-recording a pair is refused unless the caller asks to
replace it, and a version that has been frozen can never be replaced: P6-05's rule is "no constant changes without
a versioned, documented migration", so a correction goes to a new version.

A constant has to be **declared** before it can be recorded. `DECLARED` names each one with its type (int, float,
bool or enum, the four types P6-03's run needs) and, for an enum, the allowed members; the value is validated and
canonicalised against that declaration. Floats are stored canonically, so 0.60 and 0.6 are the same recorded
value and `diff` never reports a formatting change as a constant move. Adding the next frozen constant is one
`declare(...)` line here, or a `DECLARED` entry written out.

Nothing else is inferred: the report path and the run label are arguments. The actor (`set_by`) is the argument,
else `MU_SET_BY`, else `MU_AGENT_MODEL`, and there is no literal 'JR' fallback (the switchboard's rule, D5).

  record(cur, constant, value, version, *, unit=None, season=None, scope=None, report_path=None, run_label=None,
         note=None, set_by=None, replace=False) -> row
  record_many(cur, rows, version, *, ...) -> [row]        one batch under one version and receipt
  show(cur, *, constant=None, version=None) -> [row]      latest row per constant by default
  diff(cur, version_a, version_b) -> [{constant_name, status, before, after}]
  freeze(cur, version, *, set_by=None, report_path=None, run_label=None, note=None, replace=False) -> row
  frozen(cur, version) -> row | None, is_frozen(cur, version) -> bool
  installed(cur) -> bool, declaration(name) -> Declaration, canonical_value(name, value) -> str, actor(name=None)

Rollback: `DROP TABLE tuning_ledger_freezes, tuning_ledger`.
"""
import math
import os
import re
from dataclasses import dataclass

TABLE = "tuning_ledger"
FREEZES = "tuning_ledger_freezes"
VALUE_TYPES = ("int", "float", "bool", "enum")
UNATTRIBUTED = "unattributed"

COLUMNS = ("id", "constant_name", "value", "value_type", "unit", "version", "season", "scope",
           "report_path", "run_label", "set_by", "set_at", "note")
FREEZE_COLUMNS = ("version", "frozen_by", "frozen_at", "report_path", "run_label", "note")

CONSTANT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.\[\]]{0,127}$")
VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:+-]{0,63}$")
BOOL_WORDS = {"true": "true", "yes": "true", "1": "true",
              "false": "false", "no": "false", "0": "false"}


class LedgerError(RuntimeError):
    """Base class: bad input, an unknown constant or a value its declaration refuses."""


class NotInstalled(LedgerError):
    """The migration is not applied in this database."""


class UnknownConstant(LedgerError):
    """The constant is not declared, so its type cannot be validated."""


class InvalidValue(LedgerError):
    """The value, version or another field does not meet the declaration's rule."""


class DuplicateEntry(LedgerError):
    """(constant, version) already has a row and replace was not asked for."""


class FrozenVersion(LedgerError):
    """The version is frozen (P6-05): its rows are immutable and a change needs a new version."""


class MissingVersion(LedgerError):
    """No row of the ledger carries that version."""


@dataclass(frozen=True)
class Declaration:
    name: str
    value_type: str
    unit: str | None = None
    values: tuple = ()
    description: str = ""


DECLARED = {}


def _declaration(name, value_type, *, unit=None, values=(), description=""):
    if value_type not in VALUE_TYPES:
        raise LedgerError(f"{name}: value_type must be one of {', '.join(VALUE_TYPES)}, not {value_type!r}")
    if value_type == "enum" and not values:
        raise LedgerError(f"{name}: an enum declaration needs its allowed values")
    return Declaration(name=name, value_type=value_type, unit=unit, values=tuple(values),
                       description=description)


def declare(name, value_type, *, unit=None, values=(), description=""):
    """Declare a constant so it can be recorded. Returns the declaration."""
    if not CONSTANT_RE.fullmatch(name or ""):
        raise LedgerError(f"invalid constant name {name!r}")
    decl = _declaration(name, value_type, unit=unit, values=values, description=description)
    DECLARED[name] = decl
    return decl


def declaration(name):
    decl = DECLARED.get(name)
    if decl is None:
        raise UnknownConstant(
            f"{name} is not a declared tuning constant: add its declaration (name, value_type, unit) to "
            f"engines/tuning/tuning_ledger.py's DECLARED registry before it can be recorded")
    return decl


# The frozen constants P6-03 records. P3-08's receipt set TALK_STALL (docs/reference/TUNING_LEDGER.md); a constant
# is declared here when its own versioned entry is written, not before.
DECLARED.update({
    "TALK_STALL": _declaration(
        "TALK_STALL", "float", unit="share",
        description="share of CPU-to-CPU trade talks that break down (engines/gm_trade_engine.py, planner only)"),
})


def canonical_value(name, value):
    """The value validated against the declaration's type, in its canonical text form."""
    decl = declaration(name)
    text = "" if value is None else str(value).strip()
    if not text:
        raise InvalidValue(f"{name}: a value is required")
    if decl.value_type == "float":
        try:
            number = float(text)
        except ValueError:
            raise InvalidValue(f"{name}: {text!r} is not a float") from None
        if not math.isfinite(number):
            raise InvalidValue(f"{name}: {text!r} is not a finite float")
        return format(number, ".12g")
    if decl.value_type == "int":
        if not re.fullmatch(r"[+-]?\d+", text):
            raise InvalidValue(f"{name}: {text!r} is not an int")
        return str(int(text))
    if decl.value_type == "bool":
        word = BOOL_WORDS.get(text.lower())
        if word is None:
            raise InvalidValue(f"{name}: {text!r} is not a bool (true/false)")
        return word
    if text not in decl.values:
        raise InvalidValue(f"{name}: {text!r} is not one of the enum's values ({', '.join(decl.values)})")
    return text


def actor(name=None):
    """Who made the write: the argument, else MU_SET_BY, else MU_AGENT_MODEL. Never a literal 'JR'."""
    if name is not None:
        text = str(name).strip()
        if not text:
            raise LedgerError("set_by is blank")
        return text
    for env in ("MU_SET_BY", "MU_AGENT_MODEL"):
        value = (os.environ.get(env) or "").strip()
        if value:
            return value
    raise LedgerError("set_by is not set: no identifiable actor (pass --set-by, or set MU_SET_BY or "
                      "MU_AGENT_MODEL); nothing writes itself as JR")


def _version(version):
    text = "" if version is None else str(version).strip()
    if not VERSION_RE.fullmatch(text):
        raise InvalidValue(f"version {version!r} is invalid: use letters, digits, '.', '_', ':', '+' or '-', "
                           f"up to 64 characters, starting with a letter or digit")
    return text


def _text(value, label, required=False):
    if value is None:
        if required:
            raise InvalidValue(f"{label} is required")
        return None
    text = str(value).strip()
    if required and not text:
        raise InvalidValue(f"{label} is required")
    return text or None


def _season(value):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise InvalidValue(f"season must be an integer, not {value!r}")
    return value


def installed(cur):
    try:
        cur.execute(f"SELECT to_regclass('{TABLE}') IS NOT NULL AND to_regclass('{FREEZES}') IS NOT NULL")
        row = cur.fetchone()
    except Exception:                       # noqa: BLE001 - a database without the tables says so, not a crash
        return False
    if row is None:
        return False
    value = row[0] if not isinstance(row, dict) else next(iter(row.values()))
    return bool(value) and value != "f"


def _require(cur):
    if not installed(cur):
        raise NotInstalled(
            "the tuning ledger is not installed in this database: apply "
            "db/migrations/2027_03_01_tuning_ledger.sql (python3 -m db.migrate apply --file "
            "2027_03_01_tuning_ledger.sql)")


def _row(row):
    if row is None:
        return None
    if isinstance(row, dict):
        return {column: row[column] for column in COLUMNS if column in row}
    return dict(zip(COLUMNS, row))


def _freeze_row(row):
    if row is None:
        return None
    if isinstance(row, dict):
        return {column: row[column] for column in FREEZE_COLUMNS if column in row}
    return dict(zip(FREEZE_COLUMNS, row))


def _fetch(cur, constant, version):
    columns = ", ".join(COLUMNS)
    cur.execute(f"SELECT {columns} FROM {TABLE} WHERE constant_name = %s AND version = %s", (constant, version))
    return _row(cur.fetchone())


def frozen(cur, version):
    columns = ", ".join(FREEZE_COLUMNS)
    cur.execute(f"SELECT {columns} FROM {FREEZES} WHERE version = %s", (version,))
    return _freeze_row(cur.fetchone())


def is_frozen(cur, version):
    return frozen(cur, version) is not None


# ----------------------------------------------------------------------------------------------- writing ---

def record(cur, constant, value, version, *, unit=None, season=None, scope=None, report_path=None,
           run_label=None, note=None, set_by=None, replace=False):
    """Record one constant's value under one version. Returns the stored row."""
    _require(cur)
    decl = declaration(constant)
    canonical = canonical_value(constant, value)
    version = _version(version)
    set_by = actor(set_by)
    season = _season(season)
    scope = _text(scope, "scope")
    report_path = _text(report_path, "report_path")
    run_label = _text(run_label, "run_label")
    note = _text(note, "note")
    unit = _text(unit, "unit") or decl.unit

    existing = _fetch(cur, constant, version)
    _refuse_if_frozen(cur, version)          # a frozen version is frozen whole: no replace and no new row
    if existing is not None:
        if not replace:
            raise DuplicateEntry(
                f"{constant} {version} is already recorded (id {existing['id']}, value {existing['value']}, "
                f"set_by {existing['set_by']}); pass --replace to overwrite it, or record a new version")
        cur.execute(f"""UPDATE {TABLE}
                           SET value = %s, value_type = %s, unit = %s, season = %s, scope = %s,
                               report_path = %s, run_label = %s, set_by = %s, note = %s, set_at = now()
                         WHERE id = %s""",
                    (canonical, decl.value_type, unit, season, scope, report_path, run_label, set_by, note,
                     existing["id"]))
        return _fetch(cur, constant, version)

    cur.execute(f"""INSERT INTO {TABLE}
                        (constant_name, value, value_type, unit, version, season, scope, report_path, run_label,
                         set_by, note)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (constant, canonical, decl.value_type, unit, version, season, scope, report_path, run_label,
                 set_by, note))
    return _fetch(cur, constant, version)


def _refuse_if_frozen(cur, version):
    declaration_row = frozen(cur, version)
    if declaration_row is not None:
        raise FrozenVersion(
            f"{version} is frozen (by {declaration_row['frozen_by']} at {declaration_row['frozen_at']}): its rows "
            f"are immutable; record a new version, which is what P6-05's change control requires")


def record_many(cur, rows, version, *, season=None, scope=None, report_path=None, run_label=None, note=None,
                set_by=None, replace=False):
    """Record a batch under one version and one receipt. Each entry: {constant|constant_name, value, unit?,
    season?, scope?, note?}. Returns the stored rows in order."""
    version = _version(version)
    actor_value = actor(set_by)
    out = []
    for entry in rows:
        constant = entry.get("constant") or entry.get("constant_name")
        if not constant:
            raise InvalidValue("every batch entry needs a constant")
        out.append(record(
            cur, constant, entry.get("value"), version,
            unit=entry.get("unit"), season=entry.get("season", season), scope=entry.get("scope", scope),
            report_path=report_path, run_label=run_label, note=entry.get("note", note), set_by=actor_value,
            replace=replace))
    return out


def freeze(cur, version, *, set_by=None, report_path=None, run_label=None, note=None, replace=False):
    """Mark a version as the frozen one (P6-05). The version must have rows in the ledger."""
    _require(cur)
    version = _version(version)
    set_by = actor(set_by)
    report_path = _text(report_path, "report_path")
    run_label = _text(run_label, "run_label")
    note = _text(note, "note")
    cur.execute(f"SELECT count(*) FROM {TABLE} WHERE version = %s", (version,))
    row = cur.fetchone()
    count = row[0] if not isinstance(row, dict) else next(iter(row.values()))
    if not count:
        raise MissingVersion(f"no row of the tuning ledger carries version {version}: nothing to freeze")
    existing = frozen(cur, version)
    if existing is not None:
        if not replace:
            raise FrozenVersion(
                f"{version} is already frozen (by {existing['frozen_by']} at {existing['frozen_at']}); "
                f"pass --replace to rewrite the declaration")
        cur.execute(f"""UPDATE {FREEZES}
                           SET frozen_by = %s, frozen_at = now(), report_path = %s, run_label = %s, note = %s
                         WHERE version = %s""",
                    (set_by, report_path, run_label, note, version))
        return frozen(cur, version)
    cur.execute(f"""INSERT INTO {FREEZES} (version, frozen_by, report_path, run_label, note)
                    VALUES (%s, %s, %s, %s, %s)""",
                (version, set_by, report_path, run_label, note))
    return frozen(cur, version)


# ----------------------------------------------------------------------------------------------- reading ---

def show(cur, *, constant=None, version=None):
    """The latest row per constant (the default), or one constant's, or one version's rows."""
    _require(cur)
    columns = ", ".join(COLUMNS)
    if version is not None:
        version = _version(version)
        if constant is not None:
            cur.execute(f"""SELECT {columns} FROM {TABLE} WHERE version = %s AND constant_name = %s
                            ORDER BY constant_name""", (version, constant))
        else:
            cur.execute(f"SELECT {columns} FROM {TABLE} WHERE version = %s ORDER BY constant_name", (version,))
        return [_row(row) for row in cur.fetchall()]

    where = "WHERE constant_name = %s" if constant is not None else ""
    params = (constant,) if constant is not None else ()
    # Plain SQL both PostgreSQL and SQLite understand: number the rows per constant, newest first.
    cur.execute(f"""SELECT {columns} FROM (
                        SELECT {columns}, row_number() OVER (
                                   PARTITION BY constant_name ORDER BY set_at DESC, id DESC) AS _rn
                          FROM {TABLE} {where}
                    ) latest WHERE _rn = 1 ORDER BY constant_name""", params)
    return [_row(row) for row in cur.fetchall()]


def diff(cur, version_a, version_b):
    """What changed between two versions. Each entry: {constant_name, status, before, after}; status is `changed`,
    `added` (only in version_b), `removed` (only in version_a) or `same`."""
    _require(cur)
    version_a, version_b = _version(version_a), _version(version_b)
    left, right = show(cur, version=version_a), show(cur, version=version_b)
    if not left:
        raise MissingVersion(f"no row of the tuning ledger carries version {version_a}")
    if not right:
        raise MissingVersion(f"no row of the tuning ledger carries version {version_b}")
    before = {row["constant_name"]: row for row in left}
    after = {row["constant_name"]: row for row in right}
    changes = []
    for name in sorted(set(before) | set(after)):
        old, new = before.get(name), after.get(name)
        if old is None:
            status = "added"
        elif new is None:
            status = "removed"
        elif (old["value"], old["value_type"], old["unit"]) == (new["value"], new["value_type"], new["unit"]):
            status = "same"
        else:
            status = "changed"
        changes.append({"constant_name": name, "status": status, "before": old, "after": new})
    return changes
