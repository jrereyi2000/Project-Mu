"""The voice registry: rows, the 200-voice cap and the spend ledger (VOICE_CAST_SCAFFOLDING_PLAN §2.3).

One JSON file (`data/voice_cast/registry.json` by default) holds every designed or assigned voice and
every dollar spent on the cast, so a re-run can be idempotent and the Gemini project cap can be
counted instead of guessed:

    {
      "version": 1,
      "updated_at": "2026-11-19T14:16:47+00:00",
      "voices": {"<person_key>": {row}, ...},   # one row per person, replaced on re-design
      "spend":  [{"run_id", "kind", "person_key", "usd", "tokens", "at"}, ...]   # append-only
    }

Two rules drive the whole class.

**Fail closed.** A file that exists but cannot be read as this schema raises `RegistryError` and
nothing is written. It is never treated as empty: `tools/madden_pilot/jobs.py:703-709` is the
lesson, where a corrupt read became `{}` and the next write wiped every other record. A registry
that failed to load cannot exist, so a `put()` can never overwrite what it could not read. Only
`load_or_new()` reads a missing file as an empty registry, and only because the caller said so.

**Slots are stored voices.** The API's cap counts custom (designed) voices; a `stock: true` row is
a reference into Gemini's own catalogue and costs no slot and no TTL. A retired row keeps its slot
until `expire_time` passes, because the API's TTL is a year from last use and no delete verb is
documented (R3), so retiring a voice is bookkeeping, not a refund.
"""

import datetime
import json
import os
import tempfile
from pathlib import Path

__all__ = ["CAP", "DEFAULT_PATH", "ROW_FIELDS", "Registry", "RegistryError"]

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PATH = ROOT / "data" / "voice_cast" / "registry.json"

SCHEMA_VERSION = 1
CAP = 200

ACTIVE = "active"
RETIRED = "retired"
STATUSES = (ACTIVE, RETIRED)

# The row shape the spike proved (`data/reference/voice_spike/created_voices.json`) plus the plan's
# fields. Every row carries all of them after validation; a missing optional one is None.
ROW_FIELDS = (
    "person_key",
    "brief_sha256",
    "voice_id",
    "model",
    "display_name",
    "stock",
    "accent",
    "gender",
    "created_at",
    "expire_time",
    "last_used_at",
    "status",
    "preview_path",
    "approved_by",
    "approved_at",
)
REQUIRED_ROW_FIELDS = ("person_key", "stock", "status")

# Written by `retire` and kept on the row, so a retired voice still says why it went.
RETIRE_FIELDS = ("retired_reason", "retired_at")

LEDGER_FIELDS = ("run_id", "kind", "person_key", "usd", "tokens", "at")
REQUIRED_LEDGER_FIELDS = ("run_id", "kind", "usd", "at")


class RegistryError(Exception):
    """The registry file is missing when it was expected, unreadable, or not this schema."""


# time ----------------------------------------------------------------------------------------
def _utcnow():
    return datetime.datetime.now(datetime.timezone.utc)


def _parse_time(value, where):
    """An ISO 8601 timestamp (the spike writes `2027-11-19 14:16:47.295740+00:00`), or raise."""
    if isinstance(value, datetime.datetime):
        return value
    if not isinstance(value, str) or not value.strip():
        raise RegistryError(f"{where}: expected an ISO timestamp, got {value!r}")
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.datetime.fromisoformat(text)
    except ValueError as exc:
        raise RegistryError(f"{where}: {value!r} is not an ISO timestamp ({exc})") from None
    if parsed.tzinfo is None:                    # a naive stamp is read as UTC, never as local time
        parsed = parsed.replace(tzinfo=datetime.timezone.utc)
    return parsed


def _iso(value):
    return value.isoformat(timespec="seconds")


def _check_text(value, where, *, allow_none=True):
    if value is None and allow_none:
        return None
    if not isinstance(value, str) or not value.strip():
        raise RegistryError(f"{where}: expected a non-empty string, got {value!r}")
    return value


# rows ----------------------------------------------------------------------------------------
def _row_label(row):
    key = row.get("person_key") if isinstance(row, dict) else None
    return f"registry row {key!r}" if isinstance(key, str) and key else "registry row"


def validate_row(row, where="row"):
    """The row as the registry stores it: every ROW_FIELDS key, defaults filled, or RegistryError.

    Validation is the write barrier as well as the read one — `put` runs it before anything is
    touched, so a malformed row is refused while the file on disk is still the last good one.
    """
    if not isinstance(row, dict):
        raise RegistryError(f"{where}: a row must be a JSON object, got {type(row).__name__}")
    missing = [key for key in REQUIRED_ROW_FIELDS if key not in row]
    if missing:
        raise RegistryError(f"{where}: missing required field(s) {', '.join(missing)}")

    out = {key: row.get(key) for key in ROW_FIELDS}
    out.update({key: row.get(key) for key in RETIRE_FIELDS if key in row})

    _check_text(out["person_key"], f"{where}.person_key", allow_none=False)
    if not isinstance(out["stock"], bool):
        raise RegistryError(f"{where}.stock: expected true or false, got {out['stock']!r}")
    if out["status"] not in STATUSES:
        raise RegistryError(f"{where}.status: expected one of {STATUSES}, got {out['status']!r}")

    for key in ("brief_sha256", "model", "display_name", "accent", "gender", "preview_path",
                "approved_by", "voice_id"):
        _check_text(out[key], f"{where}.{key}")

    if out["stock"] and out["expire_time"] is not None:
        # A catalogue voice has no TTL of ours; storing one would make the row look like it holds
        # a slot and confuse every later headroom count.
        raise RegistryError(f"{where}.expire_time: a stock row keeps expire_time null")

    if out["expire_time"] is not None:
        _parse_time(out["expire_time"], f"{where}.expire_time")   # headroom must never crash mid-run
    for key in ("created_at", "last_used_at", "approved_at", "retired_at"):
        if out.get(key) is not None:
            _parse_time(out[key], f"{where}.{key}")

    if out["status"] == RETIRED:
        _check_text(out.get("retired_reason"), f"{where}.retired_reason", allow_none=False)
    return out


def occupies_slot(row, now=None):
    """Does this row consume one of the API's stored-voice slots right now?

    No for a stock row (a catalogue reference). Yes for a row still marked active — even past its
    stamped `expire_time`, because the row still says the voice is ours and counting it can only
    make headroom conservative (that row is due for a re-design, which replaces it, not adds one).
    A retired row counts until its `expire_time` passes, and forever if it has none, because
    nothing here promises the API forgot it.
    """
    if row.get("stock"):
        return False
    if row.get("status") == ACTIVE:
        return True
    if row.get("status") != RETIRED:
        raise RegistryError(f"row {row.get('person_key')!r}: unknown status {row.get('status')!r}")
    if row.get("expire_time") is None:
        return True
    cutoff = _parse_time(now, "headroom now") if now is not None else _utcnow()
    return _parse_time(row["expire_time"], f"row {row.get('person_key')!r}.expire_time") > cutoff


def validate_ledger_entry(entry, where="spend entry"):
    """One `spend` line, as written: run, kind, person, dollars, tokens, timestamp."""
    if not isinstance(entry, dict):
        raise RegistryError(f"{where}: must be a JSON object, got {type(entry).__name__}")
    missing = [key for key in REQUIRED_LEDGER_FIELDS if key not in entry]
    if missing:
        raise RegistryError(f"{where}: missing required field(s) {', '.join(missing)}")
    _check_text(entry["run_id"], f"{where}.run_id", allow_none=False)
    _check_text(entry["kind"], f"{where}.kind", allow_none=False)
    _check_text(entry.get("person_key"), f"{where}.person_key")
    usd = entry["usd"]
    if isinstance(usd, bool) or not isinstance(usd, (int, float)) or usd < 0:
        raise RegistryError(f"{where}.usd: expected a non-negative number, got {usd!r}")
    tokens = entry.get("tokens")
    if tokens is not None and (isinstance(tokens, bool) or not isinstance(tokens, int) or tokens < 0):
        raise RegistryError(f"{where}.tokens: expected a non-negative integer or null, got {tokens!r}")
    _parse_time(entry["at"], f"{where}.at")
    return {key: entry.get(key) for key in LEDGER_FIELDS}


# the registry -------------------------------------------------------------------------------
class Registry:
    """One registry file: rows by `person_key`, plus the append-only spend ledger.

    `load()` never invents an empty registry — a missing or malformed file raises `RegistryError`.
    `load_or_new()` is the one caller-declared exception, for a path that legitimately has no file
    yet. Every mutation validates first, then writes the whole file to a temp file beside it and
    `os.replace`s it into place, so a reader sees the old file or the new one and never half of
    either.
    """

    def __init__(self, path, voices=None, spend=None):
        self.path = Path(path)
        self._voices = dict(voices or {})
        self._spend = list(spend or [])

    # loading ------------------------------------------------------------------------------
    @classmethod
    def load(cls, path):
        """Read an existing registry. A missing, unreadable or schema-invalid file raises."""
        path = Path(path)
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            raise RegistryError(
                f"registry file {path} is missing; use load_or_new() only when no file is expected"
            ) from None
        except OSError as exc:
            raise RegistryError(f"registry file {path} cannot be read: {exc}") from None
        return cls._from_text(path, text)

    @classmethod
    def load_or_new(cls, path):
        """Read an existing registry, or start an empty one when no file exists yet.

        The name is the permission: this is the only entry point that treats a missing file as
        empty, and it still raises on a file that is there and bad. It does not write.
        """
        path = Path(path)
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return cls(path)
        except OSError as exc:
            raise RegistryError(f"registry file {path} cannot be read: {exc}") from None
        return cls._from_text(path, text)

    @classmethod
    def _from_text(cls, path, text):
        where = f"registry file {path}"
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise RegistryError(f"{where} is not valid JSON: {exc}") from None
        if not isinstance(data, dict):
            raise RegistryError(f"{where}: top level must be a JSON object, got {type(data).__name__}")

        version = data.get("version", SCHEMA_VERSION)
        if version != SCHEMA_VERSION:
            raise RegistryError(f"{where}: schema version {version!r}, expected {SCHEMA_VERSION}")

        raw_voices = data.get("voices", {})
        if not isinstance(raw_voices, dict):
            raise RegistryError(f"{where}: 'voices' must be an object keyed by person_key")
        voices = {}
        for key, row in raw_voices.items():
            clean = validate_row(row, f"{where}: voice {key!r}")
            if clean["person_key"] != key:
                raise RegistryError(
                    f"{where}: voice stored under {key!r} carries person_key "
                    f"{clean['person_key']!r}; one row per person_key, and they must agree"
                )
            voices[key] = clean

        raw_spend = data.get("spend", [])
        if not isinstance(raw_spend, list):
            raise RegistryError(f"{where}: 'spend' must be a list of ledger entries")
        spend = [validate_ledger_entry(entry, f"{where}: spend[{i}]")
                 for i, entry in enumerate(raw_spend)]

        return cls(path, voices, spend)

    # reading ------------------------------------------------------------------------------
    def get(self, person_key):
        """This person's row as a copy, or None. A copy, so a caller cannot edit the registry by
        accident and leave the file disagreeing with memory."""
        row = self._voices.get(person_key)
        return dict(row) if row is not None else None

    def active(self):
        """Every row with `status == "active"`, ordered by `person_key`."""
        return [dict(self._voices[key]) for key in sorted(self._voices)
                if self._voices[key]["status"] == ACTIVE]

    def rows(self):
        """Every row, active and retired, ordered by `person_key`."""
        return [dict(self._voices[key]) for key in sorted(self._voices)]

    def spend_log(self):
        """The spend ledger as copies, oldest first."""
        return [dict(entry) for entry in self._spend]

    def headroom(self, cap=CAP, now=None):
        """Slots left under the cap: `cap` minus every stored voice still occupying one.

        Stock rows never count. An active row always counts; a retired row keeps counting until
        `expire_time` passes. The result can be negative — that is a real answer (the cast is over
        the cap), not an error.
        """
        used = sum(1 for row in self._voices.values() if occupies_slot(row, now))
        return int(cap) - used

    # writing ------------------------------------------------------------------------------
    def put(self, row):
        """Store this row under its `person_key`, replacing any row already there, and persist.

        Validates before touching memory or disk, so a bad row leaves the last good file alone.
        """
        clean = validate_row(row, _row_label(row))
        key = clean["person_key"]
        self._voices[key] = clean
        self._save()
        return dict(clean)

    def retire(self, person_key, reason):
        """Mark a row retired and persist. The row stays, keeps its `expire_time`, and keeps
        counting against `headroom` until that time passes."""
        row = self._voices.get(person_key)
        if row is None:
            raise RegistryError(f"cannot retire {person_key!r}: no such row")
        _check_text(reason, "retire reason", allow_none=False)
        retired = dict(row)
        retired["status"] = RETIRED
        retired["retired_reason"] = reason
        retired["retired_at"] = _iso(_utcnow())
        retired = validate_row(retired, f"registry row {person_key!r}")
        self._voices[person_key] = retired
        self._save()
        return dict(retired)

    def spend(self, run_id, kind, person_key, usd, tokens=None):
        """Append one ledger entry and persist. Earlier entries are never rewritten."""
        entry = validate_ledger_entry(
            {
                "run_id": run_id,
                "kind": kind,
                "person_key": person_key,
                "usd": usd,
                "tokens": tokens,
                "at": _iso(_utcnow()),
            }
        )
        self._spend.append(entry)
        self._save()
        return dict(entry)

    # persistence --------------------------------------------------------------------------
    def _payload(self):
        return {
            "version": SCHEMA_VERSION,
            "updated_at": _iso(_utcnow()),
            "voices": {key: self._voices[key] for key in sorted(self._voices)},
            "spend": list(self._spend),
        }

    def _save(self):
        """Write the whole file atomically: temp file in the same directory, then `os.replace`.

        Same directory matters — `os.replace` is only atomic within one filesystem. The temp file
        is removed on any failure, so a crashed write leaves the previous registry intact and no
        `.tmp` behind it.
        """
        parent = self.path.parent
        parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(self._payload(), indent=2, sort_keys=True) + "\n"
        fd, tmp_name = tempfile.mkstemp(dir=str(parent), prefix=f".{self.path.name}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(text)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_name, self.path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
