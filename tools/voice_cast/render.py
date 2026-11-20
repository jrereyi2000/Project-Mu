"""One line in a person's voice: render, cache, price, and the pre-rendered filler.

(VOICE_CAST_SCAFFOLDING_PLAN §2.5, U5. Reads `VOICE_AGENTS_FEASIBILITY.md` §10.1 and §10.3.)

Three functions, in the order a caller meets them:

    render_line(client, voice_id, text, ...)   one unary `interactions.create` call, spoken text, WAV
    render_cached(client, voice_id, text, ...) the same line through the on-disk cache and the spend ledger
    filler(person_key, ...)                    the "one moment" line already on disk, or None

**The line is spoken, not written.** A line is authored in the database register ("CB Tariq Woolen 86",
"2027 R2 (CAR)") and has to reach the model the way a man says it. Callers pass the full names and pick
placeholders the line carries, and the text is rewritten through :mod:`engines.spoken` — `spoken_name` for
people (with first-name ambiguity across the names given) and `spoken_pick` for picks — before it is sent or
hashed. The spike found both clean (`VOICE_AGENTS_FEASIBILITY.md` §10.2).

**Unary audio.** `response_format={"type": "audio", "mime_type": "audio/wav"}` returns a complete WAV with a
RIFF header (§10.1), so the bytes are written straight out and never wrapped or re-muxed. A payload without a
RIFF header is a contract break and raises rather than landing in the cache.

**The timeout is the point.** Two of the spike's eleven calls stalled for ~135 s (§10.3). Every call here is
held to a client-side deadline (6–8 s) on a daemon thread, retried once, and then reported as
`timeout=True` with **no bytes** — a stall never reaches a caller looking like a slow success. The caller
plays the filler instead, and :func:`filler` only ever reads a file that was rendered ahead of time; it never
synthesises, because a filler that needs the stalled API is not a filler.

**The cache is the cost model.** Synthesis is $0.0117–$0.0168 per 1k characters and a cached line is $0
(§10.3). A line is keyed `sha256(voice_id | spoken text | style | model)` over canonical JSON separators, so
the same line at a different delivery or model is a different file and never a mis-served one. Files are
written atomically: a temp file beside the target, then `os.replace`, so a reader sees the whole WAV or
nothing.

**Pricing uses the measured basis, not a guess.** Audio output is exactly **25.00 tokens per second** of WAV
(every unary 3.8 response the spike measured: 138/5.52, 86/3.44, 100/4.00, 141/5.64, 162/6.48, 300/12.00), at
the 2026 list price per 1M audio tokens — $6.00 flash-lite, $9.00 flash — plus the text input at $0.50/1M.
Those constants are at the top of this module with their source. A duration is read from the WAV's own `fmt `
/`data` chunks, so the price follows the audio that was actually produced.

**A voice is spoken only after JR approved it.** JR's Q3 (2026-11-19) is that every voice is approved per voice on
the listen page, stock assignments included, *before* a production render. ``render_cached`` therefore refuses a
``person_key`` whose registry row carries no ``approved_by`` — before the cache is read and before any client call —
unless the caller passes ``allow_unapproved=True`` (``render --allow-unapproved``), and that render is recorded in
the ledger under its own kind so an unapproved use is never invisible. Approval is recorded by
``python3 -m tools.voice_cast approve --picks picks.json`` from the listen page's export.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import math
import os
import tempfile
import threading
from pathlib import Path

from engines.spoken import spoken_name, spoken_pick

__all__ = [
    "AUDIO_TOKENS_PER_SECOND",
    "DEFAULT_CACHE_DIR",
    "DEFAULT_MODEL",
    "DEFAULT_TIMEOUT",
    "FILLER_TEXT",
    "USD_PER_M_AUDIO_TOKENS",
    "USD_PER_M_TEXT_TOKENS",
    "RenderError",
    "cache_key",
    "estimate_line_usd",
    "filler",
    "filler_key",
    "render_cached",
    "render_filler",
    "render_line",
    "speak",
    "wav_seconds",
]

ROOT = Path(__file__).resolve().parents[2]

DEFAULT_MODEL = "gemini-3.8-flash-lite-tts"
DEFAULT_TIMEOUT = 8.0                      # §10.3: hold a call to 6–8 s, then stop waiting
DEFAULT_CACHE_DIR = "data/voice_cast/cache"

# The line a stalled turn plays. Fixed text, so its cache key per person is fixed too.
FILLER_TEXT = "One moment."

# The measured basis (VOICE_AGENTS_FEASIBILITY.md §10.3, checked 2026-11-19; D34):
#   audio output tokens are exactly 25.00 per second of audio in every unary 3.8 response;
#   2026 list price per 1M audio tokens is $6.00 (`gemini-3.8-flash-lite-tts`) and $9.00
#   (`gemini-3.8-flash-tts`); text input is $0.50 per 1M tokens. The 2027 prices double the
#   audio rate; nothing here switches to them, because the ledger records what was billed now.
AUDIO_TOKENS_PER_SECOND = 25.00
USD_PER_M_AUDIO_TOKENS = {
    "gemini-3.8-flash-lite-tts": 6.00,
    "gemini-3.8-flash-tts": 9.00,
}
USD_PER_M_TEXT_TOKENS = 0.50

# Rough characters-per-token for the text *fallback* only. It is never preferred over a usage field:
# it exists so a response that reports audio but no prompt tokens is still priced in full, not at zero.
CHARS_PER_TEXT_TOKEN = 4.0

# Characters of spoken text per second of audio, for the *cap estimate* only (£170 wpm ≈ 14 characters a
# second at English's ~5.5 characters a word). Never used to bill: a bill comes from the WAV's duration.
CHARS_PER_SECOND = 14.0

# A response item that carries audio, by the names the Interactions API uses.
_AUDIO_ITEM_TYPES = ("audio", "output_audio", "audio_chunk")
_AUDIO_ITEM_FIELDS = ("data", "audio", "content", "bytes")


class RenderError(Exception):
    """The request was malformed, the model has no measured price, or the reply was not a WAV."""


# time ----------------------------------------------------------------------------------------
def _utcnow():
    return datetime.datetime.now(datetime.timezone.utc)


def _iso(value):
    return value.isoformat(timespec="seconds")


# names, picks and the spoken line ------------------------------------------------------------
def _pick_spec(spec):
    """A pick placeholder as `(needle, pick, whose, origin, round_only)`.

    A dict names its keys (`{"needle", "pick", "whose", "origin", "round_only"}`); a tuple is
    `(needle, pick, whose[, origin[, round_only]])`. `needle` is the text the label has in the line
    ("2027 R2 (CAR)"), `pick` is the `(season, round, origin_abbr)` tuple `spoken_pick` speaks.
    """
    if isinstance(spec, dict):
        return (
            str(spec.get("needle") or ""),
            spec.get("pick"),
            spec.get("whose", "mine"),
            spec.get("origin"),
            bool(spec.get("round_only", False)),
        )
    values = tuple(spec)
    if len(values) < 3:
        raise RenderError(
            "a pick placeholder is (needle, pick, whose[, origin[, round_only]]) "
            f"or a dict with those keys, got {spec!r}"
        )
    padded = values + (None, None, False)[len(values) - 3:]
    return (str(padded[0] or ""), padded[1], padded[2], padded[3], bool(padded[4]))


def speak(text, *, names=(), picks=()):
    """The line as it is said: full names and pick labels replaced through `engines.spoken`.

    `names` is every full name the line carries; they are replaced longest first, and each goes
    through `spoken_name(..., taken=names)` so two men who share a first name both keep their last
    ("Josh Allen" and "Josh Jacobs" stay whole). `picks` is the pick placeholders (see
    `_pick_spec`). Text with no names and no picks comes back unchanged.
    """
    spoken = str(text or "")
    if not spoken.strip():
        raise RenderError("speak: nothing to say (empty text)")

    name_list = [str(name).strip() for name in (names or ()) if str(name or "").strip()]
    for full in sorted(name_list, key=len, reverse=True):
        if full in spoken:
            spoken = spoken.replace(full, spoken_name(full, taken=name_list))

    for spec in picks or ():
        needle, pick, whose, origin, round_only = _pick_spec(spec)
        if not needle or needle not in spoken:
            continue
        words = spoken_pick(pick, whose, origin=origin, round_only=round_only)
        if words:
            spoken = spoken.replace(needle, words)

    return spoken


# the cache -----------------------------------------------------------------------------------
def _cache_dir(cache_dir):
    path = Path(cache_dir)
    return path if path.is_absolute() else ROOT / path


def _model_name(model):
    """`models/gemini-3.8-flash-tts` and `gemini-3.8-flash-tts` are the same model."""
    name = str(model or "").strip()
    return name[len("models/"):] if name.startswith("models/") else name


def cache_key(voice_id, text, style=None, model=DEFAULT_MODEL):
    """`sha256(voice_id | text | style | model)`, over canonical JSON so the separators cannot run.

    The text hashed is the **spoken** text — the same string that is sent — so the key answers
    "what did this voice say", not "what label did the writer hand us". `style=None` and
    `style=""` are one request and one key.
    """
    body = json.dumps(
        [str(voice_id or ""), str(text or ""), "" if style is None else str(style), _model_name(model)],
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def filler_key(person_key):
    """The fixed per-person key the "one moment" line is stored under (never a line's own key)."""
    key = str(person_key or "").strip()
    if not key:
        raise RenderError("filler_key: a person_key is required")
    return "filler-" + hashlib.sha256(key.encode("utf-8")).hexdigest()


def _atomic_write(path, data):
    """Write `data` to `path` whole: temp file beside it, then `os.replace`. No `.tmp` is left."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


# the WAV -------------------------------------------------------------------------------------
def wav_seconds(wav):
    """The duration of a RIFF/WAVE payload, from its own `fmt ` and `data` chunks.

    The API returns 24 kHz mono 16-bit WAV (§10.1), but the header is read rather than assumed, so
    the price follows the audio actually produced. A payload that is not RIFF/WAVE raises: it must
    never be written to the cache as if it were a line.
    """
    if not isinstance(wav, (bytes, bytearray)) or len(wav) < 12:
        raise RenderError("render: the response carried no audio bytes")
    wav = bytes(wav)
    if wav[:4] not in (b"RIFF", b"RF64") or wav[8:12] != b"WAVE":
        raise RenderError("render: the response is not a RIFF/WAVE file (expected a complete WAV)")

    byte_rate = None
    position = 12
    while position + 8 <= len(wav):
        chunk_id = wav[position:position + 4]
        size = int.from_bytes(wav[position + 4:position + 8], "little")
        body = position + 8
        if chunk_id == b"fmt " and size >= 16 and body + 16 <= len(wav):
            channels = int.from_bytes(wav[body + 2:body + 4], "little")
            rate = int.from_bytes(wav[body + 4:body + 8], "little")
            bits = int.from_bytes(wav[body + 14:body + 16], "little")
            block_align = int.from_bytes(wav[body + 12:body + 14], "little")
            byte_rate = block_align * rate or channels * rate * max(1, bits // 8)
        elif chunk_id == b"data":
            if not byte_rate:
                break
            available = min(size, max(0, len(wav) - body))
            return available / float(byte_rate) if byte_rate else 0.0
        position = body + size + (size & 1)          # chunks are word-aligned
    raise RenderError("render: the WAV has no readable `fmt `/`data` chunk")


# the client reply -----------------------------------------------------------------------------
def _field(obj, *names, default=None):
    """One field of a dict-or-object reply, the first that is present and not None."""
    for name in names:
        if isinstance(obj, dict):
            if obj.get(name) is not None:
                return obj[name]
        else:
            value = getattr(obj, name, None)
            if value is not None:
                return value
    return default


def _item_audio(item):
    if isinstance(item, (bytes, bytearray)):
        return bytes(item)
    kind = _field(item, "type")
    if kind not in _AUDIO_ITEM_TYPES:
        return None
    for name in _AUDIO_ITEM_FIELDS:
        value = _field(item, name)
        if isinstance(value, (bytes, bytearray)):
            return bytes(value)
    inline = _field(item, "inline_data", "inlineData")
    if inline is not None:
        value = _field(inline, "data")
        if isinstance(value, (bytes, bytearray)):
            return bytes(value)
    return None


def _audio_bytes(response):
    """The WAV bytes from a unary interactions reply, without assuming one SDK class."""
    if isinstance(response, (bytes, bytearray)):
        return bytes(response)

    direct = _field(response, "audio")
    if isinstance(direct, (bytes, bytearray)):
        return bytes(direct)

    for name in ("output", "outputs", "content", "parts"):
        items = _field(response, name)
        if isinstance(items, (bytes, bytearray)):
            return bytes(items)
        if isinstance(items, (list, tuple)):
            for item in items:
                found = _item_audio(item)
                if found is not None:
                    return found
    raise RenderError("render: the response carried no audio item")


def _usage(response):
    return _field(response, "usage", "usage_metadata", "usageMetadata")


def _tokens(response, spoken, seconds):
    """`(audio_tokens, text_tokens)`, usage first and the measured equivalence after it.

    The usage object is the authority. Only a field it omits is filled from the measured basis:
    audio from the WAV's duration at 25.00 tokens/s (exact, §10.3) and text from a character
    estimate, so a reply that reports audio alone is still priced rather than priced at zero.
    """
    usage = _usage(response)
    audio = _field(usage, "audio_tokens", "output_audio_tokens", "audio_output_tokens",
                   "completion_tokens", "output_tokens") if usage is not None else None
    text = _field(usage, "prompt_tokens", "input_tokens", "text_tokens",
                  "input_text_tokens") if usage is not None else None

    audio_tokens = int(audio) if isinstance(audio, (int, float)) and audio >= 0 else None
    text_tokens = int(text) if isinstance(text, (int, float)) and text >= 0 else None
    if audio_tokens is None:
        audio_tokens = int(round(seconds * AUDIO_TOKENS_PER_SECOND))
    if text_tokens is None:
        text_tokens = max(1, int(math.ceil(len(spoken) / CHARS_PER_TEXT_TOKEN)))
    return audio_tokens, text_tokens


def _audio_rate(model):
    name = _model_name(model)
    rate = USD_PER_M_AUDIO_TOKENS.get(name)
    if rate is None:
        raise RenderError(
            f"render: no measured audio price for model {model!r}; known: "
            + ", ".join(sorted(USD_PER_M_AUDIO_TOKENS))
        )
    return rate


def _price(model, audio_tokens, text_tokens):
    return ((audio_tokens / 1_000_000.0) * _audio_rate(model)
            + (text_tokens / 1_000_000.0) * USD_PER_M_TEXT_TOKENS)


def estimate_line_usd(text, *, model=DEFAULT_MODEL, names=(), picks=()):
    """What one line is likely to cost, for `--max-usd`: priced text in, plus the audio it will take.

    An estimate, stated as one: the audio's length is read from the character count at `CHARS_PER_SECOND`
    (~170 words a minute), never from a reply, because the point is to refuse an overspending run *before* the
    first call. An unpriced model raises here, which is the same refusal `render_line` makes before spending.
    """
    _audio_rate(model)
    spoken = speak(text, names=names, picks=picks)
    text_tokens = max(1, int(math.ceil(len(spoken) / CHARS_PER_TEXT_TOKEN)))
    seconds = max(1.0, len(spoken) / CHARS_PER_SECOND)
    audio_tokens = int(round(seconds * AUDIO_TOKENS_PER_SECOND))
    return round(_price(model, audio_tokens, text_tokens), 6)


def _max_usd(value):
    """A money cap as a finite non-negative float, or a refusal."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)) \
            or float(value) < 0:
        raise RenderError(f"--max-usd must be a finite non-negative number, got {value!r}")
    return float(value)


def _approved(registry, person_key):
    """Is this person's voice approved for use? A row with no `approved_by`, or no row, is not."""
    if registry is None or not person_key:
        return None                            # nothing to gate: no registry in this call, or no person named
    row = registry.get(person_key)
    return bool(row and row.get("approved_by"))


# the client-side deadline --------------------------------------------------------------------
class _Timeout(TimeoutError):
    """Our own deadline fired; the API call itself is abandoned, not cancelled."""


def _is_timeout(exc):
    """A timeout by type, or by name for the SDK/HTTP classes there is no import for here."""
    return isinstance(exc, TimeoutError) or "timeout" in type(exc).__name__.lower()


def _call_with_timeout(call, timeout):
    """Run `call` on a daemon thread and stop waiting after `timeout` seconds.

    A daemon thread matters: a stalled `interactions.create` can run for 135 s (§10.3) and the
    process must not be held open by it at exit. The call is abandoned, not cancelled — nothing in
    the SDK promises a cancel — but its answer is discarded, because the caller has moved on.
    """
    if not timeout or float(timeout) <= 0:
        return call()

    box = {}
    done = threading.Event()

    def run():
        try:
            box["value"] = call()
        except BaseException as exc:            # carried back to the waiting thread
            box["error"] = exc
        finally:
            done.set()

    thread = threading.Thread(target=run, name="voice-cast-render", daemon=True)
    thread.start()
    if not done.wait(float(timeout)):
        raise _Timeout(f"no answer within {float(timeout):g}s")
    if "error" in box:
        raise box["error"]
    return box["value"]


def _request(spoken, voice_id, style, model):
    """The unary request shape verified in §10.1, with the turn's delivery on the text part."""
    part = {"type": "text", "text": spoken}
    if style:
        part["speech_metadata"] = {"style": str(style)}
    return {
        "model": str(model),
        "input": [{"type": "user_input", "content": [part]}],
        "response_format": {"type": "audio", "mime_type": "audio/wav"},
        "generation_config": {"speech_config": [{"voice": str(voice_id)}]},
    }


# rendering -----------------------------------------------------------------------------------
def render_line(client, voice_id, text, *, style=None, model=DEFAULT_MODEL,
                timeout=DEFAULT_TIMEOUT, retries=1, names=(), picks=()):
    """One line, one unary request, one WAV — or an explicit timeout with no bytes.

    Returns `{"wav": bytes, "seconds": float, "timeout": bool, "usd": float, "tokens": int|None}`,
    plus `"spoken"` (the text that was sent) and `"model"`. `tokens` is the audio output tokens,
    the metered quantity; the dollar figure prices those plus the text input.

    A client-side timeout is retried `retries` times (so `retries=1` is two attempts) and then
    reported as `timeout=True`, `wav=b""`, `usd=0.0`. Any other error is raised: only a stall is
    safe to answer with a filler.
    """
    if client is None:
        raise RenderError("render_line: a client is required")
    if not str(voice_id or "").strip():
        raise RenderError("render_line: a voice_id is required")
    _audio_rate(model)                        # refuse an unpriced model before spending a call
    spoken = speak(text, names=names, picks=picks)
    request = _request(spoken, voice_id, style, model)
    attempts = max(1, int(retries or 0) + 1)

    for _ in range(attempts):
        try:
            response = _call_with_timeout(lambda: client.interactions.create(**request), timeout)
        except BaseException as exc:
            if _is_timeout(exc):
                continue                      # one retry for a stall, then the timeout answer
            raise

        wav = _audio_bytes(response)
        seconds = wav_seconds(wav)            # raises if it is not a complete WAV
        audio_tokens, text_tokens = _tokens(response, spoken, seconds)
        return {
            "wav": wav,
            "seconds": seconds,
            "timeout": False,
            "usd": _price(model, audio_tokens, text_tokens),
            "tokens": audio_tokens,
            "spoken": spoken,
            "model": _model_name(model),
        }

    return {
        "wav": b"",
        "seconds": 0.0,
        "timeout": True,
        "usd": 0.0,
        "tokens": None,
        "spoken": spoken,
        "model": _model_name(model),
    }


def render_cached(client, voice_id, text, *, style=None, model=DEFAULT_MODEL, registry=None,
                  cache_dir=DEFAULT_CACHE_DIR, person_key=None, timeout=DEFAULT_TIMEOUT,
                  retries=1, names=(), picks=(), run_id=None, allow_unapproved=False, max_usd=None):
    """The line through the cache and the ledger. Cached audio costs nothing and says so.

    A hit returns `{"from_cache": True, "seconds": 0.0, "usd": 0.0}` with the file's bytes and
    writes nothing — not the ledger, not the registry. A miss renders, writes the WAV atomically,
    records one `registry.spend(run_id, "render", person_key, usd, tokens)` entry priced from the
    reply, and touches the row's `last_used_at` (the API's 1-year TTL counts from a real use). The
    touch is guarded: it only stamps a row that still holds `voice_id`, so a re-design that landed
    mid-render is never reverted to the voice it replaced (audit-c1 N2).

    A timeout returns `{"timeout": True, "wav": <filler or b"">}` and caches nothing: a stalled
    call must be re-attempted later, never frozen into the cache as a short or empty line. The
    filler comes from :func:`filler`, which only reads what was rendered ahead of time.

    `person_key` with a `registry` is gated on JR's approval (Q3): a row without `approved_by` raises
    before the cache is read and before any call, unless `allow_unapproved=True` — in which case the
    ledger entry's kind is `render-unapproved` rather than `render`, so the use is on the record.
    `max_usd` refuses a line whose estimate is over the run's cap, before any call (plan R4).
    """
    approved = _approved(registry, person_key)
    if approved is False and not allow_unapproved:
        raise RenderError(
            f"the voice for {person_key} is not approved: approve it on the listen page "
            f"(python3 -m tools.voice_cast approve --picks picks.json), or pass --allow-unapproved "
            f"to use it anyway (which is recorded in the ledger)"
        )
    if max_usd is not None:
        cap = _max_usd(max_usd)
        estimate = estimate_line_usd(text, model=model, names=names, picks=picks)
        if estimate > cap:
            raise RenderError(f"over_budget: this line is estimated at ${estimate:.4f}, over "
                              f"--max-usd ${cap:.4f}: nothing was rendered")

    spoken = speak(text, names=names, picks=picks)
    key = cache_key(voice_id, spoken, style, model)
    directory = _cache_dir(cache_dir)
    path = directory / f"{key}.wav"

    if path.is_file():
        try:
            wav = path.read_bytes()
        except OSError:
            wav = b""
        if wav:
            return {
                "path": str(path),
                "wav": wav,
                "from_cache": True,
                "seconds": 0.0,
                "usd": 0.0,
                "tokens": None,
                "timeout": False,
                "spoken": spoken,
                "key": key,
            }

    result = render_line(client, voice_id, spoken, style=style, model=model,
                         timeout=timeout, retries=retries)

    if result["timeout"]:
        standby = filler(person_key, cache_dir=cache_dir) if person_key else None
        return {
            "path": None,
            "wav": standby or b"",
            "from_cache": False,
            "seconds": 0.0,
            "usd": 0.0,
            "tokens": None,
            "timeout": True,
            "spoken": spoken,
            "key": key,
            "filler": standby is not None,
        }

    _atomic_write(path, result["wav"])
    if registry is not None:
        kind = "render" if approved is not False else "render-unapproved"
        registry.spend(run_id or _run_id("render"), kind, person_key,
                       result["usd"], result["tokens"])
        _touch_last_used(registry, person_key, voice_id)

    return {
        "path": str(path),
        "wav": result["wav"],
        "from_cache": False,
        "seconds": result["seconds"],
        "usd": result["usd"],
        "tokens": result["tokens"],
        "timeout": False,
        "spoken": spoken,
        "key": key,
        "approved": approved,
    }


def _run_id(kind):
    return f"{kind}:{_iso(_utcnow())}"


def _touch_last_used(registry, person_key, voice_id):
    """Keep the row's voice alive on the API after a real synthesis (never after a cache hit).

    The API's TTL is one year from last use, so this is what keeps a voice alive. It is
    `registry.touch`, a guarded single-field update under the lock: if a re-design or an approval
    changed the row while the render was spending, the touch does nothing rather than writing back
    the row this render read (audit-c1 N2). A person with no row (a stock assignment not yet
    recorded, say) is left alone.
    """
    if not person_key:
        return
    registry.touch(person_key, voice_id)


# the filler ----------------------------------------------------------------------------------
def filler(person_key, registry=None, cache_dir=DEFAULT_CACHE_DIR):
    """The pre-rendered "one moment" line for this person, or None if it was never rendered.

    A lookup, never a synthesis: a stalled turn needs audio that exists before the call, and going
    to the API here would make the fallback as slow and as precarious as what it is standing in for.
    `registry` is accepted so callers can pass what they pass to :func:`render_cached`; a lookup
    reads neither the registry nor the ledger, and writes nothing.
    """
    key = str(person_key or "").strip()
    if not key:
        return None
    path = _cache_dir(cache_dir) / f"{filler_key(key)}.wav"
    try:
        wav = path.read_bytes()
    except (FileNotFoundError, IsADirectoryError):
        return None
    except OSError:
        return None
    return wav or None


def render_filler(client, voice_id, person_key, *, style=None, model=DEFAULT_MODEL,
                  registry=None, cache_dir=DEFAULT_CACHE_DIR, timeout=DEFAULT_TIMEOUT,
                  retries=1, run_id=None):
    """Render the person's "one moment" line ahead of time and store it under their fixed key.

    This is the only path that writes a filler. It is meant to run when a voice is designed or
    assigned, not when a turn stalls; :func:`filler` then finds it at any later moment. A timeout
    here writes nothing and says so, so a later call can try again.
    """
    key = str(person_key or "").strip()
    if not key:
        raise RenderError("render_filler: a person_key is required")

    directory = _cache_dir(cache_dir)
    path = directory / f"{filler_key(key)}.wav"
    if path.is_file():
        try:
            wav = path.read_bytes()
        except OSError:
            wav = b""
        if wav:
            return {
                "path": str(path),
                "wav": wav,
                "from_cache": True,
                "seconds": 0.0,
                "usd": 0.0,
                "tokens": None,
                "timeout": False,
            }

    result = render_line(client, voice_id, FILLER_TEXT, style=style, model=model,
                         timeout=timeout, retries=retries)
    if result["timeout"]:
        return {
            "path": None,
            "wav": b"",
            "from_cache": False,
            "seconds": 0.0,
            "usd": 0.0,
            "tokens": None,
            "timeout": True,
        }

    _atomic_write(path, result["wav"])
    if registry is not None:
        registry.spend(run_id or _run_id("filler"), "filler", key,
                       result["usd"], result["tokens"])
        _touch_last_used(registry, key, voice_id)

    return {
        "path": str(path),
        "wav": result["wav"],
        "from_cache": False,
        "seconds": result["seconds"],
        "usd": result["usd"],
        "tokens": result["tokens"],
        "timeout": False,
    }
