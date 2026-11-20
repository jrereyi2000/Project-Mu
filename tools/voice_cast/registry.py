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

Four rules drive the whole class.

**Fail closed.** A file that exists but cannot be read as this schema raises `RegistryError` and
nothing is written. It is never treated as empty: `tools/madden_pilot/jobs.py:703-709` is the
lesson, where a corrupt read became `{}` and the next write wiped every other record. A registry
that failed to load cannot exist, so a `put()` can never overwrite what it could not read. Only
`load_or_new()` reads a missing file as an empty registry, and only because the caller said so.
The schema is required in both directions: `version`, `voices` and `spend` must be present, and an
unknown top-level key is a damaged or mis-spelt file rather than a file with less in it (`{}` and
`{"version": 1, "voces": {}}` both raise; audit-c1 F4).

**A write is a merge, not a snapshot.** Two processes hold a `Registry` at once in normal use (a
design run lasts about 17 minutes; a render spends from the same file), so writing this object's
whole in-memory state would let the last writer win and lose the other's rows *and* spend entries —
a cap bypass (audit-c1 F5/M6). Every mutation therefore takes an exclusive `flock` on
`.<name>.lock` beside the file, re-reads the file it is about to replace, applies its one change to
that fresh copy, writes, and only then adopts the merged state in memory. A failed write leaves
memory exactly as it was, so the next save cannot persist a change that never landed (F7b).

**Slots are stored voices.** The API's cap counts custom (designed) voices; a `stock: true` row is
a reference into Gemini's own catalogue and costs no slot and no TTL. A retired row keeps its slot
until `expire_time` passes, because the API's TTL is a year from last use; `DELETE /v1beta/voices`
does free one (measured 2026-11-19, 18 stored to 17), so `design_one` deletes the voice it replaces
and records that in the ledger — a re-design holds one slot, not two (H1/F3).
"""

import contextlib
import datetime
import json
import math
import os
import tempfile
from pathlib import Path

try:                                     # POSIX; the project runs under Linux/WSL
    import fcntl
except ImportError:                      # pragma: no cover - no lock rather than no registry
    fcntl = None

__all__ = ["CAP", "DEFAULT_PATH", "ROW_FIELDS", "Registry", "RegistryError", "SCHEMA_FIELDS"]

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PATH = ROOT / "data" / "voice_cast" / "registry.json"

SCHEMA_VERSION = 1
CAP = 200

# Every top-level key of the file. `version`, `voices` and `spend` are required — see `_from_text`.
SCHEMA_FIELDS = ("version", "updated_at", "voices", "spend")
SCHEMA_REQUIRED = ("version", "voices", "spend")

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
    if isinstance(usd, bool) or not isinstance(usd, (int, float)) or not math.isfinite(usd) or usd < 0:
        raise RegistryError(f"{where}.usd: expected a finite non-negative number, got {usd!r}")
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
    yet. Every mutation validates first, then merges itself into the file's *current* contents under
    an exclusive lock and writes the whole file to a temp file beside it before `os.replace`ing it
    into place, so a reader sees the old file or the new one and never half of either, and a second
    writer's rows and ledger entries survive.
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

        unknown = sorted(set(data) - set(SCHEMA_FIELDS))
        if unknown:
            raise RegistryError(
                f"{where}: unknown top-level key(s) {', '.join(map(repr, unknown))}; this schema has "
                f"{', '.join(SCHEMA_FIELDS)}. An empty object or a misspelt key is a damaged file, never "
                f"an empty registry: nothing is written over it"
            )
        missing = [key for key in SCHEMA_REQUIRED if key not in data]
        if missing:
            raise RegistryError(
                f"{where}: missing required top-level field(s) {', '.join(missing)}; this schema has "
                f"{', '.join(SCHEMA_FIELDS)}. Nothing is written over a file that cannot be read"
            )

        version = data["version"]
        if version != SCHEMA_VERSION:
            raise RegistryError(f"{where}: schema version {version!r}, expected {SCHEMA_VERSION}")
        if data.get("updated_at") is not None:
            _parse_time(data["updated_at"], f"{where}.updated_at")

        raw_voices = data["voices"]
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

        raw_spend = data["spend"]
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

        Validates before touching memory or disk, so a bad row leaves the last good file alone. The
        write re-reads the file under the lock and merges: a row another writer added in the
        meantime survives (F5/M6), and a failed write leaves this object's memory untouched (F7b).
        """
        clean = validate_row(row, _row_label(row))
        key = clean["person_key"]

        def apply(fresh):
            fresh._voices[key] = dict(clean)

        self._mutate(apply)
        return dict(clean)

    def retire(self, person_key, reason):
        """Mark a row retired and persist. The row stays, keeps its `expire_time`, and keeps
        counting against `headroom` until that time passes.

        Retiring is bookkeeping only: the voice is still stored on the API and its slot is still
        spent. Only `DELETE /v1beta/voices` frees one, which is why a re-design deletes rather than
        retires (tools/voice_cast/design.py).
        """
        _check_text(reason, "retire reason", allow_none=False)

        def apply(fresh):
            row = fresh._voices.get(person_key)
            if row is None:
                raise RegistryError(f"cannot retire {person_key!r}: no such row")
            retired = dict(row)
            retired["status"] = RETIRED
            retired["retired_reason"] = reason
            retired["retired_at"] = _iso(_utcnow())
            fresh._voices[person_key] = validate_row(retired, f"registry row {person_key!r}")
            return dict(fresh._voices[person_key])

        return self._mutate(apply)

    def approve(self, person_key, approved_by="JR", *, voice_id=None, at=None):
        """Record that JR approved this voice for use, and persist (JR's Q3).

        Approval is per voice and per person: `approved_by` and `approved_at` are the two fields the
        listen page's `picks.json` answers, and `render_cached` refuses a row without them. A pick
        that names a `voice_id` the row does not hold is refused before anything is written, so a
        stale picks file can never approve the wrong voice.
        """
        _check_text(approved_by, "approved_by", allow_none=False)
        stamp = _iso(_parse_time(at, "approve at")) if at is not None else _iso(_utcnow())

        def apply(fresh):
            row = fresh._voices.get(person_key)
            if row is None:
                raise RegistryError(f"cannot approve {person_key!r}: no such row")
            if voice_id is not None and str(row.get("voice_id")) != str(voice_id):
                raise RegistryError(
                    f"cannot approve {person_key!r}: the pick names voice {voice_id!r} but the row holds "
                    f"{row.get('voice_id')!r} — the voice changed since the page was built"
                )
            approved = dict(row)
            approved["approved_by"] = approved_by
            approved["approved_at"] = stamp
            fresh._voices[person_key] = validate_row(approved, f"registry row {person_key!r}")
            return dict(fresh._voices[person_key])

        return self._mutate(apply)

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

        def apply(fresh):
            fresh._spend.append(dict(entry))

        self._mutate(apply)
        return dict(entry)

    def touch(self, person_key, voice_id, at=None):
        """Stamp `last_used_at` on this row, and only while it still holds this voice.

        A render's spend and its TTL touch are two mutations, and a design or an `approve` can land
        between them. Writing back a row read before the render would put the *deleted* voice back
        (audit-c1 N2: H1's resurrection path), so the update is one field, applied to the file's
        current contents under the lock, and skipped when the row has changed hands. A missing row,
        a different `voice_id` or a retired row is a no-op; the touch only keeps a live voice alive.
        """
        stamp = _iso(_parse_time(at, "touch at")) if at is not None else _iso(_utcnow())

        def apply(fresh):
            row = fresh._voices.get(person_key)
            if row is None or str(row.get("voice_id")) != str(voice_id):
                return None
            # A retired row is a no-op too: the touch exists only to keep a live voice alive, and a
            # retired row is on its way out of the slot, so stamping it would contradict the
            # docstring and keep nothing alive (M-2286 N4).
            if row.get("status") != ACTIVE:
                return None
            touched = dict(row)
            touched["last_used_at"] = stamp
            fresh._voices[person_key] = validate_row(touched, f"registry row {person_key!r}")
            return dict(fresh._voices[person_key])

        return self._mutate(apply)

    # persistence --------------------------------------------------------------------------
    def _payload(self):
        return {
            "version": SCHEMA_VERSION,
            "updated_at": _iso(_utcnow()),
            "voices": {key: self._voices[key] for key in sorted(self._voices)},
            "spend": list(self._spend),
        }

    @contextlib.contextmanager
    def _locked(self):
        """An exclusive advisory lock on `.<name>.lock` beside the registry.

        A lock file rather than the registry itself: the registry is replaced by `os.replace`, so a
        lock on its inode would stop protecting the file the moment it is swapped. Without `fcntl`
        (a non-POSIX host) the mutation still re-reads and merges — it only loses the mutual
        exclusion between two writers in the same instant.
        """
        lock_path = self.path.with_name(f".{self.path.name}.lock")
        handle = open(lock_path, "a+", encoding="utf-8")
        try:
            if fcntl is not None:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            yield
        finally:
            try:
                if fcntl is not None:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            finally:
                handle.close()

    def _reread_for_write(self):
        """The file's current contents, for a mutation to merge into. A missing file is empty here.

        A file that cannot be read raises: this method is the last chance to notice that the thing
        about to be replaced is not a registry. When no file exists, the in-memory state is used,
        because nothing on disk can be lost and a caller may have seeded this object (`assign
        --dry-run` does exactly that against a throwaway copy).
        """
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return Registry(self.path, self._voices, self._spend)
        except OSError as exc:
            raise RegistryError(f"registry file {self.path} cannot be read: {exc}") from None
        return Registry._from_text(self.path, text)

    def _mutate(self, mutator):
        """Apply one change to the file's current contents under the lock, then adopt the merge.

        `mutator(fresh)` returns whatever the caller wants back (a retired row, an approved row);
        it runs against the freshly re-read registry, never against this object's snapshot, and the
        write happens only after it returns. Memory is replaced by the merged state only once the
        write has succeeded, so a change that failed to land is not persisted by the next save.
        """
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._locked():
            fresh = self._reread_for_write()
            value = mutator(fresh)
            fresh._write()
        self._voices = dict(fresh._voices)
        self._spend = list(fresh._spend)
        return value

    def _write(self):
        """Write the whole file atomically: temp file in the same directory, then `os.replace`.

        Same directory matters — `os.replace` is only atomic within one filesystem. The temp file
        is removed on any failure, so a crashed write leaves the previous registry intact and no
        `.tmp` behind it. `allow_nan=False` keeps a NaN or an infinity out of the file: it would
        reload as an `inf` total that no later sum could recover from.
        """
        parent = self.path.parent
        parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(self._payload(), indent=2, sort_keys=True, allow_nan=False) + "\n"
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
