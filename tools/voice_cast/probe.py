"""The two Live-API questions a half-cascade duplex depends on (VOICE_CAST_SCAFFOLDING_PLAN §2.7, U7).

The plan's phase 2 is a half-cascade: Gemini Live for VAD and barge-in, text out, an external streaming
TTS for the designed voice. That depends on two things the model's docs do not promise, and this module
answers both in **two calls** and builds nothing else:

1. Does `gemini-3.8-live` accept `response_modalities=["TEXT"]`? The Live API's documented
   `response_modalities` examples are `["AUDIO"]`.
2. Does it accept a **designed** (`type="prompted"`) `voice_...` id, as opposed to the **replicated**
   voice the spike saw refused with `APIError: 1007 ... Replicated voice is not supported for this model`
   (`docs/reference/VOICE_AGENTS_FEASIBILITY.md` §10.5)? The only documented voice config is
   `speech_config.voice_config.prebuilt_voice_config.voice_name`, so that is where a designed id is tried,
   exactly as the TTS call takes it.

**Spend.** Two short turns: the prompt is one sentence, and the audio answer is under ten seconds. At the
3.8 list prices this is well under one cent (`PRICE_USD_PER_MTOK` below is the basis, and `spend_usd` in
the file is the arithmetic from the call's own `usage_metadata`, never an estimate of capability).

**Nothing is interpreted.** The file records the exact request shape, the outcome (`accepted`, or the
error text verbatim), the timing, the tokens and the dollars. A refused call is a measurement, not a
failure: `probe()` returns normally.

Without `live=True` the function makes **no call** and imports nothing from `google.genai`: it returns the
planned request shapes with `status: "dry_run"`, which is what the unit tests exercise. With `live=True`
but no key it returns `status: "no_key"` rather than raising.

    probe()                    # dry run: the two planned shapes, no client, no file
    probe(live=True)           # two Live calls, writes data/voice_cast/probe_<date>.json
"""

import asyncio
import datetime
import json
import os
import time
from pathlib import Path

__all__ = [
    "DEFAULT_OUT",
    "MODEL",
    "PROMPT",
    "REGISTRY_PATH",
    "SPIKE_VOICES_PATH",
    "find_designed_voice",
    "planned_request",
    "probe",
]

ROOT = Path(__file__).resolve().parents[2]
MODEL = "models/gemini-3.8-live"
PROMPT = "Say one short sentence: the probe reached the live model."
DEFAULT_OUT = "data/voice_cast/probe_<date>.json"
REGISTRY_PATH = ROOT / "data" / "voice_cast" / "registry.json"
SPIKE_VOICES_PATH = ROOT / "data" / "reference" / "voice_spike" / "created_voices.json"
ENV_FILE = ROOT / ".env"

# The dollars are arithmetic on the call's own token counts, using the 3.8 TTS list prices as the basis
# (input $0.50 /1M, audio out $9.00 /1M, checked 2026-11-19 in VOICE_AGENTS_FEASIBILITY.md §10.3). Live
# pricing for this model is not in that measured table, so treat `spend_usd` as the list-price bound: two
# turns of this size stay under a cent at any published rate.
PRICE_USD_PER_MTOK = {"input": 0.50, "output": 9.00}


# the planned requests ------------------------------------------------------------------------
def planned_request(modality, voice_id=None):
    """The exact shape `probe` would send, as plain data, so a dry run needs no client.

    `modality` is one of `TEXT` / `AUDIO`. A `voice_id` is only meaningful with audio out and goes where
    the TTS call puts a designed voice: `speech_config.voice_config.prebuilt_voice_config.voice_name`.
    """
    config = {"response_modalities": [modality]}
    if voice_id:
        config["speech_config"] = {
            "voice_config": {"prebuilt_voice_config": {"voice_name": voice_id}}
        }
    return {
        "connect": {"model": MODEL, "config": config},
        "send_client_content": {
            "turns": [{"role": "user", "parts": [{"text": PROMPT}]}],
            "turn_complete": True,
        },
    }


def _live_config(modality, voice_id=None):
    """The same shape as `planned_request`, built as google-genai types."""
    from google.genai import types

    kwargs = {"response_modalities": [modality]}
    if voice_id:
        kwargs["speech_config"] = types.SpeechConfig(
            voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice_id)
            )
        )
    return types.LiveConnectConfig(**kwargs)


# which designed voice to try ----------------------------------------------------------------
def _read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def find_designed_voice(registry_path=None, spike_path=None):
    """`{"voice_id", "source"}` for a designed voice to try, or None when neither file has one.

    The registry is preferred, because a row says `stock: false` for a designed voice and a stock row is a
    catalogue reference that would answer nothing. The spike's own record is the fallback; it carries
    `type: "prompted"` per voice. Nothing is created here: the probe must never spend a design slot.
    """
    registry_path = REGISTRY_PATH if registry_path is None else registry_path
    data = _read_json(registry_path)
    voices = data.get("voices") if isinstance(data, dict) else None
    if isinstance(voices, dict):
        for key in sorted(voices):
            row = voices[key]
            if not isinstance(row, dict):
                continue
            voice_id = row.get("voice_id")
            if not isinstance(voice_id, str) or not voice_id.startswith("voice_"):
                continue
            if row.get("stock") is False and row.get("status", "active") == "active":
                if row.get("type") in (None, "prompted"):
                    return {"voice_id": voice_id, "source": f"registry:{key}"}

    spike_path = SPIKE_VOICES_PATH if spike_path is None else spike_path
    spike = _read_json(spike_path)
    if isinstance(spike, list):
        for entry in spike:
            if not isinstance(entry, dict) or entry.get("type") != "prompted":
                continue
            voice_id = entry.get("voice_id")
            if isinstance(voice_id, str) and voice_id.startswith("voice_"):
                return {"voice_id": voice_id, "source": "spike:created_voices.json"}
    return None


# the two calls -------------------------------------------------------------------------------
def _tokens(usage):
    """The three counts the Live stream reports, or None."""
    if usage is None:
        return None
    out = {}
    for field in ("prompt_token_count", "response_token_count", "total_token_count"):
        value = getattr(usage, field, None)
        if isinstance(value, int):
            out[field] = value
    return out or None


def _usd(tokens):
    """List-price arithmetic on the call's own counts (never a guess at what was said)."""
    if not tokens:
        return 0.0
    prompt = tokens.get("prompt_token_count", 0) or 0
    response = tokens.get("response_token_count", 0) or 0
    return round(
        (prompt * PRICE_USD_PER_MTOK["input"] + response * PRICE_USD_PER_MTOK["output"]) / 1_000_000,
        6,
    )


async def _run_one(client, planned, modality, voice_id=None):
    """One connect, one text turn, one stream. Returns the question's record, never raises for a refusal."""
    from google.genai import types

    started = time.perf_counter()
    record = {
        "request": planned,
        "status": None,
        "error": None,
        "connect_s": None,
        "first_response_s": None,
        "text": None,
        "tokens": None,
        "usd": 0.0,
        "total_s": None,
    }
    if voice_id:
        record["voice_id"] = voice_id
    tokens = None
    try:
        async with client.aio.live.connect(
            model=MODEL, config=_live_config(modality, voice_id)
        ) as session:
            record["connect_s"] = round(time.perf_counter() - started, 3)
            await session.send_client_content(
                turns=[types.Content(role="user", parts=[types.Part(text=PROMPT)])],
                turn_complete=True,
            )
            parts, first_at = [], None
            async for message in session.receive():
                usage = _tokens(getattr(message, "usage_metadata", None))
                if usage:
                    tokens = usage
                chunk = getattr(message, "text", None)
                if chunk:
                    if first_at is None:
                        first_at = time.perf_counter()
                    parts.append(chunk)
                server_content = getattr(message, "server_content", None)
                if server_content is not None and getattr(server_content, "turn_complete", False):
                    break
        record["status"] = "accepted"
        record["first_response_s"] = (
            round(first_at - started, 3) if first_at is not None else None
        )
        record["text"] = "".join(parts) or None
    except Exception as exc:  # a refusal is the answer to the question; record it verbatim
        record["status"] = "refused"
        record["error"] = f"{type(exc).__name__}: {exc}"
    record["tokens"] = tokens
    record["usd"] = _usd(tokens)
    record["total_s"] = round(time.perf_counter() - started, 3)
    return record


# the key ------------------------------------------------------------------------------------
def _read_env_file(path):
    """`GEMINI_API_KEY` from the repo `.env`, so a live run needs no shell export."""
    try:
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                stripped = line.strip()
                if not stripped or stripped.startswith("#") or "=" not in stripped:
                    continue
                key, value = stripped.split("=", 1)
                if key.strip() == "GEMINI_API_KEY":
                    return value.strip().strip('"').strip("'")
    except OSError:
        pass
    return None


def _api_key():
    return os.environ.get("GEMINI_API_KEY") or _read_env_file(ENV_FILE)


def _client(api_key):
    from google import genai
    from google.genai import types

    return genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(
            timeout=30_000, retry_options=types.HttpRetryOptions(attempts=1)
        ),
    )


# the entry point -----------------------------------------------------------------------------
def _out_path(out):
    path = Path(out)
    if "<date>" in str(path):
        today = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
        path = Path(str(path).replace("<date>", today))
    if not path.is_absolute():
        path = ROOT / path
    return path


def _write(result, out):
    path = _out_path(out)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def _probe_stamp():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def _unprobed(status, text_planned, voice_planned, designed):
    """The result of a run that measured nothing: the shapes, the status, and no dollars."""
    return {
        "status": status,
        "probed_at": _probe_stamp(),
        "model": MODEL,
        "questions": {
            "text_modality": {"request": text_planned, "status": status, "error": None},
            "designed_voice": {
                "request": voice_planned,
                "status": status,
                "error": None,
                "voice_id": designed["voice_id"] if designed else None,
                "voice_source": designed["source"] if designed else None,
            },
        },
        "spend_usd": 0.0,
    }


def probe(client=None, *, live=False, out=DEFAULT_OUT):
    """Answer the two Live questions. No call (and no file) unless `live=True`.

    The returned dict is what gets written: `probed_at`, `model`, `questions.text_modality`,
    `questions.designed_voice`, `spend_usd`. Each question carries its `request` shape and a `status` of
    `accepted` / `refused` / `dry_run` / `no_key` / `no_voice_available`, plus `error` verbatim when refused.
    """
    designed = find_designed_voice()
    text_planned = planned_request("TEXT")
    voice_planned = planned_request("AUDIO", designed["voice_id"] if designed else None)

    if not live:
        return _unprobed("dry_run", text_planned, voice_planned, designed)

    api_key = _api_key()
    if not api_key:
        return _unprobed("no_key", text_planned, voice_planned, designed)

    if client is None:
        client = _client(api_key)

    text_answer = asyncio.run(_run_one(client, text_planned, "TEXT"))

    if designed is None:
        voice_answer = {
            "request": voice_planned,
            "status": "no_voice_available",
            "error": None,
            "connect_s": None,
            "first_response_s": None,
            "text": None,
            "tokens": None,
            "usd": 0.0,
            "total_s": None,
            "voice_id": None,
            "voice_source": None,
        }
    else:
        voice_answer = asyncio.run(_run_one(client, voice_planned, "AUDIO", designed["voice_id"]))
        voice_answer["voice_source"] = designed["source"]

    result = {
        "status": "probed",
        "probed_at": _probe_stamp(),
        "model": MODEL,
        "questions": {"text_modality": text_answer, "designed_voice": voice_answer},
        "spend_usd": round(text_answer.get("usd", 0.0) + voice_answer.get("usd", 0.0), 6),
    }
    _write(result, out)
    return result
